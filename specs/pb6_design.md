# PB6 design — the Gate B record (Phase 0B crypto mechanics)

Status: builder design doc, PB6 (`docs/plan_phase0b.md` section PB6). Every number this work package
publishes is either read from a frozen, digest-pinned artifact, or is a measurement printed by a
committed, manifest-locked oracle / replay command. Nothing is re-derived and nothing is invented.

**Source key.** `[G]` = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (v1.0,
4 Oct 2026, 39 pp.); `[G p.N]` is the printed page number (= the PDF page index). Pages read in full
for this file: **2, 7, 14, 15, 16, 19, 20, 34, 36, 39**. `D<n>` = row `n` of `docs/decision_log.md`;
`E<n>` = row `n` of `docs/exceptions.md`; `PD<n>` = the section-5 default of `docs/plan_phase0b.md`;
`T<n>` = provision row `n` of `docs/traceability.md`.

Plan basis: `docs/plan_phase0b.md` PB6 (the WP definition and its acceptance list), section 7
(testing strategy), section 8 (`make gate-b` becomes real, "the existing `acquire`/`gate-a` pattern")
and the section-10 verification ("`make gate-b` twice → a bit-identical record").

Pattern basis: `specs/wp13_design.md` + `src/aiquant/gates/gate_a.py` + `reports/gate_a/` (the Gate A
record, D134) — the record is machine-readable, every [G] quotation is a schema `const`, every pinned
input is digest-checked against the pin the verifier accepted, and **bit-identical regeneration alone
is explicitly NOT the acceptance** (`docs/plan_phase0c.md` section 6 C6; the D122 lesson).

Verbatim policy (PB6-1). Every [G] quotation in this record is the **complete** passage the page
carries (the review found two silently truncated ones — the [G p.15] literature anchor's third
sentence and the [G p.34] research-claim paragraph's last sentence — and both are restored).
Quotations were extracted from the PDF's text layer
(`pypdf` on `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`) and transcribed with
the characters the file itself carries (ordinary hyphens; no en-dash rewrites). Each quotation is a
`schema const` in `reports/gate_b/record_schema.json`, so an edited quotation is a schema violation.
The test module re-transcribes the two load-bearing [G p.34] B-row texts independently.

---

## 1. Scope and non-goals

### In scope

1. `reports/gate_b/` — the machine-readable **signed** Gate B record [G p.2, 34]: the source snapshot
   and code version, the checks performed, the [G p.34] B1/B2 rows with their "decision if missing"
   texts, the [G p.19] engine-agreement section with its per-component difference decomposition, the
   per-baseline `VENUE ADAPTATION` verdicts traced to frozen artefacts, the [G p.15]/[S13] LTW
   literature-anchor note and definition sheet, every open exception in the [G p.34] narrow form
   (page one **and** the appendix), the decision, the next permitted work, the [G p.36] enduring rule
   verbatim, and the unsigned four-role sign-off table.
2. `src/aiquant/gates/gate_b.py` + `src/aiquant/gates/crypto_checks.py` — the builder and the checks
   it runs (`src/aiquant/gates/errors.py` gains `GateBError`; `checks.py` gains a behaviour-preserving
   `execute_check` that also returns the captured stdout).
3. `make gate-b` — replaces the Makefile stub (Makefile:230). Regenerates the record from the
   committed artifacts, prints both SHA-256 digests, and refuses to write anything unless every
   declared input exists, carries its accepted digest, and every check it runs passes.
4. `tests/unit/gates/test_gate_b.py` — the plan's PB6 acceptance list as content assertions over an
   assembled record, plus the refusals and the mutation probes.

### Explicit non-goals

* PB6 **recomputes no crypto number**. It reads `reports/pb5/baselines.{json,md}`,
  `reports/pb5/baseline_freeze.json`, `reports/pb2/universe.json`, `reports/pb1/*`,
  `reports/runner/account_performance.json` and transcribes. It never reruns a baseline, an
  eligibility decision or a ledger.
* PB6 does **not** regenerate the baselines. `make crypto-baselines` is the PB5 target; the record
  refuses if a pinned byte moved instead of rebasing it (the `make gate-a` / WP12 packet rule,
  `specs/wp13_design.md` G13-1).
* PB6 does **not** edit `docs/exceptions.md`. The register owns the `E<n>` rows; a record-local
  limitation is named `L-*` and is never presented as a register row (the wp13_design G13-6 rule).
* PB6 does **not** change `specs/crypto_spec.yaml`. See PB6-3 (the E7/`records.manifest_form` item).
* PB6 reads **no** `data/` path: the record is a committed aggregate. The membership log's identity
  (file name, row count, SHA-256) is read from the pinned PB2 report's own header, never from the
  gitignored log itself.

---

## 2. The record's schema

`schema_version` 1, `record_type` `"gate_b"`, `phase` `"0B"`, `record_status`
`"awaiting_controller_signature"` (PB6-5: [G p.2] requires a *signed* record; [G p.34] assigns the
signature to the controller and D4/D134 fix the convention — the builder fills, never signs).

`reports/gate_b/gate_b.json` is the authoritative form; `reports/gate_b/gate_b.md` is a pure
rendering of it (`render_markdown(record)`); `reports/gate_b/record_schema.json` is the contract and
is validated by the builder before anything is written. Top-level keys:

| key | content | authority |
|---|---|---|
| `schema_version`, `record_type`, `phase`, `record_status` | identity and the unsigned status | [G p.2, 34] |
| `source_manifest` | source snapshot ids, the record's code version and the frozen baselines' code version, the spec identity, the frozen artifacts with their accepted pins | [G p.2, 5] |
| `checks_performed` | what ran, over what, with which marker/count/pins and stdout digest | [G p.2] |
| `test_suites` | the suites cited as evidence (collected, not executed here) | [G p.2] |
| `gate_ledger` | the `b1`/`b2` rows of the [G p.34] gate ledger | [G p.34] |
| `engine_agreement` | the [G p.19] agreement section: tolerance applied, replays, per-component decomposition verdicts, the finer-data replay's status | [G p.19] |
| `baseline_verdicts` | each baseline's `VENUE ADAPTATION` verdict with venue, sample, spec version and its trace to frozen artefacts | [G p.15, 16] |
| `literature_anchor` | the [S13] pin, the definition sheet, what prevents replication, the liquidity-sort rule | [G p.15, 39] |
| `exceptions` | every open exception in the [G p.34] narrow form, page one and appendix | [G p.34] |
| `decision` | the derived decision, the [G p.2] insufficiency rule, `signed_by_controller: false` | [G p.2, 34] |
| `next_permitted_work` | what Gate B does and does not authorise | [G p.2] |
| `prohibited_claims` | the 0B must-nots, each with its authority | [G p.15, 16, 18, 19]; PD10, PD12, PD29 |
| `sign_offs` | the four [G p.34] roles, `CONTROLLER-SIGNOFF-REQUIRED`, null name/date | [G p.34]; D4/D134 |
| `limitations` | the statements the record must carry, each with its authority | [G p.2, 15, 19, 34] |
| `evidence_map` | every `docs/traceability.md` row whose work package includes PB6 | [G p.2] |
| `enduring_rule`, `enduring_rule_body` | [G p.36] verbatim, with the body pinned to the same string `reports/gate_c/record_schema.json` pins | [G p.36] |
| `determinism` | `regeneration_sha256`, `bit_identical`, `content_assertions_passed` and the note that bit-identity alone is not the acceptance | [G p.2]; plan PB6 |

### 2.1 `source_manifest` ([G p.2] "the source snapshot, code version")

* `code_commit`, `code_source_sha256` — the **record's own** code version (the commit that generated
  it, and the digest of `src/aiquant` at that commit; the same discipline `make gate-a` follows).
* `uv_lock {path, sha256}`, `python_version`, `package_version`.
* `crypto_spec {path, status, file_sha256, canonical_sha256, note, records_manifest_form,
  prior_version_provenance, pb2_audit_cross_check}` — read live with
  `aiquant.crypto.spec.load_frozen_crypto_spec` (any status other than the loader's frozen status
  refuses). The note states that `file_sha256` is the spec file's byte digest and
  `canonical_sha256` is the canonical-JSON digest every run stores; they differ and neither
  replaces the other. `records_manifest_form` publishes the `records.manifest_form` section the v3
  addendum added (its required keys, the manifest file, the additive blocks and the baseline hash
  keys — read from the spec, never retyped), and the record **enforces** it: a freeze that omits a
  required key refuses. `prior_version_provenance` publishes the additive-version lineage: the live
  status, the frozen pair's own status and canonical hash (from its freeze), and the statement that
  the pair is not rebased and nothing re-runs ([G p.9, 16]). `pb2_audit_cross_check` records the
  PB2 audit's own spec version and digest and says in its note that a mismatch is the version
  lineage, not a data change.
* `frozen_baselines` — read from `reports/pb5/baseline_freeze.json`: `code_commit`,
  `code_commit_short`, `frozen_at_utc`, `frozen_before_search`,
  `spec_status`/`spec_file_sha256`/`spec_canonical_json_sha256` **as the freeze recorded them**,
  the per-baseline `{module, canonical_hash}`, the denominators and the cost-scenario label. This is
  the [G p.2] "code version" of the *published numbers*, distinct from the record's own commit; the
  record states both and a test asserts the two are reported separately.
* `data_snapshots` — the freeze's `data_snapshots` block: the kline/funding/mark/spot manifest
  identities (path, sha256, snapshot ids), the membership log's identity, the exchangeInfo and spot
  exchangeInfo identities, `terms_tiers`, the loaded row counts, and the run's `source_digest` —
  so every verdict traces to the exact inputs ([G p.5] "every run resolves all logical table names to
  exact snapshot IDs"; `specs/pb5_design.md` section 4.5).
* `market_data` (B1 evidence): from `reports/pb1/source_by_instrument.json` — `adapter_commit`,
  `provider`, `schema`, `generated_at_utc`, the per-feed file/row/symbol counts (`feeds`), the
  coverage lists, the `failures` count and the `ambiguities` count; from
  `reports/pb2/universe.json` — `schema`, the decision window and counts
  (`header.dataset`), the membership-log identity (`file`, `rows`, `sha256`), the input manifest
  hashes, the parameter values, `contract_family_counts` and the report's own limitations count.
* `shared_engine` — the equity account pair (`reports/runner/account_performance.json`): its
  `code_commit`, `schema`, the run's completion counts (`summary.runs`, `complete_runs`,
  `segments`, `flat_segments`, `engine_raises.total`) and the spec identity its header records.
  Crypto sits on the same shared engine ([G p.12]); this block is its identity, referenced (not
  repeated) by `engine_agreement`.
* `frozen_artifacts` — every pinned input with its SHA-256 and where that pin is recorded.
* `documents` + `documents_note` — `docs/exceptions.md`, `docs/decision_log.md`,
  `docs/verification_log.md`, `docs/plan_phase0b.md`, `docs/status.md`, `docs/traceability.md` are
  **recorded, not pinned**: they grow by design and a new decision row must not break `make gate-b`;
  the exception register is parsed live from the file it names.

### 2.2 `checks_performed`, `test_suites` ([G p.2] "checks performed")

The module runs, in a fixed order (never re-sorted), the committed and manifest-locked oracles of the
work packages the record rests on, two **independent replays** and one **read-out**:

| check id | command | what it measures |
|---|---|---|
| `pb2_universe_fixtures` | `tests/fixtures/hand/pb2/verify_oracle.py` | the eligibility/universe oracle (71,465 checks) |
| `pb3_ledger_fixtures` | `tests/fixtures/hand/pb3/verify_oracle.py` | the ledger oracle (9,930 checks) |
| `pb4_report_fixtures` | `tests/fixtures/hand/pb4/verify_oracle.py` | the cost/risk/stress oracle (648 checks) |
| `pb5_baseline_fixtures` | `tests/fixtures/hand/pb5/verify_oracle.py` | the baselines oracle (8,766 checks) |
| `pb3_ledger_replay` | `python -m aiquant.crypto.ledger_cli --fixture pb3` | slow reference vs fast engine over every pb3 program: per-program digest, largest single-event residual, total, applied tolerance, verdict, the five-component decomposition, and the `OVERALL` digest |
| `pb4_tolerance_block` | `python -m aiquant.gates.tolerance_readout` | the pb4 report's own published tolerance block (`sum_of_per_event_bounds`, `materiality_cap`, `mean_account_equity`, `applied_total_tolerance`, the bound/cap flags, the unexplained events) as one canonical JSON line, plus the report digest |
| `pb4_tolerance_replay` | `python -m aiquant.crypto.ledger_cli --fixture pb4` | the PD13 v2 larger-ledger application (events, applied tolerance, verdict), the carry stress, the class-(iii) ordering sensitivity and the cost-scenario statement; its printed tolerance line is cross-checked against the read-out's block |

Each check first re-hashes every `MANIFEST.sha256` line of its fixture directory (the same guard
`make oracles` applies) and refuses on any mismatch; then the command's exit status, success marker
and count/pin patterns are enforced. The record publishes, per check: the argv, the evidence files
with their digests, the manifest verifications, the exit code, the check count, the named pins, the
marker and the stdout SHA-256 — the `CheckResult` form of `aiquant.gates.checks`, unchanged, so the
two gate records publish the same shape.

Two replays are the [G p.34] B2 "independent replay": they run the committed, manifest-locked fixture
worlds through **both** implementations and print what each produced; the record parses the printed
readings (exact decimals to `Fraction` via `Decimal`) rather than recomputing them.

`test_suites` cites, with collected counts (collected here, run by `make check`):
`tests/unit/crypto` (the crypto units), `tests/integration` (the fixture-driven integration tests),
`tests/property` (ledger identity under randomized streams), `tests/pit` (leakage/prefix tests),
`tests/repro` (two-run reproducibility) and `tests/unit/gates` (this record's own tests).

### 2.3 `gate_ledger` — the B1/B2 rows ([G p.34])

`B_ROWS` transcribes the two crypto rows of the [G p.34] compact gate ledger **character for
character** (PB6-1), with the [G p.34] texts pinned as schema `const`s:

* `b1`: gate `B1: market data`; required evidence `Historical symbols, eligibility ledger, gap
  classification`; decision if missing `Restrict the sample or market branch explicitly.`
* `b2`: gate `B2: mechanics`; required evidence `Funding/mark/fee ledger, contract rounding,
  independent replay`; decision if missing `Block crypto strategy promotion.`

Each row carries `verdict` ∈ {`satisfied`, `partially_satisfied_with_exception`, `not_satisfied`},
`verdict_basis`, `decision_if_missing_triggered` (= `verdict == "not_satisfied"`, exactly as Gate A
derives it), the `evidence` list (check / artifact / decision / reading / exception pointers, each
with the digest or count it points at) and `narrow_exceptions` — the ids of the open exceptions whose
register `gate / WP` cell names that B gate.

Verdict derivation (PB6-4, derived — never asserted):

* `b1` is `satisfied` when the PB1 matrix and the PB2 audit are present, pinned and non-empty
  (decisions > 0, instruments > 0, a published membership-log identity with rows > 0). Its
  `narrow_exceptions` carries **E4**: the register associates the LTW limitation with B1, but
  [G p.15] states that "Gate B can pass the venue engine while marking exact LTW replication
  LIMITED", so E4 narrows a *claim* and does not make the B1 evidence partial.
* `b2` is derived from two measured facts, never from a constant:
  * `not_satisfied` when the [G p.19] agreement is not verified — a measured decomposition reports
    `blocks_promotion` (a difference outside the applied tolerance). The B2 evidence does not hold
    up, so the [G p.34] remedy is the record's decision: `block_crypto_strategy_promotion`. This
    state is unpublished only in the sense that it must first be *measured*: a parity check that
    blocks exits the replay non-zero and the builder refuses to write a record at all (section 7),
    while a passing parity whose decomposition still exceeds the applied tolerance publishes the
    block as the B2 row's verdict and the decision.  The record is never a green row over a failed
    reconciliation.
  * `partially_satisfied_with_exception` when a verified agreement exists but the [G p.19] second
    comparison is unavailable (`engine_agreement.finer_data_replay.status == "unavailable"`, the
    recorded state while E5 is open); `satisfied` otherwise. `decision_if_missing_triggered` stays
    `false` here: the B2 required evidence (funding/mark/fee ledger, contract rounding, independent
    replay) exists; what is missing is the finer-data replay, which E5 documents.
* A missing input never produces a `not_satisfied` row: the builder refuses to assemble a record
  whose declared evidence does not exist (section 7). The two decision-if-missing outcomes are
  exercised by tests over synthetic ledgers, so the [G p.34] rule is operative code, not
  decoration.

### 2.4 `engine_agreement` ([G p.19])

Verbatim quotations: the agreement requirement and the tolerance sentence, the finer-data sentence,
and the final two sentences (`G_P19_ENGINE_AGREEMENT`, `G_P19_TOLERANCE`, `G_P19_FINER_REPLAY`,
`G_P19_SHARPE_NOT_ENOUGH`), all pinned as schema `const`s.

* `unexplained_residuals_block_promotion: true` — with the rule text: an unexplained P&L residual
  blocks promotion regardless of the totals, and a broad Sharpe agreement rule is not enough.
* `tolerance_applied` — read from the crypto spec's `tolerance` rows (PD13 v2/D85): the
  small-fixture `$0.01`, the per-event bound `max($0.01, 2 x lot-step notional at that event's
  price)`, the materiality cap `1 bp x mean account equity`, the publish rule and the
  `unexplained_residual_action`.
* `replays` — one row per pb3 program (parsed from the replay's stdout): program id, the reference
  digest, the largest single-event residual and its event index, the total residual, the applied
  tolerance, the verdict, and the decomposition `{timing, fills, rounding, costs, margin_events,
  total, unexplained}`. All quantities are decimal strings of the **exact** values parsed from the
  printed decimals.
* `largest_observed_per_event_residual` — the maximum over the programs (with the program and event
  it occurred at), plus `applied_tolerances` (min/max/count) and a boolean
  `largest_residual_within_applied_tolerance`.
* `materiality_cap_check` — from the pb4 report's own published tolerance block (PB6-13): the
  event count, `sum_of_per_event_bounds`, `materiality_cap`, `mean_account_equity`,
  `applied_total_tolerance`, the bound/cap flags and the unexplained events, plus `cap_binding`
  (= the materiality cap is the smaller side of the min). The build verifies
  `applied == min(bounds, cap)` and `cap == 1 bp x mean equity` from those figures and
  cross-checks the pb4 replay's printed line against the block; a block that breaks either
  identity refuses.
* `difference_decomposition` — one entry per [G p.19] component (`timing`, `fills`, `rounding`,
  `costs`, `margin_events`) plus the residual `unexplained` term, each with the maximum absolute
  measured value across the replays, a `verdict` and a `basis`. The verdict rule (PB6-6, stated in
  the record and derived in code):
  * `no_measured_difference` — the measured value is exactly zero in every program;
  * `within_the_applied_tolerance` — non-zero, but every contributing program passed its parity
    check with its total residual inside its applied tolerance; the basis names the declared cause
    of the numeric difference (the fast engine's NumPy float64 arithmetic, `specs/pb3_design.md`:
    "All money/quantity fields are exact `Fraction` in the reference and `float64` in the fast
    engine") and the measured magnitude relative to the $0.01 small-fixture tolerance;
  * `exceeds_the_applied_tolerance_blocks_promotion` — otherwise; the section's `verdict` then
    becomes `blocked_pending_investigation`, `blocks_promotion` is `true`, and the record may not
    claim engine agreement.
  In a written record every program passed (a failing replay exits non-zero and the check refuses),
  so the third state is exercised by tests over synthetic readings.
* `position_changes_funding_and_fees` — the [G p.19] statement that position changes, funding and
  fees reconcile exactly apart from declared rounding, with the measured basis (the residuals above,
  the per-event bounds, and the pb3 oracle's own agreement count).
* `replay_stress_readings` — the pb4 replay's own printed readings (its digest, the cost-scenario
  statement, the capacity line, the class-(iii) ordering sensitivity, the carry-stress outcome
  and the trend refusal), published as one block.
* `agreement_reading` (PB6-11, `recorded_for_ratification`) — the reading the record applies to
  [G p.19] (the PB3/PB4 ledger pair IS the two implementations for the fixed baselines) with its
  measured basis; it appears on page one.
* `two_implementation_independence` — the writing requirement of plan PB3: `engine.py` must not
  import, call or share state with `reference.py`, checked by an AST/import scan test; the record
  points at that test and at the design statement.
* `shared_engine` — a pointer to `source_manifest.shared_engine` (the equity account pair, D131:
  36/36 runs complete, 0 recorded engine raises) as the shared engine's own identity.
* `finer_data_replay` — `status: "unavailable"` with the E5 pointer: no sub-hourly bars are acquired
  in 0B, so the [G p.19] "realistic delayed/finer-data replay" cannot run; the claim it prevents and
  the PD20 bar-level fallback are stated.

### 2.5 `baseline_verdicts` ([G p.15, 16])

* `verdict_label`: `VENUE ADAPTATION`, plus `venue`, `sample`, `spec_version` and
  `spec_canonical_sha256` — read from the report header and the freeze (`venue`, `sample_dates`,
  `spec_status`, `spec_canonical_json_sha256`).
* `source`: the three frozen files with their digests; `frozen_before_search: true` as the freeze
  records ([G p.16] "Save these fixed baselines before agent search").
* `labels`: the report's own `labels` block (read, never retyped) and its
  `forbidden_label_absent` flag (the [G p.15] "total crypto market" string is asserted absent by
  PB5; the record re-publishes the flag).
* `baselines`: one row per baseline (`trend`, `xsmom`, `carry`, `venue_benchmark`) with its report
  label, its denominator (value and label, [G p.9] one denominator per baseline), the freeze's
  module path and canonical hash, its cost scenarios (present, and no headline selecting one —
  [G p.16]), and `traces_to` so every baseline verdict connects to the frozen artefacts
  ([G p.5, 16, 36]): the spec canonical hash, the freeze's code commit, and the snapshot ids by
  **count + digest + pointer** — the ids themselves are published once, verbatim from the freeze,
  in `source_manifest.data_snapshots` (PB6-16: repeating 81,738 ids in four rows pushed the
  record to 13.98 MB, over the 10 MiB budget; ids-once is 2.87 MB and the digest is recomputable
  from the record), with `snapshot_ids_rule` = sha256 of the newline-joined sorted ids.
* `aggregation` — the report's own reading-precision record, published verbatim (`mode`,
  `precision`, `max_exact_aggregation_digits`, `note`) plus the reading rule: an aggregate
  carrying an aggregation record is a **bounded** reading at that precision, never an exact
  value; every aggregate without one is exact (D137). Null when the report carries none.
* `funding_coverage` — the header's block (found/expected settlements per baseline) published
  verbatim with its reading rule: a settlement whose mark the venue's tape does not carry is
  skipped and recorded, never valued at a guessed number ([G p.7]; the class-13 decision, D135).
  Null when the report records no hole.
* `comparators`: the report's comparators block (BTC buy-and-hold, cash) with the [G p.15] statement
  that the equal-weight benchmark is never the "total crypto market return".
* `no_flattering_window`: [G p.16] "Evaluate 1x/2x/3x execution-cost scenarios without selecting the
  most flattering window", with the report's own statement as its basis.

### 2.6 `literature_anchor` ([G p.15], [S13])

* `citation`: the [S13] reference exactly as [G p.39] prints it — `Liu, Y., Tsyvinski, A., and Wu, X.
  (2022). Common Risk Factors in Cryptocurrency. Journal of Finance, 77(2), 1133-1177.` — plus the
  NBER working-paper landing page as the public anchor and the note that the guide's venue-specific
  rules are explicitly adaptations. Pinned as a schema `const`.
* `guide_anchor`: the [G p.15] sentence pair (the literature anchor paragraph).
* `definition_sheet`: the eight fields [G p.15] names — `sample`, `price_filters`,
  `market_cap_inputs`, `return_interval`, `sort_timing`, `breakpoints`, `weights`,
  `missing_value_rules` — each carrying `status` and `note`. The sources available in 0B are the
  guide page and the [S13] citation; the paper's own tables are **not** in the repository and no
  author data or code were acquired (E4). Therefore each field is either transcribed from a source
  in the repository or recorded as `not_stated_in_the_available_sources`, with the reason. **No
  number is invented, and a field is never filled from general knowledge of the paper** (PB6-7).
* `what_prevents_replication`: the named inputs — no trustworthy point-in-time market-capitalisation
  panel, no author data or code, no author portfolio series to compare against on a common sample
  (E4), and (from the definition sheet) the fields whose values the available sources do not state.
* `numerical_reconstruction_attempted: false` — [G p.15] permits an attempt "only if those inputs
  and dates are available"; they are not, and the record says so.
* `liquidity_sort_rule`: the [G p.15] size-data rule verbatim, plus the statement that a
  low-volume-minus-high-volume portfolio is a liquidity sort and **never** the LTW size factor, and
  that true size replication is reported unavailable.
* `venue_adaptation`: the [G p.15] VENUE ADAPTATION paragraph verbatim and the [G p.15]
  `Gate B can pass ...` statement verbatim, with `exception: "E4"`.

### 2.7 `exceptions` ([G p.34] "Exceptions must be narrow")

Every **open** row of `docs/exceptions.md` (E1–E5) parsed live, then the record-local `L-*` rows,
each in the narrow form: `id`, `source`, `register_row`, `opened_on`, `missing_evidence`,
`claim_prevented`, `work_still_permitted`, `fallback`, `closure_condition`, `gate_wp`,
`closed_on`/`closure_evidence` (`null` while open) and `on_page_one: true`. A register row is
transcribed, never edited; the register stays the owner of the `E<n>` ids.

Record-local limitations (never `E<n>` rows):

* `L-PB5-MANIFEST-FORM` (PB6-3, **closed 2026-10-12**): `specs/crypto_spec.yaml` recorded no
  `records.manifest_form` section although the pb5 fixture cited one, so the crypto report's
  manifest key set was the fixture's own `required_keys` contract
  (`specs/pb5_design.md` section 8.7, the PK5 escalation E7). The controller's E7 decision
  (2026-10-12) closed it with the v3 spec addendum — the `records` section now carries
  `manifest_form` / `manifest_file` / `manifest_additive_blocks` / `manifest_baseline_hashes` /
  `manifest_prior_version_provenance`, the written reason is `metadata.version_3_change_reason`,
  and the loader requires `FROZEN_v3`. The row is carried **closed** with its closure evidence
  (PB6-10: a register-style row is never deleted or rewritten, closed instead — the row shows the
  history and the closure is part of the record rather than only of a design doc). A closed row is
  never listed among a B row's `narrow_exceptions`.
* `L-LTW-DEFINITION-SHEET`: the [G p.15] definition sheet cannot be completed from the sources
  available in 0B (PB6-7). The paper's sample, filters, inputs, interval, sort timing, breakpoints,
  weights and missing-value rules are not stated in [G] or in the [S13] entry, and the paper itself
  is not in the repository. Claim prevented: that the definition sheet is a faithful transcription of
  the paper's own methodology. Work still permitted: the venue-adapted baselines and the economic
  reference; the E4 closure brings the paper's inputs.
* `L-0C-CAMPAIGN-GATE`: Gate B does not itself authorise a certification campaign: `docs/plan_phase0c.md`
  section 9.1 requires a signed Gate B record first (and this record is unsigned by construction).
  Claim prevented: that an unsigned record ends the gate. Fallback: the controller's D-row decision,
  as with D134 for Gate A.

### 2.8 `decision` ([G p.2])

* `outcome` ∈ {`accept_gate_b_with_documented_limitations`, `restrict_the_sample_or_market_branch_explicitly`,
  `block_crypto_strategy_promotion`}, derived from the B rows:
  * `b1` not satisfied → `restrict_the_sample_or_market_branch_explicitly` (the [G p.34] B1 text);
  * `b2` not satisfied → `block_crypto_strategy_promotion` (the [G p.34] B2 text; taken when both
    rows fail, since blocking promotion is the stronger action);
  * otherwise → `accept_gate_b_with_documented_limitations`.
* `outcome_basis`, `b_row_verdicts`, `b_rows_with_an_open_exception`,
  `decision_if_missing_triggered` (the failing row keys), `insufficient_evidence_rule` (the [G p.2]
  quote), `reproducibility_rule` (the [G p.2] quote) and `signed_by_controller: false`.
* The record also carries the [G p.2] phase question and product ("Does the engine account correctly
  for the target crypto market?" / "Historical universe, crypto baselines, event ledger") and states
  that insufficient independent evidence is never converted into a positive result.

### 2.9 `sign_offs` ([G p.34] "Who signs what"; D4/D134)

Four rows — `data_reviewer` (snapshots and mappings: the PB1/PB2 snapshot ids, the eligibility
ledger and the universe mappings), `implementation_reviewer` (deterministic fixtures: the pb2–pb5
oracles and the two ledger replays), `statistical_reviewer` (in 0B no split/null/inference code
exists — that is 0C's subject; the Phase 0B object of this role is the baseline metric code and the
PD13 v2 tolerance application), `final_reviewer` (holdout access and disposition: no holdout exists
in 0B; the disposition is this record). Each row carries `scope`, `evidence`, `signature_status:
"CONTROLLER-SIGNOFF-REQUIRED"` and `signed_by`/`signed_on_utc` **null**; a test forbids any value,
and `record_status` stays `awaiting_controller_signature`.

### 2.10 `determinism`

`regeneration_sha256` covers the canonical text of the record **without** the determinism block
(non-circular); `bit_identical` compares two independent in-process builds of the payload;
`content_assertions_passed` is declared here and **verified by** `tests/unit/gates/test_gate_b.py`,
which re-reads the committed record, re-hashes every pinned input and asserts the plan's acceptance
list. The note records the D122 lesson: a bit-identical regeneration alone is NOT the acceptance.

---

## 3. The evidence map (which artifact backs which verdict)

| record field | evidence | pinning |
|---|---|---|
| `gate_ledger.b1` | `reports/pb1/source_by_instrument.json` (+`.md`), `reports/pb2/universe.json` (+`.md`), the `pb2_universe_fixtures` check, the membership-log identity published by the PB2 header, E4 | the two PB1 reports' own committed bytes; the PB2 pair as accepted in D116 |
| `gate_ledger.b2` | the pb3/pb4/pb5 oracles, the two ledger replays, the crypto spec's tolerance/gates rows, E5 | fixture manifests + the printed digests (`OVERALL 8707a619…`, pb4 `c8c8fb43…`) recorded in D108/D121 |
| `engine_agreement` | the two replay checks' parsed stdout; the spec's `tolerance` rows; `specs/pb3_design.md`'s float64 statement; the AST independence test | the replays re-run at build time; their digests are asserted against D121's recorded values by test |
| `baseline_verdicts` | `reports/pb5/baselines.json` (+`.md`), `reports/pb5/baseline_freeze.json` | the accepted pair's digests (recorded in `docs/verification_log.md` + the D-row when the pair is accepted) |
| `literature_anchor` | [G p.15] and [G p.39] quotations; `docs/exceptions.md` E4; `specs/pb5_design.md` section 4.5 labels | quotations as schema `const`s |
| `exceptions` | `docs/exceptions.md` (live parse) + the record-local `L-*` rows | register transcribed, never edited |
| `limitations` | the [G] quotations it carries | schema `const`s |
| `evidence_map` | `docs/traceability.md` rows whose work package includes PB6 (T95, T97, T98, T99, T102, T127, T133, T134, T135, T136, T139) | a parsed PB6 row without a pointer raises |

---

## 4. Acceptance tests (plan PB6 + plan sections 7 and 8) and how each is satisfied

Plan PB6 acceptance, verbatim requirement → test:

**The committed record (F2).** `test_the_committed_record_regenerates_bit_identically` re-reads the
committed `reports/gate_b/gate_b.json` and `.md`, validates the schema, asserts the whole content
list below, re-hashes every pinned input live, checks the replay pins against
`crypto_checks.ACCEPTED_REPLAY_DIGESTS`, and rebuilds the payload from the record's own recorded
evidence (dropping only the fields that move with the live tree: `determinism`, the record's own
`code_commit`/`code_source_sha256`, and the documents that grow by design). While the PB5 pins are
unfilled the record cannot exist and the test **skips with that reason**; filling the pins (PB6-9)
exercises it, so the plan's "content assertions, not just regeneration" is verified on the real
artifact and not only on the synthetic tree.

1. "the record regenerates bit-identically from the manifest" →
   `test_the_pure_builder_is_deterministic` (two builds, one canonical text) and, on the committed
   record, `test_the_committed_record_regenerates_bit_identically` (`make gate-b` twice; the printed
   digests equal the committed files' digests, and `reports/gate_b/gate_b.md` is the rendering of
   the committed json).
2. "content assertions, not just regeneration" →
   `test_bit_identity_alone_is_not_the_acceptance`: a record whose payload is bit-identical yet
   whose content was mutated (a dropped B-row text, a signature value, a blanked exception field)
   fails the assertion predicate — proving the assertions are not vacuous and that byte equality
   cannot satisfy acceptance. Plus `test_a_doctored_record_is_rejected` over eight mutations.
3. "the B1 and B2 rows are present with their `[G p.34]` decision-if-missing text" →
   `test_the_b_rows_carry_the_exact_p34_texts`, against a second, independent transcription of the
   table (the test's own `G_P34_ROWS`), and the schema `const`s.
4. "the parity tolerance actually applied is stated with the largest observed per-event residual and
   the materiality cap check" → `test_the_parity_tolerance_and_the_largest_residual_are_published`
   (the readings equal the replay's parsed output; the largest residual is the max over programs and
   sits inside the applied tolerance) and `test_the_live_replays_publish_the_recorded_digests`
   (pb3 `8707a619…`, pb4 `ef92f426…` — the pb4 report publishes the spec identity, so its digest
   moved with the v3 addendum; escalation 4). The cap figures are the pb4 report's own published
   block, asserted by `test_the_materiality_cap_figures_are_the_pb4_reports_own`.
5. "the engine-agreement difference decomposition reports its verdict per component (timing, fills,
   rounding, costs, margin) and states that unexplained residuals block promotion" →
   `test_the_decomposition_has_a_verdict_per_component` (exactly the five components plus the
   `unexplained` term, each with a verdict from the stated vocabulary and a non-empty basis) and
   `test_unexplained_residuals_block_promotion_is_stated`.
6. "the LTW-LIMITED exception and every open exception appear on page one AND in the appendix in the
   narrow form" → `test_every_open_exception_is_on_page_one_and_in_the_appendix` (every register
   row's five narrow-form fields non-empty; the id present in both halves of the markdown) and
   `test_the_ltw_limitation_is_prominent` (E4 and the `exact LTW replication LIMITED` verdict label
   on page one).
7. "the sign-off roles/names/dates are recorded" →
   `test_the_four_sign_off_roles_are_recorded_and_unsigned` (four roles, the marker, `null`
   name/date, `record_status`, `signed_by_controller: false`).
8. "every baseline verdict traces to frozen artefacts (spec hash, code commit, snapshot ids)" →
   `test_every_baseline_verdict_traces_to_frozen_artefacts` (each row's `traces_to` equals the
   record's spec canonical hash and the freeze's code commit, and carries at least one snapshot id),
   plus `test_the_declared_pins_are_the_accepted_ones` and the committed-record test below against
   the live files.
9. "a bit-identical regeneration alone must NOT satisfy this acceptance" → requirement 2 above.

Plan section 7 / 8 additions: the record's own suite is cited in `test_suites`
(`tests/unit/gates`); `make gate-b` twice prints an identical pair (the repro test).

Refusals (plan: "typed refusals for every missing/unreadable input") →
`test_each_declared_input_refuses_when_absent` (parametrised over `FROZEN_INPUTS` + the spec +
the register + the traceability file: the refusal names the input), `test_a_moved_pinned_byte_refuses`
(a re-written pinned file refuses; the message names the pin), `test_an_unpinned_artifact_refuses`,
`test_a_malformed_register_row_refuses`, `test_an_unmapped_pb6_traceability_row_refuses`,
`test_a_failing_check_refuses_and_writes_nothing` (F7: `main` exits 2, writes nothing, and the
manifest-level refusal holds), `test_the_record_conforms_to_its_schema`
(a mutated record fails schema validation), and `test_make_gate_b_refuses_today_naming_the_missing_baselines`
(the recorded Phase-1 state: `make gate-b` exits 2 naming `reports/pb5/baselines.json` etc.).

Synthetic assembled records: `tests/unit/gates/test_gate_b.py` builds a complete fake input tree in
`tmp_path` — small artifacts matching the writers' documented schemas
(`reports/pb5/baselines.json`/`.md`, `reports/pb5/baseline_freeze.json`, `reports/pb2/universe.json`,
`reports/pb1/source_by_instrument.json`, `reports/runner/account_performance.json`,
`docs/exceptions.md`, `docs/traceability.md`, a copy of the real `specs/crypto_spec.yaml`) — and
asserts the whole acceptance list over the record assembled from them, with the check results
injected (the fake tree has no fixtures). The production default path is the real repository.

---

## 5. Invariants

1. **No invented number.** Every published quantity is read from a pinned artifact or parsed from a
   check's stdout. A field the inputs do not carry raises; it is never defaulted.
2. **No partial record.** A refusal writes nothing: no file is created, no placeholder value exists
   anywhere in the module.
3. **Never a rebase.** A pinned artifact whose digest moved raises; the record is regenerated from
   the accepted artifact, never from a moved one.
4. **Recording is not pinning.** `docs/*.md` are recorded with digests and are never pinned.
5. **A builder never signs.** Every signature row carries the marker with a null name and date.
6. **Determinism.** Two builds from one bundle produce one canonical text; the payload digest is
   computed over the record without its `determinism` block; no clock, no randomness, no set
   iteration order leaks into the output (all collections are sorted before publication).
7. **Page one and appendix.** Every open exception and every load-bearing limitation appears in
   both halves of the human record.
8. **The record reads no `data/` path** and never executes a shell (constant argument vectors only).

---

## 6. The 0B must-nots (`prohibited_claims`)

| id | statement (short) | authority |
|---|---|---|
| Q1 | exact LTW replication / a reconstructed crypto size factor | [G p.15]; E4 |
| Q2 | calling the equal-weight venue benchmark the total crypto market return | [G p.15] |
| Q3 | calling a low-volume-minus-high-volume portfolio the LTW size factor | [G p.15] |
| Q4 | fine-grained fill/delay realism validated on sub-hourly data | [G p.19]; E5 |
| Q5 | a volatility target as a promised risk outcome | [G p.19] |
| Q6 | realistic liquidation modelling | [G p.19]; PD8 |
| Q7 | dollar neutrality as beta neutrality | [G p.19] |
| Q8 | a stablecoin-denominated return as a USD return during a depeg | [G p.19]; PD12 |
| Q9 | a headline among the 1x/2x/3x scenarios / the most flattering window | [G p.16] |
| Q10 | the cost scenario as a venue fee quote / a historical fee schedule that is not archived | [G p.18]; PD10 |
| Q11 | a spot long/cash study that leaves the perpetual branch validated | [G p.13]; PD29 |
| Q12 | crypto strategy promotion or Phase 1 from an unsigned record | [G p.2, 34] |
| Q13 | zero for a missing value / a forward-filled executable price or capacity | [G p.7, p.14] |
| Q14 | unverified equity data or learned equity parameters determining crypto search settings | [G p.12] |

---

## 7. Failure modes (every one is a typed `GateBError`, and none writes a record)

| failure | message names | test |
|---|---|---|
| a declared input file is absent | the path and the command that produces it | `test_each_declared_input_refuses_when_absent` |
| a declared input is present but not JSON / not an object / missing a required key | the path and the key | `test_an_unreadable_input_refuses` |
| a pinned artifact's bytes moved | the path, the accepted pin and the live digest | `test_a_moved_pinned_byte_refuses` |
| an artifact is required but has no accepted pin recorded yet (the Phase-1 PB5 trio) | the path and the pending pin's source | `test_an_unpinned_artifact_refuses` |
| the crypto spec is not the loader's frozen status | the spec path and its status | `test_a_spec_that_is_not_frozen_refuses` |
| a fixture manifest is not the frozen one | the manifest and the differing file | `test_a_failing_check_refuses_and_writes_nothing` |
| an oracle exits non-zero or omits its marker | the check id and the tail of the output | idem |
| a ledger replay exits non-zero (a blocking parity) | the check id and the printed problem | idem |
| a register row is malformed / the register is absent | the register path and the row | `test_a_malformed_register_row_refuses` |
| a PB6 traceability row has no evidence pointer | the traceability path and the row ids | `test_an_unmapped_pb6_traceability_row_refuses` |
| the assembled record fails its own schema | the schema path and the violation | `test_the_record_is_validated_against_its_schema` |
| two builds of one bundle differ | the payload digest | `test_the_pure_builder_is_deterministic` |

---

## 8. Spec ambiguities and recorded choices (no silent guessing)

* **PB6-1 Verbatim policy** — quotations are taken from the PDF text layer with the characters the
  file carries; a hyphen is never rewritten as an en dash (and vice versa). Pinned as schema consts.
* **PB6-2 Register/traceability parsing** — `gate_b.py` implements its own parsers instead of
  importing `gate_a`'s (which are bound to WP13 and raise `GateAError`), and a test asserts the two
  parsers agree field for field on the live register, so the formats cannot drift apart.
* **PB6-3 The E7 `records.manifest_form` item** — **CLOSED 2026-10-12** by the controller's E7
  decision and the v3 spec addendum (section 2.7, PB6-10): the spec carries the `records`
  section, the loader requires `FROZEN_v3`, and the record-local row `L-PB5-MANIFEST-FORM` is
  carried closed with its closure evidence. The controller still owes the D-row.
* **PB6-4 The B-row verdict derivation** — derived from measured facts (section 2.3): `b1` is
  `satisfied` with E4 carried (the row's evidence exists; [G p.15] says Gate B may pass while
  marking exact LTW replication LIMITED); `b2` is `not_satisfied` when the measured [G p.19]
  decomposition reports a block — a missing *input* refuses instead, so a record is only written
  from existing evidence — `partially_satisfied_with_exception` when the agreement is verified but
  the finer-data comparison is unavailable (E5's register cell names B2), and `satisfied` otherwise.
  Both decision-if-missing outcomes are implemented and tested (synthetic ledgers).
* **PB6-5 The signature** — [G p.34] with D4/D134: the record is filled, never signed; the marker is
  `CONTROLLER-SIGNOFF-REQUIRED`, the name and date are null, and a test forbids values. The gate
  *decision* is the controller's D-row (as with D134 for Gate A); the four rows stay reserved for the
  user's explicit signature.
* **PB6-6 The per-component decomposition verdict rule** — stated in section 2.4 and in the record
  itself (each component carries its `basis`). The measured non-zero components are **not** called
  "declared rounding": the declared cause named is the fast engine's float64 arithmetic
  (`specs/pb3_design.md`), and the operative blocking rule stays the parity check's own
  (per-event bound + total vs applied tolerance + the non-rounding-event rule).
* **PB6-7 The definition sheet** — fields the available sources do not state are recorded as
  `not_stated_in_the_available_sources`; the sheet is never completed from general knowledge of the
  paper. This is part of what E4 carries.
* **PB6-8 The record's own code version vs the baselines'** — both are published, in separate
  fields, with distinct meanings (`code_commit` = the commit that generated the record;
  `frozen_baselines.code_commit` = the commit that produced the frozen numbers).
* **PB6-9 PINNED PB5 ARTIFACTS — DONE 2026-10-15.** The accepted pair (D138, launched from
  `76fcb878…`, byte-identical across the concurrent runs) filled the pins:
  `baselines.json` `2b12b896…` (49,395,798 B), `baselines.md` `e50560b5…`,
  `baseline_freeze.json` `47742c94…` (3,036,251 B), all recorded in `docs/decision_log.md` D138
  and the verification log's 2026-10-15 row. Until then `make gate-b` refused and named the
  missing frozen baselines; the two tests that asserted that pre-pin behaviour now assert the
  post-pin one (the pair's digests, code commit, spec status, decision days and sample span).
* **PB6-10 THE E7 ADDENDUM AND ITS CLOSURE** (controller decision 2026-10-12) — the spec gains a
  `records` section, `metadata` moves to v3 with a written reason, and
  `aiquant.crypto.spec.FROZEN_STATUS` moves with it. The addendum is **additive**: no existing value
  changed, the frozen PB5 pair ran under `FROZEN_v2` (its freeze manifest records that version and
  canonical hash) and **nothing re-runs**; no fixture re-derivation was needed (the pb5 fixture's
  spec-hash sites are authoring-time placeholders/`captured_at_authoring` notes, checked by the
  controller). The record's part of the closure: it cites the section it read, enforces the spec's
  required key list against the freeze, and publishes the prior-version provenance
  (`crypto_spec.prior_version_provenance`, `crypto_spec.pb2_audit_cross_check.note`,
  `baseline_verdicts.spec_version_note`, `frozen_baselines.note`). The `L-PB5-MANIFEST-FORM` row is
  closed rather than removed (the register's own rule: never delete, close). Recorded consequence:
  the pb4 replay's report digest moves (it publishes `spec_status` and `spec_sha256`); the pb3
  `OVERALL` digest does not (its event hashes carry no spec field). Both are measurements, and the
  D121 values stay the v2-era acceptance readings.

---

* **PB6-11 THE ENGINE-AGREEMENT READING (the controller's F12 ruling, recorded for
  ratification)** — the [G p.19] "agreement between two implementations" for the *fixed baselines*
  is read as satisfied by the **PB3/PB4 ledger pair**: the baselines run on the ledger's single
  exact path, so the two implementations compared are the slow event reference and the fast engine,
  replayed over the committed fixture worlds at build time. The record publishes this explicitly
  (`engine_agreement.agreement_reading`, `status: recorded_for_ratification`, with its measured
  basis: every pb3 program PASSing its parity check, the pb4 PD13 v2 application and the pb4
  tolerance-block read-out) rather than leaving the reading implicit; the finer-data replay of the
  same section stays the open exception E5. Ratified or amended by the controller.
* **PB6-12 THE STRICTER CONSUMER OF `data_snapshots` (F10)** — the crypto spec declares
  `data_snapshots`/`comparators` *additive* ("never required", so a fixture run's frozen bytes
  cannot move), while this record **requires** `data_snapshots` from the freeze: it is the identity
  block every verdict traces to ([G p.5]). The real `--freeze` writer always emits it (the D135-era
  header/freeze change), so the record is a stricter consumer of the same artifact, not a
  contradiction; a freeze without it refuses, naming the missing block. Recorded here rather than
  bumping the spec a second time.
* **PB6-13 THE CAP FIGURES ARE THE PB4 REPORT'S OWN (F3)** — the materiality-cap arithmetic is
  parsed from the pb4 report's published tolerance block by
  `python -m aiquant.gates.tolerance_readout` (a manifest-guarded check), not derived from the
  spec's starting equity: the record publishes the report's `sum_of_per_event_bounds`,
  `materiality_cap`, `mean_account_equity` and `applied_total_tolerance`, verifies
  `applied == min(bounds, cap)` and `cap == 1 bp x mean equity` at build time, and cross-checks the
  replay's printed line against the block. A block that breaks either identity refuses.
* **PB6-14 THE VERDICT RULES AFTER THE REVIEW (F1, F5, F6)** — (a) the unexplained term counts by
  **magnitude** (`abs(...)`), and the section verdict includes the residual term's own verdict, so a
  signed residual beyond the tolerance can no longer read as agreement; (b) the accepted replay
  digests are **build-time pins** in `crypto_checks.ACCEPTED_REPLAY_DIGESTS` (a moved digest refuses
  without a test), and the parsed pb3 reading must reproduce the replay's own `OVERALL` from its
  per-program digests (a truncated or edited reading refuses); (c) the per-program total and the
  "every program passed" terms are each covered by a killing test.
* **PB6-15 THE COMMITTED-RECORD TEST AND THE NAMING (F2, F7, F8)** — the acceptance runs on the
  committed artifact (`test_the_committed_record_regenerates_bit_identically`, skip-with-reason
  while the PB5 pins are unfilled), the refusal tests are split into a check-level one and a
  `main`-level one that proves nothing is written, and `decision.b_rows_not_fully_satisfied` replaces
  the carried Gate A name `b_rows_with_an_open_exception` (which described a different condition).

* **PB6-16 THE SNAPSHOT IDS ARE PUBLISHED ONCE (the phase-2 size guard)** — the freeze's
  `data_snapshots` identity block carries 81,738 archive snapshot ids; repeating them inside each of
  the four baseline rows made the record 13.98 MB, over the repo's 10 MiB committed-output budget.
  They are now published once, verbatim, in `source_manifest.data_snapshots`, and each baseline
  verdict traces to them by `snapshot_ids_count`, `snapshot_ids_sha256` (the rule is a schema
  `const`) and a pointer. The committed record measures 2.87 MB (json) + 79 KB (md); a test
  recomputes every row's digest from the record's own ids, so the trace is verifiable, not asserted.

## 9. Escalations (the last section by rule)

1. **The E7 spec addendum** (PB6-3, PB6-10) — **DONE 2026-10-12** by the controller's E7 decision:
   the `records` section, the v3 written reason and the loader's status all landed in the same
   commit as this record's closure handling; the row is carried closed with its closure evidence.
   The controller still owes the D-row that records the decision (this work package does not write
   decision-log rows) and the closure wording in the spec is stated in
   `metadata.version_3_change_reason`.
2. **The PB5 pins** (PB6-9) — **DONE 2026-10-15**: the D138 digests are in `FROZEN_INPUTS`, the
   record is generated from the real artifacts and committed, and `make gate-b` runs twice with
   byte-identical outputs.
3. **`docs/traceability.md` status cells**: the file's own rule says the status column is updated by
   the work package that implements and tests the row. The PB6 rows are flipped to
   `implemented (PB6)` when the real record exists (Phase 2), not by the machinery commit, so the
   status never claims more than the tree carries.
4. **The pb4 replay digest moves with the spec version.** `src/aiquant/crypto/ledger/pb4_report.py`
   publishes `spec_status` and `spec_sha256` inside its report, so its canonical digest is a
   function of the spec version by construction: after the v3 addendum the pb4 replay prints
   `ef92f426…` where the v2-era reading (D121) was `c8c8fb43…`. The fixtures, the ledger arithmetic
   and the 648 pb4-oracle checks are unchanged (`make oracles`), and the pb3 `OVERALL` digest is
   unchanged (`8707a619…`) because its event hashes carry no spec field. Both values are
   measurements, recorded in the test with the reason they differ; D121's value stays the v2-era
   acceptance reading.
5. **The freeze's `spec_file_sha256` key.** `aiquant.crypto.spec` exposes the canonical-JSON digest
   as ``CryptoSpec.sha256``, so `baselines_cli.print_freeze` records **the same canonical digest**
   under `spec_file_sha256` and `spec_canonical_json_sha256` — the key name promises the spec file's
   byte digest, which the crypto freeze does not carry. This record therefore publishes both
   digests itself (`source_manifest.crypto_spec.file_sha256` is the byte digest, computed from the
   file) and states in `frozen_baselines.note` that the two freeze keys hold the canonical digest.
   Nothing is invented and nothing is misreported; a future PB5 change that fills the key with the
   byte digest would need a freeze re-issue and a new pin (a controller decision, not this work
   package's).
