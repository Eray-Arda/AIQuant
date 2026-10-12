"""C5 — the null worlds, the generators and the structural traps ([G p.24]).

Design: ``specs/c5_design.md``. The package builds the eight worlds of [G p.24]/PD38 (accounting,
zero-edge, broken-link, cross-sectional, planted-edge, leakage, funding null, economic-friction
scenario), each emitting the same M2 table contract as the c3 evaluator consumes
(:mod:`aiquant.nulls.tables`), the zero-edge generator with its coherence gates and the exhaustive
shuffle enumeration (:mod:`aiquant.nulls.generator`), the per-world manifests and the campaign-error
exclusion (:mod:`aiquant.nulls.manifest`), the mandatory traps (:mod:`aiquant.nulls.traps`) and the
``make nulls`` entry point (:mod:`aiquant.nulls.cli`).

Nothing here reads ``data/``, calls the network or invents a number: every threshold is quoted with
its source, every world is deterministic given its declared parameters and seed, and a missing value
is ``None`` with a reason rather than a zero.
"""

from __future__ import annotations

__all__: list[str] = []
