# WP12: the equity reconciliation packet (Gate A3) — design, written before code

Status: builder deliverable, written before code (fullstack-guardian step 3; frontend perspective N/A,
no UI — backend and security perspectives apply, section 12). The metric functions are built to the
fixture values, never the other way round: `tests/fixtures/hand/wp12/` (commit `337d79d`, accepted
D118, oracle 2,256 checks ALL AGREE) is the authority for every number in `recon/compare.py`, and
`tests/fixtures/hand/wp12/SCHEMA.md` §9 plus every `derivation:` string is part of the contract.

Sources read in full before coding: [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` pages 9 and 12 (quoted in
section 3); `docs/plan_phase0a.md` WP12 and WP13; `docs/decision_log.md` D117 and D118 (the frozen
method and fixture readings), with D46, D55, D66, D69, D73, D76, D78, D79, D81, D114 as they bear on
the inputs; `/tmp/wp12_brief.md` (the controller's eight-point brief); the whole of
`tests/fixtures/hand/wp12/` (`SCHEMA.md`, `00_inputs.yaml`..`07_units.yaml`, `MANIFEST.sha256`; never
edited by this work package); `reports/runner/performance.json`, `reports/runner/account_performance.json`,
`reports/wp11/accounting_factors.json`, `specs/calibration_spec.yaml` (FROZEN_v2); and
`src/aiquant/runs/{report,report2b,numbers}.py` for the house JSON conventions.

No research number is introduced. Every number this package publishes is read from a committed
report, is a plain statistic of such numbers (mean, sample (n-1) standard deviation, correlation,
plain-OLS beta/alpha, arithmetic cumulative sum, ratio, Jaccard), or is one of the frozen bootstrap
outputs of section 6. Nothing here is an alpha claim: the deliverable is a reconciliation report
([G p.12]).

## 1. Scope

Deliver (new): `src/aiquant/recon/compare.py` (pure metric functions), `src/aiquant/recon/attribution.py`
(the [G p.12] fixed-order outlier attribution and the matched-input slow-reference diagnostic),
`src/aiquant/recon/packet.py` (the real-data driver and report writer), `make recon-packet`, the
generators/oracles wiring in `make oracles`, and `tests/`. Consumed by WP13 (Gate A record: ENGINE
PASS / BENCHMARK STATUS per factor / DATA STATUS per task).

Out of scope: any new return computation (phase 2a/2b own theirs), any change to the fixtures, any
acceptance decision, any benchmark acquisition (WP5's `make acquire-benchmarks`), Sharpe/drawdown/
turnover at the account level (U21's `segment_combination` row stays `withheld`).

### 1.1 U21 and U-R8 are RESOLVED by D117 and implemented here

* **U21** (how comparisons combine segments): comparisons run on **labelled segments only**; a month
  where either series is undefined is **SKIPPED and recorded** in a missing-months table, never
  filled; flat/unlabelled months are reported **separately** and never enter a metric (D117 (a),
  FR2, D69/U19). The packet emits an explicit `alignment` block with the three disjoint sets.
* **U-R8** (months with unresolved terminal exposure): the **three D55 recovery scenarios** are
  reported **side by side**, with **no headline selection** (D117 (b), D55, D76).

## 2. Deliverable map

| path | content |
|---|---|
| `src/aiquant/recon/compare.py` | alignment, means, sample (n-1) variance/sd, mean and volatility ratios, correlation, plain OLS beta/alpha, arithmetic cumulative spread, top-10 disagreements, triage flags, Jaccard overlap, rolling correlation, moving-block bootstrap CI, percent→decimal, the two portfolio conventions |
| `src/aiquant/recon/attribution.py` | the fixed eight-step order; per-month attribution from pipeline evidence; the matched-input small-universe slow-reference diagnostic (WP3 `engine/ref_simulator.simulate`) |
| `src/aiquant/recon/packet.py` | real-data driver, report builder, markdown renderer, CLI (`python -m aiquant.recon.packet`) |
| `reports/wp12/packet.json`, `packet.md` | committed aggregates (repo-hygiene budget: < 10 MiB, guard `tests/unit/test_repo_hygiene.py`) |
| `data/reports/wp12/` | gitignored detail (only if a detail artifact is produced; see section 9.3) |
| `tests/unit/recon/`, `tests/repro/test_wp12_packet.py` | the tests of section 11 |

## 3. [G p.9] and [G p.12] requirements, verbatim

[G p.12] "Compare definitions before comparing returns": one row per factor listing sample dates,
security universe, exclusions, weighting, breakpoints, formation calendar, currency, sign and
normalization; **compare only overlapping dates, preserve missing months, convert percentage returns
to decimal exactly once**; a published long-short factor must not have the risk-free rate subtracted
a second time. The French histories can be revised; freeze the release.

[G p.12] "The reconciliation packet": scatterplots and rolling correlations, mean/volatility ratios,
regression beta and intercept with uncertainty, cumulative spread differences, constituent overlap
where available, and the ten largest disagreement months. **Gross** portfolios for methodology
comparisons, **net in a separate panel**. Equal-weight vs value-weight and liquid-screened vs broader
only as **declared diagnostic decompositions**. "For each outlier month, attribute the difference in
a fixed order: data availability, universe membership, corporate action or terminal return, signal
value, rank/breakpoint, weight, execution date, then cost. Re-run a matched-input small universe in a
slow reference implementation. This is more informative than tuning a lookback until correlation
rises."

[G p.12] Gate A: triage alerts "such as correlation below 0.7 or volatility ratio outside 0.5–2.0"
are **triage rules, not universal academic acceptance thresholds**; investigate alerts even if
performance is attractive. "The deliverable is a reconciliation report, not a claim of equity alpha.
Preserve the original failed results."

[G p.9]: ECONOMIC FACTOR SPREAD = unit long minus unit short, gross exposure 2, return `R_high - R_low`,
a published-factor comparison series, not a deployable account return. FUNDED RESEARCH PORTFOLIO =
`+0.5`/`-0.5` of starting equity, gross exposure 1, return `0.5(R_high - R_low)` before costs,
financing and cash treatment, and **the denominator must stay consistent across Sharpe, drawdown and
turnover reports**.

## 4. The frozen readings (D117/D118) this package implements

1. **FR1** monthly decimal returns; comparisons on the OVERLAPPING months of both series only.
2. **FR2** labelled segments only; an undefined month is skipped and recorded, never filled; flat and
   unlabelled months are reported separately and never enter a metric.
3. **FR3** rolling correlation over a trailing window of the last **36 overlapping-pair monthly
   observations**, **all 36 required**, **obs-indexed** (not calendar-locked); a shorter tail produces
   `no_point`, recorded.
4. **FR4** point estimates are **plain OLS** of the candidate on the benchmark, monthly; `beta =
   Sxy/Sxx`, `alpha = mean(y) - beta*mean(x)`; **no Newey-West** in the point estimate.
5. **FR5** uncertainty is a **moving-block bootstrap**, block length **6**, **B = 10,000**,
   **seeded**, both conventions labelled.
6. **FR6** ratios: mean ratio (refused at a zero benchmark mean) and volatility ratio on the
   **sample (n-1)** standard deviation; the zero-benchmark-sd refusal is a natural extension.
7. **FR7** cumulative spread = **ARITHMETIC** cumulative sum of the monthly differences
   (candidate − benchmark); a compounded variant is a **diagnostic only** (probe, unasserted).
8. **FR8** top-10 disagreement months by `|difference|` descending, **ties → earlier month first**.
9. **FR9** constituent overlap = per-month **Jaccard** of held-name sets where both sides publish; a
   missing side is **not computable, never 0**; a both-empty pair is also not computable.
10. **FR10** triage: `corr < 0.7` and vol ratio outside `[0.5, 2.0]` are **investigation triggers**,
    never acceptance gates. Read literally, equality at a bound is **NOT** flagged (0.7 not flagged,
    −0.7 flagged; 0.5 and 2.0 not flagged, 0.4999 and 2.0004 flagged).
11. **FR11** inputs are decimals; a percent-form input is converted **exactly once**.
12. **FR12** both conventions labelled separately; a case shows the two conventions giving different
    numbers from the same legs.

The CI algorithm **is** the fixture (D118 (2), SCHEMA §5): percentile interval at level **0.95**,
index rule `floor(q * n_valid)` on the 0-based ascending list of **valid** statistics, PRNG
`random.Random(seed)` with **seed 20261012**, one `rng.randrange(K)` per block draw, **resample order
then block order**, `K = n - block_length + 1`, `n_blocks = ceil(n / block_length)` with the final
block truncated, and a resample whose OLS is undefined **excluded and counted** (D118 (3)).

## 5. Data contracts

### 5.1 The fixture contract (`tests/fixtures/hand/wp12/`, read-only)

* Months are quoted strings `"YYYY-MM"`; **never** let a loader build date objects.
* Every computed number is `{fraction, decimal, decimal_is_exact}` (`fraction` is the EXACT reduced
  fraction, load with `Fraction(text)` and compare on it) or, for a square root of a non-square
  rational, `{exact_square, decimal, decimal_is_exact: false, decimal_significant_digits: 25, sign}`.
  A perfect square is given in the rational form instead. The comparison is therefore **exact**:
  the engine is exact, so it compares fractions and exact squares, never floats (SCHEMA §1).
* A refused metric is `{status: not_computable, code: <CODE>, derivation: ...}`; never 0, never
  infinite, never filled. A refused metric yields a `null` triage flag with `flag_status` recorded.
* List order of `overlapping_months`, `points`, `resamples`, `sorted_beta/alpha`,
  `top10_disagreement_months` and `cases` IS significant.

### 5.2 The packet contract (committed JSON)

House conventions of `runs/report.py` / `runs/numbers.py`: exact numbers through
`exact_number_json` (with `max_fraction_chars` publishing long fractions as
`fraction_chars` + `fraction_sha256`), canonical JSON (`sort_keys=True, indent=1`, trailing
newline), SHA-256 digests of the two written files printed by the CLI, **no wall-clock time** and no
float anywhere in the document. The report is a pure function of its inputs: two runs on the same
inputs give byte-identical files.

### 5.3 The real inputs available in this worktree

`reports/runner/performance.json` (phase 2a, `runner_phase2a_performance_v1`) carries, per factor and
decision date, `r_high`, `r_low`, `economic_factor_spread`, `funded_research_portfolio`, the three
D55 `recovery_cases`, `status`, `reason_code`, `details`, `holding_month_status`,
`terminal_event_count`/`_ids`, `stale_mark_count`/`_ids`, `holding_flag`. **Its numbers are published
as 15-significant-digit decimals plus `fraction_chars`/`fraction_sha256`; the exact fractions live
only in the gitignored `data/reports/runner/performance_detail.parquet`, which is absent here**
(section 9.1). The packet therefore parses the published **decimal text** with exact `Fraction`
arithmetic — the published decimals of a terminating fraction are exact; a non-terminating one is
carried at its published 15 significant digits and the derived statistics inherit exactly that
rounding, which the packet states in `header.input_precision`.

`reports/runner/account_performance.json` (phase 2b, `runner_phase2b_account_v1`, re-accepted under
D131) carries one row per factor × portfolio label × D49 cost scenario (1x/2x/3x) × D55 recovery
variant (1, 7/10, 0): **36 rows, all `status: complete` with 0 recorded engine raises** (the
D114-era artifact was all-`unavailable`; the D122 lesson — acceptance on content, not byte-identity
— applied). Each row carries the per-segment [G p.20] packet, the arithmetic facts of the
continuous ledger (`account.continuity`, `account.final_equity`, `account.ledger_identity`, the
totals and counts), and the plan-level `months` rows stay the scenario-independent source of the
per-month availability and segment tag. The numbers are already the house exact nodes
(`{fraction, decimal, decimal_is_exact}` / exact squares / `fraction_chars`+`fraction_sha256`); the
packet republishes them verbatim in `net_panel` and derives **no** account-level statistic from
them (U21 withheld; section 9.2, now closed).

## 6. Metric definitions (implemented in `recon/compare.py`)

All functions are pure; every randomness takes an explicit seed; no global state.

1. **Alignment** (`align`): given a candidate and a benchmark series over quoted months, produce
   (a) `overlapping_months` — months where BOTH sides are **labelled and defined**, ascending;
   (b) `missing_months` — every month where exactly one side is undefined, with that side and its
   reason code (a month where both sides are undefined appears once per side); (c) the separate
   `flat_or_unlabelled_months` report; (d) counts. Neither (b) nor (c) enters any metric.
2. **Mean** (`mean`) — the plain arithmetic mean of the aligned values; refused
   `NO_OVERLAPPING_MONTHS` when the overlap is empty.
3. **Sample (n-1) variance** (`sample_variance`) — `sum((x - mean)^2) / (n - 1)`, refused
   `SAMPLE_SD_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS` for `n < 2`. The **variance** is the exact
   rational; a published standard deviation is `sqrt_json(variance)`.
4. **Mean ratio** (`mean_ratio`) = `mean(candidate)/mean(benchmark)`; refused
   `MEAN_RATIO_UNDEFINED_BENCHMARK_MEAN_ZERO` when the benchmark mean is 0 (FR6).
5. **Volatility ratio** (`vol_ratio`) = `sqrt(var_c/var_b)` as an exact square; refused
   `VOL_RATIO_UNDEFINED_BENCHMARK_SD_ZERO` when the benchmark sd is 0, and
   `VOL_RATIO_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS` when either side has `n < 2` (FR6, D79 house
   convention for the sample sd).
6. **Correlation** (`correlation_squared` → sign + exact square) = `Sxy/sqrt(Sxx*Syy)`; refused
   `CORRELATION_UNDEFINED_ZERO_VARIANCE` when either S is 0, and
   `CORRELATION_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS` for `n < 2`.
7. **OLS** (`ols`) — plain OLS of the candidate on the benchmark: `beta = Sxy/Sxx`,
   `alpha = mean(y) - beta*mean(x)`; refused `OLS_UNDEFINED_BENCHMARK_VARIANCE_ZERO` when `Sxx = 0`
   and `OLS_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS` for `n < 2`. No Newey-West (FR4).
8. **Arithmetic cumulative spread** (`cumulative_spread`) — the running `sum(difference)` in decimal
   return space, one entry per aligned month, plus the total (FR7). The compounded variant is a
   probe published with `asserted: false` and no test depends on it.
9. **Top-10 disagreements** (`top_disagreements`) — `|difference|` descending, **ties → earlier
   month first**; the months outside the ten are listed too, so a month never disappears silently.
10. **Triage** (`triage_flags`) — `corr < 0.7` and `vol_ratio < 0.5 or > 2.0`, read literally
    (equality at a bound is not flagged); `is_acceptance_gate: false` always; a refused input metric
    yields `null` with `flag_status: "not_computable"`; an empty overlap yields `null` with
    `flag_status: "not_computable"`.
11. **Jaccard overlap** (`jaccard`) — `|A∩B| / |A∪B|` for held-name sets; refused
    `CONSTITUENT_OVERLAP_NOT_COMPUTABLE_MISSING_SIDE` when one side is missing (never 0) and
    `CONSTITUENT_OVERLAP_NOT_COMPUTABLE_EMPTY_BOTH_SIDES` when both are empty. Disjoint non-empty
    sets are a DEFINED 0 (the fixture's contrast case).
12. **Rolling correlation** (`rolling_correlations`) — a point only when a full trailing window of 36
    overlapping observations exists; otherwise a `no_point` record with
    `INSUFFICIENT_OVERLAP_WINDOW_36` and the available count. Obs-indexed, not calendar-locked
    (D118 (7)).
13. **Bootstrap CI** (`block_bootstrap_ci`) — section 4's algorithm, returning the counts, the sorted
    valid statistics, the quantile indices, the CI bounds and the medians; deterministic given the
    seed.
14. **Percent→decimal** (`percent_to_decimal`) — `value/100` exactly once, carrying
    `conversions_applied = 1`; calling it twice is detectable (`/10000`) and is asserted against
    (FR11).
15. **Portfolio conventions** (`convention_returns`) — from the legs `R_high`, `R_low`:
    `ECONOMIC_FACTOR_SPREAD` = `R_high - R_low` (gross 2) and `FUNDED_RESEARCH_PORTFOLIO` =
    `0.5*(R_high - R_low)` (gross 1). Both are returned **labelled**, never merged; the
    return-to-volatility ratio must be equal under the two conventions (funding is leverage) and the
    mixed-denominator mutation must differ (FR12, [G p.9]).

Every refusal is a `Refusal(code, derivation)` value; no metric ever returns a sentinel number.

## 7. Attribution (`recon/attribution.py`)

The **fixed order** is a module-level tuple, and it is enforced structurally: attribution is a fold
over the steps in that order, each step either claims the month (with its evidence) or abstains, and
the first claiming step decides. There is no API that lets a caller pick a later step first, and a
caller cannot pass a reordered list (`attribution_for_month` takes no order argument).

1. `DATA_AVAILABILITY` — the month is missing/unavailable on either side (reason code, details).
2. `UNIVERSE_MEMBERSHIP` — the eligibility/rebalance constraint (`BELOW_MIN_LEG_NAMES`,
   `BELOW_MIN_TOTAL_NAMES`, `eligible_count`, `leg_size`).
3. `CORPORATE_ACTION_OR_TERMINAL_RETURN` — unresolved terminal exposure (U-R8, D55): the terminal
   event ids/count and the three recovery scenarios.
4. `SIGNAL` — the holding flag (D79 (b)), a stale mark (D68, D78 U-R5/U-R6).
5. `RANK_OR_BREAKPOINT` — leg size vs the strict `k = floor(0.2 N)` / total-name constraints.
6. `WEIGHT` — the affected weights of the month.
7. `EXECUTION_DATE` — the segment/execution session (flat segment, `execution_session`).
8. `COST` — the cost scenario of the account path (phase 2b `cost_scenario`, `total_execution_costs`).

Each attributed month carries, per step, `status: "claimed" | "abstained"` **and** the raw evidence
that the step read (ids, counts, codes), so the packet's attribution is produced by the pipeline and
not by prose. The output also carries `order` (the eight steps) and `steps_evaluated` per month, so a
reader can verify that no step after the claiming one was consulted.

**Matched-input small-universe re-run** (`small_universe_diagnostic`): builds a `Scenario` for a small
universe from explicitly matched inputs and runs the WP3 slow reference implementation
`aiquant.engine.ref_simulator.simulate` (the oracle, `precision="exact"`), returning the per-session
equity and the ledger-identity residual. It is a **diagnostic**: it is a pure function, it never feeds
a number back into the packet, it never re-runs with a changed window, and it refuses with
`MATCHED_INPUTS_UNAVAILABLE` when the inputs it needs are not supplied. On the real packet the inputs
are not available in this worktree (section 9.1) and the diagnostic is recorded as refused; its
working path is exercised by tests on a constructed matched-input scenario.

## 8. What the packet computes, and from which series

### 8.0 The candidate series IS three-tracked, because U-R8 withholds the headline

The single most important structural fact of this run, read from `reports/runner/performance.json`:
**88 of the 92 available factor-months carry an unresolved terminal exposure**, so
`headline_available` is `false` and `economic_factor_spread` is `null` for them; only **4 months**
(two per factor) publish a headline value. The report therefore publishes its series **per D55
recovery fraction** (`cumulative[factor][track].points`, `recovery_fraction` in `1.0`, `0.7`,
`0.0`), each track carrying `monthly_spread`, `monthly_funded` and a status.

The packet's candidate series is exactly those published tracks: for each factor there are 59
calendar months per track, of which **46 are defined** and 13 are skipped (12 `skipped_missing_month`,
1 `skipped_holding_month_beyond_data`). There is **no headline series** to compare, and the packet
never selects a track — that is D117 (b) and D55 implemented literally. The tracks coincide exactly
on the 2 months per factor without an unresolved terminal exposure, which is why the panel publishes
`months_with_track_gap` (44 per factor) and the largest absolute track gap.

### 8.1 The packet's blocks

The packet is organised as **labelled panels**, so no number is ambiguous:

* `panels[factor][convention]` — both [G p.9] conventions, **always labelled separately** (FR12),
  each carrying its three D55 tracks side by side (mean, sample (n-1) sd, arithmetic cumulative sum,
  the mean/sd ratio per track) and its track-gap summary. Funding is pure leverage: the funded track
  of the same convention is exactly half the economic track, so the levels differ and the mean/sd
  ratio is invariant — the packet states the invariance rather than leaving one ambiguous label.
* `u_r8_terminal_exposure` — for each factor and every month with unresolved terminal exposure, the
  **three D55 recovery scenarios side by side** (1.0, 0.7, 0.0), no headline, no selection (D117 (b)).
* `comparison` — the [G p.12] candidate-versus-benchmark block. This is where the scatter, the
  rolling correlation, the mean/volatility ratios, the OLS beta/alpha with its bootstrap CI, the
  cumulative spread **difference**, the constituent overlap and the ten largest disagreement months
  live. The block is **presence-conditional** (section 9.1): with the frozen snapshot loaded from
  the gitignored `data/raw/{french,jkp}`, every computable member is computed per D55 recovery
  track and labelled convention through `recon/compare.py`; without it, every member is refused
  with its reason (`BENCHMARK_SERIES_UNAVAILABLE` for an absent snapshot, `BENCHMARK_READ_FAILED`
  for a present-but-unreadable one). `constituent_overlap` is always refused: neither side
  publishes held-name sets (FR9).
* `review_months` — the ten largest **result-driven** outliers of the reconstruction, attributed in
  the fixed order of section 7 from the pipeline's own evidence. This is a **declared diagnostic
  decomposition** in the sense [G p.12] allows, and its basis is stated in the document: the
  outliers are ordered by the **unresolved-terminal-exposure spread** of the month — the gap between
  its highest and its lowest D55 track, which is exactly the quantity U-R8 leaves unresolved. It is
  NOT presented as a benchmark disagreement (`comparison.top10_disagreement_months` is refused and
  empty); the packet labels the two separately and never lets one stand for the other.
* `alignment` — the U21 report per factor. Its three month sets are **disjoint by cause** and
  `disjoint: true` asserts that: a month is **defined** when the track publishes a factor return, a
  **flat/unlabelled** month is one whose phase-2b account row sits in a `FLAT_UNAVAILABLE` segment
  (D69/U19), and every other month with no value is **skipped** with its reason code. All tracks of a
  factor share the partition, which the block states.
* `net_panel` — the [G p.12] NET side ("Use gross portfolios for methodology comparisons and show
  net results in a separate panel"): the phase-2b ACCOUNT path mirrored row by row, carrying the
  per-segment [G p.20] statistics and the arithmetic facts of the continuous ledger **only**. No
  account-level Sharpe, drawdown or turnover is combined (U21 withheld, D73, D117 (a)); every D49
  cost scenario (1x/2x/3x) and every D55 recovery variant (1, 7/10, 0) is published side by side
  with `recovery_variant.is_headline` false and none is selected (D55/D76, D117 (b)); a
  factor-month's account availability is read from the account rows' own `status` (an unavailable
  run is refused with its recorded raise, never filled), and a report whose runs are all
  unavailable refuses the panel with `ACCOUNT_PATH_UNAVAILABLE` (section 9.2). The markdown renders
  the account table and every segment.
* `comparison`, `triage`, `matched_input_diagnostic`, `definition_table`, `readings`, `limitations`.

### 8.2 Definition table ([G p.12], plan WP12)

One row per factor: sample dates, security universe, exclusions, weighting, breakpoints, formation
calendar, currency, sign, normalization — read from `specs/calibration_spec.yaml` (FROZEN_v2) and the
reports' own headers, never re-derived. The accounting factors (value, profitability, investment)
appear as **diagnostic rows** carrying the label **"fundamental-panel evidence LIMITED" (E1)**;
**Value is UNRESOLVED (E3)** and its row carries the WP11 refusal wording verbatim rather than a
number.

## 9. Escalations (the last section by rule; see also the closing list)

### 9.1 WP12-E1 — **RESOLVED**: the benchmark bridge (presence-conditional comparison)

**Resolution (the D122 gap (i) fixer; `src/aiquant/recon/benchmarks.py` + `packet._comparison_block`).**
`.gitignore` excludes `data/`, so a worktree without the raw zone cannot compare; the packet now
separates the cases instead of refusing everything:

* **Loading.** The CLI finds the frozen snapshot at
  `data/raw/french/*/F-F_Momentum_Factor_CSV.zip` (the French momentum factor, the `momentum`
  comparator) and `data/raw/jkp/*/[usa]_[low_risk]_[monthly]_[vw_cap].zip` (the JKP `low_risk`
  theme, the `lowvol` comparator: [G p.10] names the external comparator as OSAP/JKP read at the
  closest definition — `specs/wp10_conventions.md` U-L8, `docs/plan_phase0a.md` — and WP5 acquired
  the low-risk theme for it, `specs/wp5_design.md` section 2.3). **Absent** (no archive under the
  root): `BENCHMARK_SERIES_UNAVAILABLE` with the searched path; **present but unreadable**:
  `BENCHMARK_READ_FAILED` with the path and the error, never reported as absence; **loaded**: every
  computable member is computed. More than one matching snapshot refuses too ([G p.12] freezes the
  release; the loader never guesses which archive to compare against), and the archive bytes are
  pinned by SHA-256, checked against the snapshot manifest when the manifest records one.
* **Layouts and units, handled exactly (FR11).** French: a prose preamble that states the
  missing-data codes (`-99.99`/`-999`), a ``,Mom`` monthly header with strictly increasing `YYYYMM`
  rows, an `Annual Factors:` block and a trailing `Copyright` line; the monthly values are
  **PERCENT** (the Ken French convention: `0.57` means `+0.57 percent`) and are converted to
  decimal **exactly once at load** (`/100` on the exact rational text; the conversion count is
  recorded per series in `comparison.benchmark_inputs`). JKP: the header
  `location,name,freq,weighting,n_factors,date,ret`, every row `usa,low_risk,monthly,vw_cap` with a
  month-end date and a **DECIMAL** `ret`, read as published (zero conversions; the decimal scale is
  the WP5-corroborated one — `specs/wp5_design.md` section 2.3: correlation 0.964, slope 0.959
  against the French momentum factor in decimal space). No float is constructed anywhere.
* **Alignment (FR1/FR2, U21, D117 (a)).** The benchmark is sliced to the OVERLAP with our defined
  factor-months (the report's HOLDING months). A month missing on the benchmark side is SKIPPED and
  recorded with a reason code from [G p.7] — `pre_listing` before the release's first month,
  `unknown` for a gap or for the sentinel the release itself marks — and never filled; a benchmark
  month our report does not define never enters the calendar.
* **Series and members.** Because U-R8 withholds the headline (E7), the comparison runs per D55
  recovery track and per labelled [G p.9] convention — nothing is selected (D117 (b), FR12). Every
  member is computed by the fixture-pinned `recon/compare.py` functions: the scatter pairs, the
  36-observation rolling window (FR3), the FR6 mean/volatility ratios, plain OLS with the seeded
  moving-block bootstrap (FR4/FR5, D118 (2)), the FR7 arithmetic cumulative spread and the FR8
  top-10 with the earlier-month tie-break. The FR10 triage flags are published per series with the
  firing series listed in `triage.alerts` (a single top-level flag would require selecting one
  series, which D117 (b) forbids). `constituent_overlap` stays refused with
  `CONSTITUENT_SERIES_UNAVAILABLE`: a published factor series carries no held-name sets, and a
  missing side is never 0 (FR9).
* **Without `data/`** (a fresh worktree: this repository's own default) the packet keeps the honest
  refusal this section originally documented — every member `not_computable` with
  `BENCHMARK_SERIES_UNAVAILABLE` and the searched path, `benchmark_present` false for both factors,
  `triage` null with `flag_status: "not_computable"`. That state is the honest input to WP13 for
  such a checkout; nothing is fabricated and no number moves without the raw snapshot.

### 9.2 WP12-E2 — **RESOLVED (D131)**: the net panel carries the real account path

**Resolution (this fixer; `packet._net_panel_block`, `_account_rows`/`_account_run_status`).**
[G p.12] requires "gross portfolios for methodology comparisons and net results in a separate
panel". The gross (academic) panel is phase 2a's; the net panel is phase 2b's
`account_performance.json`, **re-accepted under D131: 36/36 accounts `status: complete`, 0
recorded engine raises** (the D114-era artifact the escalation was written against was
all-`unavailable`, U23 at the first execution). The panel now:

* **mirrors the report row by row** — every account row as published (identity, `status`,
  `engine_raises`, the per-segment [G p.20] packet, and the arithmetic facts of the continuous
  ledger: `continuity` with `account_return_from_equities` vs `account_return_from_segment_chain`,
  `final_equity`, `ledger_identity`, the totals and counts). Nothing is re-derived and nothing is
  curated; `net_panel.accounts == account_performance.accounts` is asserted by test;
* **combines nothing** (U21 withheld, D73): the account level carries only ledger arithmetic — no
  account-level Sharpe, drawdown or turnover exists in the panel, and the report's own
  `segment_combination` statement is carried verbatim;
* **selects nothing** (D55/D76, D117 (b)): all 3 cost scenarios × 3 recovery variants per factor
  and label are published side by side, every `recovery_variant.is_headline` is false, and the
  panel states the rule;
* **reads availability from the account rows' own `status`** (the fixer brief's join rule): a
  factor-month's account path is available only when the rows that publish it are complete, and an
  unavailable run is claimed by the attribution's data-availability step with its raise codes read
  from the report (never a hardcoded claim). A report whose runs are ALL unavailable — the
  D114-era state — still yields the `ACCOUNT_PATH_UNAVAILABLE` refusal, now with the counts and
  the raise codes read from that report's own `summary`;
* **carries a condition-based limitation** (the hardcoded all-unavailable sentence is gone): the
  `limitations` entry between `LIMITATIONS_HEAD` and `LIMITATIONS_TAIL` is generated from the
  report's own `summary` (e.g. "36 of 36 account runs are complete and no run is unavailable
  (0 recorded engine raise(s))"), so it can never go stale again.

Evidence at the fixer tree: `make recon-packet --allow-dirty` ×2, byte-identical — packet.json
`c87998ec5c020943…`, packet.md `6b6a8076af7ac6f1…`; the comparison block is byte-identical to the
D122-era committed one (the frozen snapshots are unchanged). The controller re-runs the pair at
the clean commit for the recorded determinism evidence.

### 9.3 ESCALATION WP12-E3 — constituent overlap has no source in the committed reports

[G p.12] asks for "constituent overlap where available". The committed reports carry no held-name
sets: phase 2a publishes only counts, ids of flagged/stale/terminal names and digests, and the
per-name detail is the gitignored `data/reports/runner/performance_detail.parquet`, absent here.
Constituent overlap is therefore `not_computable` with code `CONSTITUENT_SERIES_UNAVAILABLE`, never 0
(FR9). Consequence for the repository budget: the packet needs no `data/reports/wp12/` detail
artifact at all; the directory is created only if a future benchmark run produces one.

### 9.4 ESCALATION WP12-E4 — `make check` was RED on the accepted base (fixed here)

At the accepted base (`cfc8eda`, D118) `uv run ruff check .` failed with **182 errors, all in
`tests/fixtures/hand/wp12/build_fixture.py`**, and `ruff format --check` reported the same file: the
WP12 generator is the only hand-fixture script missing the `# ruff: noqa` / `# fmt: off` header that
every other generator (`pb2`, `pb3`, `pb4`, `pb5`, `wp11`, …) carries, and the `extend-exclude` list
in `pyproject.toml` covers `verify_oracle.py` and `verify_derivations.py` but not `build_fixture.py`.
`make check` could not be green at the base.

Fix, following the two precedents (`89b910c "Lint gate fix (D46)"`, `1454cca "oracle ruff exclude
(D46 intent)"`) and **without touching the fixture** (which is manifest-locked and owned by
`quant-fixture-author`): `tests/fixtures/hand/*/build_fixture.py` is added to the ruff
`extend-exclude` list. The fixture bytes and `MANIFEST.sha256` are unchanged; the oracle still runs
in `make oracles`. The fixture author may additionally add the header for consistency in a future
re-derivation; no re-derivation is requested by this work package.

### 9.5 ESCALATION WP12-E5 — `performance.json` publishes decimals, not exact fractions

The committed phase-2a report replaces a fraction longer than 200 characters with
`fraction_chars` + `fraction_sha256`; the real monthly returns are 996–2010 characters long, so
**every** real monthly return is published as a digest plus a 15-significant-digit decimal. The
packet's derived statistics therefore inherit that 15-digit rounding. This is stated in
`header.input_precision` and in `limitations`. The 1e-10 absolute comparison rule of SCHEMA §1 is
the rule for a Float64 engine; this package is exact, so its own comparisons against the fixtures are
exact and no tolerance is used anywhere.

### 9.6 FIXTURE DOCUMENTATION DISCREPANCIES (no re-derivation requested)

Two prose values in `tests/fixtures/hand/wp12/SCHEMA.md` §4 disagree with the YAML data in the same
commit. The YAML is the assertion target and is correct in both cases; the SCHEMA prose is stale.
Neither affects any assertion (the compounded probe is `asserted: false`), so no fixture change is
requested — recorded here so WP13 and the reviewer see it.

1. SCHEMA §4 prints the main candidate sample sd as `sqrt(137/1100000)`; `02_metrics.yaml`
   `sd_candidate.exact_square` is `137/110000`, and the fixture's own `vol_ratio` `sqrt(685/731)`
   only holds with `137/110000` (`(137/110000)/(731/550000) = 685/731`). The YAML is right.
2. SCHEMA §4 prints the compounded-spread probe as `-54046505367954099/312500000000000000`;
   `02_metrics.yaml` gives `-2229401307807246573/15625000000000000000`, which is what
   `prod(1+c) - prod(1+b)` actually equals on the fixture's own 11 differences. The YAML is right.

### 9.7 ESCALATION WP12-E6 — `data/reports/wp12/` and the matched-input re-run

Because of E1–E3 the packet writes no gitignored detail artifact and the matched-input small-universe
re-run has no real inputs to consume; it is exercised on a constructed matched-input scenario in
tests and recorded as `MATCHED_INPUTS_UNAVAILABLE` in the packet. If a future run has `data/`, the
diagnostic becomes live without a code change.

### 9.8 ESCALATION WP12-E7 — the candidate series has NO headline value in this run (U-R8 is not an edge case)

Read from the committed report rather than assumed: of the 92 available factor-months, **88 have
`headline_available: false` and a null `economic_factor_spread`** because they carry an unresolved
terminal exposure, and only **4** (two per factor) publish a headline. The report's own series is
therefore published **per D55 recovery fraction** (`cumulative[factor][track].points`), and the packet
reads exactly those tracks (section 8.0). Consequences for WP13 and the reader:

* There is **no single candidate series** to correlate against a benchmark: a single "candidate"
  series would require SELECTING a D55 scenario, which D117 (b) forbids. The benchmark bridge
  (section 9.1, E1 RESOLVED) therefore runs the comparison **track-wise and convention-wise**
  (`rho` against `rho`), which is the only reading that does not select one. With the snapshot
  absent, that reading is refused, not resolved by selection.
* `months_with_track_gap` is 44 per factor, and the largest absolute track gap on the economic
  convention is **0.01689437028777633** (momentum, 2023-02-28's holding month). That number is the
  size of the reconciliation's own uncertainty and is published rather than hidden.
* The packet does not treat this as a defect: U-R8 is unresolved by design (D55/D76) and the packet's
  job is to report the three scenarios side by side, not to resolve them.

### 9.9 ESCALATION WP12-E8 — the plan's "ten largest disagreement months" cannot come from a benchmark here

The plan (and [G p.12]) define the ten outliers as the largest candidate-versus-benchmark disagreements.
With E1 the benchmark side does not exist, so that member is refused and its month list is empty
(`comparison.members.top10_disagreement_months.months == []`). To keep the fixed-order attribution
meaningful and driven by real evidence — and because U-R8 is the dominant unresolved quantity of this
run — the packet publishes a **separately labelled** `review_months` block: the ten largest
result-driven outliers ranked by the unresolved-terminal-exposure gap, each attributed in the fixed
order. The two blocks are never conflated, and the packet states the review basis in full. **If the
controller intended the attribution to run on a benchmark comparison only, the block should be renamed
or withheld** — that is a controller decision, not the builder's, and it is recorded here rather than
silently decided.

## 10. Invariants

* **I1 determinism** — two runs on the same inputs give byte-identical `packet.json` and `packet.md`;
  no wall-clock, no unseeded randomness, every random draw takes the recorded seed.
* **I2 exactness** — every published number is an exact `Fraction` (or an exact square plus its
  25-significant-digit decimal); no float is constructed anywhere in `recon/`.
* **I3 no filling** — a missing or undefined month is skipped and recorded, never 0, never carried.
  Missing is never zero and always carries a reason code from [G p.7].
* **I4 one conversion** — percent→decimal happens exactly once; nothing downstream divides by 100
  again.
* **I5 order** — the attribution order is the [G p.12] order and cannot be reordered by a caller.
* **I6 label discipline** — both conventions are labelled separately; no headline is selected among
  the three D55 scenarios; no alpha is claimed; the accounting factors carry E1 LIMITED and Value
  carries E3 UNRESOLVED.
* **I7 no fabrication** — a requirement whose inputs are absent is refused with a code and a reason.

## 11. Acceptance-test mapping (`docs/plan_phase0a.md` WP12 §Tests)

| plan test | test |
|---|---|
| metric functions against hand values | `tests/unit/recon/test_compare_fixtures.py` — every value of `01`–`07` on the exact fraction / exact square, list order where significant, every refusal code, the 49-resample enumeration and the fixed-seed draws/counts/quantiles |
| common-date alignment | `tests/unit/recon/test_compare_alignment.py` — the 11 overlapping months, the two missing months with reasons, the two flat/unlabelled months in the separate report, and that neither enters a metric |
| a missing-month case | same file — the 2023-10 `late_publication` / 2024-01 `outage` case, plus the no-overlap case where every metric is refused |
| single percent→decimal conversion | `tests/unit/recon/test_compare_units.py` — percent input and decimal twin give identical metrics; the double conversion differs |
| the attribution order is enforced | `tests/unit/recon/test_attribution.py` — the fold cannot be reordered, a month attributed at step *i* never consults step *j > i*, and the eight steps are the [G p.12] order |
| the packet is regenerated bit-identically from the manifest | `tests/repro/test_wp12_packet.py` — build twice in-process, byte-identical; the committed artifact re-derived from the committed reports; and the two `make recon-packet` runs recorded in `docs/verification_log.md`. In a checkout WITHOUT `data/` the test never skips: the two presence-dependent blocks (`comparison` and `triage`) are excluded from the byte comparison and asserted to be the honest refusal state (`not_computable`, null flags, no alerts), while the data-full path compares every byte |
| two conventions labelled separately | `tests/unit/recon/test_compare_conventions.py` — different levels, invariant ratio, mixed-denominator mutation differs; `tests/unit/recon/test_packet.py` asserts both labelled panels per factor |
| triage flags | `tests/unit/recon/test_compare_triage.py` — the boundary readings (0.7 / 0.5 / 2.0 not flagged, −0.7 / 0.4999 / 2.0004 flagged) and `is_acceptance_gate: false` |
| (brief) missing months preserved | `test_compare_alignment.py` and `test_packet.py` |
| the benchmark bridge: presence-conditional comparison (section 9.1) | `tests/unit/recon/test_benchmarks.py` — the loader on real-shaped synthetic ZIPs (French percent, sentinel statement, annual block and Copyright footer; JKP decimal `ret`, month-end dates), percent→decimal exactly once with the percent series and its decimal twin identical through the fixture-pinned metrics, absent vs present-but-unreadable never merged, ambiguity and manifest-digest refusals; `test_packet.py` — absent refuses with the searched paths, unreadable refuses `BENCHMARK_READ_FAILED`, loaded computes every member and each member equals the pinned `compare` function on the packet's own pairs, the benchmark is sliced to our defined months with every skip recorded, the triage flags are per series |
| the net panel: the [G p.12] separate NET panel mirrors the re-accepted account report (section 9.2) | `test_packet.py` — `net_panel.accounts` equals the committed report's rows exactly (36/36 complete, per-segment return/drawdown/Sharpe/session facts, `continuity.agrees`, the sample decimals), the availability join counts (36/36 complete runs; 188/48 factor-month plan rows), all three recovery variants side by side with `is_headline` false and the U21 combination `withheld`, and no account-level Sharpe/drawdown/turnover key anywhere; a constructed all-`unavailable` report still refuses `ACCOUNT_PATH_UNAVAILABLE` with the raise code read from that report |

Also covered: the rolling window and the 35 `no_point` records (`test_compare_rolling.py`), the
bootstrap enumeration and the fixed-seed run (`test_compare_bootstrap.py`), and the packet's claims
and refusals (`test_packet.py`); the bridge's loader and presence-conditional cases
(`test_benchmarks.py`, `test_packet.py`). 130 tests across the ten unit files plus the twelve
reprodu tests.

Also: `make oracles` gains the wp12 manifest check and `verify_oracle.py` (house pattern, D46);
the two-run determinism evidence is in `docs/verification_log.md` (the bridge pair at the fixer
tree: packet.json `1daa8523…`, packet.md `fa237306…`; the earlier all-absent pair: packet.json
`439cb534…`, packet.md `b488fdfe…`).

## 12. Backend and security perspectives (fullstack-guardian step 4)

* **Backend.** Pure functions, no I/O in `compare.py`/`attribution.py`; the only writer is
  `packet.py`, which writes through the house atomic writer to a fixed path, creates the parent
  directory, and never writes outside `reports/wp12/` (detail, when it exists, goes to the
  gitignored `data/reports/wp12/`). Inputs are read-only paths; a missing input file is a hard error
  with a clear message, never a silent empty series.
* **Security.** No network, no secret, no environment variable, no `.env` read; nothing is printed
  that is not a number, a digest or a reason string; no data is committed under `data/`; the
  committed report stays inside the repository hygiene budget (guard test in
  `tests/unit/test_repo_hygiene.py`) and carries no per-name detail.
* **Deliverables checklist.** Design doc (this file) written before code; implementation; tests
  (section 11); documented refusals; the two-run determinism evidence recorded in
  `docs/verification_log.md`.

## 13. Failure modes

| failure | behaviour |
|---|---|
| an input report is absent or unreadable | `packet.py` raises with the path; nothing is written |
| the overlap is empty | every metric refused `NO_OVERLAPPING_MONTHS`; triage `null`, `flag_status: not_computable` |
| the benchmark mean or sd is 0 | mean ratio / vol ratio refused with the FR6 code; never 0, never infinite |
| one overlapping month | mean and mean ratio defined; sd, vol ratio, correlation, OLS refused |
| a rolling window is short | `no_point` with `INSUFFICIENT_OVERLAP_WINDOW_36`; never a partial value |
| a bootstrap resample is degenerate | excluded and counted; quantiles on the valid count |
| a constituent side is missing or both are empty | not computable with the FR9 code; never 0 |
| the benchmark series is unavailable (absent snapshot) | the comparison member is refused with `BENCHMARK_SERIES_UNAVAILABLE` and the searched path |
| the benchmark snapshot is present but unreadable | the member is refused with `BENCHMARK_READ_FAILED` and the error, never reported as absence |
| more than one benchmark snapshot matches | refused with `BENCHMARK_READ_FAILED` ([G p.12] freezes the release; no guessing) |
| the comparison overlap is empty, or shorter than the bootstrap block | every member refused `NO_OVERLAPPING_MONTHS`; the bootstrap refuses `BOOTSTRAP_UNDEFINED_INSUFFICIENT_OBSERVATIONS` (never a filled number) |
| a metric is refused | the triage flag is `null` with `flag_status: "not_computable"`, `is_acceptance_gate: false` |
| a huge exact fraction | `max_fraction_chars` publishes `fraction_chars` + `fraction_sha256` (house rule) |
