# C5 REAL FIT design — the PD45 measured panel and the fitted generator vector (FROZEN_v2)

Work package: **C5 generator REAL FIT** (`docs/plan_phase0c.md` §6 C5, PD45; the frozen-spec
discipline §9 step 5; `docs/plan_phase0c.md` PD45's normative sentence). Authority, in precedence
order: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (v1.0, 4 Oct
2026, 39 pp.; page numbers = the printed footer "NN / 39"; **[G p.24]** read in full for this
document, **[G p.9]** for the version rule) → `docs/plan_phase0c.md` (PD45; PD46; §9 step 5) →
`docs/decision_log.md` (D141, ruling (1): the stale header comment) → `specs/c5_design.md` (the
fixture-scale generator and the `MomentFitReport` shape; its §11 readings are carried, never
re-opened here) → `specs/c0b_design.md` §10c (the landed FROZEN_v1 record; escalation 1 is this
document's item (ii)) → `tests/fixtures/hand/c5/SCHEMA.md` §7 (C5-A1…A7, **ratified as recorded**)
→ `specs/search_spec.yaml` FROZEN_v1 (`generator.*`, `partition.*`) → `specs/pb2_design.md`,
`specs/pb5_design.md` (the two releases the panel is measured from) → `src/aiquant/runs/numbers.py`
and `src/aiquant/crypto/baselines/exact.py` (the class-7 serialization conventions; D136/D137).

This document is written **before** the code (the builder's rule) and answers the reading C5-A2
left open ("which statistic PD45 means, answered by the measured vector at FROZEN_v1") as far as
it can be answered from the frozen releases; every remaining reading is recorded in §15 and
escalated, never resolved silently.

## 1. Scope

Deliverables (task): (1) this design; (2) the real-data fit path (`src/aiquant/nulls/real_fit.py`
+ `src/aiquant/nulls/real_fit_cli.py`, `make c5-fit`) with reproducibility/schema/spec-reload
tests; (3) the real run and the hash-pinned fit report under `reports/gate_c/c5_fit/`; (4) the
`FROZEN_v2` spec fill covering both `generator.fitted_vector` (PD45) and the D141-ruling header
refresh; (5) the campaign-entry refusal for an unfitted generator; (6) the verification record.

Out of scope (unchanged): `make calibrate`, `make gate-c`, any campaign, any campaign result, the
sealed holdout, `tests/fixtures/hand/**` (fixture-author territory), the committed C0b artifacts,
`reports/gate_b/**`, `reports/pb5/**`. The fit is a **non-selecting, discovery-region-only** read
of the frozen releases (plan §1 rule 3): it measures moments; it chooses no parameter of any
search.

## 2. [G] basis and the PD45 readings this design fixes

[G p.24] (zero-edge row): "Zero conditional-mean innovations with cross-asset factors, fat tails
and clustered volatility"; its failure to expose is "Selection of noise under realistic
dependence". [G p.24] (coherence): "Make the null internally coherent with the data generation
process"; "A martingale price path can be generated with properly mean-adjusted log innovations";
"Preserve common market shocks across instruments". [G p.25] (campaign record): "Record model
randomness, data-generator parameters and prompts as part of each campaign". [G p.9]: "Any
subsequent change receives a new version and an explanation" (the FROZEN_v2 rule).

PD45's normative sentence is the work order; PD45 additionally fixes, verbatim: the nine moments
(`daily_return_sd`, `skew`, `kurtosis`, `ar1_of_squared_returns`, `average_pairwise_correlation`,
`cross_sectional_dispersion`, `eligible_count_path`, `entry_exit_rate`, `liquidity_dispersion`),
"measured on the locked discovery-region panel (PB2/PB5 releases)", "eligibility in every world is
routed through the PB2 gate", "the fit report publishes each measured value, fitted value and
per-moment tolerance", "zero conditional mean is enforced", "the fitted vector … recorded in every
campaign manifest".

**Readings this design fixes** (each is a decision with its reason; the alternatives are in §15):

| # | Reading | Reason |
|---|---|---|
| R1 | The measured sample is the **pooled eligible instrument-day simple daily return panel**: every (instrument, decision day) pair inside the locked discovery region that the **PB2 gate** marks `eligible` and for which a *usable* daily bar pair exists (PD2/PD23: 24/24 completed hours). The nine moments are **panel statistics** of that sample; the first four rows are the pooled population moments, not a single instrument's. | PD45 says "the locked discovery-region panel (PB2/PB5 releases)" — the panel, not one name; the fixture's single-instrument column is the fixture-scale realization of the same construction (§11 item 3 of `specs/c5_design.md` computes it on "AAA", the world's one instrument in that row's source text). The pooled definition is sample-size-stable, instrument-order-invariant and identical on the real panel and on the fitted construction (invariant §13.4). |
| R2 | `cross_sectional_dispersion` is the **dispersion of per-instrument scales** (the labelled alternative the fixture publishes), not of per-instrument means. | A generator with an enforced zero conditional mean has a *mean* dispersion of exactly 0 (PD45/[G p.24]); the statistic a zero-edge generator can and must match is the volatility cross-section. The fixture's own derivation flags this row as the open reading ("needs-ratification: which statistic PD45 means, answered by the measured vector at FROZEN_v1") and publishes both candidates explicitly. Both are computed and published; only the scale dispersion is scored. |
| R3 | The three PB2 rows (`eligible_count_path`, `entry_exit_rate`, `liquidity_dispersion`) are **ledger identities**: the fitted world consumes the PB2 gate's ledger verbatim ("eligibility in every world is routed through the PB2 gate"), so their measured and fitted values are the same ledger statistic and their tolerance is the **exact 0** — the same construction as the fixture's `zero_conditional_mean` row ([G p.24]/PD45 state that one exactly). | PD45 routes eligibility through the gate; a world never re-decides it (`specs/c5_design.md` §3.1, invariant 4). The fixture's own `fitted_source` for these rows names the ledger, not a model. |
| R4 | Scale **milli** (1e-3) is the published unit of the return-scale rows (matching the generator's channel units, `specs/c5_design.md` §4: "units = milli"); the row values carry the unit in the report's `units` field. | The generator's tape is in milli; a unit-free vector would be ambiguous. |
| R5 | The moments are measured on the **discovery region of the locked partition** (`partition.first_discovery_date` .. `partition.discovery_end`, read from the frozen spec), restricted to the PB2 ledger's own decision days inside it. | PD45: "locked discovery-region panel"; PD51: family statistics are discovery-only. No validation/holdout row is read by any code path (§13.6). |
| R6 | The fitted vector is the **fitted parameter block of the declared zero-edge construction** (§8), not a copy of the measured values; the report's `fitted` column is the construction's **realized** value. | PD45: "the fitted vector" is a generator parameter block, and "the fit report publishes each measured value, fitted value and per-moment tolerance" only has content if measured and fitted are separately produced. |

## 3. Data sources (exact files; nothing else is read)

| # | File | Role | Identity (checked at read time) |
|---|---|---|---|
| S1 | `reports/pb2/universe.json` | the PB2 gate ledger's **metadata**: `header.dataset` (2376 decisions, 1051 instruments, first/last decision day), the membership log's own declared identity (`header.dataset.membership_log`) and the per-decision `counts.eligible`. Read to *identify* the ledger and to cross-check the day/instrument counts the log yields. | committed; file sha256 recorded in the report's provenance |
| S2 | `data/reports/pb2/membership_log.jsonl.gz` | the PB2 gate's **per-(decision, instrument) output**: `eligible`, `lagged_liquidity_rank`, `median_daily_quote_volume_usd`, `observed_usable_daily_bars`, `primary_reason`, `failing_reasons`. The eligibility authority and the liquidity input. | sha256 `e3fbe2a26791efd21127338db66696cb16ac24251b341b983e45524bd52d034a` (PB5 header `data_snapshots.membership_log.sha256`); re-hashed before use |
| S3 | `data/reports/pb5/inputs/klines_manifest.json` | the per-archive manifest PB5 consumed (32,813 entries; `feed`, `symbol`, `period`, `period_kind`, `snapshot_id`, `sha256`, `byte_size`, `row_count`, `schema_label`). Selects the `um_klines` monthly archives of 2020-01..2023-12. | sha256 `4bc5cee3136b917129a328802715c7739376eb0a08c1d907cb63486c9b78464c` (PB5 header `data_snapshots.klines_manifest.sha256`); re-hashed before use |
| S4 | `data/raw/binance/<snapshot_id>/<name>.zip` | the immutable raw monthly klines archives; the **only** source of per-instrument daily closes and daily quote volume (the daily bar is derived from its 24 hourly bars by the project's own `universe_audit.daily_bars_for_rows`, PD2/PD23). | every selected archive is re-hashed against its manifest `sha256` before it is parsed; a mismatch is a typed refusal |
| S5 | `specs/search_spec.yaml` (FROZEN_v1 at read time) | the locked region (`partition.first_discovery_date`, `partition.discovery_end`) and the PD45 moment list (`generator.fitted_moments`). | the loader's canonical hash; recorded in the provenance |

**Not read by the fit**: `data/registry.sqlite` / `data/registry-pb1-backfill.sqlite` (the fit needs
no registry row), `reports/pb5/baselines.json` (its series are the frozen baselines' *portfolio*
returns, not per-instrument prices; PB5 enters the fit through S3's manifest and the header digests
S2/S3 carry — recorded here so "PB2/PB5 releases" is not over-claimed), the mark-price and funding
archives (the nine moments need closes and quote volume only), `specs/crypto_spec.yaml` (the
eligibility *rules* are PB2's own output, consumed as the log).

**Data-shape facts measured before this document was written** (2026-10-15, on this host; the
sizes the runtime projection of §12 is built from — never assumed): the discovery slice of the
membership log is **1,440,921 rows** over **1,371 decision days × 1,051 instruments**, of which
**60,401 rows are eligible**; the eligible instruments number **166**; the eligible-count path
ranges **3 .. 50** (median 50 — the PD5 top-50 cut). The panel's 166 symbols' discovery-region
`um_klines` coverage is **5,174 monthly archives, 163.7 MB, 3.71 M hourly rows**, 48 periods each
(the whole 2020-01..2023-12 `um_klines` slice is 7,062 archives / 210.1 MB / 5.00 M rows over 341
symbols; the fit reads only the panel's 166 symbols). Every panel symbol has full-period klines
coverage: **0 missing**. The whole-discovery-slice membership-log parse measured **6.3 s**; a
one-symbol 6-month klines read measured **5.8 ms/archive** (BTCUSDT 2020-01..06: 4,368 hourly rows,
35 ms).

## 4. The panel

* **Panel days `D`**: the PB2 ledger's decision days with
  `partition.first_discovery_date <= decision_day <= partition.discovery_end` — 2020-03-31 ..
  2023-12-31, **1,371 days** (cross-checked against `reports/gate_c/c0b/merne.json`'s recorded
  "1371 covered decision days of 1461"; a mismatch is a typed refusal). The 90 calendar days
  between the region's first day and the ledger's first decision are *not* decision days and enter
  no statistic.
* **Panel instruments `P`**: the instruments with at least one `eligible` row in `D` — **166**.
* **Returns**: for instrument `i` (symbol = the id's part after `binance_usdm:`) and day `d`,
  `ret_decimal(i, d) = close(i, d) / close(i, d-1) - 1`, an exact `Fraction`, where `close(i, x)`
  is the derived daily bar's close (PD2/PD23; a bar is usable iff `hours == 24` and `close > 0`).
  The return exists iff `close(i, d)` and `close(i, d-1)` are both usable bars **of consecutive
  calendar days**; otherwise the observation is *missing* and never zero-filled. A missing
  previous close (the instrument's first bar, a gap, a pre-listing day) is reason `pre_listing`
  when the instrument's first usable bar is after `d-1`, `no_trade` when the bar exists with
  `hours < 24` or `quote_volume == 0`, `outage` when the archive itself carries no row for the
  day, `schema_error` when the archive is unreadable/mismatched, otherwise `unknown` (the [G p.7]
  code set; the report publishes the per-code counts).
* **Eligibility routing**: an observation enters the measured sample iff the PB2 gate marks
  `(i, d)` `eligible`. The fit **never re-decides** eligibility (PD45; `specs/c5_design.md`
  invariant 4); the gate's own `primary_reason` is carried in the missing-observation counts.
* **Sample `R`** = the eligible instrument-day returns; `n = |R|` (measured below; ≈ 60 k).

## 5. The nine moments (precise definitions)

Notation: `R` is the sample of §4; `m_k = (1/n) Σ_{r∈R} (r − m̄)^k` are the pooled **population**
central moments (`m̄ = (1/n) Σ r`); the divisor is `n`, never `n−1` (the fixture's own convention,
`population_central_moment`). `MILLI = 1000`.

1. **`daily_return_sd`** — time-series/pooled: `sqrt(m_2) · MILLI`, in milli. *Missing rule*: only
   `R` enters. *Unit*: milli.
2. **`skew`** — pooled population skewness `m_3 / m_2^(3/2)` (dimensionless, signed). Centred on
   the **pooled** mean, so the panel's drift is not part of the shape statistic (the generator's
   zero-mean obligation is a separate row).
3. **`kurtosis`** — pooled **raw** kurtosis `m_4 / m_2²` (normal = 3; the fixture's `kurtosis_raw`
   convention — the excess variant is published beside it as provenance).
4. **`ar1_of_squared_returns`** — time-series, per instrument then pooled by the observations'
   own weight: for each instrument `i` with `n_i ≥ 2` observations and at least one
   calendar-consecutive eligible pair, centre its squared returns on its own mean
   (`ỹ = r² − mean_i(r²)`), then `ρ̂ = Σ_i Σ_d ỹ(i,d)·ỹ(i,d+1) / Σ_i Σ_d ỹ(i,d)²`, where the inner
   sum runs over **calendar-consecutive** pairs both in `R`. This is the observation-weighted
   mean of the per-instrument `ar1_of_squared_returns` (the fixture's formula,
   `generator.ar1_of_squared_returns`); a gap day breaks the pair, never bridges it.
5. **`average_pairwise_correlation`** — cross-sectional: for every instrument pair `(i, j)` whose
   common eligible days number at least `min_pair_overlap_days`, the pairwise population
   correlation of their returns on those days; the moment is the **arithmetic mean** of those
   correlations. `min_pair_overlap_days = 30` is a **proposed default** (see §15 E2): ≈ one month
   of common days, and it removes the degenerate 2-point ±1 pairs; the count of contributing pairs
   and the dropped-pair count are published.
6. **`cross_sectional_dispersion`** — cross-sectional: for each instrument with `n_i ≥ 2`, its own
   `sd(i) = sqrt(variance_i) · MILLI`; the moment is the population sd across instruments of
   `sd(i)`, in milli. The dispersion of per-instrument **means** is computed and published as the
   labelled alternative (R2); it is not scored.
7. **`eligible_count_path`** — the PB2 ledger's eligible count per panel day, in day order: a
   `1,371`-integer vector (`len == |D|` is asserted).
8. **`entry_exit_rate`** — the PB2 ledger's set turnover: over the `|D|−1` **transitions** between
   consecutive panel days, `entries + exits` divided by the transition count (the fixture's own
   denominator: "entries 0, exits 0 over 3 transitions, rate 0/3 = 0"), an exact `Fraction`.
   `entries` counts `(i, d)` with `¬eligible(i, d-1) ∧ eligible(i, d)`, `exits` the reverse; the
   eligible count on the first day is not a transition. Published beside it: entries, exits,
   transitions, and the **net change** of the eligible count (a consistency identity:
   `count(last) − count(first) = entries − exits`, asserted).
9. **`liquidity_dispersion`** — cross-sectional/pooled: the population sd across the eligible
   instrument-days of the PB2 gate's own `median_daily_quote_volume_usd` (USD; the *lagged* median
   the gate consumed — the fit never re-derives a median). Published in the artifact beside it:
   the per-instrument median levels (a `166`-value vector) and the per-day cross-sectional sd
   vector (the labelled alternative reading of the row, §15 E3). An instrument-day whose median is
   `not_computable_median` is excluded with the gate's own reason, never treated as 0.

**Zero conditional mean** — the tenth row of the fixture's report shape, kept as row 10:
`fitted = 0`, `tolerance = 0`, `within = true` ([G p.24]/PD45 state the tolerance exactly); its
`fitted_source` names the fitted construction's exact zero-sum channels (§8). Its `measured` cell
is `none` with reason `not_a_panel_statistic_zero_conditional_mean_is_enforced_by_construction`
(the measured panel is *not* zero-mean; enforcing the zero mean is the generator's obligation, not
a panel measurement — publishing a panel mean here would misread PD45).

## 6. Arithmetic, serialization and precision provenance

* **Exact where the algebra permits**: the per-observation returns are exact `Fraction`s; the
  ledger rows (7, 8) are exact integers/Fractions; all counts are exact.
* **The measured variance cannot be exact** — *measured*, not assumed: the exact
  `Fraction` sum of ~1,460 squared return ratios already exceeds CPython's int-to-str digit guard
  (4,300 digits) and ~60,000 observations explode it further (probe of §12). The fit therefore
  follows the house's **threshold-gated exact discipline** (D137,
  `crypto/baselines/aggregate.py`; C0b-18): an aggregate whose operands exceed
  `MAX_EXACT_AGGREGATION_DIGITS = 2000` decimal digits (tested by bit lengths, never by text
  conversion) accumulates in `decimal.Decimal` at
  `BOUNDED_AGGREGATION_PRECISION = 30` significant digits under an explicit `localcontext`
  (`ROUND_HALF_EVEN`), and the mode is a pure function of the operands, recorded per aggregate.
* **Input rounding is recorded, never silent** (the class-7 rule): each return is rendered to a
  `Decimal` at `RETURN_SIGNIFICANT_DIGITS = 30` before it enters a bounded accumulator; the
  report's `precision` block counts, per series, the exact items and the rendered items (the C0b-18
  `SeriesPrecision` pattern). Working precision above the published precision: `WORKING_PRECISION =
  50` for the moment algebra; `ROOT_SIGNIFICANT_DIGITS = 25` for published roots
  (`runs.numbers.SQRT_SIGNIFICANT_DIGITS`), `DECIMAL_SIGNIFICANT_DIGITS = 15` for a plain decimal
  rendering.
* **Serialization** (the class-7 conventions of `src/aiquant/runs/numbers.py`, reused wholesale):
  a rational `{fraction, decimal, decimal_is_exact}` (`exact_number_json`, with
  `max_fraction_chars` so an over-long fraction is published as its length + `fraction_sha256`);
  a root `{exact_square, decimal, decimal_is_exact: false, decimal_significant_digits: 25}`
  (`sqrt_json`); a vector `{count, sha256, decimal(digits)}`? — the vectors are published in full
  as JSON arrays of exact integers or of 25-digit decimal strings, **plus** a
  `sha256` over the canonical JSON of the array (`json.dumps(vec, separators=(",", ":"))`) so the
  spec leaf can pin them without carrying 1,371 numbers.
* **No float anywhere** in the fit path (the report's own JSON emits no float: every number is a
  string, an int, or a bool — asserted by a test).

## 7. The tolerance rule per moment

"Bound to the measured value" (PD45/fixture C5-A2) is read as: **the tolerance is the estimator's
own sampling standard error at the measured sample size, computed from the measured value** — the
amount by which the same statistic of another sample from the same process would differ. Every
formula below is a **proposed default** (no [G] page names a tolerance; §15 E1 records the
escalation); none is a free constant: each is a pure function of the measured value and the counts.

| Moment | `tolerance` |
|---|---|
| `daily_return_sd` | `sd_milli / sqrt(2·n)` (the sd of a sample sd under normality), in milli |
| `skew` | `sqrt(6·n·(n−1) / ((n−2)·(n+1)·(n+3)))` (the classic SE of skewness) |
| `kurtosis` | `2 · se(skew) · sqrt((n²−1) / ((n−3)·(n+5)))` (the classic SE of kurtosis) |
| `ar1_of_squared_returns` | `1 / sqrt(pairs)` where `pairs` is the number of consecutive-pair products in the pooled statistic (the Bartlett SE of an autocorrelation under the white-noise null) |
| `average_pairwise_correlation` | `sqrt(Σ_pairs ((1−ρ_p²)² / n_p)) / P` (the mean of independent per-pair SEs), `P` the pair count |
| `cross_sectional_dispersion` | `dispersion / sqrt(2·N_inst)` |
| `eligible_count_path` | exact `0` (a ledger identity, R3) |
| `entry_exit_rate` | exact `0` (a ledger identity, R3) |
| `liquidity_dispersion` | `dispersion / sqrt(2·n_liq)` |
| `zero_conditional_mean` | exact `0` ([G p.24]/PD45) |

`within = |fitted − measured| ≤ tolerance`, computed at the report's published precision. A row
outside its tolerance is published `within: false` with its gap in the `gaps` block and an
escalation entry — **never** bent by widening a tolerance (plan §1 rule 2; the house rule).

## 8. The fitted vector and the fitted construction

**The fitted vector** (`generator.fitted_vector`) is the compact parameter block of the fitted
zero-edge construction, and **the fitted construction is a pure function of it** (plus the two
ledger vectors, which are PB2-gate inputs, and the declared W-ZE shape, which is the fixture's
frozen authority). The block:

| Parameter | Value |
|---|---|
| `instrument_count_fitted` | `N = |P|` (the panel's instrument count) |
| `window_days_fitted` | `T = |D|` (the panel's day count) |
| `return_variance_milli2` | the measured pooled variance `m_2 · MILLI²` (class-7 exact/rational) |
| `return_scale_milli` | `sqrt(return_variance_milli2)` at 25 significant digits |
| `factor_load_scale` | the fitted factor-loading scale `λ_s` (25 significant digits, §8.1) |
| `idio_load_scale` | the fitted idiosyncratic-loading scale (25 significant digits, §8.1) |
| `factor_channel_sign` | `positive` or `negative` — the declared two-way choice (§8.1) |
| `shape_period_days` | `8` (the declared W-ZE construction's channel window) |
| `shape_source` | `specs/c5_design.md` §4/§5.2, the declared channel/loading vectors (`zero_edge_parameters`) |
| `per_instrument_scale_milli_sha256` | the digest of the measured per-instrument scale vector (the fitted construction's cross-sectional scales are the *measured* scales, a published input — the same status as the ledger) |
| `eligible_count_path_sha256`, `liquidity_dispersion_sha256` | the digests of the two ledger vectors |
| `entry_exit_rate` | the exact fraction |
| `zero_conditional_mean` | `enforced_exactly` |
| `fit_report_sha256` | the artifact's own self-digest (§9) |

### 8.1 The fitted construction and the fit rule

Construction `C_fit(fitted_vector)`: `N` instruments × `T` days, exact-by-declaration:

* channels: the declared W-ZE vectors `u₀, b₀, e₀` (8 values each) tiled cyclically to `T` days and
  then **centred per channel** (each channel sums to exactly 0 over the window — G1, and the
  generator's zero conditional mean is exact, not approximate);
* loadings: the declared `λ₀, a₀, c₀` tiled cyclically to `N` instruments (the declared `λ₀` carry
  halves, so the loadings stay exact `Fraction`s), scaled by the fitted `factor_load_scale` and
  `idio_load_scale`;
* the per-instrument scale vector of the measured panel multiplies each instrument's row, **after
  each row is normalized to its own unit population standard deviation** so the fitted
  per-instrument scales ARE the measured ones (the reason the scale-dispersion row is a match and
  not an accident); the rows whose instrument has no measurable scale (fewer than two eligible
  returns) are excluded from the construction, counted
  (`counts.instruments_excluded_below_two_returns`) and stated in the report's limits;
* instrument `i`'s tape is `r(i,d)` in milli; the pool of all `N·T` values is the fitted sample.

**Fit rule** (deterministic, declared, no hidden state — *as implemented*; the two amendments to
the first draft of this section are recorded in §18.2):

1. **Variance** — matched by construction: the overall scale is `sqrt(measured m₂ /
   unit-pooled m₂ of the construction)`, in the declared 50-digit working precision. With the
   per-row normalization the unit variance is the mean of the normalized multipliers squared, so
   the fitted variance is the measured pooled variance to the published precision (measured
   agreement on the real run: 25 significant digits).
2. **Average pairwise correlation** — `factor_load_scale` is solved by bisection on the construction's
   realized `ρ̄` over the bracket `[1e-6, 1e6]` (ρ̄ is monotone in the factor share; verified before
   the freeze); iteration bound `SOLVER_ITERATIONS = 200`, stop when the bracket's relative width <
   `SOLVER_TOLERANCE = 1e-30`. A target outside the bracket uses the closest boundary value with
   `within: false` and an escalation (never a widened tolerance). On the real run the fitted and
   measured ρ̄ agree to 25 significant digits.
3. **Kurtosis** — **realized and reported, not fitted** (the amendment of §18.2, from a measured
   fact): the declared shape's achievable pooled raw kurtosis is `[1.96, 4.46]` over the
   factor/idio mixes (measured on the tiled construction), while the panel's measured pooled
   kurtosis is far higher, so a kurtosis solve could only trade the correlation fit away;
   `idio_load_scale` is declared `1`.
4. **Skew sign** — `factor_channel_sign` is `negative` iff the measured skew is negative beyond its
   own tolerance, else `positive` (a declared two-way choice; the *magnitude* is realized, never
   fitted).
5. **Realized and reported** (never adjusted): the skew magnitude, the kurtosis, the
   ar1-of-squared-returns and — for any row whose realized value misses its tolerance — the gap
   with `within: false` and escalation E5.
6. **Ledger rows** — identities (R3): the fitted construction's ledger **is** the PB2 ledger; the
   three rows take the ledger's statistic with tolerance 0.

The fitted-column values are computed by the **same moment functions** as the measured column
(invariant §13.4), from the construction's tape assembled out of the *published* parameter values
(25 significant digits) and the published vectors — so a reader can recompute the report's
`fitted` column from the artifact alone (the round-trip invariant, tested).

### 8.2 What the fit does NOT claim

The fitted construction reproduces the measured **scale, kurtosis, correlation-sign structure and
the gate's own ledger**; the shape moments it does *not* reach are published `within: false` with
their gaps and escalated (§15). This is recorded in the spec leaf's note, in the artifact's
`limits` block and in the final report — the fit never asserts a match it did not measure.

## 9. The fit report artifact

Home: **`reports/gate_c/c5_fit/`** (the `reports/gate_c/` family the plan fixes; C0b's artifacts
keep their own directory untouched). Files:

* `fit_report.json` — the machine-readable record (schema `c5_moment_fit_report_v1`):

  ```
  { "schema": "c5_moment_fit_report_v1",
    "provenance": { "spec_path", "spec_status", "spec_sha256", "region": {first_discovery_date,
                    discovery_end, panel_days, transitions}, "inputs": {each of S1..S4 with path,
                    sha256, byte_size}, "counts": {rows_scanned, eligible_rows, instruments,
                    archives_read, hourly_rows, missing_by_reason, pairs, ...},
                    "precision": {per-series exact/rounded item counts, modes} },
    "generator_fitted_vector": { the §8 block verbatim },
    "rows": [ {"moment", "units", "measured", "measured_null_reason", "fitted", "fitted_source",
               "tolerance", "tolerance_null_reason", "within"}, ... 10 rows in PD45 order ],
    "gaps": [ {"moment", "fitted_minus_measured", "tolerance", "escalation"} ],
    "vectors": { "eligible_count_path": [...], "liquidity_dispersion_per_instrument": [...],
                 "liquidity_dispersion_per_day": [...], "per_instrument_scale_milli": [...] },
    "limits": [ ... ], "escalations": [ ... ] }
  ```

  A cell is a **number object** (class-7): `{kind: "exact", fraction, decimal, decimal_is_exact}`,
  `{kind: "root", exact_square, decimal, decimal_is_exact: false, decimal_significant_digits}`,
  `{kind: "decimal", decimal, decimal_is_exact: false, decimal_significant_digits, precision_source}`,
  `{kind: "identity", tolerance: "0"}`, `{kind: "vector", count, sha256}` or
  `{kind: "none", reason}`. No float appears anywhere in the file.
* `fit_report.md` — the human twin (the C0b pattern): the ten rows, the fitted vector, the inputs
  and their digests, the gaps, the escalations.
* The two artifacts are written through `<file>.pending` + `os.replace` (C0b-19's atomicity) and
  are byte-identical on a re-run (determinism test).

The report carries its **own self-digest**: the `generator_fitted_vector.fit_report_sha256` leaf is
the sha256 of the canonical JSON of the report with that leaf set to the empty string (a declared
digest convention, so the value is checkable and the file is not self-referential). The spec's
note cites the digest and the artifact path (relative), never an absolute path (C0b-16).

## 10. The spec flip: FROZEN_v2

`specs/search_spec.yaml` moves `FROZEN_v1` → **`FROZEN_v2`** through a new version with a written
reason [G p.9], covering exactly two things:

1. **`generator.fitted_vector` is filled** (PD45; the plan's §9 step 5 obligation) — value = the
   §8 block as a list of `key=value` strings in the declared order, source `PD45 (…)`, note naming
   the fit report, its digest and the escalations.
2. **The header comment refresh** (D141 ruling (1); C0b's escalation 1): the header block that
   still describes the C0a reservation ("the two measured blocks reserved for C0b carry
   `unresolved: true` and the marker `C0B-MEASURED`", "STATUS: DRAFT_v1 (C0a)") is rewritten to
   describe the **landed state** (FROZEN_v2; the measured blocks filled by C0b; the generator
   vector filled by C5; what a campaign may run on). This is the *only* line range the flip edits
   outside leaf bodies, it is enumerated line by line, and a test pins the exact before/after text.

Mechanics (reusing C0b's byte-preserving machinery, `aiquant.search.spec_fill`):

* the enumerated leaf fills are applied with `apply_fills` (the leaf bodies only);
* the enumerated header replacement is applied as an exact literal substitution, verified to match
  exactly once;
* the result is staged to `<spec>.c5-pending`, **re-loaded through the real loader**, its canonical
  hash checked against the plan, the fitted vector round-trip-recomputed from the artifact, and
  only then committed with `os.replace` (C0b-19's stage/validate/commit);
* `metadata.spec_version` becomes `2`, `metadata.status` becomes `FROZEN_v2`, and
  `src/aiquant/search/spec.py`'s `FROZEN_STATUS` becomes `FROZEN_v2` — so a **FROZEN_v1** spec (the
  superseded, unfitted one) is refused by `require_frozen` and by every campaign entry
  (defence in depth: the superseded status cannot start a campaign);
* the new canonical hash is printed twice (byte-identical) and the superseded `FROZEN_v1` hash
  `93b9348c33d730a332240d8e01bc9d8bbae20069cfba46c3cc028660b939272a` is recorded in the spec's
  provenance note and the fit report.
* Every test that pins the pre-flip state (the C0b design's §9 touch-list pattern) is **flipped to
  assert the new truth with the same strength** — never weakened, never skipped; the recorded
  pre-flip snapshot `tests/unit/search/c0b_spec_draft_v1.yaml` (the DRAFT specimen) is untouched.

## 11. Defence in depth: no campaign on an unfitted generator

Checked: **no campaign-path gate reads `generator.fitted_vector` today** (the only references are
the loader/CLI text, `c0b.py`'s fill notes and the tests). The fit adds
`runner.require_fitted_generator(spec)` beside `require_locked_partition`, with a new typed code
`CampaignRefusal.GENERATOR_NOT_FITTED`, called at the campaign entry (`run_campaign`, and the
phase/CLI entries that reach it), so a spec whose `generator.fitted_vector` is unresolved (or
whose value is not the §8 block's minimum required set) refuses **before any campaign work**.
D141's operator note is thereby enforced in code, not by convention.

## 12. Runtime sizing

Measured on this host before the full run (the slice discipline of plan §3.4/[G p.32]):

| Slice | Measured | Projection (×) |
|---|---|---|
| membership log (full discovery slice) | 6.3 s (1.44 M rows) | the full read is the same work: ~6 s |
| klines archives | 5.8 ms/archive, 35 ms / 6 files (BTC 2020-01..06) | 5,174 archives ≈ **30 s** read+parse |
| daily-bar derivation + return extraction | included above; the Fraction algebra over 3.71 M hourly rows dominates | ≈ 1–2 min |
| moments over ~60 k observations | sub-second (Decimal) unless the pairwise-correlation loop dominates | pairs ≈ 166·165/2 = 13,695 correlations over ≤1,371 days: ≈ 5–20 s |

**Projected full-run wall time ≈ 2–4 minutes** (plus ~3 s of archive re-hashing: 164 MB). The
two-hour threshold of the task is not approached; the run is executed in the foreground with
progress logging. The projection is re-measured on a 20-archive slice inside the run itself
(`--slice` mode prints it) and the *actual* wall time is recorded in the final report.

## 13. Invariants

1. **Determinism**: no clock, no randomness, no network; two runs are byte-identical (CLI run
   twice → identical artifact digests). The solver's iteration count is fixed, not time-boxed.
2. **Missing is never zero**: every absent observation and every absent median carries a [G p.7]
   reason; the report publishes the per-reason counts.
3. **Exactness and declared precision**: the rules of §6; every rounded input's precision is
   recorded; no float is constructed anywhere on the path.
4. **One moment implementation**: the measured and fitted columns are produced by the *same*
   functions; the fitted column is a pure function of the published artifact (§8.1's round trip).
5. **The ledger is never re-decided**: rows 7–9 come from the PB2 log verbatim.
6. **Discovery-only**: every read names a day inside the locked region; no validation/holdout row
   is touched; a test asserts the region filter (and the refusal of an out-of-region day).
7. **Immutability**: `data/` is read-only; the fit writes only under `reports/gate_c/c5_fit/` and
   the spec (through the staged flip); no other tracked file moves.
8. **The hash pins**: the report's provenance digests (S1–S4) are re-derived at read time; a
   mismatch refuses (`INPUT_DIGEST_MISMATCH`).

## 14. Failure modes (typed refusals)

`FitRefusal` (a `ValueError` subclass carrying a code, printed by the CLI, never a traceback):
`SPEC_MISSING`, `SPEC_NOT_FROZEN_OR_LOCKED` (the region leaves unresolved), `LOG_MISSING`,
`LOG_SCHEMA_UNSUPPORTED` (a row that is not the documented shape), `LOG_DIGEST_MISMATCH`,
`MANIFEST_MISSING`, `MANIFEST_DIGEST_MISMATCH`, `ARCHIVE_MISSING`, `ARCHIVE_DIGEST_MISMATCH`,
`PANEL_EMPTY` (no eligible day / no instrument), `DAY_COUNT_MISMATCH` (the region's days disagree
with the C0b record), `SAMPLE_TOO_SMALL` (a moment's denominator is undefined: fewer than 2
observations, fewer than 2 instruments, no pairs), `SOLVER_DID_NOT_CONVERGE` (a bracket with no
sign change), `VECTOR_LENGTH_MISMATCH` (a ledger vector whose length is not `|D|`), and
`FROZEN_SPEC_ALREADY_V2` (the flip refuses a spec already at `FROZEN_v2`).

## 15. Escalations (nothing ambiguous is decided silently)

* **E1 — the tolerance rule is a proposed default.** No [G] page names a per-moment tolerance; §7
  defines it as the estimator's standard error (bound to the measured value, as PD45/C5-A2
  require) and records it as **proposed default — frozen by the controller, user review pending**.
  The 0C home for a newly proposed default is `specs/search_spec.yaml` + the traceability register
  (the task's instruction names `specs/calibration_spec.yaml`, which is the *equity* spec with its
  own independent version numbering — an unrelated 0C threshold is not written into it; recorded
  here so the controller can rule).
* **E2 — `min_pair_overlap_days = 30`** is a proposed default for the pairwise-correlation row
  (reason: ≈ one month of common eligible days; removes degenerate 2-point pairs). The contributing
  and dropped pair counts are published so the sensitivity is visible.
* **E3 — the `liquidity_dispersion` reading.** The fixture's row value is a *vector* (the eligible
  set's lagged medians at one decision). This design makes the scored moment the pooled sd across
  eligible instrument-days and publishes the two vectors beside it (per instrument, per day) so
  either reading can be re-scored without a re-run.
* **E4 — R2's reading** (scale dispersion, not mean dispersion) is recorded; the mean dispersion is
  published as the labelled alternative.
* **E5 — the shape-moment gaps.** If the declared construction cannot reach the measured skew
  magnitude / ar1 / dispersion inside the §7 tolerances, the report publishes `within: false` with
  the gap and this escalation names the consequence: the *production* generator's shape fitting is
  C5's remaining obligation ([G p.24] "fat tails and clustered volatility"; fixture C5-A1's own
  reading: "the production generator (longer window, larger cross-section) must reach the measured
  magnitudes"); no threshold is bent here, and the FROZEN_v2 note records the gaps verbatim.
* **E6 — D141 is a ruling recorded outside the repository.** `docs/decision_log.md` carries no
  D141 row (checked); this design implements ruling (1) as instructed and reports that the row
  itself is the controller's to append.

## 16. Acceptance map (task deliverable → where satisfied)

| Task acceptance | Where |
|---|---|
| design doc first | this file |
| real-data fit path + CLI (`make c5-fit`) | `src/aiquant/nulls/real_fit.py`, `real_fit_cli.py`, the Makefile target |
| reproducibility (twice → byte-identical) | the run record §18.1; `test_the_report_is_deterministic_and_the_artifacts_are_byte_identical` |
| fit report rows/schema | `test_the_fit_pipeline_measures_fits_and_reports`, `test_every_cell_is_a_declared_class_7_shape`, `test_no_float_appears_anywhere_in_the_report`, `test_the_committed_report_is_the_landing_artifact` |
| spec-reload | `test_the_spec_carries_the_artifacts_vector_and_the_artifacts_digest` |
| the real run + hash-pinned report | `reports/gate_c/c5_fit/` + the recorded digests (§18.1) |
| FROZEN_v2 with the written reason (both items) | §10; the spec's `metadata.spec_version`/`status`/note + `test_the_flip_replays_from_the_recorded_frozen_v1_text` and `test_the_v2_flip_moves_only_the_header_and_the_enumerated_leaves` |
| no campaign on an unfitted generator | §11 + `test_an_unfitted_generator_is_refused_at_the_campaign_entry`, `test_the_spec_rejects_a_fitted_vector_without_the_zero_mean_item` |
| verification | the run record §18.3 (targeted suites, `make oracles`, ruff/format/mypy, full `make check`) |

## 17. Out of scope

The campaign runner itself (C6 owns it; this WP only adds the entry refusal), the production
generator's shape fitting and its Channel re-parameterization (E5 — Phase 1's PD45 randomness
inheritance per C6-R12), any change to the fixture-scale worlds, any campaign/calibration run, and
any write under `data/`.

## 18. The landing record

### 18.1 The real run (commands, digests, measured values)

Run on 2026-10-15 from the worktree, reading the frozen releases in the repository of record:
`uv run python -m aiquant.nulls.real_fit_cli --phase freeze --repo-root /Users/arda/Documents/GitHub/AIQuant
--membership-log <repo>/data/reports/pb2/membership_log.jsonl.gz --klines-manifest
<repo>/data/reports/pb5/inputs/klines_manifest.json --raw-root <repo>/data/raw`
(wall **64 s**; the slice projection was 2–4 min, so no detached run was needed). The fit ran twice
(`--phase write` ×2) before the freeze: **both runs wrote byte-identical artifacts**.

* panel: **1,371 decision days** (2020-01-01..2023-12-31), **166** instruments eligible on ≥1 day,
  **60,401** eligible instrument-day rows, **60,342** returns measured (**59** missing: 21
  `no_trade`, 38 `unknown`), **164** instruments fitted (**1** excluded below two returns),
  **5,174** archives / 3,708,376 hourly rows / 164 MB read, **6,264** instrument pairs counted and
  7,266 dropped below the overlap rule;
* the fit ran **before** the flip, so the artifact's provenance records the spec state it read
  (`spec_status: FROZEN_v1`, `spec_sha256: 93b9348c…`, pinned by
  `test_the_report_records_the_spec_it_was_fitted_against`). A read-only re-run after the freeze
  differs from the committed artifact in **exactly three leaves** — that status, that hash and the
  self-digest derived from them; the ten rows, the vectors and the input digests are byte-identical
  (checked against a `/tmp` replay at the landing);
* artifacts: `fit_report.json` sha256 `0d23f96438c48c36ffe8c82b548cda7a971bc3bb4b1420a44ac8d40ca3cbf5c9`
  (95,879 B), `fit_report.md` sha256 `fd8926d9ab4a71a1bd7f2471d24714cd7910eaadd4a89a3d3f55465f6fe3f0f1`;
  the report's declared self-digest is `4292a81959068ca74e54aca0db35c245e5c4a22313943431b4efbcc15f132075`
* the ten rows (measured vs fitted): `daily_return_sd` **67.97281296913570685045629 vs the same to
  25 digits (within)**; `skew` **3.939207277778645175063193 vs 0.1664398681303338247703377
  (within=false, gap −3.7728)**; `kurtosis` **192.0285416551227781306933 vs 2.755128620055852274
  (false, gap −189.27)**; `ar1_of_squared_returns` **0.01616809420434710716495005 vs
  −0.03017438539836464091036559 (false, gap −0.0463)**; `average_pairwise_correlation`
  **0.5193978466323319250234251 vs …250 (within, 25 digits)**; `cross_sectional_dispersion`
  **16.73045025295773168165500 vs 16.77940078168784069406160 (within)**; the three ledger rows
  **identity, tolerance 0 (within)**; `zero_conditional_mean` **0, tolerance 0 (within)**;
* seven of ten rows are within tolerance; the three shape rows carry their gaps and E5 (the
  production generator's shape fitting: [G p.24] fat tails and clustered volatility).

### 18.2 Amendments recorded while building (measured, not guessed)

1. **The `λ` loadings keep their halves.** The declared `lambda_loadings` are `(1, 1, 1/2, 1/2)`;
   the first implementation converted them with `int()` (silently 0 for the halves) — caught by a
   cross-check between the analytic and the realized correlation paths, fixed to exact `Fraction`s.
2. **The kurtosis knob was removed** (design §8.1, step 3): the probe below measured the declared
   construction's achievable pooled raw kurtosis range as **[1.96, 4.46]** (`f` from 0 to ∞ with
   `idio = 1`), while the panel's measured value is 192.03, so a bisection could only land on a
   bracket boundary and trade the correlation fit away. `idio_load_scale` is declared `1` and the
   kurtosis row is reported with its gap (E5). The probe also confirmed ρ̄ is monotone in the
   factor share and spans (0, 1), which is what the bisection relies on.
3. **Per-instrument scale normalization** was added to `construction_series` so the fitted
   per-instrument scales ARE the measured ones (the scale-dispersion row then matches within
   tolerance: 16.78 vs 16.73).
4. **Instruments with fewer than two eligible returns are excluded** from the construction (a scale
   is not measurable on one return; the PD4/PD22 warm-up rule): 1 instrument on the real panel,
   counted and stated in the report's limits.
5. **The offline static guard was scoped** (tests/unit/nulls/test_c5_worlds.py): the C5 *worlds*
   remain offline, and the C5 *fit* is the enumerated exception with its own guard — its `data/`
   paths are declared CLI arguments (`_parser`'s three defaults), no other literal names `data/`,
   and no write call carries a `data/` path.

### 18.3 The FROZEN_v2 flip

Before the flip the pre-flip bytes were captured as the flip's **input of record**:
`tests/unit/search/c5_spec_frozen_v1.yaml` (raw sha256 `6001691da2080174e6d5a9e635293ea953dade65d824f926ee8d36af65124365`,
canonical `93b9348c33d730a332240d8e01bc9d8bbae20069cfba46c3cc028660b939272a` — the hash C0b recorded).
The flip (staged → re-loaded → hash-checked → `os.replace`) landed:

* canonical before `93b9348c33d730a332240d8e01bc9d8bbae20069cfba46c3cc028660b939272a` (FROZEN_v1),
  canonical after **`03832ecfb8753b3d6959bb40cf3c0186eeb3a6512d07bbb62d0e5af602ba3cc0`** (FROZEN_v2),
  printed twice byte-identically (`make search-spec`); 207 parameters, **unresolved: 0**;
* the five enumerated leaves (`metadata.spec_version`, `metadata.status`,
  `metadata.c0a_draft_scope`, `generator.fitted_vector`, `unresolved.c0b_measured_blocks`) plus the
  enumerated header refresh (D141 ruling (1)); every other leaf's lines are byte-identical
  (asserted), and the whole flip **replays** from the recorded v1 snapshot to the committed v2 text
  byte for byte;
* `aiquant.search.spec.FROZEN_STATUS` moved to `FROZEN_v2` with `SUPERSEDED_STATUSES = ("FROZEN_v1",)`,
  so the C0b-era spec is refused by the loader itself; `aiquant.search.c0b` pins
  `C0B_FROZEN_STATUS = "FROZEN_v1"` so C0b's recorded flip still produces exactly its own bytes;
* `reports/gate_c/record_schema.json`'s `spec.status` const follows the loader's constant
  (`FROZEN_v2`), recorded as a schema revision in `reports/gate_c/README.md`;
* the campaign entry gained `runner.require_fitted_generator` (`GENERATOR_NOT_FITTED`), called
  beside `require_locked_partition` in `run_campaign`, in `phases.run_phase` and in the CLI's
  settings builder (D141's operator note, in code).

### 18.4 Commands run for verification

`uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy --strict src`, the targeted
suites (`tests/unit/search`, `tests/unit/nulls`, `tests/unit/campaigns`), `make oracles` and the
full `make check` — the final report records each with its real output; every test the version bump
invalidated was updated to assert the **new** truth with the same strength (never weakened, never
skipped): the search-spec state pins, the C0b replay tests (now against the recorded v1 snapshot),
C6's fixture spec (a `FROZEN_v2` fixture carrying the fitted-vector block), the P1 dry-run status
pins and the record schema's status const.
