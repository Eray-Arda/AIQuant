"""Phase 0C (reject noise: null certification and the search skeleton): the search protocol's spec.

Guide basis: [G p.2, 20-28, 32-35]. Authority for the layout and the work packages is the frozen
``docs/plan_phase0c.md`` (D89-D94). Only the spec loader exists so far (C0a); the DSL, evaluator,
statistics, null worlds, campaign runner and the Gate C record land in C1-C6.

Module map planned by the plan's section 4 (each work package fixes the exact names in its
``specs/c*_design.md``): ``dsl/`` and ``compile.py`` (C2), ``evaluate.py``, ``portfolio.py`` and
``ic.py`` (C3), ``stats/`` (C4), ``nulls/`` (C5), ``campaigns/`` (C6), ``gates/gate_c.py`` (C6).
"""

from __future__ import annotations

from aiquant.search.spec import (
    DEFAULT_SPEC_PATH,
    DRAFT_STATUS,
    FROZEN_STATUS,
    SearchSpec,
    SearchSpecError,
    SearchSpecNotFrozenError,
    canonical_json,
    iter_parameters,
    load_frozen_search_spec,
    load_search_spec,
    parse_search_spec,
    require_frozen,
    spec_hash,
)

__all__ = [
    "DEFAULT_SPEC_PATH",
    "DRAFT_STATUS",
    "FROZEN_STATUS",
    "SearchSpec",
    "SearchSpecError",
    "SearchSpecNotFrozenError",
    "canonical_json",
    "iter_parameters",
    "load_frozen_search_spec",
    "load_search_spec",
    "parse_search_spec",
    "require_frozen",
    "spec_hash",
]
