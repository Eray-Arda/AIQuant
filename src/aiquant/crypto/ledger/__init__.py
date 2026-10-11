"""The PB3 perpetual ledger: slow event reference, fast engine, costs, risk, funding, parity.

Guide basis: [G p.13, 16, 17, 18, 19]; frozen plan `docs/plan_phase0b.md` PB3/PB4 (D82) with D98
(venue settlement mark), D99 (matched lot-rounded carry quantity; sizing reference = the PD20
fill-bar open) and D102 (the PB4 readings). Design: `specs/pb3_design.md`.

Module map and the independence rule (plan_phase0b PB3: "``crypto/ledger/engine.py`` must not
import, call or share state with ``crypto/ledger/reference.py``"):

* `inputs` — the typed inputs and the venue's data-access rules (shared);
* `identity`, `parity` — checks over published rows (shared; they contain no accounting);
* `funding` — the D98/D86 settlement-mark rule and the signed cash-flow formulas (shared data rule);
* `reference` — the slow per-event reference (exact fractions);
* `engine` — the fast vectorised engine (NumPy float64), an independent implementation;
* `costs`, `risk` — the PB4-owned policy layer, consumed by the ledger's scenarios and the CLI;
* `fixture_world` — the loader of the hand fixtures' worlds for the CLI's fixture replay.

Imports are kept explicit by the callers (the 0A ``aiquant.engine`` precedent): importing this
package pulls in nothing but this docstring, so the independence scan can reason about each module's
own imports.
"""

from __future__ import annotations
