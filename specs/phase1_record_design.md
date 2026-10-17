# Phase-1 record (P6) and shortlist freeze (P3) — design

Status: design written before code. Authority: `docs/plan_phase1.md` (FROZEN, D147) §5 rows P3/P6;
the pre-registered end rule of D153 §7 (clarification 2, `docs/status.md` §8); D146 (PD56);
D168 (the bound's scope); D169 (the matched-null design ratified, the harness triggered by a
promotion claim); D170 (0014's refusal and the per-round registry fix). [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (page numbers are the printed
page numbers, the same convention the plan uses).

## 1. Scope

Two committed artifacts close the Phase-1 discovery:

* **P6 — the Phase-1 record**: what was searched (the campaign chain and the registry's PD36
  accounting), what survived (nothing promoted: `R_b = 0` in every campaign), what the holdout said
  (nothing: the seal was never used), the measured runtime/cost, the data versions the chain
  pinned, the exhaustion event that ended the search, the bound's scope as D168 records it, and the
  [G p.36] enduring rule. A null result is a legitimate outcome [G p.2]; the record reports it as a
  measured null, never as a failure to be papered over.
* **P3 — the shortlist freeze**: the frozen selection rule applied to the qualifying families. The
  qualifying set is empty (no candidate reached `frozen_for_validation` in any campaign), so the
  frozen shortlist is empty; P4's single holdout read therefore does not occur and the single-use
  reservation stays intact.

Everything is **read-only over `data/**`**. The only writes are the committed artifacts under
`reports/phase1/`. No live call, no campaign run, no random draw: the generator is a pure function
of committed inputs plus the read-only registry snapshot.

Non-goals: P4 (no holdout read), P5 (no prospective region, no replay), P7 (no UI), paper trading.
The matched-null harness is **not** run (D169: it is triggered by a promotion claim; there is
none).

## 2. [G] pages that govern this work package

| Page | What it fixes | Where used |
|---|---|---|
| p.2 | "A valid final decision can be PASS TO PAPER, REJECT, or INCONCLUSIVE"; insufficient evidence is not converted into a positive result | the verdict: a null discovery, not a promotion |
| p.21 | one-time access receipt; "a sealed historical test controls project access but cannot establish that the model had no prior knowledge" | the holdout proof and the limitation statement |
| p.25 | run 100 certification campaigns per design; `<= 5%` bound; "Scale only within tested limits … keep Phase 1 at the smaller budget"; "Publish runtime and cost alongside error/power estimates" | D168's scope; the runtime/cost block |
| p.26 | the trial registry is the research memory; every attempt remains in the log; the reproducibility receipt; holdout access status may be shown, performance may not | the chain and accounting; the holdout statement |
| p.28 | pilot budget 20 hypotheses / 1,000 unique evaluations; "If none qualifies, produce a negative-result packet with the tested mechanisms, failure causes and total cost"; shortlist limited to three families or one ensemble | the verdict, the failure/rejection aggregates, the shortlist cap |
| p.31 | "An acceptable negative result is a complete scientific outcome: list the hypotheses evaluated, operational failures, cost burden, error-control evidence, candidate rejection reasons and total time/spend. Do not replace an empty shortlist with the least-bad strategy…"; the 1A/1B evidence directory | the record's structure |
| p.32 | "Increase the trial budget only when throughput, storage and matched-budget null controls have all been demonstrated" | D168's matched-null obligation |
| p.34 | gates 1A/1B; narrow exceptions on page one and appendix; sign-off roles; "should seek an independent review before presenting strong performance claims"; "agent output is not a sign-off" | the status, the exceptions block, the sign-off reservation |
| p.36 | "every reported return must connect to a known data version, a permitted decision, an actual simulated holding and a recorded selection history" | the enduring rule, verbatim |

PD56 (D146 ruling (1)) fixes the Phase-1 operating budget as the spec's pilot maxima
(`hypotheses_max = 20`, `unique_evaluations_max = 1,000`, `expression_depth_max = 4`,
`tunable_parameters_max = 2`) with the certified PD52 neighborhood construction; the certified
realized 9/4/0 is *published usage*, not a cap. D168 records that the certified 2.95% bound was
measured at a shallower operating point and does not transfer.

## 3. Inputs and their contracts

### 3.1 Campaign records (`data/reports/phase1/P1-REAL-*/record.json`)

Read-only JSON files. The measured chain has **18 records** (0003–0021 except 0014). Each file is
the canonical JSON written by `phase1.campaign.write_campaign_record`
(`src/aiquant/phase1/campaign.py`): sorted keys, compact separators, UTF-8, no trailing newline, so
`sha256(file bytes) == record_sha256(parsed mapping)`
(`src/aiquant/campaigns/record.py::record_sha256`). The builder verifies that identity and refuses
on a mismatch (`RECORD_NOT_CANONICAL`).

Fields consumed (all optional-value aware; a missing block is `null` plus a written reason, never
zero):

* identity: `campaign_id`, `code_commit`, `design`, `design_role`, `world`, `scale`,
  `spec_sha256`, `proposer_policy_version`, `critic_version`;
* search shape: `budget`, `rounds`, `stages`, `promotion`, `reuse`, `pipeline_exits`,
  `evaluation_failures`, `compile_refusals`, `primary_test_evidence`;
* provenance: `generator_parameters.values.source_klines_manifest`, `source_funding_manifest`,
  `source_mark_manifest`, `source_membership_log`, `decision_days`, `instruments_eligible`,
  `instruments_ranked`, `generator_parameters.tables_hash`, `cache.world_digest`;
* cost: `runtime_cost` (absent in 0003–0007; older shape);
* `rounds` is absent in 0003–0006 (older shape); it is present from 0007.

The chain block copies `budget`, `rounds`, `stages`, `promotion`, `reuse`, `primary_test_evidence`
and `runtime_cost` **verbatim** from the record (with the record's own nulls and null reasons), so a
reader can re-hash the record and see the exact source values. Each row also carries
`record_path` (repository-relative), `record_sha256`, and a `data_version` label derived from the
record's own klines-manifest pin.

### 3.2 The registry (`data/registry.sqlite`)

Opened with SQLite URI `file:<path>?mode=ro` and `PRAGMA query_only = ON`. Only these reads:

* `event` rows with `entity_type = 'campaign'` → the **registered campaigns** (21 in the chain) and
  their lifecycle states;
* `event` rows with `entity_type = 'attempt' AND to_state = 'running'` → the registry's own
  "handed to the evaluator" predicate, used by `aiquant.registry.trials.counts`;
* `trial_attempt` rows (`attempt_id`, `campaign_id`, `canonical_hash`, `outcome`,
  `evaluation_reused`, `reuses_evaluation_of`, `return_vector`);
* `campaign_receipt` rows (`campaign_id`, `manifest_sha256`, `snapshot_ids_json`,
  `release_ids_json`, `decision_table_json`);
* `holdout_access_receipt` count and `event` rows with `entity_type = 'holdout_access'` (both 0).

The logical content read is digested into `registry_query_sha256` (canonical JSON over the sorted
selected rows). The database **file** is not hashed: a WAL checkpoint can move identical logical
content between files. The digest is a property of the read-only snapshot the artifact describes.

Definitions (all mechanical, no judgement):

* **attempt id kind**: proposal `^P1-REAL-\d{4}-A\d{4}$`; neighborhood slot
  `^P1-REAL-\d{4}-A\d{4}-N\d{2}$`. Any other shape refuses (`ATTEMPT_ID_UNRECOGNISED`).
* **PD36 headline**: distinct `canonical_hash` among attempts that recorded a `running` transition
  and have a non-null hash — `aiquant.registry.trials.counts()`'s own
  `unique_evaluated_specifications` predicate, applied across the search. Reported separately for
  proposals and neighborhood slots (they never share a hash in this chain), plus the union.
* **draws**: `trial_attempt` rows (attempts logged), split by kind; the records'
  `budget.hypothesis_proposals` is cross-checked against the proposal row count.
* **reuse hits**: rows with `evaluation_reused = 1` (all proposals); each names its
  `reuses_evaluation_of` prior attempt. Cross-checked against the records'
  `reuse.evaluations_reused`.
* **ceiling arithmetic**: per-campaign `budget.unique_evaluations_max` (1,000) and
  `hypothesis_proposals_max` (20) over the 18 recorded campaigns; used values are the records'
  own. Sums and the maximum per campaign are stated; no percentage is invented.

The controller's journal headline **≈41** (`docs/status.md` §7, the pre-registered exhaustion
entry) is the *running journal approximation* of per-campaign new distinct proposal
specifications. The artifact carries it beside the exact registry measurement and a reconciliation
block: the exact predicate yields 43 distinct evaluated proposals over the whole chain and 39 over
the complete-tape campaigns (0009–0021); the complete-tape per-campaign
`stages.dedup.distinct_specifications` sum is 40. The differences are the counting basis (distinct
canonical hashes across campaigns vs summed per-campaign distinct specifications vs the journal's
rounded display), stated explicitly so no reader mistakes the approximation for the measurement.

### 3.3 The frozen spec (`specs/search_spec.yaml`)

Loaded through `aiquant.search.spec.load_search_spec`; the builder refuses unless
`metadata.status == FROZEN_v4` (`SPEC_NOT_FROZEN`). Values cited: `promotion.shortlist_cap_families`
(3), `promotion.shortlist_cap_selection_rule` (verbatim), `search.historical_holdout_uses` (1),
`search.hypotheses_max` (20), `search.unique_evaluations_max` (1000),
`search.expression_depth_max` (4), `search.tunable_parameters_max` (2). The spec's canonical hash
is the project's `spec.sha256` (00dde96a…), not the YAML file's byte hash.

### 3.4 The certified pins (`reports/gate_c/`)

`gate_c.json` and `manifest.json` are read (committed). The builder extracts: each design's
`certification.designs[].bound_upper_95` (2.95%), `campaigns_reaching_primary_test` (0),
`certified_budget.neighborhood_size` (0), `certified_budget.unique_evaluations_max` (9),
`spec.sha256`/`spec.status`, and `determinism.content_assertions_passed`. It asserts that the Gate C
spec pin equals the loaded spec's hash and that the Gate C record is internally certified; a
mismatch refuses (`CERTIFIED_PIN_MISMATCH`). The Gate C files are hashed into the manifest and are
never written.

### 3.5 The register and the seal

* `docs/exceptions.md`: the five open exceptions E1–E5 (ids, claim prevented, fallback, closure
  condition) are copied into the record with the file's sha256; a row with `closed_on` filled is
  reported as closed, not silently dropped.
* Holdout status: `holdout_access_receipt` count = 0, `holdout_access` events = 0.
  `aiquant.holdout.seal.holdout_access_status(used=0, uses_per_pair=spec value,
  pair_seen=False)` returns `never_used`. The artifact records that status, the zero receipt and
  event counts, and the fact that `aiquant.holdout.seal.SealedReader` is the only exposure path
  and was not invoked, proving the reservation is intact without reading anything sealed. The
  record module deliberately does **not** reference the sealed-root constant: C1's static guard
  reserves that name to `aiquant/holdout/` (PD51, `SEALED_ROOT_REFERENCE`), and the receipt count
  plus the typed status are the evidence the task requires.

## 4. Outputs and data contracts

Under `reports/phase1/` (committed):

| File | Content |
|---|---|
| `phase1_record.json` | The P6 record: verdict, chain, accounting, primary evidence, D168 scope, holdout, runtime/cost, data versions, exhaustion, exceptions/limitations, determinism/content assertions |
| `phase1_record.md` | Human rendering of the same values (no value exists only in the Markdown) |
| `shortlist_freeze.json` | The P3 freeze: empty qualifying set, rule/cap cited, `content_sha256`, the P4-does-not-occur statement |
| `manifest.json` | Inputs and artifact hashes (sha256 + bytes), the input digests, the record's content-assertion verdict |
| `README.md` | The directory's contract and regeneration command |

`phase1_record.json` top level:

```
record_type, schema_version, status, verdict, certified_pins, chain (with older_shape),
accounting, primary_test_evidence, bound_scope_d168, holdout, runtime_cost, data_version,
exhaustion, pipeline_exits, limitations, exceptions, sign_offs, sign_offs_source,
enduring_rule, enduring_rule_source, guide_basis, gate_1a_and_1b, freeze, sources,
content_assertions
```

Missing values are `null` **with an adjacent `*_reason`** (record predates the block, no candidate
reached the stage, no receipt was written, `this_campaign_path_does_not_measure_this_term`). A
missing value is never written as 0.

`shortlist_freeze.json`:

```
freeze_type, schema_version, source, freeze_id, chain, selection_rule {path, value, source,
spec_source, spec_note}, shortlist_cap {path, value, source, spec_source}, qualifying_families [],
frozen_selection [], reason, evidence {campaigns_checked, records, promotion_rows},
holdout {read: false, status, receipt_count, statement}, content_sha256
```

`content_sha256` = SHA-256 of the canonical JSON of the freeze mapping with `content_sha256`
removed. The HTML/markdown rendering does not carry a value absent from the JSON.

## 5. Invariants (content assertions; a failure refuses the write)

* A1: every `record.json` on disk appears in `chain.campaigns`; every registered campaign appears
  either there or in `chain.campaigns_without_record`, each with a written reason.
* A2: every `primary_test_evidence` row in every record appears in the artifact; the artifact's
  p-value set equals the records' set; the arrival count equals Σ `stages.primary_test.reaching`;
  the unexplained arrivals are exactly 0009's three (the field postdates them).
* A3: `promotion.R_b == 0` and `I_b == 0` in every record; `stages.freeze_rule.frozen_for_validation
  == 0` and `stages.shortlist_cap.frozen_families == 0` everywhere; the frozen selection is empty.
* A4: holdout receipts 0, holdout events 0, status `never_used`; the freeze states P4 does not
  occur.
* A5: every runtime sum equals the plain sum of the stated record terms (Decimal arithmetic over
  the recorded strings); records without the block are named.
* A6: the registry cross-checks hold (proposal row count = Σ `budget.hypothesis_proposals`;
  reuse rows = Σ `reuse.evaluations_reused` = 50; the running-event counts are the stated distinct
  counts).
* A7: the data-version groups' `klines_manifest`, `world_hash`, `decision_days`,
  `instruments_eligible`, `instruments_ranked` are constant within each group; receipt pins agree
  with the record pins where both exist.
* A8: the certified pins match the Gate C record and manifest; the spec is FROZEN_v4 and its hash
  equals the Gate C pin.
* A9: 0021's exhaustion row is present: `reused = 8`,
  `no_prior_attempt_of_this_specification = 0`, `unique_evaluations_used = 0`,
  `distinct_specifications = 0`; the end-rule quote is attached.
* A10: every null value carries a reason; no missing value is a zero.

The artifact writes `content_assertions: {passed: true, failures: [], assertions: [...]}`. The
writer refuses to write if any assertion fails, so a committed record is a passing record.

## 6. Determinism

* No timestamp, no wall clock, no absolute path, no generating commit, no random value appears in
  any artifact. Paths are repository-relative (`data/...`, `reports/...`, `specs/...`).
* All mappings are serialized with sorted keys and fixed indentation; all lists have a declared
  order (campaign number, attempt id, p-value, family).
* Decimal sums use `decimal.Decimal` over the recorded strings; no float is introduced.
* The registry read is one transaction (`BEGIN`…`COMMIT` is unnecessary under `query_only`; a
  single connection with a stable read is enough in the absence of a live writer; the digest pins
  what was read).
* `--command check` rebuilds every artifact in memory from the same inputs and compares bytes to
  the committed files; any missing/differing file is a non-zero exit. Two consecutive
  `--command record` runs must produce identical bytes (the test proves it).

## 7. Failure modes (typed, no silent fallback)

| Code | Condition | Effect |
|---|---|---|
| `SCHEMA_ERROR` | an out-of-contract campaign directory, a malformed record file, or a record whose `campaign_id` disagrees with its directory | refuse (exit 3), no write |
| `RECORD_NOT_CANONICAL` | a record file's bytes differ from its canonical JSON | refuse (exit 3), no write |
| `UNEXPLAINED_MISSING_RECORD` | a registered campaign has no record and no declared reason | refuse |
| `ATTEMPT_ID_UNRECOGNISED` | an attempt id is neither a proposal nor a slot shape | refuse |
| `SPEC_NOT_FROZEN` | the spec is not FROZEN_v4 | refuse |
| `CERTIFIED_PIN_MISMATCH` | the spec hash / Gate C pin disagrees | refuse |
| `REGISTRY_READ_FAILED` | the registry is missing or a required table/column is absent | refuse (exit 2/3) |
| `ACCOUNTING_MISMATCH` | the registry and record cross-checks disagree | refuse |
| `CONTENT_ASSERTION_FAILED` | any §5 assertion fails | refuse, listing every failure |
| `ARTIFACT_MISMATCH` | `--command check` finds a missing or differing file | exit 1, listing every file |
| `INPUT_MISSING` | the data root, spec, Gate C record or exceptions register is absent | exit 2 |

No retry, no sleep, no tolerance loosening, no fallback number.

## 8. How the acceptance tests are satisfied

1. **Determinism**: `test_two_runs_are_byte_identical_and_check_passes` builds twice from the same
   fixture inputs and compares the four artifact byte strings; then writes and runs
   `check_artifacts`/the CLI check, expecting zero mismatches. The real-tree check is
   `make phase1-record-check` (run manually at generation time; it needs `data/`).
2. **Completeness**: `test_every_record_on_disk_appears_and_missing_campaigns_are_named` builds a
   fixture with four records (one older-shape), two absent-but-explained campaigns and one refused
   campaign; asserts the chain ids equal the record ids on disk, the missing list equals the
   registered-minus-record set, every missing id has a reason, every fixture `primary_test_evidence`
   row appears (by attempt id), the p-value set equals the records' set, the older blocks are named,
   and the arrival arithmetic includes the pre-field campaign's rows as arrivals with no p-values.
   `test_an_unrecognised_record_directory_refuses_typed` proves an out-of-contract directory is a
   typed `SCHEMA_ERROR`, never a traceback.
3. **Empty shortlist**: `test_the_shortlist_freeze_is_empty_and_cites_the_rule_and_cap` asserts
   zero qualifying families, the spec's rule value and cap 3 are cited verbatim, the reason names
   "no candidate reached `frozen_for_validation`", `content_sha256` recomputes, and the holdout
   statement says P4 does not occur with status `never_used` and receipt count 0.
4. **Read-only**: `test_generation_writes_only_under_reports_phase1` hashes every file under the
   fixture data root and `reports/gate_c/` before and after a full record+write run, asserts no
   change, asserts the only new files are the four declared artifacts under
   `<reports-dir>/phase1/`, and
   `test_the_registry_connection_is_read_only` attempts a write through the module's connection and
   expects `sqlite3.OperationalError`. `test_the_certified_pins_are_copied_not_moved` asserts the
   artifact's spec hash and Gate C bound equal the committed pins.

The plan's P6 acceptance is also met beyond bit-identity: §5's content assertions are computed on
every build and written into the record; the Markdown and JSON cannot disagree because both are
rendered from one in-memory record. The full `make check` (ruff, format, mypy strict, oracles,
pytest) is run on the committed tree.

## 9. Explicit non-claims

* This record does not claim a discovery. It records a measured null: zero promotions in every
  campaign that has a record (`R_b = 0` in all 18), an empty shortlist, no holdout read. The three
  record-less campaigns are stated separately: 0001/0002 have zero registry attempt rows (no
  specification evaluated); 0014's lost round-1 work (D170) makes its absent promotion a
  documentation limitation, never a measured zero.
* It does not claim the certified 2.95% bound transfers to Phase 1; D168 forbids that reading and
  the record states the bound's actual scope as a limitation, never as a control.
* It does not claim the matched-null check ran; the design is ratified and unrun, triggered by a
  promotion claim, and there is none.
* It does not claim independent review; the sign-off rows are reserved for the user, unsigned,
  with the D134 marker convention ([G p.34], agent output is not a sign-off).
