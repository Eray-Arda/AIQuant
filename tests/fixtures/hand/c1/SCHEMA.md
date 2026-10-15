# C1 hand-fixture schema (`schema_version: 1`) — trial registry, state machine and the sealed holdout boundary

Purpose: hand fixtures for **C1 — trial registry and the sealed holdout boundary** ([G p.21, 26]; closes
D17 through PD47). They are written **before** the C1 code exists ([G p.8]) so the builder and the tester
can write the registry tables, the INSERT-time transition triggers, the receipt and the access-control
suite without guessing. Every number below is transcribed from a cited page or computed by hand and
carries a `derivation`; every digest is recomputed by an independent oracle.

Source of truth: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`
(39 pp., v1.0, 4 Oct 2026), pages **21, 26, 28, 34–35** read in full; the frozen plan
`docs/plan_phase0c.md` (D89–D94) §6.0 and §6 **C1** and §7; `docs/search_protocol.md` (C0a, the
[G p.35] SEARCH PROTOCOL record) §(b), (e), (g), (h), 9 and 10; `docs/charter_phase0c.md` (C0a) §3–§6;
`specs/search_spec.yaml` (authored against `DRAFT_v1`; now `FROZEN_v4` — the C0b freeze landed as
`FROZEN_v1` and the C5 re-issues superseded it; v2-v4 changed only `generator.fitted_vector`, `metadata`
and `unresolved`, so the cited leaves are unchanged) `registry.*`, `region_scoping.*`, `promotion.*`;
`specs/wp1_design.md` §3.3–§3.4 (the 0A registry contract C1 extends); `docs/future_info_access_policy.md`
§§5–7; `docs/decision_log.md` D17 and D89; `docs/exceptions.md` (no exception is opened by these
fixtures). **[G] takes precedence**; where a number is not in [G] it is a PD30–PD52 controller default
carrying "user review pending", and where a *rule* is not in [G] it is listed in section 6 below as a
recorded reading, never silently decided.

The fixture author read **no file under `src/`**: every value here is derived from the guide, the frozen
plan, the protocol and the specs, or is a synthetic input of an illustrative example that is labelled as
such. **D17 is closed by the C1 design (PD47), not by these fixtures.**

Files (SHA-256 of every file except the manifest itself is in `MANIFEST.sha256`):

| file | content |
|---|---|
| `SCHEMA.md` | this file, including the refusal-code table (§4), the null-reason vocabulary (§5), the readings and escalations (§6) and the UNRESOLVED list (§7) |
| `00_inputs.yaml` | the shared inputs: the canonical-JSON and digest rules with a worked micro example, the 12-state vocabulary, the closed refusal-code and null-reason vocabularies, the tiny world (`CAMP-C1EX`, world `zero_edge`, roles, timestamps) and the three canonical specification strings `S1`/`S2`/`S3` with their pinned digests |
| `01_state_machine.yaml` | the [G p.26] lifecycle as an explicit table: the chain transcribed into 8 stage groups, the 12 allowed edges, the **144-row transition matrix** (one row per `(from_state, to_state)`, allowed/refused with a class), 8 unknown-state probes, the 8 retry rows and the append-only rows |
| `02_record_groups.yaml` | the six [G p.26] record groups with their verbatim required-field cells, one worked row per group where every field is present or `null` with a reason, the null cases (10 in total), and the result-array integrity cases (torn / checksum / row-count mismatch → `results_unreadable`) |
| `03_receipt_and_seal.yaml` | the sealed synthetic artefact (exact bytes + sha256), the receipt manifest (mapping + canonical JSON + pinned sha256), the one-use rule, the three [G p.21] negative access paths, the four per-store region tests, the role-visibility rows and the [G p.26] threat list |
| `04_counts_and_budget.yaml` | the canonicalisation and the one-token-change digests, a 7-attempt worked registry state, the four [G p.26] counts recounted by hand, the dedup rows and the [G p.28] budget ceiling rows |
| `05_migration_invariant.yaml` | the v2 → v3 additive migration: the row-set byte-identity invariant (per-table digests before/after and a registry digest), the new objects, 8 mutation rows, and the injected-clock event-payload determinism block (two identical runs plus a non-vacuous control) |
| `verify_oracle.py` | INDEPENDENT re-derivation (stdlib + PyYAML only; imports no project code): its own canonical-JSON serializer cross-checked against `json.dumps`, its own sha256 calls, its own parse of the [G p.26] chain, its own recount of the taxonomy, its own rebuild of the receipt manifest, its own application of the migration mutations and its own rebuild of the determinism rows. `python3 verify_oracle.py` — 1,009 checks, exit code 0 = ALL AGREE |
| `MANIFEST.sha256` | hashes of every file above (the manifest does not cover itself) |

Commands: `python3 verify_oracle.py` (well under a second, exit 0 = all agree);
`sha256sum -c MANIFEST.sha256` (macOS: `shasum -a 256 -c MANIFEST.sha256`). Fixtures are generated once
and never edited by hand to make a test pass; a suspected defect goes to `quant-fixture-author` for a
documented re-derivation (a note in `docs/decision_log.md`). The C1 manifest and oracle lines belong in
`make oracles` next to the other hand fixtures (D46) — the Makefile is **not** touched by this WP's
fixture author.

## 1. Encoding rules

- UTF-8 YAML, safe subset. Dates are quoted strings `"YYYY-MM-DD"`, instants quoted
  `"YYYY-MM-DDTHH:MM:SSZ"` (UTC). Never let a loader build date objects from these strings.
- **No YAML float exists anywhere in this directory** (the oracle fails the build on one). Counts are
  integers; every other number is an exact fraction, an exact integer string, a quoted decimal string, a
  quoted byte count or a hex digest. Exact rationals are `{fraction, decimal, decimal_is_exact}` in the
  house form: load `fraction` with `Fraction(text)` and compare on it; `decimal` is a display value
  (exact when flagged, otherwise rounded to 15 significant digits, ROUND_HALF_EVEN).
- **Digests.** `canonical_json(v) = json.dumps(v, sort_keys=True, separators=(",", ":"),
  ensure_ascii=False)` encoded UTF-8 (object keys sorted by code point, array order preserved, no
  whitespace, no NaN); the digest is `sha256` over those bytes, lowercase hex. The oracle uses its **own**
  serializer and cross-checks it against `json.dumps` for every value it emits, so the two
  implementations must agree.
- **Every expected number carries a derivation** in the same record or an enclosing one; the oracle
  asserts that the file's derivation count is at least its distinct-digest count and re-derives every
  pinned digest from the exact string that is also stored in the fixture.
- **Missing is never zero.** A missing value is `null` (or an explicitly declared empty list) with a
  reason code from section 5; the oracle walks each worked row and requires the set of null paths to equal
  the declared `null_reasons` **exactly** (equality, not containment).
- List order is significant where stated (the 144 matrix rows, the stage groups, the status transitions);
  key order inside mappings is not.

## 2. The state machine ([G p.26])

[G p.26] writes the chain once:
`proposed -> invalid/duplicate/queued -> running -> failed/completed -> screened/rejected -> frozen_for_validation -> rejected/frozen_for_holdout -> final_decision`.
The fixture transcribes it into **8 stage groups** and **12 distinct states** (`rejected` is written
twice and is one state, holding positions 4 and 6). The adopted reading (section 6 item 1) gives **12
allowed edges**:

| from_state | allowed to_state |
|---|---|
| proposed | invalid, duplicate, queued |
| queued | running |
| running | failed, completed |
| completed | screened, rejected |
| screened | frozen_for_validation |
| frozen_for_validation | rejected, frozen_for_holdout |
| frozen_for_holdout | final_decision |
| invalid, duplicate, failed, rejected, final_decision | (terminal) |

plus the creation event `null -> proposed` (specs/wp1_design.md §3.3–3.4). **144 ordered pairs** exist;
12 are allowed and **132 are refused**: 12 self-transitions, 12 same-group pairs, 49 forward skips
(`TRANSITION_SKIPS_PREREQUISITE`) and 59 backward pairs (`TRANSITION_BACKWARD_REFUSED`). The oracle
re-derives the class of every refused row from the group positions and requires the matrix to match.

## 3. Records, counts and the seal

- **The six record groups** ([G p.26], verbatim cells in `02_record_groups.yaml`): identity and rationale;
  specification; data and timing; search provenance; results; governance. `docs/plan_phase0c.md` C1 maps
  them to `hypothesis`, `trial_specification`, `trial_data_timing`, `search_provenance`, `trial_results`,
  `governance`. Each group's worked row has the required fields present or `null` with a reason.
- **The counts** ([G p.26]): attempts, unique evaluated specifications, statistically analyzable trials,
  campaigns — published **separately**; the worked state gives 7 / 3 / 3 / 1 and also publishes the
  evaluator-run count (4) so the cost of retries stays visible.
- **The seal** ([G p.7, 21, 26]; PD51): the sealed region is the holdout-period rows of every real store
  plus the sealed-results store outside the repository tree; reads name a region and fail closed; a
  receipt is written **before** a read is returned; `historical_holdout_uses: 1` ([G p.35]); 0C never
  reads the real holdout (`real_holdout_uses_in_0c = 0`).

## 4. Refusal codes (labels defined by this fixture; the builder aligns to them)

The codes live in `00_inputs.yaml` `refusal_codes` and every code used anywhere in the directory is one of
them (the oracle checks membership). `code: null` means the row is allowed.

| code | meaning |
|---|---|
| `TRANSITION_SELF_REFUSED` | `from_state == to_state` |
| `TRANSITION_SAME_GROUP_REFUSED` | both states are alternatives inside one slash group of the chain |
| `TRANSITION_BACKWARD_REFUSED` | `to_state` first appears earlier in the chain than `from_state` |
| `TRANSITION_SKIPS_PREREQUISITE` | forward, but not an allowed edge: a prerequisite stage is skipped |
| `TRANSITION_NOT_ALLOWED` | fallback (unreachable for the 12 known states) |
| `TRANSITION_INITIAL_INVALID` | `from_state` is `null` and `to_state` is not `proposed` |
| `TRANSITION_NOT_FROM_LATEST` | the pair may be allowed but `from_state` is not the entity's latest recorded state (plan C1 trigger) |
| `STATE_UNKNOWN` | `from_state` or `to_state` is outside the closed 12-state vocabulary (exact, case-sensitive) |
| `RETRY_NO_PREDECESSOR` | a retry carries no predecessor link |
| `RETRY_INPUTS_CLAIM_CONTRADICTED` | the `inputs_changed` declaration contradicts the canonical hashes |
| `RETRY_PREDECESSOR_NOT_FAILED` | the retry's predecessor is not in `failed` (reading, §6 item 3) |
| `APPEND_ONLY_OVERWRITE_REFUSED` | the event would overwrite a recorded run instead of appending |
| `BUDGET_CEILING_EXCEEDED` | the evaluation would raise the unique-evaluation count above 1,000 |
| `SEALED_READ_REFUSED_SEARCH_QUERY` | a search query addressed the sealed path |
| `SEALED_READ_REFUSED_REPORT_GENERATOR` | a report generator addressed the sealed path |
| `SEALED_READ_REFUSED_CACHE` | a cache embedding post-cutoff information was addressed |
| `SEALED_ROOT_REFERENCE` | a module outside `holdout/` references the sealed-results root |
| `REGION_OUT_OF_SCOPE` | a region-named read named a region that does not contain the requested row |
| `RECEIPT_NOT_WRITTEN` | a sealed read was requested before its receipt exists |
| `HOLDOUT_USE_EXHAUSTED` | no use remains for this (holdout, freeze) pair |
| `PROPOSER_HOLDOUT_PERFORMANCE_REFUSED` | a proposer-context object carried holdout performance |
| `MIGRATION_ROW_MUTATED` / `MIGRATION_ROW_DELETED` | a pre-existing row changed / disappeared in the v2 → v3 migration |
| `MIGRATION_UNEXPECTED_OBJECT` | the registry holds an object the expected v2 DDL does not describe |
| `MIGRATION_ALREADY_AT_VERSION` | the migration was asked to run at the target version |
| `MIGRATION_DDL_MISMATCH` | the post-migration expected-DDL comparison fails (a missing trigger, an altered table) |
| `RESULTS_UNREADABLE` | a stored result array does not match its pointer checksum or row count; the trial is marked `results_unreadable` and raises, never silently skipped |

## 5. Null-reason vocabulary

The seven [G p.7] data-missing codes (`pre_listing`, `no_trade`, `outage`, `late_publication`,
`schema_error`, `terminated`, `unknown`) plus the registry reasons declared in `00_inputs.yaml`:
`no_predecessor`, `initial_event`, `no_llm_in_0c` ([G p.28] LLM fields; plan ambiguity 9),
`final_decision_phase1_only` (PD49), `real_holdout_not_used_in_0c` (plan §11),
`no_validation_region_in_0c_campaign` (protocol §(d)), `not_reached`, `not_computed_in_c1`,
`no_tunable_parameters`, `compilation_failed`. `no_monetary_cost` is never needed: the worked example's
cost field carries a compute-seconds value instead of an unpriced currency field.

## 6. Readings and escalations (never silently decided)

1. **The chain reading.** [G p.26] writes the lifecycle as one chain with slash groups. This fixture reads
   each group as the set of alternatives *at* a stage and lets the arrow continue from the alternative
   that proceeds, so `queued -> running`, `completed -> screened/rejected`,
   `screened -> frozen_for_validation`, `frozen_for_holdout -> final_decision`; the dead ends do not
   proceed. Under a strictly literal group-to-group mesh **18** edges would be allowed instead of 12: the
   6 extra ones (`invalid -> running`, `duplicate -> running`, `failed -> screened`, `failed -> rejected`,
   `rejected -> frozen_for_validation`, `rejected -> final_decision`) are listed in
   `01_state_machine.yaml` `reading.literal_alternative_extra_edges` and are **refused** here.
   `specs/wp1_design.md` §3.4 records the same rejection of the literal reading ("Read literally,
   'invalid/duplicate/queued -> running' would let an invalid trial run; that is not adopted"), so the
   existing 0A `TRIAL_TRANSITIONS` and this table agree; if the controller ever adopts the mesh, 6 matrix
   rows and the `allowed_edges` count change.
2. **`rejected` is terminal at both of its positions.** Because it is written twice, `rejected` also
   means "the frozen candidate was rejected later"; the fixture keeps a single terminal state and refuses
   `rejected -> final_decision`. If the builder wants a governance route from a rejected candidate to a
   `final_decision` row, exactly one matrix row flips.
3. **Retry rules.** [G p.26] gives "a retry links to its predecessor and declares whether inputs changed"
   and nothing more. Two readings are recorded and escalated: (a) the converse contradiction — declaring
   `inputs_changed: true` while the canonical hashes are identical — is refused with the same
   `RETRY_INPUTS_CLAIM_CONTRADICTED`; (b) a retry whose predecessor is not in `failed` is refused with
   `RETRY_PREDECESSOR_NOT_FAILED` (reopening a family is a new campaign with inherited selection history,
   [G p.28], not a retry of a live trial).
4. **What the 1,000 ceiling counts.** [G p.35] names the field `unique_evaluations_max` and [G p.26]
   says duplicates reuse a cached evaluation, so the fixture counts **distinct canonical hashes** toward
   the ceiling. Consequence recorded explicitly: a retry with unchanged inputs whose predecessor *failed*
   consumes a run but no unique evaluation, and an exact duplicate at the ceiling is still allowed
   (0 added). The evaluator-run count is published beside the four counts so the case stays visible. Two
   budget rows depend on this reading (a duplicate at the ceiling is allowed) and would flip under a
   run-counting reading.
5. **The one-use counter.** [G p.35] fixes `historical_holdout_uses: 1` but not what resets it. Reading:
   the counter is per `(holdout_id, freeze_id)` pair, so a second access under the same freeze raises
   `HOLDOUT_USE_EXHAUSTED` while a **new freeze** starts a new pair with one use; 0C is unaffected (the
   real holdout is never read).
6. **`parameters: null` for a fixed formula.** A specification with no declared tunable parameter carries
   `null` + `no_tunable_parameters` rather than an empty mapping, so "no parameters" and "parameters not
   recorded" stay distinguishable (missing is never zero).
7. **Not derivable from [G p.26] alone.** `TRANSITION_NOT_FROM_LATEST` (the plan's "`from_state` is not
   the entity latest recorded state" trigger condition) and the migration's DDL-comparison codes come from
   `docs/plan_phase0c.md` C1/PD47, not from the guide's edge list; they are marked as such.
8. **Synthetic labels.** The `05_migration_invariant.yaml` event payloads (`recorded`, `published`) and
   all ids, timestamps, seeds, cost/diagnostic values are synthetic inputs of illustrative examples. The
   invariant they serve (byte-identity across the migration) does not depend on their values.
9. **Two independent worked examples.** `02_record_groups.yaml` uses `CAMP-C1EX` / `ATT-001` / `TR-001`
   (the record round-trip trial, rejected at the screening stage) and `04_counts_and_budget.yaml` uses the
   same campaign with `ATT-101…ATT-107`. They are **not** one registry state and their ids are disjoint
   (asserted by the oracle), so neither can be mistaken for the other.
10. **`SEALED_ROOT_REFERENCE`** is this fixture's label for a repo-wide static-guard failure (PD51); the
    plan does not name a code for it.

## 7. UNRESOLVED / not covered here

- The exact SQL of the v2 → v3 migration, the trigger bodies and the `holdout_access` table columns are
  the builder's; these fixtures state the **properties** (byte-identity, additive-only, expected-DDL
  comparison, seeded allowed-transition table) and the expected refusals, never the DDL.
- The ledger/receipt storage format outside the repository tree is C1's design decision; the fixture pins
  only the hashed content of the receipt.
- No real holdout, no real registry row and no vendor data appear here; the live `data/registry.sqlite`
  is never read by these fixtures.
- Parameter/DSL semantics (depth, window grid, the reference library) belong to C2; the specification
  objects here are illustrative shapes, not a DSL grammar.

## 8. What the oracle checks

For every file: it loads, contains no YAML float, carries `schema_version: 1` and a `c1/*` fixture name,
and carries at least as many `derivation`-style strings as distinct 64-hex digests. Beyond that:
its own chain parse must equal the transcribed groups; its own successor table must equal the 12 allowed
edges and the verdict of all 144 matrix rows (and the refusal class of all 132 refused rows); the mesh
alternative must be exactly 6 extra edges; the micro example, the three specification strings, the sealed
artefact, the receipt manifest and the four migration table digests must all reproduce byte-for-byte from
their stated inputs; the counts must survive an independent recount of the attempt table; every
`null_reasons` set must equal the oracle's own null walk; the three stated mutations must reproduce their
pinned mutated digests; the three result-array cases must each be a real mismatch against the group-5
pointer; and the determinism block must reproduce its payload and both run digests, with the
different-clock control run required to differ. `MANIFEST.sha256` must cover exactly the directory's
files (excluding itself) with matching digests.

**Acceptance mapping.** The twelve C1 acceptance lines of `docs/plan_phase0c.md` C1 map as follows:
trigger test → `01_state_machine.yaml` (132 refused rows + unknown probes); append-only and the
byte-identical migration → `05_migration_invariant.yaml`; the retry refusals → `01_state_machine.yaml`
`retry_rules`; duplicate reuse and the one-token change → `04_counts_and_budget.yaml`; the six record
groups round-trip → `02_record_groups.yaml`; the receipt test (exactly one receipt, right manifest hash,
second access without a new freeze raises) → `03_receipt_and_seal.yaml`; the access-control suite (search
queries, report generators, caches, per-store region reads, proposer redaction, holdout status vs
performance) → `03_receipt_and_seal.yaml`; the compressed-array mismatch → `02_record_groups.yaml`
`result_array_integrity`; the injected-clock determinism → `05_migration_invariant.yaml`
`event_payload_determinism`; the counts published separately and the budget ceiling → `04_counts_and_budget.yaml`.
