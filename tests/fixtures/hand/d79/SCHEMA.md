# D79 hand-fixture schema (`schema_version: 1`; conventions `specs/d79_conventions.md`, DRAFT, NOT APPROVED)

Purpose: expected values for decision D79 (price discontinuities): (a) a security whose signal window contains a single-session split-adjusted close ratio `>= 10` or `<= 1/10` that is not explained by an accepted split is excluded at formation with code `price_discontinuity_unverified`, reading only data up to the decision session; (b) such a move in a LEG name's holding month keeps the computed return and flags the month `price_discontinuity_in_holding`; (c) every flagged case is listed. The files cover the four boundary ratios, accepted splits that do and do not explain a jump, a jump dated after the decision session, a jump that leaves the window, a jump across missing sessions, holding-month jumps for leg and middle names, and the interaction with the P-W4 attribution order, on synthetic securities and the REAL NYSE calendar, with exact derivations.
Source of truth: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` pages 5, 7, 8, 9, 10; `docs/decision_log.md` D31-D33, D37, D38, D41, D42, D45, D47, D48, D53, D54, D55, D64, D66, D68, D70, D75, D78, D79, D80; `specs/wp8_conventions.md`, `specs/wp9_conventions.md`, `specs/wp10_conventions.md`, `specs/wp4_design.md` 3.3 and 4.8, `specs/runner_design.md`; the draft `specs/d79_conventions.md` (readings R1..R12, UNRESOLVED list U-D79-1..9).
All securities are fictional, all prices synthetic, all dates real NYSE sessions (2023-01-30 .. 2024-05-31, 337 sessions). No vendor data, no `src/`.

**Conditionality.** `specs/d79_conventions.md` is a DRAFT. Every expected value is the outcome under the PROPOSED readings named in the file. Where an UNRESOLVED reading changes a value, the file gives the outcome under each candidate reading (main world: the four combinations of `MW` and `GP`; probe world: file 07). The headline reading (momentum window B, usable-consecutive pairs) is the wording of the requester, not a decision: a test must pick its reading explicitly and must not freeze the headline into `specs/calibration_spec.yaml` before the orchestrator resolves it.

Files (SHA-256 of every file except the manifest itself is in `MANIFEST.sha256`):

| file | content |
|---|---|
| `SCHEMA.md` | this file |
| `bars.csv` | the main world: 44,061 daily bars of 131 securities (section 2) |
| `probes_bars.csv` | the probe world: 1,685 bars of 5 securities for function-level, reading-dependent probes (never ranked) |
| `00_inputs.yaml` | the rule, calendar, decision dates with the exact window of every factor and reading, the readings axes, accepted split events, the families and events that generate both CSV files, design-intent anchors (expected exclusion table, roles) |
| `01_pair_evaluations.yaml` | pair level, per non-core security: the pair around each level shift (exact ratio, integer-cent tests, float64 comparison, split explanation), every flagged pair of the series with and without the explanation, usable-consecutive versus adjacent-only; the core names' extreme ratios |
| `02_formation_outcomes.yaml` | per decision date: universe, WP8 pre-exclusions, counts per reading combination, per non-core name the state per factor under every combination and the full derivation under the headline |
| `03_rankings_and_legs.yaml` | per decision date and factor: the full headline ranking with exact signals / exact annualised variances, legs, weights; legs, N and k under the other three combinations |
| `04_holding_months.yaml` | per decision date and factor: the headline legs' academic holding returns (returns kept), `R_high`, `R_low`, spread, funded, month flag, flagged names, names outside the legs with a holding-month jump (not flagged), flags per reading, the flagged-case list |
| `05_attribution.yaml` | the new code against the P-W4 order: WP8 reasons, the discontinuity of the series, the listing under each stage reading, primary under each ordering reading |
| `06_prefix_vs_full.yaml` | the prefix-versus-full assertion (the verifier executes it) |
| `07_probes.yaml` | the reading-dependent probes: explanation date and band, daily versus month-end levels, window edge with a gap |
| `verify_oracle.py` | INDEPENDENT re-derivation (stdlib + PyYAML + fractions + decimal; imports no project code and nothing from the generator): `python3 tests/fixtures/hand/d79/verify_oracle.py` (about 40 s, exit code 0 = all agree) |
| `build_fixture.py` | the generator that wrote the CSV and YAML files. A SEPARATE implementation (Fraction arithmetic, dict-of-rows, sorted ranking) from `verify_oracle.py` (arrays indexed by session, integer cents, position-counting rank, read guard). Kept for re-derivation, not a test dependency |

Run `sha256sum -c MANIFEST.sha256` inside this directory. Fixtures are generated once and never edited by hand to make a test pass; a suspected defect goes to `quant-fixture-author` for a documented re-derivation (a note in `docs/decision_log.md`).

## 1. Encoding rules

- UTF-8 YAML, safe subset. Dates are quoted strings `"YYYY-MM-DD"`, months `YYYY-MM`. Never let a loader build date objects.
- **Numbers.** Every computed number that is not a count is `{fraction, decimal, decimal_is_exact}`: `fraction` is the EXACT reduced fraction (`"817/88"`, integers as `"9"`); load with `Fraction(text)` and compare on it. `decimal` is a display string, exact when `decimal_is_exact`, otherwise rounded to 15 significant digits. A square root of a non-square rational (low-vol `vol`) is `{exact_square, decimal, decimal_is_exact: false, decimal_significant_digits: 25}`; a perfect square is given in the rational form (`BND_R999` has `vol = 899/100`). A Float64 comparison uses 1e-10 absolute ([G p.12]) EXCEPT for the ratio test itself and every eligibility / ranking decision, which are exact (D53): see R1.
- **Derivations.** Every record carrying a number also carries (itself or in an enclosing record) a `derivation:` string with the arithmetic step by step; `verify_oracle.py` asserts that every number sits under a derivation.
- **Missing** is `null` plus a reason code from [G p.7]; never 0. An excluded name carries no signal and no variance.
- **bars.csv columns** `id,session,close,volume,dividend`. `close` is a decimal STRING with two decimals (the split-adjusted close; Open = High = Low = Close for a usable row); `volume` an integer; `dividend` always empty. A session with no line is absent. A zero-OHLC row has close `0.00` and the stated volume: a MISSING quote (reason `no_trade` for volume 0). Rows are sorted by (id, session).
- **State letters** in `02`: `.` eligible, `x` excluded by the discontinuity rule only, `W` excluded by a WP8 screen (never reaches the signal stage), `h` history test only, `hx` history test and discontinuity, `O` outside U. `states_by_reading` strings are `momentum/lowvol`.
- **Reading combinations** `B_U` (headline), `A_U`, `B_Ad`, `A_Ad`: `MW` = momentum window A (month-end `t-13` .. `t-2`) or B (month-end `t-13` .. the formation close); `GP` = U (consecutive usable closes) or Ad (adjacent sessions only). EDGE, EXD, BAND, daily-versus-month-end readings are probe-world axes (file 07).
- Reason vocabulary: WP8 `price_below_min`, `price_band_straddles_5usd`, `dollar_volume_window_incomplete`, `dollar_volume_below_min`; signal tests `MISSING_RETURN_IN_WINDOW`, `BELOW_MIN_VALID_OBSERVATIONS`, `MAX_GAP_EXCEEDED`, new `price_discontinuity_unverified`; holding flag `price_discontinuity_in_holding`; data-level reasons from [G p.7]. Whether the new code is a `reason_code` or a detail is UNRESOLVED (R8d); tests assert the string in the list of failed tests.

## 2. The synthetic world

### 2.1 Calendar, decision dates and windows

NYSE closures 2023-2024 are regenerated from rules in the verifier (scan of every day, Easter by the Gregorian algorithm, Saturday to Friday and Sunday to Monday observance) and asserted equal to the published lists of `specs/wp8_conventions.md` W02. Session index `j`: `j = 0` is 2023-01-30, `j = 336` is 2024-05-31. Month index `m`: 1 = 2023-01, 17 = 2024-05. `M(m)` is the last session of month `m`.

| id | decision date `d` | `j` | holding month (month-end) | low-vol window (253 closes) | momentum window A | momentum window B (headline) |
|---|---|---|---|---|---|---|
| D1 | 2024-01-31 | 252 | 2024-02 (2024-02-29) | 2023-01-30 .. 2024-01-31 | 2023-01-31 .. 2023-12-29 | 2023-01-31 .. 2024-01-31 |
| D2 | 2024-02-29 | 272 | 2024-03 (2024-03-28) | 2023-02-28 .. 2024-02-29 | 2023-02-28 .. 2024-01-31 | 2023-02-28 .. 2024-02-29 |
| D3 | 2024-03-28 (Good Friday closed) | 292 | 2024-04 (2024-04-30) | 2023-03-28 .. 2024-03-28 | 2023-03-31 .. 2024-02-29 | 2023-03-31 .. 2024-03-28 |
| D4 | 2024-04-30 | 314 | 2024-05 (2024-05-31) | 2023-04-28 .. 2024-04-30 | 2023-04-28 .. 2024-03-28 | 2023-04-28 .. 2024-04-30 |

A pair is inside a window iff BOTH of its closes are inside it. A holding-month pair has its later session in `(d, M(holding month)]` and both closes in `[d, M(holding month)]`.

### 2.2 Families (every close, volume is derivable from these formulas; `verify_oracle.py` regenerates both CSV files from `00_inputs.yaml` and requires equality)

- **STEP** (`P0`, `s`): `close_cents = 100 (P0 + s m) x mult`, `m` the month index of the session: constant within a calendar month, one step on the first session of each month (ratio `x_(m+1)/x_m`, between 32/37 = 0.865 and 127/122 = 1.041 over the 109 core names: never a discontinuity). `mult` is the product of the ratios of the declared level shifts dated on or before the session (a persistent shift).
- **FLAT** (`flat_cents`): constant close, times `mult`. Pre-jump closes are 20.00, 200.00 etc.; a shift on one session is a single pair of ratio exactly the declared one.
- **Volume** `vol_even` on even `j`, `vol_even + 1` on odd `j` (consecutive differ: no 60-row window has a common divisor above 1; the verifier checks, so no false split signature exists).
- Every close must be an integer number of cents (asserted).

### 2.3 Securities

Core: `C001`..`C109` (STEP, `s` in {-5..-1, 1..5}, `P0` 115..157): eligible everywhere under every reading, no pair outside (1/10, 10); they carry the legs. 109 names so that `floor(0.2 N) = 23` for N = 115..119 (every reading, every date).

| group | ids | design |
|---|---|---|
| BOUNDARY | `BND_R10` (20.00 -> 200.00, ratio exactly 10), `BND_R999` (20.00 -> 199.80, 9.99), `BND_M10` (200.00 -> 20.00, exactly 1/10), `BND_M1001` (200.00 -> 20.02, 0.1001), `BND_FT10` (20.01 -> 200.10, exactly 10, float64 gives 9.999999999999998), `BND_FTM10` (201.70 -> 20.17, exactly 1/10, float64 gives 0.10000000000000002); all on 2023-09-13, inside every window | `R10`, `M10`, `FT10`, `FTM10` excluded; `R999`, `M1001` kept (momentum +899/100 and -8999/10000; low-vol vol 899/100 and 8999/10000, exact) |
| SPLIT | `SPL_10` (accepted 10-for-1 on 2023-07-12, step 100.00 -> 10.00 on that date: explained, kept; momentum -9/10), `SPL_2X` (accepted 2-for-1 on the same date, same 1/10 step: expected step 1/2, not explained: excluded), `SPL_UP` (accepted 10-for-1, step 10.00 -> 100.00 upward: excluded) | events in `00_inputs.yaml` `split_events_accepted`, injected (runner U-R2); see R6f |
| TIMING | `TIM_LEAVE` (jump 2023-02-14), `TIM_E0228` (2023-02-28), `TIM_E0301` (2023-03-01), `TIM_E0329` (2023-03-29), `TIM_D1END` (2024-01-31 = D1 itself), `TIM_AFTER` (2024-02-01, first session after D1); flat 20.00 -> 200.00, ratio exactly 10 | window edges, leaving the window, jump not yet seen |
| GAP | `GAP_J`: 20.00 to 2023-09-11; 2023-09-12 zero-OHLC row (volume 0); 2023-09-13 no row; 2023-09-14 250.00 | ratio 25/2 across two missing sessions: excluded under U, kept under Ad |
| HOLDING | `HLD_WIN` (STEP 111 / +5, x10 on 2024-02-13), `HLD_MID` (STEP 153 / +3, x1/10 on 2024-02-14), `HLD_LOS` (STEP 111 / -5, x1/10 on 2024-04-09) | D1: winner / short-leg name, middle name; D3: loser / short-leg name |
| ATTRIBUTION | `ATT_P5` (0.40 -> 4.00 on 2023-06-14, volume 400,000), `ATT_P5DV` (same, volume 100,000), `ATT_LTD` (first row 2023-06-01, 20.00 -> 200.00 on 2023-09-13) | $5 screen and discontinuity; $5 and dollar volume and discontinuity; history failure and discontinuity |

Probe world (`probes_bars.csv`, function level only): `PRB_SPL_E1` (accepted 10-for-1 effective 2023-07-12, step on 2023-07-11), `PRB_SPL_BAND` (step 100.05 -> 10.00, deviation exactly 0.05 = 0.005 x 10), `PRB_SPL_TOL` (100.00 -> 9.99, deviation 0.10), `PRB_GRAD` (three sessions of x2.2), `PRB_EDGEGAP` (2023-02-28 zero-OHLC, 20.00 on 02-27, 200.00 on 03-01).

### 2.4 Headline states (momentum / low-vol; `.` eligible, `x` excluded by D79 (a), `W` WP8, `hx` history and discontinuity)

| name | D1 | D2 | D3 | D4 |
|---|---|---|---|---|
| `BND_R10`, `BND_M10`, `BND_FT10`, `BND_FTM10`, `SPL_2X`, `SPL_UP`, `GAP_J`, `TIM_D1END` | x/x | x/x | x/x | x/x |
| `BND_R999`, `BND_M1001`, `SPL_10` | ./. | ./. | ./. | ./. |
| `TIM_LEAVE`, `TIM_E0228` | x/x | ./. | ./. | ./. |
| `TIM_E0301` | x/x | x/x | ./. | ./. |
| `TIM_E0329` | x/x | x/x | ./x | ./. |
| `TIM_AFTER`, `HLD_WIN`, `HLD_MID` | ./. | x/x | x/x | x/x |
| `HLD_LOS` | ./. | ./. | ./. | W/W (3.10 < $5) |
| `ATT_P5`, `ATT_P5DV` | W/W | W/W | W/W | W/W |
| `ATT_LTD` | hx/hx | hx/hx | hx/hx | hx/hx |

Reading-dependent differences in the main world (everything else is identical): `MW` = A keeps `TIM_D1END` in momentum at D1 and keeps `TIM_AFTER`, `HLD_WIN`, `HLD_MID` in momentum at D2 (a jump in the skipped month); `GP` = Ad keeps `GAP_J` at every date (it joins the long leg of low-vol with variance 0 and the winner leg of momentum with signal `250.00/20.00 - 1 = 23/2`; under `A_U` `HLD_WIN` also enters the D2 momentum winner leg).

## 3. Expected headline results (decimals are display; exact values are in the YAML)

| date | U | WP8 failures | post-screen N | momentum N / k | low-vol N / k | N under `A_U` / `B_Ad` / `A_Ad` (momentum, low-vol) |
|---|---|---|---|---|---|---|
| D1 2024-01-31 | 131 | 2 (`ATT_P5`, `ATT_P5DV`) | 129 | 116 / 23 | 116 / 23 | 117,116 / 117,117 / 118,117 |
| D2 2024-02-29 | 131 | 2 | 129 | 115 / 23 | 115 / 23 | 118,115 / 116,116 / 119,116 |
| D3 2024-03-28 | 131 | 2 | 129 | 117 / 23 | 116 / 23 | 117,116 / 118,117 / 118,117 |
| D4 2024-04-30 | 131 | 3 (`+HLD_LOS`) | 128 | 116 / 23 | 116 / 23 | 116,116 / 117,117 / 117,117 |

All rebalances are available (N >= 100, k = floor(0.2 N) = 23 >= 20) under every reading. `fraction_excluded = (U - N)/U` per factor (D54), e.g. D1 momentum 15/131.

Academic holding returns (`ACADEMIC_CLOSE_TO_CLOSE_GROSS`, headline legs; economic spread = `R_high - R_low`, funded = half; six decimals):

| month | factor | R_high | R_low | spread | funded | month flag | flagged leg names |
|---|---|---|---|---|---|---|---|
| 2024-02 (D1) | momentum | 0.424795 | -0.058925 | 0.483720 | 0.241860 | `price_discontinuity_in_holding` | `HLD_WIN` (winner, x10 on 2024-02-13, `r = 817/88`) |
| 2024-02 (D1) | low-vol | 0.390607 | 0.348433 | 0.042174 | 0.021087 | `price_discontinuity_in_holding` | `TIM_AFTER` (long, x10 on 2024-02-01, `r = 9`), `HLD_WIN` (short) |
| 2024-03 (D2) | momentum | 0.021476 | -0.063341 | 0.084817 | 0.042409 | none | |
| 2024-03 (D2) | low-vol | -0.000326 | -0.061451 | 0.061125 | 0.030563 | none | |
| 2024-04 (D3) | momentum | 0.021000 | -0.102243 | 0.123243 | 0.061621 | `price_discontinuity_in_holding` | `HLD_LOS` (loser, x1/10 on 2024-04-09, `r = -329/360`) |
| 2024-04 (D3) | low-vol | 0.000038 | -0.100267 | 0.100304 | 0.050152 | `price_discontinuity_in_holding` | `HLD_LOS` (short) |
| 2024-05 (D4) | momentum | 0.020544 | -0.069769 | 0.090313 | 0.045156 | none | |
| 2024-05 (D4) | low-vol | 0.000393 | -0.067793 | 0.068186 | 0.034093 | none | |

`HLD_MID` has a x1/10 jump on 2024-02-14 inside the D1 holding month but is a MIDDLE name in both factors (momentum position 34, low-vol 44): not held, not flagged. `TIM_AFTER` is a momentum middle name at D1 (signal 0): not flagged in momentum, flagged in low-vol where it is the first-ranked long name (vol 0). The flagged-case list of file 04 has 5 holding flags and 103 formation exclusions (headline).

## 4. Result record fields

- `01` case: `id`, `group`, `jump_pairs` [`prev_session`, `session`, `adjacent_sessions`, `prev_close`, `close`, `ratio`, `ge_10`, `le_one_tenth`, `flagged_raw`, `explained_by_accepted_split`, `float64_ratio`, `float64_ge_10`, `float64_le_0_1`, `float64_agrees_with_exact`, `split_explanation`, `derivation`], `flagged_pairs_full_series_usable_consecutive` / `_adjacent_only` (`raw_count`, `unexplained`).
- `02` month: `wp8` (`universe_ids`, `pre_exclusions {id: {primary_reason, failing_reasons}}`, `post_screen_N`), `counts_by_reading {combo: {momentum|lowvol: {eligible_N, k, available, fraction_excluded}}}`, `non_core_names` [`states_by_reading`, `momentum`/`lowvol` {`state`, `window`, `raw_flagged_pairs` [`in_window`, `counted_under_gp`, `explained`, `decisive`], `tests_failed`, `derivation`}], `signal_stage_tally_headline`.
- `03` ranking row: momentum `{pos, id, signal, leg (winner|middle|loser), tr_identity_product_equals_endpoint_ratio, derivation}` (position = `1 + #(larger signal) + #(equal signal with smaller id)`, D33); low-vol `{pos, id, annualised_variance, vol, signal_is_negative_vol, n_valid, n_invalid, longest_gap, leg (long|middle|short), derivation}` (position by ascending exact annualised variance, ties by id, D61 P-L11). `legs {positive_leg, negative_leg}` in position order; `weights` economic `+-1/k` (gross 2), funded `+-1/(2k)` (gross 1); `alternate_readings {combo: {eligible_N, leg_size, available, positive_leg, negative_leg, names_entering_legs, names_leaving_legs}}`.
- `04` factor block: `positive_leg` / `negative_leg` [`id`, `start_close`, `end_close`, `holding_return`, `flagged`, `flagged_pairs`, `derivation`], `R_high`, `R_low`, `economic_factor_spread`, `funded_research_portfolio`, `month_flag`, `flagged_names`, `non_leg_names_with_unexplained_holding_pair`, `flagged_by_reading`; `flagged_case_list {holding_flags, formation_exclusions, counts}`.
- `05` case: `per_date` [`wp8 {failing_reasons, primary_reason, ...}`, per factor `discontinuity_in_window_MW_A|B`, `failing_reasons_by_stage_reading {S1..., S2_...MW_B, S2_...MW_A}`, `primary_reason_every_reading`, or for a name that reaches the signal stage `tests_failed`, `data_level_reason_of_history_failure`, `primary_by_ordering_reading {history_test_first, discontinuity_first}`].
- `07` probe: `outcome_by_reading` (explanation probes: keys `EXD_{X|W}_BAND_{d1|d1s|d2}`), `month_end_levels_reading_outcome` (GRAD), `by_date` (EDGEGAP).

## 5. Assertions the runner test must perform

1. Every value in files 01-05 and 07 on the exact fraction (or exact square); strings, integers, booleans and null exactly; ids in the stated order. A test picks ONE reading explicitly (one of the four combinations for the main world; one outcome column for the probes) and asserts the corresponding values; it must also assert the reading-independent values of the other files.
2. **The rule** (R1): flagged iff `c >= 10 c_prev` or `10 c <= c_prev` in exact arithmetic: exactly 10 and exactly 1/10 are excluded, 9.99 and 0.1001 kept; `BND_FT10` / `BND_FTM10` fail a float64 quotient (`float64_agrees_with_exact: false`).
3. **Explained pairs** are not excluded: `SPL_10` kept; `SPL_2X` (1/10 step, 2-for-1 accepted) and `SPL_UP` (upward step, 10-for-1 accepted) excluded.
4. **Timing**: `TIM_AFTER` / `HLD_WIN` / `HLD_MID` eligible at D1 and excluded at D2 (momentum window B, low-vol always); `TIM_LEAVE` and `TIM_E0228` eligible again at D2; `TIM_E0301` at D3; `TIM_E0329` at D3 momentum, at D4 low-vol; a jump on the decision session is read. (Eligible again means: eligible in the factor named, at the date named, not in the other.)
5. **Prefix-versus-full** (file 06): for each `d`, the formation outputs (gate, states, rankings, legs) are identical on the bars truncated at `d`, with every later bar replaced by an extreme value, and under three input orders; the verifier executes this with a read guard that raises on any read after `d`.
6. **Holding months**: leg names keep their computed return; the month is flagged when a leg name has an unexplained pair in `(d, month-end]`; a middle name never flags; unexplained flagged pairs of non-held names are listed and ignored.
7. **P-W4**: `price_below_min` is the primary reason of a name failing the $5 screen with a discontinuity; the listing is reading-dependent (file 05).
8. Determinism: two runs give byte-identical outputs; no clock, no randomness.

## 6. Worked examples (calculator values; `verify_oracle.py` asserts each)

- `BND_R10`: `200.00/20.00 = 20000/2000 = 10`; `20000 >= 10 x 2000 = 20000` true (equality counts): excluded. `BND_R999`: `19980/2000 = 999/100 = 9.99 < 10` and `10 x 19980 = 199800 > 2000`: kept. `BND_M10`: `2000/20000 = 1/10`, `10 x 2000 = 20000 <= 20000` true: excluded. `BND_M1001`: `2002/20000 = 1001/10000 = 0.1001 > 0.1`: kept.
- `BND_FT10`: `20010/2001 = 10` exactly (`20010 = 10 x 2001`); `200.10/20.01` in float64 is `9.999999999999998`: a `>= 10.0` comparison would keep the name.
- `BND_R999` momentum at any date: month-end closes 20.00 (before 2023-09-13) and 199.80 after: signal = `199.80/20.00 - 1 = 8.99 = 899/100`. Low-vol: 252 slots, one non-zero return `r = 899/100`: `S1 = r`, `S2 = r^2`, `SSD = r^2 (1 - 1/252)`, variance `= SSD/251 = r^2/252`, annualised variance `= 252 x variance = r^2 = 808201/10000`, vol `= 899/100`.
- `SPL_10`: `10.00/100.00 = 1/10`, flagged raw; accepted 10-for-1 on 2023-07-12 equals the step date; `|c F - c_prev| = |1000 x 10 - 10000| = 0 <= 0.005 x 10 dollars = 5 cents`: explained, kept; momentum `10.00/100.00 - 1 = -9/10`. `SPL_2X`: `|1000 x 2 - 10000| = 8000` cents `> 0.5 x 2 = 1` cent: not explained.
- `C001` = STEP(117, -5): D1 signal `(117 - 5 x 12)/(117 - 5 x 1) - 1 = 57/112 - 1 = -55/112`; D2 `-55/107`.
- `HLD_WIN` D1: close on 2024-01-31 = `100 x (111 + 5 x 13)` cents = 176.00; the month-end close of 2024-02-29 = `10 x 100 x (111 + 5 x 14)` = 1810.00: `r = 1810/176 - 1 = 817/88` (kept, flagged: the pair 2024-02-12 -> 2024-02-13 has ratio 10). `HLD_LOS` D3: 36.00 on 2024-03-28; 2024-04-30 close `0.1 x 100 x (111 - 5 x 16)` = 3.10: `r = 31/360 - 1 = -329/360`.
- `ATT_P5` at D1: raw close `4.00 x 1`, band `0.005`, `[3.995, 4.005]`: `fail`; dollar volume `4.00 x 400,000 = 1,600,000` and `1,600,004`, median `1,600,002 >= 1,000,000`: passes; failing reasons `[price_below_min]`, primary `price_below_min`; the jump 2023-06-14 (0.40 -> 4.00, ratio exactly 10) is inside every window. `ATT_P5DV`: volume 100,000, median 400,002: `[price_below_min, dollar_volume_below_min]`.
- `TIM_E0329` at D3: the pair 2023-03-28 -> 2023-03-29 is inside the low-vol window (anchor 2023-03-28) and outside the momentum window (starts 2023-03-31).
- `GAP_J`: usable closes 20.00 (2023-09-11) and 250.00 (2023-09-14), two missing sessions between: `25000 >= 10 x 2000` flagged under U; no pair of adjacent sessions is flagged under Ad. Low-vol: the slots of 09-12, 09-13 and 09-14 are invalid (P-L3): `n = 249`, gap 3: the history tests pass at either reading.

## 7. Independence and how the files were verified

The generator and `verify_oracle.py` are two separate implementations written by the fixture author (no `src/` read, no project import). The oracle re-derives with its own code: the calendar from rules; every bar from the family formulas; the pair rule in integer cents; the explanation test; WP8 (raw close band, 60-session all-usable coverage, median of 60); the signal-stage tests; momentum signals and the TR identity; exact variances by the sum of squared deviations; ranking by the counting formula; legs; holding returns; the flagged-case list; the probes; the prefix, perturbation and permutation runs under a read guard; and independent literals (hand arithmetic of section 6). Mutation check (bar value, a boolean test flag, a holding return, the expected table, a leg label, a probe outcome, a derivation key, a position): detected in every case.

## 8. Not covered

Reverse and fractional splits (E2), undated post-export factors, terminal events and stale marks together with a jump, dividends, the NEXT_OPEN_EXECUTION account path, unavailable rebalances (N is 115..119 everywhere), special market closures, a security whose first row is the jump, the full prefix test through production code (the verifier runs the oracle's own pipeline under the guard).

## 9. UNRESOLVED / spec ambiguities

See `specs/d79_conventions.md` (U-D79-1..U-D79-9): the momentum window (A / B / C), pairs across missing sessions, window membership at an edge with a missing close, the explanation test (date, amount, direction, D42 tension), the attribution stage and precedence of the new code, daily bars versus month-end levels, holding-month details including the account path, the content of the flagged-case list, the calibration_spec v2 entry. No agent may decide them.
