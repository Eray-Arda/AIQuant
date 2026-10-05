# RUNNER hand-fixture schema (`schema_version: 1`; frozen `specs/calibration_spec.yaml` v1, D66)

Purpose: end-to-end hand fixtures for the real-data factor runner: for every month-end decision date it builds the WP8 universe and screens, the typed WP8 gate, month-end total-return levels, daily close observations with zero-volume stale flags, the momentum and low-volatility formations, and the ACADEMIC gross holding-month returns of the economic spread and the funded portfolio. The runner publishes per-month counts and signal distribution summaries BEFORE any performance figure ([G p.10]); files 01 (counts) and 05 (returns) are ordered that way.
Source of truth: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` pages 7, 8, 9, 10, 12, 27; decisions D31-D33, D37, D38, D41, D45, D47, D48, D53-D56, D58-D59, D61, D63-D65, D68, D70, D75 (`docs/decision_log.md`); `specs/wp8_conventions.md`, `specs/wp9_conventions.md`, `specs/wp10_conventions.md`, `specs/wp8_design.md` section 4.3 and 11, `specs/wp4_design.md` 3.3 and 4.8; `specs/calibration_spec.yaml` (every parameter used is a frozen entry of that file: `max_gap_sessions` 5, 240 valid of 252, 100 names and 20 per leg, `floor(0.2 N)`, recovery fractions 1.0 / 0.7 / 0.0, `price_minimum_usd` 5, band 0.005, `dollar_volume_minimum_usd` 1,000,000, 60 usable sessions).
All 123 securities are fictional (`K001`.., `FL01`, `SPL1`, ...), all prices are synthetic, all dates are real NYSE sessions (2023-01-30 .. 2024-05-31, 337 sessions). No vendor data, no `src/`.

Files here (SHA-256 of every file except the manifest itself is in `MANIFEST.sha256`):

| file | content |
|---|---|
| `SCHEMA.md` | this file, including the UNRESOLVED list (section 10) |
| `bars.csv` | the input: 39,939 daily bars of the 123 securities (section 2) |
| `00_inputs.yaml` | calendar, decision dates, frozen parameters used, per-security family parameters and event lists (the formulas that generate `bars.csv`), declared split events |
| `01_counts_and_distributions.yaml` | per month: U, base exclusions, post-screen N, per-factor eligible N, `fraction_excluded`, exclusion breakdowns, signal distribution summaries (count, min, max, median), stale-mark and terminal counts |
| `02_wp8_gate.yaml` | per month: the typed gate (`universe_ids`, `pre_exclusions`) and one record per security (base condition, rebuilt raw close and band, price status, 60-session dollar-volume coverage and median, failing reasons, primary reason) |
| `03_momentum.yaml` | per month: every eligible signal (exact), positions, legs, weights, ties, exclusions with reason code and detail, the rebalance status |
| `04_lowvol.yaml` | per month: every eligible exact variance, vol (exact square and 25-digit decimal), positions, legs, weights, ties, exclusions with reason code and sorted details, gap runs |
| `05_academic_returns.yaml` | the eight academic series entries (four months x two factors): leg members with returns and derivations, `R_high`, `R_low`, economic spread, funded return, stale marks, the three terminal scenarios (no headline), or MISSING |
| `06_prefix_vs_full.yaml` | the prefix-versus-full assertion, the decision dates, and the one documented exception |
| `verify_oracle.py` | INDEPENDENT re-derivation (stdlib + PyYAML + fractions + decimal; imports no project code and nothing from the generator): `python3 tests/fixtures/hand/runner/verify_oracle.py` (about 13 s, exit code 0 = all agree) |
| `build_fixture.py` | the generator that wrote `bars.csv` and files 00-06 with exact `Fraction` arithmetic. It is a SEPARATE implementation from `verify_oracle.py`; the two agree on every number (about 199,000 checks). Kept for re-derivation, not a test dependency |

Run `sha256sum -c MANIFEST.sha256` inside this directory. Fixtures are generated once and never edited by hand to make a test pass; a suspected defect goes to `quant-fixture-author` for a documented re-derivation (a note in `docs/decision_log.md`).

## 1. Encoding rules

- UTF-8 YAML, safe subset. Dates are quoted strings `"YYYY-MM-DD"`, calendar months `YYYY-MM`. Never let a loader build date objects.
- **Numbers.** Every computed value that is not a count is `{fraction, decimal, decimal_is_exact}`: `fraction` is the EXACT reduced fraction (`"33/130"`, integers as `"8"`); load with `Fraction(text)` and compare on it. `decimal` is a display string, exact when `decimal_is_exact`, otherwise rounded to 15 significant digits. A square root of a non-square rational (low-vol `vol`, `signal_negative_vol`) is `{exact_square, decimal, decimal_is_exact: false, decimal_significant_digits: 25}` (+ `sign: negative` for the signal); a perfect square is given in the rational form. A Float64 comparison uses 1e-10 absolute ([G p.12]) but every decision (eligibility, ranking, leg membership, the 1,000,000 threshold, `band low >= 5`) is on the exact path (D53).
- **Derivations.** Every record carrying a number also carries (itself or in an enclosing record) a `derivation:` string with the arithmetic step by step; `verify_oracle.py` asserts that every number sits under a derivation.
- **Missing** is `null` plus a reason code from the [G p.7] set `pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown`; never 0. An excluded name carries NO signal / vol; a MISSING academic month carries NO number.
- Inputs in `bars.csv`: `close` is a decimal STRING with two decimals (the split-adjusted close; Open = High = Low = Close for a usable row); `volume` an integer on the adjusted basis; `dividend` a decimal string on the ex-date session, empty = no event. A session with NO row simply has no line. A zero-OHLC row has `close` 0.00 (Open = High = Low = Close = 0) and the stated volume: a MISSING quote, never a price (reason `no_trade` when its volume is 0, `unknown` with detail `zero_ohlc_with_positive_volume` otherwise). A USABLE row with `volume` 0 is a stale bar (D64).
- Reason vocabulary used exactly: base `security_type_etf`, `no_quote_on_formation_session` (data-level `pre_listing`, `terminated`, `no_trade`, `unknown`); screens `price_below_min`, `price_band_straddles_5usd`, `price_split_date_uncertain`, `dollar_volume_window_incomplete`, `dollar_volume_below_min`; momentum detail `MISSING_RETURN_IN_WINDOW`; low-vol details `BELOW_MIN_VALID_OBSERVATIONS`, `MAX_GAP_EXCEEDED`; unavailable rebalance `status: unavailable`, `reason_code: unknown`, sorted details `BELOW_MIN_LEG_NAMES`, `BELOW_MIN_TOTAL_NAMES`; path label `ACADEMIC_CLOSE_TO_CLOSE_GROSS`; portfolio labels `ECONOMIC_FACTOR_SPREAD`, `FUNDED_RESEARCH_PORTFOLIO`.
- List order is significant where stated (`signals` in position order when the rebalance is available, `sessions`, `winners`/`losers` in position order; `universe_ids` and `records` ascending id). Key order inside mappings is not significant.

## 2. The synthetic world

### 2.1 Calendar and decision dates

NYSE full-day closures 2023-2024 are regenerated from rules in the verifier (nth weekday, Easter by the Gregorian algorithm, Saturday to Friday and Sunday to Monday observance) and asserted equal to the published lists (also in `00_inputs.yaml`). Early-close sessions (2023-07-03, 2023-11-24) are ordinary sessions. Session index `j`: `j = 0` is 2023-01-30; `j = 336` is 2024-05-31. Month index `k`: 1 = 2023-01 ... 17 = 2024-05; the month-end of month `k` is its last session (2023-01 has only the sessions 01-30 and 01-31 in the file).

| id | decision date `d` (month-end) | `j` | holding month | holding month-end | 60-session DV window starts | low-vol anchor / first return session | momentum required month-ends (12) / returns (11) | skipped month |
|---|---|---|---|---|---|---|---|---|
| D1 | 2024-01-31 | 252 | 2024-02 | 2024-02-29 | 2023-11-03 | 2023-01-30 / 2023-01-31 | 2023-01..2023-12 / 2023-02..2023-12 | 2024-01 |
| D2 | 2024-02-29 | 272 | 2024-03 | 2024-03-28 | 2023-12-04 | 2023-02-28 / 2023-03-01 | 2023-02..2024-01 / 2023-03..2024-01 | 2024-02 |
| D3 | 2024-03-28 (Good Friday 03-29 closed) | 292 | 2024-04 | 2024-04-30 | 2024-01-03 | 2023-03-28 / 2023-03-29 | 2023-03..2024-02 / 2023-04..2024-02 | 2024-03 |
| D4 | 2024-04-30 | 314 | 2024-05 | 2024-05-31 | 2024-02-05 | 2023-04-28 / 2023-05-01 | 2023-04..2024-03 / 2023-05..2024-03 | 2024-04 |

### 2.2 Families (every close, volume and dividend is derivable from these formulas; `verify_oracle.py` regenerates `bars.csv` from them and requires equality)

- **OSC** (`c`, `P0`, `s`): for session `j` in month `k`: `x_k = P0 + s*k` (integer dollars), `b_j = (me(k) - j) mod 2` where `me(k)` is the session index of the last session of month `k` (so `b = 0` on the month-end), `close_cents(j) = c * x_k * (100 + b_j)`. The close alternates `c*x_k` dollars and `1.01*c*x_k` dollars counting backwards from the month-end; **the month-end close is exactly `c * x_k` dollars**. Within-month daily returns are only `+1/100` and `-1/101`; a month-boundary return is `x_(k+1) (100 + b_first) / (100 x_k) - 1`. Momentum of a no-dividend OSC name at formation month `f` is exactly `(P0 + s(f-1))/(P0 + s(f-12)) - 1`, independent of `c` (the verifier asserts this for every plain OSC name).
- **FLAT** (`close`): constant close. All returns are genuine zeros: vol exactly 0, momentum exactly 0.
- **Volume** `alt`: `volume(j) = even_j` if `j` is even else `odd_j`. Consecutive rows differ, so no window of 60 rows has a common divisor above 1 (a false split signature is impossible for these names; checked). The `split` volume kind is the only one with a divisibility pattern (section 2.4).
- Events: `stale_sessions` (close := previous close, volume := 0), `zero_ohlc_rows` (close 0.00 with the stated volume), `absent_rows` (no line), `dividends` (cents on the ex-date), `first_row` / `last_row` (no line before / after).

### 2.3 Security groups and their intended roles (status at D1 | D2 | D3 | D4; `out` = outside U, `W:` = fails a WP8 screen (primary reason), `M/L` = in the momentum and low-vol sets, `m-`/`l-` = excluded from that factor with the reason code)

| group | ids | role |
|---|---|---|
| CORE | `K001`..`K070` | plain OSC names, `s` in {-5..-1, 1..5}, `P0` 111..153 with gcd(P0, |s|) = 1; all eligible everywhere |
| FINANCIAL_FLAG | `BANK`, `INSU` | declared bank / insurer: stay in U, N and every price screen, flagged accounting recipes excluded; counted separately |
| BASE_TYPE_ETF | `ETF1` | declared `etf`: `out(security_type_etf)` at every date (outside U, not in `fraction_excluded`, D59) |
| FLAT_ZERO_VOL | `FL01` (50.00), `FL02` (80.00) | exact vol 0 and signal 0; with `PX501`, `VOLB`, `VOLC` they occupy low-vol positions 1..5 (exact zero tie, ids ascending) |
| TIE_CLONES_QT | `QT01`..`QT04` (scale c = 1..4 of OSC(151, 1)) | identical returns, exact tie in both factors; at D1 positions 19..22 of the low-vol ranking (k = 20): `QT01`, `QT02` long, `QT03`, `QT04` out |
| TIE_CLONES_QU | `QU01`..`QU03` (OSC(116, 3)) | exact tie; at D1 momentum positions 20..22: `QU01` winner, `QU02`, `QU03` out |
| DIVIDEND | `DV01` (1.00 quarterly), `DV02` (2.50 on 2023-05-11, 2023-11-09, 2024-02-08), `DV03` (0.50 monthly) | P1 monthly TR with dividends; daily total return on the ex-date; `DV02` pays inside the D1 holding month and is a D1 momentum loser |
| LV_BOUNDARY | `B240`, `B239`, `G005`, `G006`, `B2XX` | stale-bar validity: `B240` six isolated stale sessions = 12 invalid slots, exactly 240 valid, gap 2: eligible; `B239` = `B240` plus a stale first bar 2023-01-30: 239 at D1 (excluded `BELOW_MIN_VALID_OBSERVATIONS`, reason `no_trade`), 240 from D2 (eligible); `G005` four consecutive stale sessions = 5 invalid slots, gap 5: eligible (equality allowed); `G006` five consecutive = gap 6: `MAX_GAP_EXCEEDED`; `B2XX` twelve consecutive = 239 valid and gap 13: both details |
| LV_GAP_FROM_D3 | `X301`, `X302` | five consecutive stale sessions 2024-03-05..11 (gap 6): inside the D3 and D4 windows only; these are what make low-vol N = 99 at D3 |
| WP8_DV_BOUNDARY | `VOLA`, `VOLB`, `VOLC` (close 10.00) | median 999,995 (x30 999,990, x31 1,000,000): fails; median exactly 1,000,000 (x30 999,990, x31 1,000,010): passes; median 1,000,005: passes |
| WP8_PRICE | `PX499`, `PX500`, `PX501` | raw 4.99 fails (`price_below_min`); 5.00 straddles (`price_band_straddles_5usd`, excluded D58); 5.01 passes (band low 5.005) |
| WP8_SPLIT | `SPL1`, `SPL2` | section 2.4 |
| WP8_MULTI_FAIL | `MF01`, `MF02` | `MF01`: `price_below_min` and `dollar_volume_below_min`; `MF02`: `price_below_min` and `dollar_volume_window_incomplete` (primary = price in both; all failures listed in the P-W4 order) |
| WP8_DV_WINDOW | `INC1` (zero-OHLC row 2023-12-12, volume 0), `INC2` (no row 2023-12-13) | `dollar_volume_window_incomplete` at D1 and D2 (59 usable, missing reason `no_trade` / `unknown` with detail `row_absent_interior`), eligible from D3 when the missing session leaves the window |
| HOLDING_EVENT | `HLT1`, `HLT2`, `HLT3` (halts), `TRM1`, `TRM2` (terminations) | section 2.5 |
| BASE_NO_QUOTE | `HLTD` | zero-OHLC (volume 0) exactly on D1: `out(no_quote_on_formation_session, no_trade)`; its missing month-end k = 13 then excludes it from momentum at D4 (`no_trade`) |
| MOM_MISSING_MONTH | `MM01`..`MM04` | missing required month-ends: `MM01` k = 1 zero-OHLC volume 0 (`no_trade`, eligible from D2), `MM02` k = 2 absent row (`unknown`, eligible from D3), `MM03` k = 3 zero-OHLC volume 5,000 (`unknown`, eligible from D4), `MM04` k = 4 (`no_trade`) and k = 9 (`unknown`): the EARLIEST missing month gives the reason (P6), excluded at every date. All four stay low-vol eligible (a missing close invalidates only two slots) |
| LATE_LISTED | `PLS1`..`PLS3` (first row 2023-10-02), `LTE1` (2024-01-02), `LTA1`, `LTA2` (2024-02-01, after D1), `E401`..`E403` (2023-04-27) | no back-fill: `LTA1/2` are outside U at D1 (`pre_listing`), incomplete at D2 and D3, never ranked; `PLS` pass WP8 but have no momentum history (`pre_listing`) and a leading low-vol gap (both details); `E40x` enter momentum and low-vol only at D4 |

Per-date status of the special names (generated from the fixture; `W:` codes abbreviated `p_` = `price_`, `dv_` = `dollar_volume_`):

| id | D1 | D2 | D3 | D4 |
|---|---|---|---|---|
| `SPL1` | M/L | W:price_below_min | W:price_below_min | W:price_below_min |
| `SPL2` | W:price_split_date_uncertain | M/L | M/L | M/L |
| `INC1`, `INC2` | W:dv_window_incomplete | W:dv_window_incomplete | M/L | M/L |
| `HLT1` | M/L | out(no_quote/no_trade) | W:dv_window_incomplete | W:dv_window_incomplete |
| `HLT2` | M/L | M/L | M/L | out(no_quote/no_trade) |
| `HLT3` | M/L | M/L | out(no_quote/no_trade) | W:dv_window_incomplete |
| `TRM1` | M/L | out(no_quote/terminated) | out(no_quote/terminated) | out(no_quote/terminated) |
| `TRM2` | M/L | M/L | M/L | M/L |
| `HLTD` | out(no_quote/no_trade) | W:dv_window_incomplete | W:dv_window_incomplete | m-no_trade / L |
| `B239` | M / l-no_trade | M/L | M/L | M/L |
| `X301`, `X302` | M/L | M/L | M / l-no_trade | M / l-no_trade |
| `MM01` | m-no_trade / L | M/L | M/L | M/L |
| `MM02` | m-unknown / L | m-unknown / L | M/L | M/L |
| `MM03` | m-unknown / L | m-unknown / L | m-unknown / L | M/L |
| `LTE1` | W:dv_window_incomplete | W:dv_window_incomplete | m-pre_listing / l-pre_listing | m-pre_listing / l-pre_listing |
| `LTA1`, `LTA2` | out(no_quote/pre_listing) | W:dv_window_incomplete | W:dv_window_incomplete | m-pre_listing / l-pre_listing |
| `E401`..`E403` | m-pre_listing / l-pre_listing | same | same | M/L |

### 2.4 Splits (D41, D45, D65, D70)

Declared events (also in `00_inputs.yaml` `split_events_expected`), both 2-for-1, accepted, `forward_split`: `SPL1` effective 2024-02-22 (15 sessions after D1), `SPL2` effective 2024-02-05 (3 sessions after D1). The adjusted pre-split volumes are 2 x odd (gcd 2), the first post-split row and every later row has an odd volume (gcd 1), the adjusted close has no step, at least 60 post-split rows exist (70 and 81): a documented-detector-compatible signature (D41/D42: a divisible run of at least 60 rows, a post window of at least 60 rows, no N-fold close step; `ceil(ln(1/0.001)/ln 2)` = 10 date-uncertainty rows, so `uncertain_from_date` is 2024-02-07 for `SPL1` and 2024-01-22 for `SPL2`). Raw close = adjusted close x cumulative factor of accepted splits whose effective date is STRICTLY after `d`; band 0.005 x factor.

- `SPL1` at D1: close 4.00, F = 2, raw 8.00, band 0.01, [7.99, 8.01]: pass, eligible (the adjusted level alone would fail: [G p.8]). At D2 the split is behind: F = 1, raw 4.00, band 0.005, [3.995, 4.005]: `price_below_min`.
- `SPL2` at D1: close 6.00, F = 2, raw 12.00 but `d` lies inside the 10-row uncertainty window: `price_split_date_uncertain` (D65 U8, D70: replaces pass/fail/straddles at the price stage). From D2 it is eligible (raw 6.00).

### 2.5 Holding-month events (D55, D68)

| name | data | D1 (holding 2024-02) | D2 (2024-03) | D3 (2024-04) | D4 (2024-05) |
|---|---|---|---|---|---|
| `HLT1` | OSC(106, 5); zero-OHLC volume 0 on 2024-02-27, 02-28, 02-29, 03-01; resumes 2024-03-04; dividend 0.50 ex 2024-02-15 | momentum winner (position 1) and low-vol short leg: STALE MARK (month-end close missing, `no_trade`, later quote exists): last valid close 2024-02-26 = 177.76, dividends before 0.50, start close 171.00, `r = 7.26/171 = 121/2850` | outside U | not ranked | not ranked |
| `TRM1` | OSC(107, -5); last row 2024-02-16 | momentum loser (position 100, signal -55/102) and low-vol short leg: TERMINAL EVENT (no later quote): last valid close 37.00, start 42.00, `r(rho)` = -5/42, -23/60, -1 for rho = 1.0, 0.7, 0.0 | outside U (`terminated`) | outside U | outside U |
| `HLT3` | OSC(160, 1); zero-OHLC volume 0 on 2024-03-27, 03-28, 04-01 | | low-vol long leg: STALE MARK (month-end 2024-03-28 missing) | outside U | not ranked |
| `HLT2` | OSC(107, 5); zero-OHLC volume 0 on 2024-04-26, 04-29, 04-30, 05-01 | | | momentum winner (position 1): STALE MARK (month-end 2024-04-30 missing) | outside U |
| `TRM2` | OSC(108, -5); last row 2024-05-17 | | | | momentum loser (position 104) and low-vol short leg: TERMINAL EVENT |

## 3. Expected headline results (decimals are display; the exact values are in the YAML)

| date | U | post-screen N | momentum N / k / rebalance | low-vol N / k / rebalance |
|---|---|---|---|---|
| D1 2024-01-31 | 119 | 110 | 100 / 20 / available | 101 / 20 / available |
| D2 2024-02-29 | 120 | 108 | 99 / 19 / UNAVAILABLE (`BELOW_MIN_LEG_NAMES`, `BELOW_MIN_TOTAL_NAMES`) | 100 / 20 / available |
| D3 2024-03-28 | 120 | 110 | 101 / 20 / available | 99 / 19 / UNAVAILABLE (same details) |
| D4 2024-04-30 | 120 | 112 | 104 / 20 / available (`floor(20.8)` = 20; round or ceil would give 21) | 102 / 20 / available |

Counts: U = 123 securities minus the base exclusions (D1: `ETF1`, `HLTD`, `LTA1`, `LTA2` = 4; D2: `ETF1`, `HLT1`, `TRM1`; D3: `ETF1`, `HLT3`, `TRM1`; D4: `ETF1`, `HLT2`, `TRM1`). `fraction_excluded = (U - N)/U` per factor (D54), e.g. D1 momentum 19/119, low-vol 18/119; D2 momentum 7/40 (= 21/120), low-vol 1/6 (= 20/120); the WP8-level fraction is also published (D1 9/119). Breakdowns sum to `U - N` (screen failures by primary reason + signal exclusions by P6 code).

Academic series (`ACADEMIC_CLOSE_TO_CLOSE_GROSS`, economic spread / funded; funded = exactly half the economic spread; display values rounded to six decimals):

| factor, month | economic spread | funded | events |
|---|---|---|---|
| momentum 2024-02 (D1) | 0.084566 / 0.097780 / 0.128614 for recovery 1.0 / 0.7 / 0.0 | 0.042283 / 0.048890 / 0.064307 | NO headline (terminal `TRM1`); stale mark `HLT1` |
| low-vol 2024-02 (D1) | 0.040243 / 0.053457 / 0.084290 | 0.020121 / 0.026728 / 0.042145 | NO headline (terminal `TRM1`); stale mark `HLT1` |
| momentum 2024-03 (D2) | MISSING (unavailable rebalance, D63) | MISSING | |
| low-vol 2024-03 (D2) | 0.037290 | 0.018645 | stale mark `HLT3` |
| momentum 2024-04 (D3) | 0.089431 | 0.044716 | stale mark `HLT2` |
| low-vol 2024-04 (D3) | MISSING | MISSING | |
| momentum 2024-05 (D4) | 0.093128 / 0.105573 / 0.134610 | 0.046564 / 0.052786 / 0.067305 | NO headline (terminal `TRM2`) |
| low-vol 2024-05 (D4) | 0.044482 / 0.056927 / 0.085965 | 0.022241 / 0.028464 / 0.042982 | NO headline (terminal `TRM2`) |

Signal distribution (momentum, exact): D1 count 100, min -55/102 (`TRM1`), max 55/111 (`HLT1`), median 3355/46512 (mean of the 50th and 51st ordered values); D2 99, -55/98, 55/117, 11/153 (odd count: the 50th value); D3 101, -55/93, 55/122, 1/14; D4 104, -55/88 (`TRM2`), 59331990418130653/154357075471919104 (about 0.384381, `DV03`, a monthly dividend payer: a product of eleven dividend-adjusted factors), 3487/50232. The low-vol summaries carry the exact squares and 25-digit decimals plus the exact annualised-variance distribution.

## 4. Result record fields

- `02` record: `id`, `in_U`, `base_exclusion`, `base_data_reason {reason_code, detail}`, then for members of U `price {close, cumulative_factor, raw_close, band, band_low, band_high, status (pass|fail|straddles|uncertain), code, applied_splits}`, `dollar_volume {status (available|unavailable), n_usable, n_missing, x30, x31, median, passes, n_zero_volume_sessions | missing_sessions [{session, reason_code, detail}]}`, `failing_reasons` (price, coverage, median order), `primary_reason`, `eligible`, `derivation`. `gate` = `{decision_date, universe_ids (U), pre_exclusions {id: {primary_reason, failing_reasons}}}`: exactly the typed `Wp8Gate` content (D54, D75); base exclusions are outside U and are not injected.
- `03` signal row: `{pos, id, signal, leg (winner|middle|loser), tr_identity_endpoint_ratio (no-dividend names), derivation}`; `pos` and `leg` are null when the rebalance is unavailable (no ranking is published, P7). Excluded: `{id, reason_code, detail MISSING_RETURN_IN_WINDOW, reason_detail, missing_month_ends [{month, session, reason_code, detail}], invalid_return_months, valid_return_count}` (the earliest missing month-end gives the reason; each missing month-end invalidates its own return and the next). `position = 1 + #(larger signal) + #(equal signal with smaller id)` (D33).
- `04` signal row: `{pos, id, variance_sample, annualised_variance (= 252 x variance), vol, signal_negative_vol, n_valid, n_invalid, longest_gap, leg, derivation}` (the derivation lists the multiset of valid returns as `(value)x(count)`, S1, S2, mean, SSD, variance). Position = vol ascending, ties by id ascending; long leg (winners) = positions 1..k (lowest vol), short leg = the last k. Excluded: `{id, reason_code (earliest invalid slot, or ...), details (sorted), n_valid, n_invalid, longest_gap, gap_runs [{first_session, last_session, length}]}`; invalid slots: stale (usable bar, Volume 0) or missing close invalidates its own slot and the next (P-L3); gap = maximal run of invalid slots, edge runs count; excluded iff `n < 240` or `longest > 5`.
- `05` member: `{id, leg, kind (regular|stale_mark|terminal), start_close, end_close | last_valid_session/last_valid_close/dividends_before, r | scenarios [{recovery_fraction ("1.0","0.7","0.0"), recovery_fraction_exact, r}], derivation}`. Holding return `r = (P_end + D)/P_start - 1` from the formation close to the close of the last session of the holding month, dividends ex-dated in (d, month-end] (P1); a stale mark `r = (P_last + D_before)/P_start - 1`; terminal `r(rho) = (rho P_last + D_before)/P_start - 1`. Series entry: `R_high`, `R_low` (leg means), `economic_factor_spread = R_high - R_low`, `funded_research_portfolio = (R_high - R_low)/2`; with a terminal exposure `headline_available: false`, no `R_high`..`funded` at top level, `scenarios` (three entries, each a full recomputation), `affected_weights` (economic +-1/k, funded +-1/(2k)); a MISSING month has `status: MISSING`, `reason_code: unknown`, `details`, `null` returns.
- `01`: per month `U`, `base_exclusions_outside_U`, `wp8_screens {post_screen_count, screen_failures, fraction_excluded_post_screen, primary_reason_breakdown, incidence_by_reason, failing}`, `financial_flags`, and per factor `eligible_count`, `leg_size_floor_0_2_N`, `rebalance`, `fraction_excluded`, `signal_exclusions {count, by_reason_code, by_detail, ids}`, `holding_month_events {stale_mark_count/ids, terminal_event_count/ids}`, `open_cases_no_valid_formation_close` (0), `signal_distribution`.

## 5. Assertions the runner test must perform

1. Every value in files 01-05 on the exact fraction (or exact square); strings, integers, booleans and null exactly; reason codes and detail lists exactly; ids in the stated order.
2. **Counts first**: the runner publishes the per-month count table (file 01) before any return; a test checks the order of the run's outputs (counts and distributions are produced and stored before the academic series).
3. **Prefix-versus-full** (file 06). Decision dates to test: `2024-01-31`, `2024-02-29`, `2024-03-28`, `2024-04-30`. For each `d`: run on `bars.csv` truncated to sessions `<= d` and on the full file; the formation-time outputs (gate, base exclusions, U, post-screen N, per-factor N, exclusions, every signal and exact variance, ranks, ties, legs, weights, availability, counts and distributions: files 01-04) must be IDENTICAL; also after replacing every bar after `d` by an extreme value; and under three input orders (ascending, descending, a fixed shuffle). Holding-month returns are excluded from this assertion. ONE documented exception: the D1 price screen of `SPL1` and `SPL2`, whose D41 raw close needs split evidence learned from rows after `d` (see UNRESOLVED U-R1; with the split events of `00_inputs.yaml` supplied to the truncated run the outputs are identical for every name).
4. Unavailable months: the academic value is MISSING (never 0, never carried, never an empty list read as 0): momentum 2024-03, low-vol 2024-04; no legs, no weights, no targets; comparisons skip them.
5. Terminal exposure: three scenarios side by side, NO headline value, affected weights listed; stale marks counted per month (D1 momentum 1, D1 low-vol 1, D2 low-vol 1, D3 momentum 1) and terminal events counted (D1 momentum 1, D1 low-vol 1, D4 momentum 1, D4 low-vol 1).
6. Each excluded name has no signal and no vol; the reason codes are the earliest missing month (momentum) / earliest invalid slot (low-vol); the stale bars of `B240`/`B239`/`G005`/`G006`/`B2XX`/`X301`/`X302` come from `volume == 0` only, never from equal prices (`FL01`, `FL02` have equal prices and genuine zero returns: eligible, vol 0).
7. Determinism: two runs give byte-identical outputs; no clock, no randomness.

## 6. Worked examples (calculator values; `verify_oracle.py` asserts each)

- `K001` = OSC(c = 1, P0 = 127, s = 3). Momentum at D1 (f = 13, k = 1..12): `(127 + 3*12)/(127 + 3*1) - 1 = 163/130 - 1 = 33/130`; at D2: `(127 + 39)/(127 + 6) - 1 = 166/133 - 1 = 33/133`. Month-end closes are 130.00 (2023-01-31) and 163.00 (2023-12-29).
- `SPL1` at D1: `4.00 x 2 = 8.00`; band `0.005 x 2 = 0.01`; `[7.99, 8.01]` >= 5: pass. `SPL2`: the effective date 2024-02-05 is 3 sessions after 2024-01-31 (02-01, 02-02, 02-05); `uncertain_from` 2024-01-22 (10 sessions before 02-05).
- `VOLA` (close 10.00, volume 99,999 / 100,000 alternating by session parity): in any 60 consecutive sessions 30 have each parity, so the dollar volumes are 30 x 999,990 and 30 x 1,000,000; x30 = 999,990, x31 = 1,000,000, median = 999,995 < 1,000,000: `dollar_volume_below_min`. `VOLB` (99,999 / 100,001): 999,990 and 1,000,010, median `(999,990 + 1,000,010)/2` = 1,000,000: passes (equality). `VOLC`: median 1,000,005.
- `HLT1` at D1: start close 2024-01-31 = 106 + 5 x 13 = 171.00; 2024-02-26 is 3 sessions before the month-end 2024-02-29 so `b = 1` and the close is `101 x (106 + 5 x 14) = 17,776` cents = 177.76; dividend 0.50 ex 2024-02-15 <= 02-26; `r = (177.76 + 0.50)/171.00 - 1 = 7.26/171 = 121/2850`.
- `TRM1` at D1: start `107 - 5 x 13 = 42.00`; 2024-02-16 is 8 sessions before 02-29 (`b = 0`): close `107 - 5 x 14 = 37.00`; `r(1.0) = 37/42 - 1 = -5/42`, `r(0.7) = 25.9/42 - 1 = -23/60`, `r(0.0) = -1`.
- `FL01`, `FL02`: 252 genuine zero returns, variance exactly 0, `-vol = -0 = 0` ties with `PX501`, `VOLB`, `VOLC` (exactly 0): positions 1..5 by id.
- `B240`: stale at 2023-06-14, 08-09, 10-11, 12-14, 2024-01-10, 01-24; each invalidates its own slot and the next: 12 invalid slots, `n = 252 - 12 = 240` (eligible, longest gap 2). `B239` adds a stale first bar 2023-01-30 (the D1 anchor): slot 2023-01-31 invalid: `n = 239` at D1.
- Leg size: D4 `N = 104`, `floor(0.2 x 104) = floor(20.8) = 20`.

## 7. Independence and how the files were verified

The generator and `verify_oracle.py` are two separate implementations written by the fixture author (no `src/` read, no project import). The oracle re-derives, with its own code: the calendar from rules; every bar from the family formulas; the whole pipeline (positions by the counting formula, variance by `sum (x - mean)^2` where the generator uses `S2 - S1^2/n`, a read guard that raises on any access after the decision date); the prefix, perturbation and permutation runs; the analytic closed forms (momentum of OSC names; the analytic return multiset and variance of `K001`, `K002`, `K003`, `QT01`, `QT03`); and planned-count anchors written as independent literals. A mutation check (changing a bar, a signal position, an exclusion detail, a median, an `R_high`, an eligible count, removing a derivation) is detected in every case.

## 8. Not covered (out of scope of these fixtures)

The NEXT_OPEN_EXECUTION account path (costs, borrow, flat periods, D63/D69/D71/D72/D74 cases), value / profitability / investment factors, the French 2x3 layout and value weights (E3), accounting recipes beyond the bank / insurer flag, identifier exclusions (alias, multi-class, shared ISIN: WP8 fixtures 01 and 05), preferred / fund / REIT / foreign / unresolved security types, reverse and unsupported splits (E2), a name with a stale month-end close, a resolved terminal event (U-L2), special market closures after 2024, decision dates outside 2024-01-31..2024-04-30.

## 9. How to use

`python3 tests/fixtures/hand/runner/verify_oracle.py` (exit code 0) and, inside this directory, `sha256sum -c MANIFEST.sha256`. A runner test loads `bars.csv` (with `Fraction(close)`, `int(volume)`, `Fraction(dividend)` or null), the declared types and financial classes of `00_inputs.yaml`, optionally the split events, runs the pipeline per decision date and compares to files 01-05.

## 10. UNRESOLVED / spec ambiguities (nothing below was silently chosen; no agent may decide them)

- **U-R1 Prefix invariance and later split evidence (D41, D45).** The D1 price screen of `SPL1` and `SPL2` uses a split dated after `d`; the evidence (volume divisibility break plus 60 post-split rows) lies in rows after `d`, so a prefix file does not contain it. Whether the prefix test supplies the split events of the full file (then identical, variant a) or re-runs detection on the truncated bars (variant b) is undecided. Under variant b the adjusted volumes stay even to the end of the truncated file and D41 reads a level above 1 at the end of the file as an UNDATED post-export factor: `SPL1` would again be raw 8.00 (pass), but `SPL2` would be raw 12.00 and pass instead of `price_split_date_uncertain`. A third reading (variant c: no split evidence at all, factor 1) makes `SPL1` raw 4.00 (`price_below_min`) and `SPL2` raw 6.00 (pass); `verify_oracle.py` checks that under that reading ONLY `SPL1` and `SPL2` differ at D1 and nothing differs at D2-D4. The fixture therefore asserts variant a (identical for every name) and, for any other variant, "every name except `SPL1` and `SPL2` is identical"; it does not assert the `SPL2` outcome under variants b or c.
- **U-R2 Detection of the synthetic splits and the absence of false signatures.** The fixture author did not read `src/`: the bars satisfy the documented signature (D41, D42, `specs/wp4_design.md` 4.8) and avoid false ones (no 60-row window of any non-split name has a common volume divisor above 1; the close series have no N-fold step), but production detection on these bars was not run. Constant and round-dollar close series (cents sharing a factor over the whole history without a break) might touch the reverse-split price-parity flag of 4.8, which needs a break after a 60-row run; this is stated nowhere for the no-break case. If the runner test injects the declared events instead of detecting them, nothing depends on the point.
- **U-R3 Security type and financial class are declared inputs here.** Production derives the type from SEC records (D57, D62) and the bank / insurer flag from the SimFin industry or statement family (D59 U7); the fixture declares `security_type` (`ordinary_common` or `etf`) and `financial_class`. The runner test must inject these decisions; the SEC classification and the identifier map are not exercised.
- **U-R4 Data-level reason of an absent session after a security's last row.** `specs/wp8_design.md` 4.3 gives `terminated` ("unverified") for a name with no row on `d` after its first row; D64 / `close_observations` give `unknown` for an absent session "otherwise". The fixture asserts `terminated` only for (a) the B3 data-level reason of `TRM1` at D2-D4 (detail null: no detail string is specified) and (b) `missing_reason_at_month_end` of the terminal names in the holding month; it never asserts a low-vol or momentum reason for a session after the last row (such names are outside U).
- **U-R5 Stale mark versus terminal event requires a quote after the holding month.** D68: "if the data end (no later quote) it is a terminal event". `HLT1` resumes on 2024-03-04 (after its holding month), `HLT3` on 2024-04-02, `HLT2` on 2024-05-02: the fixture reads ANY later usable quote in the file as "later quote exists". How far after the holding month the runner must look, and what happens to a halted name that has not resumed by the end of the data (indistinguishable from a termination), is unspecified; no fixture name sits at that edge (`TRM2`'s last row 2024-05-17 is before the file end 2024-05-31).
- **U-R6 Dividends in a stale mark and a terminal scenario.** The fixture counts dividends ex-dated after the formation session and on or before the last valid session (`HLT1`: 0.50 on 2024-02-15; `TRM1`, `TRM2`: none). D68/D75 give `(P_last + D)/P_start - 1` and `dividends_before`; the inclusive boundary at the last valid session and the treatment of a dividend between the last valid session and the month-end are readings.
- **U-R7 Signal distribution summaries: median convention and the low-vol statistic.** The fixture defines count, min, max and the median (odd count: the middle value; even count: the mean of the two middle ordered values). No spec fixes the even convention or the published format. For low-vol the signal `-vol` is irrational, so exact values are given as `exact_square` plus 25 significant digits for min and max, the two exact middle squares for an even count with a 25-digit decimal for their mean (not an exact fraction), and, additionally, the exact annualised-variance distribution (min, max, median exact). Whether a runner publishes distributions for UNAVAILABLE months (the fixture assumes yes: D2 momentum, D3 low-vol) is a reading of [G p.10].
- **U-R8 Economic spread when a terminal exposure is unresolved.** D55 forbids a headline and requires the scenarios side by side; whether comparisons (benchmark correlation, cumulative series) skip such a month, carry three series, or fail visibly is not specified. The fixture only gives the three scenario values per month and the affected weights.
- **U-R9 A first bar with Volume 0.** `B239` has a usable first-ever bar (2023-01-30, the export start and the D1 anchor) with Volume 0; D64 flags it stale, but there is no previous close to be "carried". The fixture reads D64 literally (stale by volume evidence only) and treats the D1 slot of 2023-01-31 as invalid.
- **U-R10 Which count the runner publishes as "the eligible count".** Following D54/D59 U10 the fixture publishes U, the post-screen N and the per-factor eligible N with `fraction_excluded = (U - N)/U` per factor (and the WP8-level fraction); the 100/20 rule uses the per-factor N. Base exclusions (outside U) are published separately and are not in the fraction (D59 U9).
- **U-R11 `max_gap_sessions` and the other frozen values are read from the frozen spec by the runner; the fixture restates them in `00_inputs.yaml` `calibration_values_used` for convenience only.** The calibration SHA-256 is not stored here (the hash belongs to the run; the gate's `calibration_spec_sha256` must be the canonical hash of `specs/calibration_spec.yaml`).
- **U-R12 Open case (D75 (2)): a name without a valid formation close.** Unreachable here (B3 requires a usable quote on `d`, so every U member has a formation close); counted as 0 per factor and month.
- **U-R13 Interior absent row on a decision session, a stale month-end close, and early-close handling of the 60-session window** are not exercised.
