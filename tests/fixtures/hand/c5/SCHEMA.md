# C5 hand-fixture schema — 0C null worlds, the funding/friction case and the structural traps

`schema_version: 1`. Status: **fixtures authored by the independent fixture author (`quant-fixture-author`,
[G p.34] role table); every reading marked `needs ratification` is the author's stated reading of an
under-specified point and must be ratified by the builder's review before code freezes.** No file under
`src/` was read; no project code is imported anywhere in this directory; every value was derived by hand
arithmetic (a `python3` `fractions`/`decimal` calculator) before any C5 code exists ([G p.8]).

Purpose: a builder, tester or reviewer can read every expected value here, recheck it with a calculator,
and know which rule produced it — without guessing and without reading production code.

## 1. Source of truth

| Authority | What it fixes here |
|---|---|
| **[G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, page 24 read in full** | the six-world table (construction + "failure it should expose" for each), "Make the null internally coherent" (regenerate consistent prices and features; do not shuffle; mean-adjusted log innovations or lognormal convexity creates an unintended expected simple return; preserve common market shocks across instruments; independently shuffling every cell destroys cross-sectional dependence and gives unrealistically easy statistical tests; a shuffled return series without its mean removed is a confidence-interval exercise, not a zero-alpha null), the funding paragraph (a coherent null in which predictable funding is absent or offset by the defined risk/price process; deterministic positive carry is an exploitable structure, not a clean no-edge test; keep a **separate economic-friction stress world**), and the mandatory structural traps (modify future rows; delay a filing/funding forecast; negative shift, centered window, full-sample scaler, holdout path read; the extra legitimate execution delay sensitivity, "do not require performance to decay smoothly: real signals can decay abruptly too") |
| `docs/plan_phase0c.md` §6.0 rows **S17, S18, S21, S28**, **§6 C5** (the full acceptance list), §7, §4 (the `nulls/` layout) | the world list and roles, the world↔evaluator contract (M2, §6 below), the campaign-error accounting, the coherence suite, the trap suite = C1 gate acceptance, the moment-fit report |
| `tests/fixtures/hand/c3/SCHEMA.md` + the c3 directory | the world↔evaluator table contract: `bars_hourly.csv`, `bars_daily.csv` (derived UTC daily bars), `funding.csv`, `hourly_mark_bars.csv`, `universe_member.csv` — **column names and semantics are used verbatim**; the 00:00 decision / 01:00 fill (PD20/D83), the D98 settlement mark, the PB2 eligibility ledger and the frozen portfolio specification |
| `specs/search_spec.yaml` (DRAFT_v1) `nulls.*`, `generator.*`, `merne.*`, `power.*`, `seeds.*`, `region_scoping.*`, `dsl_limits.*`, `missing_score` | PD38's design roles, PD45's generator/moment list, PD46's power grid and horizons, PD50's power-cell rule, PD51's regions, PD43's window grid |
| `docs/plan_phase0c.md` §5 **PD38, PD45, PD46, PD49, PD50, PD51**; `docs/plan_phase0b.md` PD5, PD9, PD10, PD20, PD21, PD22, PD23, PD31; `docs/decision_log.md` D83, D86, D98 | the frozen defaults this directory consumes: design roles, the moment list, MERNE's definition, the promotion event, the power cells, the region seal, the tie-break, the cost/delay/portfolio conventions |
| `tests/fixtures/hand/c2/SCHEMA.md` §5 (the closed refusal-code list), `tests/fixtures/hand/c1/SCHEMA.md` §4 (the receipt/region codes) | the refusal codes the trap suite asserts; **they are referenced, never re-derived** |
| `tests/fixtures/hand/c4/SCHEMA.md` | the bootstrap/statistics readings the worlds' coherence interacts with (the dependence the tests must face, the "not a shuffle" rule) |

`[O]` is not used. **No number is invented**: every expected value is derived from this directory's own
inputs by the arithmetic in its derivation, or is a frozen value quoted with its source. Where PD45's
*measured* moments would be needed, the value is `null` with the reason `C0B_MEASURED_not_available` —
the measured panel (PB2/PB5) does not exist while 0C builds offline, and inventing a measured value is
forbidden ([G p.3], plan §5 PD45). `MERNE` is carried as a symbol `M` for the same reason.

## 2. Files

| file | shows |
|---|---|
| `00_worlds.yaml` | the contract and the index: the six worlds + the funding case + the friction world; per world its role (principal design / structural suite / power / scenario), generator parameters, seed, region map, the synthetic holdout and the campaign-error treatment; the M2 table contract transcribed from c3; the closed reason-code vocabulary |
| `01_zero_edge.yaml` | W-ZE: the channel design, the 4×8 innovation tape, the price path, the moments, the mean-adjustment identity (hand-verified on AAA), the four coherence gates with the zero-factor witness, the independent-shuffle witness and the exhaustive single-row shuffle enumeration |
| `02_planted_edge.yaml` | W-PE: the PD46 strength grid, the MERNE algebra, the per-cell daily-net arithmetic (exact break-even at 0.5×), the one pinned cell, monotonicity, and the leakage-trap injection list with the expected structural refusals |
| `03_funding_friction.yaml` | the coherent funding null (W-FN) and the separate economic-friction stress world (W-FR): the settlement arithmetic, the cost model, and how the friction world is excluded from the campaign error estimate |
| `04_traps.yaml` | the six mandatory [G p.24] structural traps + the extra execution-delay sensitivity, each with its expected behaviour, stage and code |
| `05_holdout_receipt.yaml` | the per-world synthetic holdout regions, the sealed synthetic artefact, the receipt manifest with its canonical JSON and pinned sha256, the one-use rule and the region negative paths (c1's rules referenced) |
| `ze_bars_daily.csv` | the W-ZE derived UTC daily bars (4 instruments × 9 days), c3's column shape |
| `ze_bars_hourly.csv` | the W-ZE hourly bars whose structure is asserted (the 01:00 fill bar and the signal-price bar) |
| `ze_funding.csv` | the W-ZE realized settlements (the funding null: rate 0) with the D98 settlement mark |
| `ze_universe_member.csv` | the W-ZE PB2 membership ledger (`eligible`, lagged rank, exclusions, cutoff) |
| `ze_holdout_returns.csv` | the sealed synthetic holdout artefact (the exact bytes the receipt hashes) |
| `verify_oracle.py` | INDEPENDENT re-derivation: stdlib + PyYAML + `fractions`/`decimal` only, no project import. `python3 tests/fixtures/hand/c5/verify_oracle.py` (exit 0 = ALL AGREE) |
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
| R4 | Coherence gates for the shuffle test: **G1** every instrument's tape sums to exactly 0; **G2** the day-`d` cross-sectional sum equals the declared factor path exactly; **G3** the AR(1) of squared returns lies in `[−1/10, 2/5]` per instrument; **G4** all six pairwise correlations are positive (the declared common-factor risk structure). The detection statistic is the **count of alternatives in an enumerated family that pass all four gates**; the tolerance is exact equality (0) | gates are fixture-local declared structure (`needs ratification`); R2 of the tolerance comes from the estimator's standard error on 8 points (`1/sqrt(8) ≈ 0.354`) widened by the declared band |
| R5 | The plant adds a daily contribution `A·m·M` to the strategy's net return **before costs**, where `M = MERNE` (per day, a symbol: C0b measures it) and `c = M/2` is the measured daily cost drag at 1× costs (PD46). The declared per-day cost drag at a 5-day holding horizon is `c/5` (one fifth of the daily turnover at the same per-rebalance cost) | PD46 for `M = 2c` and the grid; the `c/5` scaling is `needs ratification` |
| R6 | The friction world's cost model is PD10 (10 bp per side: 5 taker + 2 half-spread + 3 impact) charged on the filled notional at the c3 frozen portfolio sizes (1 name per leg, ±0.10 after the 10 % cap, gross 0.20) | PD10, PD21, c3 §6 |
| R7 | The campaign error estimate `I_b` (PD49) is computed only from the four principal designs; the accounting and leakage worlds are pass/fail; the planted world feeds the power curve; **the friction world never contributes** (its manifest row carries `counts_toward_campaign_error: false` and the aggregate reader refuses a bound computed over a design set containing it) | PD38, PD49, [G p.24] |
| R8 | Every world's synthetic holdout is a declared day range inside its own calendar; the **real** sealed market holdout is never read (`real_holdout_uses_in_0c = 0`) | [G p.24] "Use synthetic holdouts here"; PD51 |
| R9 | A world's generator parameters, seed and moment-fit vector are recorded in every campaign manifest | [G p.25]; PD45 |
| R10 | Refusal codes come from C2's closed list (§5 of `c2/SCHEMA.md`) and C1's list (§4 of `c1/SCHEMA.md`); where a mandatory trap has **no** code in either list the gap is escalated, never filled with an invented code | [G p.24]; plan §6 C5 |

## 7. Ambiguities and escalations (reported, never silently resolved)

| # | Ambiguity | Reading applied | Needs |
|---|---|---|---|
| C5-A1 | [G p.24] requires "fat tails **and** clustered volatility", but on an 8-point zero-mean window the two compete (kurtosis is maximized by a single dominant outlier, the AR(1) of squares by blocks; a zero-mean sample cannot have both at full strength) | W-ZE realizes **both weakly and exactly**: pooled excess kurtosis `+161245/426409` (simple returns `+0.17` and pooled raw kurtosis `3.39`) and per-instrument squared-return AR(1) `(0.242, 0.316, −0.070, 0.049)`. The fixture pins the realized values, the gate band and the escalation; the production generator (longer window, larger cross-section) must reach the **measured** magnitudes, which C0b fills | ratification + the C0b measured vector |
| C5-A2 | PD45 lists nine fitted moments; the measured panel does not exist while 0C builds | the moment-fit report publishes the **shape**: `measured: null` + reason `C0B_MEASURED_not_available` for every row, the fitted (realized) value, the per-moment tolerance as `null` + reason `tolerance_bound_to_measured_value` — except the zero-conditional-mean row, whose tolerance is the exact 0 that [G p.24]/PD45 state | a one-line freeze at FROZEN_v1 |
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

`verify_oracle.py` exits non-zero on any disagreement. Nine deliberate one-line mutations were applied to
a **throwaway copy** of this directory (kept outside the repository, the c2/c3 precedent), each with the
copy's `MANIFEST.sha256` regenerated so the manifest guard is not what trips; every one was detected
(exit 1) and the unmutated copy agreed (`exit=0`, `625 checks, ALL AGREE`) in the same run. The mutation
driver is a throwaway script kept outside the repository; the mutations are recorded here so a reviewer
can re-apply them.

| probe | mutation | result |
|---|---|---|
| baseline | none | `exit=0  625 checks, 0 failures  RESULT: ALL AGREE` |
| `ze_tape_cell` | `01_zero_edge.yaml` AAA day-1 tape cell `-3` → `-4` | `exit=1  1 failure` |
| `xsec_mean_path` | `01_zero_edge.yaml` `cross_sectional_means` day-1 `-9/4` → `-2` | `exit=1  1 failure` |
| `g3_band` | `01_zero_edge.yaml` `G3_band` upper `2/5` → `1/5` (the world then fails its own gate) | `exit=1  7 failures` |
| `shuffle_count` | `01_zero_edge.yaml` `gates_passing_per_row` `1` → `0` | `exit=1  1 failure` |
| `artefact_bytes` | `05_holdout_receipt.yaml` `bytes` `333` → `334` | `exit=1  2 failures` |
| `receipt_digest` | `05_holdout_receipt.yaml` `manifest_sha256` last hex digit `7` → `8` | `exit=1  1 failure` |
| `null_measured_to_zero` | `01_zero_edge.yaml` the `daily_return_sd` measured cell `null` → `'0'` (a missing value turned into a zero) | `exit=1  1 failure` |
| `planted_cell` | `02_planted_edge.yaml` `pinned_cell_daily_net_coefficient` `1` → `0` | `exit=1  1 failure` |
| `friction_counted` | `03_funding_friction.yaml` `counts_toward_campaign_error` `false` → `true` | `exit=1  1 failure` |

Lint: the repo-wide `uv run ruff check .` and `uv run ruff format --check .` are green; `pyproject.toml`
deliberately excludes `tests/fixtures/hand/*/verify_oracle.py` from ruff (D46: the oracle is
manifest-locked and must not be rewritten — `make check` runs it instead), so this script is not
reformatted by any fixer.
