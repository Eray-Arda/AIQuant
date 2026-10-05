"""WP10 hypothesis properties (``derandomize=True``): the plan section 6 invariants for low vol.

* prefix versus full history: removing every observation after the formation close changes nothing;
* forward-vol leakage: replacing everything after the formation close with garbage changes nothing,
  and a guarded mapping proves nothing after the close (and nothing outside the window) is read;
* permutation invariance of ranking, legs, weights and counts (input order never matters);
* the slot, gap and exclusion logic equals an independent model written on flag strings;
* the value of a stale close and the price scale of a name never matter;
* ranking structure, exact variance identity and annualisation on random worlds.
"""

from __future__ import annotations

import importlib.util
import math
import random
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path
from types import ModuleType

from hypothesis import given, settings
from hypothesis import strategies as st

from aiquant.factors.lowvol import (
    REQUIRED_CLOSES,
    CloseObservation,
    LowVolFormation,
    LowVolStatus,
    TerminalEventRecord,
    compute_lowvol,
    form_lowvol_portfolio,
    sample_variance_exact,
)
from aiquant.factors.portfolios import NO_WP8_SCREENS_SYNTHETIC_ONLY, LegName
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
FM: int = W.FM
LIGHT = settings(derandomize=True, deadline=None, max_examples=80)
WORLD = settings(derandomize=True, deadline=None, max_examples=6)
SEEDS = st.integers(min_value=0, max_value=2**32 - 1)
OFFSETS = st.integers(min_value=-1, max_value=1)


def session_of(month_offset: int) -> date:
    return date(2023, 12, 29) if month_offset == -1 else (W.F1 if month_offset == 0 else W.F2)


def prefix_of(world: ModuleType, formation: date) -> ModuleType:
    """The same world with every observation after the formation close removed."""
    observations = {
        name: {s: o for s, o in series.items() if s <= formation}
        for name, series in world.observations.items()
    }
    return W.World(world.ids, observations, world.terminal_events)


def garbage_after(world: ModuleType, formation: date, seed: int) -> ModuleType:
    """The same world with every observation after the formation close replaced by garbage."""
    rng = random.Random(f"garbage-{seed}")  # noqa: S311 - synthetic data, seeded
    observations: dict[str, dict[date, CloseObservation]] = {}
    for name, series in world.observations.items():
        out: dict[date, CloseObservation] = {}
        for session, obs in series.items():
            if session <= formation:
                out[session] = obs
                continue
            pick = rng.random()
            if pick < 0.25:
                out[session] = CloseObservation(session, None, missing_reason=rng.choice(W.REASONS))
            elif pick < 0.45:
                out[session] = CloseObservation(
                    session, Fraction(rng.randint(1, 10**9)), stale=True
                )
            else:
                out[session] = CloseObservation(
                    session,
                    Fraction(rng.choice((1, 10**7, 3, 10**9)), rng.randint(1, 7)),
                    dividend_split_adjusted=Fraction(rng.randint(0, 10**6)),
                )
        observations[name] = out
    events = {name: list(items) for name, items in world.terminal_events.items()}
    for name in rng.sample(world.ids, 10):  # events known only after the close: invisible
        late = TerminalEventRecord(
            date(2024, 3, rng.randint(1, 28)), None if rng.random() < 0.5 else Fraction(7)
        )
        events.setdefault(name, []).append(late)
    return W.World(world.ids, observations, events)


# --------------------------------------------------------------------------- no look-ahead


@WORLD
@given(seed=SEEDS, offset=OFFSETS)
def test_prefix_of_the_history_gives_the_identical_formation(seed: int, offset: int) -> None:
    world = W.make_world(seed)
    formation = session_of(offset)
    assert W.form(prefix_of(world, formation), FM + offset) == W.form(world, FM + offset)


@WORLD
@given(seed=SEEDS, offset=OFFSETS)
def test_forward_vol_leakage_trap_future_garbage_changes_nothing(seed: int, offset: int) -> None:
    """Future returns injected after the formation date must not change the signal."""
    world = W.make_world(seed)
    formation = session_of(offset)
    reference = W.form(world, FM + offset)
    spoiled = garbage_after(world, formation, seed)
    assert W.form(spoiled, FM + offset) == reference
    assert W.canonical_hash(W.form(spoiled, FM + offset)) == W.canonical_hash(reference)


@WORLD
@given(seed=SEEDS, offset=OFFSETS)
def test_nothing_after_the_close_or_before_the_anchor_is_ever_looked_up(
    seed: int, offset: int
) -> None:
    world = W.make_world(seed)
    formation = session_of(offset)
    guarded = {
        name: W.GuardedObservations(series, formation)
        for name, series in world.observations.items()
    }
    guarded_world = W.World(world.ids, guarded, world.terminal_events)  # type: ignore[arg-type]
    assert W.form(guarded_world, FM + offset) == W.form(world, FM + offset)
    window = set(W.window_of(formation).sessions)
    for series in guarded.values():
        assert set(series.lookups) <= window
        assert len(series.lookups) == REQUIRED_CLOSES


# --------------------------------------------------------------------------- permutation


@WORLD
@given(seed=SEEDS, offset=OFFSETS)
def test_input_permutation_gives_the_identical_ranking_and_hash(seed: int, offset: int) -> None:
    world = W.make_world(seed)
    reference = W.form(world, FM + offset)
    rng = random.Random(f"permute-{seed}")  # noqa: S311 - synthetic data, seeded
    ids = list(world.ids)
    rng.shuffle(ids)
    shuffled_obs: dict[str, dict[date, CloseObservation]] = {}
    for name in rng.sample(list(world.observations), len(world.observations)):
        dates = list(world.observations[name])
        rng.shuffle(dates)
        shuffled_obs[name] = {d: world.observations[name][d] for d in dates}
    permuted = W.form(W.World(ids, shuffled_obs, world.terminal_events), FM + offset)
    assert permuted == reference
    assert [(r.position, r.id) for r in permuted.rebalance.ranking] == [
        (r.position, r.id) for r in reference.rebalance.ranking
    ]
    assert permuted.rebalance.winners == reference.rebalance.winners
    assert permuted.rebalance.losers == reference.rebalance.losers
    assert W.canonical_hash(permuted) == W.canonical_hash(reference)


# --------------------------------------------------------------------------- independent model


@st.composite
def flagged_series(draw: st.DrawFn) -> tuple[str, dict[int, MissingReason], bool, int]:
    """A 253-character flag string built from up to six runs, per-run missing reasons, a terminal
    flag and a maximum gap."""
    flags = ["."] * REQUIRED_CLOSES
    reasons: dict[int, MissingReason] = {}
    for _ in range(draw(st.integers(min_value=0, max_value=6))):
        start = draw(st.integers(min_value=0, max_value=REQUIRED_CLOSES - 1))
        length = draw(st.integers(min_value=1, max_value=9))
        kind = draw(st.sampled_from("SM"))
        reason = draw(st.sampled_from((*W.MISSING_CHOICES, MissingReason.PRE_LISTING)))
        for index in range(start, min(REQUIRED_CLOSES, start + length)):
            flags[index] = kind
            reasons[index] = reason
    terminal = draw(st.booleans())
    gap = draw(st.integers(min_value=0, max_value=8))
    return "".join(flags), reasons, terminal, gap


def model_reason(flags: str, reasons: dict[int, MissingReason]) -> MissingReason | None:
    """Reason of the earliest invalid slot, written on flag strings only (P-L3, P-L7)."""

    def close_reason(index: int) -> MissingReason:
        return MissingReason.NO_TRADE if flags[index] == "S" else reasons[index]

    for i in range(1, REQUIRED_CLOSES):
        if flags[i - 1] != ".":
            return close_reason(i - 1)  # the earlier invalid close of the pair
        if flags[i] != ".":
            return close_reason(i)
    return None


@LIGHT
@given(case=flagged_series())
def test_slots_gaps_and_exclusions_equal_the_independent_model(
    case: tuple[str, dict[int, MissingReason], bool, int],
) -> None:
    flags, reasons, terminal, gap = case
    sessions = W.window_of().sessions
    closes, _ = W.with_flags(
        W.alternating(REQUIRED_CLOSES), {i: c for i, c in enumerate(flags) if c != "."}
    )
    missing = {sessions[i]: r for i, r in reasons.items() if flags[i] == "M"}
    observations = W.window_observations(closes, flags, missing_reasons=missing)
    events = [TerminalEventRecord(W.F1)] if terminal else []
    result = compute_lowvol(
        "X",
        observations,
        W.F1,
        max_gap_sessions=gap,
        price_basis=W.BASIS,
        terminal_events=events,
    )
    model = W.reference_slots(flags, gap, terminal=terminal)
    assert result.valid_observation_count == model.valid_count
    assert result.invalid_return_count == model.invalid_count
    assert tuple(g.length for g in result.gap_runs) == model.runs
    assert result.longest_gap_sessions == model.longest
    assert tuple(d.value for d in result.details) == model.details
    assert (result.status is LowVolStatus.EXCLUDED) == bool(model.details)
    if model.details:
        expected = MissingReason.TERMINATED if terminal else model_reason(flags, reasons)
        assert result.reason_code is expected
        assert result.variance_sample is None  # missing is never zero
    else:
        assert result.reason_code is None
        assert result.variance_sample is not None
    assert result.valid_observation_count + result.invalid_return_count == 252
    assert sum(g.length for g in result.gap_runs) == result.invalid_return_count


@LIGHT
@given(case=flagged_series(), data=st.data())
def test_the_value_of_a_stale_close_never_matters(
    case: tuple[str, dict[int, MissingReason], bool, int], data: st.DataObject
) -> None:
    flags, reasons, _terminal, gap = case
    sessions = W.window_of().sessions
    closes, _ = W.with_flags(
        W.alternating(REQUIRED_CLOSES), {i: c for i, c in enumerate(flags) if c != "."}
    )
    missing = {sessions[i]: r for i, r in reasons.items() if flags[i] == "M"}
    base = W.window_observations(closes, flags, missing_reasons=missing)
    tampered = dict(base)
    for index, flag in enumerate(flags):
        if flag == "S":
            value = data.draw(st.integers(min_value=1, max_value=10**6))
            tampered[sessions[index]] = CloseObservation(
                sessions[index], Fraction(value), stale=True
            )
    first = compute_lowvol("X", base, W.F1, max_gap_sessions=gap, price_basis=W.BASIS)
    second = compute_lowvol("X", tampered, W.F1, max_gap_sessions=gap, price_basis=W.BASIS)
    assert first == second


@LIGHT
@given(
    amplitude=st.integers(min_value=1, max_value=400),
    scale=st.fractions(min_value=Fraction(1, 1000), max_value=1000),
)
def test_price_scale_never_matters(amplitude: int, scale: Fraction) -> None:
    """Returns are scale free: closes and dividends times one constant give the same result."""
    closes = W.alternating(REQUIRED_CLOSES, 1000, 1000 + amplitude)
    ex_date = W.window_of().sessions[40]
    base = W.window_observations(closes, dividends={ex_date: Fraction(3)})
    scaled: dict[date, CloseObservation] = {}
    for session, obs in base.items():
        close = obs.close_split_adjusted
        dividend = obs.dividend_split_adjusted
        scaled[session] = CloseObservation(
            session,
            None if close is None else close * scale,
            dividend_split_adjusted=None if dividend is None else dividend * scale,
        )
    one = compute_lowvol("X", base, W.F1, max_gap_sessions=5, price_basis=W.BASIS)
    two = compute_lowvol("X", scaled, W.F1, max_gap_sessions=5, price_basis=W.BASIS)
    assert one == two


# --------------------------------------------------------------------------- variance and ranking


@LIGHT
@given(
    values=st.lists(
        st.fractions(min_value=Fraction(-99, 100), max_value=5, max_denominator=997),
        min_size=2,
        max_size=60,
    )
)
def test_exact_variance_identity_on_arbitrary_returns(values: list[Fraction]) -> None:
    mean, ssd, variance = sample_variance_exact(values)
    n = len(values)
    centred = sum(((x - mean) ** 2 for x in values), Fraction(0))
    assert ssd == centred
    assert variance == centred / (n - 1)
    assert variance >= 0
    shuffled = list(values)
    random.Random(n).shuffle(shuffled)  # noqa: S311
    assert sample_variance_exact(shuffled) == (mean, ssd, variance)  # order never matters


def check_ranking_structure(formation: LowVolFormation) -> None:
    rebalance = formation.rebalance
    eligible = {r.security_id: r for r in formation.results if r.eligible}
    assert rebalance.eligible_count == len(eligible)
    assert formation.universe_count - formation.eligible_count == len(
        formation.signal_exclusions
    ) + len(formation.screen_exclusions)
    for result in formation.results:
        if result.eligible:
            assert result.variance_sample is not None
            assert result.variance_annualised == 252 * result.variance_sample
            vol = result.vol_annualised_float
            assert vol is not None
            assert math.isclose(vol * vol, float(result.variance_annualised), rel_tol=1e-12)
        else:
            assert result.vol_annualised_float is None
            assert result.signal is None
    if not rebalance.available:
        assert rebalance.ranking == ()
        return
    ranking = rebalance.ranking
    variance_of = {name: r.variance_sample for name, r in eligible.items()}
    expected = sorted(eligible, key=lambda name: (variance_of[name], name))
    assert [r.id for r in ranking] == expected  # variance ascending, ties by id ascending
    k = rebalance.leg_size
    assert k == len(eligible) // 5
    winners = [r.id for r in ranking if r.leg is LegName.WINNER]
    losers = [r.id for r in ranking if r.leg is LegName.LOSER]
    assert winners == expected[:k]
    assert losers == expected[-k:]
    assert (
        max(variance_of[n] for n in winners)
        <= min(  # type: ignore[type-var]
            variance_of[n]
            for n in expected[k:]  # type: ignore[type-var]
        )
    )
    assert (
        min(variance_of[n] for n in losers)
        >= max(  # type: ignore[type-var]
            variance_of[n]
            for n in expected[:-k]  # type: ignore[type-var]
        )
    )


@WORLD
@given(seed=SEEDS, offset=OFFSETS)
def test_ranking_structure_and_counts_on_random_worlds(seed: int, offset: int) -> None:
    check_ranking_structure(W.form(W.make_world(seed), FM + offset))


@WORLD
@given(seed=SEEDS)
def test_worlds_contain_exact_ties_and_both_outcomes_across_seeds(seed: int) -> None:
    """The generated worlds exercise the interesting cases (ties, exclusions): a sanity check on
    the generator so that the properties above are not vacuous."""
    formation = W.form(W.make_world(seed))
    variances = [r.variance_sample for r in formation.results if r.eligible]
    assert len(variances) > 60
    assert len(set(variances)) < len(variances)  # exact variance ties exist (scaled clones)


def test_the_generated_worlds_include_available_and_unavailable_formations() -> None:
    outcomes = {W.form(W.make_world(seed)).rebalance.available for seed in range(8)}
    assert outcomes == {True, False}


def test_form_is_a_pure_function_of_its_inputs() -> None:
    world = W.make_world(5)
    first = form_lowvol_portfolio(
        world.observations,
        world.ids,
        FM,
        max_gap_sessions=5,
        price_basis=W.BASIS,
        pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY,
        terminal_events_by_id=world.terminal_events,
    )
    second = W.form(world)
    assert first == second
