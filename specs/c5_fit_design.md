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

### 8.2 What the fit does NOT claim (corrected at the delta, §19.1)

*At v2 this section was false as written* — it claimed the fit reproduced "scale, kurtosis,
correlation-sign structure and the gate's own ledger" while the report published `kurtosis` at
`within: false` (2.755 vs 192.029). The controller's ruling flagged the sentence; the corrected
text is:

The fitted construction reproduces the measured **scale** (the pooled variance, exactly), the
**average pairwise correlation** (to the published 25 digits), the **cross-sectional scale
dispersion** (the measured per-instrument scales are the construction's own) and the **gate's own
ledger** (the three tolerance-0 identities). At v2 it did **not** reproduce the panel's shape: its
pooled raw kurtosis was 2.755 against the measured 192.029, its skew 0.166 against 3.939 and its
pooled ar1-of-squares −0.030 against 0.016 — all published `within: false` with their gaps at
escalation E5. The **v3 delta (§19)** extends the production construction with the fitted
volatility-scale process and re-scores the shape/clustering rows against the refined target
reading; whatever still misses is published with its gap and the evidence that the target is
outside the fitted family's achievable range. The fit never asserts a match it did not measure.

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

## 19. The shape/clustering delta (v3) — the controller's ruling, the refined target reading and the mechanism

Ruling (2026-10-15, the coordinator's message; the D-row is the controller's to append): the
production shape fitting is **not deferrable** — it is the last gate before the 0C certification.
Reasons, recorded as given: the primary test is a dependence-aware **block-resampling** p-value
(tail-sensitive by construction, not rank-based); thin null tails make the certified error bound
**optimistic** (fat-tailed real data produce more spurious extremes than the nulls sample — the
dangerous direction, and the "never certify small and search large" failure class, PD41); [G p.24]
requires fat tails **and** clustered volatility of the nulls; fixture C5-A1's own reading says the
production generator "must reach the measured magnitudes"; and the window is right (no campaign has
run, no result has been viewed). Blast radius (again as ruled): **the production construction
only** — the fixture-scale worlds, the shuffle gates and their exact-0 properties are untouched.

### 19.1 The refined target reading (proposed with evidence; the controller ratifies it in a D-row)

Measured on the locked discovery region (the same panel as the v2 fit; the commands are in §19.4):

* **The raw pooled kurtosis 192.029 is not a stationary property of the panel.** One calendar day
  carries **93.15 %** of the pooled fourth central sum (2021-01-28; top-5 days 94.85 %, top-10
  95.73 %, top-20 96.56 %, top-50 97.79 %). Excluding the top-k instrument-day |returns|:
  k=1 -> **14.73**, k=5 -> 12.31, k=10 -> 11.37, k=20 -> 10.41, k=50 -> 8.90, k=100 -> 7.78,
  k=200 -> 6.51, k=500 -> 5.07. Its block-resampled SD is **162.3** (100 reps, 7-day synchronized
  blocks, seed 20261015; 2.5-97.5% band [11.9, 515.9]) — the statistic is essentially unidentified
  on this sample. Chasing it would imply a near-infinite-variance innovation law (invalidating the
  search's own statistics) and is refused.
* **The panel's cross-sectional scale heterogeneity is already carried by the construction** (the
  measured per-instrument scales are its input), so the shape parameter that remains is the shape
  of the **standardized** panel: standardising each instrument's returns by its own population sd
  and pooling gives **standardized kurtosis 21.876**, **standardized skew 1.224**. The raw 192.029
  is published beside this everywhere.
* **Clustering**: the pooled ar1-of-squared-returns (the v2 row's own convention, raw) is
  **0.016168** over 59,558 consecutive pairs; the standardized-pool convention gives 0.078790; the
  **per-instrument** statistic — the one that says what an instrument's own series looks like — has
  median **0.016161** (raw) with quartiles 0.0093 / 0.1411 and mean 0.0553 over 165 instruments.
  The v2 construction's failure was 0.0162 vs -0.0302: **no clustering at all**.
* **The quantile ladder** (pooled standardized; the per-instrument median profile beside it):
  q0.001 -4.566 (-3.556), q0.01 -2.453 (-2.402), q0.05 -1.449 (-1.468), q0.25 -0.495 (-0.531),
  q0.5 -0.032 (-0.032), q0.75 0.431 (0.456), q0.95 1.5487 (1.504), q0.99 3.0483 (2.675),
  q0.999 6.2526 (3.502).
* **Tolerances**: the shape/clustering rows are banded by the **block-resampled SD** (the frozen
  spec's `bootstrap.block_lengths_days` minimum = 7-day synchronized calendar blocks, a declared
  100-repetition diagnostic count, the explicit seed `20261015` — PD37's declared protocol applied
  to the panel statistic instead of to a strategy's returns). The i.i.d. estimator SE is *not* used
  for these rows: it is absurdly optimistic for a crisis-driven, clustered sample (kurtosis i.i.d.
  SE 0.02 against the block SD 4.50). Measured bands: standardized kurtosis **4.499**,
  standardized skew **0.2101**, q0.95 **0.0300**, q0.99 **0.0569**, q0.999 **0.1849**, raw pooled
  kurtosis **162.3**; the raw pooled ar1's own band is measured at the landing and published in the
  report's diagnostics.

**The scored reading proposed** (and frozen at v3):

| row | measured statistic (proposed) | band |
|---|---|---|
| `kurtosis` | the **standardized pooled** raw kurtosis 21.876 (the raw 192.029 published beside, with the crisis ladder) | block SD |
| `skew` | the **standardized pooled** skewness 1.224 | block SD |
| `ar1_of_squared_returns` | unchanged (the pooled raw convention, 0.016168) | block SD |

The quantile ladder, the per-instrument profile, the raw kurtosis and the crisis attribution are
**published diagnostics** (not rows): they carry the evidence, and the ladder's shoulder is
*stated* to be unreachable by the fitted family (§19.3) rather than scored.

### 19.2 The mechanism: a fitted shared volatility-scale process

The fitted production construction gains one object (the fixture-scale worlds are untouched):

```
r_{i,d} = k * S_d * [ lambda_i*u_d*f + a_i*b_d + c_i*e_d ] - row_mean_i     (recentred per row)
```

with `S_d` the **fitted day-scale process**: `S_d = A` on the *active* days, 1 elsewhere, where the
active days are the first `L` days of every `stride`-th 8-day block at phase `p` (an arrangement
exactly aligned to the declared shape's 8-day period, so `p` selects which part of the shape is
amplified: `p in {6, 7}` are the burst days, `{0..5}` the plateau), with the block count set by the
occupancy `phi`. Four fitted parameters — **A, phi, L, p** — and the two v2 parameters re-solved on
the extended construction (the overall scale `k` re-matches the pooled variance; the factor-load
scale re-matches rho-bar, whose achievable range is unchanged).

**Fit rule** (deterministic; no hidden state): a **declared enumerated grid** over
`A in {2,3,4,5,6} x phi in {0.02,0.05,0.10} x L in {1,2,3} x p in {0,4,6,7}`, each member scored
by the declared scalar (the maximum normalized absolute deviation over the three scored targets:
standardized kurtosis, standardized skew, raw pooled ar1), the minimum selected with the declared
deterministic tie-break (smallest A, then phi, then L, then p); a grid member's statistics come
from the exact per-class power-sum evaluator (the tape's pooled moments factor over the instrument
classes), and the *selected* member's realized values from the same general moment functions as the
measured column. A minimum sitting on a grid boundary is reported as such.

**Why this mechanism** (measured, §19.4): scaling only the idiosyncratic component leaves the
pooled tails untouched (kurtosis 2.95 -> 3.6 over the whole tested range) because the pooled tail
is driven by the **shared** channel; the shared process moves both the tails (kurtosis 2.95 ->
139.6) and the clustering (per-instrument ar1 median 0.10 -> 0.31, pooled ar1 -0.04 -> +0.21), and
the phase `p` is the skew handle (burst-aligned raises the skew, plateau-aligned lowers it) — one
law for both defects, exactly the controller's "fatten tails and create squared-return
autocorrelation at once".

### 19.3 The achievable range (the proof the delta carries)

* standardized kurtosis 2.95 ... 139.6 — the target 21.876 (+-4.50) is inside; a three-state
  variant reaches 60+ and was rejected as unnecessary complexity;
* standardized skew 0.87 ... 7.8 (two-state, whole-row) — the target 1.224 (+-0.210) is inside, and
  the phase handle spans it;
* pooled ar1 -0.040 ... +0.21 — the target 0.01616 is inside;
* per-instrument ar1 median 0.10 ... 0.31 — the raw target 0.0162 sits at the *base* end; the fit
  must therefore keep the process modest, which the ar1 target itself enforces;
* **quantile ladder: the shoulder is NOT reachable** — every family member tested gives pooled
  q0.99 in [1.37, 2.77] against the measured 3.048 (+-0.057) — recorded as escalation **E7** and
  published as a diagnostic with its gap. The extreme quantile IS reachable (q0.999 in
  [2.3, 15.8] against 6.253 +- 0.185).

**No presently-matching row is traded away**: the extended construction re-solves its scale and its
factor-load scale, so the pooled variance, rho-bar, the scale dispersion, the three ledger
identities and the zero-mean identity keep their v2 strength (the landing asserts each at the v2
tolerance); the shuffle gates run on the *fixture* tape and are untouched (proved by re-running the
gate suite and the oracle at the landing).

### 19.4 Recorded at drafting (the evidence commands)

* the panel read + the standardized profile + the crisis ladder: raw pooled kurt 192.0285 / skew
  3.9392; standardized pooled kurt 21.8766 / skew 1.2238; the top-day attribution 93.1465 %
  (2021-01-28) and the excluded-day ladder; the per-instrument quantile profile; the
  per-instrument ar1 distribution;
* the bootstrap bands (100 reps, 7-day blocks, seed 20261015) with the module's own conventions:
  std_kurt 21.8763, std_skew 1.2238, ar1_pooled 0.078790 (standardized convention), ar1_median
  0.096969, raw_kurt 192.0254, q0.95 1.5487, q0.99 3.0483, q0.999 6.2526, with the SDs of §19.1;
* the mechanism ranges above, including the recorded *negative* result for the idiosyncratic-only
  variant. The probe scripts are scratch (outside the repository); every number the design relies
  on is re-computed by the fit itself and published in the artifact.

### 19.5 The v3 record

`specs/search_spec.yaml` FROZEN_v2 -> **FROZEN_v3** with the written reason ([G p.9]) covering the
shape/clustering completion; the flip is the v2 procedure again (enumerated fills, staged,
validated, committed, replayable from the recorded **v2** input-of-record
`tests/unit/search/c5_spec_frozen_v2.yaml`), `SUPERSEDED_STATUSES` grows to `("FROZEN_v1",
"FROZEN_v2")`, and `aiquant.search.c0b`'s pinned status is untouched. The report revision is
`c5_moment_fit_report_v2` (the same ten rows, the shape rows re-scoped per §19.1, plus a
`diagnostics` block: the quantile ladder with its bands, the per-instrument profile, the raw
kurtosis with the crisis ladder, the bootstrap provenance). The landing record (hashes, timings,
the selected grid member, the realized rows) is appended as §20 when the run lands.

## 20. The v3 landing record (the shape/clustering completion)

### 20.1 The run and the artifacts

Run 2026-10-15 from the worktree against the repository of record (`make c5-fit`'s command with
`--phase write`, then `--phase freeze`): the panel read + the block bootstrap (100 reps) + the
180-member declared grid + the general-path realization. Measured wall: **5 m 45 s** for the write
phase and **9 m 21 s** for the freeze phase (the freeze re-runs the fit). The fit ran twice with
byte-identical artifacts before the freeze.

* `reports/gate_c/c5_fit/fit_report.json` — schema `c5_moment_fit_report_v2`, sha256
  **`fa02d5c9c66033acb05be524d2dce94ae3ac61431c9018b7af84e67d35a21b2d`**, self-digest
  **`139a567c06eca26f6d9ef035bd472d6cdec229a6120237c15fe2879097e8afef`**;
* `reports/gate_c/c5_fit/fit_report.md` sha256 `5ee5a38380b6e19697ad507a6b0af637e3f1dc38c8423dab65d456067d0d2fac`;
* the flip's input of record: `tests/unit/search/c5_spec_frozen_v2.yaml` (raw
  `ebd306b7c22887db13b8fada43ddd77064cab5141a2271bcc3dea6721195e4f0`, canonical `03832ecf…`);
* `specs/search_spec.yaml` **FROZEN_v3**, canonical
  **`04ff2c16234e95b9d89962e4481315eaac5a585d5c2b74f93c386abb3b7d83d9`**, superseding
  `FROZEN_v2` `03832ecfb8753b3d6959bb40cf3c0186eeb3a6512d07bbb62d0e5af602ba3cc0` and `FROZEN_v1`
  `93b9348c33d730a332240d8e01bc9d8bbae20069cfba46c3cc028660b939272a`; 207 parameters,
  `unresolved: 0`; the flip replays byte-for-byte from the recorded v2 snapshot.

### 20.2 The fitted vector and the rows

Selected grid member: **amplitude 6, occupancy 0.02, run length 3, shape phase 7** (burst-aligned),
with the re-solved factor-load scale `0.3392955886856744766019336` and return scale
`65.86922659591956092857760` milli.

| row (refined convention) | measured | fitted | band | within |
|---|---|---|---|---|
| `daily_return_sd` | 67.97281296913570685045629 | same to 25 digits | estimator SE 0.1957 | **true** |
| `kurtosis` (standardized pooled) | 21.87627485360524197044396 | 17.80066441568958835159060 | block SD 4.499 | **true** |
| `skew` (standardized pooled) | 1.223818588658494793857751 | 1.566523829010294544976726 | block SD 0.2101 | **false** (gap +0.3427) |
| `ar1_of_squared_returns` (raw pooled) | 0.01616809420434710716495005 | 0.05645515597694929818456612 | block SD 0.103813702417727137038476987677 | **true** |
| `average_pairwise_correlation` | 0.5193978466323319250234251 | same to 25 digits | estimator SE | **true** |
| `cross_sectional_dispersion` | 16.73045025295773168165500 | 16.77940078168784069406160 | estimator SE | **true** |
| the three ledger rows + zero conditional mean | identities | identities | exact 0 | **true** |

Against v2 this is a strict improvement: `kurtosis` was 2.755 vs 192.029 (**false**) and
`ar1_of_squared_returns` −0.0302 vs 0.0162 (**false**); both are now matched, and every v2-matched
row keeps its v2 strength (sd, ρ̄ to 25 digits, the scale dispersion, the identities).

### 20.3 The published trade-off (the one remaining gap, never bent)

The 180-member grid's head is in the artifact (`diagnostics.fit_grid.best`): the score-optimal
member matches the kurtosis (17.80 vs 21.88) and the clustering but misses the skew (1.567 vs
1.224 ± 0.210), while a grid member matching the skew almost exactly (1.2264) misses the kurtosis
by twice its band (12.95). **No member of the declared family has both inside their bands** — the
mechanism raises the positive skew as it fattens the tails (the shared shape's burst channel is
positive), and the phase handle cannot separate the two. Recorded as **escalation E8** (a fitted
sign-mix on the active days is the natural next mechanism), published in the artifact's `limits`
and re-scored here rather than hidden: `within: false` for the skew row with the achievable-set
evidence beside it.

The standardized quantile ladder is a *diagnostic* (published with its bands in the artifact): the
fitted shoulder is thinner than the panel's (q0.99 3.111 vs 3.048 ± 0.057 — just outside) and the
extreme quantile overshoots (q0.999 8.246 vs 6.253 ± 0.185); the raw pooled kurtosis is published
beside with its crisis ladder (top day 2021-01-28, 93.1465 % of the fourth central sum; the
top-k-excluded ladder 192.03 / 14.73 / 12.31 / 11.37 / 10.41 / 8.90 / 7.78 / 6.51 / 5.07).

### 20.4 Verification at the landing

Targeted suites (`tests/unit/search`, `tests/unit/nulls`, `tests/unit/campaigns`), `make oracles`,
`ruff check`/`format --check`, `mypy --strict src` and the full `make check` on the committed tree —
the final report records each command with its real output. The shuffle gates and their exact-0
properties are untouched (the fixture tape is unchanged; the C5 gate suite and the c5 oracle lines
pass). Every test the v3 bump invalidated was updated to assert the new truth with the same
strength (the search-spec pins, the C6 fixture spec, the record schema's status const, the C5
landing tests, the machinery tests' new signatures).

## 21. The E8 sign-mix completion (v4) — the mechanism, the grid and the stop-boundary

Ruling (2026-10-15): the sign-mix is the **last shape mechanism in 0C**. Whether or not the grid
lands all three scored shape rows inside their ratified bands, the outcome is final for the shape
work: if it cannot, the best-achievable point is published with the full trade-off evidence and
the controller rules on acceptance; the certification then proceeds on whatever is frozen. No
further shape refinement will be commissioned before Gate C. The fixture-scale worlds and the
shuffle gates are untouched (production construction only, again).

### 21.1 The mechanism

One added parameter on the fitted volatility-scale process: **`scale_sign_mix`** — the fraction of
the *active* (above-1 scale) days whose whole-row contribution is sign-flipped, flipped
deterministically in day order (`round(mix * active_count)` of the active days, the earliest
first). The tape is then recentred per row at the working precision, so the zero-conditional-mean
identity survives (and its realized residual is now *published* — see §21.4).

```
r_{i,d} = k * (-1)^{flipped_d} * S_d * [ lambda_i*u_d*f + a_i*b_d + c_i*e_d ] - row_mean_i
```

**Why it decouples the two defects** (the coordinator's reading, measured): a sign flip leaves
|r| — and therefore the second and fourth moments and the squared-return autocorrelation —
untouched, while it moves the *third* moment. The invariance is exact for the flip *before* the
per-row recentring; the recentring then moves every standardized statistic slightly (measured:
kurtosis < 1 %, ar1 < 2 % across the whole mix range, table below), while the skew moves by the
whole distance. Measured on the real panel at the v3 member (A=6, φ=0.02, L=3, p=7), by mix:

| mix | standardized kurtosis | standardized skew | per-instrument ar1 mean |
|---|---|---|---|
| 0.00 | 17.8007 | 1.5665 | 0.08643 |
| 0.05 | 17.7930 | 1.5871 | 0.08688 |
| 0.10 | 17.7825 | 1.6347 | 0.08742 |
| **0.15** | **17.8557** | **1.2445** | 0.08720 |
| **0.20** | **17.8461** | **1.2923** | 0.08755 |
| 0.25 | 17.9067 | 0.8822 | 0.08723 |
| 0.50 | 17.9352 | 0.2208 | 0.08731 |

The kurtosis moves by < 1 % and the ar1 by < 2 % across the whole mix range, while the skew walks
from 1.567 through the ratified band `[1.014, 1.434]` at mix 0.15–0.20. All three scored rows are
therefore jointly reachable — subject to the fit's grid confirming it on the realized
construction (§21.3).

### 21.2 The declared grid (revised) and the fit rule

The grid is narrowed to the region the v3 run identified and gains the mix dimension:
`A ∈ {5, 6} × φ ∈ {0.02} × L ∈ {3} × p ∈ {6, 7} × mix ∈ {0, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30}`
= **28 members**, each evaluated by the same exact per-class evaluator, scored by the same
declared maximum-normalized-deviation rule over the same three targets, with the same
deterministic tie-break (amplitude, occupancy, run length, phase, then mix). The factor-load
scale solving the average-pairwise-correlation target is re-solved by bisection for **every
`(member, mix)` pair** — never once per member — for the reason recorded in §21.5. The realized
values of the selected member are computed by the same general moment functions as the measured
column.

### 21.3 The outcome rule (the stop-boundary)

* if the selected member lands `skew`, `kurtosis` and `ar1_of_squared_returns` **all inside their
  block-resampled bands simultaneously**, the spec is re-issued as **FROZEN_v4** (written reason:
  the E8 sign-mix completion) with `SUPERSEDED_STATUSES = ("FROZEN_v1", "FROZEN_v2", "FROZEN_v3")`,
  the flip replaying byte-for-byte from the recorded **v3** input of record
  (`tests/unit/search/c5_spec_frozen_v3.yaml`);
* if it does not, the best-achievable point is published with the grid's head as its trade-off
  evidence and the spec is re-issued as FROZEN_v4 **anyway** (a real mechanism landed and the
  vector changed), with the false rows and their gaps recorded exactly as before;
* either way the shape work stops here: the report's `limits` block and this design state the
  stop-boundary, and the controller rules on acceptance before Gate C.

### 21.4 Two precision statements carried with the mechanism

* **The zero-mean identity's realized residual is published.** The construction recentres each row
  in the declared 50-digit decimal working precision (never in exact rationals), so a row's sum is
  zero to that precision rather than bit-exactly zero; the artifact's diagnostics now carry
  `zero_mean_residual_max` (the largest realized |row sum| over the fitted tape) and the
  zero-conditional-mean row's source states the rounding, so the identity's claim is checkable
  rather than asserted. The report's row keeps `fitted = 0` and `tolerance = 0` because the
  residual is far below the published 25-digit rendering — the published cells are exact *as
  rendered*, and the residual is printed beside them.
* **The sign flip is deterministic and declared**: no randomness, no seed — the first
  `round(mix * active_count)` active days in day order. `scale_sign_mix` is published in the
  fitted vector like every other parameter.

### 21.5 The ρ̄ solve: a recorded correction (first v4 run, superseded)

The first v4 run solved the average-pairwise-correlation bisection **once per member**, on the
*unflipped* rows, on the reasoning that the flips are common across instruments and therefore
leave ρ̄ invariant. **That reasoning is wrong, and the first run's artifact measured it**: the
flips are applied *before* each row's recentring, so they move the row means, and the row means
enter the correlation. At the selected member (A=6, φ=0.02, L=3, p=7, mix=0.10, three flipped
active days) the two analytic evaluations of the same `(profile, factor_scale)` differ in the
sixth decimal:

| evaluation | ρ̄ |
|---|---|
| analytic, no flips (the first run's bisection target) | 0.5193978466323319250234250749 |
| analytic, flips applied (§19.3's `_construction_rows`) | 0.5193867897511080433530971353 |
| the first run's realized tape (report row, general path) | 0.5193867897511080433530971 |
| the measured target | 0.5193978466323319250234251 |

The realized tape agrees with the **flipped** analytic to all 25 published digits — the
construction and the evaluator were always consistent; only the bisection solved the wrong
function, leaving the realized ρ̄ 1.11e-5 *below* the target (inside the 9.23e-3 band, so the row
passed, but the solve was not the one the artifact claims). **Correction (landed in the same
package, design §21.2 amended):** the bisection moves inside the mix loop and solves the flipped
function for every `(member, mix)`, so the realized ρ̄ matches the measured ρ̄ to the published
digits again; the fit's cost rises by 24 bisections (measured wall time is published in §22). The
first run's artifact is superseded by the corrected run's and is not committed; the grid's head
and the selected member may move, and the outcome rule of §21.3 applies to the corrected run.

**Outcome of the corrected run** (§22): the selected member did **not** move — still A=6, φ=0.02,
L=3, p=7, mix=0.10 — and the realized ρ̄ is the measured ρ̄ **to all 25 digits again**
(0.5193978466323319250234251 on both sides); the re-solved factor-load scale moved in the seventh
decimal (0.3392955886856744766019336 → 0.3393034551315334850878690), which moved the fitted
kurtosis and skew in the fourth decimal (17.8007 → 17.8631, 1.5665 → 1.2239) without changing any
row's `within`. The first run's artifacts (scratch only, `/tmp`) were never committed and are
superseded by the digest-pinned record in §22.1.

## 22. The v4 landing record (the sign-mix completion)

### 22.1 The run and the artifacts

Run 2026-10-15 from the worktree against the repository of record (`make c5-fit`'s command:
`--phase write` twice, then `--phase freeze`; the freeze re-runs the fit). Measured wall:
**3 m 06 s** and **3 m 11 s** for the two write runs (byte-identical) and **3 m 12 s** for the
freeze. The freeze's artifacts are byte-identical to the write runs' (same digests), so the
flip's write and a plain write agree exactly.

* `reports/gate_c/c5_fit/fit_report.json` — schema `c5_moment_fit_report_v2`, sha256
  **`3938d87cc1cf6af20ae1fd176c0c13b0f148ca00021e7443fe9c6aa588671871`**, self-digest
  **`98f26b908087ba5878bc78ac25f7ab70843c92379cbb85fdc2e041de7e2a2fb4`**;
* `reports/gate_c/c5_fit/fit_report.md` sha256
  `a976ec155f2700e3b0fe118a583838f4046fc18a90ba2cb30d63833e87099952`;
* the flip's input of record: `tests/unit/search/c5_spec_frozen_v3.yaml` (raw
  `eb7a9fae14e903564cb3d975881ac8bcbf0e04939c8b7ebcbfe2eb6a48d15466`, canonical
  `04ff2c16234e95b9d89962e4481315eaac5a585d5c2b74f93c386abb3b7d83d9` — exactly the status and
  canonical hash the artifact's `provenance` records, because the fit ran before the flip);
  the superseded generations' artifacts are kept: the file name is reused (the v3 report, whose
  self-digest `139a567c…` the v3 snapshot cites, is the blob of commit `a696275`;
  `git show a696275:reports/gate_c/c5_fit/fit_report.json`), the same convention as the v2→v3
  re-issue;
* `specs/search_spec.yaml` **FROZEN_v4**, canonical
  **`00dde96a27ae61774cd01e514081f15f727ecd6a06419a88d380356ff7f0ca47`**, superseding v3
  `04ff2c16…`, v2 `03832ecf…` and v1 `93b9348c…`; the flip filled the same five leaves as v3
  (`metadata.spec_version`, `metadata.status`, `metadata.c0a_draft_scope`,
  `generator.fitted_vector`, `unresolved.c0b_measured_blocks`) and replayed byte-for-byte from the
  recorded v3 snapshot (`tests/unit/search/test_c5_fit_landing.py` proves the replay).

### 22.2 The fitted vector and the rows

Selected grid member: **amplitude 6, occupancy 0.02, run length 3, shape phase 7, sign-mix 0.10**
(three of the active days sign-flipped — the first three in day order), with the re-solved
factor-load scale `0.3393034551315334850878690` and the return scale
`65.86922659591956092857760` milli (unchanged in all published digits).

| row | measured | fitted | band | within | v3 status |
|---|---|---|---|---|---|
| `daily_return_sd` | 67.97281296913570685045629 | same to 25 digits | estimator SE 0.1957 | **true** | true |
| `skew` (standardized pooled) | 1.223818588658494793857751 | 1.223943669386609867019860 | block SD 0.2101 | **true** (gap 1.25e-4) | **false** (1.5665, gap +0.343) |
| `kurtosis` (standardized pooled) | 21.87627485360524197044396 | 17.86312382186106851579766 | block SD 4.4986 | **true** (gap 4.013) | true (17.8007) |
| `ar1_of_squared_returns` (raw pooled) | 0.01616809420434710716495005 | 0.05698933567796469882657026 | block SD 0.103813702417727137038476987677 | **true** | true (0.05646) |
| `average_pairwise_correlation` | 0.5193978466323319250234251 | same to 25 digits | estimator SE 0.00922638 | **true** | true |
| `cross_sectional_dispersion` | 16.73045025295773168165500 | 16.77940078168784069406160 | estimator SE 0.9210 | **true** | true |
| the three ledger rows + zero conditional mean | identities | identities | exact 0 | **true** | true |

**All ten rows are `within: true` and the artifact's `gaps` list is empty** — the first v4-era
state in which no row is published false. The v3 strengths are all preserved: sd and ρ̄ to 25
digits, the scale dispersion, the ledger identities and the zero conditional mean (whose realized
residual is published: `diagnostics.zero_mean_residual_max` = 1.04e-46, design §21.4).

### 22.3 The published mechanism evidence and the stop-boundary

`diagnostics.fit_grid` publishes the 28-member declared grid with each member's sign-mix
(`declared.sign_mixes = [0, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30]`) and the head's three members,
all A=6 / φ=0.02 / L=3 / p=7 at mixes 0.10, 0.15 and 0.20 — the same region the probe table of
§21.1 measured, with the realized values differing from the probe only in the fourth decimal
(the probe ran the general path at the v3 member's factor scale; the fit re-solves the scale per
mix, §21.5). The mechanism's own cost is published rather than hidden: the fitted skew is
1.22394 against the measured 1.22382 (gap 1.25e-4, 0.06 % of the band) while the fitted kurtosis
17.863 sits 4.013 below the measured 21.876 (89 % of its band) — the fit's score is dominated by
the kurtosis row, exactly as the trade-off analysis predicted. The `limits` block states the
stop-boundary (the sign-mix is the last shape mechanism before Gate C; the controller rules on
acceptance) and escalation **E8** records the mechanism, the correction and the stop-boundary;
**E5** is rewritten to record that the shape work landed and that no tolerance was ever widened.

### 22.4 Verification at the landing

Run from the worktree: the three fit runs above (byte-identity across the write pair and the
freeze), `tests/unit/search` + `tests/unit/nulls` + `tests/unit/campaigns`, `make oracles`,
`ruff check`/`format --check`, `mypy --strict src` and the full `make check` on the committed
tree — the final report records each command with its real output. Every test the v4 bump
invalidated now asserts the new truth with the same strength: the landing suite replays the flip
from the recorded v3 snapshot and asserts the v4 status/version/pins, the search-spec suite pins
`SUPERSEDED_STATUSES = (FROZEN_v1, FROZEN_v2, FROZEN_v3)` and the 19-item fitted vector, the C6
fixture spec carries `FROZEN_v4`, the record schema's status const follows the loader, and the
C0b/C4/P1 suites' pinned statuses move with it. The fixture-scale worlds, the shuffle gates and
their exact-0 properties are untouched (the production construction only).
