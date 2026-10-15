# C5 hand-fixture schema — 0C null worlds, the funding/friction case and the structural traps

`schema_version: 1`. Status: **fixtures authored by the independent fixture author (`quant-fixture-author`,
[G p.34] role table); every reading marked `needs ratification` is the author's stated reading of an
under-specified point and must be ratified by the builder's review before code freezes.** No file under
`src/` was read; no project code is imported anywhere in this directory; every value was derived by hand
arithmetic (a `python3` `fractions`/`decimal` calculator) before any C5 code exists ([G p.8]). The five
observations the C5 builder reported after the landing are re-derived here, by the same author and against
this directory's own arithmetic, in §10 — the values they touch are listed there one by one.

Purpose: a builder, tester or reviewer can read every expected value here, recheck it with a calculator,
and know which rule produced it — without guessing and without reading production code.

## 1. Source of truth

| Authority | What it fixes here |
|---|---|
| **[G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, page 24 read in full** | the six-world table (construction + "failure it should expose" for each), "Make the null internally coherent" (regenerate consistent prices and features; do not shuffle; mean-adjusted log innovations or lognormal convexity creates an unintended expected simple return; preserve common market shocks across instruments; independently shuffling every cell destroys cross-sectional dependence and gives unrealistically easy statistical tests; a shuffled return series without its mean removed is a confidence-interval exercise, not a zero-alpha null), the funding paragraph (a coherent null in which predictable funding is absent or offset by the defined risk/price process; deterministic positive carry is an exploitable structure, not a clean no-edge test; keep a **separate economic-friction stress world**), and the mandatory structural traps (modify future rows; delay a filing/funding forecast; negative shift, centered window, full-sample scaler, holdout path read; the extra legitimate execution delay sensitivity, "do not require performance to decay smoothly: real signals can decay abruptly too") |
| `docs/plan_phase0c.md` §6.0 rows **S17, S18, S21, S28**, **§6 C5** (the full acceptance list), §7, §4 (the `nulls/` layout) | the world list and roles, the world↔evaluator contract (M2, §6 below), the campaign-error accounting, the coherence suite, the trap suite = C1 gate acceptance, the moment-fit report |
| `tests/fixtures/hand/c3/SCHEMA.md` + the c3 directory | the world↔evaluator table contract: `bars_hourly.csv`, `bars_daily.csv` (derived UTC daily bars), `funding.csv`, `hourly_mark_bars.csv`, `universe_member.csv` — **column names and semantics are used verbatim**; the 00:00 decision / 01:00 fill (PD20/D83), the D98 settlement mark, the PB2 eligibility ledger and the frozen portfolio specification |
| `specs/search_spec.yaml` (authored against `DRAFT_v1`; now `FROZEN_v4` — the C0b freeze landed as `FROZEN_v1` and the C5 re-issues superseded it; of the cited leaves the freeze filled `merne.measured_daily_cost_drag` / `merne.merne_value` (`02_planted_edge.yaml` quotes them as exact fractions) and v2-v4 changed only `generator.fitted_vector` (the production fit, referenced here but never quoted) — every other cited leaf is unchanged by either) `nulls.*`, `generator.*`, `merne.*`, `power.*`, `seeds.*`, `region_scoping.*`, `dsl_limits.*`, `missing_score` | PD38's design roles, PD45's generator/moment list, PD46's power grid and horizons, PD50's power-cell rule, PD51's regions, PD43's window grid |
| `docs/plan_phase0c.md` §5 **PD38, PD45, PD46, PD49, PD50, PD51**; `docs/plan_phase0b.md` PD5, PD9, PD10, PD20, PD21, PD22, PD23, PD31; `docs/decision_log.md` D83, D86, D98 | the frozen defaults this directory consumes: design roles, the moment list, MERNE's definition, the promotion event, the power cells, the region seal, the tie-break, the cost/delay/portfolio conventions |
| `tests/fixtures/hand/c2/SCHEMA.md` §5 (the closed refusal-code list), `tests/fixtures/hand/c1/SCHEMA.md` §4 (the receipt/region codes) | the refusal codes the trap suite asserts; **they are referenced, never re-derived** |
| `tests/fixtures/hand/c4/SCHEMA.md` | the bootstrap/statistics readings the worlds' coherence interacts with (the dependence the tests must face, the "not a shuffle" rule) |

`[O]` is not used. **No number is invented**: every expected value is derived from this directory's own
inputs by the arithmetic in its derivation, or is a frozen value quoted with its source. Where PD45's
*measured* moments would be needed, this directory's **fixture-scale** report carries `null` with the
reason `C0B_MEASURED_not_available` — the fixture is built offline and embeds no production-panel value,
and inventing a measured value is forbidden ([G p.3], plan §5 PD45). The reason code names the fixture
path only, never an absent panel: the panel exists — C0b locked the discovery-region partition from
PB1's source-by-instrument matrix and measured MERNE from the frozen PB5 report — and PD45's generator
is fitted on it by C5 (`specs/search_spec.yaml` `generator.fitted_vector`, FROZEN_v4;
`reports/gate_c/c5_fit/fit_report.json`, sha256 `98f26b90…`, all ten rows within their bands).
`MERNE` `M` and the measured daily cost drag `c` are not placeholders:
C0b froze both as exact fractions in `specs/search_spec.yaml` (`merne.merne_value`,
`merne.measured_daily_cost_drag`), and `02_planted_edge.yaml` quotes those two fractions to the digit and
derives every dependent value from them by exact-fraction arithmetic.

## 2. Files

| file | shows |
|---|---|
| `00_worlds.yaml` | the contract and the index: the six worlds + the funding case + the friction world; per world its role (principal design / structural suite / power / scenario), generator parameters, seed, region map, the synthetic holdout and the campaign-error treatment; the M2 table contract transcribed from c3; the closed reason-code vocabulary |
| `01_zero_edge.yaml` | W-ZE: the channel design, the 4×8 innovation tape, the price path, the moments, the mean-adjustment identity (hand-verified on AAA), the four coherence gates with the zero-factor witness, the independent-shuffle witness, the exhaustive SINGLE-ROW shuffle enumeration (26,880 arrangements, 0 undetected alternatives, the exact-0 tolerance) and the separately published TWO-ROW family (`two_row_family`: 270,950,400 arrangements, 174 passing all four gates, 168 undetected non-identity alternatives — no exact-0 tolerance there) |
| `02_planted_edge.yaml` | W-PE: the PD46 strength grid, the MERNE algebra, the per-cell daily-net arithmetic (exact break-even at 0.5×), the one pinned cell, monotonicity, and the leakage-trap injection list with the expected structural refusals |
| `03_funding_friction.yaml` | the coherent funding null (W-FN) and the separate economic-friction stress world (W-FR): the settlement arithmetic, the cost model, and how the friction world is excluded from the campaign error estimate |
| `04_traps.yaml` | the six mandatory [G p.24] structural traps + the extra execution-delay sensitivity, each with its expected behaviour, stage and code |
| `05_holdout_receipt.yaml` | the per-world synthetic holdout regions, the sealed synthetic artefact, the receipt manifest with its canonical JSON and pinned sha256, the one-use rule and the region negative paths (c1's rules referenced) |
| `ze_bars_daily.csv` | the W-ZE derived UTC daily bars — the **whole** table (4 instruments × 9 days = 36 rows), c3's column shape |
| `ze_bars_hourly.csv` | a **declared window** of the W-ZE hourly store (16 of its 64 rows): the signal-price bar and the fill bar of the day-4 and day-5 decisions; §3 and `00_worlds.yaml` `published_windows` carry the rule, and the oracle reproduces every published row against the full store |
| `ze_funding.csv` | a **declared window** of the W-ZE funding table (24 of its 96 rows): the settlements of tape days 6 and 7 (rate 0, the funding null) with the D98 settlement mark; same rule, same reproduction |
| `ze_universe_member.csv` | the W-ZE PB2 membership ledger — the **whole** ledger table (4 decisions × 4 instruments = 16 rows): `eligible`, lagged rank, exclusions, cutoff |
| `ze_holdout_returns.csv` | the sealed synthetic holdout artefact (not a table: the exact bytes the receipt hashes; never trimmed) |
| `verify_oracle.py` | INDEPENDENT re-derivation: stdlib + PyYAML + `fractions`/`decimal` only, no project import; it reads this directory's own files plus, read-only, `specs/c2_design.md` (the trap stages) and `specs/search_spec.yaml` (the frozen `merne.*` leaves the planted-edge values are quoted from). `python3 tests/fixtures/hand/c5/verify_oracle.py` (exit 0 = ALL AGREE) |
| `MANIFEST.sha256` | SHA-256 of every file here except the manifest itself |

Run inside this directory: `shasum -a 256 -c MANIFEST.sha256`. Fixtures are generated once and never
edited by hand to make a test pass; a suspected defect goes back to the fixture author for a documented
re-derivation. `make oracles` wiring for `c5/` is **not** added here (the orchestrator owns `Makefile`).

## 3. Encoding rules

- UTF-8 YAML, safe subset. Dates and instants are quoted strings; no loader builds datetime objects.
- **Numbers.** An integral value is a quoted integer string. A non-integral rational is its exact reduced
  fraction as a string (`"96/173"`, `"-3"`). A value that is **irrational** (an exponential, a square
  root) is a mapping `{decimal: "<25 significant digits>", decimal_is_exact: false,
  decimal_significant_digits: 25}`; a signed irrational adds `sign: positive|negative`; a square root
  also carries `exact_square` (the exact rational under the root). Compare on the fraction or on the
  published digits, never on a float.
- **Derivations.** Values sit in a `values:` map and their arithmetic in a parallel `derivations:` map
  with the same keys, step by step with `[bracketed]` labels naming earlier quantities. The oracle
  asserts every non-null value has a non-empty derivation and re-derives the arithmetic.
- **Missing is never zero.** A missing or undefined value is `null` with a `null_reason`; a zero value, a
  skipped instrument and an unheld instrument are three different facts.
- CSV line endings LF. Instants are UTC. No YAML float exists anywhere in this directory.
- **Published windows (R11).** A CSV here is either the whole table or a **declared window** of the world's
  table. The rule is machine-readable in `00_worlds.yaml` `published_windows` (per file: `table`,
  `full_rows`, `window`, `window_rule`, `published_rows`, each with a derivation), restated in §2, and
  checked by the oracle: it re-derives the full table from this directory's own construction (the tape,
  the price path, the D98 settlement mark, the PD20/D83 fill — no production code) and asserts every
  published row equals the corresponding full-table row **cell for cell**, plus the declared sizes. The
  M2 header is fixed verbatim by the c3 contract (§4), so the declaration cannot live in a CSV comment
  line. Sizes: `ze_bars_daily.csv` 36 = 4×9 (whole); `ze_funding.csv` 24 of 96 = 4×3×2 of 4×3×8;
  `ze_bars_hourly.csv` 16 of 64 = 4×2×2 of 4×8×2; `ze_universe_member.csv` 16 = 4×4 (whole).
- **Why a window is not a contradiction.** The world's *stores* are keyed by their own day sets — the
  hourly store by the tape's decision days (`calendar.hourly_days` = days 1..8, 64 rows) and the funding
  table by the tape's settlement days (days 1..8, marks from the closes of days 0..7) — while the
  eligibility ledger is keyed by its *decision grid* (`calendar.decisions_ze` = D5..D8). So
  `ze_bars_hourly.csv` carries the **2026-06-05 decision, for which the ledger has no row** (the ledger
  starts at 2026-06-06, the window's second decision: a store is not a decision list, the same
  declaration c3 makes), and `ze_funding.csv` carries the settlement instants of 2026-06-08, a holdout
  day, whose D98 mark is nevertheless a discovery-region close (day 6). Both statements are checked by
  the oracle; neither is a claim about a value outside the declared construction.

## 4. The M2 world↔evaluator table contract (the shapes a world must emit)

Transcribed from `tests/fixtures/hand/c3/` — **these are the exact column shapes the C5 worlds emit; a
world that emits a different shape fails the M2 check in `verify_oracle.py`.** Eligibility is *routed
through the PB2 gate in every world* (PD45): the worlds publish the gate's output as an input, exactly as
c3 does; they never re-decide eligibility.

| table | columns (verbatim) | why C5 needs it |
|---|---|---|
| hourly `crypto_bar` | `instrument_id,symbol,open_time,close_time,open,high,low,close,volume,quote_volume,kind` | so the PD20/D83 01:00-open fill applies unchanged: every world declares the fill bar and the signal-price bar |
| derived daily bars | `instrument_id,symbol,day,date,close,quote_volume,hours,close_time,usable,reason` | the feature input; the PD23 usable rule and the [G p.7] reason codes |
| `funding_event` | `instrument_id,calc_time,funding_interval_hours,rate,settlement_mark,settlement_mark_alternative_d86` | the funding null and the friction world; the D98 mark with its labelled D86 alternative |
| `hourly_mark_bars` | `instrument_id,open_time,close_time,mark_open,mark_close` | the D98 settlement mark |
| `universe_member` | `universe_id,decision_time,instrument_id,eligible,lagged_rank,lagged_median_daily_quote_volume,exclusion_reasons,supporting_information_cutoff` | the PB2 gate output; the cross-sectional null's eligibility invariance |

The benchmark is **re-derived inside each world** by the frozen PB5 baseline code and "daily net excess"
is net of the same PD42 cost scenario on both sides (plan §6 C5); the worlds carry the cost scenario as a
parameter, they do not carry a benchmark series.

## 5. The worlds, their roles and their seeds (`00_worlds.yaml` is the record)

| world id | [G p.24] name | role (PD38) | base tape | seed |
|---|---|---|---|---|
| `W-ACC` | Accounting world | pass/fail structural suite (no error estimate) | the c3 world replayed | the c3 fixtures carry no RNG; the replay seed is `null` with reason `deterministic_replay_no_rng` |
| `W-ZE` | Zero-edge world | **principal null design** (100 certification campaigns) | own 4×8 tape | `20261012` |
| `W-BL` | Broken-link world | **principal null design** | W-ZE tape | `20261012` |
| `W-XS` | Cross-sectional null | **principal null design** | W-ZE tape | `20261012` |
| `W-PE` | Planted-edge world | power curve (PD50 cells) | own 5×6 tape | `20261013` |
| `W-LK` | Leakage trap | pass/fail structural suite | W-PE tables + injected columns | `20261013` |
| `W-FN` | the funding null | **principal null design** | W-ZE tape, funding rate 0 | `20261012` |
| `W-FR` | economic-friction **stress world** | **scenario only — never in the campaign error estimate** | own tape, deterministic positive carry | `20261014` |

## 6. Readings applied (each marked; `needs ratification` items are escalations, not silent choices)

| # | Reading | Status |
|---|---|---|
| R1 | The worlds emit the c3 table shapes (§4) and the evaluator consumes them unchanged; a world never re-decides eligibility | [G p.24] "Preserve the common market shocks"; PD45; c3 §2 |
| R2 | The zero-edge innovations are the **mean-adjusted log innovations**: the tape `r` (milli-units of log return) has `Σ_d r_d = 0` exactly per instrument, the price path is `p_d = 100·exp(Σ_{j≤d} r_j/1000)`, so `p_n = p_0 = 100` **exactly** and the path is a martingale in the price sense; the implied simple returns `m_d = 1000·(exp(r_d/1000) − 1)` have a strictly positive mean (the convexity term) — which is *correct* for a martingale and is the artifact [G p.24] warns about when the adjustment is skipped instead | [G p.24] verbatim; PD45 |
| R3 | The fixture's exact arithmetic is done on the innovation tape `r` (rational); the **moment-fit report is published on the implied simple returns** `m` (the measured panel's convention), to 25 significant digits | `needs ratification` (which series the production fit uses) |
| R4 | Coherence gates for the shuffle test: **G1** every instrument's tape sums to exactly 0; **G2** the day-`d` cross-sectional sum equals the declared factor path exactly; **G3** the AR(1) of squared returns lies in `[−1/10, 2/5]` per instrument; **G4** all six pairwise correlations are positive (the declared common-factor risk structure). The detection statistic is the **count of alternatives in an enumerated family that pass all four gates**; the published tolerance is exact equality (0) **in the SINGLE-ROW family** (26,880 arrangements, 0 undetected alternatives) and does not extend to the TWO-ROW family (`two_row_family`: 270,950,400 arrangements, 174 passing, 6 identities, 168 undetected non-identity alternatives — no exact-0 tolerance there) | gates are fixture-local declared structure (`needs ratification`); R2 of the tolerance comes from the estimator's standard error on 8 points (`1/sqrt(8) ≈ 0.354`) widened by the declared band |
| R5 | The plant adds a daily contribution `A·m·M` to the strategy's net return **before costs**, where `M = MERNE` (per day; C0b froze it as an exact fraction, quoted in `02_planted_edge.yaml`) and `c = M/2` is the measured daily cost drag at 1× costs (PD46), likewise frozen and quoted there — including every per-cell daily net and the pinned cell, all exact fractions, never decimals. The declared per-day cost drag at a 5-day holding horizon is `c/5` (one fifth of the daily turnover at the same per-rebalance cost) | PD46 for `M = 2c` and the grid; the `c/5` scaling is `needs ratification` |
| R6 | The friction world's cost model is PD10 (10 bp per side: 5 taker + 2 half-spread + 3 impact) charged on the filled notional at the c3 frozen portfolio sizes (1 name per leg, ±0.10 after the 10 % cap, gross 0.20) | PD10, PD21, c3 §6 |
| R7 | The campaign error estimate `I_b` (PD49) is computed only from the four principal designs; the accounting and leakage worlds are pass/fail; the planted world feeds the power curve; **the friction world never contributes** (its manifest row carries `counts_toward_campaign_error: false` and the aggregate reader refuses a bound computed over a design set containing it) | PD38, PD49, [G p.24] |
| R8 | Every world's synthetic holdout is a declared day range inside its own calendar; the **real** sealed market holdout is never read (`real_holdout_uses_in_0c = 0`) | [G p.24] "Use synthetic holdouts here"; PD51 |
| R9 | A world's generator parameters, seed and moment-fit vector are recorded in every campaign manifest | [G p.25]; PD45 |
| R10 | Refusal codes come from C2's closed list (§5 of `c2/SCHEMA.md`) and C1's list (§4 of `c1/SCHEMA.md`); where a mandatory trap has **no** code in either list the gap is escalated, never filled with an invented code | [G p.24]; plan §6 C5 |
| R11 | Every CSV here is the whole table or a **declared window** of the world's table: the rule is in `00_worlds.yaml` `published_windows` (sizes and rules with derivations), and the oracle re-derives each full table from this directory's own construction and reproduces every published row cell for cell. The refusal **stage** of a trap is likewise the stage its cited source fixes (`specs/c2_design.md` §7 for the compiler codes), never a stage asserted beside it | [G p.8] (values independent of the implementation); §3, §9 |

## 7. Ambiguities and escalations (reported, never silently resolved)

| # | Ambiguity | Reading applied | Needs |
|---|---|---|---|
| C5-A1 | [G p.24] requires "fat tails **and** clustered volatility", but on an 8-point zero-mean window the two compete (kurtosis is maximized by a single dominant outlier, the AR(1) of squares by blocks; a zero-mean sample cannot have both at full strength) | W-ZE realizes **both weakly and exactly**: pooled excess kurtosis `+161245/426409` (simple returns `+0.17` and pooled raw kurtosis `3.39`) and per-instrument squared-return AR(1) `(0.242, 0.316, −0.070, 0.049)`. The fixture pins the realized values, the gate band and the escalation; the production generator (longer window, larger cross-section) must reach the **measured** magnitudes, which C0b fills | ratification + the C0b measured vector |
| C5-A2 | PD45 lists nine fitted moments; the fixture cannot carry the measured values while it is built offline | the **fixture-scale** moment-fit report (`01_zero_edge.yaml` `moment_fit_report`) publishes the **shape**: `measured: null` + reason `C0B_MEASURED_not_available` for every row, the fitted (fixture-realized) value, the per-moment tolerance as `null` + reason `tolerance_bound_to_measured_value` — except the zero-conditional-mean row, whose tolerance is the exact 0 that [G p.24]/PD45 state. The two reason codes describe this FIXTURE path only, never an absent production panel: the panel exists — C0b locked the discovery-region partition from PB1's matrix and measured MERNE from the frozen PB5 report — and PD45's generator is fitted on it by C5 (`specs/search_spec.yaml` `generator.fitted_vector`, FROZEN_v4; `reports/gate_c/c5_fit/fit_report.json`, sha256 `98f26b90…`; all ten rows within their bands) | none open: the spec froze and the production fit then filled the vector (now FROZEN_v4); this fixture's offline shape is a declared property, not a placeholder |
| C5-A3 | [G p.24]'s broken-link world "shift signals versus outcomes in calendar blocks beyond their dependence horizon" does not name the horizon's source | the horizon is PD31's label/holding horizon (1 trading day for the daily pilot), the shift `K = 2` days; the fixture pins the pair-index set of every `K ∈ {0,1,2,3}` and the in-sample identity that the `+1` and `−1` pairings consume the **same 7 products** (so the sign of a shift is invisible in-sample; only availability separates them) | ratification of the horizon source |
| C5-A4 | The full-sample-scaler trap has **no code** in C2's closed refusal list (`c2/04_future_dependence.yaml` states the fold obligation, "not arrayed") | the trap is pinned with the mechanism (the C2 compile-time obligation: a scaler node carries a fold id and a training-segment interval) and a **proposed** code `SCALER_NOT_FOLD_SCOPED`, marked as not-in-the-c2-list | C2 schema bump or an explicit exemption |
| C5-A5 | The planted world's 5-name cross-section and the c3 frozen portfolio specification give `floor(5/5) = 1` name per leg and a binding 10 % instrument cap, so the realized legs are ±0.10, not ±0.5 | the plant arithmetic uses the **realized capped weights** (`0.20·δ` for a symmetric plant), consistent with c3's own consequence | c3-A1 ratification (already open) |
| C5-A6 | `c4/SCHEMA.md` A1 (block length for horizons > 30 days) is unresolved; W-PE's 5-day horizon is below 30 days, so the 7/14/30 grid covers it | no new value; the overlap flag (`c3` R16) is carried by the 5-day cell | none here |
| C5-A7 | [G p.24]'s "the extra legitimate execution delay" is "+1 hourly bar" in the plan's reading of PD20/D83 | the sensitivity variant fills at the **02:00 open** instead of 01:00; the fixture asserts the instant arithmetic only, and carries [G p.24]'s own warning that performance is **not** required to decay smoothly | none (the plan states it) |

## 8. Acceptance map (plan §6 C5 → fixture)

| C5 acceptance clause | Fixture |
|---|---|
| world-coherence suite: the shuffle test is detected as a different world | `01_zero_edge.yaml` `coherence_gates`, `zero_factor_witness`, `independent_shuffle_witness`, `shuffle_enumeration` |
| the zero conditional mean within tolerance | `01_zero_edge.yaml` `zero_conditional_mean` + `moment_fit_report` |
| moment-match report against the measured panel (PD45) | `01_zero_edge.yaml` `moment_fit_report` (measured `null` + reason, C5-A2) |
| broken-link recovery/refusal test | `04_traps.yaml` `T3` + `01_zero_edge.yaml` `broken_link_alignment` |
| cross-sectional permutation preserves eligibility and destroys ranking power | `00_worlds.yaml` `W-XS` + `04_traps.yaml` `T4` |
| planted-edge monotonicity | `02_planted_edge.yaml` `power_grid`, `monotonicity` |
| leakage trap driven through the full pipeline with the expected structural refusal | `02_planted_edge.yaml` `leakage_trap` |
| each mandatory trap is one named test; the four "reject" traps + the future-row and delayed-forecast traps are the **C1 gate acceptance** | `04_traps.yaml` T1–T6 |
| the friction world is asserted never to be read by the campaign error accounting | `03_funding_friction.yaml` `campaign_error_exclusion` |
| synthetic holdouts; the real sealed holdout is never consumed | `05_holdout_receipt.yaml` |
| §6.0 S28 the null generator + whole-campaign runner runtime estimate | the worlds' declared sizes (`00_worlds.yaml` `runtime_sizing`) |

**Not in scope here:** the campaign runner, the seed blocks, the bound and the Gate C record (C6); the
DSR/PBO/CPCV/bootstrap arithmetic (C4); the DSL grammar itself (C2); the registry and the seal
implementation (C1). This directory states the worlds' expected *properties* and *behaviours*, not their
production code.

## 9. Mutation probes (evidence the oracle has teeth)

`verify_oracle.py` exits non-zero on any disagreement. Thirteen deliberate one-line mutations were applied
to a **throwaway copy** of this directory (kept outside the repository, the c2/c3 precedent; the copy
preserves the repo-relative layout, so the c3 replay links and `specs/c2_design.md`'s stage table resolve
exactly as they do here and the baseline is clean), each with the copy's `MANIFEST.sha256` regenerated so
the manifest guard is not what trips; every one was detected (exit 1) and the unmutated copy agreed
(`exit=0`, `728 checks, ALL AGREE`) in the same run. The mutation driver is a throwaway script kept
outside the repository; the mutations are recorded here so a reviewer can re-apply them.

| probe | mutation | result |
|---|---|---|
| baseline | none | `exit=0  728 checks, 0 failures  RESULT: ALL AGREE` |
| `ze_tape_cell` | `01_zero_edge.yaml` AAA day-1 tape cell `-3` → `-4` | `exit=1  1 failure` |
| `xsec_mean_path` | `01_zero_edge.yaml` `cross_sectional_means` day-1 `-9/4` → `-2` | `exit=1  1 failure` |
| `g3_band` | `01_zero_edge.yaml` `G3_band` upper `2/5` → `1/5` (the world then fails its own gate) | `exit=1  9 failures` |
| `shuffle_count` | `01_zero_edge.yaml` `gates_passing_per_row` `1` → `0` | `exit=1  1 failure` |
| `witness_gates_passed` | `01_zero_edge.yaml` the shuffle witness `gates_passed` `'3'` → `'4'` (a count contradicting its own gate rows) | `exit=1  2 failures` |
| `fit_liquidity_c3` | `01_zero_edge.yaml` `liquidity_dispersion` fitted `[21600000, 18000000, 14400000]` → `[19200000, 24000000, 12000000]` (c3's vector) | `exit=1  1 failure` |
| `artefact_bytes` | `05_holdout_receipt.yaml` `bytes` `333` → `334` | `exit=1  2 failures` |
| `receipt_digest` | `05_holdout_receipt.yaml` `manifest_sha256` last hex digit `7` → `8` | `exit=1  1 failure` |
| `null_measured_to_zero` | `01_zero_edge.yaml` the `daily_return_sd` measured cell `null` → `'0'` (a missing value turned into a zero) | `exit=1  1 failure` |
| `planted_cell` | `02_planted_edge.yaml` `pinned_cell_daily_net_coefficient` `1` → `0` | `exit=1  1 failure` |
| `friction_counted` | `03_funding_friction.yaml` the W-FR `is_not_a_null` row `counts_toward_campaign_error` `false` → `true` | `exit=1  1 failure` |
| `trap_unchanged_set` | `04_traps.yaml` `earlier_decisions_unchanged` `[2026-07-03T00:00:00.000Z]` → `[2026-07-03T00:00:00.000Z, 2026-07-04T00:00:00.000Z]` (re-adding the changed decision, §10 item 4) | `exit=1  2 failures` |
| `trap_stage` | `04_traps.yaml` T3b `stage: parse` → `type_check` | `exit=1  1 failure` |
| `window_rule` | `00_worlds.yaml` the funding window rule `tape days 6 and 7` → `tape days 7 and 8` | `exit=1  1 failure` |
| `c0b_merne_c` | `02_planted_edge.yaml` `symbols.c` numerator last digit `7` → `8` (a mistranscription of the frozen drag) | `exit=1  15 failures` |
| `c0b_merne_M` | `02_planted_edge.yaml` `symbols.M` numerator last digit `7` → `8` | `exit=1  6 failures` |
| `c0b_net_1day_cell` | `02_planted_edge.yaml` the `7c` cell of `daily_net_1day` denominator last digit `0` → `1` | `exit=1  1 failure` |
| `c0b_pinned_net` | `02_planted_edge.yaml` `pinned_cell_daily_net` numerator last digit `7` → `8` | `exit=1  2 failures` |
| `c0b_step_difference` | `02_planted_edge.yaml` `step_difference_1day` numerator last digit `7` → `8` | `exit=1  2 failures` |
| `c0b_net_slope` | `02_planted_edge.yaml` `net_slope_per_unit_Am_1day` numerator last digit `7` → `8` | `exit=1  2 failures` |
| `c0b_missing_derivation` | `02_planted_edge.yaml` delete the `symbols.derivations.Am` line (a value with no derivation) | `exit=1  1 failure` |

Annotation (added on top of commit `bc809ff`, the two-row correction, by the same fixture author): the
same script now reports `exit=0  768 checks, 0 failures  RESULT: ALL AGREE` (728 → 768: the added checks
re-derive the two-row family — 270,950,400 arrangements, 254 G2-passers, 174 passing all four gates, 6
identities, 168 undetected non-identity alternatives, the six per-pair counts — and pin the corrected
scope wording), and eight one-line probes of the new pins on the same throwaway scheme (the total, the
passers, the identities, the undetected count, one per-pair count, the false-pair-claim phrase, the two
scope phrases) were each detected. The `728` figure above and the table's baseline row are the
pre-correction record and are left as history.

Second annotation (the C0b drift pass, by the same fixture author, on top of commit `7586cce9`): the
planted-edge section now also machine-checks the frozen MERNE pair and every value that depends on it,
so the same script reports `exit=0  802 checks, 0 failures  RESULT: ALL AGREE` (768 → 802; the added
checks are in the `02_planted_edge` section, 36 → 70). The pinned values were symbolic `2*c` at
authoring time and were never frozen; the frozen fractions are quoted from `specs/search_spec.yaml`
(C0b) and the new checks **re-read that file**, compare the fixture's `symbols.M` / `symbols.c` against
the `merne.merne_value` / `merne.measured_daily_cost_drag` leaves digit for digit, re-verify the
`M = 2c` identity on both the leaves and the declarations, and then RE-DERIVE (never copy) each
dependent value from the declared `c`: `cost_drag_1day` = c, `cost_drag_5day` = c/5, the ratio, the ten
`daily_net_{1,5}day` cells = (2·A·m − k)·c, the pinned cell = c = M/2, the `step_difference_*` (the
finest grid step, `c`, 1-day and 5-day) and `net_slope_per_unit_Am_{1,5}day` (the derivative, `2c` = M)
— plus the adjacent-cell step pattern `c, c, 2c, 4c` rebuilt from the declared multiplier list, the
positivity of every step and of the slope, and a one-derivation-per-value check on the four re-derived
blocks. On the same throwaway scheme: **all thirteen probes in the table above were re-run and every
one was still detected (exit 1)** with the failure counts already recorded, except `g3_band`, which now
exits 1 from a `KeyError` inside the two-row enumeration — its `9 failures` cell is the pre-two-row
record, and the new behaviour is pre-existing and independent of this pass (verified by re-running the
same mutation against the pre-pass oracle, which fails identically at its line 508); and the **seven
new probes** added in the table above were each detected with the failure counts shown (`c0b_merne_c`
15, `c0b_merne_M` 6, `c0b_net_1day_cell` 1, `c0b_pinned_net` 2, `c0b_step_difference` 2,
`c0b_net_slope` 2, `c0b_missing_derivation` 1). The `728` and `768` figures remain the earlier records
and are left as history.

Lint: the repo-wide `uv run ruff check .` and `uv run ruff format --check .` are green; `pyproject.toml`
deliberately excludes `tests/fixtures/hand/*/verify_oracle.py` from ruff (D46: the oracle is
manifest-locked and must not be rewritten — `make check` runs it instead), so this script is not
reformatted by any fixer.

## 10. Post-landing amendments (the five observations the C5 builder reported)

`specs/c5_design.md` §11 records five fixture-side observations the C5 builder reported instead of silently
absorbing them. Each was re-derived here by the fixture author; every change below is a fixture-side value
or declaration fixed by **this directory's own arithmetic** (never by the implementation), and **no CSV row
changed** — the published windows were already exact, they were simply not declared.

| # | builder's observation (§11) | what this directory now declares | the derivation that fixes it |
|---|---|---|---|
| 1 | §11.2: `ze_funding.csv` (24 rows) and `ze_bars_hourly.csv` (16 rows) are windows of the world's tapes, and no section said so | §2 file table + §3 "Published windows (R11)" + `00_worlds.yaml` `published_windows` (with `calendar.hourly_days`); the oracle re-derives both full tables and reproduces every published row cell for cell | funding: 4×3×8 = 96 full rows, window 4×3×2 = 24 (the settlement days 6–7, whose D98 marks are the closes of days 5–6); hourly: 4×8×2 = 64 full rows, window 4×2×2 = 16 (the decision days 4–5: signal at `(d−1)T23:00` = close(d−1), fill at `dT01:00` = close(d−1)×1001/1000); the hourly window's day-4 decision (2026-06-05) has no ledger row because the ledger's grid is D5–D8 — a store is not a decision list |
| 2 | §11.4: the shuffle witness's `gates_passed: '2'` contradicted its own four gate rows | `gates_passed: '3'` (and the derivation now counts the rows); the oracle derives the count for all three worlds and checks every published gate cell against the computed gate | G1 pass, G2 pass, G3 fail, G4 pass → three passes; the witness is caught by G3 alone, which its own derivation already said |
| 3 | §11.5: `liquidity_dispersion` published `[19200000, 24000000, 12000000]` while citing this directory's ledger | `[21600000, 18000000, 14400000]`, with the ledger arithmetic in the derivation; the oracle rebuilds the vector from `ze_universe_member.csv` and from `ze_bars_daily.csv` | the cited ledger's eligible set in lagged-rank order: AAA rank 1 = 21,600,000; BBB rank 2 = 18,000,000; CCC rank 3 = 14,400,000 (DDD 7,200,000 is not eligible); each is the median of the constant `quote_volume` column of `ze_bars_daily.csv` over the lagged window. The old cell was c3's own vector (c3's ledger: 19,200,000 / 24,000,000 / 12,000,000) |
| 4 | §11.6: `earlier_decisions_unchanged` contained 2026-07-04, whose row the trap changes | `[2026-07-03T00:00:00.000Z]`, plus a new `changed_decisions` cell and the two missing before-delay flags, plus `decision_d03` and `coverage_demand_starts_at`; the oracle derives both sets from the declared flags | d04 true→false and d05 true→false are the changes; d06 is true→true; "earlier" is exactly the decisions **strictly before** the first change (d04) = {d03}; d03 lies outside the coverage demand (`coverage_demand_starts_at` = d04), so its row is byte-identical in both worlds |
| 5 | §11.7: T3a/T3b declared `stage: type_check` | `stage: parse` (codes unchanged); the oracle checks the stage and binds it to `specs/c2_design.md` §7's parse row | §7 lists `NEGATIVE_SHIFT` and `CENTERED_ROLLING_WINDOW` in the parse row ("the parse/structural surfaces precede everything") and `c2/SCHEMA.md` §5 fixes `refused_at ∈ {parse, type_check, limit_check}`; T3c's `limit_check` and T3d's `runtime_read` (C1's seal, outside the compiler envelope) are unchanged |
