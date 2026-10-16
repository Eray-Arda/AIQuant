# C6 design — the campaign runner, calibration/certification/power and the Gate C record

Authority: `docs/plan_phase0c.md` §6.0 rows **S19–S22, S27–S30, S33**, §6 C6 (every bullet), §7–§8,
§9 (sequencing and the [G p.32] compute guidance); `docs/search_protocol.md` (the frozen decision
function and the [G p.28] process contract this work package executes); `specs/search_spec.yaml`
(`DRAFT_v1`); the C1 registry/budget/seal APIs, the C2 compiler, the C3 evaluator, the C4
statistics and the C5 worlds — all merged. [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_
Implementation_Guide.pdf`; page numbers are PDF pages. Where this document fixes a name, it fixes it
here because the plan says "each WP fixes exact names in `specs/c*_design.md`".

## 1. Scope

One work package: run a **whole campaign** (propose → dedup → compile → evaluate → screen → freeze →
primary test → record) at the [G p.28] pilot budget, enforce that budget through C1's ledger, run
**20 calibration campaigns per design → freeze → 100 certification campaigns per design on the
frozen fresh-seed manifest → the power cells**, compute the [G p.25] one-sided 95 % binomial bound
**per design** (pooled reported only), publish runtime/cost with the [G p.33] extrapolation
discipline, and build the **Gate C record** under `reports/gate_c/` conforming to the C0a schema.

Not in scope: the LLM proposer (Phase 1), any real discovery performance ([G p.32]), the sealed
real holdout (never read in 0C, PD51), and any change to the frozen C0 documents other than the
written-reason schema revisions of §7 (C6-A5, C6-A8).

## 2. [G] pages this work package discharges (read before coding)

| Page | What it fixes here |
|---|---|
| **25** | the campaign error event `R_b`/`I_b`; candidate-level pass rates kept separate; FDP `V/max(R,1)` with known truth; power recorded separately; "Run 100 independent certification campaigns per principal null design"; the one-sided 95 % bound ≤ 5 % and "calculate the bound"; "Separate calibration seeds from certification seeds"; "Record model randomness, data-generator parameters and prompts as part of each campaign"; the power curve and "at least 80 % recovery at the preregistered relevant effect, with a confidence interval"; "scale only within tested limits"; "publish runtime and cost alongside error/power estimates" |
| **26** | the promotion state `frozen_for_validation`; "Exact duplicates can reuse a cached evaluation, but every attempt remains in the log"; the counts published separately |
| **28** | the pilot budget (20 hypotheses × ≤ 5 declared variants, 1,000-evaluation ceiling, the scheduler refusing); the feedback rule; the critic's checks; the stopping rules; the shortlist cap of three families |
| **24** | the worlds the campaigns run on and the trajectory/bias table behind the promoter |
| **29** | the reject list (feasibility screen) and the neighborhood screen |
| **34** | the C1/C2 gate rows with their decision-if-missing texts; the narrow-form exception fields and "first-page summary"; who signs what |
| **32** | the measurement list (evaluation seconds, memory peak, failed-job rate, model cost per campaign) and "cap concurrent workers" |
| **33** | Days 9–10: the runtime estimate before committing a search budget |
| **36** | the enduring rule the record carries verbatim |

## 3. Module layout (exact names fixed here)

| Module | Owns |
|---|---|
| `src/aiquant/campaigns/errors.py` | `CampaignError` + the refusal codes (`CampaignRefusal`) |
| `src/aiquant/campaigns/interfaces.py` | the **shared types and protocols**: `Variant`, `Proposal`, `HypothesisCard`, `Proposer` (Protocol), `Critic` (Protocol), `CritiqueOutcome`. No implementation of either role |
| `src/aiquant/campaigns/proposer.py` | the scripted PD40 proposer (`scripted-pd40-v1`) — the **only swappable component** |
| `src/aiquant/campaigns/critic.py` | the scripted [G p.28] critic (mechanism coherence, already represented, dependent on unavailable inputs, falsifiability) |
| `src/aiquant/campaigns/budget.py` | the two budget authorities the pipeline runs under: C1's `BudgetLedger` adapter and the pure counter (both read the ceiling from the spec) |
| `src/aiquant/campaigns/seeds.py` | `SeedBlock`, `SeedManifest` (canonical JSON + SHA-256), the disjointness identity, the reuse invalidation, the declared draw procedure read from the spec |
| `src/aiquant/campaigns/baseline.py` | the declared in-world venue-baseline series the primary test's daily net excess is taken against (reading C6-R8) |
| `src/aiquant/campaigns/screen.py` | the [G p.29] feasibility screen, the cost screen (1x decision, 2x/3x reported), the PD52 neighborhood slots/dedup and the neighborhood screen |
| `src/aiquant/campaigns/pipeline.py` | **the campaign pipeline**: dedup → compile → evaluate → screen → freeze → primary test. Takes proposals as an argument; imports no proposer and no critic (the one-code-path contract, §5) |
| `src/aiquant/campaigns/record.py` | `CampaignRecord` (every fixture field), the aggregate, the FDR block |
| `src/aiquant/campaigns/bound.py` | the per-design/pooled Clopper–Pearson bound rendering and the per-design decision |
| `src/aiquant/campaigns/calibration.py` | the PD49 calibration margin (C6-A1) |
| `src/aiquant/campaigns/power.py` | the PD50 power cells, the Clopper–Pearson interval, the pass rule |
| `src/aiquant/campaigns/runtime.py` | the [G p.32] measurement fields and the [G p.33] extrapolation |
| `src/aiquant/campaigns/parallel.py` | the campaign-level parallelism (§8) |
| `src/aiquant/campaigns/phases.py` | `calibration_phase`, `certification_phase`, `power_phase` |
| `src/aiquant/campaigns/gate_c.py` | the Gate C record builder, the content assertions, the S1..S33 evidence map, `gate_c.md` |
| `src/aiquant/campaigns/cli.py` | `make calibrate` (`--phase calibration\|certification\|power`) and `make gate-c` |

The plan's `gates/gate_c.py` name is realised as `campaigns/gate_c.py`: the builder consumes campaign
records and the phase results, and keeping it beside them avoids `gates/` importing the campaign
package. `src/aiquant/gates/` is untouched.

## 4. Data contracts

Every quantity carries its unit in its name (`ret_decimal`, `ts_utc`, `seconds_per_evaluation`).
An integer count is an `int`; an exact ratio is a `Fraction`; a computed irrational (a bound, an
interval end) is a `Decimal` **and** its rendered quoted-decimal string; a measured value that does
not exist is `None` + a reason, never 0.

* **`SeedManifest`** — `{manifest_id, schema_version, frozen_at, designs, campaigns_per_design,
  calibration_campaigns_per_design, blocks, construction}` where `blocks` maps
  `calibration|certification → design → tuple[int, ...]`. Its **frozen identity** (the same
  `manifest_id`, `frozen_at` and `sha256()`) is the spec's pin, read and enforced as C6-R13
  describes. `canonical_json()` is
  `json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=False)` — the fixture's exact
  procedure, whose SHA-256 and byte length are pinned in `tests/fixtures/hand/c6/01_*.yaml`
  (`small_hand_built_manifest`). Invariants: the two blocks are disjoint per design and across
  designs (PD39); `union_size = |cal| + |cert|`; a shared seed raises `SEED_REUSED_ACROSS_BLOCKS`
  with scope *the whole certification*.
* **`Proposal`** — `{attempt_id, family, variant_name, source (DSL text), declared_windows,
  declared_parameters, hypothesis_card}`. The card's Phase-1 LLM fields are `None` + reason
  `no_llm_in_0c` ([G p.28], plan ambiguity 9); the scripted proposer has **no RNG** (no explicit
  seed is invented — the seeded-API rule is satisfied by having no draw at all), and the record
  carries `proposer_seed = None` + reason `deterministic_scripted_proposer_no_rng`.
* **`CampaignRecord`** — one field per row of `00_campaign_record.yaml`
  `record_field_list.rows`, plus the stage counts, the candidate-level pass rates, the promotion
  event and the budget block. Rates over an empty denominator are `None` + a reason
  (`no_candidate_reached_the_stage`); a rate over a non-empty denominator is computed exactly
  (`Fraction` → `"a/b"`).
* **`PhaseResult`** — `{phase, records, per_design, pooled, counts, runtime}`; deterministic given
  (spec, seed manifest, worlds, config).
* **Gate C record** — exactly the 21 required top-level properties of
  `reports/gate_c/record_schema.json` (validated by `aiquant.gates.jsonschema_lite`), plus the
  human `gate_c.md` and `evidence/S<n>.json`.

## 5. The frozen decision function, implemented (and the one-code-path invariant)

`docs/search_protocol.md` §(e)'s stage table maps to code one-to-one:

| Stage | Code |
|---|---|
| 0 admission + dedup | `pipeline.py`: every proposal gets an attempt id ([G p.26]); the canonical hash decides duplicate reuse; `BudgetLedger.authorize` enforces the ceiling ([G p.28]) |
| 1 feasibility | `screen.feasibility_screen` (the [G p.29] reject list; PD44 missing-score rule) |
| 2 cost | `screen.cost_screen` (1x decides; 2x/3x computed and reported, PD42) |
| 3 neighborhood | `screen.neighborhood_slots` (PD52 grid; slots counted, evaluations deduped — C6-R4) + `screen.neighborhood_screen` ([G p.29] median rule) |
| 4 primary test | `baseline.venue_series` → `aiquant.search.stats.primary_test` (null-centered, dependence-aware block resampling; Holm; family size `m` recorded **before** the correction) |
| 5 freeze rule | `pipeline.py`: adjusted p ≤ α and stages 1–3 passed → `frozen_for_validation` |
| 6 promotion event | `record.py`: `R_b` = the count, `I_b = 1[R_b > 0]` (PD49) |
| 7 shortlist cap | `pipeline.py`: ≤ 3 families, held families recorded with reason `shortlist_cap_held` ([G p.28]) |

**The one-code-path invariant** ([G p.22, 24, 25]; plan §1 rule 5): `pipeline.py` implements stages
0–7 as one function that takes the proposals as an argument, and its AST imports
`aiquant.campaigns.{baseline,bound,interfaces,record,screen,seeds}` + the C1–C4 packages only —
**no** `campaigns.proposer`, **no** `campaigns.critic`. `runner.run_campaign` is propose (swappable)
+ `pipeline.execute_campaign(...)`. The AST test (plan C6 acceptance) asserts both halves: the
pipeline's import set, and that the only module importing the scripted proposer is the runner, the
phase driver, the CLI and the tests.

## 6. Refusal boundaries (the runner refuses to start)

| Code | Condition | Authority |
|---|---|---|
| `SPEC_NOT_FROZEN` | `metadata.status != FROZEN_v1` (`aiquant.search.spec.require_frozen`) | plan C6; [G p.3, 25] |
| `DRAW_PROCEDURE_MISSING` | `seeds.certification_draw_procedure` absent or unresolved in the spec (C6-A3: the exact draw procedure is a FROZEN_v1 spec leaf, filled by C0b; until then the real run refuses and only fixture worlds run) | C6-A3 |
| `PARTITION_NOT_LOCKED` | `partition.market_data_cutoff` / `first_discovery_date` / `coverage_digest` unresolved (C0B-MEASURED) | PD30; [G p.21] |
| `MERNE_NOT_FROZEN` | `merne.merne_value` / `measured_daily_cost_drag` unresolved **for the power phase** | PD46; C0b |
| `SEED_MANIFEST_MISSING` / `SEED_MANIFEST_MISMATCH` | no frozen manifest, or the campaign's declared seed is not in the frozen block it claims; also: the drawn manifest differs from the spec's frozen identity (C6-R13) | plan C6 |
| `SEED_REUSED_ACROSS_BLOCKS` | any seed appears in both blocks | PD39 |
| `BUDGET_CEILING_REACHED` | C1's `BudgetLedger.authorize` refuses evaluation 1,001 | [G p.28, 35] |
| `BASELINE_MISSING` | the primary test is reached and no declared baseline series exists for the world | reading C6-R8 |
| `CAMPAIGN_COUNT_MISMATCH` | a phase is asked for a campaign count that is not the spec's | PD41 |
| `MANIFEST_NOT_FROZEN` | the spec carries no frozen certification-manifest identity (`seeds.certification_manifest_{id,frozen_at,sha256}`, C0b fills it at `FROZEN_v1`); the C6-A3 pattern | plan C6; PD39; C6-R13 |
| `DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET` | a phase is asked for a design that is not a principal null design, or the runner is asked to campaign on the scenario-only friction world | PD38; [G p.24, 25]; C6-R14 |
| `WORLD_NOT_COHERENT` / `WORLD_VARIANT_NOT_ENUMERATED` / `SHUFFLE_DETECTION_FAILED` | the pre-campaign gate of C5 §5.3 refuses the campaign's world while its site is built: the four gates fail, the realization is not a member of the enumerated draw family, or a single-row alternative passed the gates | C5 §5.3; [G p.24] |

The four [G p.34] exceptions open in 0A (E1–E5) are **not** refusals; they appear on the Gate C
record's first page and appendix (C6-A7, §9).

## 7. Ratifications implemented (and two written readings)

* **C6-A1 (PD49 margin)** — `calibration.calibration_margin`: the acceptance is **zero promotions on
  the 20 calibration campaigns per design** (process integrity) and the **margin is the certified
  bound's headroom evaluated at the design's declared certification size (100)**: `bound(0 of 100) ≤
  0.05`, `margin = 0.05 − bound = 0.0204869503929601` (2.0487 pp). The n = 20 (13.9108 %) and
  n = 80 (3.6754 %) bounds are recorded **for the record** and labelled informational: the
  calibration block does not carry the bound test (an n = 20 bound cannot demonstrate 5 %).
* **C6-A2 (PD50)** — `power.power_cell`: the criterion is the **point estimate ≥ 0.80** at 1× MERNE
  per cell; the Clopper–Pearson interval is reported and its floor (0.65) is recorded as **context,
  not the test**; at 100 runs LB(80) = 0.7227997503290864 > 0.65, so the floor cannot bind. The
  power object in `gate_c.json` keeps the C0a shape; the floor context is published in
  `evidence/S21.json` and `gate_c.md`.
* **C6-A3 (seed draw)** — the draw procedure is a spec leaf read at run time (`seeds.certification_
  draw_procedure`), recorded in the manifest; the block **construction** used when it is present is
  `SEED_BLOCK_CONSTRUCTION` (disjoint arithmetic progressions separated by 100000 — the fixture's
  checkable shape), named in the manifest so a reader can reproduce every range. The fixture's
  manifest-shape tests bind meanwhile.
* **C6-A5 (sign-off schema)** — **schema revision, written reason** (below).
* **C6-A6** — `partition_lock`'s `C0B-MEASURED` state is fine: the record is written after C0b, and
  the builder refuses (via `PARTITION_NOT_LOCKED`) rather than writing a placeholder.
* **C6-A7** — every open exception, 0A's E1–E5 included, is carried in `exceptions[]` (narrow form,
  `on_page_one: true`) **and** rendered in `gate_c.md`'s first-page summary and appendix. The
  builder reads `docs/exceptions.md` and refuses to *silently* drop an open exception.
* **C6-A8 (certified-budget realized minimum)** — **schema revision, written reason** (below).
* **C6-R2 (mixed-truth FDR)** — the mixed world's FDP uses a **declared per-candidate truth vector**
  (the c5 planted-edge world declares a plant, not a truth vector — recorded); `record.fdp_fdr`
  implements both the complete-null case and the declared mixed-truth example of the fixture with
  the [G p.25] estimator (average of per-campaign `V/max(R,1)`), the pooled ratio reported beside it
  as information that **differs** from the estimator.
* **C6-R3 (failed-job rate)** — `failed_job_rate = failed evaluations / attempted evaluations`,
  attempted counting every distinct specification the scheduler ran (neighborhood evaluations
  included).
* **C6-R4 (PD52 counting)** — the ≤ 8 variants/candidate cap is over declared **variant slots**; the
  evaluations actually run are deduplicated by canonical hash (the fixture's 7 slots → 6 distinct).
* **C6-R8 (new, declared input) — the in-world venue baseline.** [G p.23] requires daily net excess
  against a prespecified baseline; the 0B PD18 equal-weight venue benchmark with lagged membership
  is re-derived inside each real world by the PB5 baseline code, which the C5 worlds do not carry
  for the synthetic case. The C6 pipeline therefore takes the baseline as a **declared input**
  (`baseline.venue_series`, the equal-weight return of the eligible set under the **lagged**
  membership of the preceding decision, no cost) and refuses with `BASELINE_MISSING` when a world
  carries no membership ledger. Recorded for ratification: the real (Phase 1) campaigns must take
  the frozen benchmark artefact instead.
* **C6-R9 (new, declared input) — the power run's variation source.** The C5 planted-edge world is
  deterministic given its declared parameters (no noise draw), so a power "run" varies through the
  frozen seed block: the run's seed selects which declared variant of the campaign's family the
  campaign proposes first (`variant_index = seed mod |variants|`, a declared deterministic mapping),
  and the world's plant scale is the cell's (multiplier × MERNE, horizon). The recovery counts are
  therefore variation over the declared variant set, not Monte-Carlo noise over plant realisations;
  recorded for ratification (Phase 1 inherits the PD45 generator randomness). The C5 tape is also
  **horizon-independent**: `planted_edge_world(plant_horizon_days=h)` stores the horizon without
  rescaling the price path, so a fixture-scale 5-day cell charges the same 1-day drag as the 1-day
  cell and the fixture's `(2Am − 1/h)·c` amortisation is not reproducible at fixture scale. Both
  facts are recorded per campaign (`baseline.note`, the world manifest) rather than papered over.
* **C6-R10 (new, declared reading) — where a pre-evaluation rejection sits in the stage arithmetic.**
  A compiled candidate whose dependency graph names a field the C3 decision panel does not carry
  (`close`, `eligible`, `quote_volume` only) is rejected **by the feasibility screen** with
  `reliance_on_an_unavailable_input` *before* it is evaluated ([G p.29]'s own reject-list item; no
  budget slot consumed). It therefore enters stage 2's denominator while a candidate that failed to
  produce a return vector does not (the fixture's own rule: "a candidate with no return vector
  cannot be screened"). The invariant `reaching − rejected = passed = next stage's reaching` holds
  on every campaign, and a test asserts it. This is why the scripted proposer's
  `past_funding_interaction` family declares an expression the 0C panel cannot evaluate: the family
  is proposed (as [G p.28] asks) and every such proposal is recorded as a rejected candidate with
  its reason, never silently dropped.
* **C6-R11 (new, declared reading) — C6 performs no registry IO inside the pipeline.** A recorded
  campaign's `campaign` row and its **evaluation authorizations** go through C1's `BudgetLedger`
  (append-only, transactionally), while the six [G p.26] record groups' attempt/result rows are
  written by C1's own API (`record_attempt`, `record_result_array`) — a caller's job, because the
  pipeline must stay fork-safe (a worker never touches the registry, §8) and free of hidden IO so
  the one-code-path test is meaningful. Recorded for ratification: the phase driver could copy the
  `CandidateOutcome` list into attempt rows without changing the pipeline.
* **A C3 defect fixed here (reported, not worked around).** `packet._daily_statistics` divided the
  mean by a zero dispersion, so a candidate whose book never forms (the four-name worlds, where
  `floor(N/5) = 0` names per leg) raised an untyped `decimal.InvalidOperation` instead of the
  module's own refusal. It now raises `EvaluationInputError` ("a zero-variance net series has no
  defined Sharpe ratio"), matching `autocorrelation_lag1` beside it; the C6 pipeline records such a
  candidate as a failed evaluation with its typed reason and carries on.

### The schema revision (C6-A5), with its written reason

`reports/gate_c/record_schema.json`'s `sign_offs` required `name` (string, minLength 1) and `date`
(YYYY-MM-DD), which the G13-4 convention (`docs/decision_log.md` D134;
`reports/gate_a/record_schema.json`'s `signature_status`/`signed_by`/`signed_on_utc` const null
form) cannot satisfy: a builder never signs, so a real Gate C record written unsigned could not
validate. **Revision**: each row carries `role`, `checklist`, `signature_status` ∈
{`CONTROLLER-SIGNOFF-REQUIRED`, `SIGNED`}, `name` and `date` present but `null` unless
`signature_status == "SIGNED"`. The lite validator
(`aiquant.gates.jsonschema_lite`) deliberately supports no `if`/`then`, so the conditional is
expressed as `"type": ["string", "null"]` on `name`/`date` **plus** the enforcement
`gate_c.validate_sign_offs` in the builder (and its test): a `SIGNED` row must carry a name and a
`YYYY-MM-DD` date, an unsigned row must carry the marker with both null. The record written by C6 is
unsigned; the controller signs later. `reports/gate_c/README.md` records the revision.

### The schema revision (C6-A8), with its written reason

`reports/gate_c/record_schema.json`'s `certified_budget.neighborhood_size` carried `minimum: 1`,
which the field's own realized semantics cannot satisfy on a null certification. **The field's
exact semantics** (fixed by the spec's `budget.certified_budget_rule` — "pilot_budget_with_the_
realized_per_campaign_unique_evaluation_count_hypothesis_family_count_and_neighborhood_size_
recorded_from_certification" — and by the `certification.real_search_budget_must_match_null` note,
"Phase 1 is capped at the certified **realized** budget (PD41)"): the value
`campaigns.cli._certified_budget` computes, i.e. **the realized per-campaign maximum of the
neighborhood stage's evaluations** (`stage.neighborhood_evaluations` over the `neighborhood_study`
stage rows) across the certification records. **The real-run outcome (2026-10-15, `FROZEN_v4`)**:
**0** — the neighborhood stage row is present on all 400 certification records with 0 evaluations,
because no candidate passed the cost screen and none reached the neighborhood stage on the four
principal null designs; `campaigns_reaching_primary_test: 0` says the same on the primary test's
own line. **Why 0 is published rather than floored or omitted**: PD41's reading is realized, and the
rule's own words make this value a *record* ("recorded_from_certification"), not a declaration; a
floored 1 would publish a budget no campaign used, and an omission would drop a [G p.35] required
field. **Revision**: the minimum becomes 0; the field's type and every other schema key are
unchanged. Checked against the same realized reading, the other two minima keep their `minimum: 1`:
`unique_evaluations_max` (realized **9** on the same run, the maximum of
`budget.unique_evaluations_used`) and `hypothesis_family_count` (realized **4**, the maximum of
`hypothesis_families.count`) are positive on every one of the 400 records, and 0 for either would
name a pilot budget of no evaluations or no hypotheses. The per-campaign code paths that could
produce a 0 without a refusal — an empty critic-accepted proposal list (`runner.run_campaign`:
`proposals = proposed if review is None else review.accepted`, then `record._family_structure`)
and every proposal refused before authorization (`pipeline.execute_campaign`: the `DslError`
compile branch and the reliance-on-an-unavailable-input pre-rejection branch both `continue`
without a `_authorize`) — do not fire under the frozen scripted proposer/critic; a fixture-scale
run's own derived schema already relaxes the same two realized fields with that reason (§13).
**Open note (flagged for the Gate C decision, not resolved here)**: with the neighborhood term
realized 0, the literal "Phase 1 must match the null budget" consequence is a Phase-1 neighborhood
budget of 0; whether the Gate C decision proceeds at that budget, repairs and recertifies (the
record's own `status` enum carries `repair_and_recertify`), or amends the relation is the
controller's to rule at `reports/gate_c/`. No code path floors, omits or special-cases the value.

* **C6-R12 (new, the per-campaign world draw).** [G p.25] runs "100 independent certification
  campaigns per principal null design … so repeated runs can be assessed" and PD45 records "the
  fitted vector and the per-campaign draw seed … in every campaign manifest"; C5 §5.3.1 fixes the
  draw: each calibration/certification campaign regenerates its world from `(world_id,
  campaign_seed)` as the `(declared_seed + campaign_seed) mod |family|`-th member of the enumerated
  coherent joint-day-permutation family (686 members, computed; the declared seed is the world
  index row's), records the draw in the world manifest's
  `generator_parameters` (`draw_seed`, `draw_kind`, `day_order`) and gates it before starting
  (C5 §5.3.1). The identity realization stays the fixture's pinned world; the phase's `sites` are
  one per campaign. Recorded for ratification: [G p.25] does not name the draw construction for
  the 0C synthetic worlds, and Phase 1 inherits PD45's real generator randomness.
* **C6-R13 (new, the frozen manifest identity).** The frozen certification manifest's identity is a
  `FROZEN_v1` spec leaf triple — `seeds.certification_manifest_id`,
  `seeds.certification_manifest_frozen_at`, `seeds.certification_manifest_sha256` — read at run
  time like the C6-A3 draw procedure: absent or unresolved ⇒ `MANIFEST_NOT_FROZEN` (until C0b fills
  them, every run refuses), and a drawn manifest that differs in any of the three ⇒
  `SEED_MANIFEST_MISMATCH` (a redrawn manifest is never presented as the frozen one, PD39). The CLI
  has **no default identity**: `--manifest-id`/`--frozen-at`/`--worlds` are declared fixture-scale
  overrides (a non-fixture-scale run refuses them), and an override is printed and recorded rather
  than silently replacing the pin; a run with no override compares the drawn manifest against it.
* **C6-R14 (new, the design set and the accounting of a failed neighborhood evaluation).** The
  per-design decision (`bound.decide_per_design`) and the phase start require the principal design
  set through `nulls.manifest.design_index` + `require_campaign_error_set`
  (`DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET`): the friction scenario, the structural suites and the
  planted power curve never enter a campaign error estimate, and pooling never decides. On the
  accounting side, one count governs the ledger and the runner: every authorized-and-attempted
  canonical hash (neighborhood failures included) is a unique evaluation used, the stage-1
  `evaluations_failed` counts `failed_proposals + failed_neighborhood`, and
  `evaluations_attempted = evaluations_completed + evaluations_failed` with
  `evaluations_completed` the evaluation stage's own (the fixture's chain
  `feasibility_screen.reaching = evaluations_completed` holds). Recorded for ratification: the
  fixture's stage-1 row reads "the 10 distinct specifications" for a campaign with six neighborhood
  evaluations, so the fixture's C6-R3 leaf ("the denominator is named") has to state whether the
  campaign-level failed-job denominator includes the neighborhood's *successful* runs; the pipeline
  reports the neighborhood's runs at its own stage and in `unique_evaluations_used`, and counts its
  failures in the evaluation stage (the review's finding).
* **C6-R15 (new, the critic's role; recorded for ratification).** [G p.28] makes the critic a
  **propose-stage** role ("The critic checks whether the mechanism is coherent, already represented
  or dependent on unavailable information"), and [G p.32]'s skeleton is not faithful while nothing
  runs it. The runner therefore takes an optional `critic` (`runner.run_campaign(..., critic=...)`)
  and reviews **every** proposal one proposer call emitted **before the pipeline sees anything**; a
  refused proposal is dropped and never evaluated, and the review is recorded per campaign (the
  `critic` block: role `propose_stage_filter`, the reviewed/accepted/refused counts, the
  per-check refusal counts, and one board row per proposal with its failed checks and detail -
  `critic_version` still names the critic). The CLI/phase driver constructs the scripted critic
  (`ScriptedCritic`) per campaign, so calibration/certification/power run with the filter, in the
  serial and the pooled path alike (a fresh instance per campaign: no verdict state crosses a
  campaign or a process boundary); Phase 1's LLM critic plugs into the same parameter. **The frozen
  decision function is untouched** (PD54): the pipeline takes no critic and consumes no verdict, a
  refusal can only *drop* a proposal before evaluation, and an acceptance promotes nothing. The
  filter advances the critic **at the round boundary**: all proposals of a round are reviewed
  against the state the round starts with, and the accepted ones then advance it through `accept`
  (`accepted_variants` is the within-campaign duplicate guard, `represented_families` the
  campaign's selection history - [G p.28] "reopening a family is a new campaign carrying its
  selection history"). Recorded for ratification: advancing the state **mid-round** would make a
  family's own sibling variants "already represented" and refuse them; measured on the fixture
  campaign the scripted critic then drops 8 of 12 proposals and `R_b` falls from 4 to 2, so the
  round boundary is the reading that keeps [G p.28]'s "at most five declared variants each" and the
  recorded fixture arithmetic intact. The controller's ruling asked for "represented families =
  families with an accepted variant so far"; this entry records the same rule **evaluated across
  rounds** (which is what its own sentence scopes: "across the campaign's proposal rounds"), with
  the mid-round measurement as the reason it is not applied within one round.
  The same ruling of 2026-10-12 fixed **what the critic counts as a declaration** (the second half
  of [G p.28]'s check, "dependent on unavailable information"): the unavailable-input check reads
  what a source **references** through the frozen DSL's own name resolution (`dsl.unit_inputs`, the
  parse stage: no typing, no limits, no evaluation) and accepts a name that is a *declaration*,
  never one that is an input the pipeline lacks. Declarations are the seven [G p.27] block keys and
  their declared values (the strategy name, portfolio, gross_limit, decision, execution - CR7)
  **and every declared parameter symbol** (R20): a name the DSL classifies as outside the declared
  field table, accepted exactly when the proposal's variant carries it in
  `Variant.declared_parameters` ([G p.27]: "Use at most two tunable economic parameters in the
  pilot … The funding cap has to be declared before evaluation"). An undeclared name is refused
  however it is spelled, and a call outside the frozen operator set still fails closed at the parse
  stage - a declared symbol never excuses `news_flow(...)`, because R20 makes a *bare* name a
  symbol, not a function. The neutral case is 0C's own: no scripted variant declares a parameter and
  the LLM fake echoes the scripted declarations, so the ruling moves no recorded number, while
  [G p.27]'s illustrative `cap` block is now reviewable instead of refused. The mirror needs no
  separate rule - it calls the same check over the proposal it rebuilds from the prompt, which
  carries `declared_parameters` - and the conformance suite pins the agreement with a declared
  parameter in play.
* **C6-R16 (new, declared reading) — `runtime_hours` is a declared estimate, never a measured
  wall.** The record's acceptance is byte-identical regeneration plus the A1-A12 contents
  (S28), and a measured duration cannot enter a byte-reproducible artefact: wall-clock seconds
  differ between hosts and between runs of the same host. The published
  `runtime_and_cost.runtime_hours` is therefore the [G p.33] Days-9-10 **declared estimate**
  extrapolated to the certified counts by `runtime.extrapolate` (the declared slice measurement is
  the CLI's `_DECLARED_SLICE` unless `--no-extrapolation`), and the record's `cost_note` labels it
  in words: it names the estimate, points at the measured wall of the certification runs
  (`docs/verification_log.md`, the 2026-10-15 certification row: the phases ran in 4 m 36 s per
  full pass) and states that a measured duration is deliberately excluded from the record. The
  note is a code constant (`runtime.Extrapolation.cost_note`), so two regenerations write it
  byte-identically. `reports/gate_c/record_schema.json`'s `runtime_and_cost.runtime_hours` carries
  the same reading as a **description** (a description edit, not a field revision: the type, the
  bounds, the required list and every other key of the block are unchanged, so the C6-A5/C6-A8
  revision procedure does not apply). No number is invented here: `19.7333333333` is the declared
  estimate the [G p.33] discipline fixes, and `4 m 36 s` is the published measurement the
  verification log carries.
* **C6-R17 (new, declared reading, recorded for ratification) — a re-declared specification is
  refused, never handed another declaration's value.** P1-REAL-0007's defect (`evaluation_failed:
  ValueError: panel cannot provide the parameter 'cap'`) was a **missing binding**: a proposal's
  declared tunable was never bound at evaluation. The binding itself is C3's
  (`specs/c3_design.md` §16): the walk takes the proposal's own `Variant.declared_parameters`. That
  makes the declaration part of the **specification**, which the pipeline's identity is not:
  `trial_specification` carries the canonical hash, and CR4 fixes the hash over the canonical
  **text**, which carries a parameter's symbol and never its value ([G p.26]'s record group lists
  "canonical DSL, **parameters**, portfolio rule, …"; [G p.27]: "searching several caps creates
  several trials"). Two proposals with one canonical text and different declarations therefore
  collide on the dedup key, and the reuse path would hand the second the first's walk — an
  evaluation run under a value the candidate did not declare. **Implemented reading (this is the one
  place to flip):** duplicate reuse happens only when the candidate's declared table equals the table
  the reused walk ran under; otherwise the candidate is refused **before any evaluation** with
  `declared_parameters_conflict` (`pipeline.DECLARATION_CONFLICT`), carrying a failed
  `FeasibilityOutcome` so the record's per-proposal exit map names it
  (`phase1.campaign.pipeline_exits` reads `pre_evaluation_refused:<code>`; a test pins the label).
  The attempt produced no walk and no new distinct specification, so it is counted as a **repeated
  specification** (`duplicate_attempts`) rather than as a stage-2 rejection: that keeps every pinned
  relation intact — `unique_evaluations_used >= distinct_specifications`, the evaluation identity
  `attempted - failed == completed` and the feasibility chain `reaching - rejected = passed` — and
  no budget slot is consumed. The
  certified paths are untouched: every 0C and pre-fix proposal declares no parameter, so every
  existing comparison and count is byte-identical (the fixture-scale record differs in nothing).
  **Escalated, not decided:** whether the campaign's specification identity — the dedup key, C1's
  budget authorizations and the record's distinct-specification counts — should carry the declared
  values so that several caps really are several trials. Options: (a) key by
  `(canonical hash, declared table)` through the pipeline, C1's ledger rows and the record's counts
  ([G p.27]'s reading, and the one [G p.26]'s "parameters" field supports; a C1 schema change and a
  record-shape revision, hence the controller's call); (b) the implemented fail-closed refusal until
  then; (c) keep the hash-only identity and record the value change as outside the identity (the
  narrowest reading, and the one that lets two caps share one trial budget slot). **The neighborhood
  slot path is the unguarded twin**: a PD52 slot whose canonical text collides with an
  already-evaluated walk reuses that walk's mean under the owner's declaration (the slot's own
  declared value is PD52's parameter step, whose *construction* is settled in ``specs/p2_design.md``
  §16.7: an exact-literal substitution the grammar accepts, so a declared step is a real, walkable
  specification (the comment-line spelling this paragraph recorded was refused by the grammar). The
  step's *binding* remains a separate question, part of (a)/(c) above and not invented here).

## 8. Campaign-level parallelism (designed in from day one)

Campaigns are **independent** ([G p.25] "100 independent certification campaigns per design"): each
is a pure function of (spec, seed, world, config). `parallel.map_campaigns(fn, items, *, workers)`
is the only entry point:

* `workers=1` (the default) runs the **serial** path — `tuple(fn(item) for item in items)`.
* `workers>1` uses `multiprocessing.get_context("fork").Pool(workers)`, a **module-level** worker
  function (picklable by name), and a **worker cap**: `workers` is clamped to a declared maximum
  (`MAX_WORKERS`, the [G p.32] "cap concurrent workers" rule read as a host-local cap, not a
  statistical threshold), and the pool is created **before** any registry connection exists in the
  parent (the fork-safety rule: no open sqlite handle, no open file, no lock is ever inherited).
* Results are returned as plain data and **re-ordered by the item's declared index** before use, so
  the parallel output is **byte-identical** to the serial output; the test asserts exactly that on
  a real phase. Workers never write to the registry: registry writes stay in the parent, in
  deterministic order.
* A phase **reports the mode it actually used**: with an open registry the run is serial, so
  `PhaseResult.workers` is the actual worker count (1) and `workers_reason` names why
  (`registry_open_no_worker_touches_the_registry`), and `to_mapping()`/the CLI print
  `workers_mode`/`workers_reason` beside the count. A requested parallelism is never reported as
  used ([G p.32] "cap concurrent workers").

## 9. The Gate C record

`gate_c.build_record(...)` fills the 21 required properties and writes `gate_c.json`,
`manifest.json`, `gate_c.md` and `evidence/S<n>.json`. Content assertions (`gate_c.
content_assertions(record, *, spec, phases, exceptions)`) implement the fixture's A1–A12 (the plan
C6 acceptance: **bit-identical regeneration alone must NOT satisfy it**):

| # | Assertion |
|---|---|
| A1 | both gate rows carry the [G p.34] `required_evidence` and `decision_if_missing` strings verbatim |
| A2 | the computed bound sits beside the campaign counts; `decided_per_design: true` and `pooled_reported_for_information_only: true`, with the pooled row present; the pooled row is the **sum of the per-design rows** and every design carries the one declared campaign count, at every scale (a fixture-scale schema relaxation never blinds this layer) |
| A3 | `campaigns_reaching_primary_test` present (0 included) |
| A4 | the power cells and the 1× MERNE pass rule with the CI method |
| A5 | the accounting-fixtures and structural-trap verdicts |
| A6 | the certified budget and its Phase-1 relation const |
| A7 | every open exception in the narrow form, page one and appendix |
| A8 | four sign-off roles, unsigned (marker + null name/date) — or signed consistently (§7) |
| A9 | the [G p.21] limitation and the [G p.36] enduring rule verbatim |
| A10 | the S-item map is exactly S1..S33 |
| A11 | runtime and cost published beside the error/power estimates |
| A12 | the [G p.3] correction discharged: campaign error = P(≥1 promotion under a complete null), **not** a per-trial rate; candidate-level rates separate; FDP with known truth; power separate |

`determinism.content_assertions_passed = true` is `const` in the schema and is written by the
builder only after these assertions pass on the assembled record.

## 10. Runtime, cost and the extrapolation discipline

`runtime.py` carries the [G p.32] measurement fields (`seconds_per_evaluation`, `memory_peak_mib`,
`failed_job_rate`, `per_campaign_cost`, `model_cost_per_campaign`: `None` + reason
`no_llm_in_0c` for the model line) and `extrapolate(...)`, which covers the **4 designs × 100
certification campaigns + 4 × 20 calibration campaigns + the 1,000 planted power runs** (1,480
units), publishes the [G p.33] literal 100-campaign estimate beside it with its own source label,
and prints their **14.8× ratio** rather than one number that hides the other (C6-R7). The per-unit
count is the **realized** unique-evaluation count of the runs, never the 1,000 ceiling (PD41); the
ceiling case (400,000 evaluations, 333.3333333333 h) is published as the counterfactual. The
published `runtime_hours` is this **declared estimate**, never a measured wall, and the record's
`cost_note` labels it as such (C6-R16, §7): the measured wall of the certification runs is published
outside the record, in `docs/verification_log.md` (the 2026-10-15 certification row).

## 11. Failure modes considered

| Failure mode | Handling |
|---|---|
| a measured value does not exist | `None` + reason; a rate over an empty denominator is not 0 |
| a campaign reaches no candidate | every later stage count is `0`, the *rates* are `None` + reason, `I_b = 0`, and `reached_primary_test: false` is still published |
| a duplicate proposal | reused cached evaluation, attempt kept, 0 budget consumed ([G p.26], R4) |
| a torn result array | `results_unreadable`: counted as a failed evaluation, contributes no return vector |
| a world declares no eligible set | `BASELINE_MISSING` refusal, never a zero-filled baseline |
| a bound cannot be computed (k > n) | C4's `StatisticInputError` propagates; never a count-based substitute |
| nondeterminism | every random draw takes an explicit seed (campaign seed, bootstrap seed); the two-run CLI tests assert byte-identical output |
| the process crashes mid-phase | phases re-derive from the frozen manifest; no partial record is written (`write_record` writes a temporary file and renames) |

## 12. Acceptance tests (each plan bullet → a named test)

| Plan C6 acceptance bullet | Test |
|---|---|
| runner import graph == phase-1 pipeline except the proposer | `test_c6_runner.py::test_the_pipeline_import_graph_excludes_the_proposer_only` (AST) |
| budget ceiling enforced (evaluation 1,001 refuses) | `test_c6_runner.py::test_the_budget_ceiling_refuses_evaluation_at_the_ceiling` (a declared ceiling of two; the refusal comes from C1's ledger) |
| seed manifest: no seed in both blocks; a reused seed invalidates | `test_c6_seeds_bound.py::test_the_fixture_blocks_reproduce_and_are_disjoint`, `::test_a_reused_seed_invalidates_the_certification` |
| the bound computation reproduces 2.9513/4.6560/6.1619 % | `test_c6_seeds_bound.py::test_the_reference_rows_reproduce_the_fixture_values` (all twelve fixture (k, n) rows) |
| campaign-report fixtures assert every [G p.25] field incl. `I_b`, candidate-level rates, FDR | `test_c6_record.py` (all rows of fixture `00`) |
| the power fixture recovers a strong plant and not a zero plant | `test_c6_power.py::test_the_power_cells_recover_a_strong_plant_and_not_a_zero_plant` |
| the Gate C record regenerates bit-identically **and** passes the content assertions | `test_c6_cli.py::test_gate_c_runs_twice_bit_identically_and_passes_its_assertions`, `test_c6_gate_c.py::test_the_content_assertions_have_teeth` (one mutation per A1-A12) |
| both gate rows with the [G p.34] texts; per-design bound beside counts; S-item mapping; "accounting fixtures pass"; campaigns reaching the primary test; runtime/cost; exceptions on page one; sign-offs; limitations | `test_c6_gate_c.py` |
| calibration margin (C6-A1) and the power decision boundary (C6-A2) | `test_c6_seeds_bound.py::test_the_calibration_margin_is_the_declared_size_headroom`, `test_c6_power.py::test_the_decision_boundary_at_100_runs` |
| runtime/cost extrapolation discipline ([G p.33]) | `test_c6_record.py` (the fit fields and the 1,480-unit estimate with the 14.8x literal gap) |
| two runs of `make calibrate` / `make gate-c` identical | `test_c6_cli.py` (the CLI entries in-process, fixture worlds; every phase, serial and pooled) |
| parallel == serial, byte-identical | `test_c6_runner.py::test_the_phase_runs_serially_and_through_the_pool_with_identical_records` and `test_c6_cli.py::test_calibrate_is_identical_serially_and_with_two_workers` |
| each campaign draws its own world (C6-R12) | `test_c6_runner.py::test_every_campaign_runs_on_its_own_world_realization`, `test_c6_cli.py::test_the_fixture_scale_certification_runs_each_campaign_on_its_own_world`, `test_c5_gates.py::test_a_block_of_campaign_seeds_draws_a_hundred_distinct_worlds` |
| the pre-campaign gate refuses at the campaign start (C5 §5.3.1) | `test_c5_gates.py::test_a_drawn_world_passes_the_gate_and_an_unenumerated_variant_is_refused`, `test_c6_runner.py::test_the_campaign_start_refuses_a_world_that_fails_the_pre_campaign_gate` |
| the frozen manifest identity is pinned and enforced (C6-R13) | `test_c6_cli.py::test_the_frozen_manifest_identity_is_read_from_the_spec_and_enforced`, `::test_a_frozen_spec_without_the_pinned_manifest_identity_refuses`, `::test_a_drawn_manifest_that_differs_from_the_pin_refuses`, `test_c6_seeds_bound.py::test_the_frozen_manifest_identity_is_read_from_the_spec_and_enforced` |
| the principal design set is enforced and the accounting is one count (C6-R14) | `test_c6_runner.py::test_a_non_principal_design_is_refused_at_the_campaign_start`, `::test_the_runner_refuses_the_scenario_world`, `::test_a_failed_neighborhood_evaluation_is_counted_by_the_ledger_and_the_runner`, `test_c6_seeds_bound.py::test_the_per_design_decision_survives_a_pooled_pass` |
| the pooled row is the sum of the per-design rows at every scale (A2) | `test_c6_gate_c.py::test_the_pooled_row_is_the_sum_of_the_per_design_rows_at_every_scale` |
| a phase reports the mode it actually used | `test_c6_runner.py::test_a_phase_with_a_registry_reports_the_serial_mode_it_actually_used` |
| `make check` green | the full `make check` run recorded in the final report |

## 13. Fixture-scale execution (what `make calibrate` / `make gate-c` do on fixture worlds)

The real command refuses while the spec is `DRAFT_v1` (`SPEC_NOT_FROZEN`) — that refusal is correct
and is tested. The **fixture-scale** path (the D46 pattern, `--fixture-scale`) runs the *same* code
on the C5 worlds with a frozen fixture spec built in the tests (or supplied with `--spec`) from the
real spec tree with declared overrides: the status, the two `C0B-MEASURED` blocks, MERNE and the
C6-A3 draw procedure. It writes into `--out-dir` (default `data/reports/campaigns` for `calibrate`
and `data/reports/gate_c_fixture` for `gate-c`; **never** `reports/gate_c/`) and records the
declared counts.

A fixture-scale run is **not** the [G p.25] certification, so its counts are declared arguments
(`--campaigns-per-design`, `--power-runs-per-cell`, `--worlds`) that the record prints and the
campaign records carry as `scale: "fixture_scale"`; the derived schema keeps the per-design count a
`const` and pins the pooled count to its sum over the declared designs, and the A2 content
assertion (pooled == Σ per-design) is evaluated at every scale (C6-R14/the section 9 table). The
manifest **identity** is not a fixture-scale argument: it is the spec's pin (C6-R13), and a
fixture-scale run that overrides the shape or the identity prints and records the deviation. When the declared certification count differs
from the frozen `nulls.campaigns_per_design`, `gate-c` validates the record against a **derived**
schema (the frozen schema with the two count constants, the spec-path const and the two
certified-budget minimums relaxed for the same declared reason) and writes the substitution into
`manifest.json` and to stdout — the frozen schema in `reports/gate_c/record_schema.json` is
**unchanged** by a fixture run, and a real run (whose counts are the spec's) validates against it
verbatim. PD41's "the campaign count is never reduced" binds the certification **design**: no
fixture run may be presented as a certification, and `reports/gate_c/` is written only by a run
whose counts are the frozen ones. `--workers` selects the serial or fork-pool path.
