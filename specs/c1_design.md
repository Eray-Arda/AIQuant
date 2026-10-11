# C1 design — the 0C trial registry and the sealed holdout boundary

Status: **design frozen before code** (WP loop: fixture-author → builder). Closes **D17** through **PD47**.
Authority, in precedence order: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`
(pages **21, 26, 28, 34** read in full for this WP) → `docs/plan_phase0c.md` **§6.0, §6 C1, §7** →
`docs/future_info_access_policy.md` **§5–§7** → the C1 fixture **`tests/fixtures/hand/c1/SCHEMA.md`** and its
six data files (which carry the refusal-code and null-reason vocabularies this WP aligns to) →
`docs/search_protocol.md` (b), (e), (g), (h), 9, 10 → `specs/search_spec.yaml` `registry.*`,
`region_scoping.*`, `promotion.*` → `specs/wp1_design.md` §3.3–§3.4 (the 0A contract this WP extends).

The fixture oracle runs green on this host before any code exists:
`python3 verify_oracle.py` → **1,009 checks, ALL C1 ORACLE CHECKS AGREE**; `shasum -a 256 -c MANIFEST.sha256`
→ 8/8 OK.

## 1. Scope

**In scope.** The `[G p.26]` registry: the six record groups as append-only tables, the trial lifecycle
enforced **in the database**, attempt/retry/dedup semantics, the count taxonomy, the result-array pointers,
the per-campaign reproducibility receipt, the budget accounting, the sealed holdout boundary with region-named
access, role tags, typed redaction and the one-time receipt, and the `make oracles` line for `c1/`.

**Out of scope** (owned elsewhere, named so the boundary is explicit): the DSL, its grammar, canonical
expression and compiler (`src/aiquant/search/dsl/`, C2 — not touched by this WP); the evaluator (C3);
PSR/DSR/PBO/CPCV (`stats/`, C4); the null worlds and the structural traps (`nulls/`, C5); the campaign runner
and the Gate C record (C6). The real sealed holdout is **never read** in 0C
(`region_scoping.real_holdout_uses_in_0c = 0`; plan §11): every C1 access-control test runs on a **synthetic**
holdout `[G p.24]`.

## 2. The six ratified readings (frozen here, implemented here)

The fixture's SCHEMA §6 lists six readings escalated by the fixture author; the controller **ratified** all
six at this landing. They are frozen as follows and are **not** re-litigated by this WP.

| # | Reading (ratified) | Where implemented | Where tested |
|---|---|---|---|
| R1 | The lifecycle is the **12-edge chain**, not the literal 18-edge group mesh. The six mesh edges (`invalid→running`, `duplicate→running`, `failed→screened`, `failed→rejected`, `rejected→frozen_for_validation`, `rejected→final_decision`) are **refused**. This matches `specs/wp1_design.md` §3.4, so the 0A `TRIAL_TRANSITIONS` table and the fixture **agree** (verified edge by edge; no difference to report). | `TRIAL_TRANSITIONS` (0A, unchanged), `TRIAL_ALLOWED_EDGES`, the `trial_transition_allowed` seed, `event_transition_guard` | `01_state_machine.yaml` reproduced row by row through the real trigger |
| R2 | `rejected` is terminal at **both** written positions: `rejected→final_decision` refuses. | `TRIAL_TRANSITIONS["rejected"] = frozenset()` | matrix rows for `rejected→*` |
| R3 | Retry: the **converse** contradiction is refused (`inputs_changed: true` with identical hashes) with the same code as the forward one; a retry whose predecessor is not `failed` is refused; the predecessor chain is walked to a `failed` attempt. | `validate_retry()` in `trials.py` | `01_state_machine.yaml` `retry_rules` (8 rows) |
| R4 | The **1,000-evaluation ceiling counts distinct canonical hashes**. A duplicate (cached) submission at the ceiling is **allowed** (adds 0); a retry with changed inputs at the ceiling is refused. The evaluator-run count is published **beside** the four `[G p.26]` counts. | `BudgetLedger`, `counts()` | `04_counts_and_budget.yaml` budget rows (5) |
| R5 | The holdout one-use counter resets per **new `(holdout_id, freeze_id)`** pair — one use per freeze. | `SealedReader.expose()` | `03_receipt_and_seal.yaml` `receipt_protocol` steps 1–4 |
| R6 | Absent parameters are `null` **+ the `no_tunable_parameters` reason**, never `{}`. | `validate_group_row()` (null-walk equality) | `02_record_groups.yaml` group 2 |

## 3. `[G]` page references and what each pins

| [G] | Provision (verbatim where quoted) | C1 obligation |
|---|---|---|
| p.26 | "Give every proposal an `attempt_id` before compilation. Give every distinct executable specification a `trial_id` and canonical hash." "Keep an economic `hypothesis_id` above those trials and a `campaign_id` above the search." | the `attempt` and `trial_hypothesis` identity columns; the canonical hash is the trial identity |
| p.26 | The six-row **record group** table (verbatim required-field cells) | the six append-only tables, each validated against its cell's field list |
| p.26 | "State transitions are append-only." "Do not overwrite a failed run with a successful retry. A retry links to its predecessor and declares whether inputs changed." | the append-only triggers (kept) + the INSERT-time transition triggers (new) + `retry_of`/`inputs_changed` |
| p.26 | "Exact duplicates can reuse a cached evaluation, but every attempt remains in the log." "Canonicalization should normalize commutative operations where safe and resolve constants/units. Two formulas yielding identical returns on one historical sample are not necessarily mathematically equivalent; retain semantic deduplication separately from return clustering." | dedup by canonical hash only; two distinct hashes are never collapsed by return equality |
| p.26 | "Store result arrays in compressed columnar files and pointers/checksums in the database. Keep all evaluated candidate returns for family statistics, not only winners. Failed compilation contributes to attempted-search accounting but has no return vector; report attempt, unique evaluation and statistically analyzable trial counts separately." | the `result_array` pointer table + Parquet under `data/`; no delete path; the four counts |
| p.26 | "Each campaign produces a manifest resolving every dependency and a machine-readable decision table." "Save environment/package lockfiles, calendar versions and source schema mappings." | the campaign reproducibility receipt |
| p.26 | "Limit access by role even in a solo project: the proposer reads permitted discovery summaries; the evaluator reads declared data; the final reviewer can inspect sealed results only after freeze. The registry may display holdout access status to the proposer, but not holdout performance. Hidden screenshots, notebooks and cached plots can leak as readily as a database query." | roles, typed redaction, the threat list in `seal.py`'s docstring |
| p.21 | "Store a one-time access receipt when results are exposed. Access-control tests should verify that search queries, report generators and caches cannot fetch sealed returns." | the receipt written **before** any read; the separate negative path tests |
| p.7 | "Give holdout files a separate storage boundary unavailable to the search worker." | the sealed-results root outside the working tree, held only by `holdout/seal.py` |
| p.28 | "20 hypothesis proposals, at most five declared variants each, plus a fixed neighborhood study, with a hard total ceiling of 1,000 unique evaluations … The scheduler refuses further evaluations when the budget is exhausted. Record rejected, duplicate and failed proposals as well as valid runs." | `BudgetLedger.authorize()`; every attempt (incl. rejected/duplicate/failed) is a row |
| p.35 | `unique_evaluations_max: 1000`, `historical_holdout_uses: 1`, `tunable_parameters_max: 2` | the ceiling and the one-use count are **spec values**, never runtime arguments |
| p.34 | "The final reviewer signs holdout access and disposition"; C1 gate: "forbidden operators and sealed-path access fail safely" | the role table and the refusal codes |

## 4. Fixture file → acceptance bullet (what each file makes derivable)

| Fixture file | Derives | Acceptance bullet(s) of `docs/plan_phase0c.md` §6 C1 it makes derivable |
|---|---|---|
| `00_inputs.yaml` | the canonical-JSON + digest rule (with a worked 17-byte micro example), the closed 12-state vocabulary, the closed refusal-code and null-reason vocabularies, `S1/S2/S3` and their pinned digests | the canonical-hash dedup bullet ("a one-token change produces a new trial id and a new canonical hash"); feeds every digest bullet below |
| `01_state_machine.yaml` | the 8 stage groups, the 12 allowed edges, the **144-row matrix** with refusal classes, 8 unknown-state probes, 8 retry rows, 2 append-only rows | "A raw SQL connection cannot insert an invalid transition (trigger test)"; "cannot UPDATE/DELETE/REPLACE any registry row"; "A retry event without a predecessor, or claiming unchanged inputs when the specification hash changed, is refused." |
| `02_record_groups.yaml` | the six groups with verbatim required fields, one worked row each, 10 null cases with reasons, the result-array integrity cases | "The six record groups round-trip: every required field is present or explicitly `null` with a reason"; "a torn or checksum-mismatched array is detected and the trial is marked `results_unreadable`, never silently skipped" |
| `03_receipt_and_seal.yaml` | the sealed synthetic artefact (179 bytes, pinned sha256), the receipt manifest (11 fields, 410 canonical bytes, pinned sha256), the one-use rows, the three negative access paths, the four per-store region tests, the role-visibility rows, the threat list | "Receipt test: exposing a sealed artefact writes exactly one receipt with the right manifest hash; a second access without a new freeze raises."; the whole access-control suite; "the registry can print holdout access **status** but no test can print holdout performance to a proposer-context process" |
| `04_counts_and_budget.yaml` | the canonicalisation and the one-token-change assertion, a 7-attempt worked registry state, the four counts (7/3/3/1) + the run count (4), 5 dedup rows, 5 budget rows | "Duplicate submissions with identical canonical hashes reuse the cached evaluation and still appear as separate attempts; a one-token change produces a new trial id and a new canonical hash."; the counts bullet; the budget bullet |
| `05_migration_invariant.yaml` | the row-digest rule, the v2 before-state (4 tables, 7 rows, pinned per-table and registry digests), the v3 after-state (9 new objects, 5 new `ENTITY_TYPES`), 8 mutation rows, the injected-clock determinism block | "the v2→v3 migration leaves every pre-existing row byte-identical (checksum the snapshot table before/after)"; "registry operations with an injected clock produce identical event payloads across two runs" |
| `SCHEMA.md` | the vocabularies' meanings, the six readings, the UNRESOLVED list (§7: "the exact SQL of the v2→v3 migration, the trigger bodies and the `holdout_access` table columns are the builder's") | the frame for all of the above |
| `MANIFEST.sha256`, `verify_oracle.py` | the immutability guard and the independent re-derivation | `make oracles` (D46) |

## 5. Data contracts

### 5.1 Modules (extend, do not fork)

```
src/aiquant/registry/codes.py          NEW  the closed refusal-code and null-reason vocabularies
src/aiquant/registry/sqlite_events.py  EXT  SCHEMA_VERSION 2 -> 3; the v3 DDL; the migration; the triggers
src/aiquant/registry/trials.py         NEW  record groups, attempts, result arrays, counts, budget, receipt
src/aiquant/holdout/__init__.py        NEW
src/aiquant/holdout/seal.py            NEW  regions, roles, typed redaction, sealed store, receipt, guard
```

`specs/wp1_design.md` §3.3 puts the schema-expectation logic in `sqlite_events.py` (the expected-DDL
comparison and the closed `ENTITY_TYPES` live there), so the v3 DDL and the migration stay in that module and
`trials.py` builds the record/query layer on top of the `Registry` object. `sqlite_events.py` never imports
`trials.py` or `seal.py`; `seal.py` imports the registry, never the reverse.

**Path note (escalation).** The task brief named the seal module `src/aiquant/search/seal.py`; the plan (§4,
§6 C1) and PD51 name `holdout/seal.py` and define the static guard as "no module outside `holdout/`
references the sealed-results root". A module inside `search/` that holds the sealed root would violate its
own guard, so the plan's path is the only self-consistent one and is used here. Reported.

### 5.2 `codes.py` — the closed vocabularies

* `RefusalCode(StrEnum)` — **every** code listed in `00_inputs.yaml` `refusal_codes` (**27** members, counted
  from the fixture), verbatim strings. The fixture is the authority for the labels; a test asserts set
  equality against the fixture file.
* `RegistryReason(StrEnum)` — the 10 registry null reasons; `NULL_REASONS = frozenset(MissingReason) |
  frozenset(RegistryReason)` — the union the round-trip validator accepts (the 7 `[G p.7]` codes come from
  `aiquant.storage.reasons.MissingReason`, not redefined).
* `RESULTS_UNREADABLE_MARKER = "results_unreadable"` — the trial marker (a **diagnostic marker, not a
  state**: `results_unreadable` is not one of the 12 lifecycle states).
* `UNIVERSE_EXCLUSION_MARKER = "not_in_eligible_universe"` — the one typed marker constant for the C2-A3
  convention; the PB2 `universe_member.exclusions` row is the authority (named in `seal.py`'s docstring and
  here). It is a **scope** condition, never a `[G p.7]` missing-data code.

### 5.3 `sqlite_events.py` — schema v3

`SCHEMA_VERSION = 3`. New objects (all `CREATE ... IF NOT EXISTS`, additive only):

| object | kind | rows at creation |
|---|---|---|
| `trial_hypothesis` | table | 0 |
| `trial_specification` | table | 0 |
| `trial_data_timing` | table | 0 |
| `search_provenance` | table | 0 |
| `trial_results` | table | 0 |
| `trial_governance` | table | 0 |
| `trial_attempt` | table | 0 |
| `result_array` | table | 0 |
| `result_array_integrity` | table | 0 |
| `trial_transition_allowed` | table | **12** (seeded, `[G p.26]` chain) |
| `holdout_access_receipt` | table | 0 |
| `campaign_receipt` | table | 0 |
| `registry_migration_log` | table | 0 (1 after a migration) |
| `event_transition_guard` | trigger | BEFORE INSERT on `event` |
| `event_latest_state_guard` | trigger | BEFORE INSERT on `event` |

`ENTITY_TYPES` grows by exactly the fixture's five members: `attempt`, `trial`, `hypothesis`, `campaign`,
`holdout_access` (0A had `source_snapshot`, `release`, `trial`, `cache`). **Unknown types still refuse**
(unchanged `ValueError`).

The fixture's `05_migration_invariant.yaml` enumerates 7 new tables + 2 triggers = 9 new objects as its
illustrative `after` state, and states `migration_log_rows: 1` **separately** from that list. SCHEMA §7 puts
the exact DDL in the builder's hands, so the binding properties are: additive-only, byte-identical
pre-existing rows, exactly one migration-log row, the seeded transition table with 12 rows, the expected-DDL
comparison, and exactly the five new `ENTITY_TYPES`. This WP's extra tables (`trial_attempt`, `result_array`,
`result_array_integrity`, `holdout_access_receipt`, `campaign_receipt`, `registry_migration_log`) are those
builder-owned objects; a test asserts the fixture's nine-object set is a **subset** of the created set and
that the five `ENTITY_TYPES` match exactly. The two record-group tables the fixture names `hypothesis` and
`governance` keep exactly those names (the plan's `planned_table` values), not a `trial_`-prefixed variant.

**The v2 side of the migration.** `legacy_v2_ddl()` (public) returns the frozen 0A statements, and the
migration's pre-check compares the live schema with that same set. Both the migration and its test use the
one function, so the old schema is never re-derived in a second, drifting copy — the test builds a real v2
registry with rows, runs the migration, and compares per-table and registry digests before and after.

**Record-group table shape.** Each of the six group tables carries the join keys as real columns
(`row_id`, `attempt_id`, `trial_id`, `hypothesis_id`, `campaign_id`, `created_at_utc`, `code_commit`) plus
`row_json` (canonical JSON of the group row) and `null_reasons_json` (canonical JSON `{dotted_path: reason}`).
Rationale: the fixture pins null paths that are **not column-shaped** — `gate_values[3].verdict`,
`status_transitions[0].from_state` — so a column-per-field schema cannot carry the round-trip guarantee. The
typed, queried fields live in their own columns or in `trial_attempt`/`result_array`.

**Append-only.** Every new table gets the existing triple (`_no_update`, `_no_delete`, `_no_replace`) from the
same `_CONFLICT_PREDICATES` mechanism, so `APPEND_ONLY_TABLES` grows and the guarantees are unchanged. A
`schema_version`-2 database is migrated; a version-1 or foreign version still refuses.

**Trigger firing order.** SQLite does not define the order of two BEFORE INSERT triggers, and an
observation on this host is that the *later-created* one fires first. The latest-state guard is therefore
scoped to the closed 12-state vocabulary: an unknown state is always reported by the guard that owns the
vocabulary (`event_transition_guard` -> `STATE_UNKNOWN`) instead of being masked by an ordering error. A
row that is BOTH unknown and out of order is outside the fixture's matrix, which drives every entity to
its `from_state` first, and refuses either way.

**The transition guard (DB-enforced, R1/R2).** `trial_transition_allowed(from_state, to_state)` is seeded with
the 12 edges derived from `TRIAL_TRANSITIONS` in deterministic order. `event_transition_guard` applies to
`NEW.entity_type IN ('trial','attempt')` (the two types the `[G p.26]` lifecycle governs) and raises, in this
order:

1. `STATE_UNKNOWN` — `to_state` (or a non-null `from_state`) is outside the closed 12-state vocabulary;
2. `TRANSITION_INITIAL_INVALID` — `from_state IS NULL` and `to_state <> 'proposed'`;
3. *(no raise)* — the pair is in `trial_transition_allowed`;
4. `TRANSITION_SELF_REFUSED` — `from_state = to_state`;
5. `TRANSITION_SAME_GROUP_REFUSED` — both states share a slash group of the chain;
6. `TRANSITION_BACKWARD_REFUSED` — `first_position(to_state) < first_position(from_state)`;
7. `TRANSITION_SKIPS_PREREQUISITE` — forward but not an allowed edge;
8. `TRANSITION_NOT_ALLOWED` — fallback (unreachable for the 12 known states).

That ordering reproduces the fixture's class rules exactly (the rules are defined "not allowed, not self, not
same group"), including the subtle rows `rejected→frozen_for_validation` (forward ⇒ skip) and
`frozen_for_holdout→rejected` (same group ⇒ same-group). The trigger body is **static SQL text generated from
frozen Python constants**; no caller input is ever interpolated. `event_latest_state_guard` raises
`TRANSITION_NOT_FROM_LATEST` when `NEW.from_state IS NOT` the entity's latest recorded `to_state` (SQLite `IS`,
so NULL matches NULL for a first event). `Registry.append_event` keeps its API-level check — **defence in
depth**, both layers tested independently.

### 5.4 `trials.py`

* `AttemptRecord` (frozen dataclass) + `record_attempt()`: writes the `trial_attempt` row, the attempt's
  lifecycle events (`entity_type='attempt'`, one event per state in the sequence, each validated by the same
  triggers), and, when modelled, the `trial_hypothesis` group row. `__post_init__` invariants:
  `trial_id is None ⇔ canonical_hash is None ⇔ outcome == 'invalid'` (compilation failed);
  `canonical_hash is None ⇒ canonical_hash_reason_code is not None`; `return_vector ⇒ canonical_hash is not
  None`; `evaluation_reused ⇒ outcome == 'duplicate'`.
* `validate_retry(predecessor, *, retry_of, inputs_changed, canonical_hash, predecessor_canonical_hash)` —
  R3: `retry_of is None` ⇒ `RETRY_NO_PREDECESSOR`; the predecessor's `outcome != 'failed'` ⇒
  `RETRY_PREDECESSOR_NOT_FAILED` (and a retry whose own predecessor is a completed retry resolves to that
  code); `inputs_changed == (canonical_hash != predecessor_canonical_hash)` required, otherwise
  `RETRY_INPUTS_CLAIM_CONTRADICTED` in **both** directions.
* `validate_group_row(group_index, row, null_reasons)` — key containment against the verbatim required-field
  list, **null-walk equality** (the set of dotted null paths equals the declared reason paths, both ways), and
  every reason code in `NULL_REASONS`. This is the round-trip guarantee, mechanically identical to the
  oracle's walk.
* `ResultArrayStore(root)` — writes compressed Parquet (`zstd`) with a deterministic schema; `record_pointer()`
  stores `path, sha256, byte_count, row_count, column, calendar_version` in `result_array`. **No delete API
  exists**; all evaluated candidates' arrays are retained.
* `read_result_array()` — recomputes sha256 and row count from the file, compares with the pointer, and on any
  mismatch appends a `result_array_integrity` row (`code=RESULTS_UNREADABLE`,
  `trial_marker=results_unreadable`) and raises `ResultsUnreadableError` — **never silently skipped**.
* `counts(campaign_id) -> Counts` — `attempts`, `unique_evaluated_specifications` (distinct non-null canonical
  hashes over evaluated attempts), `statistically_analyzable_trials` (distinct `trial_id` among attempts that
  recorded a `running` transition **and** own a return vector, excluding `results_unreadable` trials),
  `campaigns`, `evaluation_runs` (attempts that recorded a `running` transition). The five are published
  **separately**; the first four are the `[G p.26]` taxonomy, the fifth is the informational run count R4
  requires beside it.
* `BudgetLedger(registry, campaign_id, spec)` — the ceiling is read from
  `spec.value("search.unique_evaluations_max")` (a `SearchSpec`, `[G p.35]`), **never** a runtime argument.
  `authorize(canonical_hash, code_commit=…)` charges the ceiling at the **first authorization** and refuses
  with `BUDGET_CEILING_EXCEEDED` when `used + pending + requested > ceiling`, where `used` counts distinct
  canonical hashes that ran, `pending` counts authorized-not-yet-run hashes, and `requested` is 1 iff the
  hash is neither evaluated nor already authorized (0 for a cache-hit duplicate). The reservation is one
  append-only, campaign-scoped governance event appended inside the decision's transaction, so several
  pending authorizations can never take the same last slot; `used`, `proposed`, `authorized` and `pending`
  are published separately. This is the R4 distinct-hash rule, which is exactly what makes the "duplicate
  at the ceiling" row allowed and the "retry with changed inputs at the ceiling" row refused.
* `CampaignReceipt` + `record_campaign_receipt()` — the manifest (`snapshot_ids`, `release_ids`,
  `uv_lock_sha256`, `calendar_version`, `schema_mappings_sha256`, `spec_sha256`, `code_commit`) plus the
  machine-readable decision table, hashed over its canonical JSON and stored append-only.

### 5.5 `holdout/seal.py`

* `Region(StrEnum)`: `discovery`, `validation`, `holdout`, `prospective`. `Store(StrEnum)`: `raw_archive`,
  `normalized_bars`, `derived_daily_bars`, `feature_cache`, `report_outputs`, `sealed_results_store`.
* `RegionCalendar.from_search_spec(spec)` — the four regions as date ranges from `partition.*`
  (`discovery_end`, `validation_start/end`, `holdout_start/end`), with `region_of_date()` a pure function.
  This is PD51's **row-level** seal: the region of a row is the region of its date, for **every** store.
* **Role-governed access** (`[G p.26]`; `ROLE_REGION_CAPABILITIES`, `require_role_region()`). The role —
  not the declared string — decides a context's reach: the proposer holds `discovery` only (its holdout
  information is the typed *status*, never a row), the evaluator holds the declared `discovery`/`validation`
  data, and the final reviewer holds `holdout` only. `AccessContext.for_proposer()` /
  `AccessContext.for_evaluator(declared_region=…)` / `AccessContext.for_final_reviewer()` are the
  sanctioned constructors; a context whose `(role, declared_region)` pair is outside the table is
  unconstructible, and `require_in_region()`, the four path gates and `SealedReader.expose()` re-refuse such
  a pair even if one is forged — **regardless of the declared string**. A repo-wide AST guard keeps
  search-side modules (`src/aiquant/` outside `holdout/`) on the constructors.
* `require_in_region(context, store=…, day_iso=…)` — two checks, in order: the `(role, declared region)`
  pair must be inside the `[G p.26]` role limits, then the row's own region must equal the declared region;
  otherwise `REGION_OUT_OF_SCOPE`. One entry point, six stores.
* The three `[G p.21]` negative paths plus the plan's fourth, each a **separate** entry point with its own
  code: `search_query()` → `SEALED_READ_REFUSED_SEARCH_QUERY`, `report_generator()` →
  `SEALED_READ_REFUSED_REPORT_GENERATOR`, `feature_cache_builder()` → `SEALED_READ_REFUSED_CACHE`,
  `plot_cache_writer()` → `SEALED_READ_REFUSED_CACHE`. All four refuse the sealed path for any
  `(role, region)` pair outside the role limits (only the final reviewer's holdout context may address it,
  and its actual sealed read goes through `SealedReader.expose()` under the freeze/receipt gates), and all
  four also refuse a **cache embedding a post-cut-off input date** (a cache inherits the region of its
  inputs, policy §6).
* `SEALED_RESULTS_ROOT` — module-level `Final[Path]` outside the repository working tree. `SealedReader`
  refuses any root inside the working tree derived from this module's own location
  (`module_repository_root()`) **in addition to** any explicitly passed `repo_root`, so the guard is
  unconditional and the boundary cannot be configured away (`SEALED_READ_REFUSED_SEARCH_QUERY`). The
  repo-wide AST guard scans every `.py` under `src/aiquant/` outside `aiquant/holdout/` for the *name*
  and for the root's path literal → `SEALED_ROOT_REFERENCE`.
* **Typed redaction.** `ProposerContext` is a frozen dataclass whose fields are discovery-only plus
  `holdout_access_status: HoldoutAccessStatus | None` — the type admits **status values only**, so holdout
  *performance* has no slot. `build_proposer_context(payload)` refuses the forbidden set
  (`holdout_performance`, `validation_*`, `sealed_*`, …) **recursively**: mapping keys at every depth,
  sequence elements and formatted strings (the typed status token is exempt only in its own slot), with
  `PROPOSER_HOLDOUT_PERFORMANCE_REFUSED`; `__post_init__` refuses a non-enum status.
* **Receipt before read.** `SealedReader.expose()`: (1) the `(final reviewer, holdout)` pair check and the
  after-freeze check; (2) one-use check per `(holdout_id, freeze_id)` against `historical_holdout_uses`
  read from the **spec**, refusing with
  `HOLDOUT_USE_EXHAUSTED`; (3) read the artefact, compute `sha256` and byte count; (4) build the 11-field
  manifest and its digest; (5) append the `holdout_access` event **and** the receipt row; (6) re-read the
  receipt from the store and only then return the artefact — if the write did not land, refuse with
  `RECEIPT_NOT_WRITTEN` and return nothing. The receipt store is an injectable protocol so the ordering is
  testable without monkeypatching.
* `seal.py`'s module docstring carries the `[G p.26]` threat list (hidden screenshots, notebooks, cached plots,
  ad-hoc queries), the C2-A3 exclusion-marker authority, and the plan's UNRESOLVED note that the
  `holdout_access` columns are the builder's.

## 6. Invariants

1. **Append-only everywhere.** No UPDATE/DELETE/REPLACE on any registry row; a correction is a new row.
2. **The database is the state machine.** An invalid or out-of-order `(from_state, to_state)` cannot be
   inserted through any connection, including a raw `sqlite3` one.
3. **Missing is never zero.** Every absent value is `null` with a reason from the closed vocabulary; the null
   walk of a record-group row equals its declared reason paths exactly.
4. **Canonical hashing only.** Dedup is by canonical hash; return-series equality never collapses two hashes.
5. **The ceiling counts distinct hashes** and comes from the spec.
6. **Nothing is silently skipped.** A result array that does not match its pointer raises and is marked.
7. **Fail closed.** An access without a named region, out of its region, without a receipt, or without a use
   remaining, returns nothing.
8. **Determinism.** Every clock, seed and root is injectable; two runs on identical inputs produce identical
   bytes.

## 7. Failure modes and codes

Every refusal is a typed exception carrying a `RefusalCode` from the fixture's closed set. The exceptions:
`InvalidTransitionError` (gains `.code`), `RegistryIntegrityError` (DDL drift, unchanged), `RegistryMigrationError`
(the five `MIGRATION_*` codes), `RetryError` (`RETRY_*`), `BudgetError` (`BUDGET_CEILING_EXCEEDED`),
`ResultsUnreadableError` (`RESULTS_UNREADABLE`), `SealedAccessError` (`SEALED_*`, `REGION_OUT_OF_SCOPE`,
`RECEIPT_NOT_WRITTEN`, `HOLDOUT_USE_EXHAUSTED`, `PROPOSER_HOLDOUT_PERFORMANCE_REFUSED`). Unspecified edge cases
**refuse** rather than defaulting, per `[G p.23]` "A missing result must not become a passing probability".

## 8. Fixture-vs-code readings (reported, neither side weakened)

1. **Timestamps in `05_migration_invariant.yaml`.** The fixture's `event_payload_determinism.row_object` and its
   `before.event` rows carry `created_at_utc` at **second** precision (`"2026-10-11T09:00:01Z"`). The 0A
   registry renders `created_at_utc` as `YYYY-MM-DDTHH:MM:SS.ffffffZ` (`aiquant.utc.to_utc_iso_z`), pinned by
   `specs/wp1_design.md` §3.3 and asserted by `tests/unit/registry/test_sqlite_events.py` (line 105). SCHEMA §6
   item 8 labels these timestamps **synthetic inputs of an illustrative example**, and its derivation says the
   oracle "rebuilds … both rows from the objects" — the fixture never claims the row came from the registry.
   Resolution: the digest **rule** is implemented and reproduced byte-for-byte over the fixture's own row
   objects, and the real-registry determinism property (two runs, same injected clock → identical row bytes;
   different clock → different bytes) is tested against the real table. `to_utc_iso_z` is **not** changed —
   changing it would break the 0A contract and its tests. Reported as a reading.
2. **The `02_record_groups` pointers are CSV**, the plan requires **compressed Parquet**. The fixture's
   `artefact_content_exact` is illustrative bytes for the checksum/row-count **rule** (SCHEMA §7: the storage
   format is the builder's). Resolution: `ResultArrayStore` writes Parquet; the fixture's three integrity
   cases are reproduced both semantically (real Parquet arrays corrupted three ways) and byte-exactly (the
   pinned digests recomputed from `artefact_content_exact`, including the torn 100-byte digest
   `54501d0a…5533b`). Reported as a reading.
3. **`05`'s `TR-LEGACY-1` row** has `from_state='proposed'` as its entity's first event, which
   `event_latest_state_guard` would refuse today. The fixture states (§7) that no real registry row appears in
   it and that the rows serve only the byte-identity invariant, so it does not bind the guard's scope. Reported
   as a reading.
4. **No conflict found** between the fixture's 12-edge table and the existing `TRIAL_TRANSITIONS`: compared
   edge by edge (12/12 identical, terminal sets identical, initial state identical). Neither side changed.

## 9. Acceptance plan (how each bullet in `docs/plan_phase0c.md` §6 C1 is satisfied)

| Acceptance bullet (`docs/plan_phase0c.md` §6 C1) | Test |
|---|---|
| A raw SQL connection cannot insert an invalid transition | `test_c1_state_machine.py::test_raw_sql_refuses_every_matrix_row` — all 144 rows of `01` driven through a **raw `sqlite3` connection**; the 132 refusals asserted with their fixture **class/code**, the 12 allowed inserted; plus the 8 unknown-state probes and the two `null-` probes |
| … cannot UPDATE/DELETE/REPLACE any registry row | `test_c1_state_machine.py::test_append_only_rows` (raw SQL against every new table) |
| … migration leaves every pre-existing row byte-identical | `test_c1_migration.py::test_v2_to_v3_is_byte_identical` — a real v2 registry, per-table and registry digests via the fixture's digest rule, before/after |
| A retry event without a predecessor, or claiming unchanged inputs when the hash changed, is refused | `test_c1_state_machine.py::test_retry_rules` (all 8 `01` rows, incl. the converse, R3) |
| Duplicate submissions reuse the cache and still appear as attempts; a one-token change is a new trial id and hash | `test_c1_counts_budget.py::test_dedup_rows` (5 `04` rows) + `test_c1_fixture_reproduction.py::test_spec_canonical_strings` (`S1`/`S2` at index 91, both digests) |
| The six record groups round-trip with null-with-reason | `test_c1_record_groups.py::test_six_groups_round_trip` (all six worked rows, all 10 null cases) |
| Receipt: exactly one receipt with the right manifest hash; a second access without a new freeze raises | `test_c1_seal.py::test_receipt_protocol_rows` (steps 1–4) + `test_receipt_manifest_digest` |
| Access-control suite: search queries / report generators / feature caches / plot writers each fail closed | `test_c1_seal.py::test_negative_path_search_query`, `::test_negative_path_report_generator`, `::test_negative_path_feature_cache_builder`, `::test_negative_path_plot_cache_writer` |
| … per-store region tests (raw archive, normalized bars, derived daily bars, feature cache) | `test_c1_seal.py::test_per_store_region_negatives` (4 tests) |
| … proposer redaction; holdout status yes, performance no | `test_c1_seal.py::test_proposer_context_is_typed_redacted`, `::test_proposer_holdout_status_allowed`, `::test_proposer_holdout_performance_refused` |
| Compressed arrays: torn/checksum-mismatched → `results_unreadable`, never silently skipped | `test_c1_record_groups.py::test_result_array_integrity` (3 fixture cases + real Parquet corruption) |
| Determinism with an injected clock | `test_c1_migration.py::test_event_payload_determinism` (rows 1–3 of `05`, incl. the non-vacuous control) |
| (PD47) additive, logged, unexpected objects refuse, DDL comparison, seeded table | `test_c1_migration.py::test_mutations` (8 rows) + `::test_new_objects_and_entity_types` |
| (PD51) the sealed root is referenced only by `holdout/` | `test_c1_seal_static_guard.py` |
| C2-A3 marker named | `test_c1_seal.py::test_universe_exclusion_marker_is_the_pb2_authority` |
| `make oracles` covers `c1/` | `Makefile` `oracles` target; verified by `make oracles` |

## 10. What C3/C6 consume (the API surface frozen here)

C3's evaluator records a completed candidate through `trials.record_attempt()` (identity, canonical hash,
specification, data/timing, provenance, results), stores its daily series with `ResultArrayStore.record()` and
reads them back with `read_result_array()` — which is also the only path that can raise
`ResultsUnreadableError`, so a torn array can never enter a family statistic silently. C3 names a region on
every data access through `seal.require_in_region(context, …)` (its context built by the role-specific
`AccessContext` constructors) / `RegionCalendar`, and builds the packet into the `trial_results` group row.
C6's runner asks `counts(campaign_id)` for the four `[G p.26]` counts plus the run count, asks `BudgetLedger`
for "budget used" and for `authorize(canonical_hash, code_commit=…)` before any evaluation (the ceiling read
from the frozen spec, never an argument; an authorization reserves its slot), records the per-campaign
`CampaignReceipt`, and — for a
promotion event `I_b` — reads the `frozen_for_validation` count straight from the transitions the trigger
allowed. The Gate C record's C1 row ("forbidden operators and sealed-path access fail safely") is evidenced by
the access-control suite; C6 never needs a second access path to the sealed root.
