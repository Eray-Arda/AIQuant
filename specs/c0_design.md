# C0a design notes (Phase 0C, protocol and specs)

Work package: C0a (`docs/plan_phase0c.md` §6 C0, first part; D89–D94 frozen the plan). This document
records the decisions taken while building C0a, the [G] pages read, the data contracts fixed, and
every SPEC AMBIGUITY found. C0a covers everything except the two MEASURED blocks reserved for C0b
(partition-lock evidence from PB1's source-by-instrument matrix; MERNE from the PB5 baseline
report); those are marked `C0B-MEASURED` and carry no value.

## 1. Scope actually built

1. `docs/charter_phase0c.md` — 0C scope, [G p.2] question/product, C1/C2 sub-gates with the
   [G p.34] "decision if missing", [G p.34] role table, [G p.3] evidence-label rule, [G p.21]
   prospective-region statement, plan §11 out-of-scope; DRAFT status refuses campaign use.
2. `docs/search_protocol.md` — the [G p.35] SEARCH PROTOCOL record: items (a)–(h) of plan §6 C0,
   the frozen decision function as a stage table, the [G p.28] process contract, the worked
   promotion example.
3. `specs/search_spec.yaml` **v1 DRAFT** — `{value, source[, note]}` / `{unresolved, source, note}`
   format, quoted decimal strings, canonical-JSON SHA-256; the [G p.35] `search` and
   `certification` blocks transcribed verbatim; every PD30–PD52 parameter as a row; C0B-MEASURED
   placeholders for the partition-lock digests and MERNE.
4. `src/aiquant/search/spec.py` + `spec_cli.py` — loader mirroring `aiquant.crypto.spec`
   (canonical hash; refuses any status other than `FROZEN_v1` for campaign use; the CLI's default
   mode prints the hash and status of the DRAFT file, `--require-frozen` is the campaign entry).
5. `docs/traceability.md` — 0C block: T140+ provision rows ([G pp.20–28, 32–35]) and H91+
   threshold rows for every 0C number; §3.3 extended; the acceptance test implemented.
6. `reports/gate_c/` — layout (`README.md`) and the record schema (`record_schema.json`) fixed so
   C6 only fills them.
7. `Makefile` — `search-spec` real recipe; `nulls`, `calibrate`, `gate-c` deliberate stubs (plan
   §8). Tests: `tests/unit/search/test_search_spec.py`,
   `tests/unit/test_traceability_phase0c.py`, `tests/unit/test_phase0c_documents.py`.

## 2. [G] pages read (PDF extraction; page numbers = printed footer "NN / 39")

Read in full from `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`: pp. 2, 3,
19–29, 32–35. What each supplies to C0a:

| Page | Provision used |
|---|---|
| 2 | 0C question ("Does the entire search process reject false discoveries?"), product ("Repeated null campaigns, power curve, leakage tests"); signed-gate-record rule; insufficient-evidence rule |
| 3 | Evidence-label rule (boxed); [O]-correction C3 ("the fraction of null trials passing is a per-trial false-positive rate") |
| 20 | Bootstrap protocol (synchronized blocks, 7/14/30 days, 1,000/10,000, seed, centering vs CI, MC SE) — PD37 |
| 21 | Partition lock, illustrative dates, information access, purging/embargo, prospective region |
| 22 | Walk-forward (≥4 six-month blocks), CPCV (6/2 → 15 splits, 5 paths), PBO (8→16 blocks, 70/12,870; unavailable never 0) |
| 23 | PSR/DSR formulas; undefined-case rejection; DSR trial-count protections; the one declared family-wise primary test (Holm; null-centered block resampling) |
| 24 | The six worlds; null coherence (no shuffle; mean-adjusted log martingale; shared shocks; funding null vs friction world); mandatory structural traps |
| 25 | Campaign error event `I_b`, candidate-level pass rates, FDR; 100 campaigns per design at the pilot budget; one-sided 95% binomial bound; calibration vs certification seeds; power curve; scale-only-within-tested-limits; Gate C requirements; on-failure path |
| 26 | Registry record groups, append-only transitions, dedup, compressed arrays, reproducibility receipt, role-based access, threat list |
| 27 | DSL: fields, operators, window grid, depth, ≤2 tunable parameters, typing, rejections, compilation output, reference library |
| 28 | Process contract: proposer's job, critic, hypothesis card, pilot budget (20/5/1,000), feedback, stopping rules, shortlist cap |
| 29 | Feasibility screen ("base and doubled execution costs"), neighborhood study and its suggested screen (median retains ≥ half) |
| 32 | No real discovery performance in 0C; minimal proposer/compiler loop before null certification; 2–4 weeks + compute; compute planning |
| 33 | Days 1–2 pattern (charter, spec, registers); Days 9–10 (runner, runtime estimate before budget) |
| 34 | Gate ledger C1/C2 with "decision if missing"; narrow exceptions; who signs what; research claim to publish |
| 35 | Starter manifest: the `search` and `certification` blocks transcribed verbatim; "fill those fields from the acquisition audit before preregistration… freeze label horizons, purging/embargo logic, benchmark choice, cost stress, missing-data rules and the final decision function" |
| 36 | Enduring rule (quoted in the Gate C schema/gates rows) |

## 3. Decisions

| # | Decision | Basis |
|---|---|---|
| C0a-1 | The search spec mirrors `specs/crypto_spec.yaml` exactly: closed top-level section set, `{value, source[, note]}` leaves, `{unresolved: true, …}` for unfrozen items, YAML floats rejected (quoted decimal strings), duplicate keys rejected, canonical-JSON SHA-256 independent of comments/key order/line endings. | `src/aiquant/crypto/spec.py` discipline; plan C0 bullet 3 |
| C0a-2 | Loader statuses: the real file is `DRAFT_v1`; the only campaign-runnable status is `FROZEN_v1`. `load_search_spec` parses either; `require_frozen`/`load_frozen_search_spec` refuse everything else with `SearchSpecNotFrozenError`. | Plan C0: "the loader refuses any status other than its own frozen one"; "refuses a DRAFT spec for campaign use" |
| C0a-3 | `make search-spec` runs the CLI in its default mode: format validation + canonical hash + status + counts, exit 0 on the DRAFT file. `--require-frozen` is the campaign entry (exit 2 with the loader's refusal). | Plan §8 + §10: "prints the canonical hash" while "a DRAFT spec is refused for `make calibrate`" (interpretation recorded below) |
| C0a-4 | Register continuation re-read per PD48: the registers end at `T139` (traceability) and `H90` (thresholds); 0C rows start at **T140** and **H91**. | PD48 mandates the re-read "when PB0 lands" |
| C0a-5 | Traceability H91+ rows carry the search-spec dotted path(s) in the parameter column; every number-valued leaf of `specs/search_spec.yaml` must be listed by some H-row, and every listed path must resolve. Enforced by a test. | Makes the §3.3 acceptance mechanical |
| C0a-6 | `C0B-MEASURED` is the single greppable marker for the two C0b blocks. In the spec it sits in the `note` of exactly the **unresolved** leaves (partition coverage/cutoff/first-date, MERNE) plus the `unresolved` summary section; the marker never sits on a resolved leaf (an unfilled measured block has no value). It also appears in the protocol (status block, (a), (f)), the charter status block and the affected H rows' Status column. No value is attached to a measured placeholder. | Task instruction; "missing is never zero" ([G p.7]) |
| C0a-11 | The Holm family is preregistered: the family = the campaign's **unique evaluated candidates that reach the primary test under the frozen procedure**, `m` recorded before correction. The spec row `primary_test.family_definition_0c` says exactly that; the reading that the family is the post-hoc `frozen_for_validation` set is rejected because the correction would then determine its own input (ambiguity 8). | [G p.23]; plan §6 C4 |
| C0a-7 | The frozen decision function is a stage table in the protocol: admission → feasibility screen → neighborhood screen → primary test → freeze rule (`frozen_for_validation`) → promotion (`R_b`, `I_b`) → shortlist cap. Every number it uses is a spec row cited to [G] or `PDn`; the two protocol-local rules not in plan §5 (shortlist-cap ordering; held-family reason code) are labelled proposed defaults. | Plan C0 bullet (e); [G pp.23, 28, 29] |
| C0a-8 | The Gate C record schema requires, by property name: both gate rows with the [G p.34] decision texts, per-design campaign counts and computed bounds (pooled reported only), power cells, the number of campaigns reaching the primary test, the accounting-fixtures verdict, the S-item evidence mapping, runtime/cost, exceptions on page one, sign-offs, the [G p.21] limitation and the [G p.36] rule; `bit_identical` alone is not the acceptance. | Plan §6 C6 acceptance; PB6 pattern |
| C0a-9 | The charter/protocol/spec carry DRAFT status text that refuses campaign use; the mechanical refusal is the loader's. | Task instruction |
| C0a-10 | 0C documents use the plan §5 label spelling "proposed default — frozen by the controller (user AFK mandate 2026-10-11), user review pending"; traceability rows use the existing register spelling "proposed default — user review pending (PDn)". | Plan §5; existing H62–H90 rows |
| C0a-12 | Register continuations re-read at the C0a landing time (PD48): the threshold register ends at `H90`, the provision register at `T139`, the decision log stood at `D114` — 0C continues at **H91**, **T140**, and the next free D-row at the first 0C decision (the controller's D115–D121 acceptance rows landed afterwards on the 0B/0A side). The plan's T120/H80/D89 working assumption was superseded because PB0 landed its rows first. PD48 has no leaf in `specs/search_spec.yaml` (it fixes a register, not a parameter); every other PD30–PD52 default is carried by a spec leaf, asserted by `test_every_plan_section5_default_is_carried_or_documented`. | PD48; `docs/status.md` §5 |

## 4. Data contracts and invariants

- **Search spec**: top-level sections exactly `metadata, search, certification, partition,
  purge_embargo, walk_forward, primary_test, pbo, cpcv, dsr, bootstrap, nulls, seeds, proposer,
  budget, costs, dsl_limits, missing_score, generator, merne, registry, promotion, power,
  region_scoping, neighborhood, gates, missing_data, unresolved`; the `search` and `certification`
  sections transcribe [G p.35] verbatim. `metadata.status` ∈ {`DRAFT_v1`, `FROZEN_v1`};
  `spec_version = 1`. SHA-256 over the canonical JSON (sorted keys, no whitespace, ASCII) of the
  validated tree; stable under comments/key order/CRLF; changes iff a key, value, source or note
  changes.
- **Traceability**: H rows `| H<nn> | parameter cell | value | source | owner | status |`; T rows
  `| T<nnn> | provision | page | WP | module | test | status |`. 0C H rows: parameter cell = dotted
  spec paths (comma-separated, optional parenthetical description without periods); source = a
  `[G p.N]` citation, or `PDn` **with** "user review pending", or a `Dn`/`En`. Status
  `C0B-MEASURED (C0b)` for the two measured blocks.
- **Gate C record**: `reports/gate_c/gate_c.json` conforming to
  `reports/gate_c/record_schema.json`; a `manifest.json` resolving every dependency [G p.26]; a
  human `gate_c.md` with exceptions on page one; `evidence/` per S-item. Files are committed
  aggregates (repo hygiene budget).
- **Invariants**: a DRAFT spec is never accepted by a campaign path; an unresolved item has no
  value; every leaf has a source; missing is never zero; determinism (two loads → same hash).

## 5. Failure modes handled

1. A campaign path calls `load_search_spec` instead of `load_frozen_search_spec` → the campaign
   runner (C6) is required to call the frozen entry; the CLI's `--require-frozen` is one gate, and
   the C6 acceptance (plan §6) requires the frozen loader. Recorded here, enforced in C6.
2. A YAML float sneaks into the spec → rejected by the loader (quoted decimal strings only).
3. A number is added to the spec without a traceability row → the acceptance test fails.
4. A 0C H-row cites a path that does not exist (typo, renamed section) → the acceptance test fails.
5. Measured placeholders get filled early or by hand → the loader rejects a leaf that has both
   `unresolved` and `value`; the C0a tests assert the two placeholder leaves stay unresolved while
   the status is DRAFT.
6. Rounding of the [G p.35] values → the loader rejects floats and the spec tests compare the
   literal Python values (`20`, `1000`, `4`, `2`, `1`, `100`, `"0.05"`, `10000`, `true`).
7. The `C0B-MEASURED` marker drifting onto a resolved leaf (a value attached to a measured
   placeholder) → `test_the_c0b_measured_blocks_carry_no_value` (at the C0b freeze renamed
   `test_the_c0b_measured_blocks_carry_the_measured_values`, which asserts the filled leaves'
   values; the mapping is in `specs/c0b_design.md` §10c) asserted, while the spec was DRAFT, that
   the marker's note set is exactly the six unresolved leaves and the summary row, and that every
   marked node is unresolved.

## 6. SPEC AMBIGUITY items found (recorded, never silently decided)

1. **`make search-spec` and DRAFT** (plan §8 vs §10): §8 says the target validates and prints the
   canonical hash while "refusing a non-frozen status for campaign use"; §10 says it prints the
   hash and that a DRAFT spec is refused for `make calibrate`. Resolution (C0a-3): default mode
   accepts DRAFT and refuses only campaign use (`--require-frozen`). If the controller intended
   `make search-spec` itself to refuse DRAFT, one flag default changes.
2. **Shortlist-cap ordering** ([G p.28] "Limit that shortlist to three strategy families or one
   predetermined ensemble"): the guide names the cap, not the rule that orders qualifying families
   when the cap binds. Proposed default in the protocol/spec: rank by the frozen selection metric
   ([G p.22]) with the lexicographic canonical trial-id tie-break (PD34's precedent); held
   families are recorded with reason `shortlist_cap_held`. User review pending.
3. **`C0B-MEASURED` scope**: the plan's C0b definition ("the measured partition lock from PB1's
   matrix and MERNE from the frozen baseline's discovery-region cost drag") fixes two blocks; the
   *generator* moments (PD45) are also measured but the plan assigns them to C5 ("C5 fills the
   generator parameters"), so they carry a "filled by C5" note, not `C0B-MEASURED`.
4. **Registry state machine vs C0's promotion function** ([G p.26] states): the existing
   `TRIAL_TRANSITIONS` in `registry/sqlite_events.py` already carries every state the promotion
   function needs (`screened → frozen_for_validation`, …). C0 fixes the function's *definition*;
   C1 implements the new tables/triggers ([G p.26] record groups) that make it computable from the
   registry alone. The worked example uses the frozen states, not the future table names.
5. **Plan's "Facts verified while planning" table is stale** (it says `specs/crypto_spec.yaml` does
   not exist and PB0–PB6 have not landed). C0a verified the current state: `specs/crypto_spec.yaml`
   v2 `FROZEN_v2` exists; PB1–PB4 landed; PB5 fixtures landed but **no PB5 baseline report exists
   yet** (`reports/pb5/` absent), which is precisely why MERNE is C0b; PB6 (Gate B) not landed.
   The plan's own instruction to re-read the registers is applied (C0a-4).
6. **PD38 wording "the four complete-null worlds … the accounting world and the leakage trap are
   pass/fail structural suites"**: [G p.24] lists six worlds; PD38 splits them into four principal
   designs (error estimates), two structural suites, one power world and one scenario. C0a encodes
   PD38 as written; the friction world is additionally barred from the campaign error estimate
   ([G p.24] "Keep a separate economic-friction stress world for that case").
7. **`[G p.35]` says nothing about a spec file name or loader**: the plan fixes `search_spec.yaml`
   and the discipline by analogy with `crypto_spec.yaml`. C0a follows the plan; no [G] number is
   affected.
8. **The "frozen family" for the Holm correction** (plan C4: "Holm within the frozen family (the
   family definition is in the protocol; in 0C a campaign's frozen_for_validation set, usually
   empty under null)"). Reading fixed in the protocol §(d): the family is the campaign's **unique
   evaluated candidates that reach the primary test under the frozen procedure**, `m` recorded
   before correction and independent of outcomes. Defining the family as the post-hoc
   `frozen_for_validation` set would make the correction circular (the correction determines which
   candidates freeze); the protocol's definition keeps the family preregistered and the plan's
   "usually empty" describes the normally-empty *outcome*, not the family composition. The spec row
   `primary_test.family_definition_0c` carries this reading (C0a-11); a spec value naming the
   `frozen_for_validation` set would contradict the protocol and is asserted against.

## 7. How each plan-C0 acceptance test is satisfied in C0a

| Plan C0 acceptance | C0a evidence |
|---|---|
| charter, protocol and spec exist | `docs/charter_phase0c.md`, `docs/search_protocol.md`, `specs/search_spec.yaml`; `tests/unit/test_phase0c_documents.py` asserts their required anchors |
| every later-C parameter appears in the spec with a [G] page or the frozen-default label | loader source rule + `tests/unit/search/test_search_spec.py` (PD label check) + the H-row coverage test |
| the [G p.35] values diff clean against the PDF once | the ten values are compared literally in `test_search_spec.py`; the one-time diff against PDF page 35 is recorded in section 8 below (per-value table, all ten `match`; the two blocks are also compared key by key) |
| the loader refuses a DRAFT spec | `require_frozen` + `test_search_spec.py::test_the_real_spec_is_draft_and_refused_for_campaign_use` (at the C0b freeze renamed `test_the_real_spec_is_frozen_and_accepted_for_campaign_use`; `specs/c0b_design.md` §10c); CLI `--require-frozen` exits 2 |
| a reader can compute promotion for a hypothetical registry state from the protocol alone | `docs/search_protocol.md` §(e) + the worked example; `test_phase0c_documents.py` asserts its presence |
| the access rules name the three negative paths and the sealed boundary | protocol §(b)/§(h); asserted by the documents test |
| the §3.3 traceability acceptance test is extended to the 0C rows | `tests/unit/test_traceability_phase0c.py` (format, sources, path resolution, number-leaf coverage, page coverage) |
| (C0b, not in C0a) partition lock from PB1's matrix; MERNE from PB5 | `C0B-MEASURED` placeholders in spec/protocol/traceability; refused by the loader because they carry no value and the spec status is DRAFT |

## 8. The one-time [G p.35] diff-clean record

The C0 acceptance requires the [G p.35] manifest values to "diff clean against the PDF once". The
comparison was made on 2026-10-11 by rendering PDF page 35 (printed footer "35 / 39", section
"34 A configuration you can implement" → "Starter manifest: illustrative, to freeze after the
coverage audit") and reading the two blocks. Extracted text of the relevant lines:

```
search:
  hypotheses_max: 20
  unique_evaluations_max: 1000
  expression_depth_max: 4
  tunable_parameters_max: 2
  validation_feedback_to_proposer: forbidden
  historical_holdout_uses: 1

certification:
  fresh_null_campaigns_per_design: 100
  campaign_error_upper_95_max: 0.05
  final_bootstrap_repetitions: 10000
  real_search_budget_must_match_null: true
```

Per-value comparison (PDF text literal → `specs/search_spec.yaml` value):

| [G p.35] key | PDF literal | Spec value | Result |
|---|---|---|---|
| `search.hypotheses_max` | `20` | `20` | match |
| `search.unique_evaluations_max` | `1000` | `1000` | match |
| `search.expression_depth_max` | `4` | `4` | match |
| `search.tunable_parameters_max` | `2` | `2` | match |
| `search.validation_feedback_to_proposer` | `forbidden` | `"forbidden"` (string) | match |
| `search.historical_holdout_uses` | `1` | `1` | match |
| `certification.fresh_null_campaigns_per_design` | `100` | `100` | match |
| `certification.campaign_error_upper_95_max` | `0.05` | `"0.05"` (quoted decimal string) | match (the spec format quotes non-integers so no YAML float can round the value; the loader rejects floats) |
| `certification.final_bootstrap_repetitions` | `10000` | `10000` | match |
| `certification.real_search_budget_must_match_null` | `true` | `true` | match |

No key is renamed, added or dropped inside the two blocks: `search` holds exactly the six [G p.35]
keys and `certification` holds the four [G p.35] keys plus the two C0a readings of [G p.25]
(`bound_method`, `decided_per_design`), asserted by
`tests/unit/search/test_search_spec.py::test_the_p35_blocks_are_transcribed_verbatim_key_by_key`.
The two blocks are frozen as read; nothing in them is a proposed default.

The [G p.35] paragraph after the manifest is quoted in the protocol §(g): "Dataset dates, exact fee
schedules and an eligible sample cannot be resolved from a manifest alone. Fill those fields from
the acquisition audit before preregistration. Also freeze label horizons, purging/embargo logic,
benchmark choice, cost stress, missing-data rules and the final decision function."; the protocol's
§(g) table accounts, field by field, for where each of those linked definitions now lives and which
part is `C0B-MEASURED`.

`tests/unit/search/test_search_spec.py` is the permanent regression guard for the ten values and for
the key sets; the one-time comparison above is the evidence that they were read from the PDF, not
recalled.

Canonical artifact hash at the C0a landing (2026-10-11): `make search-spec` prints
`sha256: 91772d82be1d97723735bd802393fbbbfa3bbe1ea45fcc111c6a39a4a8047a97` for
`specs/search_spec.yaml` as `DRAFT_v1` (196 parameters, 7 unresolved), and two runs print the same
hash (determinism). The hash changes when C0b fills the two measured blocks or C5 fills the
generator vector; that is the intended effect of "a change needs a new version and a written
reason" [G p.9].
