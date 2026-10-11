# PB3 design — perpetual ledger engine: slow event reference + fast engine (Gate B2 core)

Status: implementation design, written **before** the code (builder's rule). Authority: [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` v1.0 (4 Oct 2026), pages **13, 16, 17,
18, 19 read in full** for this work package; the frozen plan `docs/plan_phase0b.md` (D82), section **PB3** and
PD6/PD9/PD13/PD16/PD20/PD21/PD23/PD24/PD27; `docs/decision_log.md` D82–D88, **D98** (settlement mark),
**D99** (matched lot-rounded carry quantity; sizing reference = the PD20 fill-bar open), **D102** (PB4
readings; the PB4 fixtures are this layer's consumers), **D105** (`specs/crypto_spec.yaml` FROZEN_v1);
`tests/fixtures/hand/pb3/` (SCHEMA.md + 00–07 + CSVs, accepted by D99: oracle 9,930 checks ALL AGREE) and
`tests/fixtures/hand/pb4/`. Spec parameter paths are cited per value below; no number is invented here.

## 1. Scope

Deliver the [G p.17] perpetual ledger as **two independent implementations** of the same semantics — a slow
per-event reference (`reference.py`, exact `Fraction` arithmetic) and a fast vectorised engine (`engine.py`,
NumPy float64) — plus the cost/risk policy layer (`costs.py`, `risk.py`), the funding helper (`funding.py`),
the PD13 v2 parity-tolerance check (`parity.py`), a fixture-world loader for the hand fixtures
(`fixture_world.py`) and the CLI `python -m aiquant.crypto.ledger_cli --fixture pb3`.

Out of scope (plan sections PB4/PB5/PB6 and section 11): the PB4 stress-fixture *set* (`reports`), the
baselines, the Gate B record, real-data wiring (PB5 extends the CLI), a sub-hourly replay (exception E5),
inverse contracts ([G p.17]), and any second venue.

## 2. [G] basis, in the guide's own words

* **[G p.17] bars and availability.** "Represent bars as [open_time, close_time), then define when finalized
  bar fields become available"; a decision may use only completed, available observations; add a fixed delay
  and an adverse-price allowance; "the next hourly open is a coarse research execution proxy".
* **[G p.17] accounting.** `q` = signed base-asset quantity after the contract multiplier; price P&L =
  `q·(P_new − P_old)`; at a funding event with signed rate `f` (positive `f` means longs pay) and settlement
  mark `M`, the cash flow is `−q·M·f` **on the position actually held at settlement**; keep cash/collateral,
  positions, average entry, realized P&L, unrealized P&L, fees, funding and account equity **separately**;
  "mark-to-market account change equals the sum of all cash flows plus the change in unrealized P&L";
  reconciliation must hold at every event to the ledger's rounding tolerance.
* **[G p.17] rebalance sizing.** Desired quantities from current equity, target weights, reference prices and
  multipliers; round with the effective lot size; test minimum notional; cap the order against liquidity;
  fees on filled notional; "a rejected or partial order changes realized holdings; do not replace them with
  intended weights in the next return calculation".
* **[G p.17] event order (verbatim).** "observe available data; settle events due on existing positions
  according to venue rules; mark equity; compute targets at scheduled decisions; apply risk limits; create
  orders; simulate fills after the defined delay; book fees; and mark again. Persist the event sequence so it
  can be replayed exactly."
* **[G p.17] within-timestamp ordering.** Where the public data do not reveal the order (funding, mark
  updates, liquidation checks, trades), "compute both plausible orderings and report the sensitivity"; never
  create a costless opportunity to open just before funding with a rate learned afterwards.
* **[G p.18] costs.** Fee + half-spread + slippage/impact as fractions of fill notional; "if the fill price
  already includes spread/impact, do not deduct those amounts again"; funding is a separate realized cash
  flow; participation cap ≤ 0.1 % of trailing median hourly quote volume; impact sensitivity
  `Y × daily_vol × sqrt(order_notional / daily_volume)`, `Y ∈ {0.5, 1, 2}` scenario coefficients.
* **[G p.19] risk.** Total absolute exposure ≤ 1.0× equity; cross-sectional ±0.5 per side, net near zero;
  instrument cap 10 % of equity; "unallocated weight remains cash"; trend sizes inversely to trailing
  daily-return volatility and may target 10 % annualized from a lagged covariance, "apply exposure and
  concentration caps after scaling and report realized exposure"; 30 % overnight move, mark/trade
  dislocation, negative funding spike, untradeable held asset and collateral depeg are **project stress
  scenarios**, not frequency claims; losses and failed executions "flow into equity and never disappear from
  the record".
* **[G p.19] engine agreement.** "Run the fixed baselines on identical bars and fills in a slow event
  reference and the fast engine. Under identical assumptions, position changes, funding and fees should
  reconcile exactly apart from declared rounding. For a small fixture use $0.01 cash tolerance; for larger
  ledgers define tolerance from rounding units and event count." Decompose the difference into timing, fills,
  rounding, costs and margin events; "unexplained P&L residuals block promotion".

## 3. Module map (all under `src/aiquant/crypto/ledger/`, plus the CLI)

| module | role |
|---|---|
| `inputs.py` | Typed inputs **shared by both engines**: `InstrumentTerms`, `Bar`, `MarkBar`, `FundingEvent`, `MarketWorld` (data access and the availability rules), `LedgerParameters` (the frozen spec's numbers, with the spec SHA-256), the program/scenario types (`Program`, `FixedQuantityFill`, `Rebalance`, `BlockedOrder`), `LedgerEvent`, `LedgerRun`. Never contains accounting. |
| `errors.py` | Domain errors, all reason-code carrying: `LedgerError`, `LedgerIdentityError`, `MissingObservationError` (reason code), `ScenarioError`-style `ProgramError`, `UnsupportedConvention`. |
| `identity.py` | The [G p.17] identity and the balance check as **checks on outputs**: `IdentityComponents`, `check_ledger_identity`, `check_equity_balance`. Shared (0A precedent: `engine/ledger.py` is shared by `ref_simulator` and `vector_engine`); the test re-derives the residual independently from the published components. |
| `funding.py` | D98 settlement-mark resolution (venue = the OPEN of the mark bar whose `open_time` equals the settlement time floored to the hour; the superseded D86 close-of-the-previous-completed-bar reading as a labelled alternative), 1 ms `fundingTime` flooring (R-10), the signed cash flow `−q·M·f` and `charged = q·M·f` (positive = paid away), funding rows before an instant. |
| `reference.py` | **Slow per-event reference**: exact-Fraction `ReferenceLedger`, the R-4 sizing pipeline (`size_rebalance`), the [G p.17] event order, both within-timestamp orderings, lot rounding (PD9), min-notional drop, participation cap (PD27), PD24 lifecycle, per-event identity assertion, event sequence persisted. |
| `engine.py` | **Fast vectorised engine**: NumPy float64, its own arithmetic for every quantity (sizing, rounding, fee, funding, P&L, identity residual). **Must not import `reference.py`** (test-enforced). |
| `costs.py` | PD10/PD21 cost policy: 10 bp = 5 + 2 + 3 per side at 1×/2×/3×, fees on filled notional only, the no-double-charge rule, turnover Σ\|target − pretrade\| ([G p.18]) on the pre-trade equity denominator, the impact sensitivity. PB4 owns this file from here on. |
| `risk.py` | PD21/D102 risk layer: instrument cap 10 %, leg ±0.5, gross target per book (xsmom 1.0, trend 0.98 with the 2 % buffer, carry per PD16 v2), caps applied in the D102 order (instrument → leg → gross, no redistribution, excess to cash), the vol-target scalar (√365, population n = 30 covariance), realized exposure, the margin hook (maintenance 1/80 per D102, label "liquidation realism limited") and the five [G p.19] stress scenarios **as declared inputs**. PB4 owns this file from here on. |
| `parity.py` | PD13 v2 tolerance (D85): per-event bound `max($0.01, 2 × lot-step notional at that event's price)`, materiality cap `1 bp × mean equity`, applied total, the largest single-event residual, the "rounding event" attribution of D102, the difference decomposition of [G p.19] (timing, fills, rounding, costs, margin events). |
| `fixture_world.py` | Loader of a pb3/pb4-shaped hand-fixture world (`instruments.yaml`, `bars.csv`, `marks.csv`, `spot_bars.csv`, `funding.csv`, the programs of `00_inputs.yaml`) into `MarketWorld` + `Program`s; manifest guard. Inputs only — expected values belong to the tests. |
| `../ledger_cli.py` | `python -m aiquant.crypto.ledger_cli --fixture pb3 [--fixture-dir DIR]`: manifest guard, replay every program with **both** engines, parity-check, print one SHA-256 per program plus `OVERALL`. |

Naming deviation, recorded: plan section 4 lists `crypto/funding.py`; this work package owns only
`src/aiquant/crypto/ledger/**`, so the funding helpers live in `ledger/funding.py`. PB4/PB5 may re-export.

### 3.1 The independence rule (non-import rule)

* `engine.py` must not import, call or share state with `reference.py`. Enforced by an AST/import scan test
  that walks `engine.py`'s (transitive) imports and asserts `reference` is never among them, and by a
  subprocess import guard that imports `aiquant.crypto.ledger.engine` with `aiquant.crypto.ledger.reference`
  poisoned in `sys.modules`.
* Allowed shared modules, exactly: `errors`, `identity`, `inputs`, `parity`, `funding`. Rationale: `inputs`
  is the typed-input layer, `identity`/`parity` are **checks on outputs** (the 0A precedent shares
  `engine/ledger.py` between the two 0A engines for the same reason), and `funding.py` is the D98 mark
  resolution — a *data* rule, not accounting arithmetic. No sizing, rounding, cost or P&L arithmetic is
  shared: each engine implements its own, so a rounding or cost bug cannot hide in common code and pass
  parity. The parity test also compares the two engines' **fill lists** for a rebalance program, so the
  sizing decisions themselves are cross-checked independently.
* The scan test lists the shared set explicitly, so a future import is a visible diff.

## 4. Data contracts

All money/quantity fields are exact `Fraction` in the reference and `float64` in the fast engine. Time is a
timezone-aware UTC `datetime`; text form `YYYY-MM-DDTHH:MM:SS.mmmZ` (the fixture uses milliseconds and a real
UTC calendar, 24/7).

### 4.1 Instruments and observations

* `InstrumentTerms`: `instrument_id` (= `<venue>:<SYMBOL>`, PD5), `symbol`, `venue`, `base_asset`,
  `quote_asset`, `settlement_currency`, `multiplier: int ≥ 1`
  (`accounting.quantity_definition`), `lot_step`, `tick_size`, `min_notional` (exact fractions),
  `funding_interval_hours: int | None` (`None` = spot, never funded), `is_spot: bool`.
* `Bar(instrument_id, open_time_utc, close_time_utc, open, high, low, close, volume, quote_volume)` —
  `close_time_utc` = last millisecond of the hour (D86, `bars.close_time_convention`).
* `MarkBar(instrument_id, open_time_utc, close_time_utc, mark_open, mark_close)` — a separate series
  ([G p.13, 17]: marks mark positions, fills use the traded bar).
* `FundingEvent(instrument_id, calc_time_utc, funding_interval_hours, rate_decimal)`; `calc_time_utc` is the
  archived value (which can sit 1 ms off the hour, R-10);
  `settlement_time_utc = calc_time_utc floored to the hour` (D98).
* `MarketWorld`: the frozen, validated maps `instruments`, `bars`, `marks`, `funding` (each sorted, unique by
  key) and the data-access API below. A duplicate `(instrument, open_time)` or a non-monotonic funding
  series is rejected at construction.

### 4.2 The event model and the availability rules (single source: `inputs.py`)

* **Bar semantics** `[open_time, close_time)`; `close_time` is the last millisecond
  (`bars.close_time_convention`, D86).
* **Completed-bar rule** (PD6, `decision.decision_cutoff`): a bar is *completed* at instant `t` iff
  `close_time < t`; an equal-to-`t` `close_time` is NOT available. `completed_bars(instrument, t)`,
  `last_completed_bar(instrument, t)`.
* **Mark in force** at `t` = `mark_open` of the mark bar with `open_time ≤ t < open_time + 1 h` — known at the
  bar's open, so no look-ahead. `marks_at(t)` returns the world-wide vector used by every event record.
* **Settlement mark** (`funding.settlement_mark`): `VENUE_OPEN_AT_FLOORED_HOUR` = the `mark_open` of the mark
  bar whose `open_time` equals the settlement time floored to the hour (D98, the **primary** value, PB1 slice
  evidence 75/93 and 77/93); `PREVIOUS_COMPLETED_BAR_CLOSE` = the `mark_close` of the last mark bar completed
  strictly before the floored instant (the superseded D86 sentence, kept as a labelled alternative).
* **Derived UTC daily bar** (PD2/PD23/D86): complete 24/24 hours only; its `close_time` = the last hourly
  bar's `close_time`; a day with a missing hour is a gap (reason code, never zero-filled).
* **Participation window** (PD27): the 720 completed hourly bars ending at the decision instant; the median is
  `eligibility.median_rule` (PD4: mean of the two middle ordered values) of the hourly quote volumes;
  the cap is `capacity.hourly_volume_participation_max` × that median.

### 4.3 Program (scenario) contract

```text
Program(start_time_utc, end_time_utc,
        starting_wallet_decimal,                 # perp: the collateral wallet; spot: cash
        fills:        tuple[FixedQuantityFill],  # signed base qty at the bar open of the instant
        rebalances:   tuple[Rebalance],          # decision + fill instant + target weights
        blocked:      tuple[BlockedOrder],       # reason-coded: no executable price / untradeable
        mark_times:   tuple[datetime, ...],      # extra explicit mark instants
        draw_funding: bool,                      # fund settlements from the world table
        convention:   PERPETUAL | SPOT,
        settlement_mark_convention:             # D98 primary / D86 labelled alternative
        within_timestamp_ordering:              # SETTLE_THEN_TRADE | TRADE_THEN_SETTLE
        )
```

`FixedQuantityFill.blocked_reason` (e.g. `no_trade`) turns a declared fill into an `order_blocked` event with
the position unchanged (the fixture's untradeable case). A `Rebalance` produces one `fill` event per filled
instrument, and for an instrument with no executable price at the fill instant a dated `order_blocked` event
plus a reason-coded rejection; a below-minimum order is a rejection record only (the fixture's shape: it emits
no event for a dropped order but does emit one for a block). The refusal's `OrderKind` follows the reason code
(`no_trade` → `capacity_zero`, everything else → `no_executable_price`), so a capacity fact and an absence fact
are never confused.

**Mark rows.** A `mark`/`spot_mark` row is emitted exactly at the instants the program declares — its start,
a `mark_times` entry or the final mark — and at no other instant; the driver never invents an observation
instant. A spot account's mark rows name their instrument and publish the covering bar's open at the program's
first instant (no bar is completed yet) and the last **completed** close afterwards.

### 4.4 State and the published event row

Separate state ([G p.17]) — `cash`/`collateral_wallet`, `positions` (signed base qty after the multiplier),
`entries` (volume-weighted average entry, per instrument; `None` when flat), `realized_pnl_cum`,
`unrealized_pnl`, `fees_cum`, `funding_charged_cum`, `equity`, `traded_notional_cum`.

Wallet convention (the pb3 fixture's R-1, the only reading under which the [G p.17] identity holds
literally): a perpetual is an unfunded derivative — entering does not move the wallet; realized P&L, fees and
funding do. So `equity = wallet + Σ q·(mark − entry)` and
`Δequity = [Δ(realized credited) + Δ(unrealized)] − fees − funding` (residual exactly 0 with exact
arithmetic). The **spot** leg uses the spot convention: cash pays/receives the notional,
`equity = cash + q·mark`, and a close credits realized P&L.

`LedgerEvent` publishes, per event: `index`, `time_utc`, `hour` (hours since the world start, for the
fixture comparison), `kind` ∈ {`mark`, `fill`, `funding`, `order_blocked`, `spot_mark`, `spot_fill`},
`instrument_id | None`, `positions`, `entries`, `marks` (the world-wide vector at the instant), `wallet`,
`equity`, `unrealized_pnl`, `realized_pnl_cum`, `fees_cum`, `funding_charged_cum`, `traded_notional_cum`,
`price_pnl_since_prev`, `d_equity`, `d_unrealized`, `d_realized`, `fees_since_prev`, `funding_since_prev`,
`residual`, `rounding_applied: bool` (the D102 "rounding event" flag), and `extra` (kind-specific:
`qty`, `fill_price`, `filled_notional`, `fee`, `realized_delta`, `rate`, `q_at_settlement`,
`settlement_mark`, `settlement_mark_alternative_prev_bar_close`, `funding_charged`,
`funding_charged_alternative`, `raw_calc_time_ms`, `ms_offset`, `funding_interval_hours`, `mark_hour`,
`note`, `reason`). The `LedgerEvent` of the reference engine is the canonical one; the fast engine emits the
same field names with floats.

### 4.5 Order sizing (the R-4 reading frozen by D99)

For instrument `i` with target weight `w`, equity `E` at the fill instant, reference price `P` (the PD20
fill-bar open — D99), current signed quantity `q_now`, lot step `L`, minimum notional `m`, participation cap
`C` (0.001 × the PD27 trailing 720-hour median hourly quote volume **measured at the decision
instant**, PD6/PD27):

1. `desired_notional = w·E`; `dq_raw = (w·E − q_now·P)/P`.
2. Participation cap (PD24/[G p.18]): if `|dq_raw|·P > C` then `dq_cap = sign(dq_raw)·C/P`, `capped = True`.
3. Lot rounding toward zero (PD9): `dq_lot = trunc(dq_cap/L)·L`.
4. Minimum notional **after rounding** (PD9): if `|dq_lot|·P < m` the order is **dropped** with
   `dropped_because = "min_notional_after_rounding"`, `filled_notional = 0`.
5. Otherwise `filled_notional = |dq_lot|·P` and the fee is `cost_rate × filled_notional`
   (`accounting.fees_charged_on = filled_notional_only`).
6. The unfilled remainder is cancelled for this execution (PD24, `no_auto_retry`); the next scheduled
   decision re-targets from realized holdings ([G p.17]: intended weights are never substituted).

Rounded quantities are `rounding_applied = True` events for PD13 (D102). A `Rebalance` with no executable
price at its fill instant runs the same pipeline with a zero reference price, so the record shows *why*
nothing traded; the order is then refused (`order_blocked`, PD24/[G p.14]) rather than dropped silently.

**Price P&L.** `price_pnl_since_prev` is `d(realized) + d(unrealized)` — the change in the mark value of the
book before fees and funding ([G p.20]'s price P&L, and the pb3 fixture's own derivation of the column), so a
fill that lands away from the mark shows its entry-to-mark move.

### 4.6 Event order and within-timestamp ordering

Per instant, the reference applies the [G p.17] order: observe available data → settle due funding on the
position actually held → mark equity → compute targets at scheduled decisions → apply risk limits → create
orders → fill after the declared delay → book fees → mark again. The within-timestamp question is an explicit
parameter:

* class (i) `SETTLE_THEN_TRADE` vs `TRADE_THEN_SETTLE` — which position the settlement charges
  `q_at_settlement`; the plan requires both and the equity difference (the sensitivity).
* class (ii) the settlement mark convention (D98 venue mark vs the D86 labelled alternative) — the fixture
  quantifies the difference.
* class (iii) a same-hour liquidation check on a position whose target changes is **PB4's** (`risk.py`, D99
  E-1); the ledger exposes `liquidation_check` hooks and computes the equity of both orderings on request.
* `no_costless_pre_funding_open` ([G p.17]): an entry that lands at the settlement instant must not escape the
  settlement — asserted directly on a case where the position is opened at the settlement timestamp.

## 5. PD13 v2 parity tolerance and the difference decomposition

`parity.py`, exactly as frozen by D85/D102 and published by the pb3 `07` fixture:

* per-event bound = `max($0.01, 2 × lot_step × price_at_event)`; the event's price is the mark of the
  event's instrument (world-wide mark vector for a mark event → the bound is the maximum over instruments at
  that instant, since no single instrument is implicated);
* total = Σ bounds, additionally **capped** at `1 bp × mean account equity`
  (`tolerance.parity_total_cap_bp_of_mean_equity` = 1, `tolerance.parity_total_tolerance`);
* applied total tolerance = `min(Σ bounds, cap)`;
* the record publishes the **largest single-event residual** and the total
  (`tolerance.publish_largest_single_event_residual_and_total`);
* a residual is *explained* iff its event carries the D102 `rounding_applied` flag (an event where either
  engine applied lot, price or cash rounding); an unexplained residual above its bound **blocks promotion
  regardless of totals** (`tolerance.unexplained_residual_action`) — the parity check raises, it never
  returns "pass with a note";
* small fixtures use the flat `$0.01` bound (`tolerance.small_fixture_cash_abs_usd`, [G p.19]); the PD13 v2
  regime applies to the larger ledgers;
* the difference decomposition publishes the five [G p.19] components — `timing`, `fills`, `rounding`,
  `costs`, `margin_events` — with the residual attributed to the component that produced it, so
  "the two engines agree" is never a bare Sharpe-level claim.

## 6. Invariants (asserted, not assumed)

1. **Identity at every event** in both engines: residual 0 exactly (reference) / within the declared
   tolerance (fast); the fast engine's residual is compared with the reference's own residual.
2. **Separate state**: the eight [G p.17] components are separate fields; `equity = wallet + Σ q·(mark − entry)`
   perp / `cash + q·mark` spot at every event (the balance check).
3. **Availability**: no value with `close_time ≥ t` enters a read at `t`; the settlement mark is known at the
   settlement instant (D98); prefix-vs-full and the +1 ms boundary pair test this mechanically.
4. **Funding sign**: `charged = q·M·f` on the position held at settlement; a short receives on positive rates
   and pays on negative ones ([G p.17], [G p.16]).
5. **Rounding**: lot rounding toward zero never increases an order's absolute size; a dropped order changes
   nothing; fees are on filled notional only.
6. **Determinism**: no clock, no randomness, no retries; two runs of the same inputs give byte-identical
   canonical output (the CLI prints a stable `OVERALL` hash).
7. **Ownership/immutability**: fixtures are read-only; raw snapshots untouched; no data under `data/`.

## 7. Failure modes and their handling

| failure | handling |
|---|---|
| Ledger identity breach | `LedgerIdentityError` with the eight components in the message; the run stops (never a warning) |
| Missing bar / mark / funding for a required read | `MissingObservationError` with a [G p.7] reason code (`pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown`); never a zero, never forward-filled (PD23, [G p.14]) |
| Untradeable / zero-volume fill instant | declared block → `order_blocked` event, position unchanged, no fee, capacity zero (the fixture's untradeable case) |
| Unknown within-timestamp ordering / convention | `UnsupportedConvention`; the caller must state one of the frozen values (both are computed and reported, never guessed) |
| Duplicate `(instrument, open_time)`, unsorted funding, malformed CSV | `ProgramError`/`InputError` at load, before any arithmetic |
| Parity residual above its bound at a non-rounding event | `ParityBlocked` — promotion blocked, reported with the event index, both values and the bound |
| A 1 ms-off `fundingTime` | floored to the hour for the settlement and the mark lookup (R-10/D98); the raw value is published |
| Spec not `FROZEN_v1` | the CLI/entry point uses `load_frozen_crypto_spec`; other statuses refuse ([G p.3], plan section 9 step 4) |
| Fixture modified | the manifest guard fails before anything else runs (the fixtures are the independent oracle, [G p.34]) |

## 8. Acceptance map (plan PB3 acceptance → implementation → test)

| plan PB3 acceptance | implementation | test |
|---|---|---|
| Hand fixtures with expected holdings/cash/equity at **every** event | `reference.run_program`, `LedgerEvent` | `tests/integration/test_pb3_fixtures.py`: every event of `01`, `02`, `03`, `07` compared field by field (positions, entries, wallet, equity, unrealized, realized, fees, funding, traded notional, price P&L, identity residual) |
| Funding-sign fixture on an always-short fixed-quantity book [G p.16], reconciled against the PB1 slice's real settlement [G p.33] | `funding.charged`, `settlement_mark` | `02` `interval_8h` / `interval_4h` events; the `controller_reference_row` (BTCUSDT 2024-01-01 f = 0.00037409 → 15.8292068510 venue / 15.8277479 D86) and the 1 ms flooring example |
| Prefix-invariance / no look-ahead [G p.27] inc. an injected future settlement | `MarketWorld` availability reads | `06` `case_a`/`case_b` (the +1 ms pair) and `prefix_probe` (full vs truncated vs extreme-perturbed: identical reads) |
| Parity slow vs fast on identical bars and fills; $0.01 small-fixture cash tolerance; PD13 v2 for larger ledgers | `reference.run_program`, `engine.run_program_fast`, `parity` | the parity test: every program of the world run through both engines, per-event residuals, bounds, largest residual, applied tolerance, `07`'s published PD13 numbers |
| The difference decomposition (timing, fills, rounding, costs, margin events); an unexplained residual blocks | `parity.decompose` | `04` class (i)/(ii) sensitivities; `parity` unit tests including the blocking case (and the PB4 `07` streams) |
| Both within-timestamp orderings computed, sensitivity reported; no costless pre-funding open | `within_timestamp_ordering`, `opening_at_the_settlement_instant` | `04` class_i A/B (equity difference +2.10), the flat-book variant (0 vs 2.10), class_ii A/B (−0.075) |
| Ledger identity per event | `identity.check_ledger_identity` | every fixture event + unit tests; the untradeable/blocked case in `03` |
| Lot rounding, min-notional drop, cancelled remainder, fees on filled notional only | `reference.size_rebalance`, `costs` | `03` `sizing` (all five instruments), `fees_on_filled_notional_only`, `cost_illustrative_next_rebalance_from_realized_holdings`, `cost_scenarios` 2×/3× |
| Carry: matched base quantities, 1.15E committed, no netting, failed hedges, 30 % stress | `risk.carry_capital`, `spot` convention, `reference` | `05` all three variants (spot and perp event streams, final equities, return on committed capital, residual position) and `adverse_move_stress` |
| MC/PD13 rounding-event definition (D102) | `LedgerEvent.rounding_applied` | `parity` unit tests + `07` |
| Spec fidelity: every threshold cited | `LedgerParameters.from_spec` | a unit test asserting the parameter provenance paths and a FROZEN-status refusal |

## 9. Readings, deviations and carried items (nothing decided silently)

* **R-PB3-1 wallet convention** (pb3 SCHEMA R-1): the perpetual wallet convention, which makes the [G p.17]
  identity hold literally. Adopted; the fixture is the independent oracle for it.
* **R-PB3-2 sizing reference price** = the PD20 fill-bar open (D99 froze the fixture's R-4/E-4 reading).
* **R-PB3-3 carry quantity** = `lot_round_down(min(0.5E/((1+c)·P_spot), 0.5E/((1+c)·P_perp)))` on both legs
  (D99/E-2), the unallocated remainder stays cash.
* **R-PB3-4 carry denominator**: the fixture's accepted `return_on_committed_capital` uses the **PD16 v2
  budget 1.15E** (D84) as the denominator (the fixture's `committed_capital` row). D99's sentence defines the
  *committed* capital as the deployed `q·spot_ref + 1.3·q·perp_ref`. Both are computed and published
  (`CarryCapital.budget_total` and `.deployed_total`); the fixture's denominator is used for the fixture
  comparison. **Escalated**: the report denominator for PB5 must be the controller's choice; no number here
  changes.
* **R-PB3-5 `fees_on_filled_notional_only`**: `fills` use the 10 bp rate on the filled notional only; the
  pb4 fixture's `cost_scenarios` label `fee_total` for the 10 bp×multiplier sum, which this implementation
  reproduces (`costs.fill_cost`), and `costs.turnover_cost` applies the per-side rate to each side of
  `Σ|Δw|·equity` ([G p.18] "fractions of fill notional").
* **R-PB3-6 event rows for dropped orders**: the fixtures emit **no** event for a below-minimum order (its
  facts live in the sizing/rejection record) but **do** emit an `order_blocked` event for a declared block
  (the untradeable hour). Implemented identically; the rejection list is published on the run result.
* **R-PB3-7 the `07` parity fixture's per-event bound** uses the event's *instrument* lot step for events with
  an instrument; for the world-wide `mark` events the bound is the maximum over the instruments carried at
  that instant (documented in `parity.per_event_bound`).
* **Carried**: class (iii) ordering is PB4's (D99 E-1); a venue `outage` scenario is PB4's stress set (D99
  E-5, plan PB4); the 30 %/dislocation/depeg/mark-trade stresses are *inputs* here ([G p.19] project
  scenarios, never frequency claims); E5 (finer-data replay) stays open; `data/` is untouched (no real-data
  smoke run in this work package unless the orchestrator asks).

## 10. Behaviour frozen while building (additions to section 9's reading list)

* **R-PB3-8 measurement of the within-timestamp sensitivity.** `settle_funding` publishes a `measured` block
  (`q_before_own_orders`, `q_before_all`, `q_after_all`, `rate`, `settlement_mark`) computed by the engine that
  runs the settlement, from its own record of what it has already executed at the instant. Neither engine owns
  the order statically, so the class-(i) sensitivity is comparable across the two implementations; in the
  fixture's class-(i) case `q_before_own_orders` is 0.5 for settle-then-trade and 1.0 for trade-then-settle
  while `q_before_all`/`q_after_all` are 0.5/1.0 in both.
* **R-PB3-9 class-(ii) placement.** The fixture pairs each settlement-mark reading with a mark placement (the
  venue reading with the mark first, the D86 alternative with the settlement first). Both are explicit inputs:
  the convention is `Program.settlement_mark_convention` and the placement is the program's
  `within_timestamp_ordering` (the same parameter as class (i)), and the fixture's `04` file is reproduced
  exactly with that pairing.
* **R-PB3-10 the o2 opening mark.** The class-(ii) program's informational opening instant (12:00) is taken by
  the test from the fixture's own event table (`04_orderings.yaml`); the fixture's `00_inputs.yaml` declares no
  opening instant for it.
* **R-PB3-11 spot valuation.** A spot series is marked at its last **completed** trade close (the fixture's
  carrying reading), with the covering bar's open at the program's first instant (no completed bar exists yet,
  and the value is known at that instant). A held position without any mark raises a reason-coded error; the
  world's edge (an instant after the last close) is valued at the last observed mark, which is a valuation
  read and never an executable price.
* **R-PB3-12 funding due but absent.** A declared settlement instant that falls on the instrument's own
  realized schedule (its first settlement instant and `funding_interval_hours`) without a row is
  `late_publication`; an instant off the schedule is simply not that instrument's settlement hour. The
  predicate is read from the instrument's rows, so no venue schedule is assumed.
* **R-PB3-13 capacity classification.** The refusal kind follows the reason code: a `no_trade` bar (volume
  zero) is `capacity_zero`, every other absence is `no_executable_price`.
* **R-PB3-14 PB4 caps order vs the PB4 fixture cases.** `risk.apply_caps` implements D102's frozen order
  (instrument → leg → gross on the *post-instrument-cap* book, no redistribution, excess to cash). The pb4 `02`
  fixture presents each rule **in isolation** (its b1 case scales a book whose long leg is 0.6 to the gross
  target without a leg cap, which the full pipeline would not do), so this layer's tests drive b1 through
  `scale_to_gross`, b2 through the pipeline and b3 through a leg-cap-only limit set. The two readings are
  published side by side; PB4 owns the final call.
* **R-PB3-15 fixture defect (reported, not fixed).** `tests/fixtures/hand/pb3/01_fixed_quantity.yaml`
  `s1_long.zero_latency_alternative.equity_after` declares 99779 with the derivation "equity = 100000 - 21 =
  99779"; the arithmetic is 99979. The block is the forbidden counterfactual display only — **no ledger value
  depends on it** — and the fixtures are manifest-locked, so the test pins the published value and asserts the
  inconsistency, to fail loudly if the fixture author re-derives it.
* **R-PB3-16 pre-existing lint failure on the branch (not this work package's file).**
  `tests/unit/crypto/test_pb2_universe_audit.py:318` is 103 characters long at HEAD, so `uv run ruff check .`
  fails there independently of PB3; this work package's own files pass `ruff check`, `ruff format --check` and
  `mypy --strict`.

## 11. Determinism, coverage, gates

* No clock, no randomness, no network, no `data/` read. Every entry point is pure over its inputs.
* Coverage target: **≥ 95 % branch** on `src/aiquant/crypto/ledger/**` (plan section 7 unit layer), measured
  with `pytest --cov=aiquant.crypto.ledger --cov-branch`.
* `uv run ruff check`, `uv run ruff format --check`, `uv run mypy --strict src` clean; the new tests green;
  the full suite run once; `make crypto-ledger` real (not a stub) and added to `.PHONY`.
