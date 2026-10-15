# C4 hand-fixture schema — 0C statistics: PSR/DSR, PBO, CPCV, block bootstrap, the primary test

`schema_version: 1`. Status: **fixtures authored by the independent fixture author (`quant-fixture-author`, [G p.34] role table); every reading below marked `needs ratification` is the author's stated reading of an under-specified point and must be ratified by the builder's review before code freezes.**

Purpose: a builder, tester or reviewer can read every expected value in this directory, recheck it with a calculator, and know exactly which rule produced it — without reading any production code and without guessing.

## 1. Source of truth

| Authority | What it fixes here |
|---|---|
| [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, **physical pages 20, 22 and 23** (footer marker "N / 39"); page 25 and page 34 for the campaign bound and the gate ledger | p.20: bootstrap as an implementation protocol (synchronized calendar blocks, 7/14/30, 1,000/10,000, seed, the two operations, the 0.001 MC SE, "many resampled paths are not new years"); p.21: purging, the 1% embargo heuristic; p.22: walk-forward/CPCV/PBO (15 splits/5 paths, 8→16 blocks, ties at the median, PBO unavailable); p.23: the PSR/DSR formulas, undefined cases, the declared-benchmark variant, the family-wise primary test, Holm, t>2 as context; p.25: the one-sided 95% binomial bound and "calculate the bound"; p.34: the C2/Gate-C ledger rows |
| `docs/plan_phase0c.md` §6.0 (rows S4, S11–S16, S20), **§6 C4**, §7 | the C4 acceptance list: the facts-table seeds re-derived, the non-normal case, the declared-benchmark case, every undefined case, the 8-block PBO matrix with a known pattern and a tie, CPCV membership/removed rows/embargo, the bootstrap p-value and CI with a tolerance band, and the bound values |
| `specs/search_spec.yaml` (authored against `DRAFT_v1`; now `FROZEN_v4` — the C0b freeze landed as `FROZEN_v1` and the C5 re-issues superseded it; v2-v4 changed only `generator.fitted_vector`, `metadata` and `unresolved`, so the cited leaves are unchanged) | the frozen parameter values quoted in these fixtures: bootstrap 7/14/30 and 1,000/10,000, percentile CI, MC SE printed; PBO 8 blocks/70, 16 only if blocks ≥ 90 days, ties at the median, unavailable never zero, warning gate 0.20; CPCV 6×2 = 15 splits/5 paths, groups ≥ 6 months, IQR dispersion; DSR sensitivity thresholds; primary test one-sided 0.05, Holm, family definition, no switching; certification `campaign_error_upper_95_max: 0.05`, `final_bootstrap_repetitions: 10000`, `bound_method`, `decided_per_design` |
| `specs/search_spec.yaml` PD ids | PD31 (purge/embargo), PD33 (primary test), PD34 (PBO), PD35 (CPCV), PD36 (DSR counts), PD37 (bootstrap), PD38 (per-design decision), PD49 (promotion) quoted where used |

`[O]` (the original report) is not used. No number in this directory is invented: every one is either derived from the fixture's own inputs by the arithmetic shown in its `derivation` field, or is a frozen value quoted with its source ([G] page or the section-5/PD label).

**C4's bootstrap is a different procedure from WP12's monthly reconciliation bootstrap.** D118's reading (seed 20261012, the enumerated 49-resample case, the percentile index rule `floor(q·n_valid)`) pins the **WP12 reconciliation** bootstrap; C4's block bootstrap applies [G p.20]/PD37 to a daily-return matrix and pins its own semantics in `04_bootstrap.yaml` (`algorithm_semantics`). The two share only the general percentile/index convention.

## 2. Files

| file | shows |
|---|---|
| `01_psr_dsr.yaml` | the [G p.23] formulas transcribed literally; the facts-table seeds `PSR(0) = 0.9429868610` and `s0 = 0.5061205786` re-derived (with the trial-Sharpe distribution assumption stated); a non-normal case; the single-trial declared-benchmark case; the DSR sensitivity over N; and 10 refusal rows covering the closed reason list |
| `02_pbo.yaml` | the Bailey et al. procedure on a hand-built 8-block, 4-candidate family with a known overfitting pattern (PBO = 1), a clean family (PBO = 0), the conservative tie handling with its exemplar splits and its 12-row signature enumeration, the mutation reference for the optimistic tie rule, and 3 unavailable cases |
| `03_cpcv.yaml` | PD35's 6×2 CPCV on a 36-row tiny calendar: the 15 splits with group membership, test rows, maximal segments, purge rows, embargo rows, removed rows and training counts; the five combinatorial paths; the path median/IQR/worst |
| `04_bootstrap.yaml` | the synchronized-calendar moving-block bootstrap: algorithm semantics; the fully enumerated 13-row/49-resample case (multiplicity table, expectation, variance); the null-centered p-value case and the observed-process percentile CI case; the 16-resample 2-series synchronization table; the Monte-Carlo standard error |
| `05_binomial_bound.yaml` | the exact one-sided 95% Clopper–Pearson upper bounds 2.9513% / 4.6560% / 6.1619% for 0/1/2 failures in 100, with closed-form polynomials, bracket checks and the gate verdicts; the pooled-400 row (0.7461%) |
| `06_primary_test.yaml` | the declared primary test: the hand-built differential series, the fully enumerated null-centered p-values (1/50 and 29/50), the Holm step-down and adjusted p-values, the outcome rows, the t-statistics as context and the dependence report |
| `verify_oracle.py` | independent re-derivation of everything above: stdlib + PyYAML + `fractions`/`decimal` only, imports no project code, exits non-zero on any disagreement |
| `MANIFEST.sha256` | SHA-256 of every file in this directory except the manifest itself |

Run: `python3 tests/fixtures/hand/c4/verify_oracle.py` (exit 0 = ALL AGREE) and, inside this directory, `shasum -a 256 -c MANIFEST.sha256` (macOS).

`make oracles` wiring for `c4/` is **not** added by this work package: the C4 brief reserves `Makefile` for the orchestrator. `docs/plan_phase0c.md` §8 anticipates the `c*/` manifest and oracle lines when the first 0C fixtures land; this directory is ready for them.

## 3. Encoding rules

- UTF-8 YAML, safe subset. Dates are quoted strings; no loader builds date objects.
- **Numbers.** An integral value is a quoted integer string (`"252"`). A non-integral rational is its **exact reduced fraction** as a string (`"1/50"`, `"419/546"`), or a decimal string where it is exactly representable (`"0.02"`). Compare on the fraction, never on a float.
- **Transcendental values** (Phi, PhiInv, square roots of non-squares) are mappings `{decimal: "<15+ significant digits>", decimal_is_exact: false}`; a square root also carries `exact_square` (the exact rational under the root) so a calculator can recheck it.
- **Missing / undefined** is `null`, always with a parallel `reason` from the closed list in `01_psr_dsr.yaml` (`refusal_reasons.closed_list`) or the per-file unavailable reasons. Missing is never zero and a missing result is never a passing probability ([G p.23]).
- **Derivations.** Every expected value carries a `derivation:` string showing the arithmetic step by step with the earlier quantities named. The oracle asserts that every expected value has a derivation.
- Every file's expected values depend on the readings in section 5. A test built on these fixtures proves conformance to those readings; it does not by itself prove the readings.

## 4. Oracle method and tolerances

`verify_oracle.py` re-derives every expected value by an independent path:

- **Its own normal CDF**: `Phi(x) = 0.5 * (1 + erf(x / sqrt(2)))` via the C-library `erf`; the **inverse** is a bisection on `Phi` over `[-12, 12]` to an absolute width of 1e-15. No scipy, no project code.
- **Exact fractions** wherever the fixture claims exactness: matrix sums, resample multiplicities, p-value counts, ranks, quantile order statistics, the Holm arithmetic — all in `fractions.Fraction`, compared exactly.
- **Tolerances**: stored decimal strings of transcendental values compare with `abs(diff) <= 1e-12` (or relative 1e-9 for values below 1e-6); the two-parameter binomial bounds are re-solved by bisection in `decimal` at 50-digit precision and compared to the stored bounds with `abs(diff) <= 1e-12`; the CLT cross-check numbers compare at `abs(diff) <= 1e-9`. Any mismatch fails the run.
- **No NaN**: the walker asserts no expected value is a float NaN anywhere; undefined values are `null` with a reason.

## 5. Readings needing ratification

| # | File | Reading |
|---|---|---|
| R1 | 01 | `T < 4` refuses as `too_few_observations`; `T = 4` is the first defined row (a kurtosis is not estimable below 4 observations) |
| R2 | 01 | `g4 < 1` refuses as `unstable_moments` (a moment no finite-variance distribution has), not as a denominator failure |
| R3 | 01 | the closed refusal list adds `dsr_requires_n_gt_1` ([G p.23] N > 1) and `missing_input` ([G p.23] "a missing result must not become a passing probability") to the four [G p.23] categories |
| R4 | 01 | the DSR *value* seed pins the selected trial to the PSR seed trial (s = 0.1, T = 252, g3 = 0, g4 = 3); the facts table pins only `s0` |
| R5 | 02 | the conservative tie handling: within the tie group the selected candidate takes the average rank `n_better + (t+1)/2`, `omega = rank/(N+1)`, and an event counts when `omega >= 1/2` (ties at the median count on the overfit side) |
| R6 | 02 | the rank orientation is stated explicitly (`omega` near 1 = poor OOS); presentations with the opposite orientation give the same PBO value |
| R7 | 02 | the unavailable reason labels (`matrix_incomplete`, `common_calendar_below_8_blocks`, `insufficient_common_overlap`) are fixture-local; the [G p.22] rule is "unavailable, never zero" |
| R8 | 03 | a maximal test segment is "the test block" for the embargo; purge and embargo are computed per edge and coincide on this one-decision-per-day calendar (`max(1, ceil(0.01 * 6)) = 1` row) |
| R9 | 03 | the five paths are the five perfect matchings of a round-robin 1-factorization of the 6 groups; the labeling is a choice, the covering property is the checked content |
| R10 | 03 | the per-path metric definition is not in [G]; the fixture consumes five given metrics and pins only the PD35 reporting arithmetic (median, IQR via `floor(q*n)`, worst) |
| R11 | 04 | C4's bootstrap semantics: `K = n - L + 1` starts, one `randrange(K)` draw per block, `ceil(n/L)` blocks per resample, concatenate-then-truncate, resample-then-block draw order, one start sequence per resample applied to every matrix column |
| R12 | 04 | the one-sided p-value estimator is the add-one form `(1 + count)/(B + 1)`; the plain-frequency alternative `count/B` is recorded as the mutation reference |
| R13 | 04 | the percentile index rule is `floor(q * n_valid)`, 0-based on the ascending valid list (same convention as the WP12 reading D118(1); recorded, BCa not used) |
| R14 | 04 | the CLT cross-check constant `1.96 = 49/25` is a reference value used only for the acceptance band, never a project threshold |
| R15 | 06 | the Holm step-down is the standard procedure ([G p.23] names Holm); the family is the C0a spec definition (candidates reaching the primary test, size recorded before correction) |

## 6. Ambiguities recorded (not resolved here)

| # | Ambiguity | Status |
|---|---|---|
| A1 | [G p.20] "longer-lived signals may need longer blocks" + PD37 "the nearest length above the candidate's holding horizon when it exceeds 30 days": the grid from which "nearest above" is taken is unnamed for horizons > 30 days | **spec ambiguity — escalated, no value invented** |
| A2 | [G p.22] "five combinatorial paths" does not label the paths; the round-robin labeling here is a documented choice | recorded in `03_cpcv.yaml` |
| A3 | the per-path metric is unnamed in [G] | recorded in `03_cpcv.yaml` |
| A4 | the selected trial behind the DSR *value* seed is unnamed in the facts table | pinned in R4; needs ratification |

## 7. Manifest procedure

`MANIFEST.sha256` lists the SHA-256 of every file in this directory except the manifest itself, in filename order, in the standard `sha256sum` format (two spaces between hash and filename). After any edit: regenerate the hashes for the changed files, then `shasum -a 256 -c MANIFEST.sha256` from inside the directory must print `OK` for every file. `MANIFEST.sha256` itself is not hashed (house convention, unchanged from the other hand-fixture directories).
