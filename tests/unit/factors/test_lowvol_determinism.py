"""WP10 determinism: identical outputs on repeated runs and under input permutation (section 6).

"Nondeterminism is a defect." The output of a formation (results with reasons, counts, ranking,
legs, weights, frozen targets) is rendered canonically and hashed with SHA-256. The hash is the
same (a) on a second run in the same process, (b) in fresh interpreters started with different
``PYTHONHASHSEED`` values (a dependence on set or dict ordering of hashed strings would show up),
(c) when the security order and every mapping order are shuffled. Worlds are pure functions of an
integer seed (``random.Random``, no clock, no global state).
"""

from __future__ import annotations

import importlib.util
import os
import random
import subprocess
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aiquant.factors.lowvol import CloseObservation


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
SCRIPT = Path(__file__).with_name("wp10_world.py")
PROPERTY = settings(derandomize=True, deadline=None, max_examples=6)
SEEDS = st.integers(min_value=0, max_value=2**32 - 1)


@pytest.mark.parametrize("seed", [0, 1])
def test_running_twice_gives_the_same_canonical_hash(seed: int) -> None:
    first = W.world_hash(seed)
    second = W.world_hash(seed)
    assert first == second
    assert len(first) == 64


def test_different_worlds_give_different_hashes() -> None:
    """The hash is not constant (a vacuous determinism check would pass with a constant)."""
    assert len({W.world_hash(seed) for seed in range(3)}) == 3


def test_hash_depends_on_the_data_not_only_on_the_structure() -> None:
    """One changed close inside the window changes the hash; one outside the window does not."""
    world = W.make_world(2)
    formation = W.form(world)
    reference = W.canonical_hash(formation)
    window = W.window_of()
    inside = window.return_sessions[100]
    outside = date(2024, 3, 20)  # after the formation close 2024-01-31
    eligible = {r.security_id for r in formation.results if r.eligible}
    name = next(
        n
        for n in world.ids
        if n in eligible
        and world.observations[n][inside].close_split_adjusted is not None
        and not world.observations[n][inside].stale
    )
    for session, changes in ((inside, True), (outside, False)):
        series = dict(world.observations[name])
        observation = series[session]
        close = observation.close_split_adjusted
        series[session] = CloseObservation(
            session,
            None if close is None else close + 1,
            stale=observation.stale and close is not None,
            missing_reason=observation.missing_reason,
            dividend_split_adjusted=observation.dividend_split_adjusted,
        )
        changed = W.World(world.ids, {**world.observations, name: series}, world.terminal_events)
        assert (W.canonical_hash(W.form(changed)) != reference) is changes


def test_hash_is_identical_across_interpreters_with_different_hash_seeds() -> None:
    """Fresh interpreters with PYTHONHASHSEED 0, 1 and 4242 reproduce the in-process hash."""
    expected = W.world_hash(11)
    for hash_seed in ("0", "1", "4242"):
        env = {**os.environ, "PYTHONHASHSEED": hash_seed}
        done = subprocess.run(  # noqa: S603 - fixed argv, our own script, no shell
            [sys.executable, str(SCRIPT), "11"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=300,
        )
        assert done.stdout.strip() == expected, f"PYTHONHASHSEED={hash_seed}"


@PROPERTY
@given(seed=SEEDS)
def test_shuffled_inputs_give_the_identical_hash(seed: int) -> None:
    world = W.make_world(seed)
    reference = W.canonical_hash(W.form(world))
    rng = random.Random(f"order-{seed}")  # noqa: S311 - synthetic data, seeded
    ids = list(world.ids)
    rng.shuffle(ids)
    observations: dict[str, dict[date, CloseObservation]] = {}
    for name in rng.sample(list(world.observations), len(world.observations)):
        sessions = list(world.observations[name])
        rng.shuffle(sessions)
        observations[name] = {s: world.observations[name][s] for s in sessions}
    shuffled = W.World(ids, observations, world.terminal_events)
    assert W.canonical_hash(W.form(shuffled)) == reference
