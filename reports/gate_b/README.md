# `reports/gate_b/` — the Gate B record (Phase 0B crypto mechanics)

[G p.2] fixes what this directory must contain: *"Each phase ends with a signed gate record
containing the source snapshot, code version, checks performed, exceptions, decision, and next
permitted work. The same person may fill every role, but the artifacts should allow another
researcher to reproduce the decision."* [G p.34] fixes the sub-gate ledger (B1 market data, B2
mechanics, each with its "decision if missing" text) and the rule that exceptions are narrow and
appear on the report's first-page summary as well as in the appendix. [G p.19] fixes the engine
agreement (two implementations on identical bars and fills, the applied tolerance, the
timing/fills/rounding/costs/margin decomposition, "unexplained P&L residuals block promotion"),
[G p.15] fixes the LTW literature-anchor note and the `VENUE ADAPTATION` labels, and [G p.36] fixes
the enduring rule the record carries verbatim.

The contract is `specs/pb6_design.md` (the field-by-field schema, written before the code);
`record_schema.json` is its machine-readable form and `src/aiquant/gates/gate_b.py` is the builder
(`src/aiquant/gates/crypto_checks.py` runs the checks). The Gate A record (`reports/gate_a/`) is the
pattern this one follows.

## Files

| File | Content | Authority |
|---|---|---|
| `gate_b.json` (2.9 MB) | The machine-readable record, conforming to `record_schema.json`: the source manifest (snapshot ids, the record's and the baselines' code versions, the spec identity), the checks performed, the B1/B2 ledger, the [G p.19] engine-agreement section, the per-baseline `VENUE ADAPTATION` verdicts traced to frozen artefacts, the [G p.15]/[S13] literature anchor and definition sheet, every open exception in the narrow form, the decision, the next permitted work, the prohibited claims, the sign-off rows, the limitations, the per-T-row evidence map and the determinism block | [G p.2, 15, 19, 34, 36] |
| `gate_b.md` | The human record: page one carries the B-row ledger, the engine-agreement summary, the `VENUE ADAPTATION` verdicts, the LTW-LIMITED statement, **every open exception in the [G p.34] narrow form** and the sign-off table; the appendix carries the source manifest, the checks, the agreement detail, the exceptions again, the evidence, the definition sheet, the must-nots, the evidence map, the limitations and the enduring rule | [G p.34] |
| `record_schema.json` | The fixed schema (JSON Schema 2020-12, the C0a dialect). Every [G] quotation the record transcribes is a `const`, so an edited quotation is a schema violation rather than a silent drift | `specs/pb6_design.md` section 2 |
| `README.md` | this contract | — |

The record is generated: `make gate-b` assembles it from the committed artifacts and prints both
SHA-256 digests. **It is generated only when every declared input exists, still carries the digest
the verifier accepted, and every check it runs passes.** The accepted PB5 pair (D138,
`76fcb878…`) fills the three pins, so `make gate-b` builds the record today; before the pins were
filled it refused and named `reports/pb5/baselines.json`, and there is never a partial or
placeholder record (PB6 design section 8, PB6-9). The snapshot ids are published once, in
`source_manifest.data_snapshots`; each baseline verdict traces to them by count and digest
(PB6-16), which keeps the committed json at 2.87 MB instead of 13.98 MB.

## Non-negotiable content (checked by `tests/unit/gates/test_gate_b.py`)

1. The B1/B2 rows with their [G p.34] required-evidence and decision-if-missing texts, character for
   character: B1 "Historical symbols, eligibility ledger, gap classification" / "Restrict the sample
   or market branch explicitly."; B2 "Funding/mark/fee ledger, contract rounding, independent replay"
   / "Block crypto strategy promotion."
2. The parity tolerance **actually applied** (small-fixture `$0.01`, the PD13 v2 per-event bound
   `max($0.01, 2 x lot-step notional)`, the 1 bp-of-mean-equity materiality cap), the **largest
   observed per-event residual** parsed from the pb3 replay, and the materiality-cap check parsed
   from **the pb4 report's own published tolerance block** (`python -m
   aiquant.gates.tolerance_readout`: `sum_of_per_event_bounds`, `materiality_cap`,
   `mean_account_equity`, `applied_total_tolerance`), with `applied == min(bounds, cap)` and
   `cap == 1 bp x mean equity` verified at build time. Nothing is derived from the spec's equity.
3. The [G p.19] difference decomposition with a **verdict per component** (timing, fills, rounding,
   costs, margin) plus the residual term, and the explicit statement that unexplained P&L residuals
   block promotion.
4. The LTW limitation (E4) and every open exception — the register's `E1`…`E5`, parsed live from
   `docs/exceptions.md`, plus the record-local `L-*` rows — on page one **and** in the appendix,
   each with its missing evidence, the claim it prevents, the work still permitted, the fallback and
   the closure condition.
5. Every baseline verdict traced to the frozen artefacts: the spec canonical hash, the baselines'
   code commit and the snapshot ids (published once in `data_snapshots`, traced by count and
   digest — a test recomputes each digest from the record's own ids), cross-checked at build time
   (report and freeze must describe the same run). The report's own reading limits travel with the
   verdicts: the `aggregation` record (bounded aggregates are never exact, D137) and the
   `funding_coverage` block (residual settlement holes are recorded, never guessed, D135).
6. The [G p.15]/[S13] literature anchor with the paper pinned, the definition sheet, what prevents
   replication, and the rule that a low-minus-high volume sort is a **liquidity sort**, never the
   LTW size factor.
7. The [G p.36] enduring rule verbatim, and its body word for word as `reports/gate_c/
   record_schema.json` pins it.
8. Four role rows ([G p.34] "who signs what"), each `CONTROLLER-SIGNOFF-REQUIRED` with a null name
   and date. **A builder never signs**: [G p.2] requires the record to be *signed*, and [G p.34]
   (with D4/D134) makes the signature the controller's. `record_status` is
   `awaiting_controller_signature` and `decision.signed_by_controller` is `false` until then.

## Determinism and the record's own test

`make gate-b` regenerates `gate_b.json` and `gate_b.md` from the committed artifacts and prints both
SHA-256 digests; two runs on one host must print the same pair. **Bit-identical regeneration alone
is not the acceptance** (`docs/plan_phase0c.md` section 6 C6; the D122 lesson):
`determinism.content_assertions_passed` must be `true` **and** `tests/unit/gates/test_gate_b.py`
must pass, which re-reads the committed record, re-hashes every pinned input live, asserts the
recorded replay pins against `crypto_checks.ACCEPTED_REPLAY_DIGESTS`, rebuilds the payload from
the record's own recorded evidence, re-parses the register, and includes mutation probes proving
the assertions are not vacuous. The committed-record test
(`test_the_committed_record_regenerates_bit_identically`) skips **with its reason** until the PB5
pins are filled, and is exercised by the fill-the-pins step.

`source_manifest.code_commit` is the commit of the code that generated the record (the house
`code_commit` rule every report follows), so it is necessarily the parent of the commit that adds
the record; `code_source_sha256` pins the package itself and stays valid across that commit. The
baselines' own code version is a separate field (`source_manifest.frozen_baselines.code_commit`) and
the two are never conflated.

The record is a committed aggregate: it reads no `data/` path (the membership log's identity is read
from the pinned PB2 report, whose header publishes it) and it runs no shell. It is also a
**stricter consumer** of the freeze than the spec's `records.manifest_additive_blocks` row (which
calls `data_snapshots`/`comparators` optional so a fixture run's bytes never move): the record
requires `data_snapshots` because it is the identity block every verdict traces to ([G p.5]), and
the real `--freeze` writer always emits it (specs/pb6_design.md PB6-12).

## What this record deliberately does not do

* It does **not** regenerate `reports/pb5/baselines.{json,md}` or the freeze. `make crypto-baselines`
  owns them; the record pins their digests and refuses if a byte moved (the `make gate-a` rule).
* It does **not** open, close or edit an exception. `docs/exceptions.md` owns the `E<n>` rows; a
  record-local limitation is named `L-*` and is never presented as a register row.
* It does **not** change `specs/crypto_spec.yaml`. The missing `records.manifest_form` section is
  now carried by the spec's own `records` section (the controller's E7 decision, 2026-10-12,
  `FROZEN_v3`); the record reads that section, enforces its required key list against the freeze and
  publishes the additive-version lineage (PB6 design PB6-10). The former limitation
  `L-PB5-MANIFEST-FORM` is carried **closed with its closure evidence**.
* It does **not** make a performance claim, select a cost scenario, promote a crypto strategy or
  claim fine-grained execution realism. See `prohibited_claims` in the record.
