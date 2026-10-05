"""WP9 pipeline-level look-ahead tests: PREFIX versus FULL ([G p.27]) and future perturbation.

[G p.8]: the signal at a formation date uses only information available at that close. [G p.27]
(plan section 6): a result computed at date d from the full dataset must equal the result computed
from the dataset truncated to month-ends <= d, and appending any future months changes nothing at d.
Checked for the whole formation (signals, eligibility, exclusions, counts, ranking, legs, weights,
frozen targets), on exact ``Fraction`` and on float64 inputs. Hypothesis runs with
``derandomize=True``: the examples are the same on every run; a world is a pure function of the
drawn integer seed (``wp9_world.py``).
"""

# ruff: noqa: S311 - seeded random.Random generates synthetic test data only (reproducible, not security)

from __future__ import annotations

import importlib.util
import random
import sys
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aiquant.factors.momentum import MissingMonth
from aiquant.factors.portfolios import PortfolioLabel, freeze_targets
from aiquant.storage.reasons import MissingReason


def _load_world() -> ModuleType:
    path = Path(__file__).with_name("wp9_world.py")
    spec = importlib.util.spec_from_file_location("wp9_world", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["wp9_world"] = module
    spec.loader.exec_module(module)
    return module


W = _load_world()
F: int = W.F
PROPERTY = settings(derandomize=True, deadline=None, max_examples=40)
SEEDS = st.integers(min_value=0, max_value=2**32 - 1)
OFFSETS = st.integers(min_value=-3, max_value=2)  # formation months F-3 .. F+2


def _targets(formation: Any) -> dict[str, Any]:
    """Frozen targets of both labels (typed WP3 targets), or ``{}`` for an unavailable rebalance."""
    if not formation.rebalance.available:
        return {}
    return {
        label.value: freeze_targets(
            formation.rebalance,
            formation_month=formation.formation_month,
            label=label,
            synthetic=True,
        ).wp3_target(synthetic=True)
        for label in PortfolioLabel
    }


def _extreme_future(histories: dict[str, dict[int, Any]], f: int, seed: int) -> dict[str, Any]:
    """Histories with arbitrary future months (extreme, gaps, absent) appended after ``f``."""
    rng = random.Random(f"future-{seed}")
    out: dict[str, dict[int, Any]] = {}
    for name, history in W.prefix(histories, f).items():
        series = dict(history)
        for month in range(f + 1, W.END + 4):
            pick = rng.random()
            if pick < 0.25:
                series[month] = Fraction(10**12)
            elif pick < 0.5:
                series[month] = Fraction(1, 10**12)
            elif pick < 0.65:
                series[month] = MissingMonth(rng.choice(W.REASONS))
            elif pick < 0.8:
                continue  # absent
            else:
                series[month] = Fraction(rng.randint(1, 10**6), rng.randint(1, 997))
        out[name] = series
    return out


@PROPERTY
@given(seed=SEEDS, offset=OFFSETS)
def test_prefix_equals_full_for_the_whole_pipeline_exact(seed: int, offset: int) -> None:
    """Full dataset, truncated dataset and truncated + extreme appended future give one result."""
    f = F + offset
    ids, returns = W.make_returns(seed)
    full = W.make_histories(seed, returns)
    from_full = W.form(full, ids, f)
    from_prefix = W.form(W.prefix(full, f), ids, f)
    from_extreme = W.form(_extreme_future(full, f, seed), ids, f)
    assert from_full == from_prefix == from_extreme
    assert W.canonical_hash(from_full) == W.canonical_hash(from_prefix)
    assert W.canonical_hash(from_full) == W.canonical_hash(from_extreme)
    assert _targets(from_full) == _targets(from_prefix) == _targets(from_extreme)


@settings(derandomize=True, deadline=None, max_examples=15)
@given(seed=SEEDS, offset=OFFSETS)
def test_prefix_equals_full_for_the_signals_on_the_float64_statistics_path(
    seed: int, offset: int
) -> None:
    """Float64 is statistics only (D53: it cannot form a portfolio) but must not look ahead."""
    f = F + offset
    ids, returns = W.make_returns(seed)
    full = W.to_float(W.make_histories(seed, returns))
    from_full = W.signal_stats(full, ids, f)
    from_prefix = W.signal_stats(W.prefix(full, f), ids, f)
    future = {
        name: {
            **history,
            **{m: (1e300 if m % 2 else 1e-300) for m in range(f + 1, W.END + 4)},
        }
        for name, history in W.prefix(full, f).items()
    }
    from_extreme = W.signal_stats(future, ids, f)
    assert from_full == from_prefix == from_extreme
    assert W.canonical_signals(from_full) == W.canonical_signals(from_extreme)


@PROPERTY
@given(seed=SEEDS, offset=OFFSETS)
def test_changing_any_return_after_the_formation_close_changes_nothing(
    seed: int, offset: int
) -> None:
    """Returns dated after the formation close (months f+1...) never reach signal, eligibility,
    ranking, legs or targets at that formation: the perturbed TR levels differ only after f."""
    f = F + offset
    ids, returns = W.make_returns(seed)
    perturbed_returns = W.perturb_after(returns, f, seed)
    assert perturbed_returns != returns  # the perturbation is not vacuous
    base = W.form(W.make_histories(seed, returns), ids, f)
    changed = W.form(W.make_histories(seed, perturbed_returns), ids, f)
    assert [s.signal for s in changed.signals] == [s.signal for s in base.signals]
    assert [s.eligible for s in changed.signals] == [s.eligible for s in base.signals]
    assert [(r.id, r.position, r.leg) for r in changed.rebalance.ranking] == [
        (r.id, r.position, r.leg) for r in base.rebalance.ranking
    ]
    assert changed.rebalance.winners == base.rebalance.winners
    assert changed.rebalance.losers == base.rebalance.losers
    assert changed == base
    assert _targets(changed) == _targets(base)


def test_the_worlds_exercise_ties_exclusions_and_available_rebalances() -> None:
    """Guard against a vacuous property: ties, exclusions and legs are really present."""
    available = excluded = ties = 0
    for seed in range(20):
        ids, returns = W.make_returns(seed)
        formation = W.form(W.make_histories(seed, returns), ids, F)
        available += formation.rebalance.available
        excluded += len(formation.exclusions)
        values = [s.signal for s in formation.signals if s.signal is not None]
        ties += len(values) - len(set(values))
    assert available >= 15  # most worlds form a rebalance, a few are unavailable
    assert excluded > 0
    assert ties > 0


def test_the_prefix_property_is_sensitive_to_a_change_inside_the_window() -> None:
    """Harness self-check: a perturbation at month f-1 (t-2, inside the window) is detected."""
    seed = 20241
    ids, returns = W.make_returns(seed)
    base = W.form(W.make_histories(seed, returns), ids, F)
    victim = base.rebalance.ranking[0].id  # a winner
    altered = {name: dict(series) for name, series in returns.items()}
    altered[victim][F - 1] = Fraction(-99, 100)  # the return of month t-2
    result = W.form(W.make_histories(seed, altered), ids, F)
    assert result != base
    before = next(s for s in base.signals if s.security_id == victim)
    after = next(s for s in result.signals if s.security_id == victim)
    assert after.signal != before.signal or not after.eligible


def test_prefix_equals_full_when_the_future_is_missing_everywhere() -> None:
    """Dropping every month after f is the same as marking every later month missing."""
    seed = 7
    ids, returns = W.make_returns(seed)
    full = W.make_histories(seed, returns)
    f = F
    gaps = {
        name: {
            **{m: v for m, v in history.items() if m <= f},
            **{m: MissingMonth(MissingReason.OUTAGE) for m in range(f + 1, W.END + 1)},
        }
        for name, history in full.items()
    }
    assert W.form(gaps, ids, f) == W.form(W.prefix(full, f), ids, f)


@pytest.mark.parametrize("offset", [-3, -2, -1, 0, 1, 2])
def test_each_formation_of_a_fixed_world_reads_only_its_own_prefix(offset: int) -> None:
    """Deterministic (non-hypothesis) companion on one fixed world, every formation month."""
    seed = 123456
    f = F + offset
    ids, returns = W.make_returns(seed)
    full = W.make_histories(seed, returns)
    assert W.form(full, ids, f) == W.form(W.prefix(full, f), ids, f)
