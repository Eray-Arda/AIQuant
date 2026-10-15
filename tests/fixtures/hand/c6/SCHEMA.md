# C6 hand-fixture schema — the campaign record, calibration/certification seeds, the bound, the Gate C record and runtime/cost

`schema_version: 1`. Status: **fixtures authored by the independent fixture author (`quant-fixture-author`, the [G p.34] implementation-reviewer role); every reading marked `needs ratification` is the author's stated reading of an under-specified point and must be ratified by the controller or the builder's review before the procedure freezes.** No file under `src/` was read; no project code is imported anywhere in this directory; every value was derived by hand arithmetic (a `python3` `fractions`/`decimal` calculator) before any C6 code exists.

Purpose: a builder, tester or reviewer can read every expected value here, recheck it with a calculator, and know exactly which rule produced it — without guessing and without reading production code.

## 1. Source of truth

| Authority | What it fixes here |
|---|---|
| **[G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, physical pages 3, 25, 28, 32, 33, 34, 36 (footer marker "N / 39")** | **p.25** the campaign error event (`R_b`, `I_b`), candidate-level pass rates kept separate, FDP `V/max(R,1)` with known truth, power recorded separately, the 100-campaign rule, the one-sided 95% bound ≤ 5% and "calculate the bound", calibration vs certification seeds, "record model randomness, data-generator parameters and prompts", the power curve and "at least 80% recovery at the preregistered relevant effect, with a confidence interval", "scale only within tested limits", the Gate C sentence, "publish runtime and cost alongside error/power estimates"; **p.28** the pilot budget (20 hypotheses × ≤ 5 declared variants, 1,000-evaluation ceiling, the scheduler refusing), the feedback rule, the stopping rules and the shortlist of three families; **p.34** the gate ledger's C1/C2 rows with their decision-if-missing texts, the narrow-form exception fields and "put that exception on the report's first-page summary", "who signs what" (four roles) and "should seek an independent review before presenting strong performance claims"; **p.32** the measurement list ("evaluation seconds, memory peak, failed-job rate and model cost per campaign"), the memory sizing and "increase the trial budget only when throughput, storage and matched-budget null controls have all been demonstrated"; **p.33** Days 9-10 ("Estimate runtime for 100 matched-budget certification campaigns before committing a search budget"); **p.3** the correction this record discharges ("the fraction of all null trials passing is a per-trial false-positive rate … Page 25 makes that measurable"); **p.36** the enduring project rule |
| `docs/plan_phase0c.md` §6 C6 (the full definition), §6.0 rows **S19-S22, S27, S28, S29, S30, S33**, §7, §8, §9 | the per-campaign record field list, the bound computed per design, the power bullet, the Gate C record bullet, the runtime/cost discipline and the compute-budget guidance |
| `docs/plan_phase0c.md` §5 **PD38-PD41, PD46, PD49-PD52**; §5 for PD33/PD42/PD45 where cited | the frozen defaults this directory consumes: design roles and per-design decision, campaign counts, calibration/certification separation, the certified budget, MERNE and the strength grid, the promotion event, the power-cell rule, region scoping and the neighborhood |
| `docs/search_protocol.md` | the frozen decision function (stage table 0-7), the frozen family definition, "Not promotion", the bound paragraph and the worked promotion example, the [G p.35] field fill status, the threshold index |
| `specs/search_spec.yaml` (authored against DRAFT_v1; the C0b measured freeze landed as FROZEN_v1, canonical sha256 93b9348c33d730a332240d8e01bc9d8bbae20069cfba46c3cc028660b939272a, and the C5 re-issues superseded it: **now FROZEN_v4**, canonical sha256 00dde96a27ae61774cd01e514081f15f727ecd6a06419a88d380356ff7f0ca47; v2-v4 changed only `generator`, `metadata` and `unresolved` — every section quoted in these fixtures is unchanged) | the frozen parameter values quoted in these fixtures: `certification.*`, `seeds.*`, `nulls.*`, `promotion.*`, `power.*`, `merne.*`, `budget.*`, `proposer.*`, `costs.*`, `region_scoping.*` |
| `reports/gate_c/record_schema.json`, `reports/gate_c/README.md` | the Gate C record's fixed shape: the 21 required top-level fields, the two gate rows' const strings, the certification and power blocks, the sign-off and exception shapes, the S1..S33 evidence map and the determinism block |
| `tests/fixtures/hand/c4/05_binomial_bound.yaml` | the 0/1/2-in-100 bounds **and** the 0-of-400 pooled row: **referenced, never re-derived** |
| `tests/fixtures/hand/c5/00_worlds.yaml`, `c5/02_planted_edge.yaml` | the world ids, roles, seeds and tapes; the planted-edge `(2·A·m − 1)·c` net chain and the PD46 grid |
| `docs/decision_log.md` D134 (G13-4) | the sign-off convention: the record stays `awaiting_controller_signature` with the greppable `CONTROLLER-SIGNOFF-REQUIRED` marker and a null name/date |
| `docs/traceability.md` T168 / row C3 | the [G p.3] correction's discharge condition |

`[O]` is not used. **No number is invented**: every expected value is either derived from this directory's declared inputs by the arithmetic in its `derivation`, or is a frozen value quoted with its source ([G] page, `PDn`, or a spec row). Where a *measurement* would be needed, the value is `null` with a reason and only the definition, denominator and rule are pinned.

## 2. Files

| file | shows |
|---|---|
| `00_campaign_record.yaml` | the [G p.25] per-campaign record: the verbatim quotes, the 18-field list, and a two-campaign worked pocket (`C6-CAMP-0001` on `W-ZE` promotes one false candidate; `C6-CAMP-0002` on `W-XS` never reaches the primary test) with every stage count, the dedup arithmetic, the PD52 neighborhood slots-vs-distinct-evaluations case, the Holm margin arithmetic and the family-size sensitivity, candidate-level pass rates (with the zero-denominator nulls), the promotion event `R_b`/`I_b`, the FDP/FDR construction (`V/max(R,1)`, the [G p.25] average vs the pooled ratio, and a declared mixed-truth example) and the runtime/cost fields typed as measured-only |
| `01_seeds_calibration_power.yaml` | the PD39 seed manifest: the full 4-design × (20, 100) block shape as arithmetic progressions, the disjointness identity, the reused-seed invalidation, the canonical JSON + SHA-256 of a small hand-built manifest, the PD49 calibration margin (every candidate reading of "the bound has margin", with the 13.9108% > 5% disagreement escalated) and the PD50 power cells (grid, the `(2·A·m − k)·c` net chain per cell, the pass rule, its exact decision boundary at 100 runs, and one fully worked CI exemplar) |
| `02_bound_per_design.yaml` | the bound rule ("computed not counted"), the three c4 reference rows with their decisions, eight newly derived `(k, n)` rows each with a bracket check, the passing band in 100, and the worked per-design-vs-pooled case (two designs where the pool would pass and a design fails; plus PD38's own 2/400-vs-2/100 sentence) |
| `03_gate_c_record.yaml` | the worked Gate C record: all 21 required fields, both [G p.34] gate rows verbatim, the per-design certification and pooled blocks, the 10 power cells with their CIs, `campaigns_reaching_primary_test` as a derived sum, the certified budget, the exceptions rule and its narrow-form shape, the four unsigned sign-off rows, the limitations, the 33-row S-item evidence map, the determinism block over two declared stand-in objects, the [G p.3] discharge, 12 content assertions and two schema-expressiveness findings |
| `04_runtime_and_cost.yaml` | the [G p.25, 32] fields (all null + reason), the [G p.32] 337 MB figure checked against its own inputs, and the [G p.33] Days-9-10 extrapolation discipline on a tiny declared slice: the 3-stage estimate, the wrong 100-campaign estimate and the 14.8× gap, the ceiling case and the five rules |
| `verify_oracle.py` | INDEPENDENT re-derivation of everything above: stdlib + PyYAML + `fractions`/`decimal` only, imports no project code. `python3 tests/fixtures/hand/c6/verify_oracle.py` (exit 0 = ALL AGREE) |
| `MANIFEST.sha256` | SHA-256 of every file in this directory except the manifest itself |

Run inside this directory: `shasum -a 256 -c MANIFEST.sha256`. Fixtures are generated once and never edited by hand to make a test pass; a suspected defect goes back to the fixture author for a documented re-derivation.

`make oracles` wiring for `c6/` is **not** added by this work package (the orchestrator owns `Makefile`); `docs/plan_phase0c.md` §8 anticipates the `c*/` manifest and oracle lines, and this directory is ready for them.

## 3. Encoding rules

- UTF-8 YAML, safe subset. Dates and instants are quoted strings; no loader builds date or datetime objects.
- **Numbers.** An integral value is a quoted integer string. A non-integral rational is its exact reduced fraction as a string (`"1/20"`, `"-3"`). A computed irrational (a Clopper–Pearson bound) is a decimal string with a `derivation` naming the equation solved and, wherever the root needs confirming, a `bracket_check` showing the tail probability at a lower and an upper trial value straddling 0.05. **No YAML float exists anywhere in this directory.**
- **Missing is never zero.** A value that does not exist is `null` with a sibling reason (`C0B_MEASURED_not_available`, `no_llm_in_0c`, `measured_only_no_campaign_run_exists_in_0c`, `no_candidate_reached_the_stage`, `no_failure_in_this_campaign`, `final_decision_is_phase_1_only`, `deterministic_scripted_proposer_no_rng`). A campaign that did not reach a stage, a field that is Phase-1-only and a rate over an empty denominator are three different facts.
- **Placeholders.** Where the record *must* carry a digest-shaped string and the fixture cannot supply one, the value is the literal placeholder with a sibling `*_value_status: exemplar_placeholder_not_a_digest`. The two kinds of "no value" never share a field (see `00_campaign_record.yaml` `placeholder_conventions`).
- **Derivations.** Every expected value sits in a `values:` map with a parallel `derivations:` map holding the same keys, step by step, naming earlier quantities. The oracle's `derivations_complete` walker asserts the two key sets are identical, that no derivation is empty, and that no derivation exists without a value.
- **Declared exemplar inputs.** The counts of the two worked campaigns, the certification failure counts, the recovery counts and the slice measurement are DECLARED inputs of hypothetical runs (the `docs/search_protocol.md` worked-example pattern: "illustrative data; the arithmetic is exact"). They exist so the *arithmetic* can be checked; they are never measurements, and each site says so.
- Every file's expected values depend on the readings in §6. A test built on these fixtures proves conformance to those readings; it does not by itself prove the readings.

## 4. Oracle method and tolerances

`verify_oracle.py` re-derives every expected value by an independent path:

- **Clopper–Pearson from scratch**: `tail_le`/`tail_ge` as exact-integer-coefficient binomial sums evaluated at 50-digit `Decimal` precision, with `cp_upper` bisecting `P(X ≤ k; n, p) = 0.05` and `cp_lower` bisecting `P(X ≥ k; n, p) = 0.05`. No scipy, no project code.
- **Exact fractions** wherever the fixture claims exactness: the stage arithmetic, the Holm thresholds and adjusted p-values, the pass rates, the FDP/FDR averages, the selection-seed and campaign-count identities, the runtime multiplications.
- **Canonical hashes** rebuilt from the declared mappings: `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`, then SHA-256, then compared with the pinned digest **and** the pinned byte length.
- **Tolerances**: stored decimal strings of computed values compare with `abs(diff) <= 1e-12`, a percentage with `<= 1e-3`, and the hours strings (stored to 10 decimals) against their exact fractions with `<= 1e-9`. Any mismatch fails the run.
- **Bracket checks** are re-evaluated on both sides and asserted to straddle 0.05, with the root inside the bracket.
- **No NaN**: the walker asserts no expected value is a float NaN anywhere; undefined values are `null` with a reason.
- The record's required-field set, its const strings and the S1..S33 row set are asserted against `reports/gate_c/record_schema.json`'s requirements as transcribed in the fixture (C6 does not read the schema file at run time: the fixture is the checked artefact).

## 5. What each file is guarded against

| file | the oracle fails if |
|---|---|
| `00` | a stage count stops adding up, a duplicate stops being an attempt, a zero-denominator rate becomes `0`, `I_b` disagrees with `R_b`, the FDR average is replaced by the pooled ratio, or a runtime field gains a value |
| `01` | a seed block's `last` stops matching `first + (count−1)·step`, the blocks overlap, the union identity breaks, the canonical manifest drifts in any field, a calibration bound is misread as passing, or the power grid stops covering 5 strengths × 2 horizons |
| `02` | a bound stops satisfying its own bracket, a decision flips at 0.05, or the pooled pass stops coexisting with the per-design failure |
| `03` | a required record field is missing, a [G p.34] const string drifts, a sign-off row gains a name, the S-item set stops being S1..S33, or bit-identity is reported without `content_assertions_passed` |
| `04` | the extrapolation leaves out the calibration or power stage, the hours stop matching the seconds, or the understatement factor stops equalling 14.8 |

## 6. Readings needing ratification

| # | File | Reading |
|---|---|---|
| C6-R1 | 00 | the campaign-level error and the candidate-level pass rates use different denominators and are reported side by side (stated by [G p.25]; no ratification needed) |
| C6-R2 | 00 | the mixed-world FDP needs a per-candidate truth label; the c5 planted-edge world declares a plant but no per-candidate truth vector, so the fixture declares one as an input |
| C6-R3 | 00, 04 | `failed_job_rate = failed evaluations / attempted evaluations`, attempted counting every distinct specification the scheduler ran (neighborhood evaluations included) |
| C6-R4 | 00 | the PD52 neighborhood cap (≤ 8 variants per candidate) is counted over declared VARIANT SLOTS, while the evaluations actually run are deduplicated by canonical hash |
| C6-R5 | 01 | the pass rule applies to the 1× MERNE cells only; PD50 names "weaker cells" as informational and leaves the stronger cells unnamed |
| C6-R6 | 04 | the published runtime uses the REALIZED per-campaign evaluation count and is therefore refreshable after certification; the guide does not say whether the published figure is the projection, the measurement, or both |
| C6-R7 | 04 | the [G p.33] literal ("100 matched-budget certification campaigns") and the plan §9 scope (4 designs × 100 + calibration + power) are both published with their source labels |

## 7. Ambiguities, findings and escalations (reported, never silently resolved)

| # | Where | Item |
|---|---|---|
| C6-A1 | `01` | **PD49's "the bound has margin" names no quantity, and the candidate quantities disagree**: the 0-of-20 calibration bound is 13.9108% and EXCEEDS the 5% ceiling, while 0-of-80 pooled is 3.6754% and the certification 0-of-100 is 2.9513%. The fixture pins every reading and the exact disagreement; the controller states which one PD49 means. |
| C6-A2 | `01` | **The PD50 CI floor is not falsifiable at 100 runs**: the point rule already requires k ≥ 80 and LB(80) = 0.7227997503290864 > 0.65, so `ci_lower ≥ 0.65` can only bind at k ∈ {74..79}, which the point rule already fails. PD50's stated purpose for the floor is "the floor keeps the gate falsifiable". |
| C6-A3 | `01` | **CLOSED by C0b.** [G p.25]/PD39 fix the separation and the counts but not who draws, from what space, or how the draw is evidenced as after the freeze; C0b froze `specs/search_spec.yaml` `seeds.certification_draw_procedure` (the leaf cites this finding), the declared blocks are exactly that procedure's output (first_seed 100000, +i·1000 per design in `nulls.principal_designs` order, calibration/certification separated by +100000, counts 20/100, step 1), and the drawn manifest's identity is pinned by `seeds.certification_manifest_id` / `_frozen_at` / `_sha256`. |
| C6-A4 | `02` | the pooled bound is computed over the **pooled counts** (sum the failures, sum the campaigns) — what PD38's "2/400" implies — not as an average of per-design bounds; stated so it is not silently re-interpreted. |
| C6-A5 | `03` | **`record_schema.json`'s `sign_offs` cannot express the G13-4 convention**: the schema requires `name` (minLength 1) and `date` (YYYY-MM-DD), while D134/`gate_a` require the `CONTROLLER-SIGNOFF-REQUIRED` marker with a **null** signer and date. A real record cannot satisfy both literals. Controller decision needed. |
| C6-A6 | `03` | `record_schema.json`'s `partition_lock.market_data_cutoff` / `first_discovery_date` / `coverage_evidence_digest` must be plain strings (the digest a 64-hex pattern), so the C0a draft's `C0B-MEASURED` no-value state could not be expressed as a record field; harmless because the record is written after the lock, and **now moot**: C0b froze the three values and `03`'s exemplar carries them (`2026-09-30`, `2020-01-01`, the `a961e63b…` coverage digest). |
| C6-A7 | `03` | the four `E1`-`E5` exceptions open in Phase 0A are not in the Gate C record's scope, but D134's precedent put the 0A record's *record-local* limitations on page one too; whether 0C carries 0A's open exceptions into the Gate C first page is not stated by the plan and is not asserted here (`exceptions` is empty with the rule pinned). |

## 8. Mutation probes (evidence the oracle has teeth)

`verify_oracle.py` exits non-zero on any disagreement. Ten deliberate one-line mutations were applied to a **throwaway copy** of this directory (kept outside the repository, the c2/c3/c5 precedent), each with the copy's `MANIFEST.sha256` regenerated so the manifest guard is not what trips; every one was detected (exit 1) and the unmutated copy agreed (`exit=0`, `865 checks, ALL AGREE`) in the same session. The mutations are recorded so a reviewer can re-apply them.

| probe | mutation | result |
|---|---|---|
| baseline | none | `exit=0  865 checks, 0 failures  ALL AGREE` |
| `ib_flip` | `00` `C6-CAMP-0001` `promotion.I_b` `1` → `0` | `exit=1  2 failures` |
| `fdr_pooled` | `00` `fdp_fdr.mixed_truth_example.values.fdr_average_of_fdp` `1/3` → `1/4` | `exit=1  2 failures` |
| `stage_sum` | `00` `cost_screen.passed` `1` → `2` | `exit=1  1 failure` |
| `zero_rate_becomes_zero` | `00` `C6-CAMP-0002` `neighborhood_study` `rate: null` → `'0/0'` | `exit=1  1 failure` |
| `seed_overlap` | `01` `disjointness.values.calibration_max` `103019` → `203019` (overlap) | `exit=1  2 failures` |
| `manifest_digest` | `01` `small_hand_built_manifest.values.manifest_sha256` last hex digit `f` → `e` | `exit=1  1 failure` |
| `power_boundary` | `01` `smallest_k_with_lb_at_least_0_65` `74` → `73` | `exit=1  1 failure` |
| `design_bound` | `02` `two_design_case.pooled.bound` `0.0311425994140837` → `0.05` (a "pass" that is not computed) | `exit=1  2 failures` |
| `signoff_named` | `03` `sign_offs[0].name` `null` → `'someone'` | `exit=1  1 failure` |
| `runtime_wrong_scope` | `04` `total.units` `1480` → `100` (the 100-campaign estimate) | `exit=1  1 failure` |

Lint: the repo-wide `uv run ruff check .` and `uv run ruff format --check .` are green; `pyproject.toml` deliberately excludes `tests/fixtures/hand/*/verify_oracle.py` from ruff (D46: the oracle is manifest-locked and must not be rewritten — `make check` runs it instead), so this script is never reformatted by a fixer.

## 9. Manifest procedure

`MANIFEST.sha256` lists the SHA-256 of every file in this directory except the manifest itself, in filename order, in the standard `sha256sum` format (two spaces between hash and filename). After any edit: regenerate the hash of every changed file, then `shasum -a 256 -c MANIFEST.sha256` from inside the directory must print `OK` for every file. `MANIFEST.sha256` itself is not hashed (house convention, unchanged from the other hand-fixture directories).
