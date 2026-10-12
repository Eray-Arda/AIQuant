"""The C5 worlds: one module per world, all emitting the same M2 table contract.

Design: ``specs/c5_design.md`` section 5. Every world is deterministic given its declared
parameters and seed, regenerates its prices, bars and funding from its return path, publishes its
PB2 membership ledger as an input and never reads ``data/``.
"""

from __future__ import annotations

__all__: list[str] = []
