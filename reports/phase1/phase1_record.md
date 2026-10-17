# Phase 1 record — a measured null discovery

status: **phase_1_complete_null_discovery**

This record closes Phase 1 with no promotion and an empty shortlist. It is written unsigned: every sign-off row carries the `CONTROLLER-SIGNOFF-REQUIRED` marker with a null name and date ([G p.34]; agent output is not a sign-off).

## Verdict

- result: **null_discovery**
- final decision: **null_discovery**
- a null result is a legitimate outcome [G p.2]; no candidate survives the frozen gates, and the shortlist is empty
- campaigns with `R_b > 0`: 0; `R_b` total: 0
- campaigns without a record: P1-REAL-0001, P1-REAL-0002, P1-REAL-0014 (attempt rows {'P1-REAL-0001': 0, 'P1-REAL-0002': 0, 'P1-REAL-0014': 0}); no `R_b` field exists for them. 0001/0002 have zero attempt rows (no specification evaluated, so no promotion can have occurred); 0014's lost round-1 work (D170) makes its absent promotion a documentation limitation, not a measured zero.
- the shortlist is empty (zero frozen families)

### Scope

- world: W-RD / design: real_panel
- readable fields: close, eligible, quote_volume
- frozen operators: lag, trailing_mean, trailing_sd, delta, rank, zscore, sign, clip, +, -, *, /, <, <=, >, >=, ==, AND, OR, NOT
- start-list families: trend, cross_sectional_momentum, reversal_with_cost_limit, past_funding_interaction
- tape: 1371 decision days, 166 eligible instruments before ranking; klines manifest `b466046c4a660414c818aae4830e08e6517025d83c0241578f64b76fd6972a5d`, world hash `75e2ac1f9f3651cab28a68251255fdc5be400bf1b4360e103781e7935cb1de16`

## The chain

21 registered campaigns; 18 records read. The absent records are named with their reasons.
- older shapes: rounds absent in P1-REAL-0003, P1-REAL-0004, P1-REAL-0005, P1-REAL-0006; runtime_cost absent in P1-REAL-0003, P1-REAL-0004, P1-REAL-0005, P1-REAL-0006, P1-REAL-0007; each absent block is null with a written reason, never zero

| campaign | commit | rounds (count/stop) | unique evals used | feasibility → cost → neighborhood → primary (m) | R_b | record sha256 |
|---|---|---|---|---|---|---|
| P1-REAL-0003 | `19037a65dc82` | - | 2 | 0 → 0 → 0 → 0 | 0 | `89106bd41b0839c9` |
| P1-REAL-0004 | `a8556cd5ebf7` | - | 2 | 0 → 0 → 0 → 0 | 0 | `ad8eb9d19be50ec2` |
| P1-REAL-0005 | `fa92ae051bed` | - | 3 | 0 → 0 → 0 → 0 | 0 | `a39911b29c26800d` |
| P1-REAL-0006 | `585700682006` | - | 1 | 0 → 0 → 0 → 0 | 0 | `9975f611f681e13e` |
| P1-REAL-0007 | `2b279448205e` | 3 / stopped_family_all_variants_failed | 2 | 0 → 0 → 0 → 0 | 0 | `b6dbf33dda811070` |
| P1-REAL-0008 | `3112c515339c` | 3 / no_progress_two_empty_rounds | 4 | 0 → 0 → 0 → 0 | 0 | `e9a61b9aeae06baf` |
| P1-REAL-0009 | `072c72d6aadd` | 3 / no_progress_two_empty_rounds | 19 | 3 → 3 → 3 → 3 (m=3) | 0 | `d27c951f6e55224b` |
| P1-REAL-0010 | `f515fc040268` | 2 / fixed_budget_reached | 2 | 2 → 0 → 0 → 0 | 0 | `d7b946b139caaf2a` |
| P1-REAL-0011 | `ac43c0e25fbc` | 2 / fixed_budget_reached | 3 | 3 → 0 → 0 → 0 | 0 | `823537a9235e73ba` |
| P1-REAL-0012 | `ac43c0e25fbc` | 3 / no_progress_two_empty_rounds | 6 | 1 → 1 → 1 → 1 (m=1) | 0 | `3bd5041c3e68b377` |
| P1-REAL-0013 | `df3802d0afe2` | 3 / no_progress_two_empty_rounds | 20 | 7 → 4 → 4 → 4 (m=4) | 0 | `d4c74a1671389f54` |
| P1-REAL-0015 | `9c0263ea4055` | 3 / no_progress_two_empty_rounds | 22 | 5 → 3 → 3 → 3 (m=3) | 0 | `e11a6d645c938af6` |
| P1-REAL-0016 | `90a2d67bba67` | 3 / no_progress_two_empty_rounds | 14 | 5 → 3 → 3 → 3 (m=3) | 0 | `f95c5c440e00043a` |
| P1-REAL-0017 | `9c5389e9d5ae` | 3 / no_progress_two_empty_rounds | 7 | 1 → 1 → 1 → 1 (m=1) | 0 | `37b3352644401b60` |
| P1-REAL-0018 | `9c5389e9d5ae` | 3 / no_progress_two_empty_rounds | 1 | 1 → 0 → 0 → 0 | 0 | `95c7a36594064f75` |
| P1-REAL-0019 | `0d4e8b0130b1` | 3 / no_progress_two_empty_rounds | 1 | 1 → 0 → 0 → 0 | 0 | `856c1f3d3d0511b5` |
| P1-REAL-0020 | `2f4f9e957a3c` | 3 / no_progress_two_empty_rounds | 8 | 3 → 1 → 1 → 1 (m=1) | 0 | `381e057ac5c17064` |
| P1-REAL-0021 | `2f4f9e957a3c` | 3 / no_progress_two_empty_rounds | 0 | 0 → 0 → 0 → 0 | 0 | `27b243bb436323d8` |

### Campaigns without a record

| campaign | reason | source |
|---|---|---|
| P1-REAL-0001 | no record artifact was produced: record persistence landed after this campaign (commit 7ba6ca6); the evidence survives as the registry campaign row, the campaign receipt and the log | docs/status.md section 7 (P2 ATTEMPT 1); registry campaign event + receipt |
| P1-REAL-0002 | the campaign crashed on its first real evaluation (an untyped KeyError on a delisted instrument) before any record was written; it is registered with zero attempt rows and no receipt | docs/status.md section 7 (P2 ATTEMPT 2); registry campaign event |
| P1-REAL-0014 | the campaign refused in round 2 (RESPONSE_MALFORMED: a hypothesis declared no variants); under the pre-D170 accounting the completed round-1 work was never written to the registry and no record or receipt exists, so that work is unrecoverable | docs/decision_log.md D170; docs/status.md section 7 |

## Accounting (PD36)

- the registry's own predicate: distinct canonical_hash over attempts that recorded a 'running' transition and have a non-null hash (src/aiquant/registry/trials.py counts().unique_evaluated_specifications), applied across the chain
- proposals: **43** unique evaluated specifications (39 on the complete tape, 8 before it)
- neighborhood slots: **47** unique evaluated specifications (47 on the complete tape)
- union: **90** (overlap 0)
- attempts: 185 rows = 121 proposals + 64 neighborhood slots; outcomes {'duplicate': 50, 'failed': 8, 'invalid': 20, 'rejected': 27, 'screened': 80}
- reuse hits: **50** rows (`evaluation_reused = 1`), matching the records' sum of 50
- ceiling arithmetic: 18 recorded campaigns x 1000 = 18000 unique-evaluation ceiling; used 117 (max per campaign 22 at P1-REAL-0015)
- the journal headline `≈41` (docs/status.md section 7 (the pre-registered exhaustion entry)) is reconciled to the exact registry counts in the JSON record

## Primary-test evidence

13 recorded rows; 16 arrivals in total (13 recorded evidence rows + 3 arrivals whose p-values predate the field = 16).

| campaign | attempt | family | m | raw p | Holm-adjusted p | decision |
|---|---|---|---|---|---|---|
| P1-REAL-0012 | P1-REAL-0012-A0002 | trend | 1 | 915/1001 | 915/1001 | not_rejected |
| P1-REAL-0013 | P1-REAL-0013-A0001 | trend | 4 | 958/1001 | 1 | not_rejected |
| P1-REAL-0013 | P1-REAL-0013-A0003 | cross_sectional_momentum | 4 | 88/91 | 1 | not_rejected |
| P1-REAL-0013 | P1-REAL-0013-A0004 | cross_sectional_momentum | 4 | 915/1001 | 1 | not_rejected |
| P1-REAL-0013 | P1-REAL-0013-A0007 | past_funding_interaction | 4 | 915/1001 | 1 | not_rejected |
| P1-REAL-0015 | P1-REAL-0015-A0001 | trend | 3 | 958/1001 | 1 | not_rejected |
| P1-REAL-0015 | P1-REAL-0015-A0002 | trend | 3 | 915/1001 | 1 | not_rejected |
| P1-REAL-0015 | P1-REAL-0015-A0004 | cross_sectional_momentum | 3 | 915/1001 | 1 | not_rejected |
| P1-REAL-0016 | P1-REAL-0016-A0002 | trend | 3 | 915/1001 | 1 | not_rejected |
| P1-REAL-0016 | P1-REAL-0016-A0004 | cross_sectional_momentum | 3 | 958/1001 | 1 | not_rejected |
| P1-REAL-0016 | P1-REAL-0016-A0005 | cross_sectional_momentum | 3 | 915/1001 | 1 | not_rejected |
| P1-REAL-0017 | P1-REAL-0017-A0004 | cross_sectional_momentum | 1 | 958/1001 | 958/1001 | not_rejected |
| P1-REAL-0020 | P1-REAL-0020-A0007 | past_funding_interaction | 1 | 915/1001 | 915/1001 | not_rejected |

p-value set: 88/91, 915/1001, 958/1001; family-size m values: [1, 3, 4]
- P1-REAL-0009: 3 arrivals without p-values — the record predates the primary_test_evidence field (D167); the three p-values existed only in memory

## The bound's scope (D168)

- the certified one-sided 95% bound does not transfer to Phase 1's operating depth; it is conditional on zero cost-screen survivors and a two-decision-day tape
- certified per-design upper 95% bound: 0.0295130496070399 (campaigns reaching the primary test: 0; certified neighborhood size: 0)
- zero cost-screen survivors on the four certification designs: campaigns_reaching_primary_test = 0; certified neighborhood_size = 0
- a two-decision-day, four-instrument tape: D168: the certified worlds were 4 instruments x 9 tape days with 2 decision days; Phase 1's W-RD carries 1371 decision days and 1370 return days over 166 eligible instruments
- no Phase-1 promotion claim may cite the certified 2.95% bound; the Phase-1 record states the bound's actual scope as a documented limitation, never as a substitute for a control (D168)
- matched-null design: specs/matched_null_design.md — designed and ratified (D169); NOT run; trigger: a promotion claim from P3's shortlist freeze onward (promotion claims: 0)
- no promotion claim rests on any bound: True

## The holdout

- read: False; receipts: 0; events: 0; status: `never_used` (uses per pair 1, used 0)
- the registry holds no holdout_access_receipt row and no holdout_access event; holdout_access_status(used=0, uses_per_pair=1, pair_seen=False) == never_used; the sealed reader is the only exposure path and it was not invoked
- P4's single holdout read does not occur for an empty shortlist; the single-use reservation remains unused.
- limitation: a sealed historical test controls project access but cannot establish that the model had no prior knowledge ([G p.21])

## Runtime and cost ([G pp.25, 32, 33])

- campaign seconds: 6509.174565 over 13 measured records
- evaluation seconds: 5380.456671 over 13 measured records
- panel seconds: 25.981145 over 13 measured records
- model cost: 0.316387 USD measured over 13 records; priced upper bound: 4.749472 USD
- model calls: proposer 43, critic 260; aggregate failed-job rate: 2/43
- records without a measured block: P1-REAL-0003, P1-REAL-0004, P1-REAL-0005, P1-REAL-0006, P1-REAL-0007 (the record predates the runtime_cost block; these campaigns' runtime and model cost are unknown, not zero)
- unknown terms (stated as unknown, never zero): failed_job_rate, host_cost, memory_peak_mib, seconds_per_evaluation

## Data versions

- data_version_1: klines `4bc5cee3136b917129a328802715c7739376eb0a08c1d907cb63486c9b78464c`, world hash `8071f31b5e127fa4cace82daf631f8cdc9d0b4223b1d7af53cab114fb22b7519`, 1371 decision days, 166 eligible / 209 ranked; campaigns P1-REAL-0003, P1-REAL-0004, P1-REAL-0005, P1-REAL-0006, P1-REAL-0007, P1-REAL-0008
- data_version_2: klines `b466046c4a660414c818aae4830e08e6517025d83c0241578f64b76fd6972a5d`, world hash `75e2ac1f9f3651cab28a68251255fdc5be400bf1b4360e103781e7935cb1de16`, 1371 decision days, 166 eligible / 209 ranked; campaigns P1-REAL-0009, P1-REAL-0010, P1-REAL-0011, P1-REAL-0012, P1-REAL-0013, P1-REAL-0015, P1-REAL-0016, P1-REAL-0017, P1-REAL-0018, P1-REAL-0019, P1-REAL-0020, P1-REAL-0021
- transition between P1-REAL-0008, P1-REAL-0009: the records pin two panel versions; the later one is the complete tape (D160's daily-entry union). Both are recorded; they are never merged or silently collapsed.
- receipts: 18 present; 3 absent (named with reasons in the JSON record)

## Exhaustion (the pre-registered end rule)

- zero new unique evaluations on a complete tape with an unthrottled critic: every proposal either reuses a prior evaluation at identical inputs (reuse.misses.no_prior_attempt_of_this_specification = 0) or is refused pre-evaluation
- quoted: `no_prior_attempt_of_this_specification: 0; reused: 8; evaluations_reused: 8; unique_evaluations_used: 0; distinct_specifications: 0; evaluations_completed: 0`
- record: `27b243bb436323d8fcd3ed435aea1e7cfea7a19c01b591c792784f2f6b8259ed`

## Shortlist freeze (P3)

- qualifying families: 0; frozen selection: 0; reason: no candidate reached `frozen_for_validation` in any campaign
- rule: `rank_qualifying_families_by_the_frozen_selection_metric_lexicographic_canonical_trial_id_tie_break_held_families_recorded_with_reason_shortlist_cap_held`
- cap: 3 families ([G p.28])
- freeze content sha256: `34ce229e2bd37aafff53004c90646c48fdcead708bc5b639ce828c02edf7cc27`
- P4's holdout read does not occur for an empty shortlist; the single-use reservation remains unused.

## Limitations and exceptions

- sealed historical test: a sealed historical test controls project access but cannot establish that the model had no prior knowledge ([G p.21])
- bound scope: the certified per-design bound is conditional on zero cost-screen survivors and a two-decision-day tape; it does not transfer to Phase 1's operating depth, and no promotion claim rests on any bound (D168)
- matched-null harness: designed and ratified; not run (no promotion claim)
- independent review claimed: False ([G p.34])
- 0014: P1-REAL-0014's completed round-1 work was lost from the registry before the per-round-write fix (D170); the fix closes the hole for future campaigns and no search draw is reconstructed

| exception | claim prevented | closure condition |
|---|---|---|
| E1 | A point-in-time (PIT) certified value / profitability / investment factor reconstruction from SimFin [G p.6, p.11] | Original-vintage statements obtained (e.g. BASIC as-reported after a sample test, or a verified original-vintage dataset) and re-audited |
| E2 | An exact raw-close screen for names whose band straddles $5 or that have unsupported (reverse/ambiguous) splits | Detected split factors verified against SEC for the audit split names, and a reverse-split method or evidence |
| E3 | Value factor (book equity / December market equity), value-weighted portfolios, size breakpoints and the French 2x3 layout | Market equity verified on the audit names against SEC filings and a reliable shares series for the universe |
| E4 | Exact LTW size/momentum replication (the original requirement completed exactly); any claim that a crypto size factor was reconstructed [G p.15] | A trustworthy PIT market-cap panel (or the authors' data/code) is acquired and the definition sheet's inputs and dates are satisfiable, then the numerical reconstruction is attempted |
| E5 | Fine-grained fill and delay realism: any claim that execution timing, partial fills or slippage were validated on sub-hourly data [G p.19] | Sub-hourly data is acquired and the realistic delayed/finer-data replay is run and decomposed against the coarse simulator |

## Sign-offs ([G p.34])

| role | signature_status | name | date | checklist |
|---|---|---|---|---|
| data_reviewer | CONTROLLER-SIGNOFF-REQUIRED | None | None | snapshots and mappings: the two pinned panel versions, the funding/mark/membership pins and every receipt's klines manifest |
| implementation_reviewer | CONTROLLER-SIGNOFF-REQUIRED | None | None | deterministic fixtures: the record's byte-identical regeneration and its content assertions |
| statistical_reviewer | CONTROLLER-SIGNOFF-REQUIRED | None | None | split, null and inference code: the primary-test evidence, the empty shortlist and D168's bound scope |
| final_reviewer | CONTROLLER-SIGNOFF-REQUIRED | None | None | holdout access and disposition: the seal is unread, the reservation is unused and P4 does not occur |

- source: [G p.34] who signs what; the D134 CONTROLLER-SIGNOFF-REQUIRED marker

## Enduring rule ([G p.36])

every reported return must connect to a known data version, a permitted decision, an actual simulated holding and a recorded selection history

- source: [G p.36] (quoted verbatim)

## Determinism and content assertions

- content assertions passed: True
  - A1 every record and registered campaign is accounted for
  - A2 every primary-test evidence row and the p-value set match the records
  - A3 no promotion and an empty frozen shortlist
  - A4 no holdout receipt, event or read
  - A5 the runtime sums equal the stated per-record sums
  - A6 the registry and record accounting cross-checks hold
  - A7 the data-version pins are internally consistent
  - A8 the certified pins match the committed Gate C artifacts and the spec
  - A9 P1-REAL-0021 is the quoted exhaustion row
  - A10 every null value carries a reason
- the artifacts contain no timestamp, no generating commit, no absolute path and no random value; `--command check` regenerates every byte and compares it
