"""WP9 determinism: identical outputs on repeated runs and under input permutation (plan section 6).

"Nondeterminism is a defect." The output of a formation (signals, exclusions with reasons, counts,
ranking, legs, weights, frozen targets) is rendered canonically and hashed with SHA-256. The hash is
the same (a) on a second run in the same process, (b) in fresh interpreters started with different
``PYTHONHASHSEED`` values (a dependence on set or dict ordering of hashed strings would show up),
(c) when the security order, the history mapping order and the order of every month mapping are
shuffled. Hypothesis uses ``derandomize=True``; worlds are pure functions of an integer seed.
"""

# ruff: noqa: S311 - seeded random.Random generates synthetic test data only (reproducible, not security)

from __future__ import annotations

import importlib.util
import os
import random
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aiquant.factors.portfolios import (
    NO_WP8_SCREENS_SYNTHETIC_ONLY,
    PortfolioLabel,
    form_rebalance,
    freeze_targets,
)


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
PROPERTY = settings(derandomize=True, deadline=None, max_examples=30)
SEEDS = st.integers(min_value=0, max_value=2**32 - 1)
SCRIPT = Path(__file__).with_name("wp9_world.py")


def _shuffled(histories: dict[str, dict[int, Any]], seed: int) -> dict[str, dict[int, Any]]:
    """Same content, every mapping rebuilt in a seeded random insertion order."""
    rng = random.Random(f"shuffle-{seed}")
    names = list(histories)
    rng.shuffle(names)
    out: dict[str, dict[int, Any]] = {}
    for name in names:
        months = list(histories[name])
        rng.shuffle(months)
        out[name] = {m: histories[name][m] for m in months}
    return out


@pytest.mark.parametrize("floats", [False, True])
@pytest.mark.parametrize("seed", [0, 1, 2, 3, 4, 5, 6, 7])
def test_running_twice_gives_the_same_canonical_hash(seed: int, floats: bool) -> None:
    first = W.world_hash(seed, floats=floats)
    second = W.world_hash(seed, floats=floats)
    assert first == second
    assert len(first) == 64


def test_different_worlds_give_different_hashes() -> None:
    """The hash is not constant (a vacuous determinism check would pass with a constant)."""
    assert len({W.world_hash(seed) for seed in range(6)}) == 6


@pytest.mark.parametrize("floats", [False, True])
def test_hash_is_identical_across_interpreters_with_different_hash_seeds(floats: bool) -> None:
    """Fresh interpreters with PYTHONHASHSEED 0, 1 and 4242 reproduce the in-process hash."""
    expected = W.world_hash(11, floats=floats)
    for hash_seed in ("0", "1", "4242"):
        env = {**os.environ, "PYTHONHASHSEED": hash_seed}
        done = subprocess.run(  # noqa: S603 - fixed argv, our own script, no shell
            [sys.executable, str(SCRIPT), "11", "float" if floats else "exact"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=300,
        )
        assert done.stdout.strip() == expected, f"PYTHONHASHSEED={hash_seed}"


@PROPERTY
@given(seed=SEEDS, offset=st.integers(min_value=-3, max_value=2))
def test_input_permutation_gives_the_identical_ranking_and_hash(seed: int, offset: int) -> None:
    """Shuffled security order (universe ids, histories, month mappings): identical output."""
    f = F + offset
    ids, returns = W.make_returns(seed)
    histories = W.make_histories(seed, returns)
    reference = W.form(histories, ids, f)
    reordered_ids = list(ids)
    random.Random(f"ids-{seed}").shuffle(reordered_ids)
    permuted = W.form(_shuffled(histories, seed), reordered_ids, f)
    assert permuted == reference
    assert [(r.position, r.id) for r in permuted.rebalance.ranking] == [
        (r.position, r.id) for r in reference.rebalance.ranking
    ]
    assert permuted.rebalance.winners == reference.rebalance.winners
    assert permuted.rebalance.losers == reference.rebalance.losers
    assert W.canonical_hash(permuted) == W.canonical_hash(reference)


@settings(derandomize=True, deadline=None, max_examples=12)
@given(seed=SEEDS)
def test_input_permutation_invariance_on_the_float64_statistics_path(seed: int) -> None:
    """The float64 path (statistics only, D53) is also order independent: same signals."""
    ids, returns = W.make_returns(seed)
    histories = W.to_float(W.make_histories(seed, returns))
    reference = W.signal_stats(histories, ids, F)
    reordered_ids = list(reversed(ids))
    permuted = W.signal_stats(_shuffled(histories, seed), reordered_ids, F)
    assert permuted == reference
    assert W.canonical_signals(permuted) == W.canonical_signals(reference)


@PROPERTY
@given(seed=SEEDS)
def test_signal_mapping_order_never_changes_the_rebalance_or_the_targets(seed: int) -> None:
    ids, returns = W.make_returns(seed)
    formation = W.form(W.make_histories(seed, returns), ids, F)
    signals = {s.security_id: s.signal for s in formation.signals if s.signal is not None}
    names = list(signals)
    random.Random(f"signals-{seed}").shuffle(names)
    shuffled = {name: signals[name] for name in names}
    a = form_rebalance(signals, universe_count=len(ids), pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY)
    b = form_rebalance(
        shuffled, universe_count=len(ids), pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    assert a == b
    if a.available:
        for label in PortfolioLabel:
            assert freeze_targets(a, formation_month=F, label=label) == freeze_targets(
                b, formation_month=F, label=label
            )


def test_all_equal_signals_are_ordered_by_id_whatever_the_input_order() -> None:
    names = [f"S{i:03d}" for i in range(1, 121)]
    from fractions import Fraction

    for seed in range(5):
        order = list(names)
        random.Random(seed).shuffle(order)
        outcome = form_rebalance(
            dict.fromkeys(order, Fraction(1, 3)),
            universe_count=120,
            pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY,
        )
        assert [r.id for r in outcome.ranking] == names
        assert outcome.winners == tuple(names[:24])
        assert outcome.losers == tuple(names[-24:])
