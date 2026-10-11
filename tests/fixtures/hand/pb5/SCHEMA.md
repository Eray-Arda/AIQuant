# PB5 crypto-baselines hand-fixture schema (`schema_version: 1`)

Purpose: hand-calculated expected values for **PB5 — the three fixed crypto baselines + the venue return
benchmark + the baseline report** ([G p.16], with [G p.15] for the comparators and the labels and [G p.19]
for the caps the trend sizing obeys), stored **before** any PB5 production code exists ([G p.8]:
"Calculate the answers by hand and store them independently of the production implementation").

Source of truth: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, pages 15,
16 and 19 read in full (plus p.8 the fixture rule, p.13 the funding/coverage rules, p.14 the universe
rules, p.17 the ledger rules the baselines consume, p.20 the report packet, p.34 the sign-off model);
`docs/plan_phase0b.md` (FROZEN 2026-10-11, D82) **PB5 in full** and PD5, PD11, PD16 (v2/D84), PD18, PD19,
PD20 (D83), PD21, PD22, PD23, PD27, PD29; `docs/decision_log.md` **D82–D88, D98, D99, D102, D105**;
`specs/crypto_spec.yaml` (FROZEN_v1, D105 — the parameter paths are cited per value). No file under
`src/` was read; no project code is imported.

**What this directory does NOT repeat.** The following are already fixtured and are only *referenced*:
the per-fill cost arithmetic (5+2+3 bp), lot rounding, min-notional drops, cancelled remainders, the
PD20 fill mechanics one layer down, the carry day's ledger booking and the class-(i)/(ii) orderings
(`tests/fixtures/hand/pb3/`); turnover, the caps order, the trend vol scalar's implementation, the
capacity/impact and stress scenarios and the PD13 v2 tolerance (`tests/fixtures/hand/pb4/`); the
eligibility ledger, the PD25 families, the PD7 lists, the PD22 *eligibility* skips and the min-20
suspension (`tests/fixtures/hand/pb2/`). PB5 fixtures cover the **baseline rules and the target
construction on top**: the trend signal and the trend book, the cross-sectional legs and turnover, the
carry *condition*, the comparators and the freeze/report shapes.

Files (SHA-256 of every file except the manifest itself is in `MANIFEST.sha256`):

| file | content |
|---|---|
| `SCHEMA.md` | this file: conventions, world, readings (R-1…R-11), scenario map, escalations |
| `bars_daily.csv` | the input daily bars (`instrument_id, symbol, day, date, close, quote_volume, hours`), 23 perpetuals + 2 spot series × up to 120 UTC days; the closes are EXACT decimals, so every return derived from them is exact |
| `hourly_fill_bars.csv` | the hourly bars that make the PD20 fill observable: day 100 (the trend book's execution day) for every traded instrument, plus the carry days 112–114 for BTC/ETH spot+perp; `close_time` = the last millisecond (D86) |
| `funding.csv` | realized settlements (`instrument_id, calc_time, funding_interval_hours, rate, settlement_mark, settlement_mark_alternative_d86`): the trend book's 1 bp settlements on days 100–102 and the carry window's rates on days 105–114 |
| `instruments.yaml` | the metadata rows (multiplier 1, lot step 1/1000, tick 1/100, min notional 10, 8h funding; PD5 `instrument_id = <venue>:<SYMBOL>`) |
| `00_inputs.yaml` | the world: calendar and decision instants, the declared eligible universes, every instrument's step table and roles, the funding design, the parameters used with their spec paths, the readings (R-1…R-10) and the scenario index |
| `01_trend.yaml` | Baseline 1: the 90-return signal (both readings, the sign, the exactly-zero case), the PD22 warm-up skips, the 30-day vols, the inverse-vol raw weights, the normalisation, the four loadings, the quadratic form, σ, the 10% vol-target scalar k, the scaled weights, the instrument cap AFTER scaling, the final book and the realized gross/vol; the PD20 execution with lot-rounded quantities and fees; the first three days of the account |
| `02_xsmom.yaml` | Baseline 2: the 30-day cumulative ranking at three decisions, the PD5 tie groups (two load-bearing boundary ties), the quintile legs, the min-4-per-leg suspension, the two-day sequence with the drifted pretrade weights, turnover and the 1x/2x/3x costs, the no-cost variant |
| `03_carry_condition.yaml` | Baseline 3's condition: the trailing 168-hour realized funding sums (positive / negative / EXACTLY zero), the PD19 left/right boundary probes, the leakage trap, the matched two-leg open, the close, the D98 funding payments and the ledger flows |
| `04_comparators.yaml` | the equal-weight venue benchmark with one-decision-lagged membership (an entrant and an exit), BTC buy-and-hold, cash, the turnover of the benchmark book, and the label assertions |
| `05_manifest_and_report.yaml` | the [G p.16] freeze as data (`baseline_manifest` shape, `frozen_before_search`) and the report field list (keys and value shapes), with the escalation list |
| `build_fixture.py` | the generator (exact `Fraction` arithmetic) that wrote every CSV and 00–05 |
| `verify_oracle.py` | the INDEPENDENT re-derivation (stdlib + PyYAML; imports no project code and nothing from the generator): it works from the CSV closes, not from the generator's step tables. `python3 verify_oracle.py` (exit 0 = ALL AGREE) |

Run `sha256sum -c MANIFEST.sha256` inside this directory. Fixtures are generated once and never edited by
hand to make a test pass; a suspected defect goes back to the fixture author for a documented
re-derivation (a note in `docs/decision_log.md`).

## 1. Encoding rules

- UTF-8 YAML, safe subset. Instants are quoted `"YYYY-MM-DDTHH:MM:SS.mmmZ"` strings (never datetime
  objects). CSV line endings LF.
- **Numbers.** Every computed value is `{fraction, decimal, decimal_is_exact, derivation}` (exact reduced
  fraction; `decimal` exact when `decimal_is_exact`, else rounded to 15 significant digits), the house
  rule of pb2/pb3/pb4, including the >200-character `{decimal, fraction_digest, fraction_chars}` form.
- **Irrational results.** Where a square root is irrational the number is
  `{radical: {coefficient, radicand}, decimal: "<25 significant digits>", decimal_is_exact: false,
  derivation}` and means `(a/b)·sqrt(c/d)` (PB4's addition to the schema). **Two-term surds** (which
  appear here only where the instrument cap binds, see E-PB5-3) have no single-radical encoding: they are
  published as `{decimal (25 digits), decimal_is_exact: false, exact_form: "P + Q*sqrt(R)", derivation}`
  with the exact rationals P, Q, R given, and the oracle recomputes the decimal from them.
- **Derivations.** Every number carries a `derivation:` string with the arithmetic step by step, so a
  human can recheck it with a calculator; the oracle asserts that every number sits under a derivation.
- **Missing is never zero.** The [G p.7] reason codes are the only vocabulary for a missing/blocked
  value; a skipped baseline instrument, a zero weight and a zero return are distinct facts.

## 2. The world (synthetic; REAL UTC calendar, 24/7)

- **Timeline.** Day 0 = 2026-05-01 … day 119 = 2026-08-28 (120 complete daily bars). A daily bar of day
  `d` covers `[d 00:00, d+1 00:00)` and closes at `d 23:59:59.999Z` (D86), so the 00:00 UTC decision on
  day `k` sees the bars of days 0…k−1 (PD6). Hourly bars exist for the days whose fill/settlement
  structure is asserted.
- **Decisions.** TD = day 100 (2026-08-09, the trend decision and the trend book's execution day);
  XD1 = day 110, XD2 = day 111 (the xsmom sequence; also the benchmark's two comparison instants VB1/VB2),
  XD3 = day 112 (the suspension case); CD1 = day 112, CD2 = day 113, CD3 = day 114 (the carry condition).
- **Instruments.** 23 fictional linear stablecoin-margined perpetuals (`AAA…TTT`, `BTCUSDT`, `ETHUSDT`,
  `WWWUSDT`) plus two carry spot legs (`BTCUSDT_SPOT`, `ETHUSDT_SPOT`). Every path is a handful of
  declared **one-day steps**, so the daily returns are simple exact fractions and the 30-day vol window of
  every book member holds exactly two equal steps `±a`: `var = 14a²/225` and `vol = a·√14/15` EXACTLY. The
  amplitude scale cancels in the normalised book (an invariant the oracle asserts).
- **The eligible universe per decision is an INPUT** (the PB2 ledger's output; plan §2 fixture scope): it
  is declared per decision in `00_inputs.yaml`, and PB5 only applies the baselines' own window rules.
- **Step days.** pre-steps (the trend sign's regime moves) at days 20/35; the trend vol window's T-steps
  at days 72, 78, 86, 94; the ranking's later steps at days 101, 102, 104, 107, 109; the day-110 steps
  (the xsmom pretrade drift) and day-111 steps, which lie outside every baseline window.
- **Roles.** `CCCUSDT`'s 30-day window is the largest riser; `JJJUSDT`/`NNNUSDT` tie at the rank-4/5
  boundary at both xsmom decisions; `BTCUSDT`/`EEEUSDT` tie at the bottom boundary at XD1; `LLLUSDT`
  enters the top leg at XD2 and `JJJUSDT` leaves it; `EEEUSDT` enters the bottom leg and `ETHUSDT` leaves
  it; `DDDUSDT`'s path is exactly flat (a zero trend signal and a zero vol); `GGGUSDT` has exactly 90
  usable closes at TD (the PD22 warm-up skip); `HHHUSDT` has one declared outage day (day 95) inside its
  trailing window; `RRRUSDT` is listed on day 80 (its 31-close window is complete only at XD2);
  `PPPUSDT` leaves the universe at XD2; `WWWUSDT` is the benchmark-membership instrument, is listed in the
declared eligible sets at TD/XD1/XD2 and — after the 2026-10-11 re-derivation, matching `00_inputs.yaml` —
is RANKED by xsmom at XD1/XD2 with value exactly 0 and never enters a leg; the trend book's member list
excludes it (a declared reading of this fixture, see §7).

## 3. Reading map (R-1 … R-10, also listed in `00_inputs.yaml`)

| id | reading |
|---|---|
| R-1 | the eligible universe per decision is an input; the baselines never re-decide eligibility |
| R-2 | "cumulative return" = the compounded product − 1 (primary); the arithmetic sum is published beside it and the world is designed so both give the same sign / ranking |
| R-3 | the PD20 fill at the 01:00 open is a declared 1% thin-tape dip inside the execution day, so the fill price differs from both the decision price and the day's close |
| R-4 | the sizing vol and the vol-target covariance share ONE window (the trailing 30 completed daily returns through the preceding UTC day), population n=30, √365 (D102) |
| R-5 | normalise to gross 0.98, then scale by k, then the instrument cap AFTER scaling, excess to cash (PB4 `SCHEMA.md` §4 R-caps-order/R-scalar) |
| R-6 | the marks equal the trade closes except the BTC perp's +1% mark step at the 08:00 bar of day 112 (so D98 ≠ D86 there) |
| R-7 | the carry condition's primary reading is the trailing rate sum; the mark-weighted sum is published as a labelled alternative and the DECISION agrees under both |
| R-8 | the ledger identity, the per-fill cost arithmetic and the carry booking are PB3's; PB5 publishes only its own numbers |
| R-9 | the trend book's daily net return uses the constant 1.0 starting-equity denominator |
| R-10 | the world is event-driven: most days are genuine zero returns (every bar has 24/24 hours and a positive close) |

## 4. Scenario map (what a PB5 test must assert)

| # | file | assertion |
|---|---|---|
| 1 | `01` signals | long > 0, short < 0 and **FLAT at exactly zero** ([G p.16]); the exactly-zero case is `DDDUSDT` (every one of its 90 returns is exactly 0), not a rounding artefact; the two readings of "cumulative return" agree in sign for every instrument |
| 2 | `01` warm-up | `GGGUSDT` (90 closes) and `HHHUSDT`/`RRRUSDT` (incomplete windows) are SKIPPED for that decision and never excluded; every other member has ≥ 91 closes |
| 3 | `01` sizes | raw = sign/vol with vol = a·√14/15; normalised to gross 0.98; the four loadings reconstruct `wᵀΣw = (Σn²)/30 − (Σn)²/900`; k = 0.10/(σ_daily·√365) |
| 4 | `01` caps | `EEEUSDT`'s scaled weight 0.1739 exceeds the 10% instrument cap and is capped to 0.10 with the excess in cash; every other instrument is below the cap; the realized gross 0.8160 < 0.98 so no gross scale is applied |
| 5 | `01` execution | the fill is at the 01:00 open, never at the signal price (the zero-latency alternative's notional differs); quantities are lot-rounded toward zero and fees are charged on filled notional only |
| 6 | `01` series | the first three days' gross P&L, funding (the 00:00 settlement of day 100 is excluded: the position did not exist), costs, equity and net return, with the [G p.17] identity holding every day |
| 7 | `02` ranking | the 30-day cumulative ranking at XD1/XD2/XD3 (21 names at XD1/XD2, including `WWWUSDT` at value exactly 0, and 15 at XD3); the PD5 id-ascending tie-break decides the rank-4/5 and the rank-17/18 boundaries and the rank-12/13 zero tie (`DDDUSDT` before `WWWUSDT`); the quintile legs follow |
| 8 | `02` legs | +0.5 to the top quintile and −0.5 to the bottom, equal within legs; 21 ranked → floor(21/5) = 4 per leg (the floor is pinned, E-PB5-7: ceil would give 5 and change the legs); XD3's 15 → 3 per leg < 4 → the rebalance is UNAVAILABLE |
| 9 | `02` sequence | the pretrade weights are drifted by the day's returns; turnover includes the entrant and the exit; the 1x/2x/3x costs and the no-cost variant |
| 10 | `03` condition | the trailing 168-hour sums: CD1 +6/10000 (open), CD2 −8/10000 (close), CD3 exactly 0 (not positive → no position); the settlement at exactly t−168h counts, the one at exactly t does NOT; including the latter flips the CD1 decision |
| 11 | `03` position | the matched lot-rounded quantity on both legs, the committed capital under PD16 v2 and under D99's deployed reading, both legs charged, and the D98 funding flows with the D86 alternatives |
| 12 | `04` benchmark | the lagged membership (an entrant and an exit, n unchanged), the equal-weighted daily returns (a quiet and a disrupted day), the membership lag's load-bearing effect on the second day, the benchmark book's turnover |
| 13 | `04` labels | "total crypto market" never appears in an expected label; a volume/liquidity sort is called a liquidity sort; the verdict label is `VENUE ADAPTATION` |
| 14 | `05` freeze | the manifest's required keys and shapes and `frozen_before_search: true`; the [G p.16] report field list and the [G p.20] packet fields are present as keys |
| 15 | every file | every number sits under a derivation; `decimal_is_exact` agrees with the fraction; the reason-code vocabulary is the [G p.7] set; the manifest covers the directory |

## 5. Independence and how the files were verified

`build_fixture.py` and `verify_oracle.py` are two separate implementations written by the fixture author
without reading `src/`. The oracle **re-derives from the raw CSVs**: it rebuilds every daily return from
two consecutive closes (not from the generator's step tables), recomputes the 90-return signals (both
readings), the 30-day means/variances/vols, the raw/normalised/scaled weights, the loadings, the
quadratic form, σ, k, the cap decisions (on the exact squared comparison), the final book and the realized
vol's two-term surd; it re-runs the lot rounding for every order at 200-digit precision; it recomputes
the three-day account (P&L, funding, costs, equity, identity) and the exposure series; it re-ranks the
xsmom universe, re-derives the legs, the pretrade drift, the turnover and the cost scenarios; it
re-derives the carry windows straight from `funding.csv` (including the 21-settlement counts, both
readings, the boundary probes and the leakage trap), the open/close (the matched quantity re-derived from
the CSV fills under the R-5 cost-reserve budget with `Decimal` ROUND_DOWN, plus the 0.5E budget-cover
assertions) and the funded window; it re-derives
the benchmark membership, returns and turnover, the BTC two-point return and the label assertions; and it
checks the encoding (derivations present, `decimal_is_exact` consistent with the denominator, the exact
decimals in the CSVs) and the manifest hashes. It prints `PB5 oracle: N checks, M failures` and
`RESULT: ALL AGREE` / `RESULT: DIFFER` (non-zero exit on DIFFER).

Fidelity note: the CSV closes are **exact** decimal strings (the world's prices are products of fractions
with denominators `2^a·5^b`), so nothing in the verification depends on rounding, and the oracle's
independently derived fractions equal the published ones exactly.

## 6. Escalations (expanded in `05_manifest_and_report.yaml`; nothing here is silently decided)

- **E-PB5-1** the flat instrument's zero vol: `DDDUSDT`'s 30-day vol is exactly 0, so `sign × inverse vol`
  divides by zero unless the zero signal is applied first. The fixture asserts a zero weight and a
  documented order; a builder must decide explicitly.
- **E-PB5-2** a gap inside a baseline window (PD22's skip vs PD3's eligibility). The fixture takes the
  universe as an input and encodes the PD22 reading; under the strict PD3 reading `HHHUSDT` leaves the
  universe and the benchmark membership changes.
- **E-PB5-3** two-term surds after a binding cap (no single-radical encoding exists); published as
  25-digit decimals with their exact forms.
- **E-PB5-4** the carry return denominator: PD16 v2's 1.15E vs D99's deployed capital (114,829.15 here).
- **E-PB5-5** "cumulative return": compounded vs arithmetic (the world makes both agree; both published).
- **E-PB5-6** the funding-sum reading: the rate sum vs the mark-weighted sum (both published; the
  decisions agree).
- **E-PB5-7** the quintile size when N is not a multiple of five: after the 2026-10-11 re-derivation the
  ranked count is N = 21 at XD1/XD2 (floor(21/5) = 4 per leg PINNED; ceil would give 5 and change the
  legs and the costs) and N = 15 at XD3 (3 under every reading).

Also on record: the spec file's SHA-256 captured in `05_manifest_and_report.yaml` is a RECORD of the
authoring-time `specs/crypto_spec.yaml` (FROZEN_v1), not an assertion — a later spec version changes it
and the run must record the new one ([G p.9]).

## 7. Re-derivation record (2026-10-11, independent fixture author)

The first release of this fixture set carried four defects (found by the PB5 builder; the D-row is the
orchestrator's); a fifth — the carry sizing — was re-derived after the controller re-adopted the accepted
PB3 reading as the frozen one (D119). The YAML/CSV files were REGENERATED by `build_fixture.py` and
re-verified by `verify_oracle.py`, which was extended with the pins named below; `MANIFEST.sha256` was
regenerated after the pass (`sha256sum -c --quiet MANIFEST.sha256` is clean).

1. **The cost rate.** Every `fee`, `trading_costs`, `cost_at_1x/2x/3x`, `entry_costs`/`exit_costs` and
   `cost_scenarios` value was charged at 100 bp per side instead of PD10's frozen **10 bp per side**
   (taker 5 bp + half-spread 2 bp + impact 3 bp; `costs.total_bp_per_side: 10` in `00_inputs.yaml`).
   Every such value was re-derived at 10 bp = 0.001 = 1/1000 of the filled notional (1x), with the 2x/3x
   variants as exact multiples; the dependent cash/equity/net-return numbers in `01`/`02`/`03` follow.
   The oracle now pins its rate against `00_inputs`' own parameter row.
2. **The realized annualized vol.** `01_trend.yaml`'s `final.realized_annualized_vol` published
   `8.066018886620685126417328` because the mixed capped × uncapped cross terms of the two-term surd
   carried the radicand 118990 in addition to the coefficient. Re-derived from the file's own final
   weights and covariance: `sqrt(w'Σw·365)` with `w'Σw = 21071293/856728000000 +
   31/7139400000·sqrt(118990)` gives the DECIMAL annualized volatility
   `0.09759048440246350564287194` (returns are decimals; D102's sqrt(365)). The oracle recomputes the
   surd from the CSV closes, asserts the decimal and the exact form, and asserts the value is in (0, 1).
3. **The xsmom universe.** `02_xsmom.yaml`'s XD1/XD2 `eligible_ids` had dropped `WWWUSDT`, which
   `00_inputs.yaml` declares eligible with a complete window, so the rankings were missing one name.
   `WWWUSDT` is now listed and ranked at value exactly 0 — XD1 rank 13, XD2 rank 14, immediately after
   `DDDUSDT` under the PD5 id-ascending tie-break — and never enters a leg; the quintile size stays
   floor(N/5) = 4 with N = 21. The oracle now cross-checks every decision's `eligible_ids` against
   `00_inputs` and pins the `WWWUSDT` entry. With N = 21, floor and ceil no longer agree, so E-PB5-7 now
   PINS the floor reading (ceil would give 5 and change the legs). While updating the rank-number prose,
   `02`'s XD1 boundary-tie note was also corrected: its rank numbers had shifted, and its participant
   names had been swapped relative to its own ranking data (BTCUSDT takes rank 17, EEEUSDT rank 18 and
   the last bottom-leg slot).
4. **The lot rounding of the negative quantities.** The seven negative `lot_rounded_qty` values in
   `01_trend.yaml` encoded the mathematical floor (away from zero: −3.8733 → −3.874, integer −3874),
   while PD9 freezes "rounded toward zero to the lot step" ("never over-trade": −3.8733 → −3.873,
   integer −3873), which `ledger/costs.lot_round_toward_zero` already implements. All seven values and
   every dependent number (filled notional, fee, the day-100 traded notional, the three-day
   gross P&L/funding/equity/net return, the cost scenarios, the zero-latency alternative and its
   difference) were re-derived by truncation toward zero, and the wording "floor toward zero" became
   "truncated toward zero". The oracle derives every lot quantity with ROUND_DOWN and asserts
   |q| ≤ |desired| for every order. (The final book's target weights — and therefore
   `realized_annualized_vol` — come from the capped/normalised weights, not from the lot-rounded
   quantities; the two are consistent with each other by construction.)

5. **The carry sizing (PB3's R-5 cost reserve; D119).** `03_carry_condition.yaml` sized each leg from the
   full `0.5E` — `min(50,000/spot_open, 50,000/perp_open)` floored toward zero to the lot step = `151/125`
   (1.208) — following the D99 decision text alone. The controller has since re-adopted the accepted PB3
   reading as the frozen one (**D119**): each leg is sized from `0.5E/(1+c)` with `c` = the PD10 per-side
   cost rate of the scenario (1x: 10 bp = 0.001), lot-rounded toward zero (PD9) to the lot step and
   matched at the smaller quantity, so a leg's filled notional plus its own per-side fee fits its `0.5E`
   budget ("the cost reserve makes the spot budget cover its own fee": PB3 `05_carry.yaml` R-5 sizes
   `floor_to_lot(0.5E/(1+c)/P)` = 1.189 at P = 42,000 and PB4 `04_stress.yaml` s1
   `floor((50,000/(1+0.001))/30,000)` = 1.665 — three artifacts, two independent authors). Here the
   unrounded target is `(50,000/1.001)/41,363.475890625` = `3200000000000/2649909719457` =
   1.20758831008617…, so the matched quantity moves **`151/125` (1.208) → `1207/1000` (1.207)** (the next
   lot, 1.208, would need 49,967.078875875 of notional against the 49,950.0499500500 reserved budget).
   Every dependent value is re-derived: both leg notionals (49,925.715399984375), the 1.3x collateral
   (64,903.4300199796875), the deployed committed capital (`114,924.2814145125` → `114,829.1454199640625`),
   the difference from `1.15E` (`-75.7185854875` → `-170.8545800359375`), `cash_left` (`-14,924.2814145125`
   → `-14,829.1454199640625`), the entry/exit costs (`99.85143079996875` / `100.5513893298765309375`), all
   three D98 funding flows and their D86 alternatives with their differences, the total funding
   (`-25.22257127150290621875`), both leg price P&Ls, the ledger `costs` and `net_to_equity`
   (`-725.88105970919162465625`); every q-linear value scales by exactly `1207/1208`. Unchanged: the
   condition, window, boundary and leakage probes, the prices, marks, rates and timestamps, and the `1.15E`
   design figure. The stale E-PB5-4 parenthetical (`114,999.54 vs 115,000.00`, wrong since the first
   release) now states the file's own deployed figure (`114,829.15 vs 115,000.00`). The oracle re-derives
   the quantity from the CSV closes under the reserved budget with `Decimal` ROUND_DOWN, asserts the
   `q·P·(1+c) ≤ 0.5E` cover on each leg, that one lot more would break it, and that the reserve moves the
   quantity on this world.

Everything else (signals, vols, weights, caps, the quadratic form, the xsmom legs and turnover, the carry
condition and window, the comparators and label block, the manifest/report shapes, the CSVs and the
inputs file except as listed) is unchanged by this pass; the carry *position* changed exactly as the
fifth entry above lists. One reading was found inconsistent and
is reported, NOT changed here: `04_comparators.yaml` builds the benchmark's two memberships from an
implicit day-109/day-110 eligible-set construction that excludes `WWWUSDT` from the day-110 set, while
`00_inputs.yaml`'s XD1 (day 110) lists it eligible; changing the benchmark would change its n and its
returns, so the block is left for the orchestrator's decision.
