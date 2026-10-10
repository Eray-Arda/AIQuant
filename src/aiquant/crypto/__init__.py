"""Phase 0B (crypto mechanics validation): instrument master, eligibility, ledger, baselines.

Guide basis: [G p.2, 13-19]. Authority for the layout and the work packages is the frozen
``docs/plan_phase0b.md`` (D82). Only the spec loader exists so far (PB0); the acquisition adapter,
the universe/eligibility ledger, the ledger engines and the baselines land in PB1-PB5.

Module map planned by the plan's section 4 (each work package fixes the exact names in its
``specs/pb*_design.md``): ``instruments.py``/``eligibility.py``/``universe_audit.py`` (PB2),
``funding.py`` and ``ledger/`` (PB3, PB4), ``baselines/`` (PB5), ``gates/gate_b.py`` (PB6).
"""

from __future__ import annotations

from aiquant.crypto.spec import (
    DEFAULT_SPEC_PATH,
    FROZEN_STATUS,
    CryptoSpec,
    CryptoSpecError,
    CryptoSpecNotFrozenError,
    canonical_json,
    iter_parameters,
    load_crypto_spec,
    load_frozen_crypto_spec,
    parse_crypto_spec,
    require_frozen,
    spec_hash,
)

__all__ = [
    "DEFAULT_SPEC_PATH",
    "FROZEN_STATUS",
    "CryptoSpec",
    "CryptoSpecError",
    "CryptoSpecNotFrozenError",
    "canonical_json",
    "iter_parameters",
    "load_crypto_spec",
    "load_frozen_crypto_spec",
    "parse_crypto_spec",
    "require_frozen",
    "spec_hash",
]
