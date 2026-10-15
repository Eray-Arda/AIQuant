# AI Quant Phase 0C — Search Protocol

Status: **C0a deliverable, dated 2026-10-11; C0b's measured blocks filled and the spec frozen
2026-10-15 (`specs/search_spec.yaml` v1 `FROZEN_v1`, canonical hash
`93b9348c33d730a332240d8e01bc9d8bbae20069cfba46c3cc028660b939272a`).**
This is the [G p.35] **SEARCH PROTOCOL record** required before preregistration: the partition
lock, the information-access rules, the purging/embargo policy, the declared primary test, the
**frozen decision function**, the frozen cost stress and missing-data rules, the [G p.35]
configuration fields, and the region-scoping design. It also carries the [G p.28] process contract
so the scripted 0C skeleton is Phase-1-ready.

**Campaign use is gated mechanically:** the spec must load as `FROZEN_v1`
(`aiquant.search.spec.require_frozen`; `make search-spec` prints the status, and the campaign entry
is `--require-frozen`), the partition must be locked (`require_locked_partition`) and the
certification-manifest identity must be pinned (`seeds.frozen_manifest_identity`). The status
reached `FROZEN_v1` after **C0b** measured the two blocks that C0a reserved as **`C0B-MEASURED`**
(partition-lock coverage evidence; MERNE — the numbers are in (a) and (f) below) and never after any
result was viewed [G p.3, 25]; C5 still fills the generator parameters
(`generator.fitted_vector` is the one leaf left `unresolved`, `specs/c0_design.md` ambiguity 3), and
the freeze is one-way: any further change is a new version with a written reason [G p.9].

Authority: the frozen plan `docs/plan_phase0c.md` (D89–D94), subordinate to [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (39 pp., v1.0, 4 Oct 2026).
Page numbers are PDF pages (= printed footer "NN / 39"). Section (a)–(h) follows the plan's C0
bullet. Every number below is a row of `specs/search_spec.yaml` cited to a [G] page or to a
`PDn` proposed default (plan section 5, frozen by the controller 2026-10-11 under the user AFK
mandate, user review pending), or is explicitly labelled `proposed default — frozen by controller,
user review pending (C0a)`; section 10 indexes them.

## (a) The partition lock and its coverage evidence [G p.21]

PD30, frozen as a controller default with user review pending: discovery **≤ 2023-12-31**;
validation **2024-01-01 .. 2025-03-31**; holdout **2025-04-01 .. 2026-09-30**; the market-data
cutoff is the **last date meeting the coverage rules**, and the first discovery date is the **first
date meeting them**. The dates are the [G p.21] illustrative partition ("discovery through 31
December 2023, validation from 1 January 2024 through 31 March 2025, and holdout from 1 April 2025
through 30 September 2026"); the guide states "These dates are an example, not a claim that all
required data have been acquired" and the reserve is "a final 12-18 months or more as historical
holdout" — a planning target, "not a reason to shrink the holdout until a candidate passes"
([G p.21]; 55/20/25 is a planning target only).

**Lock rule:** the lock is made **against PB1's measured source-by-instrument matrix**, before any
search; the first discovery date is the first date meeting the coverage rules; if the measured panel
cannot support the partition (including the PD32 requirement that discovery supports ≥ 4
non-overlapping six-month test blocks), the controller re-locks **before any search** and records
the deviation. No symbol gets a fabricated pre-listing history [G p.21].

**Measured by C0b (2026-10-15; C0a reserved these as `C0B-MEASURED`, no value):** the SHA-256 digest
of PB1's source-by-instrument matrix restricted to the partition evidence, the market-data cutoff
date and the first discovery date are `specs/search_spec.yaml` leaves
`partition.coverage_digest` = `a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165`
(the whole-file hash of `reports/pb1/source_by_instrument.json`; evidence-projection digest
`f0fdd88519801f3b051c73f22c7c13477461145a2c54fe6201c4fb4ae66e1d45`),
`partition.market_data_cutoff` = `2026-09-30` (the last date meeting the coverage rules and the
PD30 target date) and `partition.first_discovery_date` = `2020-01-01`. The measured panel is 81
contiguous months (2020-01 … 2026-09) over all three required feeds, and the discovery region
2020-01-01..2023-12-31 supports 8 non-overlapping six-month blocks (PD32's floor of 4). Evidence:
`reports/gate_c/c0b/partition_lock.json`.

## (b) Information-access rules (extends `docs/future_info_access_policy.md` §5–§7) [G p.21, 26]

**The four regions.** *Discovery* (the proposed and analysis region), *validation* (one frozen
shortlist under a frozen rule), *holdout* (the sealed region), and the *prospective region* (future
observations after the final freeze; defined, never populated in 0C) [G p.21].

**The three roles** [G p.26]: the **proposer** sees discovery-only summaries, economic rationales
and permitted primitive definitions — "It receives no validation ranking or holdout metrics"
[G p.21]; it may see holdout **status** in the registry but never holdout **performance** [G p.26].
The **evaluator** reads declared data (region-named reads only; PD51). The **final reviewer** may
inspect sealed results only after freeze [G p.26].

**The sealed boundary** (PD51): the sealed region is the holdout-period **rows** of every real store
(raw archives, normalized tables, derived daily bars, feature caches, report outputs) **plus** the
sealed-results store, which lives **outside the repository working tree**. Every data access names
a region and **fails closed** on any out-of-region read; proposer-context objects are typed with a
redaction rule so no validation/holdout field can reach them; a repo-wide static test asserts no
module outside `holdout/` references the sealed-results root. All family statistics are
discovery-region only.

**One-time receipt** [G p.21, 26]: exposing a sealed artefact writes exactly one append-only
access receipt (roles, timestamps, manifest hash, artefact hashes) **before** any read is returned;
the historical holdout has exactly one use (`historical_holdout_uses: 1` [G p.35]); in 0C the real
holdout is never read (`region_scoping.real_holdout_uses_in_0c = 0`) — the seal path is exercised
on synthetic holdouts [G p.24].

**Access-control obligations** [G p.21]: negative tests must show that **search queries, report
generators and caches** cannot fetch sealed returns; the cached-plots/notebooks/screenshots threat
list [G p.26] is part of the C1 acceptance suite (§(h)). The validation-reuse rule [G p.21]: if a
validation region is used to redesign the search, that region becomes **development data** and the
expanded selection history must be recorded.

## (c) Purging, embargo, label horizons and the walk-forward primary [G p.21, 22]

**Label horizons and purging** (PD31). Every label has an information interval from forecast time
to outcome end; training labels overlapping an evaluation interval are removed. Purge = the trial's
label/holding horizon (daily-bar pilot: **1 trading day**) **plus every feature dependency** the
compiled graph reports into a test interval — "Audit feature dependencies, not only labels"
[G p.21]. Trailing warm-up before a test block is legitimate; fitting transformations on the test
sample is not [G p.21].

**Embargo** (PD31): `max(1 day, ceil(1% × test-block days))` at **both** edges of every test block;
the fixed 1% is "a starting heuristic, not a universal leakage proof" [G p.21]; the 1-day floor
keeps a short block from having zero embargo.

**Walk-forward primary** (PD32, [G p.22]): within discovery, expanding training windows with **at
least four non-overlapping six-month test blocks**; scalers, risk estimates and any learned
parameters fit **only** on each training window ([G p.22]); "If there are too few independent
trading opportunities, reduce the claim rather than manufacturing ten highly overlapping folds"
[G p.22]. The partition check fails if discovery cannot support ≥ 4 blocks. CPCV (PD35: 6 groups ×
2 test groups → 15 splits, five paths; group membership, removed rows, embargo lengths and training
transformations stored per split; median/dispersion/worst reported; the arrangement is never
optimized) and PBO (PD34: the complete preregistered family matrix, 8 blocks = 70 half-splits,
expanded to 16 = 12,870 only when every block spans ≥ 90 calendar days, ranked by the frozen
selection metric, ties deterministic and counted at the median conservatively, `PBO unavailable`
never 0, the 0.20 warning reported as a diagnostic) are **separately tested C4 components**, not
acceptance gates [G p.22].

## (d) The declared family-wise primary test and the frozen family [G p.23]

One declared primary (PD33): **daily net excess** of the candidate versus the **0B equal-weight
venue benchmark with lagged membership** (0B PD18, membership of the preceding 00:00 UTC decision);
**one-sided α = 0.05**; p-values by **dependence-aware, null-centered block resampling** [G p.23];
**Holm** correction within the frozen family [G p.23]. The original's t > 2 convention is reported
as context only. The rule is frozen before search; **all gate outcomes are reported**, never a
switch among tests or scenarios [G p.23]. No real validation data is consumed in 0C; the primary
test runs inside campaigns on generated worlds.

**The frozen family (protocol definition).** The family is the registered set of the campaign's
**unique evaluated candidates that reach the primary test under the frozen procedure**; its size
`m` is fixed by the procedure and recorded **before** the correction is applied (candidates that
never reach the test are rejected earlier by structure, not by a test outcome). Holm is applied
over the `m` one-sided p-values of that set. Under a complete-null campaign the family is usually
large and the campaign's `frozen_for_validation` set is usually empty — that emptiness is the
result being certified, and it is never presumed. This reading is carried by the spec row
`primary_test.family_definition_0c` and recorded in `specs/c0_design.md` (ambiguity 8, C0a-11).

## (e) The frozen decision function — complete enough that promotion is computable from the registry alone

The function below is the **only** path to promotion. It is deterministic given the registry state
(the stored trial specifications, statuses, evaluation results and the frozen spec); the C6 runner
exercises the same dedup, screening, selection, split and inference code as the real search — the
proposer is the only swappable component [G p.22, 24, 25].

| # | Stage | Input (registry state) | Rule (frozen) | Outcome |
|---|---|---|---|---|
| 0 | Admission | attempt row (`attempt_id`, proposal digest); canonical hash; compiled object | every proposal gets an `attempt_id` before compilation [G p.26]; a distinct executable specification gets a `trial_id` + canonical hash; exact duplicates reuse the cached evaluation but remain attempts [G p.26]; the scheduler refuses beyond `unique_evaluations_max = 1000` [G p.28, 35] | `queued` → `running` → `completed`/`failed`; unique-evaluation count incremented |
| 1 | Feasibility screen [G p.29] | completed candidate's diagnostics | reject candidates with insufficient valid history, impossible orders, unidentified return sources, unresolved terminal positions, excessive concentration, or reliance on an unavailable input; missing/invalid scores follow PD44 (skip the instrument with a reason code; division by zero is invalid output, never ranked) [G p.27, 29] | reject with a reason code, or continue |
| 2 | Cost screen [G p.29] | candidate's net series at 1x | test net performance at base (1x) **and doubled (2x) execution costs**; a candidate depending on favorable funding or one crisis day needs its specific explanation, not a generic Sharpe threshold; all scenarios are reported (PD42), never selected among [G p.16, 23, 29] | reject, or continue |
| 3 | Neighborhood screen ([G p.29]; PD52) | the declared neighborhood grid | perturbations are declared **before** evaluation: ±1 window-grid step on each declared window, ±1 step on each declared parameter, plus one universe variant; ≤ 8 variants per candidate, ≤ 200 evaluations per campaign; identical construction in null campaigns and Phase 1; the suggested screen: **the neighborhood median retains at least half the selected variant's positive net mean under identical risk normalization** [G p.29] | reject, or continue |
| 4 | Primary test (§(d)) | candidate's daily net excess vs the baseline | one-sided α = 0.05; Holm within the frozen family; family size `m` recorded before correction | p-value + adjusted p-value stored |
| 5 | Freeze rule | stages 1–4 outcomes | a candidate whose Holm-adjusted one-sided p-value ≤ 0.05 and which passed stages 1–3 transitions to `frozen_for_validation` [G p.26 state machine]; the freeze is by **frozen decision function outcome**, not by rank of raw performance | state `frozen_for_validation` |
| 6 | Promotion event (PD49) | campaign's candidate states | `R_b` = the number of the campaign's candidates whose frozen decision function outcome is `frozen_for_validation`; `I_b = 1[R_b > 0]` [G p.25] | campaign error event `I_b` |
| 7 | Shortlist cap [G p.28] | campaign's frozen families | at most **3 strategy families or one predetermined ensemble**; if more qualify, rank by the frozen selection metric with the lexicographic canonical trial-id tie-break, freeze the top 3, record the held families with reason `shortlist_cap_held` (kept in the registry, counted, never deleted) — *proposed default — frozen by controller, user review pending (C0a)* | shortlist record |

**Not promotion.** `final_decision` is Phase-1-only and is never counted in 0C (PD49); a candidate
that failed before evaluation contributes to attempt counts and carries no return vector [G p.26];
candidate-level pass rates at each gate are reported separately from the campaign-level error
[G p.25]; the mixed-world FDR is `V/max(R,1)` with known truth, and power is measured separately
[G p.25].

**Bound (Gate C C2 evidence).** The certification bound is the exact one-sided 95% binomial
(Clopper–Pearson) upper bound on the campaign false-promotion probability, computed **per design**,
required ≤ 5% ([G p.25, 35]; `0.05`; PD38). Reference arithmetic (the plan's verified probe; [G p.25]
states 1 − 0.05^(1/100) ≈ 2.95%): 0 failures in 100 campaigns → 2.9513%; **1 failure in 100 →
4.6560% (passes ≤ 5%)**; 2 failures in 100 → 6.1619% (fails). "If a failure occurs, calculate the
bound rather than treating the whole exercise as automatically passed or failed by intuition"
[G p.25]; any observed failure additionally triggers the on-failure path — freeze real search,
diagnose the **earliest incorrect gate**, repair, recertify with untouched seeds [G p.25] — never
an automatic pass or fail.

### Worked promotion example (a reader can compute it from this protocol alone)

*Hypothetical registry state* (illustrative data; the arithmetic is exact):

| Field | Campaign `CAMP-EX-A` (world `zero_edge`, a principal null design) | Campaign `CAMP-EX-B` (world `broken_link`) |
|---|---|---|
| attempts logged | 23 (20 hypotheses + 3 retries, every attempt kept) | 20 |
| unique evaluations used | 96 ≤ 1000 | 88 ≤ 1000 |
| completed evaluations | 6 | 6 |
| feasibility screen | 6 pass | 3 rejected (unidentified return source), 3 pass |
| cost screen (1x and 2x) | 6 pass | 3 pass |
| neighborhood screen | 5 rejected (median criterion fails); 1 passes | 3 rejected |
| reached primary test | 1 (`m = 1`) | 0 |
| primary-test inputs | daily net excess vs the lagged venue benchmark; one-sided p = 0.031; family size `m = 1` recorded before correction | — |
| Holm-adjusted p | 0.031 ≤ 0.05 → **stage 5 freezes** | — |
| `frozen_for_validation` | 1 → **`R_b = 1` → `I_b = 1`** | 0 → **`R_b = 0` → `I_b = 0`** |

*Reading:* in `CAMP-EX-A` the promoted candidate is a **false promotion** (a complete-null world):
it is copied to the campaign record as one false promotion for the `zero_edge` design, and the
campaign error event fires. Had this been the zeroth of 100 certification campaigns for that design
with no other failures, the computed bound is 2.9513%; as 1 failure in 100 it is **4.6560%**, still
≤ 5% — the design passes the bound but the on-failure diagnosis path still runs (§(e)). In
`CAMP-EX-B` nothing reached the primary test, so `m`, the shortlist and `R_b` are all 0 — the record
must still publish that the number of campaigns **that reached the primary test** is 0, never hide
it. In both cases `final_decision` is absent (Phase-1-only). The registry fields this computation
consumes are exactly: campaign id and world; per attempt: attempt id, proposal digest, canonical
hash, status; per evaluated candidate: the stored daily net-excess series and its primary-test
p-value; the recorded family size `m`; the seed manifest reference.

## (f) Frozen cost stress and missing-data rules [G p.16, 23, 27]

**Cost stress (PD42):** the decision function uses the **1x** 0B declared scenario (taker 10 bp per
side = 5 + 2 + 3, no maker rebate, funding separate — carried unchanged from 0B PD10); the net
series at **2x and 3x** are computed for every evaluated trial, the primary test is repeated at
2x/3x as sensitivity, all outcomes are reported, and there is **no scenario switching**
[G p.16, 23]. OHLC bars do not identify true spread or stressed depth; scenarios remain declared
scenarios [G p.18, 35].

**Missing data (PD44, [G p.27]):** a missing or invalid score excludes the instrument from that
decision's cross-section (skip, not universe exclusion) with a reason code from
`pre_listing, no_trade, outage, late_publication, schema_error, terminated, unknown` [G p.7];
division by zero yields invalid output, never infinity promoted into an extreme rank; a missing
value is never promoted into a rank; missing is never zero [G p.7, 27]. Undefined statistics are an
error: zero variance, too few observations, unstable moments or an invalid denominator raise — "A
missing result must not become a passing probability" [G p.23].

**MERNE, measured by C0b (2026-10-15; PD46; [G p.25]):** the daily cost drag of the frozen 0B
cross-sectional momentum baseline at the **1x** scenario, restricted to the locked discovery region
2020-01-01..2023-12-31 (1461 calendar days, 1371 covered decision days), read from the frozen PB5
report `reports/pb5/baselines.json` (SHA-256
`2b12b896d61fe794e63d4d5d4df87a1e0db3e5af7d045ab123ea2ba9d64c9df5`, frozen with
`reports/pb5/baseline_freeze.json`, SHA-256
`47742c946830825be51a577f1b7edf02e7194ce1db54a03e6ad407feb406cee7`) is
`merne.measured_daily_cost_drag = 28588998051557201893224980295145112346904678601676784471707180660864753338501871551742112611525822527/75951715099784972047723289047360730105939598018206024188724243429635333117610791395840000000000000000000`
(≈ 0.000376410170777541) and the MERNE value the power grid multiplies is **2×** = 
`28588998051557201893224980295145112346904678601676784471707180660864753338501871551742112611525822527/37975857549892486023861644523680365052969799009103012094362121714817666558805395697920000000000000000000`
(≈ 0.000752820341555082); the `≈` renderings are 18-significant-digit readings, never the source.
4969 of the contributing items were published by PB5 as 15-significant-digit renderings
(`decimal_is_exact = false`) and are used as published: the drag's precision provenance is recorded
per series in `reports/gate_c/c0b/merne.json` and stated in the frozen leaf's own `note`.

## (g) The [G p.35] configuration fields and their fill status

The `search` and `certification` blocks of the [G p.35] starter manifest are transcribed **verbatim**
in `specs/search_spec.yaml` (`hypotheses_max: 20`, `unique_evaluations_max: 1000`,
`expression_depth_max: 4`, `tunable_parameters_max: 2`,
`validation_feedback_to_proposer: forbidden`, `historical_holdout_uses: 1`,
`fresh_null_campaigns_per_design: 100`, `campaign_error_upper_95_max: 0.05`,
`final_bootstrap_repetitions: 10000`, `real_search_budget_must_match_null: true`) and asserted by
`tests/unit/search/test_search_spec.py`; the one-time diff against the PDF text is recorded in
`specs/c0_design.md` section 8.

Quoted from [G p.35]: "Dataset dates, exact fee schedules and an eligible sample cannot be resolved
from a manifest alone. Fill those fields from the acquisition audit before preregistration. Also freeze
label horizons, purging/embargo logic, benchmark choice, cost stress, missing-data rules and the
final decision function" [G p.35]. Fill status:

| [G p.35] field | Where it lives | Status |
|---|---|---|
| Dataset dates | `partition.*` | locked by C0b: cutoff `2026-09-30`, first discovery date `2020-01-01`, coverage digest `a961e63b…` (PD30; `reports/gate_c/c0b/partition_lock.json`) |
| Exact fee schedules | `costs.declared_cost_scenario_label` | declared 0B scenario carried; an archived schedule supersedes by a new version (0B PD10) |
| Eligible sample | 0B PB2 eligibility ledger | produced by 0B (PB2); consumed unchanged [G p.14, 35] |
| Label horizons | `purge_embargo.pilot_label_horizon_days` | frozen (PD31) |
| Purging/embargo logic | `purge_embargo.*` | frozen (PD31) |
| Benchmark choice | `primary_test.baseline` | frozen (PD33; 0B PD18) |
| Cost stress | `costs.*` | frozen (PD42) |
| Missing-data rules | `missing_score.*`, `missing_data.*` | frozen (PD44; [G p.7]) |
| Final decision function | this document, (e) | frozen by this protocol (stage table) |
| MERNE | `merne.*` | measured by C0b from the frozen PB5 report (discovery region only): the two exact fractions in (f) (`reports/gate_c/c0b/merne.json`) |

## (h) Region-scoping design and the sealed-boundary threat list [G p.7, 21, 26]

1. **Row-level seal** (PD51): the sealed region is the **holdout-period rows** of every real store —
   raw archives, normalized tables, derived daily bars, feature caches, report outputs — plus the
   sealed-results store outside the repository working tree. `holdout/seal.py` implements
   region-named reads that **fail closed** out-of-region; a `discovery`-region read of a
   post-discovery date fails for every store (one negative test per store).
2. **Typed redaction:** proposer-context objects cannot carry a validation/holdout field (typed
   test); the registry may print holdout **status**, never holdout performance, to a proposer
   context [G p.26].
3. **Receipt:** one append-only `holdout_access` event plus a receipt (manifest hash, roles,
   timestamps, artefact hashes — recorded, not cryptographically signed) written **before** any
   sealed read is returned; a second access without a new freeze raises [G p.21, 26].
4. **Static guard:** a repo-wide AST/static test asserts no module outside `holdout/` references the
   sealed-results root.
5. **Threat list** [G p.26]: hidden screenshots, notebooks, cached plots and ad-hoc queries leak as
   readily as a database query — reports, plots and caches are data under the same rules
   (`docs/future_info_access_policy.md` §6); a cached artefact embedding post-d cut-off information
   is subject to the region rule of its inputs, and a stale cache fails visibly [G p.7].
6. **0C scope:** every access-control path above is implemented and tested in 0C (C1 acceptance) on
   **synthetic** holdouts; the real sealed holdout is never read (plan section 11).

## 9. The [G p.28] process contract (so the skeleton is Phase-1-ready)

**Proposer interface.** *Request:* discovery-only summaries (missingness, exposure, costs, the fixed
scorecard, rejection reasons) plus the campaign's **recorded feedback payload**; feedback frequency
and content are part of the search algorithm and must match the null campaigns [G p.28]. *Response:*
proposals carrying the [G p.28] **hypothesis card** — what is predicted, over what horizon, why the
effect might exist, why it survives costs, which population, what would refute it, and which known
factor could explain it. In 0C the card's Phase-1 LLM fields are **nullable-with-reason** (missing
is never zero; `prompt_hash` is `null` with reason `no_llm_in_0c`) so Phase 1 fills them without a
schema change (plan C0; ambiguity 9). The scripted 0C proposer implements this interface; the LLM
proposer is Phase 1 [G p.28].

**Scripted critic** behind the same interface Phase 1's LLM critic will use; deterministic checks:
**mechanism coherence**, **already represented**, **dependent on unavailable inputs** [G p.28],
and **falsifiability** (a proposal must state what would refute it) [G p.28].

**Budget** [G p.28, 35]: **20 hypothesis proposals, at most 5 declared variants each, plus the
fixed neighborhood study, hard total ceiling 1,000 unique evaluations**; the scheduler refuses
further evaluations at the ceiling (PD40); rejected, duplicate and failed proposals are recorded
too. The proposer never sees validation feedback (`validation_feedback_to_proposer: forbidden`)
[G p.21, 35].

**Stopping rules** [G p.28]: stop the campaign at its fixed budget or on an infrastructure/data
defect; stop a family when all its fixed variants fail the cost/feasibility screen; reopening a
family is **a new campaign carrying its selection history**, not a fresh clean slate. A shortlist
of at most three families (or one predetermined ensemble) preserves review capacity; if none
qualifies, C6 produces the negative-result packet (mechanisms, failure causes, total cost), never
a least-bad replacement [G p.28, 31].

**PD52 neighborhood study** ([G p.28, 29]): the neighborhood is a **declared grid frozen in this
protocol** — ±1 window-grid step on each declared window and ±1 step on each declared parameter,
plus one universe variant; ≤ 8 variants per candidate; ≤ 200 evaluations total per campaign;
**identical construction in null campaigns and Phase 1** (a campaign-budget part, not a post hoc
robustness pass); the [G p.29] screen is part of the frozen decision function (stage 3 of (e)).
Neighborhoods are chosen **before** evaluation; the grid is never expanded until a plateau appears
[G p.29].

**Validation-reuse rule** [G p.21]: if validation failures are used to redesign the search, that
validation region becomes **development data** and the expanded selection history is recorded —
equivalent selection histories cannot be "cleaned" by re-labelling.

## 10. Threshold index (every number used by this protocol)

| Number | Value | Source |
|---|---|---|
| Discovery / validation / holdout dates | 2023-12-31 / 2024-01-01..2025-03-31 / 2025-04-01..2026-09-30 | PD30; [G p.21] |
| Holdout reserve | 12-18 months or more (planning only) | [G p.21] |
| Purge horizon (daily-bar pilot) | 1 trading day + audited feature dependencies | PD31; [G p.21] |
| Embargo | max(1 day, ceil(1% × test-block days)), both edges | PD31; [G p.21] |
| Walk-forward test blocks | ≥ 4 non-overlapping six-month blocks | [G p.22] |
| CPCV | 6 groups × 2 test groups → 15 splits, 5 paths; groups ≥ 6 months | PD35; [G p.22] |
| PBO | 8 blocks (70 half-splits); 16 (12,870) only if blocks ≥ 90 days; warning 0.20 = diagnostic | PD34; [G p.22] |
| Primary test | one-sided α = 0.05; daily net excess vs the lagged 0B venue benchmark; Holm | PD33; [G p.23] |
| Cost scenarios | decision at 1x; reported/tested at 1x/2x/3x | PD42; [G p.16, 23] |
| Campaign budget | 20 hypotheses × ≤ 5 variants + neighborhood; ≤ 1,000 unique evaluations | [G p.28, 35] |
| Neighborhood | ±1 grid step; ≤ 8 variants/candidate; ≤ 200 evaluations/campaign; median retains ≥ half | PD52; [G p.29] |
| Shortlist | ≤ 3 families or one predetermined ensemble; ordering rule | [G p.28]; C0a default |
| Certification | 100 campaigns per principal design (4 designs; pooled 400 reported only); bound ≤ 5% per design | [G p.25, 35]; PD38 |
| Calibration | 20 campaigns per design, never counted, seeds never reused | PD39 |
| Bound reference arithmetic | 0/100 → 2.9513%; 1/100 → 4.6560%; 2/100 → 6.1619% | [G p.25] (≈2.95%); plan probe |
| Bootstrap | 7/14/30 days; 1,000 diagnostic / 10,000 finalist; MC SE printed | PD37; [G p.20, 35] |
| Power | grid {0, 0.5×, 1×, 2×, 4×} × MERNE over 1- and 5-day horizons; 100 runs/cell; pass ≥ 0.80 point and ≥ 0.65 CI lower bound at 1× MERNE | PD46, PD50; [G p.25] |
| MERNE | 2 × the measured discovery-region 1x cost drag of the frozen 0B xsmom baseline = the exact fraction in §(f) (≈ 0.000752820341555082) | PD46; measured by C0b (`reports/gate_c/c0b/merne.json`) |
| Holdout uses | historical_holdout_uses = 1; real holdout uses in 0C = 0 | [G p.35, 24] |

## 11. C0a/C0b status

C0a delivered this protocol, the charter, the DRAFT spec and the register reservations. **C0b**
(after PB1/PB5; completed 2026-10-15) measured and filled the two `C0B-MEASURED` blocks — the
partition-lock coverage evidence and MERNE — pinned the certification-manifest identity, and flipped
the spec's status to `FROZEN_v1` in one recorded act: `specs/search_spec.yaml` (canonical hash
`93b9348c33d730a332240d8e01bc9d8bbae20069cfba46c3cc028660b939272a`), evidence in
`reports/gate_c/c0b/`. The freeze is one-way [G p.9]: later changes are a new version with a written
reason. The campaign gate remains mechanical (`require_frozen`, `require_locked_partition`, the
pinned manifest identity), and the generator parameters remain C5's to fill — no number in this
protocol is a placeholder any more.
