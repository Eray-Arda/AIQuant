# Matched-shape null check — design (the D146/D168 obligation)

Status: **DESIGN ONLY (2026-10-17)**. This document resolves the route question and specifies the
harness; it implements no harness, runs no null campaign, changes no certified artefact, and writes
nothing under `data/**` or `reports/**`. The design was produced read-only against the `phase1` tip
(`72f1f51`), the committed Gate C record, the two completed real campaign records
(`P1-REAL-0009`, `P1-REAL-0012`), the frozen specs, and a small feasibility probe under `/tmp`
(§17).

Authority order: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`
(printed page numbers = the footer `NN / 39`; pages cited by their printed number) → **D168**
(`docs/decision_log.md`, the commission and the finding) → **D146/D149** (the certified bound and the
re-issued record) → the frozen specs (`specs/search_spec.yaml` FROZEN_v4,
`specs/c5_design.md`, `specs/c5_fit_design.md`, `specs/c6_design.md`, `specs/p2_design.md`,
`specs/c1_design.md`) → **D162/D164** (the measured performance fixes) → the campaign records and
the probe's measurements.

---

## 0. Summary for the reader

**Recommendation: Route B** — a new, pre-registered **matched placebo construction built from W-RD's
own five M2 tables**, with four design analogues and 100 deterministic campaigns each, run through
the frozen decision function at the realized stage depth. It is a **complementary Phase-1 control**,
not a substitute for the frozen four designs' historical certification; the Phase-1 record carries
both, each with its own scope.

The construction is **within-date permutation of each candidate's score vector** (the [G p.24]
cross-sectional null, the construction the frozen spec names at
`nulls.cross_sectional_permutation_preserves_eligibility`), applied at the evaluation boundary. The
tape stays W-RD's byte-identical five tables; the return, funding, cost, eligibility and mark
machinery is the real one; only the score-to-forward-return alignment is randomized. The expected
aligned rank IC is **exactly zero** over the permutation family — verified on a real W-RD
cross-section in the probe (`2020-03-31 -> 2020-04-01`, BCH/BTC/ETH: expected permuted IC exactly 0,
unpermuted IC 1).

Route A (scale the certified synthetic worlds) is **recertification-scale**: the fitted moments are
already at full shape, but the C5 coherence/shuffle gates, the C6-A3 per-campaign draw, the seed
manifest, the world identities, the power curve and the Gate C record all move. Route C (a written
limitation) is honest but not a control: it forbids every Phase-1 promotion claim and keeps the
holdout sealed until a control exists.

Decisive measured facts are in §2; the route comparisons in §3–§5; the recommendation in §6; the
draw-shape spec in §7; the world/identity plan in §8; the compute estimate in §9; the record plan in
§10; the acceptance in §11; the residual gaps in §12.

---

## 1. The obligation

### 1.1 What was certified, and what it bounds

Gate C (D146; re-issued D149) ran **400 null campaigns** — 4 principal designs x 100, fresh seeds,
each on its own drawn world — and measured **0 failures** per design. The exact one-sided 95%
Clopper–Pearson upper bound is **0.0295130496070399 (2.95%)** per design, below the [G p.25] 5% cap.
The record publishes `campaigns_reaching_primary_test: 0` and
`certified_budget.neighborhood_size: 0`; the realized usage was **9 unique evaluations, 4 hypothesis
families, 0 neighborhood evaluations**.

A campaign "failure" is [G p.25]'s event: `I_b = 1[R_b > 0]`, where `R_b` is the number of
candidates the frozen decision function froze for validation. The certified 2.95% is a bound on
**that event as the certified procedure ran** — the whole procedure, not a per-trial rate ([G p.3,
25]; C6 A12).

### 1.2 Why it does not transfer (D168, measured)

Two independent axes make the certified bound conditional on a shallower machine than Phase 1:

1. **Stage depth.** None of the 400 campaigns reached the cost screen's survivors, the PD52
   neighborhood, or the primary test: `I_b` was mechanically impossible to observe as 1, because
   the procedure stopped earlier. The CP arithmetic is correct; the event it bounds is not the event
   Phase 1 can produce. The frozen scripted draw's 9 walked specifications all fail
   `net_mean_1x > 0`; its 3 funding variants are pre-rejected. The neighborhood zero is a **depth**
   fact (the scripted variants declare one window and no parameter, so PD52 would yield 2–3 slots),
   not a construction fact; Phase 1's realized survivors yield **5 slots each**.
2. **World shape.** The certified worlds are 4 instruments x 9 tape days with **2 decision days**
   (2026-06-06/07). W-RD is **166 eligible / 209 ranked instruments x 1,371 decision days /
   1,370 campaign return days** (a ~685x shorter return sample in the certified worlds). Even a
   certification candidate that reached the primary test would have bootstrapped a two-day sample.

A third, record-level fact compounds both: **the 400 certification campaign records were never
persisted** (the Gate C record holds aggregates only), so the stage coverage cannot be measured from
artefacts and the run cannot be re-analysed per campaign.

### 1.3 What "matched" must mean (the contract this design fixes)

A null control is **matched** iff all of the following hold on the world and the procedure:

| # | Contract | Why |
|---|---|---|
| M1 | **The same decision function**: the same frozen pipeline, the same feasibility/cost screens, the same PD52 neighborhood construction (PD57: one construction, never a Phase-1 variant), the same Holm-corrected primary test, the same freeze rule and shortlist cap | [G p.22] "Null campaigns must exercise the same selection and split code"; [G p.25] "Match candidate budgets, adaptive feedback and number of hypothesis families"; PD52/PD54/PD57 |
| M2 | **The same stage depths**: campaigns must reach the cost screen, the neighborhood (5 slots per survivor, the realized shape) and the primary test; a zero-coverage run is not evidence about the primary test | D168; [G p.23] "use fresh validation and the full-pipeline null campaign to calibrate the procedure"; [G p.25] |
| M3 | **A comparable world shape**: the realized decision-grid length (1,371) and cross-section (166 eligible / 209 ranked) — the tape's dependence, fat tails, volatility clustering and eligibility ledger preserved | [G p.24] "Preserve common market shocks across instruments"; D168 axis (ii) |
| M4 | **A complete null**: no candidate's score has a conditional edge through the construction; the null is generated, never a cell-wise shuffle that destroys dependence | [G p.24] zero-edge/cross-sectional rows and the coherence paragraph; `nulls.null_is_generated_not_shuffled`, `nulls.shared_market_shocks_preserved` |
| M5 | **100 independent campaigns per principal design** — the count is never reduced (PD41) | [G p.25, 35]; D168 |
| M6 | **Per-campaign records and published stage coverage** beside the per-design CP bound | [G p.25] "Record model randomness, data-generator parameters and prompts as part of each campaign"; D168 |
| M7 | **A pre-declared acceptance**: every design's bound <= 5% **and** nonzero primary-test coverage at the claimed depth | [G p.25]; D168 |
| M8 | **Matched budget**: the same candidate/evaluation ceilings and the same neighborhood construction; the realized usage is published, not the ceiling | [G p.32] "Increase the trial budget only when throughput, storage and matched-budget null controls have all been demonstrated"; [G p.35] `real_search_budget_must_match_null: true`; PD56 |

### 1.4 [G] pages read for this work package

| Page | What it pins here |
|---|---|
| p.20 | The block bootstrap: synchronized calendar blocks, contemporaneous dependence, 1,000/10,000 repetitions, seed logged; "For hypothesis testing, impose the null by centering the relevant differential-return process before resampling" |
| p.21 | The partition and information-access rules; the holdout is not touched by a null control |
| p.22 | "Null campaigns must exercise the same selection and split code"; PBO/CPCV are diagnostics, not replacements |
| p.23 | The one declared family-wise primary test with Holm; "use fresh validation and the full-pipeline null campaign to calibrate the procedure" |
| p.24 | The null-world table (zero-edge; **cross-sectional null: permute within date and comparable liquidity/risk groups**, preserving eligibility; broken-link; funding); the coherence paragraph ("Do not shuffle returns and leave original OHLCV…"; "Independently shuffling every cell destroys cross-sectional dependence and gives unrealistically easy statistical tests"; "Preserve common market shocks across instruments") |
| p.25 | 100 independent campaigns per design; one-sided 95% bound <= 5%; calibration seeds separate from certification seeds; record model randomness/generator parameters/prompts; match budgets, adaptive feedback and family counts; publish runtime and cost |
| p.26 | The registry: attempt/trial/hypothesis/campaign ids before evaluation; append-only states; failed results kept; exact duplicates may reuse a cached evaluation |
| p.27–28 | The bounded agent cycle: ≤20 proposals, ≤5 variants each, ≤1,000 unique evaluations; the four start-list families; the hypothesis card; feedback frequency and content are part of the search algorithm and must match the nulls |
| p.29 | The declared neighborhood grid before evaluation; the neighborhood median screen |
| p.32 | "Increase the trial budget only when throughput, storage and matched-budget null controls have all been demonstrated"; measure seconds/evaluation, memory peak, failed-job rate, model cost on a slice; cap concurrent workers |
| p.33 | The [G p.33] declared runtime estimate vs a measured wall |
| p.34 | The C2 "errors/power" gate and its missing-evidence decision ("Repair or retain a smaller certified budget"); "agent output is not a sign-off" |
| p.35 | `fresh_null_campaigns_per_design: 100`, `campaign_error_upper_95_max: 0.05`, `real_search_budget_must_match_null: true` |
| p.36 | The enduring rule: every reported return connects to a known data version, a permitted decision, an actual simulated holding and a recorded selection history |

---

## 2. The measured starting point

### 2.1 W-RD, the real panel

Measured from `data/reports/phase1/P1-REAL-0009/world/` and `P1-REAL-0012/world/` (read-only; the
two directories are byte-identical in size and the records carry the same digests):

| Quantity | Measured | Source |
|---|---|---|
| World directory (five M2 tables + `accounting.json`) | **174,040,986 B = 174.0 MB (166.0 MiB)**; the five tables alone 173,871,807 B | probe, §17 |
| Rows: daily / hourly / funding / mark / membership | 172,714 / 342,043 / 515,990 / 515,990 / 129,174 | probe |
| Decision days / campaign return days | **1,371 / 1,370** | `P1-REAL-0009.record.json` `baseline.grid` |
| Eligible / ranked instruments | **166 / 209** | same |
| Discovery region | 2020-01-01 .. 2023-12-31; first covered 2020-04-01; dropped 2020-03-31 (the benchmark's own first-day gap) | same |
| Tables hash / manifest hash | `75e2ac1f9f3651cab28a68251255fdc5be400bf1b4360e103781e7935cb1de16` / `6dc1edd6cfeeb9d4a4f01c281e907065986db251897ee304164b9136adaac02c` | both records |
| Panel cache | `p2panel:v1`, world digest `sha256:8be9dbe8…`; hit, panel build 2.0 s | both records |
| Full-table load, cold-ish | **16.7 s** | probe |

The world directory is **174.0 MB, not ~339 MB**. The ~339 MB figure in the D168 text and the
commission is the `ls -la` "total" in 512-byte blocks (339,952 x 512 = 174.0 MB) read as KB. The
correction matters only to the disk arithmetic in §8: 400 x 174.0 MB = **69.6 GB**, still not a
per-campaign write plan, and 400 x 339 MB = 135.6 GB is an overstatement.

### 2.2 Phase 1's realized per-campaign shape (the targets)

From the two completed records (the only campaigns that reached the deep stages):

| Shape element | P1-REAL-0009 | P1-REAL-0012 | Scripted 0C draw |
|---|---|---|---|
| Families | 4 (trend, cross-sectional momentum, reversal with cost limit, past-funding interaction) | 4 (same) | 4 (same) |
| Declared variants per family, round 1 | 2 / 2 / 2 / 2 (8 proposals) | 3 / 3 / 3 / 2 (11 proposals) | **3 / 3 / 3 / 3 (12 proposals, fixed)** |
| Windows observed in variant names (days) | 7, 30; 7, 21; 2, 7; 14, 60 | 7, 14, 30; 14, 30, 60; 5, 7, 14; 14, 30 | **1, 2, 3 only** |
| Declared parameters | not persisted (see §2.3) | not persisted | **none** (`declared_parameters=()`) |
| Rounds | 3 | 3 | **1** (the entry's default) |
| Proposals drawn / admitted | 24 / 20 (ceiling) | 31 / 20 (ceiling) | 12 / 12 |
| Unique evaluations | **19** (4 candidates + 15 neighborhood) | **6** (1 + 5) | **9** (4 x 3 minus 3 pre-rejected funding variants) |
| Cost-screen survivors | 3 | 1 | **0** |
| Neighborhood slots | **15 = 5 per survivor** | **5 = 5 per survivor** | 0 |
| Primary test | `m = 3`, `not_rejected = 3`, `R_b = 0` | `m = 1`, `p = 915/1001`, `R_b = 0` | never reached |
| Stage exits | 4 compile refusals, 1 feasibility, 4 ceiling, 16 critic `already_represented` | 2 compile refusals, 8 reuse duplicates, 11 ceiling | — |
| Campaign wall | **985.681978 s** | **300.761456 s** | ~ms per campaign (fixture) |
| Evaluation seconds / s per evaluation | 884.279479 / **46.541025** | 221.249353 / **36.874892** | fixture-scale |
| Evaluation workers | 4 (cap 8) | 4 (cap 8) | — |
| Model cost | $0.023039 | $0.024200 | none (`no_llm_in_0c`) |
| Reached primary test | true | true | false |

A null campaign's **cost differs** from these anchors because (i) the matched draw can be scripted
(no proposer/critic wall), (ii) the world is shared and loaded once per campaign rather than rebuilt,
(iii) the primary test runs only for campaigns that reach it (D164: ~26 s for the test at
10,000 repetitions), and (iv) the survivor count is an **outcome** of the null world, not a matched
input — the draw shape is matched, the stage coverage is measured. §9 gives the estimate.

### 2.3 What the records do not carry (measured gaps the harness must close)

1. **The proposal sources are not persisted.** The registry's `trial_attempt` table has 72 rows in
   total across the real campaigns (39 of them for 0009/0012), but `trial_specification` has
   **0 rows**; only canonical hashes, outcomes and timestamps are stored. The records' `critic.board` stores the LLM's **variant names** (e.g.
   `short_term_trend_7d`), not the DSL source or the declared parameter table. Therefore the exact
   realized draw **cannot be replayed**; the matched draw must be **pre-registered from the observed
   shape**, not recovered from the records. The harness must persist its own proposal sources (the
   C1 `trial_specification` row) so the next check is replayable.
2. **The four frozen designs are not four distinct null mechanisms.** `W-BL` and `W-XS` return the
   W-ZE tables byte-identically (`broken_link.py`: "the five M2 tables: the W-ZE tape";
   `cross_sectional.py`: "the W-ZE tables, unchanged"), and the `signal_transform` that W-XS
   declares is **never read by the evaluator**: `CampaignSite` has no transform field, `P2Site`
   has none, and `run_p2_campaign` has no such parameter (probe, §17). The certification's
   per-campaign draw gives each design different campaign seeds (C6-A3), so their realized worlds
   differ; but the constructions do not: W-ZE/W-BL/W-XS all run the W-ZE tape construction, and
   W-FN is the same with a zero funding rate. The cross-sectional permutation was a world-level
   diagnostic, not a campaign construction. The matched harness must **actually wire the
   permutation** into the evaluation path; otherwise it would repeat the gap at full shape.
3. **The certification records are absent.** `reports/gate_c/gate_c.json` has aggregate rows only;
   there is no per-campaign record, no per-campaign world identity, and no stage-coverage table.
   §10 fixes this for the matched run.

---

## 3. Route A — scale the certified null worlds

### 3.1 What is already at full shape (so the calibration is not the blocker)

The C5 **real fit** is already at W-RD's shape: the fitted vector's `window_days_fitted = 1371`,
`instrument_count_fitted = 164`, and the fit report
(`reports/gate_c/c5_fit/fit_report.json`, sha256 `3938d87c…`, D145) measures the nine PD45 moments
on the pooled eligible panel (1,371 decision days, 166 eligible instruments, ~60k eligible
instrument-day returns) against the declared construction's realized values, with `gaps == []` at
v4 (skew, kurtosis, AR(1)-of-squares, average pairwise correlation to 25 digits). The construction
series (`real_fit.construction_series`) is parameterized by `(instrument_count, days)` and can be
evaluated at 166 x 1,371. The three fit runs measured **3 m 06 s / 3 m 11 s / 3 m 12 s** each.

So route A would **not** need a new moment fit. It would need everything that turns a fitted vector
into a certified world and a certified campaign phase:

### 3.2 What moves (the recertification list)

| Object | Why it moves / what must be re-derived |
|---|---|
| The fixture-scale world builders (`zero_edge.py`, `common.py`, `tables.py`) | They are 4 instruments x 9 tape days with a fixture ledger and synthetic calendar. A full-shape builder must emit 1,371-day calendars, the real PB2 ledger (or a matched one), and 166-instrument hourly/mark/funding tables at the M2 contract's own row counts (the real W-RD world: 342,043 hourly / 515,990 funding / 515,990 mark rows) plus the M2 contract checks. New code, new invariants. |
| The C5 coherence gates (`specs/c5_design.md` §5.3) | The published family sizes are fixture-scale: 686 coherent joint day orders, 26,880 single-row arrangements (26,876 detected), 270,950,400 two-row arrangements with 168 undetected non-identity alternatives. At 1,371 days the single-row family is 1,371! per row (the analytic identity argument survives, the **enumeration proof does not**), and the two-row complement count must be re-derived. A new detection argument is a C5 design change. |
| The per-campaign draw (C5 §5.3.1; C6-A3) | `draw_day_order(campaign_seed)` selects from the enumerated 686-member family; at 1,371 days the family and the draw procedure must be redefined and proved. The seed manifest's draw procedure (`seeds.certification_draw_procedure`) is frozen to the 0C blocks. |
| The world identities | Every `tables_hash`, `manifest_sha256`, world digest and the certified pins (`41beacce…`/`ebdfb193…`) move; the Gate C record (`gate_c.json` sha256 `a5c8f754…`, D149) is superseded and must be re-issued. |
| The power curve | The planted-edge worlds (5 instruments x 6 days, the `delta = 5·A·m·M` arithmetic, the ±0.10 weight at the 10% cap, the MERNE cells) are fixture-scale. At 166 instruments the 10% cap and the quintile portfolio change the realized plant arithmetic; the power grid and its 1,000 runs must be re-derived and re-run ([G p.25] "Power should be a curve"; C6 A4). |
| The calibration phase | 4 x 20 calibration campaigns on the new worlds, with fresh seeds; the calibration acceptance (zero promotions across 20/design) re-runs. |
| The search spec | `generator.fitted_vector` is full-shape, but the `nulls`/`certification`/`seeds` leaves are 0C leaves; a `FROZEN_v5` version bump and a new frozen manifest are required ([G p.9]: a subsequent change receives a new version and an explanation). |
| Every downstream reader | The Gate C record's content assertions, the C6 fixtures, the 33 S-item evidence files and the certified-budget block all cite the 0C worlds and must be regenerated. |

### 3.3 Cost and consequences

- **Compute** (at the 0009 shape; §9): certification 400 x 985.7 s / 8 = **13.7 h** packed (23.5 h
  campaigns-serial with 8 evaluation workers), calibration 80 campaigns **2.7–4.7 h**, power 1,000
  runs **30.7–58.9 h**: **~47–87 h** before world generation. The 0012 shape is ~0.3x on the
  certification term, but the power/calibration terms dominate differently at full shape; the
  honest statement is "tens of hours to ~90 h, plus the recertification engineering and review".
- **World generation**: 400 distinct drawn worlds x 174.0 MB = **69.6 GB** if persisted; streamed
  or regenerated per worker, the peak disk is bounded but each campaign pays the build (the C5 fit's
  full-shape construction was ~3 min per run; a full M2 world build is heavier). A shared root
  cannot be used for the *drawn* worlds without weakening the "fresh world per campaign" property.
- **Consequences**: this is a new Phase 0C certification, not a Phase-1 control. It supersedes the
  2.95% record, re-opens the C5/C6 design review, and costs weeks of engineering plus the compute.
  The brief's expectation ("likely recertification-scale") is confirmed: the **fitted moments** are
  done, everything that makes a world *certified* is not.

**Verdict: route A is the rigorous route for a future protocol version, but it is the wrong tool
for the Phase-1 gate.** It changes the frozen procedures ([G p.25]: "If a failure occurs, freeze
real search, diagnose the earliest incorrect gate, repair it and recertify with untouched seeds"),
whereas Phase 1 needs a control at the current procedures.

---

## 4. Route B — the pre-registered matched construction on W-RD's tape

### 4.1 The construction choice (one randomization, justified against [G pp.20, 24, 25, 32])

Three candidate placebo constructions were considered. The choice is **within-date permutation of
each candidate's score vector** (the "permuted scores" option), for these reasons:

| Candidate | [G p.24] status | Coherence | Dependence | Verdict |
|---|---|---|---|---|
| **Permuted scores** (within date, within the candidate's eligible set or a comparable liquidity/risk group) | **Explicitly prescribed**: the cross-sectional null row — "Permute within date and comparable liquidity/risk groups", failure exposed "spurious ranking power", "preserve eligibility and risk structure" | The five M2 tables stay byte-identical; eligibility, masks, funding, marks, costs unchanged | Common market shocks, volatility clustering, fat tails and cross-asset dependence are all preserved (only the score→return alignment randomizes) | **Chosen** |
| Shuffled instrument labels within day | Not the prescribed construction; if applied to returns it is the "shuffle returns and leave original OHLCV" failure; if applied to labels only, it breaks instrument identity across days and the bars/funding/membership coherence | Requires rebuilding the tape or leaves an incoherent label map | Per-instrument serial dependence is destroyed; the daily cross-section is preserved as a set but not the risk structure | Rejected |
| Sign-randomized returns | Not the prescribed construction; [G p.24] warns that a coherent price path must be regenerated from mean-adjusted log innovations ("otherwise lognormal convexity can create an unintended expected simple return") and that independent cell shuffles "destroy cross-sectional dependence and give unrealistically easy statistical tests" | Requires regenerating the full 174 MB tape (prices, hourly bars, marks, funding) | A common sign flip preserves the cross-section but changes the return path; an independent flip destroys dependence | Rejected as the primary construction; a separate return-panel placebo would need its own coherence proof |

Supporting [G] and frozen-spec readings:

- [G p.24]'s coherence paragraph is a **construction constraint**, not a preference: the null must be
  internally coherent; the score permutation leaves the tape coherent by construction.
- [G p.25] requires the null to run the whole process and to record model randomness, generator
  parameters and prompts per campaign; a pre-registered permutation transform is exactly a recorded
  generator parameter.
- [G p.32] requires the matched-budget controls before increasing the trial budget; the transform
  changes no budget leaf (the ceilings and the PD52 construction stay the same).
- [G p.20] fixes the dependence-aware inference the null must respect: synchronized calendar blocks
  and contemporaneous dependence. The real tape's dependence is preserved; the primary test's
  block bootstrap is unchanged.
- The frozen spec's `nulls.null_is_generated_not_shuffled: true` forbids the cell-wise panel shuffle,
  not a score permutation; `nulls.cross_sectional_permutation_preserves_eligibility: true` names the
  permitted construction; `nulls.shared_market_shocks_preserved: true` is satisfied.
- The probe verifies the exact-zero lemma on real data: over the 3! permutations of a real eligible
  group, the expected aligned rank IC is **exactly 0**; the unpermuted cross-section's IC is 1.

### 4.2 What "complete null" means in the construction

For every decision day `d` and every evaluated candidate `c`, let `s_c(d)` be the candidate's score
vector over its eligible names at `d` (after the frozen score evaluation, before portfolio
construction). The harness replaces it with `pi_{seed,d}(s_c(d))`, where `pi_{seed,d}` is a
pre-registered permutation of the candidate's eligible names:

- **ZE / BL / FN (global form)**: a uniform permutation of the whole eligible set at `d`.
- **XS (grouped form)**: a uniform permutation **within each comparable liquidity/risk group** at
  `d` (the [G p.24] prescription); a group with fewer than two names is inert and recorded.

Properties:

1. **No rank edge**: for any fixed score and return vector, the expected aligned rank correlation
   over the uniform permutation family is exactly 0 (the probe's exact check; the W-XS lemma
   generalized from the fixture's 3-name group to the real eligible set).
2. **The tape is unchanged**: the five M2 tables, the PB2 eligibility ledger, the funding, the mark
   bars and the costs are W-RD's. The decision function sees the same world; only the score's
   mapping to names is randomized.
3. **The masks are unchanged**: the permutation moves scores among the names the candidate's mask
   already admits; a masked-out name's score is untouched. Eligibility is never re-decided.
4. **The candidate's own declaration is unchanged**: the DSL source, the windows, the parameters and
   the canonical hash are the candidate's; the transform is an evaluation-time world property, not a
   proposal edit.
5. **The funding/price channels are matched, not nulled** (except in FN): a held position still pays
   real funding and real costs; the null removes the *predictive alignment*, not the cost
   environment. This is deliberate: Phase 1 runs on this cost environment, so the error probability
   must be measured on it. The FN design additionally zeroes the funding rate in the funding
   cash-flow channel (the certified branch 1, D148) to match the frozen funding null.
6. **The transform is a declared world property**: it is recorded in the world manifest and the
   campaign record's `generator_parameters` (`signal_transform`,
   `signal_transform_version`, `signal_transform_seed`, `group_definition`, `base_world`), so
   repeated runs can be assessed ([G p.25]).

### 4.3 How the decision function sees it identically (the hook; the certified bytes)

The transform is applied at exactly one point: **between the score computation and the portfolio
construction**, inside the evaluator's decision path. Concretely, the design proposes an optional
`score_transform` on the evaluation request (default `None`):

- `None` is the frozen path: no allocation, no branch that changes a value; the pinned certified
  digests `41beacce…` and `ebdfb193…` must re-verify byte-for-byte, and a named test must assert the
  default path equals the pre-change run ([G p.9]; D162/D164's value-preservation discipline).
- The matched path applies `pi_{seed,d}` to the score row before `decision_scores_from_rows`/the
  portfolio construction; the mask and the ordering operand are computed exactly as the frozen path
  computes them (R20: a declared parameter is never shadowed; the transform is not a parameter).
- The **panel cache is transform-independent** (the decision panel is a pure function of the world's
  features), so one panel build is shared; the **trial identity** includes the transform (the world
  id + manifest hash in the registry's input identity), so no real-world or cross-transform
  evaluation can be reused.
- The pipeline, the screens, the neighborhood and the primary test are untouched: they consume the
  same return series and the same statistics. This is the "one code path" invariant PD57/PD54 keep.

This is a change to the evaluator's *interface*, not to its semantics on the default path. It must
be reviewed as such; route B is explicitly **not** a change to the frozen decision function.

### 4.4 The four matched designs

The four analogues mirror the frozen designs' semantics on the real tape, and the design note is
explicit about which are construction-distinct and which are correlated:

| Matched design | Construction | Relation to the frozen design | Bound independence |
|---|---|---|---|
| `W-RD-M-ZE` | Global within-date score permutation; real funding/costs | The zero-edge analogue: no conditional rank edge on a coherent real tape | Base |
| `W-RD-M-XS` | **Grouped** within-date score permutation (within comparable liquidity/risk groups); real funding/costs | The [G p.24] cross-sectional null proper | Construction-distinct from ZE (group structure preserved) |
| `W-RD-M-BL` | Global permutation + the declared broken-link diagnostics: the beyond-horizon shift tables (`K = 61` days = the longest declared window 60 + the 1-day holding horizon, so the signal day lies outside the 60-day lookback of the label day), the availability refusal, the ±pairing identity; the campaign construction is the ZE construction | Mirrors the frozen W-BL, whose tables **are** the W-ZE tables and whose mechanism is a declared diagnostic | **Correlated with ZE** (same construction); published as such |
| `W-RD-M-FN` | Global permutation + funding rate identically 0 in the funding cash-flow channel (the certified branch 1); the funding table's rate column is the only override, marks and prices unchanged | Mirrors the frozen W-FN (zero-rate funding on the zero-edge tape) | Construction-distinct (the funding channel's P&L is nulled in addition) |

The two correlated designs are not a defect to hide: the frozen certification itself has this
property, and PD38 already forbids a pooled pass from rescuing a failing design. The matched
reader reports the per-design bounds and the correlation explicitly; a pooled matched bound is
information only.

### 4.5 New design or substitute? (the [G] reading)

The matched family is a **new, complementary Phase-1 null design family**, not a substitute for the
frozen four:

- [G p.24] defines six null worlds and [G p.25] fixes the certification count; the frozen four are
  the *0C certification's* worlds. The matched family is a **Phase-1 control** at Phase 1's realized
  operating point, which is what [G p.32] requires before the trial budget is used at that point.
  [G p.25]'s "use fresh validation and the full-pipeline null campaign to calibrate the procedure"
  and [G p.32]'s matched-budget condition both contemplate a procedure-specific null.
- The frozen four's records remain the historical certification of the 0C machinery; they are cited
  only within their scope (zero cost-screen survivors; 2 decision days / 4 instruments). The
  matched family's bounds are cited only for the Phase-1 procedure at the realized depth.
- The matched designs are **not** entered into the C5 world index, `principal_design_set()` or the
  0C bound reader (those are frozen). They live in a Phase-1 module with their own index, campaign
  ids and bound reader; the 0C reader refuses them and they refuse the 0C four (a named test,
  §16).

---

## 5. Route C — the written limitation and no promotion claim

**What the Phase-1 record would say** (D168 option (c)):

- The certified 2.95% (D146/D149) is conditional on zero cost-screen survivors and a 2-decision-day
  / 4-instrument tape; neither condition holds at Phase 1's operating point (P1-REAL-0009 reached
  the neighborhood with 15 evaluations and the primary test with `m = 3`; 0012 with `m = 1`).
- No matched-budget control exists at the realized depth; therefore **no Phase-1 promotion claim is
  made**: P3's shortlist freeze and P4's single holdout read do not proceed on the current evidence.
- The search may continue (a null result is a legitimate outcome, [G p.2]); `R_b = 0` in every
  campaign so far; the holdout stays sealed.
- The limitation is a **floor, never a substitute for a control** (D168's wording): it says what the
  record cannot claim, not what the procedure's error is.

**What it forbids**: any promotion, shortlist freeze, holdout read or discovery label; any citation
of the certified 2.95% as the Phase-1 error; any "the nulls passed" claim. **Why it is not a
control**: it has no data about the primary test at the realized depth; it cannot distinguish a
broken procedure from a correct one. **When it is the fallback**: if route B is rejected or cannot
be built before a promotion is needed, the record takes route C and the discovery decision waits.

---

## 6. Recommendation

**Route B**, with the four matched designs of §4.4, 100 campaigns each, run through the frozen
decision function at the realized stage depth, recorded per campaign, and decided by the acceptance
in §11.

The reasons, in order of weight:

1. **It is the only route that fixes both D168 axes without re-opening the certified procedures.**
   The world shape is W-RD's by construction; the stage depth is the frozen pipeline's; the frozen
   C5/C6/A-C records are untouched. Route A fixes the shape only by moving the certified world
   identities, the shuffle gates, the draw and the power curve — a new 0C certification. Route C
   yields no control.
2. **The construction is the one the source prescribes.** [G p.24] names the within-date,
   comparable-group permutation as the cross-sectional null; the frozen spec's own leaves encode
   the construction and the anti-shuffle rule; the probe verifies the exact-zero lemma on the real
   tape. The alternatives are rejected by the same page's coherence rules, not by taste.
3. **The cost is bounded and small relative to the alternative**: ~13.7 h (packed 8-way) to 23.5 h
   (campaigns serial, 8 evaluation workers) for 400 campaigns at the 0009 shape, 4.2–11.9 h at the
   0012 shape, a shared table root of ~0.35 GB instead of 69.6 GB, and a scripted matched draw with
   no model cost. Route A adds calibration + power + recertification (~47–87 h of compute at the
   0009 shape, plus the design/gate work).
4. **It preserves the certified bytes**: the transform is a new optional path with a `None` default;
   the pinned digests and the Gate C record re-verify; the frozen four's records stand.
5. **It meets the obligations literally**: 100/design (PD41), per-campaign records, published stage
   coverage, a pre-declared acceptance with a nonzero-coverage gate, and the [G p.32] matched-budget
   condition.

The matched bound is cited only as **the Phase-1 procedure's error at the realized operating point
on W-RD's tape**; it is not a universal bound and does not replace the 0C certification's scope
statement (§12).

---

## 7. The draw-shape spec

### 7.1 The realized shape the harness must reproduce

Targets (the two records of §2.2):

| Knob | Target | 0009 | 0012 |
|---|---|---|---|
| Families | 4, the [G p.28] start list | 4 | 4 |
| Variants per family (round 1) | 2–3 | 2/2/2/2 | 3/3/3/2 |
| Proposals per round | 8–12 (round 1: 8–11) | 8, 8, 8 | 11, 8, 12 |
| Rounds | up to 3 (the realized stop rule) | 3 | 3 |
| Admission ceiling | 20 (the spec's `hypotheses_max`) | 20 | 20 |
| Unique-evaluation ceiling | 1,000 (the spec's `unique_evaluations_max`) | 19 used | 6 used |
| Declared windows (days) | 2, 5, 7, 14, 21, 30, 60 observed; all on the PD43 grid | 7, 21, 30, 60, 2 | 7, 14, 30, 60, 5 |
| Declared parameters | enough for **5 PD52 slots per survivor** | 5/survivor | 5/survivor |
| Cost scenarios | decision 1x; 2x/3x reported | 3/3 passed | 1/1 passed |
| Neighborhood | PD52, 5 declared slots per survivor, cap 8 | 15 | 5 |
| Primary test | Holm over the campaign's tested family; `m` recorded | `m=3` | `m=1` |
| Stage depth | feasibility -> cost -> neighborhood -> primary -> freeze -> shortlist cap | reached | reached |

### 7.2 The scripted proposer's fixed draw (the differences to parameterize)

`aiquant.campaigns.proposer.ScriptedProposer` is deterministic and RNG-free:
4 families x 3 declared variants (windows 1, 2, 3 days), `declared_parameters=()` (so PD52 yields
2 window steps + 1 universe variant = **3 slots** at most), one round by default, 12 proposals,
3 funding variants pre-rejected, **9 walkable evaluations, 0 cost-screen survivors**. It produced the
certified 9/4/0 usage; it cannot produce the realized Phase-1 shape. The harness must replace
**only the draw**, not the pipeline:

### 7.3 What must be parameterized (the exact list)

1. **Family set**: the four [G p.28] families (fixed by the spec; a fifth family would be a new
   procedure, not a matched draw).
2. **Variants per family**: a per-campaign draw of 2 or 3 from a pre-registered per-family grid
   (the realized first-round counts).
3. **Proposals per round**: the count implied by (families x variants); the realized 8–12 envelope.
4. **Declared windows**: a pre-registered per-family window set drawn from the PD43 grid, spanning
   the observed suffixes. Proposed default (to be frozen; §15): trend {7, 14, 30}, cross-sectional
   momentum {7, 14, 21, 30, 60}, reversal {2, 5, 7, 14}, funding {7, 14, 30, 60}.
5. **Declared parameters**: at least one tunable parameter or a second window operand per variant so
   `neighborhood_slots` yields **5** declared slots (2 per window + 2 per parameter + 1 universe,
   cap 8). The frozen `ScriptedProposer`'s one-window/no-parameter variants yield 3; the harness
   must not repeat that. The parameter step is the PD52 exact-literal perturbation (§16.7 of
   `specs/p2_design.md`); the value is an exact rational, never approximated.
6. **Rounds**: `campaign_rounds = 3` (the P2 entry already accepts it; the default is 1), with the
   frozen stop rules (`fixed_budget_reached`, `no_progress_two_empty_rounds`, a stopped family).
7. **Admission and evaluation ceilings**: the spec's 20 / 1,000; the hard admission ceiling and the
   budget ledger are the frozen ones.
8. **Cost scenarios**: 1x decision, 2x/3x reported, no switching.
9. **Neighborhood**: the frozen PD52 construction (PD57); the harness does not invent a variant.
10. **Primary test**: the frozen Holm test; `m` is an outcome and is recorded per campaign.
11. **Seed**: per campaign, from a frozen matched-null seed manifest (below); the same seed drives
    the proposal draw and the permutation stream.
12. **The critic**: the scripted critic (deterministic, the four frozen checks) for the bound; the
    LLM critic is a recorded sensitivity, not the bound (the residual gap, §12).
13. **The feedback payload**: the same discovery-only summaries the real campaigns expose
    (missingness, exposure, costs, the fixed scorecard, rejection reasons), so [G p.25]'s "feedback
    frequency and content are part of the search algorithm" is matched as far as a scripted draw
    can match it.

### 7.4 The seed discipline

- A **new frozen seed manifest** for the matched block (`SEED-P1-NULL-MATCH-0001`), drawn after the
  harness's procedure freeze ([G p.25]: "Separate calibration seeds from certification seeds … Then
  evaluate untouched certification seeds"). It is disjoint from the 0C calibration/certification
  blocks (`SEED-0C-CERT-0001`, sha256 `8027ad77…`) and from Phase 1's declared seed (20261016).
- **400 certification seeds**, 100 per design, in a declared arithmetic progression (the C6-A3
  pattern; the exact progression is a proposed default, §15).
- **A separate slice block** (2 campaigns per design, proposed default) for the [G p.32] measured
  slice; slice seeds are never counted in the bound (PD39).
- The campaign seed is recorded in `seed_block` with `provenance: manifest_verified`; the record
  carries the manifest id, freeze instant and sha256. A rerun with the same manifest reproduces the
  draw; a different manifest refuses.

### 7.5 The matched draw's limits (stated, not hidden)

The realized LLM draw is **not reproducible** (D150: both vendors ignore the seed; the records carry
`proposer_seed_reason: provider_accepts_no_seed_parameter`) and its proposal sources were **not
persisted** (§2.3). The scripted matched draw therefore reproduces the **shape** (families,
variants, windows, rounds, counts, neighborhood slots), not the LLM's conditional distribution. The
residual gap is in §12; a live-LLM replication (400 campaigns, ~$9–10 at the measured $0.023 per
campaign) can be recorded as a **sensitivity**, but it cannot be the reproducible bound.

---

## 8. The world and identity plan

### 8.1 The world sizes and the IO options

Measured: **174.0 MB per W-RD-shaped world directory** (five M2 tables + `accounting.json`; probe).
The real campaigns each wrote
their own directory (0009 and 0012 are byte-identical in size and share the world digest), so the
current path's world-per-campaign cost is 174 MB. Options for the matched run:

| Option | Disk | Cost | Identity consequence |
|---|---|---|---|
| A world directory per campaign (the current P2 path) | 400 x 174.0 MB = **69.6 GB** (the brief's 135.6 GB used 339 MB; corrected) | 400 builds + 400 x 16.7 s loads | Each campaign's world is its own directory; the receipt's `world_root` differs; the tables hash would be the same for ZE/XS/BL (the transform is not in the tables) |
| Regenerate deterministically per campaign | transient ~174 MB x concurrent campaigns | 400 builds (minutes each) | The world digest can be identical; the build provenance must be recorded; high CPU/IO |
| **One immutable table root per tape, shared read-only** | **2 x 174.0 MB = 0.35 GB** (the base root shared by ZE/XS/BL; FN differs only in funding; the transforms are manifest-level) + 4 small manifest files | 1 base build + 1 funding override | The world id + manifest hash + transform identify the campaign; `world_root` is the shared root; the receipt records the shared-root mode and the base identity |

**Chosen: the shared read-only root.** The world is a pure function of the frozen releases; the
transform is a declared manifest property, not a table; the campaign's identity is
`(base_world, transform, seed)`, not the directory path. The root is built once, written once,
verified against the W-RD tables hash (ZE/XS/BL) or the declared funding override (FN), and then
opened read-only by every campaign. This is the "stream one immutable null world" option with the
identity made explicit; it is not a silent shrink of the world shape.

### 8.2 The shared root layout

```
data/reports/phase1/nullmatch/
  worlds/
    W-RD-M-BASE/{bars_daily.csv,bars_hourly.csv,funding.csv,hourly_mark_bars.csv,universe_member.csv,
                 accounting.json}      # shared by ZE/XS/BL; tables_hash = W-RD's 75e2ac1f…
    W-RD-M-FN/{...}                   # the same five tables, funding rate column identically 0
  manifests/
    W-RD-M-ZE.json, W-RD-M-XS.json, W-RD-M-BL.json, W-RD-M-FN.json   # the null manifests
  <campaign_id>/
    record.json
    arrays/<campaign_id>/*.parquet
  nullmatch.json               # the aggregate (bounds, coverage, identities, digests)
  seeds/manifest.json          # the frozen seed manifest (or its id + sha256 reference)
  registry.sqlite              # the dedicated registry (or a path outside the report root)
```

The world roots are write-once; the harness opens them read-only after the build and records their
table hashes. The per-campaign directory holds only the record and the return arrays (~0.6 MB per
campaign; 400 x 0.6 MB = 0.24 GB).

### 8.3 The identity and the reuse guard

The campaign receipt and record carry:

```
world_identity = {
  base_world_id: "W-RD",
  base_tables_hash: "75e2ac1f…",            # W-RD's five tables
  matched_world_id: "W-RD-M-ZE",            # the null design
  construction: "within_date_score_permutation_v1" | "within_date_grouped_score_permutation_v1"
                 | "broken_link_diagnostic_v1" | "funding_zero_v1",
  construction_version: 1,
  signal_transform_seed: <int>,
  group_definition: null | "PB2 lagged-rank terciles within the day's eligible set",
  funding_override: null | "rate_identically_zero",
  tables_hash: "<the five tables' world_hash()>",
  manifest_sha256: "<the null manifest's canonical hash>",
  world_root: "<the shared root>",
  root_mode: "shared_read_only"
}
```

- The **tables hash** for ZE/XS/BL is W-RD's `75e2ac1f…`; for FN it is the funding-override hash.
  The **manifest hash** differs per design and per transform seed, so the identity is distinct even
  when the tables are identical.
- The **reuse guard** (`RegistryPriorEvaluations`, `specs/p2_design.md` §15) compares the input
  identity (sources, five release digests, world id, world hash). A null campaign's world id/hash
  and manifest differ from W-RD's, so a real campaign's prior evaluation cannot be reused by a null
  campaign and vice versa. A named test exercises both directions.
- The **panel cache** key is the world digest; ZE/XS/BL share the panel cache (the panel is the raw
  feature panel, transform-independent); FN's funding override may change no panel feature, but its
  own world digest keys its cache. A hit never serves a cross-transform evaluation result, because
  the evaluation result is not cached under the panel key (the panel is; the trial result is the
  pipeline's).

### 8.4 The world build

1. **The base build**: the P2 site's real build (`specs/p2_design.md` §4, §17) over the frozen
   releases, read-only; write the five M2 tables to the shared root; verify the byte counts and the
   `world_hash` against W-RD's recorded `75e2ac1f…`; record the source manifest digests, the
   `code_commit`, the build command and the row counts. This is one build, not 400. The build's
   wall time is not in the existing records (the real world was built per campaign); the design
   requires a **measured build on the slice** before the full run ([G p.32]).
2. **The FN override**: copy the base's five tables; set the `funding.csv` `rate` column to `0` for
   every row (the certified branch 1, D148); keep the settlement marks and the D86 alternative; write
   the FN root; verify that only `funding.csv` differs from the base and that the rate column is
   exactly `0`; record the override in the manifest.
3. **The manifests**: for each design, the null `world_manifest.json` carries the base identity, the
   construction, the version, the transform seed policy, the group definition (XS), the funding
   override (FN), the shift parameters (BL), the `code_commit`, and the five table hashes. The
   manifest hash is the canonical JSON sha256.
4. **The world is never modified** after the build; a correction creates a new versioned root and a
   new manifest (the raw-snapshot immutability rule; [G p.26] append-only).

---

## 9. The compute budget

### 9.1 The measured anchors

| Anchor | Value | Source |
|---|---|---|
| P1-REAL-0009 campaign wall | 985.681978 s at 4 evaluation workers | record `runtime_cost` |
| P1-REAL-0009 evaluation work | 884.279479 s; 19 unique evaluations; 46.541025 s/evaluation | record |
| P1-REAL-0012 campaign wall | 300.761456 s at 4 evaluation workers | record |
| P1-REAL-0012 evaluation work | 221.249353 s; 6 unique evaluations; 36.874892 s/evaluation | record |
| Panel build (cached world) | 2.0 s (a hit) | both records |
| World table load | 16.7 s (probe) | §17 |
| Primary test, 10,000 repetitions | ~25.9 s for the test (D164's measured before/after) | D164 |
| D162/D164 value-preserving fixes | 22x on a full evaluation; the primary test 86 h -> 26 s | D162/D164 |

### 9.2 A null campaign's cost

The matched draw's evaluation count is the realized shape (19 evaluations for a 0009-like campaign;
6 for 0012-like), not the 1,000 ceiling. The null campaign pays:

- the evaluation work: ~19 x 46.5 s = 884 s (0009 shape) or ~6 x 36.9 s = 221 s (0012 shape);
- the world load: 16.7 s (or less on a warm page cache);
- the primary test: ~26 s per campaign that reaches it (only covered campaigns);
- no LLM wall and no model cost with the scripted draw;
- the parent serial work (round orchestration, ledger, record): the observed non-evaluation
  residual is ~101 s (0009) / ~80 s (0012), of which the LLM calls are a part; a scripted draw
  reduces it, but the design keeps the measured residual as a conservative bound.

### 9.3 The 400-campaign estimate at 8 workers

Two execution modes bracket the answer; the harness's dispatcher choice selects one:

| Mode | 0009 shape | 0012 shape | Assumption |
|---|---|---|---|
| **Packed (campaign-level 8-way)**: 8 campaigns concurrently, 1 evaluation worker each; the parent writes the registry after each campaign returns (the C6 `_worker` pattern) | **13.7 h** (400 x 985.68 / 8) | **4.2 h** (400 x 300.76 / 8) | The campaign wall scales with 8-way concurrency; the serial parent fraction of one campaign overlaps the evaluations of the others. This is the D168 anchor. |
| **Campaigns serial, 8 evaluation workers inside each** (the current P2 path with an open registry: `workers_reason = registry_open_no_worker_touches_the_registry`) | **23.5 h** (400 x (884.28/8 + 101.40) / 3600) | **11.9 h** (400 x (221.25/8 + 79.51) / 3600) | The serial residual does not parallelize. |

The pure evaluation work is **98.3 worker-hours** for 400 x the 0009 shape (400 x 884.28 s), so no
8-worker schedule can finish below **12.3 h** of evaluation alone; 13.7 h is the D168 packed
estimate, and 23.5 h is the current-path upper end. Add:

- **World build**: one base build (unmeasured for the matched path; the C5 full-shape construction
  measured ~3 min per run; the P2 site build is the same archive read as the real world). The design
  requires a measured build on the slice; budget **minutes to ~1 h once**, not per campaign.
- **World load**: 400 x 16.7 s / 8 = 0.23 h if packed; the page cache makes the repeat loads
  cheaper. Already inside the campaign wall anchors if the load is counted there; the design keeps
  it explicit.
- **Model cost**: $0 with the scripted draw; ~$9.20 for a 400-campaign live-LLM sensitivity
  (400 x $0.023039, the 0009 measured campaign cost).
- **Disk**: 0.35 GB of table roots + 0.24 GB of records/arrays + the registry (< 1 GB).

**Route B total: ~14 h (packed, 0009 shape) to ~24 h (serial campaigns, 0009 shape); 4–12 h for the
0012 shape; plus the one-off build and the slice.** The design recommends the packed dispatcher
(the C6 phase pattern) and a measured slice before committing; it does not promise the lower number.

**Route A total**: the same certification 13.7–23.5 h + calibration 2.7–4.7 h + power 30.7–58.9 h
(at the 0009 shape) = **47–87 h** of compute, plus the world generation and the recertification
engineering. The 0012-shape ceiling is lower on the certification term but the power/calibration
terms are full-shape campaigns regardless.

**Route C**: zero compute; it blocks the promotion.

### 9.4 The acceptance's n (100 per design)

- **n = 100 per design, 400 campaigns.** PD41: the count is never reduced; only the per-campaign
  evaluation ceiling may shrink, uniformly and published.
- The smallest zero-promotion run whose CP bound is <= 5% is **n = 59**: the exact computed
  `1 - 0.05^(1/59)` = **0.049507609888226947… (4.9508%)**. It is **not used**: PD41 and D168 fix 100.
- 0/100 computes to **0.029513049607039934… (2.9513%)**, matching D146's rendered 0.0295130496070399.
- If a design records a promotion, the bound is computed from the observed count, not replaced by
  the zero-failure arithmetic ([G p.25]: "If a failure occurs, calculate the bound rather than
  treating the whole exercise as automatically passed or failed by intuition").

### 9.5 The measured slice ([G p.32], before the full run)

A pre-declared slice (proposed default: 2 campaigns per design, 8 total, separate slice seeds)
measures seconds/evaluation, memory peak, failed-job rate, world-load seconds and the realized
coverage on the matched worlds; it publishes the numbers before the full run. The slice is
calibration/debug, never counted in the bound (PD39). The full run's per-campaign usage is then
published beside the estimate ([G p.25], [G p.33]).

---

## 10. The registry and record plan

### 10.1 Per-campaign records (the certification's missing-record gap is not repeated)

Every campaign writes `record.json` through the existing `write_campaign_record` path (the P2 record
schema) plus the matched block:

```
null_match: {
  design, construction, construction_version, signal_transform_seed,
  group_definition, funding_override, shift_days_K, dependence_horizon_days,
  base_world_id, base_tables_hash, matched_world_id, tables_hash, manifest_sha256,
  world_root, root_mode
}
stage_coverage: {                    # this campaign's own coverage; the per-design 100 is aggregated
  reached_cost_screen, reached_neighborhood, neighborhood_slots,
  reached_primary_test, primary_test_m, promotions,
  stages: [the existing `stages` array]
}
seed_block: { block: "phase1_nullmatch", provenance: "manifest_verified",
              manifest_id, manifest_frozen_at, manifest_sha256, seed }
runtime_cost: { campaign_seconds, evaluation_seconds, seconds_per_evaluation,
                world_load_seconds, workers, model_cost_per_campaign }
promotion: { I_b, R_b, final_decision: null, final_decision_reason: "phase_1_nullmatch_control" }
```

The record's `design` is the matched design id (`W-RD-M-ZE` etc.); `world` is the matched world id;
the record never claims `real_panel` or the frozen four. The record carries the proposal sources
(the C1 `trial_specification` row) so the draw is replayable — the gap §2.3 names.

### 10.2 The campaign-id namespace

`P1-NULL-MATCH-<design>-<NNN>` with `<design> in {ZE, XS, BL, FN}` and `<NNN>` zero-padded
`001..100` (e.g. `P1-NULL-MATCH-ZE-001`). The id is unique in the dedicated registry; the record,
the arrays and the registry rows all carry it; it never collides with `P1-REAL-*` or the 0C ids.
The aggregate lists the 400 ids and their record digests.

### 10.3 The dedicated registry (the C1 choice)

**Recommendation: a dedicated registry**, `data/registry-nullmatch.sqlite`, created by the same
`aiquant.registry.sqlite_events.Registry` code (schema v3, the same append-only tables and
triggers), with the same campaign-receipt and attempt/array API.

Why not the real registry:

- The C1 registry is the real search's research memory ([G p.26]); 400 null campaigns would enter
  the real campaign-receipt namespace and the reuse memory's scan, with no benefit to the real
  search.
- The null evaluations must never be reused as real evaluations (and vice versa). The identity
  guard of §8.3 is the primary defence; a separate registry is defence in depth: a cross-registry
  read is impossible because the harness never opens the real registry.
- The append-only rules are the same code path, so the dedicated registry carries the same
  guarantees (no update/delete/replace; corrections are new rows; failed results kept; the
  campaign row before its attempts; the ledger budget per campaign id).

The real registry's counts stay unchanged; a named test asserts it (no new `campaign_receipt` rows
for the null ids, no null world id in the real receipts). The per-campaign records are the primary
artefact; the registry is the ledger. If the controller prefers one memory, the fallback is a
**distinct campaign-id namespace in the real registry** with the same identity guard and a reader
that excludes the namespace from the real search's reuse memory; the design note records the
trade-off, and the dedicated registry is the safer default.

### 10.4 The aggregate artifact

`nullmatch.json` (and a human-readable `nullmatch.md`) carries:

- the seed manifest id/hash and the 400 seeds' provenance;
- the world identities (base, matched, tables/manifest hashes, build command, `code_commit`);
- the per-design rows (`campaigns`, `failures`, exact CP bound, `stage_coverage`, `passes`,
  `coverage_nonzero`);
- the pooled row, **reported for information only** (PD38) and labelled "not a certification across
  independent worlds" (the designs share the tape; ZE and BL share the construction);
- the per-campaign record digests and the aggregate digest;
- the acceptance verdict (`cleared` / `not_cleared` / `fail_repair`) and the on-failure path
  ([G p.34] C2);
- the runtime/cost published beside the bound ([G p.25], [G p.33]) with the measured wall and the
  declared-estimate fields separated (the D149/C6-R16 lesson: a measured wall is not a
  byte-reproducible record field).

### 10.5 Determinism

The draw, the permutation stream, the world hashes, the record JSON and the aggregate JSON are
deterministic functions of the frozen inputs and the seed manifest. The timing fields are measured
and therefore not byte-stable; the aggregate's `records_sha256` is computed over the records with
the declared timing values (or a fixed injected clock for the determinism run), exactly as the
certification's record distinguished its declared estimate from the measured wall (C6-R16/D149).
Two runs on the same seeds must produce byte-identical records/aggregate modulo the measured wall;
the test asserts the digest over the timing-normalised bytes.

---

## 11. The acceptance criteria (pre-declared)

A matched run **clears** iff **all** of the following hold; otherwise the stated verdict applies:

| # | Criterion | Threshold / definition | Fail consequence |
|---|---|---|---|
| A1 | **Per-design bound** | For each of the four matched designs, the exact one-sided 95% Clopper-Pearson upper bound on the campaign false-promotion probability is **<= 0.05**; `failures = count(I_b = 1)`, `n = 100`; the bound is computed, never counted | Any design > 0.05: `fail_repair`; [G p.34] C2 (repair or retain a smaller certified budget, uniformly and published); no promotion claim |
| A2 | **Nonzero primary-test coverage** | For each design, **at least one campaign reached the frozen primary test** at the claimed depth (the stage machinery, the PD52 construction, the Holm test); the stage-coverage table is published | A zero-coverage design is **not cleared** (inconclusive about the primary test), regardless of its CP arithmetic; the run is repaired/extended with fresh seeds (PD41's count not reduced) or the construction is fixed |
| A3 | **The claimed depth is declared before the run** | The matched draw manifest declares the families (4), variants (2–3/family), rounds (up to 3), admission ceiling (20), evaluation ceiling (1,000), neighborhood target (5 slots/survivor) and the primary test | An undeclared or unreached depth is published as a match failure; the run does not clear |
| A4 | **Records complete** | 400 per-campaign records, each with the world identity, transform, seed, stage counts, promotion event and array pointers; no missing record | A missing record is a run failure (the certification's gap is not repeated) |
| A5 | **Reproducible** | Two runs on the same seed manifest produce byte-identical records/aggregate (timing-normalised) and the recorded world/table hashes | A mismatch is a run failure; no promotion claim |
| A6 | **Registry separation** | The null runs are in the dedicated registry; the real registry's counts and receipts are unchanged; a cross-world reuse attempt refuses | A contamination is a run failure |
| A7 | **No frozen-claim leakage** | The 0C bound reader refuses the matched four; the matched reader refuses the 0C four; the Phase-1 record cites the 2.95% only within its scope | A reader that mixes them is a defect; the aggregate is not a 0C certification |
| A8 | **On failure** | A1 or A2 failure triggers the [G p.34] C2 path and a new run with fresh seeds; the failed run and its results are kept | Never loosen a tolerance, never relabel a failed run, never cite it |

**The claimed depth** is the frozen pipeline's primary test reached by the matched draw, with the
campaign's `m` recorded (the realized 0009 `m=3`, 0012 `m=1`). The acceptance requires the **stage**
and a nonzero count, not a specific `m`; a design may publish its `m` distribution. A stronger
coverage floor (e.g. a minimum number of primary-test campaigns per design) is **not invented
here**: the mandatory floor is "nonzero" (D168); any stronger floor must be pre-registered in
`specs/calibration_spec.yaml` before the run (§15).

**The phase-gate rule**: until the matched run clears, **no Phase-1 promotion claim** may be made
(P3's shortlist freeze onward), the holdout stays sealed, and the Phase-1 record states the 2.95%
scope limitation as a floor (D168). The matched bound is cited as the Phase-1 procedure's error at
the realized operating point on W-RD's tape, not as a universal bound.

---

## 12. What the check cannot fix (the residual gaps)

1. **The bound is conditional on W-RD's realized tape.** The score permutation preserves the real
   return, funding, cost, eligibility and dependence structure, so the decision function's null
   distribution is measured on the realized volatility clustering, fat tails, regimes and
   cross-asset dependence of 2020-2024. That is the relevant Phase-1 environment, but it is not a
   bound under a different tape, a different market regime or a synthetic generator's dependence.
   The four designs share the tape (and ZE/BL share the construction), so their bounds are
   correlated; a pooled matched bound is information only, exactly as PD38 says for the 0C pooled
   row. The check answers "what would this procedure do on this tape if the scores had no relation
   to forward returns", not "what is the procedure's error on any tape".
2. **The proposer distribution is not reproduced.** The scripted matched draw reproduces the shape
   (families, variants, windows, rounds, counts), not the LLM's conditional proposal distribution;
   the LLM's proposal sources were not persisted, and the vendors ignore the seed (D150). If the
   LLM's proposals are more correlated, more redundant or differently family-balanced than the
   pre-registered draw, the procedure's error can differ. A live-LLM replication is a recorded
   sensitivity, not the reproducible bound. The harness closes the *recording* gap (it persists its
   own proposal sources) but not the *distribution* gap.
3. **The critic's distribution is not reproduced.** The scripted critic's four checks are
   deterministic; the LLM critic's `already_represented`/coherence verdicts vary. The frozen decision
   function, not the critic, promotes (PD54), so the bound's promotion event is still the frozen
   rule's; but the critic changes which proposals reach the screens. Same sensitivity treatment.
4. **The search's adaptivity is only partly matched.** The P2 loop re-asks the same request every
   round (no mid-campaign feedback, E-P2-9); the cross-campaign feedback payload exists after a
   campaign's budget. The matched draw exposes the same discovery summaries (PD55) but a scripted
   proposer does not adapt to them the way the LLM does. [G p.25]'s "feedback frequency and content
   are part of the search algorithm" is matched in content and frequency, not in the model's
   response.
5. **The structural channels are not nulled.** The PB2 eligibility ledger, the listing/delisting
   behaviour, the data outages and the venue mechanics are real and fixed; the matched null does not
   test eligibility/listing errors (the W-ACC/W-LK structural suites remain the 0C tests) and does
   not read the sealed holdout. The real tape's survivorship is part of the environment, not a
   variable.
6. **The primary test's own calibration is not replaced.** The matched null measures the whole
   procedure's promotion rate; the [G p.20] bootstrap's own null (centering the differential return
   process) remains the per-test mechanism. A zero-promotion matched run with nonzero coverage
   bounds the campaign error at the realized depth; it does not certify the primary test's
   per-candidate error beyond the observed family sizes, and a small coverage count gives a wide
   conditional bound on the primary test itself.
7. **The construction is a null for the score channel, not for the world.** If the real tape has a
   genuine edge that a different score would find, the matched null still measures the procedure's
   error for the scores it draws; it does not certify the absence of market edges. The funding
   design's zero-rate branch nulls the funding P&L channel; the ZE/XS/BL designs keep the real
   funding costs by design (matched environment), so a funding-family candidate's score is
   permutation-nulled while its funding cash flows are real.

---

## 13. Implementation plan (for the builder; **not done in this package**)

No harness code was written. The future package's layout:

| Module | Responsibility |
|---|---|
| `src/aiquant/phase1/matched_null.py` | The matched design index (`W-RD-M-ZE/XS/BL/FN`), the construction manifests, the permutation stream (an explicit seeded, recorded algorithm; no global RNG), the grouped-permutation definition, the funding override, the world identity; the matched bound/coverage reader (separate from the 0C reader) |
| `src/aiquant/phase1/matched_draw.py` | The pre-registered matched proposer/critic: the family/window/parameter grid, the per-campaign draw from the seed, the same request/response contract, the scripted critic, the feedback payload |
| `src/aiquant/phase1/matched_run.py` | The phase driver: the shared world roots, the campaign dispatcher (the C6 `_worker` pattern: workers return records, the parent writes the registry in declared order), the per-campaign records, the aggregate, the acceptance verdict |
| the evaluator hook | The optional `score_transform` between the score computation and the portfolio construction; `None` is byte-identical; a test re-verifies the pinned digests |
| `src/aiquant/phase1/cli.py` (or a new `make nullmatch`) | The command, the slice, the full run, the aggregate, the printouts |
| `tests/unit/phase1/test_matched_null.py` (+ others) | The acceptance-map tests of §16 |

Steps: (1) the world build + identity tests; (2) the transform hook + the certified-byte test;
(3) the matched draw + the shape test; (4) the records + registry + the reader tests; (5) the
slice; (6) the full run; (7) the aggregate + the Phase-1 record citation. The design package does
none of these.

---

## 14. Security and data-handling notes (the fullstack checklist, adapted; frontend N/A)

| Category | Check | Design response |
|---|---|---|
| Input validation | Every world table is parsed by the frozen M2 loader; the transform seed is an integer; the group definition is a closed enum; the funding override is a closed enum | The loader's region gate and validators; no raw string interpolation; no eval |
| Output safety | No secrets or API keys in records, logs or the aggregate; the live-LLM sensitivity reads keys from the environment only, never committed | The scripted draw is the default; no network |
| Access control | The world roots are read-only after the build; the harness never opens the real registry or the sealed holdout; every read is region-named | The C1/PD51 region gates; a path allowlist; a no-write test |
| Append-only | The dedicated registry uses the C1 triggers; a correction is a new row; a failed run is kept | The same `Registry` code; a migration-log row; no update/delete |
| Rate/cost | The Live-LLM sensitivity is off by default; the cost plan is priced before the run ([G p.29]) | The provider is injected only behind an explicit flag; the scripted draw costs nothing |
| Audit | Every campaign's seed, world identity, construction, stage counts and promotion event are recorded; the record digest is in the aggregate | The record + aggregate plan §10 |
| Raw snapshots | Never modified; the null worlds are derived copies with a recorded base | The shared root; the base hash check |
| Data license | The null run reads the frozen releases only; no new data acquisition | The P2 sources; the data-license register unchanged |

---

## 15. Proposed defaults to ratify (nothing here is guessed as a [G] number)

The following are design choices the source does not fix numerically; each is proposed for the
controller's ratification and, where numeric, must be entered in `specs/calibration_spec.yaml`
before the run (the project's no-invented-threshold rule):

| # | Proposed default | Basis |
|---|---|---|
| P1 | The XS group definition: **PB2 lagged-liquidity-rank terciles within the day's eligible set**; a group of <2 names is inert and recorded | [G p.24] "comparable liquidity/risk groups"; the exact grouping is not specified |
| P2 | The matched window grid: trend {7,14,30}; cross-sectional momentum {7,14,21,30,60}; reversal {2,5,7,14}; funding {7,14,30,60} | The observed variant-name suffixes in 0009/0012; all on the PD43 grid |
| P3 | The per-campaign draw: 2–3 variants/family, 8–12 proposals/round, up to 3 rounds | The realized 0009/0012 shape |
| P4 | The seed manifest: `SEED-P1-NULL-MATCH-0001`, 4 x 100 seeds in a declared arithmetic progression disjoint from the 0C blocks and Phase 1's declared seed | [G p.25] calibration/certification separation; PD39's C6-A3 pattern |
| P5 | The slice: 2 campaigns/design, separate slice seeds | [G p.32] measure on a slice; not a [G] count |
| P6 | The dedicated registry `data/registry-nullmatch.sqlite` (fallback: a distinct namespace in the real registry) | C1's append-only rules; the reuse-contamination risk |
| P7 | The scripted matched draw for the bound; a 400-campaign live-LLM sensitivity recorded separately | D150 non-reproducibility; [G p.25]'s recorded randomness |
| P8 | A stronger coverage floor than "nonzero", if the controller wants one, pre-registered in `specs/calibration_spec.yaml` | D168 requires nonzero; a floor is not invented here |
| P9 | The record's timing normalisation for the determinism digest | C6-R16/D149's estimate-vs-measured lesson |
| P10 | The dispatcher: the C6 `_worker` pattern (workers return records; the parent writes the ledger) to reach the packed 13.7 h estimate | C6 §8; [G p.32]'s cap-concurrent-workers rule |
| P11 | The BL shift `K = 61` days (= the longest declared window 60 + the 1-day holding horizon), so the signal day lies outside the label day's 60-day lookback; the frozen W-BL's K = 2 at fixture scale is the analogue | [G p.24] "Shift signals versus outcomes in calendar blocks beyond their dependence horizon"; the exact K is a proposed default |

---

## 16. Acceptance map (the future named tests)

| Obligation | Named test (future) |
|---|---|
| M1/M2 (same decision function, same depths; PD52/PD54/PD57) | `test_matched_campaign_runs_the_frozen_pipeline_to_the_primary_test`; `test_neighborhood_slots_are_five_per_survivor` |
| M3 (comparable world shape) | `test_matched_world_has_w_rd_decision_grid_and_cross_section` |
| M4 (complete null; the exact-zero lemma) | `test_score_permutation_expected_ic_is_exactly_zero`; `test_permutation_preserves_eligibility_and_masks`; `test_tape_tables_are_w_rd_byte_identical_for_ze_xs_bl` |
| M4 (funding branch 1) | `test_fn_funding_rate_is_identically_zero_and_marks_unchanged` |
| M5 (100/design) | `test_matched_campaign_count_is_100_per_design` |
| M6 (records/coverage) | `test_every_matched_campaign_record_is_persisted`; `test_stage_coverage_table_published` |
| M7 (acceptance) | `test_zero_coverage_design_is_not_cleared`; `test_bound_over_five_percent_triggers_repair_path` |
| M8 (matched budget) | `test_matched_budget_ceilings_equal_the_spec` |
| The transform's default path | `test_transform_none_path_reproduces_the_pinned_certified_digests` |
| Identity/reuse | `test_world_identity_includes_the_transform`; `test_cross_world_reuse_refuses` |
| Registry separation | `test_real_registry_is_untouched`; `test_matched_reader_refuses_the_frozen_four` |
| Determinism | `test_aggregate_regenerates_byte_identically` |
| Namespace | `test_campaign_ids_are_unique_and_namespaced` |
| No unauthorised writes | `test_harness_writes_only_under_the_declared_roots` |

---

## 17. Evidence: the feasibility probe

The probe (`/tmp/matched_null_probe/probe.py`, read-only w.r.t. the repo; run with
`uv run --quiet python -I /tmp/matched_null_probe/probe.py` from the worktree) verified:

1. W-RD's five M2 tables can be restricted to a small shape and reloaded through the project's
   region-gated `load_world_tables` (the shared-root mechanics at small scale):
   `small table bytes: 331,667`; `read+write seconds: 2.395`; `small load seconds: 0.026`.
2. The exact-zero permutation lemma on a real W-RD cross-section:
   `lemma day: 2020-03-31 -> 2020-04-01, group=('binance_usdm:BCHUSDT',
   'binance_usdm:BTCUSDT', 'binance_usdm:ETHUSDT')`;
   `expected permuted IC (exact): 0`; `realized unpermuted IC: 1`.
3. The frozen campaign path carries no signal-transform hook:
   `CampaignSite fields: [context, decisions, design, gate, manifest, return_days, root, seed, tables, world_id]`;
   `P2Site fields: [campaign_id, context, design, manifest, panel, root, seed, world_id]`;
   `run_p2_campaign params: [arrays_root, cache_dir, campaign_rounds, clock, config, cost_log,
   declared, provider, registry, reuse_prior_evaluations, seed_manifest, settings, site, summary,
   workers]` — no `signal_transform` in any of them.
4. The size/load anchors: `full W-RD world bytes: 174,040,986`; `full load seconds: 16.665`;
   `daily/hourly/funding/mark/member rows: 172714/342043/515990/515990/129174`.

The probe wrote only `/tmp/matched_null_probe/world_small`; it wrote nothing in the repository.

---

## 18. Files changed by this package

- `specs/matched_null_design.md` (this document). No code, no harness, no campaign, nothing under
  `data/**` or `reports/**`.
