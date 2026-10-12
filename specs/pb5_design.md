# PB5 design — the three fixed crypto baselines, the venue return benchmark and the baseline report

Status: **BUILD** (PB5, plan_phase0b section 6 PB5; [G p.16] with [G p.15, 19, 20, 9, 34, 36]).
Authority: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (v1.0, 4 Oct 2026,
39 pp.) over everything else; plan `docs/plan_phase0b.md` (FROZEN 2026-10-11, D82); decisions
D82–D88, D98, D99, D102, D109, D110, D112, D113(b); frozen spec `specs/crypto_spec.yaml`
(`FROZEN_v2`, D110) — parameter paths cited per rule; fixtures `tests/fixtures/hand/pb5/`
(accepted, D109) are the frozen expected values.

This document is written **before** the code and lists, for every provision, where it is satisfied
(section 10 is the plan-conformance table the PB6 record cites).

---

## 1. Scope

In scope: the three fixed, deterministic crypto baselines (time-series trend, cross-sectional
momentum, funding carry), the equal-weight **venue return benchmark** with lagged membership, the
BTC buy-and-hold and cash comparators, the [G p.16] baseline report and the [G p.16] **freeze**
manifest, plus the real-data entry point behind `make crypto-baselines`.

Out of scope (unchanged, plan section 11): any strategy search or selection, any window selection
([G p.16] "without selecting the most flattering window"), inverse contracts, a second venue, the
spot-only fallback branch (PD29 fires only on its measurable trigger; the branch is not built), and
the "total crypto market return" label ([G p.15] forbids it).

The baselines are **fixed rules**, not candidates: they are frozen (spec hash + code commit) before
any agent search exists ([G p.16]) and every later comparison uses their exact frozen versions.

## 2. Data contracts

All values are exact: `Fraction` where the algebra permits, `aiquant.crypto.ledger.radical.Radical`
for a kept square root, and the ledger's `Weight = Fraction | Radical` where the two mix. Nothing in
this package is a float on a decision path (D53's exact-path rule carried into crypto).

### 2.1 Inputs (`panels.py`)

| type | fields (units in the name) | source |
|---|---|---|
| `DailyBar` | `instrument_id`, `day_utc: date`, `close_usd: Fraction`, `quote_volume_usd: Fraction`, `hours_present: int`, `usable: bool`, `reason: str \| None` | derived per PD2/PD23 (24/24 hours and a positive close); unavailable bars carry a [G p.7] reason code, never a zero |
| `HourlyBar` | `instrument_id`, `open_time_utc: datetime`, `close_time_utc: datetime`, `open_usd`, `close_usd`, `quote_volume_usd` | the PD20 fill bars; the mark read uses `open_usd` (D98) |
| `FundingRow` | `instrument_id`, `calc_time_utc: datetime`, `interval_hours: int`, `rate_decimal: Fraction` | realized settlements only ([G p.13]); the settlement mark is looked up from the mark series, never stored on the row |
| `InstrumentTerms` | `instrument_id`, `symbol`, `lot_step`, `min_notional_usd`, `is_spot`, `funding_interval_hours` | PB2's metadata (the pb5 fixture's `instruments.yaml`); `is_spot` separates the carry's two legs |
| `BaselineInputs` | `daily_bars`, `hourly_bars`, `funding`, `terms`, `eligibility: Mapping[date, tuple[str, ...]]`, `parameters` | `eligibility` is the **PB2 ledger's output** at each 00:00 UTC decision (R-1: the baselines never re-decide eligibility) |
| `BaselineParameters` | `starting_equity_usd`, `trend_lookback_days`, `trend_vol_window_days`, `xsmom_lookback_days`, `xsmom_min_per_leg`, `carry_window_hours`, `carry_spot_fraction`, `carry_collateral_multiple`, `xsmom_top_leg_weight`, `xsmom_bottom_leg_weight`, `leverage_within_levels_only`, `trend_target_annualized`, `annualization_years=365`, `precision` | `BaselineParameters.from_spec(spec)` reads only frozen-spec paths (table in section 3) |

`BaselineInputs` refuses an input whose `eligibility` day is not 00:00-aligned, whose daily bar has
`hours_present > 24` or a non-positive close marked usable, or whose funding times repeat.

### 2.2 The window rule (PD6/D86/PD22)

* A daily bar of day `d` is **available at the 00:00 UTC decision of day k** iff `d <= k-1` (its
  `close_time` is `d 23:59:59.999Z`, strictly before the decision instant — D86).
* `trailing_returns(panel, instrument_id, decision_day, n)` returns the `n` daily close-to-close
  returns of days `(decision_day - n) .. (decision_day - 1)` (requiring the `n+1` closes of days
  `(decision_day - n - 1) .. (decision_day - 1)`), or **None** when any slot is missing, unusable or
  pre-listing. `None` means SKIPPED for that decision, never ineligible (PD22, E-PB5-2).
* A usable bar whose hourly volume sums to zero is stale with reason `no_trade` and its return is a
  **genuine zero** (PD23; the 0A D64 reading).
* Missing is never zero: every absent slot carries a [G p.7] reason code in the skip record.

### 2.3 Target-weight precision (D113(b))

Production target weights are computed with exact arithmetic where the algebra permits and rounded
to **12 significant decimal digits** (`PRODUCTION_SIGNIFICANT_DIGITS = 12`, a declared engineering
precision) **before quantity sizing**; the fixture oracle keeps exact values
(`TargetPrecision.exact()`), and **every record states the precision it used**
(`precision.text`). The rounding applies to the weight handed to the sizer, never to a published
exact fraction; a record published after quantity sizing carries both (the exact weight and the
sized decimal). Rationale recorded with the reading: lot rounding dominates the effect, and the
exact-surd algebra holds one radicand only. The report header names the precision
(`report.header.precision`).

## 3. The frozen parameters (each with its spec path)

| parameter | path | value |
|---|---|---|
| starting equity | `risk.starting_equity_usd` | 100000 |
| gross target (2 % buffer) | `risk.target_gross_exposure_max` | 0.98 |
| instrument cap | `risk.instrument_weight_max` | 0.10 |
| cross-sectional leg | `risk.cross_sectional_long_short` | ±0.5 per side |
| trend lookback | `baselines.trend_lookback_days` | 90 returns (91 closes) |
| trend vol / covariance window | `risk.trend_volatility_covariance_window_days` | 30 (population n, √365 per D102) |
| vol target | `risk.trend_volatility_target_annualized` | 0.10 |
| xsmom lookback | `baselines.xsmom_lookback_days` | 30 returns (31 closes) |
| xsmom legs | `baselines.xsmom_leg_weights` | +0.5 / −0.5, equal within legs |
| xsmom min per leg | `baselines.xsmom_min_instruments_per_leg` | 4 (else rebalance UNAVAILABLE) |
| cost scenario | `costs.total_bp_per_side`, `costs.taker_fee_bp_per_side`, `costs.half_spread_bp_per_side`, `costs.slippage_impact_bp_per_side`, `costs.cost_scenario_multipliers` | 10 (5+2+3) bp/side at 1x/2x/3x |
| carry condition window | `baselines.carry_condition_window_hours` | 168 completed hours, settlements strictly before the decision |
| carry legs | `risk.carry_spot_leg_notional`, `risk.carry_perpetual_short_notional`, `risk.carry_derivative_collateral`, `risk.carry_total_committed_capital` | 0.5E / 0.5E / 0.65E / 1.15E |
| carry denominator | `risk.carry_return_denominator` | total committed capital 1.15E |
| fill instant | `accounting.baseline_fill_instant`, `accounting.no_fill_at_the_signal_price` | the open of the bar opening 1 h after the decision |
| annualization | `baselines.baseline_annualization` | daily mean × 365 |
| benchmark membership | `comparators.venue_benchmark_membership` | eligible set of the preceding decision, equal weight |
| reason codes | `missing_data.reason_codes` | the [G p.7] vocabulary |

`BaselineParameters.from_spec` refuses a spec that is not the loader's frozen status (it calls
`aiquant.crypto.spec.load_frozen_crypto_spec`) and records the spec path, status and canonical hash.

## 4. Module map and rules

### 4.1 `trend.py` — Baseline 1 ([G p.16], PD22, PD11)

1. **Signal**: for every eligible instrument at the decision, the trailing **90** daily
   close-to-close returns of days `(day-90)..(day-1)`; the sign is `+1` when the **compounded**
   cumulative return is positive, `-1` when negative, and `0` **flat at exactly zero** ([G p.16]).
   The arithmetic sum is published beside it as a labelled alternative (E-PB5-5); the world makes
   both agree in sign and both are recorded.
2. **Warm-up**: 90 returns need 91 closes; an instrument with fewer, or with any gap/outage inside
   the window, is `SKIPPED_INCOMPLETE_WINDOW` for that decision and stays in the benchmark universe
   (PD22, R-1).
3. **Sizing vol**: the population (n = 30) standard deviation of the trailing 30 daily returns
   (days `(day-30)..(day-1)`), exact as a `Radical` (D102).
4. **Construction**: `risk.trend_book(signs, returns, limits, target_annualized=0.10,
   covariance_window=30)` — raw weights `sign/vol` → proportional normalisation to gross 0.98 →
   the lagged population covariance of the same window → the vol-target scalar
   `k = 0.10/(σ_daily·√365)` → **caps after scaling** (instrument → leg → gross, excess to cash,
   never redistributed; D102/PB4's `apply_caps`, CAPS_ORDER).
   A zero-vol instrument whose signal is exactly 0 gets weight 0 and never divides (E-PB5-1:
   `inverse_vol_weights` returns 0 for sign 0 before any inverse). Any other zero-vol case refuses.
5. **Execution (PD20/D83)**: the fill instant is the open of the hourly bar opening **1 h after**
   the decision; the decision price is the previous day's close and the two are published side by
   side so "no fill at the signal price" is observable. Per order: `desired_q = w·E/f` at the
   declared precision (E = the **equity at the fill**, the once-daily rebalance's current equity),
   the **PD27 participation cap** (`|order| <= 0.1 % x the trailing 720-completed-hour median hourly
   quote volume at the decision`, [G p.18]; a capped order fills what the cap allows and the
   remainder is cancelled, PD24; an instrument whose median is **not sourced** has its order
   **refused**, never filled uncapped), lot-rounded **toward zero** to the lot step (PD9), minimum
   notional tested **after** rounding, a dropped residual below the minimum, fees on **filled**
   notional only. The order machinery mirrors the ledger's own pipeline semantics
   (`reference.size_order`: `dq = (w·E − q_now·P)/P`, participation cap at the decision, lot floor,
   min-notional after rounding) for a later rebalance in the same world. The fixture world declares
   no trailing hourly volume series (its SCHEMA's constant-volume ``participation_cap_test`` checks
   the cap by inspection), so no cap is applied there and no frozen value moves.
6. **Account series**: per day, `gross_pnl = Σ q_i·(P_t − P_{t−1})` on the trade closes,
   `funding = Σ over settlement hours of q_i·M_i·f_i` (positive = paid away; the mark is the
   position's mark at the settlement hour, D98; `−q·M·f` is the cash flow, [G p.17]),
   `trading_costs` (0.10 bp × filled notional × scenario multiplier), `equity_end = equity_start +
   gross_pnl − funding − trading_costs`, and `daily_net_return = Δequity / 1.0` on the constant
   PD16/PD22 trend denominator with the PD21 buffer disclosed (R-9). `net_exposure`/`gross_exposure`
   are `Σ q_i·P_i` and `Σ |q_i·P_i|` at the day's close ([G p.19] realized exposure reported).
   The **1x/2x/3x** scenarios recompute the whole series end to end ([G p.16]).
7. The **no-cost variant** is retained for arithmetic comparison ([G p.16]) as a labelled output:
   the same book with **neither execution costs nor funding** (the ratified E9 reading), computed on
   its own end-to-end equity path.
8. **The real-data path drives this same core.** The decision-day driver composes exactly these
   primitives: the book and `trend_execution` at each decision, the **carried book** marked from its
   close into the next PD20 fill (`carry_into_fill`: the pre-fill P&L ``Σ q·(open(D) − close(D−1))``
   and the settlements due at or before that fill, charged on the position held), and the day's
   post-fill record from `trend_account`; every record closes the [G p.17] identity and the equity
   path it publishes reconciles with its own P&L flows. A decision whose book refuses (no complete
   window, fewer than two instruments, a zero volatility with a non-zero sign) **refuses the run**;
   it is never a silent carry-forward.

### 4.2 `xsmom.py` — Baseline 2 ([G p.16], PD5, PD22)

1. **Signal**: the trailing **30** completed daily returns, **compounded** (E-PB5-5, primary; the
   arithmetic sum published as the labelled alternative); 31 closes required; an incomplete window
   skips the instrument (PD22), which stays in the benchmark universe.
2. **Rank**: descending cumulative return; ties broken by **instrument id ascending** (code point,
   PD5), the cut applied after the tie-break. The ranking is exact (`Fraction`).
3. **Legs**: `floor(0.2·N)` per leg (E-PB5-7, the D32 analogue), `N` = ranked count; `+0.5` to the
   top leg and `−0.5` to the bottom leg, **equal within legs**; `min 4` per leg or the rebalance is
   **UNAVAILABLE** for that decision (no new target; existing holdings are reported separately —
   PB2's min-20 suspension fixture owns the existing-holdings question).
4. **Sequence**: once-daily rebalance; the pre-trade weights are the previous book drifted by the
   day's returns (`w_i(1+r_i)/growth`, entrants have no pre-trade weight, an exit is still held);
   turnover = `Σ|target − pre-trade|` over the union (entrants and exits included, [G p.18]) on the
   **pre-trade equity** denominator — the equity **at the trade**, after the marked day's P&L (D102)
   — and the funding is charged on the book held over the interval `(previous decision, this
   decision]` at the equity the book was established with: a settlement at exactly the previous
   decision instant settled on the older book and was charged by the previous record, while one at
   exactly this decision's instant is charged here ([G p.17]'s settle-before-fill order). The
   **net** output deducts fees **and funding**, the **no-cost** output (neither) is retained
   ([G p.16]). A **suspended** decision (fewer than `min_per_leg` per leg) produces no new target:
   the previous book stands, nothing is traded and no turnover is charged (a liquidation would
   substitute the intended weight 0, which PD24 forbids); the record is flagged.
5. Label: "a project adaptation, not an exact Liu–Tsyvinski–Wu claim" ([G p.16]); never the LTW
   size factor ([G p.15]).

### 4.3 `carry.py` — Baseline 3 ([G p.16], PD16 v2/D84, PD19, D98, D99)

1. **Condition** ([G p.16], PD19): the trailing **168 completed hours** ending at the decision,
   i.e. settlements with `instant − 168 h <= calc_time < instant` (**strictly** before the decision;
   the left edge counts). The primary reading is the sum of realized **rates**; the mark-weighted
   sum `Σ M·f` is published as a labelled alternative (E-PB5-6). `condition_met = sum > 0`: exactly
   zero is NOT positive. The condition forecasts nothing ([G p.16]): only settlements already
   observed enter, and a settlement at or after the decision instant never changes it (the leakage
   trap).
2. **Open** (D99 E-2 as re-read by **D119**: the cost reserve is the frozen reading; pb3's
   `05_carry.yaml` R-5 and pb4's `04_stress.yaml` s1 pin the same arithmetic): each leg is sized
   from `0.5E/(1 + c)` (`c` = the declared per-side cost rate, 10 bp) at the PD20 fill-bar opens,
   lot-rounded toward zero, and the traded quantity is `q = min(spot_leg, perp_leg)`, held on
   **both** legs (spot long `+q`, perp short `−q`); the unallocated lot remainder stays cash; both
   legs are charged 10 bp of their filled notional; the collateral reserved is `1.3·q·perp_ref`
   held separately and never netted; the deployed committed capital is `q·spot_ref + 1.3·q·perp_ref`
   and the PD16 v2 **design** capital is 1.15E. The **perpetual leg's** order is capped by PD27
   (`0.1 % x` the trailing median hourly quote volume, matched down symmetrically; the spot leg
   carries no cap — the perpetual archive does not price spot volume, the same reading as
   `reference.size_order`), and an unsourced median refuses the open. **The return denominator is
   1.15E** (PD16 v2/D84): it is
   stated in the report and identical across returns, Sharpe, drawdown and turnover ([G p.9]); the
   deployed figure is reported beside it (E-PB5-4).
3. **Payments** ([G p.17], D98): every settlement strictly inside the holding window is charged on
   the position actually held, at the venue settlement mark — the **open** of the hourly mark bar
   whose `open_time` equals the settlement time floored to the hour; the superseded D86
   close-of-previous-bar reading is published as a labelled alternative per settlement.
4. **Close**: the condition turning negative (or exactly zero) closes both legs at the next PD20
   fill instant with both legs charged; the **basis change** and a **failed hedge** both flow
   through the ledger ([G p.16]): a leg that cannot execute leaves the residual position reported
   and never silently substituted.
5. Framing: financing and limits to arbitrage, **not** a constant yield ([G p.16]; [G p.3] C4 —
   record actual funding events and the capital committed to both legs). This world's basis move can
   make the pair lose money and the report says so.

### 4.4 `venue_benchmark.py` — the comparators ([G p.15], PD18)

1. **Membership**: the eligible set as of the **preceding** 00:00 UTC decision (one-decision lag,
   PD18), equal weight `1/n` within it. An instrument a baseline skips for an incomplete signal
   window **stays** in the membership (PD22). A membership change between two comparison instants
   is published (entrants/exits).
2. **Returns**: the equal-weighted average of the members' one-day returns at each comparison
   instant, with the per-member contributions so they sum to the benchmark return ([G p.15]
   implementation check); the lag is load-bearing and the fixture's disrupted day proves it.
3. **Turnover**: `Σ|target − pre-trade|` over the union with the pre-trade weights drifted by the
   day's returns ([G p.18]).
4. **BTC buy-and-hold**: a two-point price computation from the information instant to the valuation
   instant, no costs, no funding ([G p.15]); the delivered report carries it (and the cash series)
   in its own ``comparators`` block, on both the fixture and the real path, so the comparator is
   never dead code.
5. **Cash**: a zero-yield series ([G p.15, 19] — no Treasury yield on collateral by default), carried
   beside the BTC comparator with its days and cumulative return.
6. **Labels**: never the string "total crypto market" (asserted absent), the permitted label is the
   equal-weight venue return benchmark with one-decision-lagged membership, carries venue, sample
   and spec version; a low-minus-high volume sort is a **liquidity sort**, never the LTW size factor;
   the verdict label is `VENUE ADAPTATION`; exact LTW replication LIMITED ([G p.15]).

### 4.5 `report.py` — the baseline report and the freeze ([G p.16, 20, 9]; [G p.34])

Header: spec path/status/sha256/canonical-json sha256, code commit (full + short),
``data_snapshots`` (the kline/funding/mark manifest paths, sha256s and the snapshot ids they cover;
the PB2 membership log's sha256, row/decision/instrument counts; the exchangeInfo path, sha256 and
WP1 snapshot id — design section 4.5's identity block, so PB6 traces a verdict to the exact inputs),
the fill convention, the **precision statement**, annualization convention, cost scenario label,
venue, sample dates, the exception list, and the verdict label.

Per baseline ([G p.16]): daily net account return, gross P&L, funding, trading costs (by component:
fee/half-spread/impact), exposure `{gross, net}`, turnover, drawdown, **missing-data decisions**
(`{day, instrument_id, reason_code}` with the [G p.7] vocabulary), eligible count, and the
**1x/2x/3x** cost scenarios — each computed end to end, with no headline selecting a window.

Packet fields ([G p.20], those that apply to fixed baselines): cumulative equity (the **account's
own equity path** — every source publishes its ``equity_usd`` and the source constructor refuses one
that does not reconcile with its own P&L flows, so a compounded constant-denominator arithmetic
series is never presented as account equity; the [G p.16] R-9 series stays published, labelled),
maximum drawdown and duration, worst day/week, daily mean and standard deviation (from the account-
relative daily returns), **Sharpe with its uncertainty**
(annualised mean / annualised sd with the standard error of the mean and `n_days`), **monthly return
panels**, **long-only and short-only contributions**, gross and net exposure, costs by component,
funding contribution, instrument concentration.

Every metric names its **denominator**: carry on the committed capital (1.15E, PD16 v2), xsmom on
1.0 starting equity, trend on 1.0 with the PD21 buffer disclosed, the benchmark on 1.0 ([G p.9]).

The **freeze** (`BaselineFreeze`): `spec_path`, `spec_status`, `spec_file_sha256`,
`spec_canonical_json_sha256`, `code_commit`, `code_commit_short`, `frozen_at_utc`,
`frozen_before_search: true`, `baselines` (one entry per baseline with its module path and the
canonical hash of its outputs on the fixture world), `cost_scenario_label`,
`annualization_convention`, `denominators` — the required key set of
`tests/fixtures/hand/pb5/05_manifest_and_report.yaml` — plus an additive ``data_snapshots`` block
(the same identities as the header) whenever the run knows its inputs (the fixture path records its
own MANIFEST.sha256). The CLI prints it on every run and
`--freeze` writes `reports/pb5/baseline_freeze.json`. `frozen_at_utc` is the run's own clock; two
runs of the same commit differ only in that field, so the **hash of the baselines' own outputs** (not
of the manifest) is the reproducibility anchor.

Storage discipline ([G p.32]): committed outputs are `reports/pb5/baselines.{json,md}` (aggregates)
and `reports/pb5/baseline_freeze.json`; per-day per-instrument detail goes to the gitignored
`data/reports/pb5/`. The committed files stay inside the guard's 10 MiB
(`tests/unit/test_repo_hygiene.py`).

### 4.6 `baselines_cli.py`

* **Default (real data)**: loads the frozen spec; reads the PB2 universe from the membership log
  (`data/reports/pb2/membership_log.jsonl.gz`, the `universe_member` rows written by
  `aiquant.crypto.universe_audit` — R-1: the baselines rank and trade the PB2 universe and never
  re-decide it); **streams** the PB1 archive — only the universe's instruments (plus the two carry
  arms) are materialised, klines → daily bars and the PD20 fill bars, fundingRate → realized
  settlements, markPriceKlines → the settlement marks **only** at the hours a settlement read can
  touch, and the hourly quote volumes feed the PD27 rolling median window (720 completed hours) as
  a per-instrument streaming median, never a stored series — and writes
  `reports/pb5/baselines.{json,md}` plus the gitignored detail rows; prints the freeze manifest.
  The measured peak on the synthetic archive slice is asserted by
  `tests/unit/crypto/test_pb5_realdata.py` and the run's header publishes the loaded row counts, so
  a regression to a materialising reader fails loudly. The real run refuses on an unbuildable book
  or an unsourced participation median (never an uncapped fill).
* **`--fixture pb5`**: the fixture world's **inputs only** replay through the same production API,
  with the manifest guard and the frozen-spec refusal; prints one SHA-256 for the report.
* **`--freeze`**: additionally writes `reports/pb5/baseline_freeze.json` ([G p.16]: saved before any
  agent search).
* **Span boundary and provenance sidecar (classes 11-12)**: the real path trims the log's days to
  the archive-provable span and records the boundary in the header's `decision_span` note (absent
  when nothing is excluded, so the fixture bytes never move), and every real run publishes
  `data/reports/pb5/mark_provenance.jsonl.gz` (gitignored) - the per-record held-position marks of
  classes 8-10. A `--fixture` run writes no sidecar and adds no header key.
* Exit 0 only if the manifest is intact, the spec is frozen, and two computations of the same inputs
  agree.

## 5. Invariants (asserted by tests)

1. A row/bias: `sum|w| = 0.98` before the scalar; after the scalar and the caps the realized gross is
   ≤ 0.98 and the instrument cap holds, with the excess in cash (never redistributed).
2. The trend book's net is not required to be zero (neither is the benchmark's) and dollar
   neutrality is never called beta neutrality ([G p.19]).
3. xsmom: gross exactly 1.0, net exactly 0, `floor(0.2N)` per leg, `min 4` enforced.
4. Carry: spot quantity == −perp quantity exactly (matched base-asset quantities, [G p.16]).
5. Every funding payment uses `charged = q·M·f` with `M` the D98 mark of the position actually held;
   a **weight-based** book (xsmom) charges `w·E·f`, because its base quantity is `q = w·E/M` at the
   settlement's own mark, so the mark cancels exactly (the superseded `w·E·M·f` multiplied dollars by
   a price again and overstated a settlement by the factor `M`).
5b. Every settlement is charged exactly once, on the book held at its instant: an interval is
   `(previous decision, this decision]` / `(previous fill, this fill]` and a settlement due exactly
   at a decision/fill instant settles **before** that instant's fills ([G p.17]'s event order).
6. No fill occurs at the signal price (PD20): the decision price and the fill price are both
   published and differ in the fixture world.
6b. The PD27 participation cap binds every order that has a median: `|order| <= 0.1 % x the trailing
   median hourly quote volume`; the cancelled remainder leaves realized holdings standing (PD24), and
   an order whose median is unsourced is **refused**, never filled uncapped.
7. Missing is never zero: skipped instruments produce a skip record with a reason code; a missing
   window never becomes a zero return.
7b. The report's cumulative equity, drawdown, worst week and monthly panel read the account's own
   `equity_usd` path, and `BaselineSource` refuses a path that does not reconcile with its own
   `gross_pnl - funding - costs` flows; the constant-denominator series is published separately and
   labelled, never presented as account equity.
8. Determinism: two runs of the same inputs produce byte-identical JSON (sorted keys, exact
   fractions as strings, no float in a decision path).

## 6. Failure modes and their handling

| failure | handling |
|---|---|
| a spec that is not `FROZEN_v2` | `CryptoSpecNotFrozenError` from the loader; the run refuses (no baseline number exists yet) |
| an empty eligible set / fewer than 2 instruments for the trend covariance | `BaselineInputError` naming the decision (the covariance cannot exist); xsmom suspends instead (min-4) |
| an incomplete signal window | PD22 skip with a reason code (not an error, not a zero) |
| a zero volatility with a non-zero sign | `BaselineInputError` (an infinite weight is never invented) |
| a zero volatility with a zero sign | weight 0, listed (E-PB5-1) |
| no hourly bar at the PD20 fill instant | the order is **unfilled** with reason `no_trade` in the missing-data decisions; the pre-trade position stands (PD24, E-5 style) |
| a fill below the minimum notional after rounding | dropped, reason `min_notional_after_rounding`, no fee |
| a settlement exactly at the decision instant | excluded from the carry condition (PD19 strict-before; the leakage trap fixture asserts it). For the **accounts**, a settlement exactly at a decision/fill instant settles on the position held before the fills and is charged by the interval that held it ([G p.17]) |
| an order whose PD27 participation median is not sourced | refused, never filled uncapped; the missing-data decisions carry the instrument with reason `unknown` |
| a decision whose trend book cannot be built (no complete window, fewer than two instruments, a zero vol with a non-zero sign) | `BaselineInputError` naming the decision: the run refuses, never a silent carry-forward of the previous book |
| a funding settlement with no mark bar at the settlement hour | `BaselineInputError` (the settlement mark is the venue's number; it is never guessed) — a coverage failure (PD26) is a PB2 eligibility matter |
| a baseline window with a gap | skipped with the gap's reason code (PD22) |

## 7. Tests

* `tests/integration/test_pb5_fixtures.py` — the manifest guard first (D46), then **every** pb5
  fixture value through the production API (files 00–05): the trend signal/sign/zero/warm-up/vol
  scalar/caps-after-scaling/fill/fees/first three days; the xsmom ranking with both tie-breaks,
  quintiles, min-4 suspension, the entrant/exit turnover sequence, 1x/2x/3x and the no-cost variant;
  the carry condition with the exact-zero and negative cases, the **leakage trap**, the matched
  quantity, the committed capital readings, the D98 payments and the D86 alternatives; the
  comparators' lagged membership, returns, turnover, BTC and cash, and the label assertions; the
  freeze manifest keys/shapes and the report field list. 33 tests.
* `tests/unit/crypto/test_pb5_baselines.py` — the precision rule, the panel/contract validators, the
  window edges, the rule invariants, the report metrics and the CLI readers (27 tests, including the
  driver→report source mapping's scenario/equity fields);
  `tests/unit/crypto/test_pb5_daily.py` — the decision-day driver on synthetic worlds
  (13 tests, with the shared `pb5_world.tiny_world` builder and the settlement-at-the-fill boundary
  worlds); `tests/unit/crypto/test_pb5_branches.py` — the branch/refusal paths of every module
  (21 tests, including the PD27 refusals and the xsmom funding interval's edges);
  `tests/unit/crypto/test_pb5_realdata.py` — the real-data loaders on a synthetic archive slice
  (8 tests: the universe/mark filtering, the PD27 streaming medians, the input identities and the
  measured peak-memory bound).
* Measured on this host: **102 PB5 tests** (`-k pb5`; the superseded count was 91),
  `tests/fixtures/hand/pb5/verify_oracle.py` (8,761 checks) ALL AGREE, and two runs of
  `make crypto-baselines --fixture pb5` print identical `baselines.json` / `baselines.md` / detail
  digests.
* No-cost retention, determinism (two runs byte-identical), prefix-vs-full (a future settlement or a
  future daily bar injected after the decision changes nothing) and the prefix truncation are all
  asserted in the integration test.

## 8. Acceptance map (plan_phase0b PB5)

| plan acceptance test | where |
|---|---|
| hand fixtures per baseline, derived from the frozen spec before code | the fixtures exist (D109, commit f578aa5) and this design/code came after |
| trend sign including exactly-zero → flat, and the vol-scaling arithmetic under the caps | `test_pb5_fixtures.py::test_trend_signals*`, `::test_trend_vol_scalar_and_caps` |
| xsmom leg composition (quintiles, equal within legs, tie-break) and min-4 suspension | `::test_xsmom_ranking_and_legs`, `::test_xsmom_suspension` |
| the carry-condition leakage trap | `::test_carry_condition_leakage_trap` |
| the no-cost variant retained | `::test_xsmom_no_cost_variant`, `::test_trend_no_cost_variant` |
| one-contract long reproduces price P&L; short reverses price P&L and funding | pb3's `s1_long`/`s2_short` drive the ledger; PB5 re-asserts them through the baseline API (`::test_implementation_checks_one_contract`) |
| equal-weight contributions sum to the account change | `::test_benchmark_contributions_sum` |
| turnover includes entrants and exits | `::test_xsmom_turnover_sequence`, `::test_benchmark_turnover` |
| a quiet and a disrupted interval both exercise the ledger | the fixture's VB1/VB2 and the trend book's three days |
| the report regenerates twice with identical hashes; the header carries the spec hash and code commit | `::test_report_reproducible_hashes`, `::test_report_header` |
| [G p.16] frozen before any agent search | `::test_freeze_manifest_shape` (`frozen_before_search: true`) |

## 9. Escalations (recorded, not silently decided)

1. **Carry sizing: the cost reserve — RESOLVED (D119).** The controller re-adopted the cost reserve
   as the frozen reading: each leg is sized from `0.5E/(1 + c)` (`c` = the declared per-side cost
   rate) before lot rounding, matched at the smaller per R-5 — pb3's `05_carry.yaml` and pb4's
   `04_stress.yaml` s1 pin the same arithmetic. PB5 implements it (`carry.carry_open` divides by
   `1 + c` before the lot floor) and the integration test asserts the reserve computation and that
   it agrees with `ledger/risk.carry_capital`; the fixture's superseded no-reserve values
   (151/125-style) are being re-derived by the fixture author and are asserted *absent*, never
   pinned.
2. **Two lot-rounding helpers — RESOLVED by the fixture re-derivation (commit 966ef46).** Every
   re-derived pb5 fixture value is **toward zero** for a negative quantity (−3.873359 → −3.873), the
   arithmetic of `ledger/costs.lot_round_toward_zero`; PB5's own sizing now truncates the magnitude
   and re-applies the sign (the same rule), so the two helpers agree wherever the fixtures look.
3. **Cost rate — RESOLVED (commit 966ef46).** The fixture's every `fee`, `trading_costs`,
   `entry_costs`/`exit_costs`, `cost_at_1x/2x/3x` and `cost_scenarios` value was re-derived at the
   frozen `costs.total_bp_per_side` scenario (10 bp = 0.001, the [G p.18] worked example's "$4,000
   notional at 10 bp costs $4"); production and the fixture now charge the same rate, and the
   integration test asserts both the value and the 10 bp identity, with the superseded 100 bp
   reading asserted absent.
4. **`01_trend.yaml` `final.realized_annualized_vol` — RESOLVED (commit 966ef46).** The fixture now
   publishes the nested-root form `sqrt((P + Q·sqrt(R))·365)` that its own capped book implies
   (`0.09759048440246350564287194`), the production value exactly; the test asserts the fixture's
   decimal *and* the value of its exact form against the book's own variance surd, so the two can
   never drift apart.
5. **`risk.scale_to_gross` cannot normalise a trend book with an irrational raw gross**, which is the
   general case (the raw inverse-vol gross is `(15·√14/14)·S`): PB4's `risk.trend_book` refuses such
   a book, so PB5 composes the same pipeline from the same PB4 primitives with the exact division
   (`weight_ratio` cancels √14 and the normalised weight is rational). A unit test asserts the two
   compositions agree wherever PB4's function can run; the finding is reported for PB6.
6. **`risk.RiskLimits.for_book("trend")` applies the cross-sectional ±0.5 leg cap to the trend
   book**, which scales the frozen pb5 fixture's book by 0.9174 and contradicts it. [G p.19]'s
   "±0.5 per side" is the *cross-sectional* rule; the trend book's [G p.16, 19] constraints are the
   instrument cap and gross ≤ 0.98, so PB5 uses `trend_limits` (instrument → gross, no leg cap) and
   reports the divergence.
7. **`specs/crypto_spec.yaml` records no `records.manifest_form`** section although the pb5 fixture
   cites one (`05_manifest_and_report.yaml`'s `plan_refs`). The manifest keys are taken from the
   fixture's own `required_keys`; no spec row is invented here. The spec's packet-field list also
   carries one field (`turnover`) that the fixture's list does not repeat; the report emits the
   union (the spec's 12 fields) and the test asserts the fixture's 11 are present.
8. **E-PB5-1…7** (the fixture's escalation list) are all consumed as frozen readings; none is
   re-decided by this work package: zero-vol skip (1), PD22 gap skip (2), two-term surds published
   as 25-digit decimals (3), the 1.15E carry denominator with the deployed figure reported beside it
   (4), compounded cumulative return primary (5), rate-sum primary with the mark-weighted
   alternative (6), and `floor(0.2N)` legs (7).
9. **The no-cost variant's reading.** [G p.16]'s "no-cost output for arithmetic comparison" is read
   as *neither costs nor funding* (the pb5 fixture's own `no_cost_variant`: "no funding either: the
   no-cost output is a pure arithmetic comparison"); the trend's and xsmom's no-cost series are the
   gross returns of the same book.
10. **The real-data path is constructed but not run by this work package** (the orchestrator owns
    `make crypto-baselines`); its archive readers are unit-tested on synthetic inputs only
    (`load_real_inputs`' streaming readers, `read_eligibility_log`). This is stated in the final
    report, never concealed.
11. **Readings taken from the fixture (not defects).** (a) The xsmom pre-trade drift uses the day's
    **close-to-close** returns ([G p.8]'s "yesterday's weights ... today's returns"), which is what
    the fixture's two-day sequence freezes; the trend's account measures its entry day from the PD20
    **fill price** ([G p.17]: the position's own basis), which the fixture's three-day series
    freezes. (b) The trend's settlement marks come from the world's daily mark tape (the fixture's
    R-6: marks equal the trade closes), while the carry's come from its hourly tape (D98's open of
    the bar at the settlement hour); `BaselineInputs.mark_source` states which, and a real run
    always uses `hourly`. (c) `02_xsmom.yaml`'s XD1/XD2 rankings omit `WWWUSDT` although the same
    decision's `eligible_ids` lists it with a complete window; the production ranking includes it
    (value 0, rank 13/14, never in a leg), so the fixture's order is asserted as a subsequence and
    the lone extra name is pinned.

### 9.1 Controller decisions after the real-run probes (classes 8-12)

12. **Class 8 — a held position on an incomplete day.** An incomplete day that traded at least one
    hour is valued at that day's own last traded close, with the provenance recorded
    (`incomplete_day_last_close(hours=..,reason=..)`); the incomplete bar stays unusable for
    signals, fills, eligibility and the benchmark composition, the next complete day reverts, and a
    day with no traded close at all refuses. Implemented in `trend.held_mark`, routed to every
    valuation of an already-held position (`trend_account`, `scenario_returns`,
    `carry_into_fill`, the driver's standing/exit marks).
13. **Class 9 — a row-less venue no-trade day.** The mark is UNCHANGED and the day's P&L
    contribution is exactly zero, with the provenance `venue_no_trade_day(prior_mark=<day>)`
    recorded. One hard disambiguation, never blurred: a missing month the manifest carries no
    entry for that lies INSIDE the symbol's traded span is an acquisition hole and refuses loudly;
    the day must be inside the archived month's coverage for the held reading to apply. The
    xsmom held book routes its day returns through the same marks (`xsmom.day_return`), so the
    rule cannot differ between books.
14. **Class 10 — a held position in a TERMINATED instrument.** The venue ended the instrument (its
    klines archive stops: the day's month is strictly after the symbol's last archived period -
    LENDUSDT's tape ends 2020-11-10T08:59:59Z and 136 symbols end before 2026-09, the pattern the
    other 135 corroborate). The held position is **closed at its last observed close**, the P&L
    realized and recorded with the provenance `terminated(<last usable day>)`, and the instrument
    is gone from the book afterwards (its membership is permanently ineligible in the PB2 log, so
    the signal side needs nothing). This is the D52/D55 equity-side terminal convention's
    last-valid-close reading; **cost treatment: none** - the PB5 cost model charges executed
    orders at the PD20 fill ([G p.18]'s actual traded notional), and a venue that stopped trading
    produces no fill, spread or participation to charge, so a termination is not an execution.
    A day missing INSIDE the traded span is still an acquisition hole (class 9). Implemented in
    `trend.held_mark` + the trend driver's carried-book closure and `xsmom.terminated_names` + the
    xsmom account's carried-book closure.
15. **Class 11 — the provable decision span.** The effective span ends at the last decision day
    whose full cycle (the signal window and the next-hour PD20 fill) is archive-provable, read from
    the loaded bars themselves (`baselines_cli._served_days`). The trailing day(s) the archive
    cannot serve are EXCLUDED and recorded in the report header's `decision_span` note (first/last
    served day, the excluded days, the reason); the same rule trims a leading day should a log
    ever begin before the archive does (the warm-up start already covers a leading deficit). A run
    that excludes nothing adds NO header key, so the frozen fixture bytes cannot move. The full
    PB2 log's last day (2026-10-01) is one day past the klines archive (last period 2026-09) and is
    excluded this way; the trailing exclusion is a span definition, never a valuation of a day the
    archive cannot serve.
16. **Class 12 — provenance publication is a SIDECAR.** No artifact gains a provenance key: a
    real run writes `data/reports/pb5/mark_provenance.jsonl.gz` (gitignored; one row per record
    with a non-default held-position mark or a recorded settlement hole:
    `{baseline, day, mark_provenance, settlement_holes}`, deterministic gzip), enabled by default
    (`--publish-provenance`, `--provenance-out`) and **never** written by a `--fixture` run, so the
    pinned report and detail bytes stay law while a frozen run still carries its stale-mark audit
    trail. The sidecar's own digest and row count are printed.
17. **Class 13 — the settlement-mark tape's own holes.** The run's first full-span attempts died in
    the carry book on a settlement whose D98 mark bar the venue's mark tape does not carry
    (BTCUSDT 2021-07-01T00:00Z: the monthly mark file holds 624 of 720 rows). The decision acts in
    order: **(d) first, re-acquire** — the venue DOES publish a daily markPriceKlines archive
    (the adapter's `_FeedShape` now records that verified fact; the daily tree carries exactly the
    hours the short monthly file lacks), so every affected symbol-day is fetched via the PB1 CLI,
    checksum-verified and registered with the PB1 snapshot pattern, and the mark archive manifest
    is extended with the new `period_kind: day` entries; **(b) for the residual** the venue
    genuinely does not publish, the settlement is SKIPPED and recorded — `SettlementLedger`
    counts the marks found and records each hole with the [G p.7] code `outage`; the record
    publishes `settlements_read` / `settlement_holes`, the report header publishes the
    `funding_coverage` (rows found / expected per baseline, added only when a hole exists, so the
    fixture bytes never move) and the sidecar lists every hole; the D98 refusal survives for a
    caller that carries no ledger (nothing observable is never invented). PD19's trailing sum is
    over the OBSERVED settlements by its own wording, so a skipped settlement is consistent with
    the frozen condition.

## 10. Plan conformance — [G p.15]/[G p.16] provisions and where each is satisfied

| [G] provision (page) | where satisfied |
|---|---|
| [G p.15] equal-weight venue return benchmark with lagged membership; never "total crypto market" | `venue_benchmark.py` (`venue_benchmark`, `lagged_membership`), label assertion in the fixture test |
| [G p.15] BTC buy-and-hold and cash as additional simple comparators | `venue_benchmark.btc_buy_and_hold`, `.cash_comparator` |
| [G p.15] a low-volume-minus-high-volume sort is a liquidity sort, not the LTW size factor; true size replication reported unavailable | `report.LABELS` and the report header's `ltw_status` |
| [G p.15] implementation checks independent of expected alpha | the fixture test's `implementation_checks_*` (one-contract long/short through the ledger, contributions sum, entrants/exits, quiet + disrupted intervals) |
| [G p.15] verdict label `VENUE ADAPTATION` with venue/sample/spec version | `report.header.verdict_label`, `report.HEADER_LABELS` |
| [G p.16] trend: 90 completed daily close-to-close returns, long/short, flat at exactly zero | `trend.trend_signals`, `trend.TrendSignal` |
| [G p.16] trend sizing inversely to the 30-day daily-return volatility | `trend.trend_book` → `risk.trend_book` |
| [G p.16] execution on the following hourly bar under the latency/cost convention | `trend.pd20_fill_instant`, `panels.fill_open` (PD20/D83) |
| [G p.16] no lookback selection in 0B | no parameter is selected anywhere; all windows are spec constants |
| [G p.16] xsmom: cumulative return over the last 30 completed UTC days; top/bottom quintile | `xsmom.xsmom_ranking`, `xsmom.xsmom_legs` |
| [G p.16] +0.5/−0.5 equal within legs; min 4 per leg or the rebalance is unavailable | `xsmom.legs.available`, `XsmomLegs.min_per_leg` |
| [G p.16] once-daily rebalance; deduct fees AND funding; retain a no-cost output | `xsmom.XsmomAccount`, `.no_cost` |
| [G p.16] the min-20 suspension context | the eligibility table is PB2's; PB5 suspends per its own min-4 rule and reports existing holdings separately |
| [G p.16] carry: matched long-spot/short-perp, both legs charged, separate collateral | `carry.carry_open`, `CarryPosition` |
| [G p.16] the trailing 7-day realized funding sum as an entry condition, observed settlements only, forecasting nothing | `carry.carry_condition` (PD19), leakage-trap test |
| [G p.16] closing, failed hedges and basis changes flow through the ledger | `carry.carry_close`, `CarryLedgerFlows` |
| [G p.16] financing and limits to arbitrage, not a constant yield | `carry.RESEARCH_FRAMING`, the report's carry note |
| [G p.16] report fields per baseline (net returns, gross P&L, funding, costs, exposure, turnover, drawdown, missing-data decisions, eligible count; 1x/2x/3x without window selection) | `report.baseline_report`, `report.REPORT_FIELDS` |
| [G p.16] daily returns are the primary inference unit; annualization daily mean × 365 with frequency/sample/autocorrelation reported | `report.packet_fields`, `report.annualization` |
| [G p.20] minimum result-packet fields that apply to fixed baselines (cumulative equity, max drawdown + duration, worst day/week, daily mean/sd, Sharpe with uncertainty, monthly panels, long-only/short-only contributions, gross/net exposure, costs by component, funding contribution, instrument concentration) | `report.PACKET_FIELDS`, `report.BaselinePacket` |
| [G p.9] one denominator per baseline, identical across Sharpe, drawdown and turnover | `report.denominators`, `BaselineReport.denominator` |
| [G p.16] all three baselines frozen (spec hash + code commit) before any agent search | `report.BaselineFreeze`, CLI `--freeze` → `reports/pb5/baseline_freeze.json` |
| [G p.32] storage/compute discipline: daily returns stored for the report, detail gitignored | `report.write_report`, the CLI's `--detail-dir data/reports/pb5` |
| [G p.34] exceptions visible in the narrow form | `report.EXCEPTIONS` (E4 LTW-limit, E5 fine-grained replay) on page one and in the appendix |
| [G p.36] the enduring rule verbatim | `report.ENDURING_RULE` |
| PD5/PD11/PD16 v2/PD18/PD19/PD20/PD21/PD22/PD23/PD24/PD27/PD29 | sections 2.2, 3, 4.1–4.6 (each cited at its rule) |
| PB6 label rules ([G p.15], rule 9): labels are load-bearing | `report.LABELS` + the fixture's label assertions |
