# Gate C recertification under the widened (funding) panel vocabulary

Status: design note written before the recertification runs (the `fullstack-guardian` design-doc
workflow; the frontend perspective is N/A). Authority: [G pp.25, 27, 28, 29, 34, 35]; the frozen
plan `docs/plan_phase0c.md` C6; the controller's recertification brief (2026-10-17); the funding
panel design note `specs/funding_panel_design.md` (§5 and §9, the escalation); D168 (the search
must cover the vocabulary it searches); D174 (the ruling this note records the response to).

The "v5" in the filename is the **recertification cycle** (the fifth certification-state issue:
FROZEN_v1 D146, FROZEN_v2/v3/v4 are spec statuses, D149 re-issued the record once). It is not a
spec status: `specs/search_spec.yaml` stays `FROZEN_v4` and **no spec leaf moves**.

## 1. Scope

In scope:

* the two full certification passes (`make gate-c`, real mode, `--spec specs/search_spec.yaml`),
  their byte-identity, and the [G p.25]/[G p.34] readings of the resulting record;
* the re-issue of `reports/gate_c/` (record, manifest, human record, all 33 evidence files), with
  the D149 package preserved byte-for-byte under `reports/gate_c/previous_v1/` and a committed
  `reports/gate_c/recertification.json` ledger stating the supersession, the reason, the old -> new
  pin mapping and the measured deltas;
* the update of the 19 pinned tests that encode the pre-funding certified arithmetic, with the old
  and new values both recorded in the ledger and in the tests' own comments;
* the bookkeeping: `docs/decision_log.md` D174, `docs/verification_log.md`, `docs/status.md`, the
  UI artifact index (it hashes the Gate C files).

Out of scope (and deliberately untouched):

* the funding panel itself (`features.py`, `world.py`, `panelcache.py`, `scores.py`,
  `pipeline.READABLE_FIELDS`, the proposer prompt) — merged at the base of this branch;
* the search spec (`FROZEN_v4`), its canonical SHA-256, the certification counts (100 per design),
  the calibration counts, the seed manifest and its pinned identity, the principal designs, the
  power-cell rules and every threshold — none is an input this package may move; the recertification
  re-establishes the evidence under the existing frozen inputs;
* the test assertions themselves: only pinned expected **values** move, never a comparison, a
  tolerance, a skip or an xfail;
* the committed Phase-1 record (`reports/phase1/`) and the paper record (`reports/paper/`): they are
  historical records of the Gate C state they were built against; this note records that the
  Phase-1 record's `certified_pins.gate_c_*` rows cite the now-superseded D149 package, and that no
  claim in the programme rests on those two bytes (D168/D171). They are not regenerated here (the
  worktree has no `data/**`; the records are read-only inputs to this package).

## 2. Why a recertification and not an in-place pin edit

The funding panel (`specs/funding_panel_design.md`) widened the decision panel and the published
readable vocabulary: `PANEL_COLUMNS` gained `funding_rate`/`ret_1d`, `PANEL_FIELDS` and
`READABLE_FIELDS` gained the windowed `past_funding_sum`/`volatility`, and the panel-cache version
moved `p2panel:v1` -> `p2panel:v2`. The certification's own scripted proposer carries three
`past_funding_interaction` variants (`rank(past_funding_sum(days={1,2,3}d))`); they were previously
refused by the feasibility screen as `reliance_on_an_unavailable_input`, and now they evaluate.

Measured on the fixture-scale campaign by the funding panel's own package (the exact `_campaign` of
`tests/unit/campaigns/test_c6_rounds.py`, `ScriptedCritic`, `world_root` removed):

| quantity | before the panel | after the panel |
|---|---|---|
| fixture campaign record sha256 | `41beacce85088ac73bdb46c4d7e55a52e1de70053da30f3efd243d1bebb3d6a6` | `82872d581adea84e44cf34685028155fd90be3a272811b90fa04c93eeee5d57b` |
| phase records sha256 (2 campaigns) | `ebdfb193871cdcda2bd1a35f514cb2bd2727e591cd5ae6f3c42a11a96ace9196` | `183979ba5414680c7d95e6dad8bc418eed86cd25a9584bca369d510459e313c1` |
| evaluations attempted / completed | 9 | 12 |
| unique evaluations | 14 | 19 |
| feasibility rejections | 6 | 4 |
| cost-reaching | 6 | 8 |
| frozen families | 2 | 3 |

Those are measured facts of the merged funding panel, not assumptions of this package. The certified
evidence (the Gate C record, the per-design bounds, the power curve, the certified budget, the two
pinned fixture digests and their dependent arithmetic) was established under the narrower
vocabulary; pin-editing it in place would silently alter the certificate. D168's lesson applies in
the other direction too: the search must cover the vocabulary it searches, so the certificate must
be re-established under that vocabulary. The response is therefore a **recertification**: re-run the
certification on untouched seeds and counts, re-issue the record, and record the old -> new mapping
in a ledger.

The recertification answer is **not** assumed. If any design's computed one-sided 95% bound exceeds
the spec's `certification.campaign_error_upper_95_max` (0.05), or the record's status is not
`proceed_to_phase_1_at_certified_budget`, this package stops and reports to the controller (PD41's
recertify-smaller path); it does not edit the test expectations to fit.

## 3. Data contracts

### 3.1 The record package (unchanged shape)

`reports/gate_c/gate_c.json`, `manifest.json`, `gate_c.md`, `evidence/S1..S33.json` are written by
`aiquant.campaigns.gate_c.write_record` exactly as before. The record schema
(`reports/gate_c/record_schema.json`) is **closed** (`additionalProperties: false`) and is not
revised: no key is added, removed or renamed. The re-issue metadata therefore lives in the D149
precedent's own places — a committed sibling ledger and the decision/verification logs — not inside
the schema-fixed record. The re-issued package is identified by its bytes (the ledger records every
hash).

### 3.2 `reports/gate_c/previous_v1/` (immutable old record)

A byte-for-byte copy of the D149 package: `gate_c.json` (`a5c8f754…`), `gate_c.md` (`772fc7e0…`),
`manifest.json` (`5913e3f0…`) and `evidence/S1..S33.json` (36 files total). Nothing in the
recertification path writes into this directory; it is the old record, preserved, as D149 preserved
D146's bytes in git history. (The D149 record's own `code_commit` is `d8acc12…`.)

### 3.3 `reports/gate_c/recertification.json` (the ledger)

A committed JSON object with at least:

```
{
  "record_type": "gate_c_recertification",
  "version": 2,
  "supersedes": {"gate_c_sha256": "<old>", "manifest_sha256": "<old>",
                  "markdown_sha256": "<old>", "evidence_set_sha256": "<old>",
                  "archive": "reports/gate_c/previous_v1/"},
  "reason": "the funding panel widened the readable vocabulary (D174)",
  "command": "make gate-c",
  "spec": {"path": "specs/search_spec.yaml", "status": "FROZEN_v4", "sha256": "<unchanged>"},
  "code_commit": "<the clean commit the runs were launched from>",
  "runs": {"count": 2, "byte_identical": true, "files_per_run": 36,
           "wall_seconds": [284.53, 284.93],
           "run_1": {"artifact_set_sha256": "<set>", "sha256_list_sha256": "<list>"},
           "run_2": {"artifact_set_sha256": "<set>", "sha256_list_sha256": "<list>"}},
  "pin_mapping": {"reports/gate_c/gate_c.json": {"old": "<old>", "new": "<new>"},
                  "certified_fixture_campaign_record": {"old": "...", "new": "..."}, ...},
  "moved_files": {"gate_c.json": {"old": "...", "new": "..."}, ...},
  "measured_deltas": {...},
  "certification": {"per_design_bounds": [...], "power_cells": [...],
                    "campaigns_reaching_primary_test": N,
                    "certified_budget": {...}},
  "status": "proceed_to_phase_1_at_certified_budget"
}
```

`old_sha` and `new_sha` are the `gate_c.json` SHA-256 values; the manifest/markdown/evidence-set
hashes and the complete old -> new table are recorded beside them so every moved byte is named.

### 3.4 The 19 pinned tests

The failing tests are the certification event (correctly not forced on the funding branch). Their
pinned expected values move to the measured post-panel values:

| test file | what it pins |
|---|---|
| `tests/unit/campaigns/test_c6_rounds.py` (6 tests) | `CERTIFIED_FIXTURE_RECORD_SHA256`, `CERTIFIED_PHASE_RECORDS_SHA256`, the fixture arithmetic constants (`FIXTURE_EVALUATED`, `FIXTURE_FEASIBILITY_REJECTED`, `FIXTURE_COST_REJECTED`, `FIXTURE_NEIGHBORHOOD`, `FIXTURE_KEPT`, `FIXTURE_UNIQUE`), `DEAD_FAMILIES`/`LIVE_FAMILIES`, and the per-round arithmetic that follows from them |
| `tests/unit/phase1/test_p2_campaign.py` (3) | the campaign record digests/counts and the feasibility-refusal detail |
| `tests/unit/phase1/test_p2_per_round_registry.py` (3) | the per-round registry rows/arrays and the single-shot equivalence |
| `tests/unit/phase1/test_p2_reuse.py` (4) | the reuse counts/digests at identical and changed inputs |
| `tests/unit/phase1/test_p2_rounds.py` (3) | the printed plan's authorized counts and the round totals |

Every change is an **expected-value update with the old value retained**: the module docstring and
the ledger name the pre-panel arithmetic, and no `assert` becomes weaker (no `>=` for `==`, no
tolerance, no removed comparison, no skip). Where a value is derived (e.g. the authorized count
after round 1 is `FIXTURE_EVALUATED`-dependent), the test keeps deriving it.

## 4. Invariants

1. **No invented number.** Every threshold in this package is either a [G] value already carried by
   the frozen spec (`0.05`, 100 campaigns, the power rule) or a measured output of the two runs,
   recorded in the ledger.
2. **Untouched certification inputs.** The spec bytes, the seed manifest (id, freeze instant,
   canonical digest), the principal designs, the campaign counts and the world generators do not
   move. Only the evaluator's vocabulary (already merged) differs from D149.
3. **Byte identity.** Two complete `make gate-c` passes on the same clean tree produce identical
   bytes in all 36 output files. Nondeterminism is a defect; no retry or sleep is used to obtain it.
4. **The old record is immutable.** The D149 package is copied (not moved) to `previous_v1/` before
   the first run; its files are hashed in the ledger and never written again.
5. **A pin moves only with a ledger entry.** Every changed expected value appears in
   `recertification.json`'s `pin_mapping`/`measured_deltas` with its old value and the reason.
6. **No weakened assertion, no skipped test.** The 19 failing tests become green against the new
   measured pins; every other test is untouched.
7. **Missing is never zero; determinism is a defect if broken.** The funding panel's own invariant
   is not revisited here; the certification reads no wall clock into a byte-reproducible artifact
   (the C6-R16 rule stays: `runtime_hours` is the declared estimate, the measured wall goes to the
   verification log).
8. **No live calls, no real campaign, no `data/**` write by the certification run.** The 0C
   certification runs over the generated C5 worlds and writes only `reports/gate_c/`; the suite's
   own fixture tests write their declared gitignored zone (`data/reports/`) and read no real
   release.

## 5. Failure modes

| failure | behaviour |
|---|---|
| a design's computed bound > 0.05 | **stop**; report the bound table and the failing design; no test expectation is edited; the controller rules (PD41 recertify-smaller path) |
| the new record's status is not `proceed_to_phase_1_at_certified_budget` | **stop**; report the record's status and the failing gate; no sign-off is fabricated |
| the two runs differ by one byte | **stop**; the difference is a defect, reported with the differing files; no rerun-with-retry |
| `content_assertions_passed` is false | **stop**; report the A1–A12 failures; the assertion is not relaxed |
| the schema refuses the record | **stop**; report the violations; the schema is not revised to fit (unless the failure is a genuine schema defect, in which case it is escalated, not patched here) |
| the tree is dirty at launch | `make gate-c` refuses (typed `RunnerError`); the package commits the pre-run state first and launches from a clean commit |
| a non-pinned test fails | investigate; do not skip; report faithfully |
| a funding-panel test fails | the base is not certifiable; stop and report (the panel package owns it) |

## 6. Acceptance-test map (plan C6 + the brief)

| # | acceptance | evidence |
|---|---|---|
| 1 | two full `make gate-c` passes, all 36 files byte-identical | §8.1: commands, wall times, per-file SHA-256 sets, `cmp`/`diff` clean |
| 2 | per-design campaign-error bound computed (Clopper–Pearson), each ≤ `certification.campaign_error_upper_95_max = 0.05` | §8.2: the new record's `certification.designs` table; the bound is recomputed from the counts by `content_assertions` A2 and by the tests |
| 3 | power curve at {0, 0.5, 1, 2, 4}× MERNE × {1, 5} days, pass rule at 1× MERNE | §8.3: the new record's `power.cells` |
| 4 | certified realized budget published and its Phase-1 relation | §8.4: `certified_budget` (unique evaluations max, family count, neighborhood size) |
| 5 | the 19 failing tests green against the new measured pins; no assertion weakened | §8.5 + the test diff; `uv run pytest` over the five files |
| 6 | the rest of the suite green | `make check` (ruff, format-check, mypy --strict, oracles, pytest) |
| 7 | the funding panel's own suite still green | `tests/unit/search/test_funding_panel.py` and the search suites inside `make check` |
| 8 | the re-issue is recorded and the old record preserved | `reports/gate_c/recertification.json`; `previous_v1/` hashes re-derived |
| 9 | status read from the new evidence | §8.6: the record's `status` line, quoted |

## 7. The procedure

1. Preserve the D149 package under `reports/gate_c/previous_v1/` and hash all 36 files.
2. Commit the pre-run state (design note + `previous_v1`); the tree must be clean.
3. Run `make gate-c` twice, saving each full output set; compare all 36 SHA-256 values; restore the
   committed record files between runs so the second run starts from the same committed tree.
4. Read the new record: per-design bounds, power, `campaigns_reaching_primary_test`,
   `certified_budget`, `status`, `content_assertions_passed`. **Stop if any bound > 0.05 or the
   status is not `proceed_to_phase_1_at_certified_budget`.**
5. Derive the fixture-scale arithmetic (the 19 tests) from the measured fixture campaign and update
   the pinned values, retaining the old ones in comments; record every move in the ledger.
6. Write `reports/gate_c/recertification.json`; refresh the artifact index and the docs; append D174
   and the verification-log row.
7. Run the five affected test files, then `make check` completely; report the real output.

## 8. Measured results

### 8.1 The two-run byte identity

Command (both runs): `make gate-c GATE_C_ARGS="--spec specs/search_spec.yaml"`, on the clean tree
at commit `27f7a65535e933bc3d7b5a71f75c9c6e38a9d999` (the pre-run state of this package). The
committed D149 record files were restored between the runs, so both started from the same committed
tree.

| run | wall (s) | gate_c.json sha256 |
|---|---|---|
| 1 | 284.53 | `07d1b6b06ae50ac4ce99b98f7c9e89de95601ea931c5246a55aa6aa085160852` |
| 2 | 284.93 | `07d1b6b06ae50ac4ce99b98f7c9e89de95601ea931c5246a55aa6aa085160852` |

**All 36 output files are byte-identical across the two runs**: the two sorted per-file SHA-256
lists (`gate_c.json`, `gate_c.md`, `manifest.json`, `evidence/S1..S33.json`) are equal, and
`diff -r` of the two saved output trees is clean. The re-issued package is

| file | D149 (preserved) | recertified |
|---|---|---|
| `gate_c.json` | `a5c8f754dff427a7b62ea0d147c0eb97fa2f64390c4371b252bf270680cd881b` | `07d1b6b06ae50ac4ce99b98f7c9e89de95601ea931c5246a55aa6aa085160852` |
| `manifest.json` | `5913e3f0cbc6bc5de07573779265b4b013c9b46e016a2d536da89a821fdd3a57` | `24e69f50c45dbc238429287cfdaac9f956469df164834fa20e811cadd76f48c6` |
| `gate_c.md` | `772fc7e08b40b63fb1fe256ab94eb4efbc4ad8f58785cb2ad0467b478421dc28` | `a9bc733d14044a2d0d89fcfc1e01d4ed83aba602aad5067d39f41f50b9605cef` |
| `evidence/S1..S33.json` | unchanged | unchanged (33 files) |

Only three files moved; the evidence pointers are byte-identical because the S-item evidence
carries pointers and verdicts, not the counts. Inside `gate_c.json` the only moved content is
`certified_budget.unique_evaluations_max` (9 -> 12), `code_commit`, and the two determinism
digests; `manifest.json` moves only in `code_commit` (`d8acc12…` -> `27f7a65…`). The artifact-set
SHA-256 (sorted `path + digest` lines over the 36 files) is
`3c386b277c890a10076ab015c66f83196f3bded44884d9e76e3ebc8b06cbb5cc` (old:
`6aaf4ada538078970dbec04ef32563e90e79a44beb690c935dfdb7c0990a2509`).

### 8.2 The per-design campaign-error bound

Read from the new record's `certification` block (computed by the frozen Clopper–Pearson code and
re-checked by the record's own A2 content assertions):

| design | campaigns | failures | one-sided 95% bound | cap | passes |
|---|---|---|---|---|---|
| `zero_edge` | 100 | 0 | `0.0295130496070399` | 0.05 | true |
| `broken_link` | 100 | 0 | `0.0295130496070399` | 0.05 | true |
| `cross_sectional` | 100 | 0 | `0.0295130496070399` | 0.05 | true |
| `funding` | 100 | 0 | `0.0295130496070399` | 0.05 | true |
| pooled (information only) | 400 | 0 | `0.0074613555287996` | — | — |

No design exceeds the spec's `certification.campaign_error_upper_95_max = 0.05`; the certification
is a pass on the pre-declared per-design rule. `campaigns_reaching_primary_test` is **0** (the same
depth fact D168 recorded: no candidate passed the cost screen on the principal-null worlds).

### 8.3 The power curve

Read from the new record's `power.cells` (100 runs per cell; the values are identical to D149's):

| planted × MERNE | horizon (days) | runs | recovery | CI (lower, upper) | 1× pass rule applies |
|---|---|---|---|---|---|
| 0 | 1 | 100 | `0.00` | `0.00`, `0.0295130496070399` | false |
| 0 | 5 | 100 | `0.00` | `0.00`, `0.0295130496070399` | false |
| 0.5 | 1 | 100 | `1.00` | `0.9704869503929601`, `1.00` | false |
| 0.5 | 5 | 100 | `1.00` | `0.9704869503929601`, `1.00` | false |
| 1 | 1 | 100 | `1.00` | `0.9704869503929601`, `1.00` | **true** |
| 1 | 5 | 100 | `1.00` | `0.9704869503929601`, `1.00` | **true** |
| 2 | 1 | 100 | `1.00` | `0.9704869503929601`, `1.00` | false |
| 2 | 5 | 100 | `1.00` | `0.9704869503929601`, `1.00` | false |
| 4 | 1 | 100 | `1.00` | `0.9704869503929601`, `1.00` | false |
| 4 | 5 | 100 | `1.00` | `0.9704869503929601`, `1.00` | false |

The zero-plant cell recovers 0.00 (the detector is not a leak) and the 1× MERNE cells clear the
frozen pass rule (point 1.00 >= 0.80 and lower bound 0.9705 >= 0.65).

### 8.4 The certified realized budget and the Phase-1 consequence

`certified_budget` in the re-issued record:

```
unique_evaluations_max: 12      (D149: 9)
hypothesis_family_count: 4      (unchanged)
neighborhood_size: 0            (unchanged)
phase_1_relation: real_search_budget_must_match_null
```

The move is the direct consequence of the widened vocabulary: the scripted draw's three
`past_funding_sum` variants now run, so the largest per-campaign unique-evaluation count across the
400 certification campaigns is 12 rather than 9. Phase 1's null budget must match this realized
budget (`real_search_budget_must_match_null`); D168's ruling that the 2.95% bound does not transfer
to Phase 1's operating depth **stands unchanged** (it is conditional on zero cost-screen survivors
and the 2-day/4-instrument tape), and the matched-null harness remains designed, ratified and
unrun. No promotion claim exists, so no claim rests on any bound.

### 8.5 The pin mapping and the test update

The full table (with the two runs' digests and the moved-file content delta) is
`reports/gate_c/recertification.json`. The certification pins:

| pin | old | new |
|---|---|---|
| `CERTIFIED_FIXTURE_RECORD_SHA256` | `41beacce…d6a6` | `82872d581adea84e44cf34685028155fd90be3a272811b90fa04c93eeee5d57b` |
| `CERTIFIED_PHASE_RECORDS_SHA256` | `ebdfb193…9196` | `183979ba5414680c7d95e6dad8bc418eed86cd25a9584bca369d510459e313c1` |
| `FIXTURE_EVALUATED` | 9 | 12 |
| `FIXTURE_FEASIBILITY_REJECTED` | 6 | 4 |
| `FIXTURE_NEIGHBORHOOD` | 10 | 15 |
| `FIXTURE_KEPT` | 4 | 6 |
| `FIXTURE_UNIQUE` | 14 | 19 |
| `DEAD_FAMILIES` | `past_funding_interaction`, `reversal_with_cost_limit` | `reversal_with_cost_limit` |
| `LIVE_FAMILIES` | trend, cross-sectional momentum | + `past_funding_interaction` |

The remaining moved expectations are the arithmetic derived from those constants (per-round
evaluated/screened/stopped counts and the authorized-plan counts), the Phase-1 fixture's executable
count (9 -> 12), the reuse counts (7 -> 10 reuses, 5 -> 2 misses), the runtime block's
`unique_evaluations_used` (9 -> 12) and `seconds_per_evaluation` (`0.222222` -> `0.166667`, 2/12),
and the unavailable-input negative control (`past_funding_sum` -> `dollar_volume`, the one declared
field outside the published vocabulary). All 19 tests pass; 77 tests pass across the five files; no
assertion was weakened, skipped or deleted.

### 8.6 The status

Read from `reports/gate_c/gate_c.json`: **`proceed_to_phase_1_at_certified_budget`**;
`determinism.bit_identical: true`; `determinism.content_assertions_passed: true`. The record is
written unsigned (`CONTROLLER-SIGNOFF-REQUIRED`, G13-4) and awaits the controller's ratification.

## 9. Escalations

1. The controller must ratify the recertified record and sign it (it is written unsigned,
   `CONTROLLER-SIGNOFF-REQUIRED`, per G13-4).
2. If any bound exceeds 0.05 or the status is not `proceed_to_phase_1_at_certified_budget`, this
   package stops; the controller rules on PD41's recertify-smaller path (or the on-failure path:
   freeze real search, diagnose the earliest incorrect gate, repair, recertify on untouched seeds).
3. The committed Phase-1 record and paper record cite the superseded D149 package; this note records
   it. Regenerating them is a separate, controller-visible event (the Phase-1 record's D168 bound
   scope is unchanged by this recertification until the matched-null harness exists).
