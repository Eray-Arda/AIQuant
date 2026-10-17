# `reports/gate_c/` — Gate C record contract (fixed by C0a; C6 fills it)

This directory's layout and the record schema are fixed by C0a (`docs/plan_phase0c.md` C0,
"`reports/gate_c/` layout and the record schema are fixed in C0 so C6 only fills them") so that C6
only *fills* the record and never re-invents its shape. **No record exists yet** — C0a writes no
Gate C number and no placeholder that could be mistaken for one (a failed or missing gate is
reported, never faked; [G p.2, 34]).

## Files (created by C6; none is written before the certification runs exist)

A **fixture-scale** run (`GATE_C_ARGS=--fixture-scale`, the D46 pattern) never writes here: it
writes into `data/reports/gate_c_fixture/` (gitignored) and validates against a **derived** schema
whose two certification-count constants are the declared fixture counts, with the substitution
printed and recorded in `manifest.json` — a fixture-scale run is not the [G p.25] certification.

| File | Content | Authority |
|---|---|---|
| `gate_c.json` | The machine-readable Gate C record, conforming to `record_schema.json` | [G p.2, 25, 34] |
| `manifest.json` | The dependency-resolution manifest: spec path/status/`FROZEN_v1` hash, code commit, seed-manifest SHA-256, snapshot/release ids, `uv.lock` hash, calendar and schema-mapping versions | [G p.26] |
| `gate_c.md` | The human record, with **every open exception on page one** and the appendix; the sign-off table | [G p.34] |
| `evidence/` | Per-S-item evidence files (`S1`…`S33` of `docs/plan_phase0c.md` §6.0), referenced from `s_item_evidence` and from the human record | [G p.34] |

## Re-issues (the D149 precedent, applied again in D174)

A re-issue never edits the superseded files in place. The previous package is copied
**byte-for-byte** into a sibling directory (`previous_v1/` for the D149 package at
`a5c8f754…`), and a committed ledger records the supersession and the old -> new mapping:

| File | Content | Authority |
|---|---|---|
| `previous_v1/` | The D149 package: `gate_c.json`, `manifest.json`, `gate_c.md` and `evidence/S1..S33.json`, 36 files, byte-identical to the committed D149 bytes | D149 |
| `recertification.json` | The re-issue ledger: `supersedes` (every old digest), `reason`, `pin_mapping` (old -> new for the record, manifest, human record and the two certified fixture pins), `measured_deltas`, the two runs' byte-identity evidence and the new record's certification readings | D174 |

The D174 recertification (the funding panel widened the readable vocabulary,
`specs/recertification_v5.md`) moved `gate_c.json` `a5c8f754…` -> `07d1b6b0…`,
`manifest.json` `5913e3f0…` -> `24e69f50…` and `gate_c.md` `772fc7e0…` -> `a9bc733d…`; the 33
evidence files are byte-unchanged. `make gate-c` still regenerates the current package
bit-identically (two runs, all 36 files); it does not write `previous_v1/` or
`recertification.json`.

## Non-negotiable content (checked by the C6 acceptance; plan §6 C6)

1. Both gate rows with the [G p.34] decision texts — C1 "Block all real search." and C2 "Repair or
   retain a smaller certified budget."
2. The computed one-sided 95% (Clopper–Pearson) bound beside the campaign counts, **decided per
   principal null design**; pooling is reported for information only and a pooled pass cannot rescue
   a failing design (PD38).
3. The power cells and the pass rule at 1× MERNE (PD50), plus the **number of campaigns that
   actually reached the primary test** (never omitted).
4. The accounting-fixtures verdict ("accounting fixtures to pass" [G p.25]) and the structural-trap
   verdict ("all structural traps to fail safely" [G p.25]).
5. The certified budget and its relation to Phase 1 (`real_search_budget_must_match_null` [G p.35]).
   **Schema revision (C6-A8, written reason in `specs/c6_design.md` §7).**
   `certified_budget.neighborhood_size` carried `minimum: 1`, which the field's realized semantics
   cannot satisfy on a null certification: the field is the realized per-campaign maximum of the
   neighborhood stage's evaluations across the certification records, and the 2026-10-15
   `FROZEN_v4` run realized **0** (no candidate reached the neighborhood stage on the four
   principal null designs), so the minimum is 0 and the honest realized value is published — never
   floored to 1 and never omitted.
6. Every open exception, in the [G p.34] narrow form, on page one **and** in the appendix.
7. Sign-off roles, names and dates ([G p.34]); the statement that no independent review is claimed.
   **Schema revision (C6-A5, written reason in `specs/c6_design.md` §7).** C0a's `sign_offs` required
   `name` (minLength 1) and `date` (YYYY-MM-DD), which the G13-4 convention (`docs/decision_log.md`
   D134; `reports/gate_a/record_schema.json`) cannot satisfy: a builder never signs, so a record
   written unsigned could not validate. Each row now carries `signature_status` ∈
   {`CONTROLLER-SIGNOFF-REQUIRED`, `SIGNED`} with `name` and `date` present but `null` unless signed.
   The lite validator supports no `if`/`then`, so the conditional is enforced by
   `aiquant.gate_c.validate_sign_offs` (and its test).

   **Schema revision (C5, the FROZEN_v2 re-issue; written reason in `specs/c5_fit_design.md` §10).**
   ``spec.status`` was `const "FROZEN_v1"`. C5 filled `generator.fitted_vector` and refreshed the
   spec header, so `specs/search_spec.yaml` was re-issued as `FROZEN_v2` ([G p.9]; PD45; D141) and
   the loader's `FROZEN_STATUS` moved with it; the record's own `spec.status` is written from that
   constant, so the const follows it to the loader's current version (v4 after the C5 sign-mix
   completion, design §21; a record carrying a superseded status is
   refused by the loader before it is ever built). No other schema key moves.
8. The [G p.21] limitation statement (a sealed historical test controls project access but cannot
   establish that a model had no prior knowledge) and the [G p.36] enduring rule verbatim.
9. The per-S-item evidence mapping (where each `docs/plan_phase0c.md` §6.0 row is satisfied).

## Determinism and the record's own test

`make gate-c` (C6) must regenerate `gate_c.json` bit-identically from `manifest.json` — **and that
alone is not sufficient**: `determinism.content_assertions_passed` must be `true` after the content
assertions of C6 (the plan's PB6 pattern). Two runs on identical inputs produce identical bytes;
nondeterminism is a defect. The record is a committed aggregate (repo hygiene budget); detailed
per-campaign artefacts stay under the gitignored `data/reports/` zone with their hashes recorded
here.
