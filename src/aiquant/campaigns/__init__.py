"""C6 - the whole-campaign runner, calibration/certification/power and the Gate C record.

Design: ``specs/c6_design.md``. Authority: `docs/plan_phase0c.md` §6 C6, `docs/search_protocol.md`
(the frozen decision function and the [G p.28] process contract), `specs/search_spec.yaml` and
[G] pages 24, 25, 26, 28, 29, 32, 33, 34 and 36.

The package runs one campaign the way the real search will (propose → dedup → compile → evaluate →
screen → freeze → primary test → record), enforces the [G p.28] budget through C1's ledger, runs the
20-per-design calibration, the 100-per-design certification on the frozen fresh-seed manifest and
the PD50 power cells, computes the one-sided 95 % bound **per design** with the pooled row reported
only, publishes runtime/cost with the [G p.33] extrapolation discipline, and builds the Gate C
record under ``reports/gate_c/``.

The proposer is the only swappable component (a scripted [G p.28] proposer in 0C, an LLM in
Phase 1): :mod:`aiquant.campaigns.pipeline` imports neither the proposer nor the critic.
"""

from __future__ import annotations

__all__: list[str] = []
