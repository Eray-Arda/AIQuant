# PB4 design — crypto cost model, risk constraints and the stress set (Gate B2 mechanics, completed)

Status: build document. Written before PB4's code, after reading [G p.16–19] in full, the frozen plan
(`docs/plan_phase0b.md`, D82) PB4 + PD8/PD10/PD11/PD13 v2/PD16 v2/PD20/PD21/PD24/PD27/PD28, the
decision log D82–D88, D98, D99, **D102** (the PB4 readings), D104-R, D108, D109, D110/D111,
`specs/crypto_spec.yaml` (FROZEN_v2, D110), the pb4 hand fixtures in full (independent oracle, 648
checks) and the pb3 ledger this layer builds on.

## 1. Scope

PB4 completes Gate B2's mechanics: the **cost model's final form** (`crypto/ledger/costs.py`), the
**risk layer** (`crypto/ledger/risk.py`), the **stress set** ([G p.19]'s five scenarios plus [G p.18]'s
cost/delay/volume stresses), the **class-(iii) same-hour ordering** D99 E-1 delegated to PB4, and the
**PD13 v2 tolerance application** for larger ledgers. PB4 consumes PB3's ledger through the frozen
interfaces (fill-cost function, participation-cap sizing, risk-limit application); it does not
re-implement per-fill accounting, lot rounding, min-notional drops or the class-(i)/(ii) orderings
(those are PB3's, `tests/fixtures/hand/pb3/`).

Not in scope: baseline construction (PB5), the Gate B record (PB6), any real-data run, any change to
`specs/crypto_spec.yaml`, the PB2 modules, `runs/**` or `engine/**`.

Built: `costs.py`, `risk.py` (final semantics), `radical.py`, `tolerance.py`, `pb4_report.py`, the
loader's format tolerances, the `crypto-ledger --fixture pb4` replay and the recipe,
`tests/integration/test_pb4_fixtures.py`, `tests/unit/crypto/test_pb4_{risk,stress,report}.py`. PB3's
ledger tests are unchanged and green; the only edit to a merged PB3 file besides the CLI and the
loader is a two-line docstring reflow in `inputs.py` (section 8, item 17).

## 2. [G] basis (the provisions this layer implements, quoted)

* **[G p.18]** "For each fill, use fee plus half-spread plus slippage/impact as fractions of fill
  notional. If the fill price already includes spread/impact, do not deduct those amounts again.
  Funding is a separate realized cash flow. For a portfolio, traded fraction is
  `sum(abs(target_weight - pretrade_weight))`; a move from +10 % to −10 % trades 20 % of equity."
  "Suppose a $10,000 account trades $4,000 of notional during a day. Assumed per-side costs are 5 bp
  fee, 2 bp half-spread and 3 bp slippage, totaling 10 bp. Cost is $4,000 × 0.001 = $4, or 4 bp of
  account equity. A gross 6 bp account return becomes 2 bp before funding. At twice the execution
  cost, it becomes −2 bp. These are illustrative assumptions, not a venue fee quote."
  "Use participation in lagged traded volume as an explicit constraint. Proposed starter cap: each
  order ≤ 0.1 % of trailing median hourly quote volume. As a secondary sensitivity, model impact
  fraction = Y × daily volatility × sqrt(order_notional / daily_volume), with consistent units.
  Y = 0.5, 1 and 2 are scenario coefficients, not estimates from this project."
  "Stress execution at 1x, 2x and 3x, delay by one extra bar, cut available volume, and test an
  outage during a rebalance. Do not multiply signed funding mechanically by two: that can increase
  profits for a receiver. Use a separately adverse funding scenario that increases payments or
  reduces receipts."
* **[G p.19]** "Begin with total absolute exposure ≤ 1.0 times equity. For the cross-sectional
  long-short baseline, target each side at 0.5 and net exposure near zero; do not confuse dollar
  neutrality with beta neutrality. Cap each instrument at 10 % of equity and each individual order at
  the participation limit. Unallocated weight remains cash." "For trend, estimate volatility from
  trailing daily returns and optionally target 10 % annualized portfolio volatility using a lagged
  covariance estimate. Apply exposure and concentration caps after scaling and report realized
  exposure. Treat that volatility target as a risk convention, not a promised risk outcome; jumps and
  covariance changes can overwhelm it." "Keep collateral and settlement currency explicit. A
  stablecoin-denominated return is not automatically a USD return during a depeg. Report both when
  reliable conversion data exist, or state the currency limitation. Do not grant a Treasury yield to
  exchange collateral by default. Spot holdings, derivative collateral and any borrowed capital need
  separate balance-sheet treatment." "Use effective margin rules and mark prices for event
  simulation. Gross exposure below one reduces but does not eliminate liquidation risk when
  collateral is isolated or fragmented. If historical margin tiers cannot be reconstructed, retain
  conservative buffers and label liquidation realism limited. For a two-leg carry position, simulate
  the short-leg collateral under a large adverse price move without assuming instantaneous transfers
  from the spot account." "Create stress fixtures for a 30 % overnight move, a mark/trade-price
  dislocation, a negative funding spike, an untradeable held asset, and a collateral depeg. These are
  project stress scenarios, not historical frequency claims. They test whether loss and failed
  execution flow into equity rather than disappearing from the record." "For a small fixture use
  $0.01 cash tolerance; for larger ledgers define tolerance from rounding units and event count."
  "Decompose the difference into timing, fills, rounding, costs and margin events. ... Unexplained
  P&L residuals block promotion."
* **[G p.17]** "specify exchange ordering among funding, mark updates, liquidation checks and trades.
  If the public data do not reveal the order at a shared boundary, compute both plausible orderings
  and report the sensitivity."
* **[G p.16]** the carry structure and the PD16 v2 capital reading (D84): matched base quantities, a
  funded spot purchase, separate derivative collateral, both legs charged.

Frozen parameters are **read from the spec** (`costs.*`, `capacity.*`, `risk.*`, `tolerance.*`,
`baselines.baseline_annualization`); nothing is a local default. The readings that the spec does not
carry as numbers are cited to D102/the pb4 fixture and are listed in section 8.

## 3. Module map

| module | ownership | content |
|---|---|---|
| `crypto/ledger/radical.py` | **new (PB4)** | `Radical` = `coefficient × sqrt(radicand)`, exact: one canonical form (radicand squarefree, positive), exact comparison with `Fraction`, 25-significant-digit decimal. The pb4 fixture's rule "a number that is an exact fraction TIMES an irrational root is never silently rounded into a fraction" (pb4 SCHEMA §1) |
| `crypto/ledger/costs.py` | PB4 (final semantics) | the cost scenario (5+2+3 at 1x/2x/3x), `FillCost`, the double-charge rule, turnover, the turnover cost on the pre-trade equity denominator (D102), the capacity primitives (participation cap, lot rounding toward zero), the impact sensitivity |
| `crypto/ledger/risk.py` | PB4 (final semantics) | books and caps (D102 order + the published fixture alternative), the trend pipeline with the √365 population covariance scalar (PD11/D102), realized exposure, the margin model (mm = 1/80, liquidation at the mark, flat-close cost, labelled), the two-leg carry stress, the five [G p.19] scenarios as declared inputs, the class-(iii) orderings, the delay/volume stresses |
| `crypto/ledger/tolerance.py` | **new (PB4)** | the PD13 v2 application to a residual stream: per-event bound, materiality cap, largest residual, the PASS / FAIL(cap) / BLOCK(unexplained) verdict, built on `parity.evaluate_parity` (one formula, one code path) |
| `crypto/ledger/pb4_report.py` | **new (PB4)** | the pb4 fixture world's replay: declared PB4 scenario inputs (each cited), the report computed from the world's own observations through the production API, its canonical hash |
| `crypto/ledger/fixture_world.py` | PB3; PB4 adds **key-name tolerance** | the pb4 `instruments.yaml` spells `base`/`quote`/`onboard`; the loader accepts both spellings (additive, no behaviour change for pb3) |
| `crypto/ledger_cli.py` + `Makefile` | PB4 owns the `crypto-ledger` flags | `--fixture pb4` replays the pb4 world and prints its report hash; the recipe runs pb3 then pb4 |

The independence rule is unchanged and still holds: `engine.py`'s transitive import closure is
`inputs`, `errors`, `identity`, `parity`, `funding` (PB3's AST scan test); PB4 touches none of it.
`risk.py` may import `reference.py` (the class-(iii) driver uses the production ledger's primitives);
the fast engine never imports `risk.py`.

## 4. Data contracts

### 4.1 Costs (`costs.py`)

* `CostModel.from_parameters(parameters)` — `taker_fee_bp_per_side` 5, `half_spread_bp_per_side` 2,
  `slippage_impact_bp_per_side` 3, `scenario_multipliers` (1, 2, 3), read from `costs.*`. The
  decomposition is published as **scenario arithmetic, not a venue quote** ([G p.18]'s own words);
  `label` and `maker_rebate` carry that.
* `fill_cost(...)` — fee + half-spread + slippage on **filled notional only** (PD9); with
  `spread_impact_already_in_price=True` (or `FillPriceBasis.FILL_PRICE_ALREADY_INCLUDES_SPREAD_IMPACT`)
  the half-spread and impact are **not** charged again ([G p.18]).
* `scenario_arithmetic(*, equity_usd, traded_notional_usd, gross_return_fraction, multiplier)` — the
  [G p.18] worked example as production arithmetic: cost in USD, cost in bp of equity, and the net
  return after costs. Nothing here is fitted.
* `turnover(...)`, `turnover_cost(...)` — `Σ|target − pretrade|` over the union of the weight keys,
  cost charged once per side on the **pre-trade equity** denominator (D102's reading of "a fraction
  of equity"); entrants and exits count.
* `participation_cap_notional(*, median_hourly_quote_volume, participation_max)` and
  `lot_round_toward_zero(quantity, lot_step)` — the PD24 sizing primitives PB4's report publishes from
  the same formulas the ledger uses (`capacity.hourly_volume_participation_max`, PD9).
* `impact_estimate(...)` / `impact_scenarios(...)` — `Y·daily_vol·sqrt(order_notional/daily_volume)`
  for the spec's `capacity.impact_scenario_coefficients_Y`; the value is exact up to one square root
  and is published as a `Radical` (coefficient, radicand) plus a 25-digit decimal and bp.

### 4.2 Risk (`risk.py`)

* `RiskLimits.for_book(book, parameters)` — xsmom: leg 0.5/side, gross target 1.0; trend: gross target
  `risk.target_gross_exposure_max` 0.98 with the PD21 2 % buffer; carry: the PD16 v2 committed capital.
  The hard [G p.19] cap stays `risk.gross_exposure_max` 1.0 and the instrument cap is
  `risk.instrument_weight_max` 0.10.
* `apply_caps(weights, limits, *, vol_scalar=None, order=CAPS_ORDER)` — the caps pipeline.
  **D102's frozen order is `instrument → leg → gross`** with the excess left in cash and **no
  redistribution**. `order=CAPS_ORDER_PB4_ALTERNATIVE` (`leg → instrument → gross`) computes the pb4
  fixture's own reading (SCHEMA §4.3 R-caps-order / escalation E-2) so both are published; the
  fixture's b4 case is order-insensitive (only the instrument cap binds), so no fixture value differs
  between the two. `CappedBook.stages` names every intermediate book in the order applied.
* `trend_book(...)` — the PD22/PD11 pipeline of the pb4 b4 case, exactly: inverse-vol raw weights
  `sign/vol` → normalise to the book's gross target (0.98) → the **lagged 30-return population (n = 30)
  covariance** → `σ_daily(w) = sqrt(wᵀΣw)` → `k = target / (σ_daily·sqrt(365))` → the caps **after**
  scaling → the realized gross/net/unallocated and the realized annualized volatility. Every
  intermediate is exact (`Fraction` up to the one square root, then `Radical`).
* `MarginModel` — maintenance `mm = 1/80` of the position notional at the hour's mark (D102), the check
  `equity < mm·|q|·mark` evaluated on the position held at the check instant, liquidation closes the
  **whole** position to flat at the mark and pays the flat-close cost (the standard 10 bp); every
  published number carries the label `liquidation realism limited` (PD8; [G p.19]).
* `carry_capital(...)`, `adverse_move(...)` — PD16 v2/D84/D99: matched lot-rounded legs, the 0.65E
  collateral held separately, the 1.15E committed-capital denominator, and the two-account adverse
  move with **no transfer from the spot account**.
* the five [G p.19] scenarios are declared inputs (`StressScenarioInput`), never hard-coded threats or
  frequency claims; each application reports the loss or the failed execution **inside equity**.

### 4.3 Tolerance application (`tolerance.py`)

`apply_residual_stream(*, events, residuals, tolerance)` where an event carries `index`, `kind`,
`instrument_id`, `price`, `equity`, `lot_step` and the D102 `rounding_event` flag. It builds one
`ParitySample` pair per event (`fast.equity = equity + residual`) and evaluates
`parity.evaluate_parity(..., small_fixture=False)` — the PD13 v2 formula has one implementation. The
verdict is `PASS`, `FAIL` (the total residual exceeds `min(Σ bounds, 1 bp × mean equity)`) or `BLOCK`
(a residual above its bound at a non-rounding event: an **unexplained** residual blocks promotion
regardless of the totals). The record publishes the largest single-event residual, its index, the
total, the Σ of bounds, the cap and the applied tolerance.

The D102 "rounding event" = an event where either engine applied lot, price or cash rounding. The pb4
fixture flags the fill events explicitly (its escalation E-1); PB4 implements the *flag as an input*
(the record publishes it) and reads a stream's nonzero residual at an unflagged event as unexplained.

### 4.4 The pb4 fixture world replay (`pb4_report.py`, CLI)

`--fixture pb4` loads the pb4 world through the same loader (inputs only, never the expected files
01–07) and computes a report from the world's own observations and the declared PB4 scenario inputs:

1. the cost scenario (rates, decomposition, the [G p.18] worked example);
2. the turnover example and its cost penalties at 1x/2x/3x;
3. the PD27 participation window of `CCCUSDT` at the 2026-08-30T00:00Z decision (median hourly quote
   volume, cap) and the halved-volume variant;
4. the capped `CCCUSDT` rebalance run through the **reference ledger** (filled quantity, notional, fee,
   post-fee equity, realized weight, shortfall);
5. the same order under the +1-bar stress fill instant (PD20/D83);
6. the impact sensitivity for the declared large order;
7. the carry short book under the world's own +30 % mark move (PD16 v2, the margin model, no transfer);
8. the trend book on the world's own derived daily returns: the per-instrument signs and daily vols,
   then the full pipeline when the exact surd form exists, else the published refusal and the exact
   stages reached (escalation 13);
9. the funding spike path from the world's `funding.csv` (the DDD override at 2026-08-30T00:00Z);
10. the class-(iii) day at the world's EEE mark step (both orderings, PB4's collision model);
11. the collateral-depeg both-figures at the declared factor;
12. the untradeable rebalance (the world's zero-volume window refusing the order);
13. a PD13 v2 self-parity stream over the replay's fill events (residuals zero, bounds published);
14. the labels.

The report is canonically serialised (`aiquant.engine.canonical`) and printed as a SHA-256; two runs
must print the same lines.

## 5. Invariants (asserted, not assumed)

1. **Fees on filled notional only**: a refused order pays zero; a partial fill pays pro rata
   (`CostModel.fill_cost` is called with the filled notional; every cost publishes `fill_notional`).
2. **No double charge**: `spread_impact_charged` is False exactly when the declared fill-price basis
   already contains the half-spread and the impact; the total then equals the fee alone.
3. **Turnover basis**: `turnover_cost.cost_usd == turnover × equity_pretrade × rate_per_side`.
4. **Caps order and excess**: `sum(final) + excess_to_cash == sum(candidate)` up to the vol scalar; the
   excess is never redistributed; `final.gross ≤ max(gross_target, ...)` after the pipeline.
5. **Radical exactness**: `Radical.of_square(s).squared == s` exactly; `a < b` is decided by exact
   rational comparison (squaring), never by a decimal.
6. **No redistribution of the instrument cap** (b2): capped gross 0.28 with 0.72 unallocated.
7. **Margin**: the check fires on a strict `<`; the flat-close cost is charged on the closed notional
   at the mark; the label is present on every margin number.
8. **Carry isolation**: the spot account's equity never moves at the perp's mark event (transfer = 0);
   the combined equity equals `1.15E − both fees`.
9. **Stress losses inside equity**: each outcome's `equity_after == wallet_before + pnl` and a refusal
   changes neither the position nor the wallet (PB3's `StressOutcome.__post_init__` enforces it).
10. **Signed funding is never multiplied by two**: the adverse-funding scenario takes its own declared
    rate; the fixture's counterfactual is asserted against.
11. **Missing is never zero**: block the exit on a zero-volume bar and the position is *carried* with a
    `no_trade` refusal and a stale flag; capacity is zero, not a price.

## 6. Failure modes and their handling

| failure | behaviour |
|---|---|
| a fill notional or equity < 0 | `InputError` (never a silent absolute value) |
| an unknown cost multiplier (not 1/2/3) | `InputError` naming `costs.cost_scenario_multipliers` |
| a volatility-target scalar with zero portfolio variance | `InputError` (the target is unbounded; the caller skips and reports) |
| fewer than two instruments / a short window in the covariance | `InputError` |
| a weight outside the covariance matrix | `InputError` |
| a non-positive volatility or a missing sign | `InputError` |
| a non-positive equity in `realized_exposure` | `InputError` |
| a maintenance fraction outside (0, 1) | `InputError` |
| a non-positive mark in the margin model | `InputError` |
| an undeclared stress parameter | `InputError` naming the scenario (a stress number is never assumed) |
| a residual stream with a negative residual | `InputError` (a residual is an absolute difference) |
| an event/residual length mismatch | `InputError` (a comparison that skips an event is not a comparison) |
| a liquidating position with no mark | the case refuses: the mark is an input, never forward-filled |

## 7. Acceptance map (plan PB4 acceptance → implementation → test)

| plan PB4 acceptance | implementation | test |
|---|---|---|
| the 1x/2x/3x cost arithmetic fixtures | `CostModel.rate_per_side`, `scenario_arithmetic` | pb4/01, unit/pb4 costs |
| the [G p.18] worked example verbatim ($10,000 / $4,000 / 10 bp → $4 = 4 bp; 6 bp → 2 bp; −2 bp at 2x) | `scenario_arithmetic` | `test_cost_scenario_and_worked_example` |
| funding arithmetic (+0.01 % on $2,000 = $0.20, the short receives $0.20; several settlements at their actual rates) | `funding` (PB3) + `risk.funding_path` | `test_cost_scenario_and_worked_example`, `test_funding_spike_path`, pb4/04 s3 |
| the turnover definition test (+10 % → −10 % = 20 %) | `turnover` | pb4/01 s1, unit |
| a boundary test per cap and limit (0.1 % participation, 1.0 gross, 10 % instrument, ±0.5, min notional after rounding, the PD21 buffer) | `apply_caps`, `participation_cap_notional`, `RiskLimits` | `test_pipeline_small_branches`, `test_turnover_and_capacity_primitives`, pb4/02, pb4/03 |
| named negative tests for the double-charge traps | `fill_cost(basis=...)`, `turnover_cost`, the adverse-funding scenario | `test_cost_model_double_charge_and_fees`, `test_funding_spike_path`, pb4/04 s3 |
| capacity windows follow PD27 (30-day median and 30-day vol, one series per quantity) | `MarketWorld.median_hourly_quote_volume` (720 h), `impact_scenarios` | pb4/03, pb4/05 |
| every stress fixture asserts losses and failed executions stay inside equity | the stress set + `StressOutcome` | pb4/04 (all five: `test_carry_short_30pct_stress`, `test_mark_trade_dislocation`, `test_funding_spike_path`, `test_untradeable_held_asset`, `test_collateral_depeg`), pb4/06 |
| D102 readings (turnover basis, gross scaling, caps order, √365/n=30, mm = 1/80, the rounding event, the +1-bar and halved-volume cases, the class-(iii) equities 164/188 with the 24.00 cost) | `costs`/`risk`/`tolerance` | `tests/integration/test_pb4_fixtures.py` value by value |
| parity stays green (slow vs fast) with the PB3 fixtures | unchanged PB3 code paths | pb3 integration suite (must stay green) |
| the CLI replays the pb4 world with a stable hash | `--fixture pb4` | `test_cli_replays_pb4_with_a_stable_digest` |

## 8. Readings, deviations and carried items (nothing decided silently)

1. **Caps order (D102 vs the pb4 fixture's E-2).** D102 (controller-frozen, and D108(b) gives PB4 the
   final call) fixes `instrument → leg → gross` with excess to cash. The pb4 fixture's SCHEMA §4.3
   R-caps-order declares `leg → instrument → gross` as its own reading and lists "instrument cap
   before leg cap" as the alternative. **PB4 implements D102 as primary** and publishes the fixture's
   reading through the same function (`order=CAPS_ORDER_PB4_ALTERNATIVE`). Every fixture value is
   reproduced either way (the fixture's b1/b2/b3 sections isolate one rule each; b4's realized book is
   ±0.10 under both orders). Recorded, not silently chosen: the divergence is in the *intermediates*.
2. **The margin model has no spec parameter.** `risk.margin_rules` in FROZEN_v2 is a sentence; D102
   froze `mm = 1/80`, liquidation at the mark, flat-close cost charged, the label, by reference to the
   pb4 fixture's SCHEMA §4.7/R-margin. PB4 reads the number from that reading (a module-level
   `DEFAULT_MAINTENANCE_FRACTION` with the citation) because the spec has no path for it. **Escalated:
   the spec should gain `risk.maintenance_margin_fraction` in a new version** so the value stops living
   in code.
3. **√365 with the population (n = 30) covariance.** D102 freezes it; the spec's
   `baselines.baseline_annualization` supplies 365 for the mean and states that volatility scales by
   the square root "only as a descriptive convention". The n−1 and √252 alternatives are recorded as
   labelled sensitivities (PB4's `annualization_years` argument), not computed here.
4. **The pb4 fixture's `desired_qty` vs the ledger's `dq_after_lot_rounding`.** The fixture publishes
   both the lot-rounded *target* (166.6) and the *filled* quantity (100.0); the ledger's `Notional`
   record publishes `dq_raw`, the cap and the filled quantity. PB4 publishes the lot-rounded target
   through `costs.lot_round_toward_zero` (PD9, the same rule) rather than changing PB3's record shape.
5. **The class-(iii) driver.** D99 E-1 moved the class to PB4. PB4 drives it through
   `ReferenceLedger`'s own primitives (`mark`, `apply_fill`) with the margin policy deciding when to
   insert the forced close, so the published equities come from the production accounting, not from a
   parallel model. The liquidation price is the hour's mark (fixture SCHEMA E-5); the fill-bar open is
   numerically equal in this world, which is why the fixture states it.
6. **Rounding-event definition (fixture E-1).** PB4 keeps the flag as an input and publishes it; the
   "any event that changes holdings" alternative is not implemented (D102 defines the flag as
   lot/price/cash rounding, and the fixture asserts the block).
7. **The funding-spike shape (fixture E-6).** A single settlement at 10× the typical magnitude with
   the sign adverse for the holder; sustained spikes and interval changes are not fixtured and are not
   claimed.
8. **`apply_stress` (PB3's generic wallet-level entry point) is kept.** PB4 adds typed per-scenario
   outcomes (the two-account carry stress, the funding path, the dislocation with entries, the
   untradeable outcome, the depeg both-figures) because the fixture publishes account-level numbers
   the generic outcome does not carry. The generic path stays for PB3's tests and for a quick
   wallet-level check; both share `StressScenario`/`StressScenarioInput`.
9. **Halved volume** ([G p.18] "cut available volume") is implemented as a declared volume multiplier
   applied to a copy of the world (`volume_scaled_world`), so the median, the quote median and the cap
   all scale (the fixture's 6,000 cap case).
10. **The outage-during-rebalance stress** ([G p.18]) is the zero-volume-window refusal of the
    untradeable case: the rebalance produces an `order_blocked` event with reason `no_trade`, the
    position is carried, and the first capacity hour is published for the record (PD24: no auto-retry).
11. **Trend gross target.** PD22 says scale the book so `Σ|w|` respects gross ≤ 0.98 *and then* apply
    the vol-target scalar; the scalar can push the gross back above 0.98 in principle, in which case
    the final gross cap of the caps pipeline brings it back. The b4 case ends below the target because
    the instrument cap binds (the fixture's own note: "the target is not reachable by a 2-asset capped
    book").
12. **ESCALATION — the cost basis of a partial reduction (found by driving the pb4 06 fixture).**
    PB3's engines (`reference.fill_arithmetic` and the fast engine's vectorised twin, both merged and
    parity-checked) recompute a volume-weighted average entry on *any* same-side fill, including a
    partial **reduction**: for the collision case (long 10,000 @ 2.50, sell 5,000 @ 2.40) that yields
    wallet 1,188, entry 2.466…, equity **854.67**. The frozen pb4 fixture (and the venue convention
    [G p.17] describes: "average entry or cost basis … realized P&L") realizes the closed lots and
    keeps the entry: wallet 688, entry 2.50, equity **188** — the difference is 666.67 at the same
    instant, and the fixture's ordering-B equity is 188. PB4 does **not** change PB3's engines (their
    fixtures and the parity evidence are PB3's); the class-(iii) case is evaluated by PB4's own
    documented collision model (`risk._CollisionAccount`), which prices its fills from the world's
    PD20 read and charges the frozen cost rate. **Escalated**: the two conventions must be reconciled
    before PB5 (whose daily rebalances reduce positions), because under PB3's rule a reduction at a
    loss *raises* equity. **Resolved (D113(a))**: the two PB3 engines now implement the same
    add-re-average / reduce-realize / flip-close-and-reopen convention — the pb4 06 collision case
    reproduces through both engines (wallet 688, entry 2.50, realized -500, equity 188) and the
    slow-vs-fast parity evidence is extended to it; `_CollisionAccount` remains PB4's own model of
    the class-(iii) path.
13. **ESCALATION — the general trend book's exact form.** The surd algebra represents one irrational
    radicand, so a trend window whose per-instrument daily vols are irrational *with different
    radicands* has no single-surd gross weight and `trend_book` refuses rather than rounding (the pb4
    SCHEMA §1 rule). The b4 fixture's case works (rational vols). Real-data trend books need a declared
    precision policy for target weights, which the frozen spec does not carry — **escalated** rather
    than invented. The CLI report publishes the refusal and the exact inputs it reached.
14. **ESCALATION — a fixture erratum in `04_stress.yaml` s3 (the funding wallet path).** The fixture's
    `charged` values, its cumulative (+42) and its spike (the short pays 60 = 10× the 6 receipt) are
    correct and reproduced exactly; its `wallet_after`/`equity` apply `wallet + charged`, while
    [G p.17] fixes the cash flow at `−q·M·f` (i.e. `wallet − charged`, which is also what the
    fixture's own narrative says). The production path applies [G p.17]; the integration test pins the
    erratum explicitly (the D108(a) precedent: the fixture stays manifest-locked, closure is a
    re-derivation).
15. **The tolerance stream's event-level rule.** D85 ("an unexplained residual … blocks promotion")
    read literally, and as the pb4 07 fixture applies it, means: a nonzero residual at a
    non-rounding event blocks, *including one inside its per-event bound*. `parity.evaluate_parity`
    (PB3's engine-to-engine record) keeps its bound-based event rule; `tolerance.apply_residual_stream`
    (PB4's larger-ledger record) applies the literal rule and always publishes the bound-level detail
    too. Both share the same total-tolerance formula (one implementation).
16. **Loader format tolerances (additive, PB4).** The pb4 fixtures spell their instrument columns
    `base`/`quote`/`onboard` (pb3: `base_asset`/`quote_asset`/`onboard_time`), write ISO instants in
    `funding.csv` (pb3: epoch milliseconds) and prefix their manifest entries with `./`; the loader
    accepts both spellings rather than rewriting a manifest-locked file. No pb3 behaviour changes.
17. **Pre-existing lint failures fixed.** `crypto/ledger/inputs.py` (a merged PB3 file) carried two
    >100-character docstring lines, so `make check` was red at the branch tip; they are reflowed
    (whitespace only, no semantic change). Listed here so the change is not silent.

## 9. Determinism, coverage, gates

* Every quantity is an exact `Fraction` or a `Radical`; no floats anywhere in this layer.
* Coverage: ≥ 95 % branch on the touched modules (`costs.py`, `risk.py`, `radical.py`,
  `tolerance.py`, `pb4_report.py`, the loader's new branch), measured with
  `uv run pytest --cov=aiquant.crypto.ledger --cov-branch --cov-report=term-missing`.
* `uv run ruff check`, `uv run ruff format --check`, `uv run mypy --strict src` clean; the full suite
  once; the pb3 ledger tests stay green (no semantic change to any existing PB3-tested behaviour).
