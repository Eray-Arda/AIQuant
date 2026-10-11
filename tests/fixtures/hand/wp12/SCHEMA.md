# WP12 hand-fixture schema (`schema_version: 1`)

Purpose: hand-derivable expected values for the equity reconciliation packet (Gate A3, [G p.12]) before the
builder writes `src/aiquant/recon/{compare,attribution,packet}.py` [G p.8, p.34]: common-date alignment,
missing-month handling, a rolling correlation window, mean/volatility ratios, plain-OLS beta/alpha with a
block-bootstrap CI, the arithmetic cumulative spread, the ten largest disagreement months, constituent
overlap, the triage triggers and the two labelled portfolio conventions.

Source of truth: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` pages 9 and 12;
`docs/plan_phase0a.md` WP12 (and WP13, the consumer); `docs/decision_log.md` D55, D66, D69, D73, D78, D79,
D81; the controller's WP12 brief (`/tmp/wp12_brief.md`) for the twelve frozen readings.
All securities, months and returns are fictional; no vendor data, no `src/`.

**Conditionality.** The twelve readings of section 2 are **proposed defaults frozen by the controller**
(fixture author asked to record them as `proposed default — frozen by controller, user review pending`).
Every expected value is the outcome under those readings. Details the controller did not fix (CI level,
percentile method and index rule, the seed value, the RNG semantics, the degenerate-resample rule, the
refusal codes) are recorded INPUTS of this fixture and are listed in section 11; they must not be frozen
into `specs/calibration_spec.yaml` without review.

| file | content |
|---|---|
| `SCHEMA.md` | this file |
| `00_inputs.yaml` | the twelve frozen readings (each derivation carries the frozen phrase), the constants, all synthetic input series (main, long, bootstrap, boundary cases, unit case, legs, constituents) |
| `01_alignment.yaml` | common-date alignment: overlapping labelled months, the missing-months table (reasons, never filled), the flat/unlabelled report, counts, long-series alignment |
| `02_metrics.yaml` | metric functions against hand values: means, mean ratio (with the zero-mean refusal), sample sd, vol ratio, correlation, OLS beta/alpha, the arithmetic cumulative spread at every month, the top-10 disagreement months with ties, the triage flags, and the boundary/refusal cases |
| `03_rolling.yaml` | rolling correlation: 36 overlapping-pair observations, obs-indexed, all required; 5 points, 35 `no_point` records, the calendar-locked mutation reference |
| `04_bootstrap.yaml` | the exact CI algorithm pinned twice: the exhaustive 49-resample enumeration and the fixed-seed 10000-resample case; block-layout geometry |
| `05_portfolio_conventions.yaml` | ECONOMIC_FACTOR_SPREAD (gross 2) vs FUNDED_RESEARCH_PORTFOLIO (gross 1) from the same legs, labelled separately, with the denominator-consistency mutation |
| `06_constituents.yaml` | Jaccard of held-name sets; a missing side and a both-empty pair are not computable, never 0 |
| `07_units.yaml` | percent -> decimal converted exactly once; the decimal twin proves it; the double-conversion mutation differs |
| `verify_oracle.py` | INDEPENDENT re-derivation (stdlib + PyYAML + fractions/decimal; imports no project code and nothing from the generator): `python3 tests/fixtures/hand/wp12/verify_oracle.py` (about 1 s; exit code 0 = all agree) |
| `build_fixture.py` | the generator that wrote `00`..`07`. A SEPARATE implementation from `verify_oracle.py` (deviation-based statistics, floor-index quantiles, in-process Fractions) kept for re-derivation, not a test dependency; deterministic (two runs byte-identical) |

Run `sha256sum -c MANIFEST.sha256` inside this directory. Fixtures are generated once and never edited by
hand to make a test pass; a suspected defect goes to `quant-fixture-author` for a documented re-derivation
(a note in `docs/decision_log.md`). Wiring `make oracles` is the builder's WP12 task, not this fixture's.

## 1. Encoding rules

- UTF-8 YAML, safe subset. Months are quoted strings `"YYYY-MM"`; never let a loader build date objects.
- **Numbers.** Every computed number is a mapping:
  - rational: `{fraction, decimal, decimal_is_exact}`; `fraction` is the EXACT reduced fraction (`"-2/5"`,
    integers as `"0"`); load with `Fraction(text)` and compare on it. `decimal` is exact when
    `decimal_is_exact`, otherwise rounded to 15 significant digits.
  - square root of a rational: `{exact_square, decimal, decimal_is_exact: false,
    decimal_significant_digits: 25, sign: positive|negative}`; `sign*sqrt(exact_square)` is the value;
    `sign` is always stated here (house WP10 states it only when negative). When the square is that of a
    rational, the value is given in the rational form instead.
  - A Float64 engine compares `float(decimal)` at 1e-10 absolute [G p.12]; an exact engine compares on the
    fraction / exact square. Plain YAML integers (counts, indices, block starts, ranks) are exact.
- **Refusals.** An undefined metric is `{status: not_computable, code: <CODE>, derivation: ...}`; never 0,
  never infinite, never filled. A refused metric yields a `null` triage flag with `flag_status` recorded.
- **Derivations.** Every record carrying a number sits under a `derivation:` string with the arithmetic
  step by step (formula, substituted sums, result); `verify_oracle.py` asserts this for every number.
- **Missing** is `null` plus a reason code from [G p.7] (`pre_listing`, `no_trade`, `outage`,
  `late_publication`, `schema_error`, `terminated`, `unknown`), never 0.
- Key order inside mappings is not significant; list order of `overlapping_months`, `points`,
  `resamples`, `sorted_beta/alpha`, `top10_disagreement_months` and `cases` IS significant.

## 2. The twelve frozen readings (FR1..FR12; derivation text carries the frozen phrase)

1. **FR1** monthly decimal returns; all comparisons on the OVERLAPPING months of both series.
2. **FR2** U21: comparisons on LABELLED segments only; a month where either series is undefined is
   SKIPPED and recorded in the missing-months table (never filled); flat/unlabelled months are reported
   separately and never enter a metric.
3. **FR3** rolling correlation: trailing window of the last 36 overlapping-pair monthly observations, all
   36 required, obs-indexed, not calendar-locked; a shorter tail produces no point, recorded as such.
4. **FR4** point estimates: plain OLS alpha/beta of the candidate on the benchmark, monthly; no
   Newey-West in the point estimate.
5. **FR5** uncertainty: moving-block bootstrap, block length 6 months, 10000 resamples, seeded (the seed
   is a recorded input); both the algorithm (exhaustive case) and a fixed-seed run are pinned.
6. **FR6** ratios: mean ratio (candidate mean / benchmark mean, refused at a zero benchmark mean) and
   volatility ratio on the sample (n-1) standard deviation (house convention, e.g. D79).
7. **FR7** cumulative spread: ARITHMETIC cumulative sum of the monthly differences (candidate -
   benchmark) in decimal return space; a compounded variant is a diagnostic only (probe, unasserted).
8. **FR8** top-10 disagreement months: |difference| descending, deterministic tie-break by earlier date.
9. **FR9** constituent overlap: Jaccard of held-name sets per overlapping month where both sides publish;
   a missing side is not computable, never 0.
10. **FR10** triage: correlation < 0.7 and vol ratio outside [0.5, 2.0] are INVESTIGATION TRIGGERS,
    flagged in the output, never acceptance gates.
11. **FR11** unit discipline: inputs are decimals; a percent-form input is converted exactly once.
12. **FR12** both portfolio conventions labelled separately: ECONOMIC_FACTOR_SPREAD (gross 2) and
    FUNDED_RESEARCH_PORTFOLIO (gross 1, consistent denominator per [G p.9]).

## 3. The synthetic data

- **Main series** (`00_inputs.yaml` `main_series`): 15 months 2023-01..2024-03, decimal returns in
  hundredths. Candidate (account): 2023-01 value 0.00 with NO segment (D69 U19), 2023-07 FLAT_UNAVAILABLE
  (value 0.00, reported separately), 2023-10 `late_publication` (value null). Benchmark: 2024-01 `outage`
  (value null). Overlap = the 11 labelled, defined months
  `[2023-02, 03, 04, 05, 06, 08, 09, 11, 12, 2024-02, 2024-03]`; differences (candidate - benchmark)
  `[-1/100, -1/25, +1/100, +1/100, +1/50, +1/100, -3/100, -1/25, 0, -9/100, +1/50]`.
- **Long series** (`long_series`): 42 months 2019-01..2022-06, exact five-value cycles assigned by
  calendar month (candidate `[1/100, 2/100, -1/100, -2/100, 0]`, benchmark
  `[2/100, -1/100, -2/100, 1/100, 0]`); 2019-10 candidate `no_trade`, 2021-01 benchmark `outage`.
  40 overlapping months; the 36th overlap falls in 2022-02.
- **Bootstrap case** (`bootstrap_case`): 12 months 2020-01..2020-12; the benchmark is constant 1/100 for
  obs 1..7, so the block starts 0 and 1 make a resample's OLS undefined (pinned degenerate case).
- **Boundary cases** (`boundary_cases`): correlation exactly 0.7 and exactly -0.7; vol ratio exactly 0.5,
  0.4999, exactly 2.0, 2.0004; both triggers firing (corr = 1/sqrt(5), sd ratio = sqrt(5)); a zero
  benchmark mean; a zero benchmark sd; a single overlapping month.
- **No-overlap case**: candidate 2020-01..2020-03 vs benchmark 2020-07..2020-09 (every metric refused).
- **Unit case** (`unit_case`): percent series `[2.5, -1, 0.5, 1, 0.125]`, its decimal twin and a benchmark
  `[2/100, 1/100, 0, -1/100, 1/100]`.
- **Legs case** (`legs_case`): R_high `[3/50, -3/100, 3/100]`, R_low `[0, 0, 0]` for 2024-01..2024-03.
- **Constituents case** (`constituents_case`): seven months with held-name sets; 2024-04 benchmark
  unavailable (`outage`), 2024-06 both sides empty.

## 4. Expected results (headline hand values; exact values in the YAML)

Main metrics (11 overlap months): mean candidate `-1/275`, mean benchmark `1/110`, **mean ratio `-2/5`**;
sample sd candidate `sqrt(137/1100000)`, benchmark `sqrt(731/5500000)`, vol ratio `sqrt(685/731)`
(within [0.5, 2.0] -> not flagged); correlation `sqrt(603729/2002940)` = 0.5490... (< 0.7 -> **flagged**);
beta `777/1462`, alpha `-619/73100`; arithmetic cumulative spread total **`-7/50`**, running sums
`[-1/100, -1/20, -1/25, -3/100, -1/100, 0, -3/100, -7/100, -7/100, -4/25, -7/50]`. Top-10 order:
2024-02 (-9/100), 2023-03 (-1/25), 2023-11 (-1/25), 2023-09 (-3/100), 2023-06 (+1/50), 2024-03 (+1/50),
2023-02 (-1/100), 2023-04 (+1/100), 2023-05 (+1/100), 2023-08 (+1/100); 2023-12 (0) is the 11th and the
only month outside the ten. Ties: the 0.04 pair, the 0.02 pair and the five-way 0.01 group are ordered
earlier-month-first. Compounded probe (unasserted) `-54046505367954099/312500000000000000`.

Rolling (file 03): 5 points at overlaps 36..40 (calendar spans 2019-01..2022-02, .., 2019-05..2022-06).
Point 1: Sxx `2843/360000`, Syy `683/90000`, Sxy `37/180000`, r = `+sqrt(1369/1941769)`; point 2 the same
magnitude with r negative; points 3-5 r = `-sqrt(1/807001)`, `+sqrt(1/807001)`, `-sqrt(1/807001)`.
35 `no_point` records (overlap indices 1..35, `INSUFFICIENT_OVERLAP_WINDOW_36`); a calendar-locked
36-month window 2019-03..2022-02 holds only 34 overlapping observations, hence no point.

Bootstrap (file 04): enumerated case 49 resamples, **4 degenerate** (both blocks from starts {0,1}),
45 valid; quantile indices floor(0.025*45)=1, floor(0.5*45)=22, floor(0.975*45)=43; CI beta
`[31/32, 37/11]`, CI alpha `[-19/1100, 9/800]`, medians beta `35/23`, alpha `9/2300`. Fixed-seed case
(seed 20261012, B = 10000): **781 degenerate / 9219 valid**; first ten block-start draws
`[3, 0, 6, 0, 0, 0, 4, 6, 6, 4]`; quantiles at indices 230/460/2304/4609/6914/8758/8988 with q25 beta
`37/34`, median beta `35/23` and alpha `9/2300`, q75 beta `3`; its CI bounds coincide with the enumerated
case because the resample statistic has finite support.

Portfolio conventions (file 05): economic spread `[3/50, -3/100, 3/100]` (mean `1/50`, sd² `21/10000`),
funded `[3/100, -3/200, 3/200]` (mean `1/100`, sd² `21/40000`); both return-to-volatility ratios squared
`4/21` (funding is leverage: the ratio is invariant, the levels differ); the mutation that mixes the
funded mean with the economic sd gives `1/21`.

Constituents (file 06): 2024-01 `1/2`, 2024-02 `0` (disjoint sets, DEFINED), 2024-03 `1`, 2024-05 `0`,
2024-07 `0`; 2024-04 `not_computable` (`..._MISSING_SIDE`, outage), 2024-06 `not_computable`
(`..._EMPTY_BOTH_SIDES`).

Units (file 07): percent `[2.5, -1, 0.5, 1, 0.125]` -> `[1/40, -1/100, 1/200, 1/100, 1/800]`; mean ratio
`25/24` and beta `25/104` identical from the percent input and the decimal twin; the double-converted
mutation gives beta `1/416` and a different mean.

## 5. The CI algorithm pinned by the fixture

Frozen semantics (recorded inputs, section 11): PRNG = stdlib `random.Random(seed)` (Mersenne Twister);
one `rng.randrange(K)` call per block draw, draws in resample order (b = 1..B) then block order, K = n -
block_length + 1; n_blocks = ceil(n / block_length); the final block is truncated to n observations; a
resample whose OLS is undefined is excluded and counted; the CI is the percentile interval with
`low = sorted_valid[floor(0.025 * n_valid)]`, `high = sorted_valid[floor(0.975 * n_valid)]` on the
0-based ascending list of VALID statistics. The exhaustive case lists all 49 resamples (`blocks_zero_based`,
`status`, `beta`, `alpha`) so a human can re-enumerate; the fixed-seed case records the counts, the first
ten draws and the output values.

## 6. Assertions the runner test must perform

1. Every value in files 01-07 on the exact fraction / exact square (or 1e-10 absolute for Float64);
   strings, integers, booleans and null exactly; list order where section 1 says it is significant.
2. Alignment: the comparison set is exactly the 11 overlapping labelled months; missing months appear in
   the missing-months table with their reason codes; flat/unlabelled months appear only in the separate
   report; neither enters any metric.
3. Ratio refusals: zero benchmark mean -> no mean ratio (code); zero benchmark sd -> no vol ratio (code);
   a single overlap -> mean ratio defined, vol ratio/correlation/beta refused; no overlap -> all refused.
4. Rolling: a point exists only with 36 overlapping observations; obs-indexed windows; the shorter tail
   is recorded as `no_point`, never a filled or partial value.
5. Bootstrap: the enumerated case reproduces all 49 resamples, the 4 degenerate exclusions and the CI
   bounds; the fixed-seed case reproduces the recorded counts, draws and quantiles.
6. Triage: equality at 0.7 / 0.5 / 2.0 is NOT flagged; 0.4999 and 2.0004 are; the flags are triggers
   (`is_acceptance_gate: false`), not pass/fail gates.
7. Conventions: the two conventions are labelled separately and produce different levels; the ratio is
   invariant under funding; the mixed-denominator mutation differs.
8. Units: percent input and decimal twin give identical metrics; the double conversion is detectable.
9. Determinism: regenerate twice -> byte-identical; no clock, no unseeded randomness beyond the recorded
   seed.

## 7. How the files were verified

`verify_oracle.py` is a second implementation by the same author from the inputs only: it re-derives the
alignment from the raw series, the statistics by the normal-equation/Cramer route
(`beta = (n*Sxy - Sx*Sy)/(n*Sxx - Sx^2)`, correlation and sample sd from the same raw aggregates), the
rolling points by re-slicing the overlap list, the 49 enumerated resamples from their block starts, the
fixed-seed run from the frozen RNG semantics with its own statistics and quantile selection, both
conventions, the Jaccard cases and the unit conversions, plus a list of literal hand values (mean ratio
-2/5, total spread -7/50, the top-10 order, corr exactly 7/10 not flagged, CI bounds 31/32 and 37/11,
median 35/23, 781 degenerate, 4/49 degenerate, q25 beta 37/34, economic/funded means 1/50 and 1/100,
ratios 4/21, mutation 1/21, Jaccard 1/2 / 0 / 1, converted series, beta 25/104 vs 1/416). It also checks
the number encoding (every fraction, every square root against its exact square and 25-digit decimal) and
that every number sits under a derivation. `python3 verify_oracle.py` reports per-file agreement; the
checked-in run: 8 files AGREE, 2256 checks, exit 0. Two generator runs are byte-identical.

## 8. Not covered

Newey-West or any HAC estimator (explicitly excluded from the point estimate), the outlier-attribution
order of [G p.12] (WP12 builder work), the D55 terminal-exposure panels (U-R8), net-of-cost panels, the
scatter plot itself, unavailable-rebalance handling, real data, and any acceptance decision (the packet
is a reconciliation report, not an alpha claim [G p.12]).

## 9. Ambiguities resolved by the fixture author (controller review pending)

The controller froze the twelve readings; the following were NOT specified and are recorded inputs of
this fixture, not project decisions:

1. CI level 0.95 and percentile (not BCa) method; the index rule `floor(q * n_valid)` on the 0-based
   ascending list of valid statistics.
2. The seed VALUE 20261012 and the RNG semantics (stdlib `random.Random`, `randrange(K)` per block draw,
   resample-then-block order). Any engine with a different RNG must reproduce the recorded outputs with
   THIS algorithm (`04_bootstrap.yaml` states it).
3. Degenerate resamples (constant benchmark block pair) are EXCLUDED and counted, and the quantile
   indices are computed on the valid count.
4. Refusal codes are fixture-local labels (`MEAN_RATIO_UNDEFINED_BENCHMARK_MEAN_ZERO`,
   `VOL_RATIO_UNDEFINED_BENCHMARK_SD_ZERO`, `VOL_RATIO_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS`,
   `CORRELATION_UNDEFINED_*`, `OLS_UNDEFINED_*`, `NO_OVERLAPPING_MONTHS`,
   `CONSTITUENT_OVERLAP_NOT_COMPUTABLE_*`); the builder should align them with the WP12 design before
   wiring tests.
5. The zero-benchmark-sd refusal and the both-empty-constituent refusal are natural extensions of FR6 /
   FR9 ("missing is never zero"); the exactly-at-bound readings (0.7, 0.5, 2.0 not flagged) follow FR10
   read literally ("corr < 0.7", "outside [0.5, 2.0]").
6. The unlabelled-month case uses D69 U19 ("sessions before the first execution have no segment") with
   the segment label `null` and a value of 0.00; it is reported separately like a flat month.
7. The fixture interprets "the last 36 overlapping-pair monthly observations" as an obs-indexed window
   (FR3) and gives the calendar-locked alternative as a mutation reference, not an assertion target.
