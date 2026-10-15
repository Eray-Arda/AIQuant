# PB4 crypto cost-model / risk / stress hand-fixture schema (`schema_version: 1`)

Purpose: hand-calculated expected values for **PB4 — cost model, risk constraints and stress fixtures**
([G p.18, 19]) of Phase 0B, stored **before** any PB4 production code exists ([G p.8]). PB4 owns
`crypto/ledger/costs.py` and `crypto/ledger/risk.py` (plan PB4) and consumes the PB3 ledger conventions;
these fixtures start where the PB3 ledger's accounting ends: the **risk layer** (turnover/cost penalty,
caps and scaling) and the **stress set** ([G p.19]'s five scenarios), plus the class-(iii) same-hour
ordering PB3 delegated to PB4 (D99 E-1) and the PD13 v2 larger-ledger tolerance application.

Source of truth: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, pages 18 and
19 read in full (`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`), plus p.8, p.17;
`docs/plan_phase0b.md` (frozen, D82) PB4 and PD10, PD13 v2, PD16 v2, PD20, PD21, PD24, PD27, PD28;
`docs/decision_log.md` D82–D88 (D83 delay, D84 carry capital, D85 tolerance v2, D86 availability), D98
(settlement-mark venue convention) and D99 (E-1: class (iii) belongs to PB4); `specs/crypto_spec.yaml`
(authored against DRAFT_v1; now FROZEN_v3 -- the cited leaves are unchanged by the D105 freeze and the
v2 + v3 additive amendments; parameter paths cited per value). **No duplication of PB3**: per-fill 5+2+3 cost arithmetic,
lot rounding, min-notional drops, cancelled remainders, the class-(i)/(ii) orderings, the carry day and
the D86 one-millisecond pair are PB3's (`tests/fixtures/hand/pb3/`); PB4 fixtures apply those rules at
the portfolio/risk/stress layer only. All instruments are fictional, all prices synthetic, all instants
real UTC. The fixture author read no file under `src/`.

Files (SHA-256 of every file except the manifest itself is in `MANIFEST.sha256`):

| file | content |
|---|---|
| `SCHEMA.md` | this file: conventions, world, scenario map, readings (input parameters with alternatives), escalations |
| `bars.csv` | input trade bars: 6 perpetuals × 744 hourly bars, `instrument, open_time, close_time, open, high, low, close, volume, quote_volume`; `close_time` = last millisecond of the hour (D86) |
| `marks.csv` | the separate hourly mark series: `instrument, open_time, close_time, mark_open, mark_close`; flat within the hour |
| `spot_bars.csv` | the `AAAUSDT_SPOT` carry-leg series (no marks, no funding) |
| `funding.csv` | realized settlements: `instrument, calc_time, funding_interval_hours, rate` (decimal rates) |
| `instruments.yaml` | the 7 instrument metadata rows (lot step, tick, min notional, funding interval, multiplier 1, `instrument_id = <venue>:<SYMBOL>`) |
| `00_inputs.yaml` | generated world description: timeline, price/mark paths, volume series + the trailing-median hourly quote volumes with their multisets, funding schedule + the spike override, zero-volume windows, the input-parameter register (every assumption of section 4 with source and alternatives), scenario index |
| `01_turnover.yaml` | (A) turnover = Σ\|target − pretrade\|: the [G p.18] +10%→−10% two-asset case (0.40), entrant+exit, exit-only flat month, no-trade day; implied cost penalty at 1x/2x/3x |
| `02_risk_limits.yaml` | (B) b0 starting gross-1.0 book; b1 gross 1.10 → 0.98 (PD21 buffer); b2 instrument 12% → 10% (excess to cash); b3 leg 0.6 → 0.5 then the PD21 gross scale; b4 trend book (inverse-30d-vol → covariance scalar → caps AFTER scaling → realized exposure); b5 the 2×2 hand-covariance case (exact fractions; irrational sqrt steps marked with radicands) |
| `03_capacity_impact.yaml` | (C) participation cap 0.1% of the PD27 trailing 30-day median hourly quote volume (cap binds, partial fill, shortfall vs target); the [G p.18] impact sensitivity `Y·daily_vol·sqrt(order_notional/daily_volume)` for Y ∈ {0.5, 1, 2} with radicands; the liquidity-capped book's realized vs target holdings |
| `04_stress.yaml` | (D) the five [G p.19] stress scenarios, each a project scenario (never a frequency claim), losses inside equity: 30% overnight move on a short book with PD16 v2 collateral surviving and no spot transfer; mark/trade dislocation with the marking sensitivity; negative funding spike (10× typical magnitude, signed); untradeable held asset (order refused, stale flag, re-entry listed); stablecoin collateral depeg (PD28/PD12 both figures + currency limitation) |
| `05_delay_volume.yaml` | (E) the PD20 +1-bar delay variant recomputed on the pb4 capacity rebalance; the halved-volume case (median and cap halve) |
| `06_ordering_iii.yaml` | (F) class-(iii) same-hour liquidation-check vs target-change ordering, BOTH orderings' equity at every event, the buffer rules as stated inputs, label "liquidation realism limited" (D99 E-1) |
| `07_tolerance_application.yaml` | (G) a 12-event larger ledger under PD13 v2: per-event bound `max($0.01, 2 × lot-step notional)`, Σ capped at 1 bp × mean equity, largest residual published; a passing stream, a cap-failing stream, and an unexplained residual that blocks |
| `build_fixture.py` | the generator (exact `Fraction` arithmetic) that computed every CSV and 01–07 |
| `verify_oracle.py` | INDEPENDENT re-derivation (stdlib + PyYAML + fractions + decimal; imports no project code and nothing from the generator): recomputes every published number from the raw CSVs and the declared inputs. `python3 verify_oracle.py` (exit 0 = ALL AGREE) |

Run `sha256sum -c MANIFEST.sha256` inside this directory. Fixtures are generated once and never edited by
hand to make a test pass; a suspected defect goes back to the fixture author for a documented
re-derivation.

## 1. Encoding rules

- UTF-8 YAML, safe subset; instants are quoted `"YYYY-MM-DDTHH:MM:SS.mmmZ"` strings (never datetime
  objects). CSV line endings LF.
- **Numbers.** Every computed value is `{fraction, decimal, decimal_is_exact, derivation}` (exact reduced
  fraction; `decimal` exact when `decimal_is_exact`, else rounded to 15 significant digits) — the house
  rule of pb2/pb3, including the >200-character `{decimal, fraction_digest, fraction_chars}` form.
- **Irrational results (PB4 addition).** Where a square root is irrational the number is
  `{radical: {coefficient: "a/b", radicand: "c/d"}, decimal: "<25 significant digits>",
  decimal_is_exact: false, derivation}` and means `(a/b)·sqrt(c/d)` with `c/d > 0` exact and in lowest
  terms; the published 25-digit decimal is the true value of `coefficient × sqrt(radicand)`, and the
  derivation marks which steps were exact (Fractions) and which step introduced the root. The verifier
  recomputes the radicand exactly and the decimal from it. A number that is an exact fraction TIMES an
  irrational root is never silently rounded into a fraction.
- **Derivations.** Every number carries a `derivation:` string with the arithmetic step by step.
- **Missing is never zero.** The [G p.7] reason-code vocabulary is the only one for blocked/missing
  values; a refused order, a zero position and a dropped order are distinct facts.

## 2. The world

- 31 UTC days, 2026-07-31T00:00:00.000Z .. 2026-08-30T23:59:59.999Z = 744 hourly bars; `close_time` is
  the last millisecond (D86); a bar is available at `t` iff `close_time < t` (PD6/D86). The 30-completed-
  day (720-hour) PD27 participation window ending at the 2026-08-30T00:00:00.000Z decision is complete.
- Instruments: `AAAUSDT` (workhorse: 30% one-day adverse move at 2026-08-30T00:00Z, 30,000→39,000; the
  trade/mark dislocation at 2026-08-08T00:00Z: trade 29,000 vs mark 32,000; trend/covariance asset A),
  `BBBUSDT` (second price asset; covariance asset B; short side of the 50/50 book), `CCCUSDT` (flat
  120.00 then 126.00 from 2026-08-30T02:00Z; participation-capped order; untradeable window
  2026-08-28T01:00..06:59.999Z), `DDDUSDT` (cheap coin, lot step 1: funding spike at 2026-08-30T00:00Z
  with rate −0.003, the funding file's only override), `EEEUSDT` (price 2.50→2.40 at 2026-08-09T04:00Z;
  class-(iii) ordering instrument), `FFFUSDC` (USDC-margined: depeg collateral scenario), `AAAUSDT_SPOT`
  (carry spot leg: 30,000 → 39,000 with the perp).
- Funding: 8h at 00/08/16 UTC (EEE 4h at 00/04/08/12/16/20); typical rates in `00_inputs.yaml`; signed
  per [G p.17] (`charged = q·M·f`, positive = paid away, settlement mark = the venue convention of D98).
- No outage / termination / late publication in this world (PB3's E-5); the zero-volume windows are
  `no_trade` blocks, never zero-filled capacity.

## 3. Scenario map (brief A–G → files)

| brief | file | what is asserted |
|---|---|---|
| A | 01 | Σ\|target − pretrade\| arithmetic per case; the implied 1x/2x/3x cost penalty on PD21 equity |
| B | 02 | the frozen order: scale to PD21 gross ≤ 0.98, instrument 10% cap (excess to cash), leg 0.6→0.5, trend inverse-vol → covariance scalar → caps after scaling → realized exposure; every intermediate gross/net published |
| C | 03 | participation cap vs PD27 median; `Y·daily_vol·sqrt(order_notional/daily_volume)`; partial fill shortfall |
| D | 04 | five scenarios, equity at every event, losses inside equity; each labeled project stress scenario, not a frequency claim |
| E | 05 | PD20 +1-bar delay recompute; halved volume recompute |
| F | 06 | class-(iii) both orderings, equity difference, buffer rule as input parameter, "liquidation realism limited" |
| G | 07 | PD13 v2 per-event bound, materiality cap, largest residual; pass / fail-cap / unexplained-blocks |

## 4. Readings assumed as INPUT PARAMETERS (escalation list; nothing here is decided by this fixture)

Every reading below is an input of the fixture world, **not** a spec law. Alternatives are listed; the
controller must confirm or freeze each (plan rule 2: no invented numbers). Parameters already frozen in
`specs/crypto_spec.yaml` are cited by path and NOT re-decided here.

1. **R-cost** `costs.*` (PD10): 5 bp fee + 2 bp half-spread + 3 bp slippage = 10 bp per side at 1x/2x/3x.
   The turnover cost penalty applies the 10 bp to the full turnover (both entries and exits), matching
   [G p.18]'s "fractions of fill notional" over Σ|Δw| of notional.
2. **R-gross** `risk.target_gross_exposure_max` 0.98, `cash_buffer_fraction` 0.02 (PD21): a candidate
   book above 0.98 is scaled multiplicatively to exactly 0.98; the starting book at exactly 1.0 is the
   brief's starting state and is flagged as breaching the PD21 buffer target ([G p.19]'s 1.0 hard cap is
   the outer bound).
3. **R-caps-order**: caps are applied AFTER scaling ([G p.19] verbatim). The fixture's frozen order is
   (a) inverse-vol raw weights, (b) vol-target scalar, (c) leg cap 0.5/side, (d) instrument cap 0.10,
   (e) final gross scale to ≤0.98. Alternatives: instrument cap before leg cap; excess redistribution
   (the fixture keeps excess in cash per [G p.19] "unallocated weight remains cash").
4. **R-scalar**: the 10% annualized target (PD11) is applied as `k = 0.10 / (σ_daily(w)·sqrt(365))`
   with `σ_daily(w) = sqrt(wᵀΣw)`, Σ from the trailing 30 completed daily returns (one-day lag), the
   plain (population, n=30) estimator, and the √365 annualization of `baselines.baseline_annualization`
   (the spec leaves the volatility annualization to the descriptive convention). Alternatives: n−1
   estimator; ×√252 or ×√365 scaling. The scaled weights are published in radical form (section 1).
5. **R-median**: the PD27 window is the 30 completed days ending at the decision instant; the median
   rule is `eligibility.median_rule` (mean of two middle values, PD4); the participation cap uses the
   quote-volume median (price × base volume), consistent units.
6. **R-impact**: `capacity.impact_model` [G p.18] — the fixture case declares a large order (notional
   8,000,000 USD) against daily volume 1,000,000,000 USD and daily vol 3%, as the scenario-coefficient
   exercise the [G p.18] sensitivity describes; Y ∈ {0.5, 1, 2} are the spec's `impact_scenario_
   coefficients_Y`. The result is a fraction of fill notional, reported in bp.
7. **R-margin** (PD8; the class-(iii) numeric model): maintenance fraction `mm = 1/80 = 0.0125` of the
   position notional at the hour's mark; liquidation closes the whole position to flat at the hour's mark
   and pays the standard 10 bp cost; the check is `equity < mm × |q| × mark` on the position held at the
   check instant. Label "liquidation realism limited". Alternatives: mm 0.05 (conservative), 0.005
   (venue-like BTC tier), partial liquidation to the maintenance level, no forced-close cost.
8. **R-carry-stress** (PD16 v2/D84): spot 0.5E, perp short 0.5E matched at the smaller lot-rounded
   quantity (PB3 R-5), collateral 0.65E held separately, never netted; the 30% move asserts collateral
   survival (margin surplus > 0 under R-margin) and NO transfer from the spot account; both the isolated
   short leg and the combined book are reported.
9. **R-delay** (PD20/D83): baseline fill = the open of the bar opening 1 hour after the decision; the
   stress variant = 2 hours after. The delay fixture recomputes the same order under the stress instant.
10. **R-depeg** (PD12/PD28): the depeg factor 0.95 is a declared scenario input (alternatives 0.99,
    0.90); both figures (at par and marked down) are reported with the currency limitation; no FX
    series is acquired.
11. **R-tolerance** (PD13 v2/D85): per-event bound `max(0.01, 2 × lot_step × price_at_event)`;
    materiality cap `1 bp × mean equity` over the ledger's events; a residual is explainable ONLY at an
    event flagged as a rounding event (a fill); an unexplained residual blocks promotion regardless of
    totals. Small fixtures ($0.01 flat) are PB3's; this file is the larger-ledger application.

## 5. Escalations (unresolved; the fixture does not decide them)

- **E-1 (this set): the PD13 v2 "rounding event" definition.** D85 binds an unexplained residual to "a
  rounding event" without defining the flag; the fixture's 07 file flags the fill events explicitly and
  asserts the block; the risk layer must publish that flag. Alternate reading: any event that changes
  holdings counts.
- **E-2: the caps order (R-caps-order).** [G p.19] orders scaling before caps but does not order the leg,
  instrument and gross caps among themselves or state whether capped excess is redistributed. The
  fixture keeps excess in cash and publishes every intermediate book so any re-ordering can be re-checked
  without regenerating the inputs.
- **E-3: the volatility-target annualization and estimator (R-scalar).** √365 with the population
  estimator is assumed; the numbers for √252 / n−1 are not published but the exact inputs (the 30 daily
  return series) are, so the alternative is a two-line recompute.
- **E-4: the class-(iii) margin model (R-margin).** PB3's E-1 moved the class into PB4, but no numeric
  margin rule exists in `crypto_spec.yaml` (`risk.margin_rules` is a sentence). The fixture freezes
  mm = 1/80 as an INPUT with alternatives; the controller should freeze a value before PB4 code.
- **E-5: liquidation price assumption.** Liquidations execute at the hour's mark; the class-(iii) fill
  uses the PD20 bar open, numerically equal here (mark = flat series). A real engine needs a stated
  liquidation price rule.
- **E-6: the funding-spike shape.** [G p.18] forbids multiplying signed funding by two and asks for a
  "separately adverse funding scenario that increases payments or reduces receipts"; the fixture uses a
  single settlement at 10× the typical magnitude with sign flipped for a receiver. Sustained spikes or
  interval changes are not fixtured.
- **E-7: no monthly turnover aggregation.** The brief's "flat month" is fixtured as the exit-only month
  case; a calendar month definition for the report is PB5's report field, not fixtured here.
