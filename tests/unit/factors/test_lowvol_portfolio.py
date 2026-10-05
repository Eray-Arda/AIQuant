"""WP10 diagnostic portfolio: gate, counts, 100/20 rule, legs, ties, freeze, strictness.

Universe of the tests: names ``A001..`` whose closes alternate ``1000, 1000 + k``: the variance
increases with ``k``, so the exact order of the names is known by construction (id order is
deliberately unrelated to ``k``). Exact-tie names are built from rotations of one price cycle.
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import math
import random
import sys
from collections.abc import Iterator, Mapping
from datetime import date
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from aiquant.calendar.nyse import CalendarBoundsError
from aiquant.engine.errors import DoubleCountedDividendError
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.lowvol import (
    REQUIRED_CLOSES,
    CloseObservation,
    GapRun,
    LowVolDetail,
    LowVolFormation,
    LowVolResult,
    LowVolStatus,
    TerminalEventRecord,
    compute_lowvol,
    form_lowvol_portfolio,
    form_lowvol_portfolio_from_results,
    lowvol_window,
)
from aiquant.factors.months import month_end_session
from aiquant.factors.portfolios import (
    ExclusionRecord,
    LegName,
    PortfolioLabel,
    PreExclusionReason,
    RebalanceStatus,
    UnavailableDetail,
    Wp8Gate,
)
from aiquant.factors.tr_index import PriceBasis, VendorVerification
from aiquant.storage.reasons import MissingReason


def _load_world() -> ModuleType:
    path = Path(__file__).with_name("wp10_world.py")
    spec = importlib.util.spec_from_file_location("wp10_world", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["wp10_world"] = module
    spec.loader.exec_module(module)
    return module


W = _load_world()
F1: date = W.F1
FM: int = W.FM
GAP = W.MAX_GAP_D37

Observations = dict[date, CloseObservation]

#: A stand-in for the canonical SHA-256 of the frozen calibration spec (the runner supplies it).
SPEC_SHA = hashlib.sha256(b"calibration spec stand-in for the WP10 portfolio tests").hexdigest()


def gate_of(
    ids: list[str], screens: Mapping[str, ExclusionRecord] | None = None, session: date = F1
) -> Wp8Gate:
    """A WP8 gate for ``ids`` evaluated at ``session`` (default: the formation close F1)."""
    return Wp8Gate(session, tuple(ids), dict(screens or {}), SPEC_SHA)


class Forbidden(Mapping[date, CloseObservation]):
    """A mapping whose every access fails the test: the name must never be read."""

    def __getitem__(self, key: date) -> CloseObservation:
        raise AssertionError(f"a screened or foreign name was read at {key}")

    def __iter__(self) -> Iterator[date]:
        raise AssertionError("iterated")

    def __len__(self) -> int:
        raise AssertionError("measured")


def amplitude_obs(k: int) -> Observations:
    """Closes ``1000, 1000 + k, ...``: variance strictly increasing in ``k``."""
    return W.window_observations(W.alternating(REQUIRED_CLOSES, 1000, 1000 + k))


def name_of(k: int) -> str:
    """Ids unrelated to ``k``: a fixed permutation of 1..100 (37 k mod 101)."""
    return f"A{37 * k % 101:03d}"


def bad_universe() -> dict[str, Observations]:
    """The three exclusion examples of fixture 05: S101 terminal, S102 239 valid, S103 gap 6."""
    base = W.alternating(REQUIRED_CLOSES, 1000, 1010)
    stale_c, stale_f = W.with_flags(base, dict.fromkeys((20, 60, 100, 140, 180, 220, 252), "S"))
    gap_c, gap_f = W.with_flags(base, dict.fromkeys(range(100, 105), "M"))
    return {
        "S101": W.window_observations(base),
        "S102": W.window_observations(stale_c, stale_f),
        "S103": W.window_observations(gap_c, gap_f),
    }


EVENTS = {"S101": [TerminalEventRecord(date(2023, 12, 20))]}


def universe_100() -> dict[str, Observations]:
    return {name_of(k): amplitude_obs(k) for k in range(1, 101)}


@pytest.fixture(scope="module")
def world() -> dict[str, Observations]:
    return {**universe_100(), **bad_universe()}


@pytest.fixture(scope="module")
def formation(world: dict[str, Observations]) -> LowVolFormation:
    return form(world)


def form(
    observations: Mapping[str, Mapping[date, CloseObservation]],
    ids: list[str] | None = None,
    *,
    month: int = FM,
    screens: Mapping[str, ExclusionRecord] | None = None,
    events: Mapping[str, list[TerminalEventRecord]] | None = EVENTS,
    gap: int = GAP,
) -> LowVolFormation:
    """Synthetic formation (``synthetic=True``) or, with ``screens``, a gated one (D54)."""
    universe = list(observations) if ids is None else ids
    gate_args: dict[str, Any] = (
        {"synthetic": True}
        if screens is None
        else {"gate": gate_of(universe, screens, month_end_session(month))}
    )
    return form_lowvol_portfolio(
        observations,
        universe,
        month,
        max_gap_sessions=gap,
        price_basis=W.BASIS,
        terminal_events_by_id=events,
        **gate_args,
    )


EXPECTED_ORDER = [name_of(k) for k in range(1, 101)]  # lowest variance (k = 1) first


# --------------------------------------------------------------------------- the available case


def test_formation_dates_and_counts(formation: LowVolFormation) -> None:
    assert formation.formation_session == F1  # last NYSE session of 2024-01
    assert formation.formation_month == FM
    assert formation.holding_month == FM + 1
    assert formation.month_label() == "2024-02"
    assert formation.max_gap_sessions == GAP
    assert formation.universe_count == 103
    assert formation.post_screen_count == 103
    assert formation.eligible_count == 100
    assert formation.fraction_excluded == Fraction(3, 103)
    assert formation.rebalance.wp8_screens_applied is False  # synthetic=True is recorded
    assert formation.wp8_screens_applied is False
    assert formation.calibration_spec_sha256 is None  # no gate, no hash


def test_ranking_is_variance_ascending_so_low_risk_is_the_long_leg(
    formation: LowVolFormation,
) -> None:
    ranking = formation.rebalance.ranking
    assert [r.id for r in ranking] == EXPECTED_ORDER
    assert [r.position for r in ranking] == list(range(1, 101))
    signals = [r.signal for r in ranking]
    assert signals == sorted(signals, reverse=True)  # signal descending (D33)
    assert all(s < 0 for s in signals)  # the key is -variance
    assert formation.rebalance.winners == tuple(EXPECTED_ORDER[:20])
    assert formation.rebalance.losers == tuple(EXPECTED_ORDER[-20:])
    legs = [r.leg for r in ranking]
    assert legs[:20] == [LegName.WINNER] * 20
    assert legs[20:80] == [LegName.MIDDLE] * 60
    assert legs[80:] == [LegName.LOSER] * 20


def test_leg_size_weights_and_both_labels(formation: LowVolFormation) -> None:
    rebalance = formation.rebalance
    assert rebalance.status is RebalanceStatus.AVAILABLE
    assert rebalance.leg_size == 20  # floor(0.2 x 100)
    economic = rebalance.weights_for(PortfolioLabel.ECONOMIC_FACTOR_SPREAD)
    funded = rebalance.weights_for(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
    assert (economic.winner_weight, economic.loser_weight) == (Fraction(1, 20), Fraction(-1, 20))
    assert (funded.winner_weight, funded.loser_weight) == (Fraction(1, 40), Fraction(-1, 40))
    assert economic.gross_exposure == 2
    assert funded.gross_exposure == 1
    for name in EXPECTED_ORDER[:20]:
        assert economic.weights[name] > 0
    for name in EXPECTED_ORDER[-20:]:
        assert economic.weights[name] < 0
    assert set(economic.weights) == set(EXPECTED_ORDER[:20]) | set(EXPECTED_ORDER[-20:])


def test_exclusions_with_reasons_and_breakdowns(formation: LowVolFormation) -> None:
    by_id = {r.security_id: r for r in formation.signal_exclusions}
    assert sorted(by_id) == ["S101", "S102", "S103"]
    assert by_id["S101"].reason_code is MissingReason.TERMINATED
    assert by_id["S101"].details == (LowVolDetail.UNRESOLVED_TERMINAL_EVENT,)
    assert by_id["S102"].reason_code is MissingReason.NO_TRADE
    assert by_id["S102"].details == (LowVolDetail.BELOW_MIN_VALID_OBSERVATIONS,)
    assert by_id["S102"].valid_observation_count == 239
    assert by_id["S103"].reason_code is MissingReason.OUTAGE
    assert by_id["S103"].details == (LowVolDetail.MAX_GAP_EXCEEDED,)
    assert by_id["S103"].longest_gap_sessions == 6
    assert all(r.vol_annualised_float is None for r in by_id.values())  # never 0
    assert dict(formation.signal_exclusions_by_reason) == {
        MissingReason.NO_TRADE: 1,
        MissingReason.OUTAGE: 1,
        MissingReason.TERMINATED: 1,
    }
    assert dict(formation.signal_exclusions_by_detail) == {
        LowVolDetail.BELOW_MIN_VALID_OBSERVATIONS: 1,
        LowVolDetail.MAX_GAP_EXCEEDED: 1,
        LowVolDetail.UNRESOLVED_TERMINAL_EVENT: 1,
    }
    assert formation.screen_exclusions == ()
    assert [e.security_id for e in formation.exclusions] == ["S101", "S102", "S103"]


def test_results_are_ascending_by_id_and_cover_the_universe(formation: LowVolFormation) -> None:
    ids = [r.security_id for r in formation.results]
    assert ids == sorted(ids)
    assert len(ids) == 103
    eligible = [r for r in formation.results if r.eligible]
    assert len(eligible) == formation.eligible_count


def test_freeze_uses_the_formations_own_month(formation: LowVolFormation) -> None:
    frozen = formation.freeze(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO, synthetic=True)
    assert frozen.decision_date == F1
    assert frozen.formation_month == FM
    assert frozen.holding_month == FM + 1
    assert frozen.path.value == "NEXT_OPEN_EXECUTION"
    assert sum(w for w in frozen.weights.values() if w > 0) == Fraction(1, 2)
    economic = formation.freeze("ECONOMIC_FACTOR_SPREAD", synthetic=True)
    assert sum(w for w in economic.weights.values() if w > 0) == 1
    assert economic.portfolio_label is PortfolioLabel.ECONOMIC_FACTOR_SPREAD
    with pytest.raises(FactorError) as excinfo:
        formation.freeze("NOT_A_LABEL", synthetic=True)
    assert excinfo.value.code is FactorErrorCode.UNKNOWN_PORTFOLIO_LABEL


def test_the_formation_month_decides_the_session() -> None:
    feb = form({}, [], month=FM + 1)
    assert feb.formation_session == date(2024, 2, 29)
    assert feb.holding_month == FM + 2
    assert feb.universe_count == 0
    assert feb.fraction_excluded is None  # U = 0: undefined, never 0
    assert feb.rebalance.status is RebalanceStatus.UNAVAILABLE


def test_calendar_bounds_apply_to_the_formation_month() -> None:
    with pytest.raises(CalendarBoundsError):
        form({}, [], month=12 * 2027)


# --------------------------------------------------------------------------- unavailable


def test_n_99_is_unavailable_and_the_sample_is_not_filled(world: dict[str, Observations]) -> None:
    """Fixture 05 availability case: one more exclusion (239 valid) -> N = 99, k = 19."""
    extra = bad_universe()["S102"]
    worse = {**world, name_of(50): extra}
    outcome = form(worse)
    rebalance = outcome.rebalance
    assert outcome.eligible_count == 99
    assert outcome.universe_count == 103
    assert outcome.fraction_excluded == Fraction(4, 103)
    assert rebalance.status is RebalanceStatus.UNAVAILABLE
    assert rebalance.reason_code is MissingReason.UNKNOWN
    assert rebalance.details == (
        UnavailableDetail.BELOW_MIN_LEG_NAMES,
        UnavailableDetail.BELOW_MIN_TOTAL_NAMES,
    )
    assert rebalance.leg_size == 19
    assert (rebalance.winners, rebalance.losers) == (None, None)
    assert rebalance.ranking == ()
    with pytest.raises(FactorError) as excinfo:
        outcome.freeze(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO, synthetic=True)
    assert excinfo.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE


def test_the_minimum_applies_to_the_per_factor_count_not_the_post_screen_count() -> None:
    """D59 U10: 105 names pass the screens (none injected) but 6 have no valid signal: N = 99."""
    observations = {name_of(k): amplitude_obs(k) for k in range(1, 100)}
    bad = bad_universe()["S102"]
    for index in range(1, 7):
        observations[f"B{index}"] = bad
    outcome = form(observations, events=None)
    assert outcome.post_screen_count == 105  # >= 100, yet the rebalance is unavailable
    assert outcome.eligible_count == 99
    assert outcome.rebalance.status is RebalanceStatus.UNAVAILABLE


def test_a_universe_id_without_observations_is_excluded_unknown(
    world: dict[str, Observations],
) -> None:
    ids = [*world, "NODATA"]
    outcome = form(world, ids)
    nodata = next(r for r in outcome.results if r.security_id == "NODATA")
    assert nodata.reason_code is MissingReason.UNKNOWN
    assert nodata.details == (
        LowVolDetail.BELOW_MIN_VALID_OBSERVATIONS,
        LowVolDetail.MAX_GAP_EXCEEDED,
    )
    assert outcome.universe_count == 104
    assert outcome.eligible_count == 100
    assert outcome.fraction_excluded == Fraction(4, 104)


def test_observations_of_ids_outside_the_universe_are_ignored(
    world: dict[str, Observations],
) -> None:
    ids = list(world)
    foreign = {**world, "ZZZ": Forbidden()}  # never read: not in the universe
    assert form(foreign, ids) == form(world, ids)


# --------------------------------------------------------------------------- the WP8 gate


def test_the_gate_is_mandatory_without_synthetic_true(world: dict[str, Observations]) -> None:
    with pytest.raises(TypeError, match="pre_excluded"):
        form_lowvol_portfolio(  # type: ignore[call-arg]
            world, list(world), FM, max_gap_sessions=GAP, price_basis=W.BASIS, pre_excluded={}
        )
    with pytest.raises(FactorError) as excinfo:
        form_lowvol_portfolio(world, list(world), FM, max_gap_sessions=GAP, price_basis=W.BASIS)
    assert excinfo.value.code is FactorErrorCode.WP8_GATE_REQUIRED


@pytest.mark.parametrize("bad", [None, {}, [], "no", 3, {"S001"}, {"S001": "x"}])
def test_a_gate_of_the_wrong_kind_is_the_gate_error(
    world: dict[str, Observations], bad: Any
) -> None:
    """``{}`` and a plain mapping are NOT gates any more (review M1)."""
    with pytest.raises(FactorError) as excinfo:
        form_lowvol_portfolio(
            world, list(world), FM, max_gap_sessions=GAP, price_basis=W.BASIS, gate=bad
        )
    assert excinfo.value.code is FactorErrorCode.WP8_GATE_REQUIRED


def test_a_gate_and_synthetic_true_together_are_refused(world: dict[str, Observations]) -> None:
    with pytest.raises(FactorError) as excinfo:
        form_lowvol_portfolio(
            world,
            list(world),
            FM,
            max_gap_sessions=GAP,
            price_basis=W.BASIS,
            gate=gate_of(list(world)),
            synthetic=True,
        )
    assert excinfo.value.code is FactorErrorCode.WP8_GATE_REQUIRED
    with pytest.raises(FactorError) as excinfo2:
        form_lowvol_portfolio(
            world,
            list(world),
            FM,
            max_gap_sessions=GAP,
            price_basis=W.BASIS,
            synthetic=1,  # type: ignore[arg-type]
        )
    assert excinfo2.value.code is FactorErrorCode.SCHEMA_ERROR


def test_an_empty_gate_states_that_the_screens_were_applied_and_records_the_spec_hash(
    world: dict[str, Observations],
) -> None:
    outcome = form(world, screens={})
    assert outcome.rebalance.wp8_screens_applied is True
    assert outcome.wp8_screens_applied is True
    assert outcome.calibration_spec_sha256 == SPEC_SHA  # review m5: the hash passed in the gate
    assert outcome.rebalance.wp8_decision_date == F1
    assert outcome.rebalance.ranking == form(world).rebalance.ranking
    assert outcome.freeze(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO).calibration_spec_sha256 == (
        SPEC_SHA
    )


def test_a_gate_of_another_date_is_a_typed_error(world: dict[str, Observations]) -> None:
    other_day = gate_of(list(world), session=date(2024, 2, 29))
    with pytest.raises(FactorError) as excinfo:
        form_lowvol_portfolio(
            world, list(world), FM, max_gap_sessions=GAP, price_basis=W.BASIS, gate=other_day
        )
    assert excinfo.value.code is FactorErrorCode.WP8_GATE_DATE_MISMATCH
    with pytest.raises(FactorError) as excinfo2:  # the same through the results API
        from_results([], [], gate=gate_of([], session=date(2024, 2, 29)))
    assert excinfo2.value.code is FactorErrorCode.WP8_GATE_DATE_MISMATCH


def test_a_gate_for_another_universe_is_a_typed_error(world: dict[str, Observations]) -> None:
    ids = list(world)
    smaller = gate_of(ids[:-1])
    with pytest.raises(FactorError) as excinfo:
        form_lowvol_portfolio(
            world, ids, FM, max_gap_sessions=GAP, price_basis=W.BASIS, gate=smaller
        )
    assert excinfo.value.code is FactorErrorCode.WP8_GATE_UNIVERSE_MISMATCH
    with pytest.raises(FactorError) as excinfo2:
        form_lowvol_portfolio(
            world, [*ids, "EXTRA"], FM, max_gap_sessions=GAP, price_basis=W.BASIS, gate=gate_of(ids)
        )
    assert excinfo2.value.code is FactorErrorCode.WP8_GATE_UNIVERSE_MISMATCH


def test_screened_names_count_in_u_are_never_ranked_and_never_read(
    world: dict[str, Observations],
) -> None:
    lowest = name_of(1)  # the lowest-variance name would be the first winner
    record = ExclusionRecord(PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN)
    screened = {**world, lowest: Forbidden()}
    outcome = form(screened, screens={lowest: record})
    assert outcome.universe_count == 103
    assert outcome.post_screen_count == 102
    assert outcome.eligible_count == 99  # the screened name is not ranked: N drops
    assert outcome.fraction_excluded == Fraction(4, 103)
    assert lowest not in [r.id for r in outcome.rebalance.ranking]
    assert lowest not in [r.security_id for r in outcome.results]
    assert [(s.security_id, s.reason) for s in outcome.screen_exclusions] == [
        (lowest, PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN)
    ]
    assert dict(outcome.screen_exclusions_by_reason) == {
        PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN: 1
    }
    assert [e.security_id for e in outcome.exclusions] == sorted([lowest, "S101", "S102", "S103"])
    assert outcome.rebalance.status is RebalanceStatus.UNAVAILABLE  # N = 99
    # U - N = screen failures + low-vol exclusions
    assert outcome.universe_count - outcome.eligible_count == len(outcome.screen_exclusions) + len(
        outcome.signal_exclusions
    )
    assert (
        sum(outcome.screen_exclusions_by_reason.values())
        + sum(outcome.signal_exclusions_by_reason.values())
        == outcome.universe_count - outcome.eligible_count
    )


def test_screened_name_with_a_terminal_event_list_is_ignored(
    world: dict[str, Observations],
) -> None:
    record = ExclusionRecord(PreExclusionReason.PRICE_BELOW_MIN)
    screened = {**world, "S101": Forbidden()}
    events = {"S101": [TerminalEventRecord(date(2024, 1, 5), Fraction(3))]}  # would raise if used
    outcome = form(screened, screens={"S101": record}, events=events)
    assert [s.security_id for s in outcome.screen_exclusions] == ["S101"]


def test_pre_exclusion_outside_the_universe_is_rejected(world: dict[str, Observations]) -> None:
    record = ExclusionRecord(PreExclusionReason.PRICE_BELOW_MIN)
    with pytest.raises(FactorError) as excinfo:  # refused when the gate is built (D54)
        gate_of(list(world), {"NOT_IN_U": record})
    assert excinfo.value.code is FactorErrorCode.SCHEMA_ERROR


@pytest.mark.parametrize("bad", [["A", "A"], ["A", ""], ["A", 7]])
def test_universe_ids_must_be_unique_non_empty_strings(bad: list[Any]) -> None:
    with pytest.raises(FactorError) as excinfo:
        form({}, bad)
    assert excinfo.value.code is FactorErrorCode.SCHEMA_ERROR


def test_universe_may_be_a_generator(world: dict[str, Observations]) -> None:
    assert form(world, list(world)) == form_lowvol_portfolio(
        world,
        (name for name in world),
        FM,
        max_gap_sessions=GAP,
        price_basis=W.BASIS,
        synthetic=True,
        terminal_events_by_id=EVENTS,
    )


# --------------------------------------------------------------------------- whole-run rejections


def test_a_double_counted_dividend_anywhere_rejects_the_whole_run(
    world: dict[str, Observations],
) -> None:
    poisoned = dict(world)
    session = W.window_of().sessions[100]
    poisoned[name_of(7)] = W.window_observations(
        W.alternating(REQUIRED_CLOSES, 1000, 1007), dividends={session: Fraction(1)}
    )
    with pytest.raises(DoubleCountedDividendError):
        form_lowvol_portfolio(
            poisoned,
            list(poisoned),
            FM,
            max_gap_sessions=GAP,
            price_basis=PriceBasis.VENDOR_TOTAL_RETURN,
            synthetic=True,
            vendor_verification=VendorVerification("verified: report wp4-x"),
        )


def test_a_resolved_terminal_event_raises_through_the_portfolio(
    world: dict[str, Observations],
) -> None:
    events = {name_of(3): [TerminalEventRecord(date(2024, 1, 26), Fraction(108))]}
    with pytest.raises(FactorError) as excinfo:
        form(world, events=events)
    assert excinfo.value.code is FactorErrorCode.UNSPECIFIED_RESOLVED_TERMINAL_EVENT


def test_terminal_event_after_the_close_changes_nothing(world: dict[str, Observations]) -> None:
    later = {**EVENTS, name_of(3): [TerminalEventRecord(date(2024, 2, 5))]}
    assert form(world, events=later) == form(world)


# --------------------------------------------------------------------------- permutation


def test_input_order_never_changes_anything(world: dict[str, Observations]) -> None:
    reference = form(world)
    ids = list(world)
    for ordering in (sorted(ids), sorted(ids, reverse=True)):
        assert form(world, ordering) == reference
    shuffled_ids = list(ids)
    random.Random("lowvol-portfolio-order").shuffle(shuffled_ids)  # noqa: S311
    reordered = {name: world[name] for name in shuffled_ids}
    assert form(reordered, shuffled_ids) == reference


# --------------------------------------------------------------------------- exact ties


def naive_float_vol(closes: list[int]) -> float:
    """What a float implementation would compute: order-dependent summation in float64."""
    returns = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
    n = len(returns)
    mean = sum(returns) / n
    variance = sum((x - mean) ** 2 for x in returns) / (n - 1)
    return math.sqrt(variance) * math.sqrt(252)


def tie_universe() -> tuple[dict[str, Observations], dict[str, list[int]]]:
    """100 names with an exact tie straddling each leg boundary.

    19 low names, the tied pair P (rotations of one cycle, positions 20 and 21: the long
    boundary), 58 middle names, the tied pair Q (positions 80 and 81: the short boundary), 19 high
    names. The ids of each pair are the opposite of their naive float order, so a float ranking
    would choose the other member at both boundaries.
    """
    closes: dict[str, list[int]] = {}
    for k in range(1, 20):
        closes[f"L{k:02d}"] = W.alternating(REQUIRED_CLOSES, 1000, 1000 + k)
    closes["P1"] = W.cyclic(REQUIRED_CLOSES, [100, 110, 105], 1)  # naive float vol: larger
    closes["P2"] = W.cyclic(REQUIRED_CLOSES, [100, 110, 105], 0)  # naive float vol: smaller
    for index, k in enumerate(range(72, 130), start=1):
        closes[f"M{index:02d}"] = W.alternating(REQUIRED_CLOSES, 1000, 1000 + k)
    closes["Q1"] = W.cyclic(REQUIRED_CLOSES, [200, 230, 180, 210], 0)  # naive float vol: larger
    closes["Q2"] = W.cyclic(REQUIRED_CLOSES, [200, 230, 180, 210], 2)  # naive float vol: smaller
    for k in range(170, 189):
        closes[f"H{k - 169:02d}"] = W.alternating(REQUIRED_CLOSES, 1000, 1000 + k)
    assert len(closes) == 100
    return {name: W.window_observations(series) for name, series in closes.items()}, closes


def test_exact_ties_whose_float_vols_differ_follow_the_id_rule_at_both_boundaries() -> None:
    observations, closes = tie_universe()
    outcome = form(observations, events=None)
    results = {r.security_id: r for r in outcome.results}
    # the construction: exactly equal exact variances ...
    assert results["P1"].variance_sample == results["P2"].variance_sample
    assert results["Q1"].variance_sample == results["Q2"].variance_sample
    # ... whose naive float vols differ in the last bits, in the opposite order of the ids
    assert naive_float_vol(closes["P1"]) > naive_float_vol(closes["P2"])
    assert naive_float_vol(closes["Q1"]) > naive_float_vol(closes["Q2"])
    assert 0 < naive_float_vol(closes["P1"]) - naive_float_vol(closes["P2"]) < 1e-14
    # the reported float vol is derived from the exact variance: equal for equal variance
    assert results["P1"].vol_annualised_float == results["P2"].vol_annualised_float
    assert results["Q1"].vol_annualised_float == results["Q2"].vol_annualised_float
    # D33 / D61: variance ascending, ties by id ascending
    position = {r.id: r.position for r in outcome.rebalance.ranking}
    assert (position["P1"], position["P2"]) == (20, 21)
    assert (position["Q1"], position["Q2"]) == (80, 81)
    winners = outcome.rebalance.winners
    losers = outcome.rebalance.losers
    assert winners is not None
    assert losers is not None
    assert "P1" in winners
    assert "P2" not in winners  # a tie straddling the long boundary loses its LARGEST id
    assert "Q2" in losers
    assert "Q1" not in losers  # a tie straddling the short boundary sends its LARGEST id short
    # the float order would have chosen the other member of each pair
    float_order = sorted(closes, key=lambda name: (naive_float_vol(closes[name]), name))
    assert float_order.index("P2") < float_order.index("P1")
    assert float_order.index("Q2") < float_order.index("Q1")
    assert "P2" in float_order[:20]
    assert "Q1" in float_order[-20:]


def test_ties_are_decided_for_every_input_order() -> None:
    observations, _ = tie_universe()
    reference = form(observations, events=None)
    names = list(observations)
    for ordering in (sorted(names), sorted(names, reverse=True)):
        outcome = form(observations, ordering, events=None)
        assert outcome == reference


def test_all_zero_vol_names_tie_and_are_ranked_by_id() -> None:
    """P-L11: -0 equals 0; 100 genuine constant-close names tie exactly and break by id."""
    numbers = list(range(1, 101))
    random.Random("zero-vol").shuffle(numbers)  # noqa: S311
    observations = {
        f"Z{i:03d}": W.window_observations([100 + i] * REQUIRED_CLOSES) for i in numbers
    }
    outcome = form(observations, events=None)
    assert all(r.variance_sample == 0 for r in outcome.results)
    assert all(r.vol_annualised_float == 0.0 for r in outcome.results)
    assert [r.id for r in outcome.rebalance.ranking] == [f"Z{i:03d}" for i in range(1, 101)]
    assert outcome.rebalance.winners == tuple(f"Z{i:03d}" for i in range(1, 21))
    assert outcome.rebalance.losers == tuple(f"Z{i:03d}" for i in range(81, 101))


# --------------------------------------------------------------------------- strict results API


def hand_result(
    name: str,
    variance: Fraction = Fraction(3, 100),
    *,
    gap: int = GAP,
    formation: date = F1,
) -> LowVolResult:
    return LowVolResult(
        security_id=name,
        formation_session=formation,
        anchor_session=date(2023, 1, 30),
        first_return_session=date(2023, 1, 31),
        max_gap_sessions=gap,
        status=LowVolStatus.ELIGIBLE,
        reason_code=None,
        details=(),
        valid_observation_count=252,
        invalid_return_count=0,
        gap_runs=(),
        longest_gap_sessions=0,
        mean_return=Fraction(0),
        sum_squared_deviations=variance * 251,
        variance_sample=variance,
    )


def from_results(results: list[Any], ids: list[str], **kwargs: Any) -> LowVolFormation:
    options: dict[str, Any] = {"max_gap_sessions": GAP}
    if "gate" not in kwargs and "synthetic" not in kwargs:
        options["synthetic"] = True
    options.update(kwargs)
    return form_lowvol_portfolio_from_results(results, ids, FM, **options)


def test_results_api_ranks_on_the_exact_variance_with_ties_by_id() -> None:
    """Pairs of equal exact variances; the id order inside a pair is the opposite of the input."""
    numbers = list(range(1, 101))
    results = [hand_result(f"R{n:03d}", Fraction((n + 1) // 2, 1000)) for n in reversed(numbers)]
    ids = [r.security_id for r in results]
    outcome = from_results(results, ids)
    assert outcome.eligible_count == 100
    expected = sorted(ids, key=lambda i: (Fraction((int(i[1:]) + 1) // 2, 1000), i))
    assert [r.id for r in outcome.rebalance.ranking] == expected
    assert outcome.rebalance.ranking[0].id == "R001"  # tie (R001, R002): smaller id first
    assert [r.security_id for r in outcome.results] == sorted(ids)
    assert outcome.rebalance.status is RebalanceStatus.AVAILABLE


def test_results_api_accepts_an_excluded_result() -> None:
    excluded = LowVolResult(
        security_id="E",
        formation_session=F1,
        anchor_session=date(2023, 1, 30),
        first_return_session=date(2023, 1, 31),
        max_gap_sessions=GAP,
        status=LowVolStatus.EXCLUDED,
        reason_code=MissingReason.OUTAGE,
        details=(LowVolDetail.MAX_GAP_EXCEEDED,),
        valid_observation_count=246,
        invalid_return_count=6,
        gap_runs=(GapRun(date(2023, 6, 1), date(2023, 6, 8), 6),),
        longest_gap_sessions=6,
        mean_return=None,
        sum_squared_deviations=None,
        variance_sample=None,
    )
    outcome = from_results([hand_result("A"), excluded], ["A", "E"])
    assert outcome.universe_count == 2
    assert outcome.eligible_count == 1
    assert [e.security_id for e in outcome.signal_exclusions] == ["E"]


@pytest.mark.parametrize(
    "case",
    [
        "missing_result",
        "stray_result",
        "duplicate_result",
        "formation_mismatch",
        "gap_mismatch",
        "not_a_result",
        "screened_id_with_result",
    ],
)
def test_results_api_is_strict(case: str) -> None:
    results: list[Any] = [hand_result("A"), hand_result("B")]
    ids = ["A", "B"]
    kwargs: dict[str, Any] = {}
    if case == "missing_result":
        ids = ["A", "B", "C"]
    elif case == "stray_result":
        results.append(hand_result("C"))
    elif case == "duplicate_result":
        results.append(hand_result("A"))
    elif case == "formation_mismatch":
        results[1] = hand_result("B", formation=date(2024, 2, 29))
    elif case == "gap_mismatch":
        results[1] = hand_result("B", gap=2)
    elif case == "not_a_result":
        results[1] = "B"
    else:
        kwargs["gate"] = gate_of(
            ids, {"B": ExclusionRecord(PreExclusionReason.PRICE_BELOW_MIN)}
        )  # B is screened, so a result for B is a stray
    with pytest.raises(FactorError) as excinfo:
        from_results(results, ids, **kwargs)
    assert excinfo.value.code is FactorErrorCode.SCHEMA_ERROR


def test_results_api_rechecks_each_results_window_against_the_calendar() -> None:
    """Review m3: anchor and first return session must equal ``lowvol_window(session)`` (D38)."""
    good = hand_result("B")
    window = lowvol_window(F1)
    assert (good.anchor_session, good.first_return_session) == (
        window.anchor_session,
        window.return_sessions[0],
    )
    from_results([hand_result("A"), good], ["A", "B"])
    wrong_anchor = dataclasses.replace(good, anchor_session=date(2023, 1, 27))  # one session early
    wrong_first = dataclasses.replace(good, first_return_session=date(2023, 2, 1))  # one late
    for tampered in (wrong_anchor, wrong_first):
        with pytest.raises(FactorError) as excinfo:
            from_results([hand_result("A"), tampered], ["A", "B"])
        assert excinfo.value.code is FactorErrorCode.SCHEMA_ERROR
        assert "window" in str(excinfo.value)
    # a result of the right window for ANOTHER month passes only for that month (F2 = 2024-02-29:
    # anchor 2023-02-28, first return session 2023-03-01, design section 3.2)
    f2 = dataclasses.replace(
        good,
        formation_session=date(2024, 2, 29),
        anchor_session=date(2023, 2, 28),
        first_return_session=date(2023, 3, 1),
    )
    form_lowvol_portfolio_from_results([f2], ["B"], FM + 1, max_gap_sessions=GAP, synthetic=True)
    with pytest.raises(FactorError):  # the January window is not the February window
        form_lowvol_portfolio_from_results(
            [dataclasses.replace(f2, anchor_session=date(2023, 1, 30))],
            ["B"],
            FM + 1,
            max_gap_sessions=GAP,
            synthetic=True,
        )


def test_results_api_rechecks_the_statistics_of_a_stored_result() -> None:
    """Review m3: a result altered after construction (the dataclass is frozen, but not sealed)
    is caught again where it is ranked: variance = ssd/(n-1), ssd >= 0, mean above -1."""
    for field, value in (
        ("variance_sample", Fraction(9, 100)),  # no longer ssd/(n-1)
        ("sum_squared_deviations", Fraction(-1)),  # negative sum of squares
        ("mean_return", Fraction(-1)),  # a mean of daily total returns is above -1
        ("mean_return", None),  # an eligible result needs its mean
        ("valid_observation_count", 251),  # counts no longer cover the 252 slots
    ):
        tampered = hand_result("B")
        object.__setattr__(tampered, field, value)
        with pytest.raises(FactorError) as excinfo:
            tampered.validate()
        assert excinfo.value.code is FactorErrorCode.SCHEMA_ERROR
        with pytest.raises(FactorError) as excinfo2:
            from_results([hand_result("A"), tampered], ["A", "B"])
        assert excinfo2.value.code is FactorErrorCode.SCHEMA_ERROR
    hand_result("B").validate()  # an untouched result passes


def test_results_api_requires_the_gap_and_the_gate() -> None:
    with pytest.raises(FactorError) as excinfo:
        from_results([], [], max_gap_sessions=None)
    assert excinfo.value.code is FactorErrorCode.MAX_GAP_SESSIONS_NOT_SPECIFIED
    with pytest.raises(FactorError) as excinfo:
        from_results([], [], synthetic=False)
    assert excinfo.value.code is FactorErrorCode.WP8_GATE_REQUIRED
    with pytest.raises(FactorError) as excinfo2:
        from_results([], [], gate={})
    assert excinfo2.value.code is FactorErrorCode.WP8_GATE_REQUIRED


def test_bars_and_results_apis_agree(world: dict[str, Observations]) -> None:
    window_ids = sorted(world)
    results = [
        compute_lowvol(
            name,
            world[name],
            F1,
            max_gap_sessions=GAP,
            price_basis=W.BASIS,
            terminal_events=EVENTS.get(name, ()),
        )
        for name in window_ids
    ]
    assert from_results(results, window_ids) == form(world)
