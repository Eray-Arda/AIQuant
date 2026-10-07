# D79 price discontinuities: conventions (assumed by the hand fixtures)

Status: **APPROVED v1 (2026-10-07, D81).** Headline readings: momentum window B (month-end t-13 through the formation close), pairs = consecutive usable closes (GP=U); the remaining readings approved as a set (D81). The original draft text below is kept unchanged for traceability; where it says PROPOSED or UNRESOLVED, D81 decides it as stated in the decision log.
Author: `quant-fixture-author` (independent oracle role, [G p.34]); written from `docs/` and `specs/` only (no `src/`). Fixtures: `tests/fixtures/hand/d79/` (layout in `SCHEMA.md` there).
Decision: `docs/decision_log.md` D79 (2026-10-07), quoted: "(a) at formation, a security whose signal window (momentum month-end window; low-vol 253-close window) contains a single-session split-adjusted close ratio >= 10 or <= 1/10 not explained by an accepted split is EXCLUDED with code `price_discontinuity_unverified` (only data up to the decision session are read: no look-ahead); (b) if such a move falls in a leg name's holding month, the computed return is kept and the month is FLAGGED `price_discontinuity_in_holding`; WP12 compares with and without flagged months; (c) every flagged case is listed in the run report for review. The ratio 10 is a new frozen value: calibration_spec v2 (D66: new version and a written reason; reason = data integrity, not tuning)."
Reused conventions: `specs/wp8_conventions.md` (W01 information cutoff, W03 base universe, W07-W13 raw close, price, dollar volume, P-W2 vocabulary, P-W4 attribution order), `specs/wp9_conventions.md` (M01 month-end, M03 signal and TR identity, M04 validity, P6 reason of the earliest missing month-end, P7 unavailable rebalance, M08/M09 legs, weights, academic path), `specs/wp10_conventions.md` (L01 window of 252 return slots on 253 closes, L03 slot validity, L06 gaps, L09 exclusion encoding, L10 legs), `specs/wp4_design.md` 3.3 (quote status) and 4.8 (split detection, accepted splits, date uncertainty, raw close), `specs/runner_design.md` (gate, month builder, holding-month counts).

**Source key.** [G] = *AI Quant Phase 0A to Phase 1 Implementation Guide* (v1.0, 4 Oct 2026). `[G p.N]` is the printed page number, which equals the PDF page index. [G] pages used: 5 (unresolved terminal observations are a risk, ambiguous securities are excluded with a reason code), 7 (missing is never zero, reason codes, "compatible price/share adjustment bases"), 8 (signals from information at the close; next-open execution), 9 (calibration spec: every exclusion and missing-data action in it, a later change is a new version with an explanation; "Record the exclusions rather than silently mixing definitions"), 10 (inspect split dates, stale prices and forward-looking volatility; signal distributions before performance). Decisions: D31-D33, D37, D38, D41, D42, D45, D47, D53, D54, D55, D64, D66, D68, D70, D75, D78, D79, D80.

Notation. Sessions are NYSE sessions. `d` is a decision (formation) session: the last NYSE session of calendar month `f` (`d = M(f)`); the portfolio is held in month `t = f + 1`; `M(k)` is the last session of calendar month `k`. `c_s` is the usable split-adjusted `Close` (not `Adj. Close`, D45) of session `s`, in integer cents. A **pair** is two consecutive usable closes `(c_prev, c)`; its ratio is `c / c_prev`. A pair is **flagged** when `c >= 10 c_prev` or `10 c <= c_prev`.

---

## R1 The ratio test (DECIDED by the text of D79; exactness is a reading of D53)

- D79: ratio `>= 10` or `<= 1/10`; both bounds INCLUDE equality ("`>=` 10 or `<=` 1/10"). Exactly 10 and exactly 1/10 are flagged; 9.99 and 0.1001 are not.
- The comparison is exact (D53, [G p.7] "Use decimals or checked precision where exactness matters"): vendor floats are converted with `Fraction(Decimal(repr(x)))`, then `c >= 10 c_prev` or `10 c <= c_prev` is evaluated on integers (cents) or Fractions, never on a float quotient. A float64 ratio fails two cases that are exactly on the bound: 200.10 / 20.01 = 9.999999999999998 (exact ratio 10, would be missed by `>= 10`) and 20.17 / 201.70 = 0.10000000000000002 (exact ratio 1/10, would be missed by `<= 0.1`). Fixtures `BND_FT10`, `BND_FTM10`.
- The series tested is the vendor's split-adjusted, NOT dividend-adjusted `Close` as stored; the accepted split table never transforms it (it only explains, R6). `Adj. Close` is never used (D45).
- Status: text-decided; "exact arithmetic" is the D53 principle applied (orchestrator to confirm).

## R2 Daily bars, not month-end levels (text-determined; flagged)

- D79 says "single-session" and measured "365 such sessions in 156 securities": the test runs on every pair of consecutive usable DAILY closes inside the signal window, not on the month-end levels of the TR index.
- The month-end-level reading would flag a name whose cumulative rise over several sessions inside one month exceeds 10 although no single session does (fixture probe `PRB_GRAD`: three sessions of x2.2, cumulative 10.648: kept under the daily reading, excluded under the month-end-level reading, momentum only; for low-vol the window is daily by construction). The text argues against that reading; it is listed because the TR identity of [G p.10] lives on month-end levels. See U-D79-6.

## R3 Which closes are usable and which pairs count

- R3a (PROPOSED, `specs/wp4_design.md` 3.3, D64): a row with `Close > 0` is a usable close; a zero-OHLC row (Open = High = Low = Close = 0) is a MISSING quote (reason `no_trade` for volume 0, `unknown` otherwise), never a price and never part of a pair; an absent session has no row (`pre_listing` before the first row, `unknown` inside the history). A usable bar with Volume 0 is a usable close (it is stale only for the low-vol return slot, D64, P-L3); its ratio to the previous close is not special.
- R3b **UNRESOLVED (U-D79-2)**: does a pair span missing sessions? (U) consecutive USABLE closes: a name that reopens at 12.5x after two missing sessions is flagged (this is how the requester worded it: "between consecutive usable closes"); (Ad) only closes on ADJACENT sessions: the same name is not flagged although the move is real. D79's "single-session" argues for (Ad); the purpose (data integrity, a re-listing under one id after a gap) argues for (U). Fixture `GAP_J` (main world; changes N and legs, so legs are given for both readings).
- R3c **UNRESOLVED (U-D79-3)**: a pair is inside a window iff (both) both of its closes are inside the window of closes, or (later) only its later close is. They differ only when a missing quote sits on the window edge. Headline: (both). Fixture probe `PRB_EDGEGAP` (function level).

## R4 The signal windows

- R4a low-vol (DECIDED by D79 "the 253-close window" with D38, wp10 P-L1): the 253 closes `s_(d-252) .. s_d`, i.e. the formation close and the 252 sessions before it; the pairs are those whose both closes are in this window (252 pairs when no close is missing). D1 (d = 2024-01-31): closes 2023-01-30 .. 2024-01-31. The pair ending on the anchor close (2023-01-30) is outside; the first pair is 2023-01-30 -> 2023-01-31.
- R4b momentum, **UNRESOLVED (U-D79-1)**. WP9 M03: the signal of holding month `t` is `TR_(t-2)/TR_(t-13) - 1` from the twelve month-end values `TR_(t-13)..TR_(t-2)`; `TR_(t-1)` (the month-end of the formation month, known at `d`) is deliberately unused (the skipped month). D79 says "momentum month-end window" and the requester wrote "t-13..t-1 sessions". With `f = t - 1`:
  - **A** = the closes from `M(t-13)` through `M(t-2)` inclusive: the sessions that feed the twelve month-end levels and everything between them (D1: 2023-01-31 .. 2023-12-29; D2: 2023-02-28 .. 2024-01-31). A jump in the skipped month is NOT seen.
  - **B** = the closes from `M(t-13)` through the formation close `d = M(t-1)` inclusive (D1: 2023-01-31 .. 2024-01-31; D2: 2023-02-28 .. 2024-02-29). A jump in the skipped month IS seen. This is the headline of the fixtures because it is the requester's wording; it is not a decision.
  - **C** = whole calendar months `t-13 .. t-1`: from the FIRST session of month `t-13` through `d` (D2: 2023-02-01 .. 2024-02-29). Not asserted by the fixtures; its effect on the main world is computed here for information: it would exclude `TIM_LEAVE` and `TIM_E0228` at D2 and `TIM_E0329` at D3 from momentum (all three are kept under A and B), nothing else.
  - A and B differ in the main world only at D1 (`TIM_D1END`, a jump on the decision session itself) and at D2 (`TIM_AFTER`, `HLD_WIN`, `HLD_MID`: jumps dated in the skipped month February 2024, which are after `d` at D1 and inside the window at D2 under B only). At D3 and D4 they agree.
  - The pair that ends on `M(t-13)` itself is outside under A, B (both closes must be inside). That boundary (a jump on 2023-02-28 at D2) is asserted for A and B (`TIM_E0228`); it is reading C that would include it.
- The low-vol and momentum windows start on different sessions, so one security can be excluded in one factor and kept in the other at the same date (`TIM_E0329` at D3: the low-vol anchor is 2023-03-28 so the pair 2023-03-28 -> 2023-03-29 is inside, the momentum window starts 2023-03-31). See R7.

## R5 Information boundary (DECIDED by D79 (a), [G p.8, 9], `specs/wp8_conventions.md` W01)

- Only sessions up to and including the decision session `d` are read when forming the exclusion: the formation close is completed at `d` and is inside every window that ends at `d`. A jump ON `d` (later session = `d`) is read (`TIM_D1END`); a jump on the first session after `d` is not (`TIM_AFTER`: eligible at D1, excluded at the next decision where it is inside the window). Truncating the bars at `d`, replacing every later bar by an extreme value, and permuting the input rows must not change any formation output (file 06). The dated split table used to explain a pair is the same in the truncated run (D78 U-R1 variant (a)).
- A jump that has left the window makes the name eligible again (`TIM_LEAVE` after D1, `TIM_E0301` after D2, `TIM_E0329` after D3 in low-vol).

## R6 "Not explained by an accepted split" (UNRESOLVED, U-D79-4)

D79 gives no test. The fixtures need one to assert "a jump explained by an accepted 10-for-1 split is kept" and "a 10x jump next to an accepted 2-for-1 split is excluded". Candidate readings (the main world is built so that every asserted case gives the same outcome under all of them; the differing ones are in file 07):

- R6a date test: (X) the step session equals the effective date `E` of the accepted event; (W) the step session lies in `[uncertain_from_date, E]` (D42: the effective date is an UPPER BOUND of the true date; `date_uncertainty_rows = ceil(ln(1/0.001)/ln N)` = 3 rows for N = 10, 10 for N = 2). Probe `PRB_SPL_E1` (step one session before `E`): X excludes, W keeps.
- R6b amount test: the step must equal the inverse factor: `|c F - c_prev|` at most the D45 cent band: (d1) `0.005 F` dollars, equality allowed; (d1s) strictly less; (d2) `0.005 (F + 1)` dollars (both closes rounded). Probe `PRB_SPL_BAND` (deviation exactly 0.05 = 0.005 x 10): d1 and d2 keep, d1s excludes. Probe `PRB_SPL_TOL` (deviation 0.10): excluded under all three. A real unadjusted split day also carries a market move, so a cent-exact test is very tight; any percentage tolerance would be a NEW NUMBER and is not chosen here.
- R6c direction: only a DROP of `1/F` is explained by a forward split; a rise of 10x on the effective date of a 10-for-1 split (`SPL_UP`) is not (PROPOSED: only forward splits are accepted events, reverse splits are never recoverable, D45(b), so the unadjusted reverse splits that D79 measured stay unexplained).
- R6d REJECTED reading: "explained" = the residual `c F / c_prev` is itself not `>= 10` / `<= 1/10`. A 10x drop next to a 2-for-1 split has residual 1/5, which would then be explained; the requested case says it must be excluded (`SPL_2X`).
- R6e events dated AFTER `d` explaining a step at or before `d` (possible only when the step lies in the uncertainty window of an event whose date is after `d`), and undated post-export factors (D45), are not exercised; whether they can explain anything is UNRESOLVED.
- R6f **Tension to be decided with D42**: the detector accepts a split only if the adjusted `Close` shows NO close-to-close ratio below `N^-0.5` in the date-uncertainty window (`close_n_fold_step` otherwise, wp4_design 4.8). An accepted 10-for-1 split can therefore not coincide with its own 1/10 step inside its window in data that went through the detector; the "explained" branch is reachable only with injected events (runner U-R2: the declared events are injected, so the fixture injects them) or with a step outside the window (which R6a-X/W would not call explained). The fixtures model the explained case with an adjusted series that still carries the inverse-factor step, as the requested case implies; the orchestrator should confirm whether the explained branch is meant to be reachable on real data. Consequence documented: a kept name whose adjusted closes still contain the step has that step in its TR (`SPL_10` is a momentum loser with signal -9/10 at every date).

## R7 Per factor, per window (PROPOSED)

- The exclusion is evaluated separately for each factor on its own window (D79: "signal window (momentum month-end window; low-vol 253-close window)"). A name can be kept in momentum and excluded in low-vol (`TIM_E0329` at D3). The count of D54 / D59 U10 follows: `N` is per factor, `fraction_excluded = (U - N)/U` with `U` the base universe; the code appears in the factor's signal exclusions, not in the WP8 pre-exclusions (see R8).
- A name excluded for a discontinuity has no signal and no variance (missing is never zero, [G p.7]); it is not ranked and not substituted ([G p.9]); legs are `floor(0.2 N)` of the remaining N (D32) and the 100 / 20 rule applies to that N.
- A KEPT name with a move of 9.99x or 1/9.99 keeps its extreme signal and variance (no cap, no winsorizing): `BND_R999` is the top momentum winner and `BND_M1001` a loser at every date, and with a single non-zero return `r` in the 252 slots the annualised variance is exactly `r^2` (vol = `|r|` = 8.99 for `BND_R999`).

## R8 Attribution: where the new code sits in the P-W4 order (UNRESOLVED, U-D79-5)

P-W4 (`specs/wp8_conventions.md` W13, D59): type -> identifier -> listing -> price -> coverage -> median; every failure listed, the first is primary. The code is not in it.

- R8a stage: (S-sig) a per-factor SIGNAL-stage test after the WP8 gate (the reading of R7; the same stage as the history tests of wp9 P6 and wp10 P-L7); (S-price) inside the WP8 price stage because the name of the code starts with `price_` (it would then have to be factor-independent, so the momentum and low-vol windows would need a union; `TIM_E0329` at D3 is the one main-world name for which the two factors disagree and would change); (S-last) a WP8-level screen after `dollar_volume_below_min`, also factor-independent.
- R8b listing for names that fail a WP8 screen: (S1) the factor stage never evaluates a pre-excluded name (D54: pre-exclusions are "never ranked"), so the failing list has only WP8 reasons; (S2) the discontinuity is evaluated anyway and APPENDED after the WP8 reasons ("primary reason is the earlier stage, all failures listed" is the requested behaviour); (S3) the gate carries it after the median. In every reading the PRIMARY reason of a name failing the $5 screen is `price_below_min` (`ATT_P5`, `ATT_P5DV`, and `HLD_LOS` at D4); the listing differs (file 05).
- R8c within the signal stage, a name failing both the history test and the discontinuity test of one factor (`ATT_LTD`): which is primary and which code goes in `reason_code`. History first gives `MISSING_RETURN_IN_WINDOW` with data-level reason `pre_listing` (momentum) and `BELOW_MIN_VALID_OBSERVATIONS` (low-vol); discontinuity first gives `price_discontinuity_unverified`. The SET of failed tests is reading-independent and is asserted.
- R8d representation: `price_discontinuity_unverified` is not in the [G p.7] reason-code set. Whether it is carried as `reason_code` (a new vocabulary item, P-W2) or as a detail under `reason_code: unknown` (P7 pattern) is UNRESOLVED. The fixtures assert the code string in the list of failed tests, not its field.

## R9 The holding-month flag (D79 (b); details PROPOSED; U-D79-7)

- Window: the pairs whose LATER session lies in `(d, M(t)]` (the first pair starts from the formation close at `d`; the last session is the month-end of the holding month); both closes of the pair must lie in `[d, M(t)]`; consecutive usable closes (R3b applies); unexplained pairs only (R6).
- A **leg name** is a member of the winner or loser leg (momentum) / long or short leg (low-vol) of an AVAILABLE rebalance. Only leg names are flagged. A middle name and a name excluded at formation are not held: nothing is flagged, nothing changes (`HLD_MID` at D1; the unavailable-rebalance case has no legs). The flag is per (factor, holding month): `price_discontinuity_in_holding`, together with the list of flagged names; the fixture gives both the month flag and the names (per-name versus per-month granularity is UNRESOLVED).
- The computed return is KEPT exactly: `(P_end + D)/P_start - 1` (D = 0 in this world), from the formation close to the close of the last session of the holding month (academic path `ACADEMIC_CLOSE_TO_CLOSE_GROSS`, WP9 M09), included in `R_high`, `R_low`, the economic spread and the funded return unchanged (no cap, no winsorizing, no dropping). `HLD_WIN` at D1: 176.00 -> 1810.00, `r = 817/88`.
- The WP12 comparison with and without flagged months is WP12's job and is not a fixture value.
- UNRESOLVED: the same flag on the NEXT_OPEN_EXECUTION account path (pairs from the next-open fill, flat periods, the three D55 recovery scenarios, stale marks of D68 inside a flagged month); D79 does not say. Not exercised.

## R10 Counts and the calibration spec

- D79: "The ratio 10 is a new frozen value: calibration_spec v2". `specs/calibration_spec.yaml` is FROZEN_v1 (D66) and has no such entry; the 1/10 bound is the reciprocal, not a second number. The runner refuses any spec but `FROZEN_v1` (runner_design 5 step 0), so a v2 spec and loader status are an orchestrator task. The fixture states the two values in `00_inputs.yaml` `rule`.

## R11 The run-report listing (D79 (c); UNRESOLVED, U-D79-8)

- "Every flagged case is listed": the holding-month flags are certainly listed; whether the FORMATION exclusions (`price_discontinuity_unverified`) are also part of "flagged cases" is not stated. File 04 gives both lists, sorted by (decision date, factor, id), with the first flagged pair and the pair count; the field set of the report is not specified.

## R12 Not covered by the fixtures (nothing below is asserted)

Reverse splits and fractional splits (E2, D45(b)); undated post-export factors; terminal events and stale marks inside the holding month together with a jump; dividends (the world has none); the account path; unavailable rebalances (every month has N between 115 and 119, k = 23); NYSE special closures; a pair ending on the first row of a security (no previous close: no pair); a decision session without a usable close (outside U, wp8 B3).

---

## Reading register (what each fixture value depends on)

| ID | Topic | Status | Main-world axis | Fixture items |
|---|---|---|---|---|
| R1 | exact ratio, equality counts | DECIDED text / D53 | none | `BND_*`, file 01 |
| R2 | daily bars not month-end levels | text-determined, flagged | none (probe) | `PRB_GRAD` |
| R3a | usable closes | PROPOSED (wp4 3.3, D64) | none | `GAP_J`, `PRB_EDGEGAP` |
| R3b | pairs across missing sessions | UNRESOLVED | `GP` in {U, Ad} | `GAP_J` |
| R3c | window membership at the edge | UNRESOLVED | none (probe) | `PRB_EDGEGAP` |
| R4a | low-vol 253-close window | DECIDED | none | `TIM_*`, `LEAVE` |
| R4b | momentum window | UNRESOLVED | `MW` in {A, B} (C informational) | `TIM_D1END`, `TIM_AFTER`, `HLD_WIN`, `HLD_MID` |
| R5 | information boundary | DECIDED | none | files 02, 06 |
| R6a-b | explained: date, amount | UNRESOLVED | none (probes) | `PRB_SPL_E1`, `PRB_SPL_BAND`, `PRB_SPL_TOL` |
| R6c | explained: direction | PROPOSED | none | `SPL_UP` |
| R6f | D42 tension | UNRESOLVED | none | `SPL_10`, `SPL_2X`, `SPL_UP` |
| R7 | per factor | PROPOSED | none | `TIM_E0329` D3 |
| R8 | attribution | UNRESOLVED | none | file 05 |
| R9 | holding flag | PROPOSED / UNRESOLVED (account path) | none | `HLD_*`, `TIM_AFTER`, file 04 |
| R11 | listing | UNRESOLVED | none | file 04 |

## UNRESOLVED list (spec ambiguities; nothing below was silently chosen)

- **U-D79-1** Which daily sessions the momentum window spans: A = `M(t-13)..M(t-2)`, B = `M(t-13)..d` (the requester's "t-13..t-1"), C = first session of month `t-13` through `d`. The fixtures give A and B (headline B); C is informational.
- **U-D79-2** Whether a pair may span missing sessions (consecutive usable closes) or only adjacent sessions; how a zero-OHLC or absent session between two closes is treated. Fixture `GAP_J`; legs under both.
- **U-D79-3** Whether a pair is inside a window when only its later close is (edge with a missing close). Probe `PRB_EDGEGAP`.
- **U-D79-4** The test for "explained by an accepted split": date (effective date versus the D42 uncertainty window), amount (D45 cent band, equality, strictness; any percentage tolerance would be a new number), direction (forward only), events dated after `d`, undated post-export factors, and the D42 `close_n_fold_step` tension (an accepted split cannot coincide with its own N-fold step in detector output).
- **U-D79-5** The attribution stage of `price_discontinuity_unverified` in the P-W4 order (per-factor signal stage versus WP8 price stage versus WP8 last stage), whether it is listed for names that already failed a WP8 screen, its precedence against the history tests inside the signal stage, and whether it is a `reason_code` or a detail under `unknown`.
- **U-D79-6** Daily bars versus month-end levels (D79 says "single-session"; the month-end-level reading would flag `PRB_GRAD`). Text-determined; confirm.
- **U-D79-7** Holding-month details: the pair window `(d, M(t)]`, spanning gaps, the definition of a leg name, flag granularity (per name versus per factor-month), the account path (NEXT_OPEN_EXECUTION, flat periods, recovery scenarios, stale marks).
- **U-D79-8** What "every flagged case is listed" includes (holding flags only, or formation exclusions too) and the report fields.
- **U-D79-9** The calibration_spec v2 entry and the loader status for the new ratio (D66: a new version and a written reason); the runner currently refuses anything but `FROZEN_v1`.
