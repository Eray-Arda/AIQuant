# C4 design notes (Phase 0C: the 0C statistics — PSR/DSR, PBO, CPCV, block bootstrap, the primary test)

Work package: C4 (`docs/plan_phase0c.md` §6.0 rows S4/S11–S16/S20, §6 C4, §7). Authority order:
`docs/plan_phase0c.md` §6.0 and §6 C4, then [G pp.20, 22, 23] (the formulas **literal**), then
`specs/search_spec.yaml` (DRAFT_v1) for the frozen values, then the fixture readings R1–R15 of
`tests/fixtures/hand/c4/SCHEMA.md` **as ratified by the controller for this landing** (the
conservative average-rank tie rule; purge/embargo one row per edge; the five 1-factorizations of K6;
C4's bootstrap pinned as its own procedure distinct from WP12/D118; the add-one p-value estimator;
the `floor(q·n)` percentile index). The fixture values in `tests/fixtures/hand/c4/` are
authoritative: `verify_oracle.py` (stdlib + PyYAML only, imports no project code) re-derives them
independently — **514 checks, ALL AGREE** — and every value below is quoted from there.

Nothing in this package invents a number: §4 lists every frozen value with its source, and §10 lists
the points where an authority is silent and the fail-closed behaviour chosen instead.

## 1. Scope built

| Deliverable | File |
|---|---|
| The PD51 read-region discipline: every family statistic names a region and refuses anything but discovery | `src/aiquant/search/stats/region.py` |
| The frozen C4 values read from `specs/search_spec.yaml` (`C4Parameters`) | `src/aiquant/search/stats/spec.py` |
| Exact-or-float arithmetic, the standardised moments, the correlation, the nearest-rank quantile and the refusal/input-error types | `src/aiquant/search/stats/numeric.py` |
| PSR, PSR-from-returns, the declared-benchmark variant, the DSR reference, DSR, the closed refusal list, the trial-count/sensitivity report with the clustering curve | `src/aiquant/search/stats/psr_dsr.py` |
| PBO: the family matrix, the 8/16-block plans, the conservative average-rank tie rule, `PBO unavailable` reasons, the 0.20 diagnostic | `src/aiquant/search/stats/pbo.py` |
| CPCV: PD35's frozen 6×2 layout, the 15 splits (membership/removed rows/embargo lengths/transformations), the five paths, the no-label-intersection assertion on the C2 dependency graph, median/IQR/worst | `src/aiquant/search/stats/cpcv.py` |
| The moving-block bootstrap: the synchronized scheme, the two distinct operations (test/CI), the exact enumeration, the add-one p-value, the percentile interval, the Monte-Carlo SE, the block-length rule | `src/aiquant/search/stats/bootstrap.py` |
| The one declared family-wise primary test: daily net excess, null-centered block-resampled one-sided p-values, Holm within the frozen family, all outcomes reported, the dependence report | `src/aiquant/search/stats/primary.py` |
| The one-sided 95 % binomial (Clopper–Pearson) upper bound, computed not counted, per design; the pooled row for information only | `src/aiquant/search/stats/bounds.py` |
| Public API of the sub-package | `src/aiquant/search/stats/__init__.py` |

Tests: `tests/integration/test_c4_fixtures.py` (the six fixture files) and
`tests/unit/search/test_c4_{psr_dsr,pbo,cpcv,bootstrap,primary,bounds,region,determinism,numeric_and_spec}.py`
(97 tests; 97 % branch coverage of the sub-package, against the plan's ≥ 95 % engineering default).
`make oracles` gains the c4 manifest and oracle lines (D46 house pattern).

Out of scope (plan §6 C4/§11 and the C4 brief): the campaign runner, calibration/certification, the
power curve and the Gate C record (C6); the null worlds (C5); the evaluator that produces the return
series (C3); the registry and the seal themselves (C1 — C4 only *consumes* the seal's region types);
any real market data (C4 is offline against the frozen documents and the hand fixtures).

## 2. [G] pages read

Read in full from `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (page
numbers = the printed footer "NN / 39", the plan's convention).

| Page | Provision used by C4 |
|---|---|
| 20 (footer 20/39) | the bootstrap protocol: "Resample synchronized calendar blocks of the portfolio or strategy-return matrix, preserving contemporaneous cross-strategy dependence. Use a stationary or moving-block bootstrap. Select candidate block lengths from development-period dependence and holding horizons; a proposed sensitivity set is 7, 14 and 30 days for daily crypto strategies. Longer-lived signals may need longer blocks."; "Use 1,000 repetitions for a cheap diagnostic and 10,000 for a finalist test. Set and log the seed."; "For hypothesis testing, impose the null by centering the relevant differential-return process before resampling; for a confidence interval, bootstrap the observed process with the chosen interval method. Those are different operations."; "At p = 0.01 and 10,000 independent bootstrap draws, Monte Carlo standard error is about 0.001. This quantifies simulation error, not errors in the bootstrap model. Varying the block length and using chronological holdouts remain necessary. Never treat many resampled paths as many new years of economic history." |
| 22 (footer 22/39) | CPCV: "Combinatorial purged cross-validation selects multiple test groups from a chronological partition and removes overlap. With six groups and two test groups, there are 15 splits and five combinatorial paths; with ten and two, 45 splits and nine paths. These paths are correlated. CPCV is a robustness diagnostic, not a replacement for chronological testing or a sealed holdout."; "Implement split generation as a separate tested component. Store group membership, removed rows, embargo lengths and training transformations for every split. Check that no label or forbidden feature dependency intersects a test interval. Report path median, dispersion and worst outcomes without optimizing the split arrangement. Begin with six groups if ten would leave groups too short for the strategy horizon."; PBO: "The Bailey et al. procedure uses a matrix of candidate returns, splits time blocks into complementary halves, selects the best in one half and examines its rank in the other. The proportion of poor out-of-sample ranks diagnoses backtesting overfitting for that selection procedure. It is not a posterior probability that a particular strategy is false. [S15]"; "Use a complete preregistered family matrix on a common valid calendar, including failed variants. Start with eight blocks (70 half-splits); expand to sixteen (12,870) if economically adequate block lengths remain. Rank by the frozen selection metric, resolve ties deterministically, and count ties at the median conservatively. Do not run PBO only on winners."; "Keep the original PBO < 0.20 as a proposed warning gate, not a universal theorem. High PBO blocks the family's promotion under this protocol. Low PBO does not prove tradability or rule out common bias affecting every candidate. If the matrix is incomplete or sample overlap is inadequate, report PBO as unavailable, not zero. Null campaigns must exercise the same selection and split code." |
| 23 (footer 23/39) | PSR/DSR: "Use per-period Sharpe s, observation count T, skewness g3 and ordinary kurtosis g4 (normal = 3). The probabilistic Sharpe expression at reference s0 is: [the formula box, §3]"; "Bailey and Lopez de Prado motivate the reference using the expected maximum across trials and adjust for non-normal returns. Use the same frequency for all terms. Ordinary DSR does not automatically fix autocorrelation, adaptive search or uncertainty in the effective number of trials. [S14]"; "Test against independent numerical examples, simulated normal returns and edge cases. With one fixed trial use the declared benchmark Sharpe directly rather than the extreme-value approximation. Reject undefined cases: zero variance, too few observations, unstable moments or invalid denominator. A missing result must not become a passing probability."; "Store raw attempt count, unique evaluated specifications, economic-family count and a documented correlation-clustering estimate. Report DSR sensitivity using raw unique trials and a justified effective-trial range. Do not select the smallest cluster count because it makes DSR exceed 0.95. The original's hypothesis-count floor is a useful governance convention, not a theorem about statistical independence."; "Use daily net returns and block-bootstrap sensitivity to assess dependence. Preserve the DSR > 0.95 proposal as a diagnostic gate, but do not describe 0.95 as a 95% posterior probability of live success."; the primary test: "For a frozen candidate family, define daily net excess performance relative to a prespecified baseline. Estimate one-sided p-values with dependence-aware, null-centered block resampling. Apply Holm correction to all tested hypotheses in that frozen family, provided those p-values are valid for the selection design. Under adaptive proposal, this proviso is serious: use fresh validation and the full-pipeline null campaign to calibrate the procedure. [S18]"; "The original's t > 2 reflects the factor-mining literature, not an all-purpose correction. … Choose the rule before search, and report all gate outcomes instead of switching among tests until one passes." |
| 21 (footer 21/39) | the purging/embargo heuristic the CPCV removal implements: "Remove training labels overlapping evaluation intervals. For adjacent periods, leave a conservative buffer related to the maximum holding/label horizon."; "Audit feature dependencies, not only labels."; "The original's fixed 1% embargo is a starting heuristic, not a universal leakage proof." |
| 25, 34 (footer 25/39, 34/39) | the campaign bound "Require the one-sided 95% binomial upper bound on campaign false-promotion probability to be ≤ 5%" with "calculate the bound" and the C2 ledger row "Fresh-seed campaign bounds, planted-signal recovery" — `bounds.py` computes it; C6 decides per design |

## 3. The formulas, transcribed from [G p.23] literally (a named acceptance)

The formula box on page 23 (footer "23 / 39"), transcribed with its line breaks:

```
PSR(s0) = Phi( (s - s0) * sqrt(T - 1)
              / sqrt(1 - g3*s + (g4 - 1)*s*s/4) )
DSR uses a selection-adjusted reference s0.
s0 = sd(trial Sharpes) * [ (1-gamma)*PhiInv(1-1/N)
              + gamma*PhiInv(1-1/(N*e)) ]
gamma = 0.5772156649; null mean assumed zero; N > 1.
```

`specs/search_spec.yaml` `dsr` (PD36) and the fixture's `formula_transcription` carry the same text;
file 01 of the fixtures stores it as strings and the design test reads both. The implementation, line
for line (`src/aiquant/search/stats/psr_dsr.py`):

The code below is quoted from `src/aiquant/search/stats/psr_dsr.py` verbatim (only the docstring
elisions are marked); the two functions are the whole of the [G p.23] arithmetic:

```python
GAMMA_DEFAULT: Final[Fraction] = Fraction(5772156649, 10**10)   # "gamma = 0.5772156649"

def denominator_radicand(s: Number, g3: Number, g4: Number) -> Number:
    """``D = 1 - g3*s + (g4 - 1)*s*s/4`` -- the radicand under the PSR denominator ([G p.23])."""
    return 1 - g3 * s + (g4 - 1) * s * s / 4

# in _psr_from_terms, after the T / g4 / denominator checks:
    # ([G p.23]) z = (s - s0) * sqrt(T - 1) / sqrt(D); Phi(z) is the probability.
    z = float(s - s0) * math.sqrt(T - 1) / math.sqrt(radicand)
    return PsrValue(value=Phi(z), z=z, s=s, s0=s0, T=T, frequency=FREQUENCY)

# in dsr_reference_s0, after the N > 1 and zero-dispersion checks:
    # ([G p.23]) s0 = sd * [ (1-gamma)*PhiInv(1-1/N) + gamma*PhiInv(1-1/(N*e)) ]
    z1 = PhiInv(float(1 - Fraction(1, N)))
    z2 = PhiInv(1.0 - 1.0 / (N * math.e))
    bracket = float(1 - gamma) * z1 + float(gamma) * z2
    return DsrReference(s0=float(sd_trial_sharpes) * bracket, z1=z1, z2=z2, bracket=bracket, ...)
```

Because ``s``/``g3``/``g4`` are exact rationals the radicand ``D`` is computed **exactly** (the
fixtures assert ``D = 201/200`` and ``D = 17515/16000``) and only ``sqrt`` and ``Phi`` are floating
point; a float input selects the float path for the whole expression, never a mixed one.

`Phi` is `statistics.NormalDist().cdf` and `PhiInv` is its `inv_cdf`; the fixture's independent
`erf`-based oracle agrees with both to < 1e-15 absolute on every stored 15-digit value (checked in
`test_c4_psr_dsr.py` against the oracle's own stored decimals). The two commitments the transcription
carries are enforced as tests:

* **Literal transcription.** `test_c4_fixtures.py::test_c4_01_formula_boxes_are_transcribed_literally`
  asserts this document, the fixture's `formula_transcription` and the spec's `dsr` block all carry
  the same four lines, and `test_c4_psr_dsr.py::test_the_p23_formula_strings_are_the_code_contract`
  pins each line to the function that implements it.
* **Same frequency for all terms** ([G p.23]). `T` is the observation count of the series `s`, `g3`,
  `g4` were measured on; the only series-level path (`psr_from_returns`) computes all four from the
  same series and the report objects carry `frequency="per_period"` plus the sample length. Nothing
  annualises inside the statistic, so no term can be at a different frequency.

## 4. Frozen values, each with its source (no number is invented here)

| Value | Source |
|---|---|
| `gamma = 0.5772156649` | [G p.23] formula box, literal |
| `T ≥ 4`; `g4 ≥ 1`; `D > 0`; `N > 1` | fixture readings R1–R3 (ratified) over [G p.23]'s named categories |
| the six refusal reasons | [G p.23] (zero variance, too few observations, unstable moments, invalid denominator; N > 1; "A missing result must not become a passing probability") + the fixture's closed list |
| PBO blocks 8 → 16, half-splits 70 → 12,870, expansion only when every block spans ≥ 90 days, the 0.20 warning gate, unavailable-never-zero | `specs/search_spec.yaml pbo` (PD34, [G p.22]) |
| the conservative tie rule (equal metric → lexicographically smaller id in both halves; ties counted at the median) and `omega = r/(N+1)` | `specs/search_spec.yaml pbo.tie_rule` (PD34), fixture R5/R6 |
| CPCV 6 groups / 2 test groups / 15 splits / 5 paths / ≥ 6-month groups / IQR dispersion / `stored_per_split` / never optimize the arrangement | `specs/search_spec.yaml cpcv` (PD35, [G p.22]) |
| purge = label horizon + feature dependencies; embargo = `max(1 day, ceil(1 % × test-block days))` per edge; label horizon 1 day; embargo fraction 0.01; floor 1 day | `specs/search_spec.yaml purge_embargo` (PD31, [G p.21]) |
| bootstrap block lengths 7/14/30 days; diagnostic 1,000; finalist 10,000; moving-block; synchronized calendar blocks; the two operations; seed logged; MC SE printed; resampled paths are not new years | `specs/search_spec.yaml bootstrap` (PD37, [G p.20]); `certification.final_bootstrap_repetitions = 10000` [G p.35] |
| the add-one p-value estimator `(1 + count)/(B + 1)`; `K = n − L + 1`; one `randrange(K)` per block; `ceil(n/L)` blocks; concatenate-then-truncate; one start sequence per resample for every column; `floor(q·n_valid)` percentile index; percentile (not BCa) at 1,000 reps | fixture readings R11–R13 (ratified) |
| the primary test α = 0.05 one-sided; daily net excess vs the 0B equal-weight venue benchmark with lagged membership; null-centered block resampling; Holm within the frozen family; no switching; t > 2 context only | `specs/search_spec.yaml primary_test` (PD33, [G p.23]) |
| headline N = the unique evaluated specifications; clustering thresholds 0.99/0.95/0.90/0.80; the smallest cluster is never selected; the family count is the lower end; DSR > 0.95 is a diagnostic | `specs/search_spec.yaml dsr` (PD36, [G p.23]) |
| the campaign bound method and its 5 % requirement; per-design decision; pooled for information only | `specs/search_spec.yaml certification` ([G p.25, 35]), PD38 |
| the 0.001 Monte-Carlo note at p = 0.01 / 10,000 draws | [G p.20], literal |

`C4Parameters.from_search_spec` reads these leaves through `aiquant.search.spec` (canonical-JSON
SHA-256) so the frozen values travel with the spec; the code hard-codes no threshold of its own.
Campaign use requires `FROZEN_v1` through `aiquant.search.spec.require_frozen`, which C6 owns (the
spec is `DRAFT_v1` today; reading values for tests and diagnostics is allowed, the DRAFT refusal lives
in the loader's `--require-frozen` path).

## 5. Data contracts

```python
Number = int | Fraction | float  # exact rationals (the fixtures) or floats (real series)
Series = tuple[Fraction, ...] | tuple[float, ...]
SeriesMap = Mapping[str, Series]  # columns = trial/candidate ids over one common calendar
```

* **The common calendar.** Every family statistic takes series already restricted to the family's
  common valid calendar (one row per decision day, all columns aligned). C4 never inserts a row and
  never fills a gap: a series with holes is `matrix_incomplete` (PBO) or `missing_input` (PSR/DSR),
  never zero-filled. The calendar itself (its dates and its region) is C1/C3's object; C4 sees rows.
* **Exactness.** Where the fixture claims exactness (matrix sums, resample multiplicities, p-value
  counts, ranks, quantile order statistics, the Holm arithmetic) C4 computes in `fractions.Fraction`
  and returns `Fraction`. Floats appear only where the arithmetic is transcendental (`Phi`, `PhiInv`,
  a square root, `sqrt(p(1−p)/B)`) and never as an input to a later exact step.
* **Refusals are values, never numbers.** `PsrResult = PsrValue | Refused`; `PboResult = PboValue |
  Unavailable`; a bootstrap resample whose statistic is undefined is excluded **and counted**. No
  function in the sub-package can return NaN: the refusals carry a reason from a closed list and the
  numeric paths are `Phi` (∈ [0, 1]), exact Fractions, and rational operations on finite inputs.
* **Regions.** Every public family-statistic entry point takes a required keyword-only
  `region: Region` and calls `require_discovery_region` first (§6).

The objects crossing the boundary (all frozen dataclasses in the named modules):

| Object | Fields (abridged) |
|---|---|
| `PsrValue` | `value: float`, `z: float`, `T: int`, `s`, `s0`, `frequency` |
| `Refused` | `reason: StatisticRefusalReason`, `detail: str` |
| `DsrReference` | `s0: float`, `z1: float`, `z2: float`, `bracket: float`, `gamma: Fraction`, `N: int` |
| `DsrReport` | `value`, `z`, `s0`, `N`, `gamma`, `diagnostic_gate: Fraction`, `above_diagnostic_gate: bool`, `diagnostic_statement: str \| None` |
| `TrialCountReport` | `attempts`, `unique_evaluated_specifications`, `statistically_analyzable_trials`, `family_count`, `headline_n`, `cluster_curve: tuple[ClusterPoint, ...]`, `clustering_method`, `smallest_cluster_never_selected: bool` |
| `DsrSensitivity` | `headline_n`, `family_count`, `rows: tuple[SensitivityRow, ...]`, `diagnostic_gate: Fraction`, `smallest_cluster_never_selected: bool` |
| `SensitivityRow` | `trial_count`, `origin`, `thresholds`, `s0: float \| None`, `reason: StatisticRefusalReason \| None` |
| `FamilyMatrix` | `blocks: tuple[str, ...]`, `members: tuple[MatrixMember, ...]` |
| `MatrixMember` | `trial_id`, `block_values: tuple[Number, ...] \| None`, `absent_reason` |
| `PboValue` | `pbo: Fraction`, `overfit_events: int`, `half_splits: int`, `blocks: int`, `family_size: int`, `splits: tuple[SplitOutcome, ...]`, `warning_gate: Fraction`, `warning: bool`, `orientation: str` |
| `Unavailable` | `reason: PboUnavailableReason`, `detail: str` |
| `CpcvLayout` / `CpcvSplit` / `CalendarGroup` / `EdgeRemoval` / `CpcvPath` / `PathReport` | §7 |
| `BlockSpec` | `block_length_days`, `repetitions`, `seed`, `method="moving_block"` |
| `BlockChoice` | `horizon_days`, `block_length_days`, `from_declared_grid`, `capped`, `note` |
| `PValueResult` | `candidate`, `p_value: Fraction`, `count_ge_observed`, `repetitions`, `n_degenerate`, `seed`, `block_length_days`, `observed_statistic`, `mc_standard_error: float`, `mc_note`, `operation="hypothesis_test"`, `centered=True` |
| `IntervalResult` | `candidate`, `level`, `q_low`, `q_high`, `lower`, `upper`, `lower_index`, `upper_index`, `n_valid`, `n_degenerate`, `seed`, `block_length_days`, `operation="confidence_interval"`, `method="percentile"` |
| `PrimaryTestReport` | `family_size m`, `alpha`, `outcomes: tuple[HolmOutcome, ...]`, `t_statistics: tuple[TStatisticRow, ...]`, `dependence: tuple[DependenceRow, ...]`, `cross_strategy_correlations`, `bootstrap_notes`, `rule_frozen_before_search: bool`, `t2_context_only: bool`, `all_outcomes_reported: bool` |
| `CampaignBound` | `failures k`, `campaigns n`, `bound: Decimal`, `percent_text`, `alpha`, `verdict`, `role`, `decided_per_design` |

## 6. Undefined cases and the read-region discipline

### 6.1 The undefined-case table (a missing result is never a passing probability, [G p.23])

Checks run in the order below; the first failing check returns its reason (the order is part of the
contract because two fixture rows depend on it: `unstable_moments` precedes `invalid_denominator` for
`g4 = 1/2`, and `dsr_requires_n_gt_1` precedes the PSR checks).

| # | Statistic | Condition | Reason | Authority |
|---|---|---|---|---|
| 1 | PSR from a series | the series is absent (`None`) or carries a missing marker | `missing_input` | [G p.23]; fixture R3 |
| 2 | PSR from a series | `T < 4` | `too_few_observations` | [G p.23]; R1 |
| 3 | PSR from a series | sample sd = 0 | `zero_variance` | [G p.23] |
| 4 | PSR (moments given) | `T < 4` | `too_few_observations` | [G p.23]; R1 |
| 5 | PSR | `g4 < 1` | `unstable_moments` | [G p.23]; R2 (impossible moment, not a denominator failure) |
| 6 | PSR | `D ≤ 0` | `invalid_denominator` | [G p.23] |
| 7 | DSR | `N ≤ 1` | `dsr_requires_n_gt_1` | [G p.23] "N > 1" |
| 8 | DSR | `sd(trial Sharpes) = 0` | `zero_variance` | [G p.23]; fixture |
| 9 | PBO | a family member has no stored return vector | `matrix_incomplete` | [G p.22]; fixture R7 |
| 10 | PBO | the common calendar supports fewer blocks than the frozen plan builds (8, or 16 when expanded) | `common_calendar_below_8_blocks` | [G p.22]; fixture R7 (the label is the fixture's own local name for the condition; the detail names the plan's own block count) |
| 11 | PBO | a block holds fewer rows than the plan's declared count, or either the declared or the measured count is not positive (a block with no rows is not a block) | `insufficient_common_overlap` | [G p.22]; fixture R7 |
| 12 | bootstrap | a resample's statistic is undefined | excluded **and counted** (`n_degenerate`), never zeroed | fixture R13 |
| 13 | DSR > 0.95 | not an error: a **diagnostic** | [G p.23] "do not describe 0.95 as a 95 % posterior probability of live success" |
| 14 | DSR sensitivity | a curve point's cluster count is 1 | the row stays with `s0 = None` and `dsr_requires_n_gt_1`: the curve is never shortened and the count is never *selected* to change the diagnostic | [G p.23] N > 1 |
| 15 | primary test | a candidate's series has no dispersion | its t-statistic context row is `None` (a constant series has no t), the p-value row is unchanged | [G p.23] t is context only |

A *statistically* undefined case returns a refusal value. An *impossible argument* (a negative
standard deviation, a negative gamma, a zero-length block, a level outside (0, 1), a matrix with more
blocks than its plan, a partition that is not a partition) raises `StatisticInputError(ValueError)`:
that is a programming error, not a result, and it never becomes a number either. No case returns NaN,
infinity or 0-in-place-of-a-result.

### 6.2 The read-region discipline ([G p.21]; PD51; C4 §PD51)

Every family statistic — PSR/DSR and the count report, PBO, CPCV, the bootstrap, the primary test —
computes on the **discovery region only**. The mechanism is in `stats/region.py`:

```python
FAMILY_STATISTIC_ROLE: Final[AccessRole] = AccessRole.EVALUATOR


def require_discovery_region(region: Region, *, what: str, role=FAMILY_STATISTIC_ROLE) -> None:
    """Refuse any family statistic addressed to a post-discovery region (PD51)."""
    require_role_region(role, region, what=what)  # the C1 capability table (defence in depth)
    if region is not Region.DISCOVERY:
        raise SealedAccessError(..., RefusalCode.REGION_OUT_OF_SCOPE)
```

* The `region` keyword is **required and keyword-only** on every region-gated entry point: a caller
  cannot silently compute on discovery data, because no call compiles without naming the region.
* A `validation`, `holdout` or `prospective` region raises the C1 `SealedAccessError` with
  `REGION_OUT_OF_SCOPE` before any arithmetic happens; `data/` is never opened by this sub-package.
* **One named test** covers the whole obligation:
  `tests/unit/search/test_c4_region.py::test_no_family_statistic_code_path_reads_a_post_discovery_artefact`
  — an AST scan of every module of `src/aiquant/search/stats/` that fails on any file read (`open`,
  `Path.read_*`, `read_text`, `read_bytes`, `glob`), on any import of a region reachability helper
  (`SealedReader`, `require_in_region`, `RegionCalendar`, `AccessContext`, `sealed_root_is_outside_repo`)
  or of a store driver (`sqlite3`, `duckdb`, `polars`, `pyarrow`), together with the three companions
  in the same module: the classification test (the public functions split into exactly the 14
  **region-gated** entry points and the pinned **pure aggregators**, so a new function must declare
  which side it is on), the interface test (each gated function's `region` is required and
  keyword-only) and the behavioural sweep (each gated function called with `validation`, `holdout` and
  `prospective` must raise the seal's refusal). The only file in the sub-package allowed to read
  anything is `stats/spec.py`, and it reads exactly one artefact — the frozen search spec, whose own
  loader is C0a's — which `test_the_only_reading_module_is_the_spec_reader` pins by name.

## 7. Component contracts

### 7.1 PSR/DSR

* `psr(s, T, g3, g4, s0, *, region)` — the formula of §3, exact rationals in, a float probability out.
* `psr_from_returns(per_period_returns, *, s0, missing_reason=None, region)` — computes
  `s = mean / population_sd` (the house D102 estimator, reused from PB5 so the PSR's Sharpe is the
  same Sharpe every other 0B/0C report publishes), `g3 = m3/m2^{3/2}`, `g4 = m4/m2²` (ordinary
  kurtosis, normal = 3), `T = len(series)`, then applies the same checks (ES-5 records the sd
  convention; [G] fixes only "same frequency").
* `psr_declared_benchmark(s, T, g3, g4, s0_declared_benchmark, *, region)` — **the one-fixed-trial
  variant** ([G p.23] "With one fixed trial use the declared benchmark Sharpe directly rather than the
  extreme-value approximation"): `s0` is the declared benchmark Sharpe (PD33's 0B equal-weight venue
  benchmark on the same calendar and frequency). No `N`, no `PhiInv`, no extreme-value term; `dsr`
  itself refuses `N = 1`, so the only way to evaluate a single fixed trial is this entry point.
* `dsr(s, T, g3, g4, sd_trial_sharpes, N, *, gamma=GAMMA_DEFAULT, region)` = `dsr_reference_s0` then
  `psr`, returning a `DsrReport` that also carries `diagnostic_gate` (the spec text) and, when
  `value > 0.95`, the [G p.23] statement that it is a diagnostic and **not** a posterior probability.
  The dataclass has no field whose name or type reads as a posterior.
* `trial_count_report(counts, *, family_count, series, thresholds, region)` and
  `dsr_sensitivity(*, sd_trial_sharpes, trial_counts, region)` / `count_sensitivity(report, *, sd_trial_sharpes, region)`
  — PD36's counts, the family count as the lower
  end and the **clustering curve**. `headline_n` is the unique-evaluated-specification count and is
  the only N a headline DSR may use; the curve's points are all reported; the report has **no field
  that names a selected effective count** (`smallest_cluster_never_selected` is `True` and the test
  asserts the field set), so the smallest cluster cannot be silently chosen.

### 7.2 PBO

* `blocks_plan(block_span_days)` → `PboPlan(blocks=8, half_splits=70)` or, when every block spans
  ≥ 90 calendar days, `(16, 12870)` ([G p.22]; PD34). The span is the caller's measurement.
* `FamilyMatrix(blocks, members)` — the **complete preregistered family matrix**: every preregistered
  variant that has a stored return vector, failed variants included; a member without a vector (or
  with a hole) makes the matrix `matrix_incomplete` (never a partial matrix, never "only winners"),
  which `members_without_vectors(matrix)` reports.
* `pbo(matrix, *, plan, overlap, region)` iterates the `C(8, 4) = 70` half-splits (or
  `C(16, 8) = 12870`), selects the in-sample winner by the frozen selection metric (the half's mean
  block value; the fixture records the half *sums*, which its own text states give the same order)
  with the deterministic tie-break (equal metric → lexicographically smaller canonical trial id in
  **both** halves), ranks it out of sample with the **conservative average rank**
  `r = n_strictly_better + (t + 1)/2`, and counts an event when `omega = r/(N+1) ≥ 1/2` (ties at the
  median count on the overfit side). `PBO = events / half_splits`, exact, and every split outcome
  (selection, in/out-of-sample values, the tie-group size, the rank, the event) is stored — which is
  what lets a test recompute the fixture's plain-first-rank mutation (53/70) without a code path that
  could ever select it.
* The 0.20 gate is reported as `warning: bool` beside the value ("a proposed warning gate, not a
  universal theorem"); `PBO unavailable` carries a reason and is never 0.

### 7.3 CPCV

* `cpcv_layout()` fixes PD35's layout from the spec: 6 groups, 2 test groups, `C(6,2) = 15` splits,
  `k/N · C(N,k) = 5` paths, groups ≥ 6 months, dispersion = the IQR of the path metrics, `stored_per_split`.
* `cpcv_splits(groups, *, layout, label_horizon_days, embargo_fraction, embargo_floor_days, feature_lookback_days=(), split_ids=None, training_transformations="none", region)`
  builds all 15 splits. For each: the test groups, the test rows, the **maximal segments**, and per
  segment edge the removal: the `purge` (the training rows whose label interval
  `(t, t + label_horizon]` intersects the segment, plus — for every declared feature lookback `L` —
  the training rows whose window `[t - L, t]` reaches into it - C2 R19's completed-days counting,
  so a `delta(x, days=L)` read at row `t` touches row `t - L`) and the `embargo`
  (`max(floor, ceil(fraction × segment rows))` rows at **both** edges). `removed_rows` is the union
  minus the test rows; `training_rows` is the calendar minus test minus removed; every removal is
  recorded as an `EdgeRemoval` (segment, edge, kind, rows, length) and `embargo_lengths` reports the
  configured length per edge (`{leading: 1, trailing: 1}` here — R8's coincidence on a
  one-decision-per-day calendar).
* `assert_no_label_intersection(split, *, label_horizon_days, feature_lookback_days)` — the
  assertion, whose violation list `label_intersection_violations` returns (the feature check
  materialises each row's whole read window `[t - L, t]` and intersects it with the segment's rows
  as sets, so it is independent of the purge predicate and cannot agree with a mutation of it): no training row outside
  the removed set has a label interval intersecting a test segment, and no declared **feature
  dependency** (from the C2 compiled program's dependency graph, `feature_lookback_days(program)`)
  reads into a test interval. `cpcv_splits` calls it on every split it produces (defence in depth)
  and the fixture test calls it on every stored split.
* `cpcv_paths()` — the five perfect matchings of K6 (R9; the round-robin circle method, recorded), the
  covering property asserted (each split once, each group once per path);
  `path_report(metrics)` — median, `q25`/`q75` by the `floor(q·n)` nearest-rank index, `dispersion = q75 − q25`
  (PD35), `worst = min` (PD35). The arrangement is frozen: nothing in the API can reorder or optimize
  the splits, and a test asserts the produced layout is identical across two runs.

### 7.4 Bootstrap

Two **distinct functions** ([G p.20] "Those are different operations"):

* `hypothesis_test(differential, *, block_length, plan, statistic=mean_statistic, candidate, region)`
  — **centers the differential-return process first** (`z = x − mean(x)`), then resamples the
  centered process; `p = (1 + count(resampled statistic ≥ observed statistic)) / (B + 1)` (R12, the
  add-one estimator, so a finite B can never report p = 0; the plain-frequency alternative is
  exposed as `PValueResult.plain_frequency_p_value` for the mutation check). The observed statistic
  is computed on the **un-centered** series (the fixture compares `18/13 < 21/13`).
* `synchronized_hypothesis_test(series_map, *, block_length, plan, statistic, region)` — the same
  operation over a family, with **one** start sequence per resample applied to every column: the
  sibling dependence structure is fed in by construction, not by a flag.
* `confidence_interval(observed_process, *, block_length, plan, level=19/20, statistic, candidate, region)`
  — resamples the **observed** process (no centering) and returns the percentile interval with the
  `floor(q · n_valid)` 0-based ascending index (R13; BCa not used at 1,000 reps).
* `plan` is either `ExhaustivePlan()` (all `K^{ceil(n/L)}` start sequences in `itertools.product`
  order — the fixture's exactly enumerable tiny case, and the deterministic mode used to verify the
  estimator itself) or `SeededPlan(seed, repetitions)` (stdlib `random.Random(seed)`, one
  `randrange(K)` per block, resamples in order `b = 1..B` then blocks in order, `ceil(n/L)` blocks,
  concatenate-then-truncate, **one start sequence per resample applied to every column** — R11,
  which is how the sibling dependence structure is fed in).
* Every p-value result carries its **Monte-Carlo standard error** `sqrt(p(1−p)/B)` and the [G p.20]
  note (about 0.001 at p = 0.01 and 10,000 draws) and the seed; the documentation states that
  resampled paths are not new years of history.
* `block_length_for_holding_horizon(horizon_days)` — 7/14/30 from the frozen sensitivity set; above 30
  days PD37's "nearest length above the horizon" has no named grid, so the controller's decision is
  implemented: the grid is **capped at the largest declared block (30 days)** and the cap is recorded
  explicitly in the returned object (`capped=True`, `note=...`) whenever it is invoked. The
  certification's horizons (1- and 5-day per PD46) never invoke it (ES-4).

### 7.5 The primary test and the bound

* `daily_net_excess(candidate_net, baseline_net)` — the [G p.23] comparison on one calendar, an
  aligned elementwise difference (a length mismatch refuses).
* `primary_test(differential_series, *, block_length, plan, parameters, region)` computes one
  one-sided p-value per candidate from the **daily net excess** (candidate daily net return − the
  prespecified baseline, PD33) by null-centered, dependence-aware block resampling — the family
  goes through **one** `synchronized_hypothesis_test` pass, so one start sequence per resample is
  applied to every candidate (§7.4) — then
  applies **Holm within the frozen family**: the family is the campaign's unique evaluated candidates
  that reach the primary test under the frozen procedure, size `m` recorded **before** correction
  (`specs/search_spec.yaml primary_test.family_definition_0c`). Step-down thresholds
  `alpha/(m − i + 1)`; adjusted p-values `max(adjusted_(i−1), (m − i + 1)·p_(i))` capped at 1, all
  exact Fractions (`holm_correction` is the pure step-down, separately tested).
* **All gate outcomes are reported** — every candidate's p, adjusted p, threshold and decision — and
  the report records `rule_frozen_before_search: True`, `all_outcomes_reported: True` and
  `t2_context_only: True` with the t > 2 statistics beside the outcomes as context ([G p.23]; a
  constant series has no t, recorded as `None`). No function switches tests or scenarios; the
  dependence report (lag-1 autocorrelation of each daily series, the same estimator PB5 reports) and
  the cross-strategy correlations travel with the report, and the two [G p.20] bootstrap notes travel
  in `bootstrap_notes`.
* `campaign_error_bound(failures, campaigns, *, parameters)` — the one-sided 95 % Clopper–Pearson
  upper bound, **computed** by solving `P(X ≤ k; n, p) = 0.05` in 60-digit `decimal` (never counted
  from the observed failure count), with the 0-failure closed form `1 − 0.05^{1/n}` as an independent
  cross-check, the 4-dp percentage, and the gate verdict against
  `certification.campaign_error_upper_95_max = 0.05`; `pooled_bound` is the same computation with
  `decided_per_design: False` and the frozen pooled role text.

## 8. Invariants

1. **Purity and determinism.** Every function is a pure function of its arguments; the only
   randomness is the bootstrap, and it takes an explicit seed. No wall clock, no file I/O (except
   `spec.py`'s single spec read), no global state, no environment. Two runs on identical inputs
   produce identical values, hashes and refusals; the fixture test re-runs every fixture twice.
2. **No NaN, no fabricated number.** Refusals are values with reasons; the numeric paths are exact
   Fractions, `Phi ∈ [0,1]`, and finite rational operations. A test sweeps every entry point over a
   battery of inputs (including refusals and degenerate inputs) and asserts every returned number is
   finite and every missing result carries a reason.
3. **Missing is never zero.** Refusals never degrade to 0, to a passing probability, or to a skipped
   row; `PBO unavailable` is never 0; a degenerate bootstrap resample is excluded and counted.
4. **The count is never selected.** The headline N is the unique-evaluation count; the clustering
   curve is reported whole; no field of the report names a chosen effective count.
5. **The region is discovery.** §6.2.
6. **The family matrix is complete.** A missing vector refuses the matrix; failed variants with
   vectors are included; null campaigns run the same code (the same function, no flag).
7. **The split arrangement is frozen** and the removed set covers every label/feature intersection.
8. **The bound is computed, not counted**, per design, and a pooled pass never rescues a failing design.

## 9. Acceptance mapping

Test files: `tests/integration/test_c4_fixtures.py` (the six fixture files, named per file) and the
unit modules below. Every plan §6 C4 bullet and §6.0 row has a named test:

| Acceptance (plan §6 C4 / §6.0 / [G]) | Test |
|---|---|
| every fixture value reproduced (files 01–06; manifest guard first) | `test_c4_fixtures.py::test_c4_00_manifest_guard`, `::test_c4_01_cases`, `::test_c4_01_refusals`, `::test_c4_01_sensitivity_rows`, `::test_c4_02_overfitting_pattern`, `::test_c4_02_clean_family`, `::test_c4_02_unavailable`, `::test_c4_02_block_expansion`, `::test_c4_03_splits`, `::test_c4_03_paths_and_report`, `::test_c4_03_frozen_arrangement`, `::test_c4_04_enumerated_case`, `::test_c4_04_hypothesis_test_and_interval`, `::test_c4_04_mc_standard_error`, `::test_c4_04_synchronized_matrix_case`, `::test_c4_04_two_operations_are_distinct`, `::test_c4_05_bounds`, `::test_c4_05_pooled_row`, `::test_c4_06_primary_test` |
| the formulas appear literally in the design doc **next to the code** (S13) | `::test_c4_01_formula_boxes_are_transcribed_literally`, `test_c4_psr_dsr.py::test_the_p23_formula_strings_are_the_code_contract` |
| the facts-table seeds re-derived (`PSR(0)=0.9429868610`, `s0=0.5061205786`) | `::test_c4_01_cases` (the seed rows' `matches_facts_table` and their 10 reported digits) |
| the non-normal case; the declared-benchmark single-trial case (S13) | `::test_c4_01_cases`; `test_c4_psr_dsr.py::test_the_declared_benchmark_variant_needs_no_trial_family` |
| every undefined case refuses (S14) | `::test_c4_01_refusals` (all 10 rows); `test_c4_psr_dsr.py::test_the_refusal_table_is_total_over_the_closed_list`, `::test_c4_psr_dsr.py::test_the_refusal_order_is_the_documented_order` |
| the DSR-sensitivity mutation check — the diagnostic is live, not decorative | `test_c4_psr_dsr.py::test_the_dsr_sensitivity_moves_with_the_trial_count`, `::test_c4_psr_dsr.py::test_a_mutated_frozen_count_is_detected_by_the_sensitivity` |
| the headline-count test: reported N = the unique-evaluation count; every clustering-curve point present; the smallest cluster never silently chosen (S15) | `test_c4_psr_dsr.py::test_the_headline_count_is_the_registry_unique_evaluation_count` (a real C1 registry), `::test_c4_psr_dsr.py::test_the_report_has_no_field_that_names_a_selected_effective_count`, `::test_c4_psr_dsr.py::test_the_clustering_curve_uses_the_declared_thresholds_and_columns`; `test_c4_fixtures.py::test_c4_headline_count_is_the_unique_evaluation_count` |
| DSR > 0.95 is a diagnostic, never a posterior (S15) | `test_c4_psr_dsr.py::test_dsr_above_the_gate_is_a_diagnostic_never_a_posterior` |
| simulated normal returns ([G p.23]) | `test_c4_psr_dsr.py::test_psr_on_simulated_normal_returns_matches_an_independent_computation` |
| PBO over the complete preregistered family matrix incl. failed variants with vectors; `PBO unavailable`, never 0 (S12) | `::test_c4_02_overfitting_pattern`, `::test_c4_02_unavailable`; `test_c4_pbo.py::test_the_matrix_requires_every_preregistered_variant`, `::test_c4_pbo.py::test_unavailable_is_never_zero` |
| the conservative average-rank tie rule and its mutation reference | `::test_c4_02_overfitting_pattern` (the exemplar splits + the 12-row signature enumeration), `::test_c4_02_conservative_rule_is_load_bearing` (53/70), `test_c4_pbo.py::test_the_conservative_tie_rule_counts_the_median_tie` |
| the 8 → 16 block expansion only when blocks span ≥ 90 days | `::test_c4_02_block_expansion`; `test_c4_pbo.py::test_the_block_plan_is_8_or_16_and_never_anything_else` |
| the 0.20 warning gate as a diagnostic | `::test_c4_02_clean_family`, `test_c4_pbo.py::test_the_warning_gate_is_reported_beside_the_value` |
| null campaigns use the same selection and split code | `test_c4_pbo.py::test_one_code_path_for_real_and_null_families` (no campaign/world parameter exists) |
| CPCV membership/removed rows/embargo per split stored; the arrangement frozen and never optimized (S11) | `::test_c4_03_splits`, `::test_c4_03_frozen_arrangement`; `test_c4_cpcv.py::test_the_layout_is_frozen_and_carries_the_spec_values`, `::test_c4_cpcv.py::test_two_runs_produce_the_identical_arrangement`, `::test_c4_cpcv.py::test_the_removal_rule_is_exactly_the_label_and_the_embargo`, `::test_c4_cpcv.py::test_a_non_uniform_calendar_is_handled_by_the_rule` |
| the no-label-intersection assertion via the C2 dependency graph | `::test_c4_03_splits` (all 15 stored splits); `test_c4_cpcv.py::test_a_declared_feature_dependency_extends_the_purge`, `::test_c4_cpcv.py::test_a_violating_removal_is_detected`, `::test_c4_cpcv.py::test_feature_lookbacks_come_from_the_c2_dependency_graph` |
| the five paths and the covering property; median/IQR/worst | `::test_c4_03_paths_and_report`; `test_c4_cpcv.py::test_the_five_paths_are_the_five_factorizations_of_k6`, `::test_c4_cpcv.py::test_path_report_arithmetic` |
| the two bootstrap operations are distinct, separately tested; the add-one estimator; synchronized blocks (S4) | `::test_c4_04_two_operations_are_distinct`; `test_c4_bootstrap.py::test_the_two_operations_are_distinct_functions`, `::test_c4_bootstrap.py::test_the_centering_happens_before_resampling`, `::test_c4_bootstrap.py::test_the_add_one_estimator_is_load_bearing`, `::test_c4_bootstrap.py::test_the_seeded_plan_replays_random_dot_random_exactly` |
| every p-value prints its Monte-Carlo SE and the 0.001 note; the seed is logged | `::test_c4_04_mc_standard_error`; `test_c4_bootstrap.py::test_the_monte_carlo_standard_error_and_the_note_travel_with_every_p_value` |
| block lengths 7/14/30 and the > 30-day cap (the controller's A1 decision) | `test_c4_bootstrap.py::test_the_block_length_grid_and_the_cap_above_thirty_days` |
| a degenerate resample is excluded and counted, never zeroed | `::test_c4_04_hypothesis_test_and_interval`; `test_c4_bootstrap.py::test_a_degenerate_resample_is_excluded_and_counted` |
| the one declared family-wise primary test; Holm within the frozen family; all outcomes reported, never a switch (S16) | `::test_c4_06_primary_test`; `test_c4_primary.py::test_all_outcomes_are_reported_and_no_test_is_switched`, `::test_c4_primary.py::test_holm_step_down_on_a_larger_family`, `::test_c4_primary.py::test_a_complete_null_reports_every_outcome_and_rejects_none` |
| the bound values 2.9513 % / 4.6560 % / 6.1619 % and the pooled 0.7461 % computed, not counted (S20) | `::test_c4_05_bounds`, `::test_c4_05_pooled_row`; `test_c4_bounds.py::test_the_bound_is_computed_not_counted`, `::test_c4_bounds.py::test_the_closed_form_and_the_polynomial_solve_agree`, `::test_c4_bounds.py::test_the_gate_is_decided_per_design_and_a_pooled_pass_decides_nothing` |
| scope (PD51): every family statistic on discovery only; one named test proves no family-statistic code path reads a post-discovery artefact | `test_c4_region.py::test_no_family_statistic_code_path_reads_a_post_discovery_artefact`, `::test_c4_region.py::test_the_public_functions_split_into_gated_and_pure`, `::test_c4_region.py::test_every_region_gated_entry_point_requires_a_named_region`, `::test_c4_region.py::test_every_region_gated_entry_point_refuses_a_post_discovery_region` |
| no statistic returns NaN | `test_c4_determinism.py::test_no_statistic_returns_nan` (a 23-result sweep) |
| two-run determinism | `test_c4_determinism.py::test_two_runs_are_identical`, `::test_c4_determinism.py::test_the_seeded_bootstrap_reproduces_its_p_values_and_intervals`, `::test_c4_determinism.py::test_the_same_call_with_the_same_seed_writes_the_same_counts` |
| dependence reporting fed to the bootstrap ([G p.20]) | `test_c4_primary.py::test_the_dependence_report_carries_the_reported_estimator`; `test_c4_bootstrap.py::test_one_start_sequence_per_resample_for_every_column` |
| a family/plan argument that no data could produce refuses, never silently computes | `test_c4_psr_dsr.py::test_impossible_arguments_raise_and_are_never_results`, `test_c4_cpcv.py::test_inconsistent_partitions_and_layouts_refuse`, `test_c4_pbo.py::test_a_matrix_larger_than_the_plan_is_a_caller_error`, `test_c4_bootstrap.py::test_an_impossible_plan_refuses`, `test_c4_primary.py::test_unaligned_or_empty_families_refuse` |
| `make oracles` covers the c4 manifest and oracle | `Makefile` `oracles` recipe (manifest guard + `verify_oracle.py`, 514 checks) |

## 10. Escalations (reported, not resolved silently)

| # | Point | Authority is silent about | What the code does |
|---|---|---|---|
| ES-1 | the add-one p-value estimator `(1 + count)/(B + 1)` | [G p.20] fixes neither estimator | fixture R12 (ratified): add-one, with `count/B` computed as the mutation reference only |
| ES-2 | the correlation-clustering method behind "a documented correlation-clustering estimate" ([G p.23]) | the method is unnamed in [G] and in `specs/search_spec.yaml` (only the four thresholds, the family-count lower end and "never the smallest cluster" are frozen) | single-linkage (connected components of the `corr ≥ threshold` graph) as a **proposed default**, recorded in every report as `clustering_method`; the four thresholds are spec values; the report can never select a count |
| ES-3 | the PBO overlap-adequacy threshold ([G p.22] "sample overlap is inadequate") | [G] names no fraction | no code default: the plan's declared rows per block are a **caller input**; the code refuses `insufficient_common_overlap` when the measured common rows fall below it, or when either count is not positive (a zero-row block has no overlap to measure) |
| ES-4 | PD37's "the nearest length above the candidate's holding horizon when it exceeds 30 days" (fixture ambiguity A1) | the grid above 30 days is unnamed | **the controller's decision**: cap at the largest declared block (30 days), recorded explicitly whenever invoked; the certification horizons (1- and 5-day, PD46) never invoke it |
| ES-5 | the per-period Sharpe's standard-deviation convention | [G p.23] says only "same frequency for all terms" | the house D102 population estimator, reused from PB5 so PSR's Sharpe is the published Sharpe; the moments `g3`/`g4` are the plain standardised moments |
| ES-6 | a non-finite value inside a return series | not covered by [G p.7]'s reason codes (those are data reasons) | `missing_input` (fail closed: not an observation, and a NaN is never propagated) |
| ES-7 | the DSR *value* seed's selected trial (fixture A4) | the facts table pins only `s0` | fixture R4 (ratified): the selected trial is the PSR seed trial (`s = 0.1`, `T = 252`, `g3 = 0`, `g4 = 3`) |
| ES-8 | the CPCV path labeling and the per-path metric (fixture A2/A3) | [G p.22] names neither | the round-robin circle method with the covering property asserted (not a label), and the metric consumed as an input; only the reporting arithmetic (median/IQR/worst) is C4's |
| ES-9 | the 16-block expansion's input measurement | [G p.22]/PD34 give the rule, not the measurement | the caller passes the block span in calendar days; the fixture's own row (60 days → stay at 8) is the tested example |
| ES-10 | **CLOSED (feb3610): fixture defect found while satisfying file 04** (reported, re-derived and corrected by the independent fixture author; the fixture directory stays manifest-locked and owned by the fixture author) | `04_bootstrap.yaml` `enumerated_case.truncated_second_block_sums` stored `{s0: 18, s1: 15, s2: 12, s3: 9, s4: 6, s5: 6, s6: 3}`; its own `derivation` says "the second block is truncated to 6 rows (total 13): sum of X[s2] ... X[s2+5]", which on `X = 7 x 3, 6 x 0` gives `{18, 18, 15, 12, 9, 6, 3}` — the stored `s1…s4` were each 3 (one 3-valued row) short, and they disagreed with the fixture's **own** multiplicity table (e.g. the row `36/13` with starts `(1, 1)` requires `truncated(s1) = 18`). The same shift was in the centred sibling `centered_truncated_sums` (`z = X - 21/13`). The corrected fixture stores `{18, 18, 15, 12, 9, 6, 3}` and `{108, 108, 69, 30, -9, -48, -87}/13`; `verify_oracle.py` now pins both maps against the stated rule (not only against the multiplicity table), which the implementation's resampling rule reproduces | the implementation followed the stated derivation all along; `test_c4_fixtures.py::test_c4_04_enumerated_case` now asserts the whole corrected truncated map (the one-row-difference recording is gone); the centred sibling's correction leaves the enumerated case's outputs unchanged — the maximum centred resample mean stays `18/13`, so `::test_c4_04_hypothesis_test_and_interval` keeps `count_ge_observed = 0`, `p = 1/50` and the same percentile interval (that test does not read the centred maps; the fixture oracle pins them) |
| ES-11 | the CPCV path **labels** (fixture A2/R9) | the fixture's `P1…P5` are the five perfect matchings in the author's order; [G p.22] labels none | the code generates the matchings by the round-robin circle method and labels them `P1…P5` in generation order, so a label is a documented choice: the fixture test matches each generated path to the fixture's by its **split set**, then checks the covering property and the reported median/IQR/worst (the fixture's own R9 says the labeling is a choice and the covering property is the content) |
| ES-12 | the PBO half metric as stored | the fixture's `exemplar_splits.is_values`/`oos_values` record the half's four-block **sums** while its `procedure_transcription.selection` names "the half's mean block value" | the code computes the **mean** (the frozen metric) and the test converts the fixture's stored sums by the half size (four blocks), documenting the identity of the ranking |
| ES-13 | the DSR reference's `PhiInv(1 - 1/N)` at very large `N` | [G p.23] fixes `N > 1` and named undefined categories, but not a double-precision representability limit | beyond `N ~ 6e15` the term `1 - 1/(N*e)` (and beyond `~1.8e16`, `1 - 1/N`) rounds to exactly 1.0 and the quantile is undefined: the reference returns `Refused(invalid_denominator)` with a detail naming `N`, never a fabricated finite `z`; the boundary is the arithmetic, not a cap (a test pins the last defined count below it) |

## 11. Determinism and reproducibility notes

* The bootstrap's only randomness is `random.Random(seed)` consumed in the pinned order; the seed and
  the repetition count travel inside every result, so a receipt resolves the p-value back to its
  draws. No retries, no sleeps, no clock.
* Exactness boundaries are explicit: a `Fraction` in, an exact `Fraction` out where the fixture claims
  exactness; a float only through `Phi`/`PhiInv`/`sqrt`. The tests compare exact values exactly and
  transcendental values with the fixture's own rule (absolute 1e-12, or relative 1e-9 below 1e-6).
* No test loosens a tolerance, skips, xfails or deletes a check; the fixture oracle (514 checks) runs
  in `make oracles` unchanged, and the fixture directory is never edited by C4.
* The two stored-value comparisons follow the fixture's own rules as `verify_oracle.py` applies them:
  exact fractions compare exactly; a stored decimal compares with the SCHEMA's absolute 1e-12 /
  relative 1e-9 rule; and the two blocks whose stored decimals carry 10 places rather than 15 (the
  Monte-Carlo standard errors and the bound bracket checks) compare at the oracle's own tolerances
  for them (absolute 1e-9 and 1e-8), each labelled as such in the test next to the value.
