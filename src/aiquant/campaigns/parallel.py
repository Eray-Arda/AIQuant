"""Campaign-level parallelism: a capped pool, and the shared-panel day-chunk path.

Design: ``specs/c6_design.md`` section 8 and ``specs/shared_eval_design.md``. Authority: [G p.25]
(the campaigns are independent, so they are a natural unit of parallelism), [G p.32] ("Measure
memory on a representative slice and **cap concurrent workers**"; "Measure evaluation seconds,
memory peak, failed-job rate and model cost per campaign").

Two modes exist, and the caller's own state decides which one is honest:

1. **The shared-panel day-chunk path** (the campaign evaluator's mode, ``pipeline.py``): one
   evaluation is split into contiguous day chunks over a panel published once in
   ``multiprocessing.shared_memory``; spawned workers attach read-only, so no Python-object panel
   heap is inherited and memory does not grow with the worker count (``specs/shared_eval_design.md``
   §5). This module's fork pool is not used on that path.
2. **The fork pool** (this module; C6's phase driver and every caller without a shared panel):
   ``map_declared`` runs one call per item, with module-level worker functions and plain data.

The rules that keep every path honest:

1. **No inherited writes.** A worker never writes a ledger, registry, budget or file; those stay
   in the parent, in deterministic order.
2. **A worker cap.** ``workers`` is clamped to :data:`MAX_WORKERS`; the cap is a host-local rule
   ([G p.32]), not a statistical threshold, and the effective value is returned so a caller can
   publish it. The user directive of 2026-10-18 (D210) raises it to the host's 12 cores.
3. **Byte-identical output.** Results are re-ordered by the item's declared index (or, for the
   day-chunk path, concatenated in day order), so a parallel result equals the serial one exactly;
   the tests assert it.

The serial path is the default (``workers=1``): it is the reference every parallel path must equal.
"""

from __future__ import annotations

import multiprocessing
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final, TypeVar

__all__ = ["MAX_WORKERS", "ParallelRun", "map_declared", "worker_cap"]

#: The [G p.32] "cap concurrent workers" reading: a host-local ceiling, never a statistical value.
#: The host has 12 cores (the user directive recorded at D210: more cores without more RAM).
MAX_WORKERS: Final[int] = 12

T = TypeVar("T")
R = TypeVar("R")


def worker_cap(workers: int) -> int:
    """Clamp a requested worker count to the declared cap (at least one worker).

    Raises:
        ValueError: the requested count is below one.
    """
    if workers < 1:
        raise ValueError(f"a worker count is at least one, got {workers}")
    return min(workers, MAX_WORKERS)


@dataclass(frozen=True, slots=True)
class ParallelRun:
    """One run of a batch: the results in declared order and how they were produced."""

    results: tuple[Any, ...]
    workers: int
    mode: str


def _serial(function: Callable[[T], R], items: Sequence[T]) -> tuple[R, ...]:
    """The reference path: one call per item, in declared order."""
    return tuple(function(item) for item in items)


def map_declared(
    function: Callable[[T], R],
    items: Sequence[T],
    *,
    workers: int = 1,
    fork: bool = True,
) -> ParallelRun:
    """Run ``function`` over ``items``, serially or through a capped fork pool.

    Args:
        function: a **module-level** callable (picklable by name) taking one item.
        items: the items, in the declared order the results must come back in.
        workers: the requested worker count (clamped by :func:`worker_cap`).
        fork: whether a pool may be used at all (``False`` forces the serial path).

    Returns:
        The results in declared order, the effective worker count and the mode actually used.
    """
    effective = worker_cap(workers)
    if effective == 1 or not fork or len(items) <= 1:
        return ParallelRun(results=_serial(function, items), workers=1, mode="serial")
    context = multiprocessing.get_context("fork")
    with context.Pool(processes=effective) as pool:
        results: tuple[R, ...] = tuple(pool.map(function, list(items)))
    return ParallelRun(results=results, workers=effective, mode="fork")
