# C3 design — the deterministic evaluator

Status: **design frozen before code** (WP loop: fixture-author → builder). Authority, in precedence
order: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (pages **7, 17,
18, 19, 20, 27, 32** read in full for this WP; page numbers = the printed footer "NN / 39") →
`docs/plan_phase0c.md` **§6.0 (S1, S2, S3, S25), §6 C3, §7** → **the C3 hand fixture**
`tests/fixtures/hand/c3/` (`SCHEMA.md` §5 readings R1–R18, §6 the frozen portfolio specification, §7
escalations **C3-A1…A9 RATIFIED as recorded**; the values in the six YAML files and the six CSVs are
authoritative) → `specs/c1_design.md` + `src/aiquant/holdout/seal.py` (region-named access) →
`specs/c2_design.md` + `src/aiquant/search/dsl/` (the compiled object, `accept_for_evaluation`) →
the frozen 0B layer (`docs/plan_phase0b.md` PD5/PD9/PD10/PD20/PD21/PD22/PD23/PD27; `docs/decision_log.md`
D83/D86/D98/D102/D128; `src/aiquant/crypto/ledger/{costs,risk,funding}.py`) → `specs/search_spec.yaml`.

The fixture oracle runs green on this host before any C3 code exists:
`python3 tests/fixtures/hand/c3/verify_oracle.py` → **1,338 checks, ALL AGREE**, the 9 recorded mutation
probes detected; `shasum -a 256 -c MANIFEST.sha256` → 15/15 OK. The fixture's canonical hash and every
cache-key digest are reproduced by the frozen C2 compiler and the constructions below (verified on this
host before this document froze; see §7).

## 1. Scope

**In scope.** The evaluator pipeline of plan §6 C3: daily bars → cache-keyed features → scores
(compiled expressions only) → portfolio construction (PB2 eligibility, PD5 tie-break, legs/weights per
the frozen conventions, PD21/PB4 caps) → execution (PD20/D83 fills, PD9 rounding) + costs (PD10;
PD9 min-notional) + funding (D98 instants) → the per-trial daily net return series (compressed store
through C1's `ResultArrayStore` pointer contract) plus the gross and no-cost variants, the
`[G p.20]` minimum result packet behind the full-vs-summary split (§6), the Spearman IC diagnostics
with saved timestamps and the overlap flag (§8), the metric conventions (§9), the region-named access
discipline (§5) and the engine-agreement parity ledger (§11).

**Out of scope** (named so the boundary is explicit): the DSL grammar/compiler (`search/dsl/`, C2 —
consumed only); the registry, the seal, the receipt and the role machinery (`registry/`, `holdout/`,
C1 — consumed through their public API); DSR/PBO/CPCV/bootstrap and the primary test (`stats/`, C4);
the null worlds and the structural traps (`nulls/`, C5); the campaign runner, budget scheduler and the
Gate C record (`campaigns/`, C6); the real crypto data path (PB1/PB2/PB4 stores — the evaluator reads
declared world tables and never `data/` itself); the real sealed holdout (never read in 0C).

## 2. [G] pages and the provision each one pins

| [G] | Provision (verbatim where quoted) | C3 obligation |
|---|---|---|
| 7 | "Derived caches include data version, operator version, universe version and split in their key. Reusing a cache with a changed mask or vendor revision must fail visibly." | the versioned feature-cache key (§7) and the stale-key refusal |
| 17 | "The next hourly open is a coarse research execution proxy, not a guaranteed attainable fill for a zero-latency computation." "The position's cash flow is -q times M times f if positive f means longs pay. Use the position actually held at settlement, not the next target." "Calculate desired quantities from current equity, target weights, reference prices and multipliers. Round using the effective lot size, test minimum notional … Charge fees on filled notional." "mark-to-market account change equals the sum of all cash flows plus the change in unrealized P&L. Reconciliation must hold at every event." | the 01:00 fill, the sizing pipeline, fees on filled notional, the funding charge, the per-day identity (§4) |
| 18 | "use fee plus half-spread plus slippage/impact as fractions of fill notional"; "a portfolio, traded fraction is sum(abs(target_weight - pretrade_weight))"; 10 bp = 5 + 2 + 3; "Several settlements in a day must be added using their actual rates and notionals" | the cost decomposition, turnover, the per-settlement funding sum |
| 19 | "target each side at 0.5 and expect near zero net; do not confuse dollar neutrality with beta neutrality. Cap each instrument at 10% of equity … Unallocated weight remains cash." "Begin with total absolute exposure <= 1.0 times equity." Gate-B agreement: "Run the fixed baselines on identical bars and fills in a slow event reference and the fast engine … For a small fixture use $0.01 cash tolerance … Unexplained P&L residuals block promotion." | the frozen portfolio specification, the caps order, the parity ledger and its zero residual |
| 20 | "Account returns use end equity divided by prior equity minus one, adjusted for external deposits/withdrawals. Store price P&L, funding and costs alongside that total. For constant-notional research spreads, retain the chosen denominator and do not report CAGR as though the spread were already a funded self-financing account." "Use daily account returns for primary inference even when execution uses hourly bars. Arithmetic annual mean is daily mean times 365 in crypto … Report sample length, autocorrelation and the frequency convention beside the metric." The minimum result packet list; the Spearman/IC paragraph | §6 (the packet and the split) and §9 (the metric conventions), §8 (IC) |
| 27 | The typed grammar context; "Evaluate an expression on a prefix of the dataset, then on the full dataset. Outputs for the prefix must match. Inject extreme values after the decision and repeat." "Divide by zero yields invalid output, not infinity promoted into an extreme rank. Missing signals exclude the affected instrument under a fixed rule." "Produce a canonical expression, dependency graph, feature cache keys, maximum lookback, parameter-count summary and validation report. **The evaluator accepts only this compiled object and the frozen portfolio specification.** A prose rationale never changes the code path." | §3 stages 1–2, §4 no-look-ahead, §10 refusal 1 |
| 32 | "Store daily strategy returns for statistical screening and reconstruct high-resolution ledgers for finalists. Cache shared primitives by versioned keys."; "Null testing needs the actual search skeleton … without exposing it to real discovery performance" | §6 the full-vs-summary split (a stated reading) and the compressed series store |

[O] is not used. Every number the evaluator reports is either derived from its declared inputs or quoted
from a frozen source; no default is invented here (the frozen portfolio specification of §4 is the
fixture's ratified C3-A1 object).

## 3. The pipeline stages (frozen order)

One code path per stage; every stage is a pure function of its declared inputs.

| # | Stage | Module | Contract |
|---|---|---|---|
| 1 | **Accept** | `eval/acceptance.py` | `accept_for_evaluation(candidate)` (C2, FR-4) — a compiled object passes through; a raw string, a parsed AST or any other object raises `UncompiledExpressionError` (code `UNCOMPILED_EXPRESSION`). `require_frozen_portfolio(candidate)` accepts only the frozen declaration of §4 (code `PORTFOLIO_RULE_NOT_FROZEN`); the compiled program's own `portfolio`/`gross_limit` block values must equal the frozen ones. |
| 2 | **Read** | `eval/world.py` | `load_world_tables(directory, *, context)` reads the six declared tables **through `seal.require_in_region`**, one call per row-day per store (§5), and refuses a row outside the declared region before it enters the world. A read after loading goes through the same gate (`world.daily_day(day_iso)`, `world.hourly_at(instant)`, `world.funding_day(day_iso)`, `world.membership(decision_iso)`). |
| 3 | **Features** | `eval/features.py` | The decision panel (`C2 Panel`) is built from the world's gated rows: one row per decision day, one column per instrument, `close` = the newest bar **strictly before** the decision instant (D86) and `eligible` from the `universe_member` row **at** the decision instant (MEMBERSHIP_AT_DECISION). A bar that is present but unusable carries its own reason (`outage`); a slot whose window begins before the panel's first row is `pre_listing`. The panel's value arrays for the compiled nodes are cached under the key of §7; a stale cache refuses, and the **cache itself** gates every row-day it reads or writes through `seal.require_in_region(..., store=FEATURE_CACHE)` (§5; the object holds the run's context, so a cache addressed to another region fails closed). |
| 4 | **Scores** | `eval/scores.py` | `rank`/`delta`/… are evaluated by the C2 reference engine (`dsl.library.evaluate_all`) over the panel, from the **compiled program's** own normalised expressions (`program.expression("score")` / `("mask")`); the score is in rank units (C2 R10), ties by instrument id ascending (PD5) and a missing operand skips the instrument carrying the operand's reason (PD44). The evaluator provides the fields the world declares (`close`, `eligible`, `quote_volume` plus the derived `ret_1d`); a program naming any other field refuses rather than borrowing an invented column. The **ordering key** the portfolio ranks by is the score, except that a `rank(x, universe=…)` root orders by `x` (§15 item 1). |
| 5 | **Portfolio** | `eval/portfolio.py` | Cross-section = the instruments whose membership row at that decision is `eligible` (PB2 is the authority; the evaluator never re-decides eligibility) **and** whose score is a value (PD44 skip). Ranked descending by score, ties by instrument id ascending (PD5). `k = floor(N/5)` names per leg (PB5 E-PB5-7); the top leg carries `+0.5`, the bottom leg `-0.5`, equal within legs; the caps pipeline is the **frozen** `ledger.risk.apply_caps` (D102 order: instrument 0.10 → leg 0.5 → gross 0.98, excess to cash, no redistribution); `k = 0` ⇒ the rebalance is UNAVAILABLE and the previous book stands (the fixture's declared probe, C3-A9); the pretrade weights are the previous targets drifted by the day's returns and normalised by the book's growth (R12/PB5 §4.2.4). A name whose score is `Missing` gets **no target** and holds its position (D128); a name with a computed target of 0 exits at the next fill (D128). |
| 6 | **Execution** | `eval/execution.py` | The fill instant is the open_time of the hourly bar that **opens one hour after the decision instant** (PD20/D83); its `open` is the fill price — the signal price (the previous close / the 23:00 bar) is never read for pricing, and a world without that bar refuses. `E_pretrade` (R6) = the previous equity + the carried book marked from the previous close to the fill. `q_target = truncate_toward_zero(w × E_pretrade / P_fill, lot_step)` (PD9); a rounded target position smaller than `min_notional` is not created; an order (`|q_target − q_held| × P_fill`) smaller than `min_notional` is dropped (position unchanged, no fee). Fees are charged on the **filled notional** of the order (R5/[G p.17], C3-A8). |
| 7 | **Costs** | `eval/execution.py` | `ledger.costs.CostModel` (the frozen implementation, PD10) with the scenario rate; the `[G p.18]` 5 + 2 + 3 bp decomposition is published per day and in total. |
| 8 | **Funding** | `eval/execution.py` | At each settlement instant of the day (00:00, 08:00, 16:00 — the world's rows), the charge is `q · M · f` (positive = paid away, R8/[G p.17]) on the position **held at that instant**: a settlement **at or before the 01:00 fill instant** (the decision instant plus PD20/D83's declared one-hour delay) settles on the book held before the fill and is charged to this day's record; a later settlement (the 08:00/16:00 rows) is charged on the day's new book — the fast engine and the slow ledger's timeline (`walk_ledger`, settle-before-fill at equal instants, §11) use the same boundary, so a settlement exactly at the fill instant charges the old book. `M` is the row's published D98 settlement mark; where the world also carries a mark bar opening at that instant, the two must agree (a mismatch refuses with `SCHEMA_ERROR`). |
| 9 | **Series** | `eval/account.py` | `equity_d = equity_{d−1} + gross_pnl_d − costs_d − funding_d` with `gross_pnl_d = Σ q_old(fill_d − close_{d−1}) + Σ q_new(close_d − fill_d)` (R7); the identity residual is asserted exactly at every day. The **no-cost** variant is an independent end-to-end walk with neither costs nor funding, hence its own equity path and its own sizing (R10); the gross line is the net path's price P&L before costs and funding. |
| 10 | **Store** | `eval/result.py` | Every summarised day is gated through `seal.require_in_region(..., store=REPORT_OUTPUTS)` **before** anything is written (`store_series`'s own gate); then the net and gross daily series are written as exact decimal strings through C1's `ResultArrayStore.record(...) (`net_return`/`gross_return` columns, zstd Parquet, pointer + sha256 + row count + calendar version) and read back through `read_result_array(...)`, so a torn array can never enter a family statistic silently. The **summary** moments are stored with every completed evaluation; the full packet only for `screened` and above (§6). |

## 4. Data contracts

* **The frozen portfolio specification** (the fixture's `frozen_portfolio_specification.rows`, C3-A1
  ratified): `portfolio: top_bottom_quintile`, `leg_rule: floor(N/5)`, `leg_weight_max: 1/2`,
  `gross_limit: 98/100`, `instrument_weight_max: 1/10`, `excess_to_cash: true`,
  `min_per_leg: 4`, `min_per_leg_applies: false`, `starting_equity: 100000`,
  `cash_buffer: 2/100`. It is constructed once (`frozen_portfolio_specification()`) and compared by
  value; a different name, a different cap or a different leg rule refuses
  (`PORTFOLIO_RULE_NOT_FROZEN`) rather than being interpreted.
* **The evaluator's request** (`EvaluationRequest`): the compiled program, the frozen portfolio object,
  the loaded world, the access context, the decision days (ISO dates; the instant is that day's
  `00:00:00.000Z`), the return days, **the cost model (required: `evaluation_cost_model()` is the
  declared-input loader a caller uses; the pipeline never reads `specs/crypto_spec.yaml` itself)**,
  the cost scenario multiplier (default 1) and the feature cache (which holds the run's context).
  The evaluator takes no other input; a prose rationale cannot change the code path [G p.27].
* **`WorldTables`**: `daily` (instrument, day index, date, close, quote_volume, hours, close_time,
  usable, reason), `hourly` (instrument, open_time, close_time, open/high/low/close, volume,
  quote_volume, kind), `funding` (instrument, calc_time, interval hours, rate, settlement mark, the
  labelled D86 alternative), `marks` (instrument, open_time, close_time, mark_open, mark_close),
  `membership` (universe id, decision_time, instrument, eligible, lagged rank, lagged median daily quote
  volume, exclusion reasons, supporting-information cutoff), `instruments` (lot step, tick, min notional,
  multiplier, funding interval) and the declared `data_version`. All values are exact `Fraction`s (or
  `Missing(reason)`); **no float is ever constructed** from a price, quantity or return.
* **`TrialResult`**: `series` (the net/gross/no-cost daily returns and the equity paths, per return day),
  `summary` (always), `packet` (only when materialized), `ic` (the IC series with timestamps),
  `day_records` (the event records: holdings, wallet, traded notional, costs, funding, exposures,
  turnover), the `cache_key` used and a deterministic `result_hash` over the canonical JSON of the
  result. Two runs on identical inputs produce identical hashes.

## 5. Region discipline (PD51): every read names a region and fails closed

C3 holds **no path** to the sealed-results store: `SEALED_RESULTS_ROOT` and `SEALED_RESULTS_DIR_NAME`
may not be named outside `aiquant/holdout/` (the C1 static guard), so the strongest statement holds —
the evaluator cannot address the sealed path at all. Every *row* read is gated separately:

| Table / artefact | `seal.Store` | Gate |
|---|---|---|
| hourly bars (`crypto_bar`), `funding_event` rows, mark bars, `universe_member` | `normalized_bars` | `require_in_region(context, store=…, day_iso=…)` per row-day |
| derived daily bars | `derived_daily_bars` | per row-day |
| feature-cache rows | `feature_cache` | per row-day, inside `FeatureCache.lookup`/`store` (the object holds the context; `row_days` is required) |
| the result packet / series write | `report_outputs` | per summarised day, inside `result.store_series` before the write |

Every gate runs at the **real** write/read site: the world loader and the world's readers
(`eval/world.py`), the feature cache's own `lookup`/`store`, and `result.store_series` (the
result-series write path) — so a store outside the declared region fails closed on the production
code path, not only at a seal helper.

The context is built only through `AccessContext.for_evaluator(calendar, declared_region=…)` (the C1
static guard forbids direct construction outside `holdout/`). The calendar is an input: a **real** run
builds it from the frozen partition (`RegionCalendar.from_search_spec(load_search_spec())`), while a
synthetic world declares its own (C5's rule; the C3 fixture declares 2026-03-01…09 to lie in the
discovery region — fixture `04_no_lookahead.yaml` `region_note`). A read outside the declared region
raises `SealedAccessError` with `REGION_OUT_OF_SCOPE` **before any value is returned**; the negative
tests read the fixture world with the real partition calendar (which places March 2026 in the holdout
region) and require the refusal, one store at a time.

## 6. The full packet vs the summary (a stated reading of [G p.20, 32])

[G p.20] lists the minimum result packet; [G p.32] requires that "daily strategy returns" be stored "for
statistical screening" and that high-resolution ledgers be "reconstruct[ed] … for finalists", with
shared primitives cached "by versioned keys". Reading, recorded here as required by plan §6 C3:
**every completed evaluation stores the daily net/gross/no-cost series and the summary moments**
(daily mean and standard deviation, the point Sharpe with its sample length and lag-1 autocorrelation,
turnover and cost totals, the funding total, the equity path end, the identity residual) — the
C4 family statistics need nothing else — while the **full `[G p.20]` packet** (cumulative equity,
maximum drawdown and duration, worst day/week, Sharpe with uncertainty, gross/net exposure, turnover,
costs by component, funding contribution, instrument concentration, monthly return panels, long-only and
short-only contributions) is materialized only for candidates reaching `screened` and above. The
evaluator never computes a packet field it does not store, and the summary carries the same
denominator convention as the packet. This split is a **stated reading**, reviewable, and it is what
makes the certification budget of plan §9 (4 × 100 × 1,000 evaluations) affordable.

Two packet fields are `null` with a named reason in the fixture world and must stay `null`:
`max_drawdown.duration_days` (`no_drawdown_interval` — no drawdown interval exists, so a `0` would
claim a measured zero-length drawdown) and `sharpe.uncertainty` (`block_bootstrap_block_exceeds_sample`
— PD37's smallest moving-block length, 7 days, exceeds the 5-day sample; C3-A3). A never-held
instrument's `funding_contribution` is `null` with reason `no_position` (C3-A4): a `0` would conflate
"never held" with "held and paid zero"; a held position whose settlement charge is genuinely zero is
reported as `0`.

## 7. Cache-key versioning ([G p.7]; fixture R17/R18, `05_cache_keys.yaml`)

The key is the fixture's construction, recomputed by this implementation from its own inputs
(verified against the pinned strings before this document froze):

```
material = "c3feature:v1"
         + "|data=" + data_version        # sha256 of the LF-joined hex digests of the world's tables,
                                          #   in the declared file order (R18: a fixture input)
         + "|op="   + program.canonical_hash          # a mask/expression change moves it
         + "|uni="  + sha256(universe_member table)
         + "|split=" + declared_region                # discovery (PD30); a validation run keys
                                          #   differently on identical bars
         + "|spec=" + spec_version        # sha256 of the canonical JSON of the frozen parameter block
         + "|node=" + node_key            # sha256 of "<node canonical>@hist=<h>d@uni=<u>@ops=<v>"
key      = "sha256:" + sha256(material)
```

* `feature_cache_key(request)` derives the key from **the request's own components**; a caller cannot
  pass a key independently of the material it claims to describe.
* `FeatureCache(context)` — the cache carries the run's `AccessContext`; `lookup(request, *,
  row_days, presented_key=None)` and `store(request, values, *, row_days)` gate **every** row-day of
  the array through `seal.require_in_region(..., store=FEATURE_CACHE)` before a value moves, and a
  `len(row_days) != len(values)` store refuses (the gate must cover every row written). The key
  semantics below are unchanged: (1) a `presented_key` different from the derived
  key refuses `FEATURE_CACHE_STALE_KEY` — this is the `[G p.7]` sentence "reusing a cache with a changed
  mask or vendor revision must fail visibly" (the fixture's `stale_universe_version` and
  `changed_split` rows); (2) an entry stored **under the derived key** whose recorded components differ
  refuses the same code (a mutated cache); (3) otherwise a hit returns the stored array and a miss
  computes fresh features and stores them. A **different** revision's key is a different entry: the
  changed-mask row is a miss, never a hit, and never a refusal.
* The `split` component is the run's declared region; `04`'s declared region is `discovery`
  (C3-A5: the plan's §6 C3 "spec" component and [G p.7]'s four components are carried as the fixture's
  five).

## 8. IC diagnostics ([G p.20]; S3)

`eval/ic.py` computes, per decision day with an available label, the cross-sectional Spearman
correlation between the decision's score (rank units, the score's own cross-section) and the label —
the close-to-close return of the following decision-to-decision interval — with ties averaged, the
label's **start and end instants saved** as ISO strings, `horizon_days`, `sampling_step_days` and an
`overlap` flag with the count of overlapping **adjacent** pairs. A label whose horizon exceeds the
sampling step sets `overlap: true` and the output states that instrument-by-time rows are not
independent trials. The last decision has no label: `null` with reason `label_beyond_sample_end`
(never `0`). The IC series' uncertainty follows the same rule as the account returns:
`block_bootstrap_block_exceeds_sample` when the series is shorter than PD37's shortest block. The IC
uses the same eligibility/score objects as the portfolio stage (one code path).

## 9. Metric conventions ([G p.20]; S2)

* The headline daily return is `equity_d / equity_{d−1} − 1` (the end-equity ratio); the
  constant-1.0-starting-equity denominator (PB5's xsmom reading) is published beside it as a labelled
  alternative (C3-A2: the two differ by ≤ 4e-9 here, and the labelled value is `Δequity / starting
  equity`).
* Daily account returns are the primary inference unit; the annualized mean is `daily mean × 365`
  (rendered at 20 significant digits) and is reported **with the sample length in days, the lag-1
  autocorrelation of the series and the frequency convention** ("once-daily returns, × 365") beside it;
  volatility scales by the square root only as a descriptive convention, so the point Sharpe is
  `mean/sd × sqrt(365)` with that convention stated next to it, no CAGR is reported as though the
  spread were a funded account, and no metric is reported without its denominator.
* Irrational renderings (sample sd, Sharpe) use `Decimal` at 80-digit working precision with
  `ROUND_HALF_EVEN` to 25 significant digits (the fixture's rule); an exact rational whose string
  exceeds the 200-character house limit is published as a 15-significant-digit decimal plus the
  SHA-256 digest of the exact fraction string (`fraction_digest`), so the value stays checkable.

## 10. Failure modes and refusal codes

| Code | Raised by | When |
|---|---|---|
| `UNCOMPILED_EXPRESSION` | C2's `accept_for_evaluation` | a raw string / parsed AST / any non-compiled object reaches the evaluator |
| `PORTFOLIO_RULE_NOT_FROZEN` | `acceptance.require_frozen_portfolio` | a portfolio object (or a program block value) that is not the frozen declaration — a different rule is refused, never interpreted |
| `FEATURE_CACHE_STALE_KEY` | `FeatureCache.lookup` | a presented key that differs from the key the request derives, or an entry whose recorded components differ from the derived key's |
| `REGION_OUT_OF_SCOPE` | `holdout.seal.require_in_region` | a read whose row is outside the context's declared region, or a `(role, region)` pair outside the role limits |
| `AVAILABILITY_AFTER_DECISION`, `AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION` | the availability check (C2's `refuse_non_strict`, reused) | a bar whose `close_time` is after / exactly at the decision instant; a funding settlement at the decision instant |
| `EVALUATION_INPUT_INVALID` | the world loader and the pipeline | a table row that violates the world's declared rules (a duplicated key, a non-monotone settlement stream, a missing declared instrument) |
| `OBSERVATION_MISSING` | the pipeline | a required observation is absent (carries a `[G p.7]` reason code and the instant) — a missing close marks no position, a missing fill bar stops the trade; **never valued at zero** |
| `SCHEMA_ERROR` | the funding/mark cross-check | the funding row's D98 mark disagrees with the mark bar opening at the same instant |

Every refusal is typed, carries its code and a machine-readable detail, and returns no partial result.
Undefined never becomes zero, and no statistic is computed on an undefined denominator.

## 11. Engine agreement (the parity ledger)

`eval/ledger_reference.py` is the slow event ledger of the fixture's `06_engine_agreement.yaml`
(side B): a wallet, positions with their average entry basis, cumulative realized P&L, fees, funding
and traded notional, updated event by event (settle-before-fill, [G p.17]'s suggested order) at the
00:00/01:00/08:00/16:00/23:59:59.999 event instants; the fast engine's funding stage uses the same
boundary, so a settlement exactly at the 01:00 fill charges the pre-fill book in both engines. A
sign **flip** closes the old side at the trade price and opens the new side at it (D121's
add-re-average / reduce-realize / flip-close-and-reopen), so the new position never inherits a basis
the new side never traded at. It **shares the frozen cost and funding
implementations** with the pipeline (`ledger.costs.CostModel.fill_cost`,
`ledger.costs.lot_round_toward_zero`, `ledger.funding.funding_charged`) and shares **no** pipeline
arithmetic, so a cost or funding bug cannot hide in a module both sides use and both engines must be
reconciled before promotion ([G p.19] "Unexplained P&L residuals block promotion"). The parity test
drives the same bars, fills and quantities and requires the daily account equities, positions, fees and
funding to agree **exactly** (residual 0 on every compared quantity; [G p.19]'s $0.01 small-fixture
tolerance is therefore not needed, which is the stronger claim the hand fixture can make).

## 12. Invariants

1. **Purity and determinism.** The pipeline is a pure function of `(compiled program, frozen portfolio
   specification, the world tables, the declared region, the declared cost model)`: no clock, no
   randomness, no network, and **no file IO** — the cost model is a declared input (`EvaluationRequest`
   has no default and no disk-reading fallback), so the evaluator opens no file at all. Two runs
   produce identical series, packets and hashes.
2. **Exact arithmetic.** Prices, quantities, weights, returns and every compared statistic are exact
   rationals; `Decimal` appears only where an irrational rendering is required (§9) and documented.
3. **No look-ahead.** Every read is availability-gated (D86/PD19/MEMBERSHIP_AT_DECISION); prefix
   equality holds on the whole pipeline, not per node; an extreme injected after a decision changes no
   earlier output.
4. **Missing is never zero.** Every absent value carries a `[G p.7]` reason (or the typed
   `not_in_eligible_universe`/`division_by_zero` markers); a skipped name holds its position, a
   computed zero exits (D128); a never-held funding contribution is `null`, not `0`.
5. **One code path.** The evaluator consumes only the compiled object and the frozen portfolio object;
   the IC and the portfolio share the score and eligibility objects; the parity ledger is a separate
   engine, not a second pipeline.
6. **Region fail-closed.** No read returns data before its region gate; no search-side module names the
   sealed-results root.
7. **The ledger identity holds exactly** at every event and every day (`equity = wallet + unrealized`,
   `equity_d = equity_{d−1} + gross − costs − funding`), and the residual is stored, not just checked.

## 13. Acceptance map (plan §6 C3 → named tests)

| Acceptance clause | Test |
|---|---|
| a hand fixture per pipeline stage | `tests/integration/test_c3_fixtures.py::test_c3_01_daily_bar_derivation_and_probes`, `::test_c3_01_gap_skips_the_node_with_the_operand_reason`, `::test_c3_01_features_scores_and_legs`, `::test_c3_01_execution_costs_and_rounding`, `::test_c3_01_funding_stage_and_boundary_settlement`, `::test_c3_01_day_four_series_walk_through`, `::test_c3_01_d128_exit_vs_hold` |
| one end-to-end trial with a hand-computed daily net series | `::test_c3_02_books_events_and_series` (every event record, the net/gross/no-cost series, the equity paths) |
| the complete `[G p.20]` packet + the null-with-reason fields | `::test_c3_02_packet_statistics`, `::test_c3_02_packet_components_and_concentration`, `::test_c3_02_packet_null_fields` |
| the cache-key test (version change invalidates; a stale cache fails visibly) | `::test_c3_05_cache_key_components_and_string`, `::test_c3_05_cache_hit_miss_and_stale_refusals`, `::test_c3_05_changed_spec_or_data_invalidates_the_key`, `::test_c3_cache_hit_is_used_and_reproducible`, `tests/unit/search/test_c3_eval_units.py::test_feature_cache_entry_components_must_match_the_key` |
| IC timestamps and overlap | `::test_c3_03_ic_observation_and_overlap`, `::test_c3_label_unavailable_is_never_zero`, `::test_c3_three_day_label_matches_the_overlap_fixture` |
| prefix / extreme / full equality on the whole pipeline | `::test_c3_04_prefix_equality_is_non_vacuous`, `::test_c3_04_extreme_injection` |
| the region negatives (an access outside the region fails closed) | `::test_c3_region_negatives_fail_closed` (four stores + the loader-level refusal), `::test_c3_no_module_outside_holdout_names_the_sealed_root`, `::test_c3_search_package_does_not_construct_access_contexts_directly` |
| two-run hash equality | `::test_c3_two_runs_are_bit_identical` (the same run twice: series, packet content, `result_hash`) |
| parity against the ledger on the reference expression | `::test_c3_06_engine_agreement` (the pinned event rows, the twelve agreement rows, the zero residual) |
| the evaluator refuses an uncompiled expression and a non-frozen portfolio rule | `::test_c3_01_refusals`, `tests/unit/search/test_c3_eval_units.py::test_require_frozen_portfolio_accepts_only_the_frozen_declaration` |
| §6.0 S1/S2 packet completeness, long/short contributions, the metric conventions | `::test_c3_02_packet_components_and_concentration`, `::test_c3_02_metric_conventions_beside_the_metric` |
| §6.0 S3 Spearman IC with timestamps and the overlap flag | `::test_c3_03_ic_observation_and_overlap` |
| §6.0 S25 prefix/extreme/availability on the whole pipeline | `::test_c3_04_availability_boundary_pairs`, `::test_c3_04_prefix_equality_is_non_vacuous`, `::test_c3_04_extreme_injection` |
| the daily series reaches C1's compressed store and reads back | `::test_c3_series_store_round_trip` (the zstd array, its pointer digest and the torn-file refusal) |
| the full-vs-summary split | `::test_c3_summary_always_and_packet_only_when_materialized` |
| the frozen portfolio construction, the sizing and the statistics at unit level | `tests/unit/search/test_c3_eval_units.py` (keys, digits, drift, turnover, Spearman ties, autocorrelation, the cost model, the refusal codes) |

## 14. Reported readings and fixture observations (neither side weakened)

1. **The prefix world's day-6 account day.** `04_no_lookahead.yaml` lists
   `equity_D6: {full: …, prefix: …, equal: 'true'}` while its own derivation states that the day-6
   account day "needs close(6); it is listed for the full run and marked as a NON-comparable output —
   the equality claim is not weakened by it, it is outside the claim". Reading applied: the prefix
   equality claim covers exactly the outputs both worlds can produce (scores, targets and quantities at
   D4/D5/D6 and the day-4/day-5 account days); the day-6 account day is **not** asserted, and a
   negative test proves the truncation is real (the prefix world refuses to mark the day-6 book because
   `close(6)` does not exist). No fixture *value* is contradicted. Reported, not silently resolved.
2. **The oracle's prefix check is vacuous.** `verify_oracle.py` lines 491–499 build `PRE` (the closes
   of days 0…5) and then call `run([4, 5, 6])` **without** passing it, so `eqp[6] == eqn[6]` is the same
   computation on the full data. The fixture's *values* are unaffected; this WP's prefix test therefore
   implements the truncation itself and asserts it is non-vacuous (reading 1). Reported as a
   fixture-side observation, not a value conflict; the oracle still reproduces 1,338 checks.
3. **PD9's min-notional is a two-step rule** as the fixture's own oracle model implements it (and as
   D128 requires): a rounded **target position** below the minimum is not created (`qq → 0`), and an
   **order** whose traded notional is below the minimum is dropped with the position unchanged. A
   single-step reading on the target alone would make a computed zero target un-exitable and contradict
   D128; a single-step reading on the order alone would contradict `01_stages.yaml`'s
   `min_notional_probe` (whose objects are the target's quantities and notional).
4. **The cost basis is the filled notional** (R5/[G p.17] literal), resolving C3-A8 in the fixture's own
   direction: the fixture's `traded_notional` is published per day so a weight-turnover reading can be
   recomputed from the same record.
5. **The turn-of-leg names.** A leg change makes one instrument's whole position exit and another's
   enter in the same day; the long-only/short-only contributions are attributed **by side**, not by the
   day's selected name (the fixture's `d7_composition`/`d8_composition` derivations), and the valuation
   is the same `q_old(fill − close_{d−1}) + q_new(close_d − fill)` decomposition the day's gross P&L
   uses.
6. **`worst_week` and `peak_days`.** The week return is `equity(last return day of the ISO week) /
   equity(the previous return day, or the starting equity)` − 1 (the fixture's W10/W11 rows);
   `peak_days` counts the days on which a drawdown interval begins (the fixture's `0` with "no day is a
   drawdown peak"). The fixture exercises only the zero-depth case; no other value is invented.
7. **The evaluator's data version is an input.** `[G p.7]`'s "data version" is a property of the rows
   read. For the hand fixture the world declares the fixture's own R18 construction (the LF-joined hex
   digests of the five release tables in file order) so the key strings reproduce bit-exactly; a real
   run passes the release digest of the region it read (PB1/PB2), and nothing in this module invents a
   version.

## 15. Readings and discrepancies the implementation revealed (reported, not silently absorbed)

Each item below is a place where the frozen documents did not agree with each other or with their own
arithmetic. The implementation follows the reading named. Items 2–5 were **closed by the independent
fixture author's re-derivation** (commit `feb3610`, merged `c9638fe`): the fixture cells were corrected
to the arithmetic both sides already agreed on, so the tests assert the single corrected value and the
old two-sided recording is gone (it pinned a claim the fixture no longer makes). Item 1 and items 6–8
remain open readings; for those the test asserts **both** sides of the discrepancy so it stays visible,
and nothing was weakened:

1. **The ordering key of a `rank` score (a cross-fixture interaction, implemented reading).**
   `[G p.27]` and the fixture's own pipeline order the cross-section by the compiled score descending
   with PD5's "instrument id ascending" tie-break. C2's `rank` operator (ratified R10 and pinned by
   `tests/unit/search/test_dsl_library.py::test_rank_normalisation_and_tie_break`) breaks a tie by
   instrument id in the **ascending-position** sense, which assigns the smaller id the *lower* rank —
   the opposite of PD5's ordering sense at a tie. The C3 fixture's published orders (D6 and the
   load-bearing D8 tie) are the PD5 orders: its own oracle derives them from the *pre-rank* operand
   (`sorted(IDS, key=lambda s: (-delta[s], s))`). The evaluator therefore orders by the score's
   ordering operand when the score's root is `rank(x, universe=…)` (`scores.ordering_operand`) and by
   the score itself otherwise; every D4–D8 order row, the D8 long leg and the whole end-to-end trial
   reproduce. Escalated for the controller: either C2's rank tie sense or the fixture's D6/D8 order
   rows would have to change for the two to agree without this step.
2. **CLOSED (feb3610): `ann_mean_x365` is now the exact decimal; the double rendering is labelled.**
   The fixture previously stored `"%.20g" % float(mean × 365)` (`0.86047262461337958861`) as the value.
   The corrected fixture stores the exact 20-significant-digit product `0.86047262461337954889` under
   `ann_mean_x365` and the IEEE-754 rendering under the labelled, display-only
   `ann_mean_x365_float64` ("the earlier fixture revision stored this rendering under the unlabelled
   key" — its own derivation). The packet publishes the exact decimal in `annualized_mean_x365` and in
   `annualized_mean_x365_exact` (the two fields coincide now that the value is exact);
   `packet.fixture_twenty_sig` reproduces the labelled `ann_mean_x365_float64` rendering and no
   arithmetic uses a float. `test_c3_fixtures.py::test_c3_02_packet_statistics` compares both packet
   fields as `Decimal` and checks the rendering helper against the labelled key.
3. **CLOSED (feb3610): the per-leg funding cell is the exact product.**
   `01_stages.yaml` `stage_7_funding.day_4.settlement_08_payment_DDD` previously stored
   `494347/250000` (`1.977388`, the exact product truncated to six decimals) while its own derivation
   stated `(-102989/1000) × 96 × (-2/10000) = 1.9773888 = 308967/156250`. The corrected cell stores
   the exact fraction (the `settlement_08_payment_total` `7488087/2500000` and the day total
   `3780483/1250000` are unchanged). `test_c3_fixtures.py::test_c3_01_funding_stage_and_boundary_settlement`
   now asserts that single stored value against the product, the evaluator's charge and the totals
   chain.
4. **CLOSED (feb3610): `gross_weight` uses the day's END-equity denominator.**
   `02_end_to_end.yaml` previously stored the starting-equity ratios (`20065.404/100000 = 0.20065404`)
   while its derivation named "gross exposure / equity". The corrected fixture stores the exact reduced
   fractions over the day's end equity (`d4 20065404000000/100268454693697 = 0.200116817…`), the
   reading fixed by R13 ([G p.19] "total absolute exposure <= 1.0 times equity", [G p.20] end-equity
   accounting; the constant starting-equity denominator is R9's labelled return-series alternative
   only). `test_c3_fixtures.py::test_c3_02_packet_components_and_concentration` asserts each packet
   weight equals the fixture's fraction and `gross_exposure / equity_end` exactly.
5. **CLOSED (feb3610): the injected D7/D8 equities re-evaluate the injected world.**
   `extreme_injection`'s two later cells previously came from the oracle's `run(..., closes=INJ)`
   reusing the `BOOK` dictionary computed from the **un-injected** closes. The corrected oracle derives
   each decision's legs from the closes it is given, and the fixture re-derives both cells end to end:
   the injected D7 long leg is AAAUSDT (restating the D6 long), `equity_D7_injected =
   101391124795617/1000000000` and `equity_D8_injected = 101670590849211/1000000000`
   (`equity_D6_changed` is unchanged at `101125883232073/1000000000`). The evaluator's pipeline
   reproduces both injected account days exactly, so
   `test_c3_fixtures.py::test_c3_04_extreme_injection` asserts them (and the injected D7 long leg)
   alongside the unchanged D4–D6 outputs; the frozen-book comparison is gone.
6. **The prefix world's day-6 account day.** `04_no_lookahead.yaml` lists
   `equity_D6: {full: …, prefix: …, equal: 'true'}` while its own derivation says the day-6 account
   day "needs close(6) … it is outside the claim", and the oracle's prefix check is vacuous (it builds
   `PRE` and then calls `run([4, 5, 6])` without passing it). The implementation's prefix test
   truncates the world after day 6 (every table cut on the same boundary), so the D4–D6 decisions and
   account days are all comparable and the equality claim reproduces **non-vacuously**: the day-7 and
   day-8 bars are demonstrably absent, a run needing them refuses, and the D6 decision's own
   `read_days` show it read the day-5 bar rather than the day-6 one.
7. **`days_available_for_a_3day_label` and the overlap illustration.** The fixture's derivation
   ("a 3-day label at day d needs close(d+2)") and the label formula its own example uses
   (`close(d-1+h)`) are off by one, and the overlap illustration's sequence `[D5, D6, D7]` cannot
   close a 3-day window under either. The implementation's availability rule (the world carries both
   closes **and** the decision grid covers the window's right edge) reproduces every pinned,
   machine-checked outcome: four 1-day labels over D4…D8 with the last one `null` +
   `label_beyond_sample_end`, two 3-day labels over D4…D8, and the overlap count
   (`step < horizon` ⇒ 2 adjacent pairs for three consecutive days). The illustration's label *value*
   is asserted directly against the world's closes (`close(7)/close(4) - 1` per instrument).
8. **The IC's dependence-aware uncertainty.** PD37's shortest moving-block length (7 days) exceeds
   both the fixture's five-day account series and its four-observation IC series, so both publish
   `null` with `block_bootstrap_block_exceeds_sample` (the fixture's C3-A3 reading). The minimum-length
   rule itself belongs to C4 and is not invented here.

## 16. The declared tunable parameter's value binds at evaluation (P1-REAL-0007)

**The finding.** The first multi-round real campaign (P1-REAL-0007, attempt `A0003`) declared the
prompt's own tunable — `declared_parameters: [["cap", <number>]]`, the symbol its mask reads — and
its walk died with

```
evaluation_failed:ValueError: panel cannot provide the parameter 'cap'
  src/aiquant/search/dsl/library.py:228 in evaluate (the field lookup's refusal)
  src/aiquant/search/dsl/library.py:258 in evaluate_all
  src/aiquant/search/eval/scores.py:163 in score_rows (the mask's array)
  src/aiquant/search/eval/evaluate.py:186 in evaluate_trial
```

(the frames are the pre-fix tree's own lines, on the path the mask's `evaluate_all` takes: a mask
reading `cap` reaches the engine's reference branch with no field to read)

R20 (section 3 above) makes a bare name outside the declared field table a **declared parameter
symbol**; `compiler.compile_source` typed it (`cap`, type `volume`) and counted it
(`parameter_count: 1`), the critic's `dependent_on_unavailable_inputs` accepted the proposal because
`Variant.declared_parameters` carried it (C6-R15), and the prompt's own worked example teaches
exactly that source. Nothing ever **bound** the declared value: the evaluation's only input for a
reference was the panel, so the reference engine looked `cap` up as a column and refused. The
`tunable_parameters_max: 2` budget leaf ([G p.35]) and the DSL's parameter table exist precisely
because a declared tunable is a first-class input, so this is a missing binding, not a missing
feature.

**The reading (implemented).** The value a declared tunable takes is **the declaration's own exact
rational**, bound at evaluation ([G p.27]: "The funding cap has to be declared before evaluation;
searching several caps creates several trials"; [G p.26]: "A parameter change … must be traceable"):

* `EvaluationRequest.declared_parameters: tuple[tuple[str, Fraction], ...]` is the declared input of
  a walk, passed straight from the proposal's `Variant.declared_parameters` by the pipeline
  (`campaigns/pipeline.py`, `_Walk` carries it per evaluation so a cost scenario and a neighborhood
  slot of one candidate are the *same* declaration's walks).
* `evaluate_trial` binds it once, through `evaluate._declared_parameters_of`, and passes the
  result to `score_rows`/`auxiliary_rows` → `library.evaluate`/`evaluate_all`, which resolve a
  reference the field table does not carry from that table and nothing else. A **field reference
  never reads the declaration** (the field table is consulted first), so a declared name can never
  shadow a field.
* The value behaves exactly like a numeric literal of the same exact value (T7's unit-polymorphic
  rule): `quote_volume < cap` with `cap = 1/100` is `quote_volume < 1/100`, and the two spellings
  evaluate to identical arrays while keeping different canonical texts and hashes (CR4 keeps the
  symbol — the value is a declared input, not a folded constant).
* The binding is **validated against the parse-stage symbol set** the unit reads
  (`parameter_symbols` over every compiled expression — the same classification the critic's
  available-input check reads), not against `CompiledProgram.parameters` alone. The two agree on
  every operand the type walk visits; they differ on `clip`'s two bound arguments, which the type
  walk does not visit, so a symbol written there is in no parameter table while the engine still
  resolves it (reported below). The parse-stage set is the fail-closed choice.
* A walk **refuses** (`EvaluationInputError`, the evaluator's own typed refusal) when a symbol the
  unit reads has no declaration, when a name is declared twice ("a declaration is never silently
  dropped or doubled", the R4/FR-2 rule) or when a value is not an exact rational (the engine never
  compares a float, C2 invariant 6). A declaration the unit does not read is inert: it binds no
  reference, so it changes no value, and policing a proposal's declaration hygiene is not the
  evaluator's job (the critic reads what the source *references*).
* **Cache rule.** The feature-cache key is built from the node's canonical text, which carries the
  symbol and never the value (§7). A **score node that reads a declared symbol** is therefore not
  described by that key and is never served from it (nor stored under it): the walk recomputes the
  array, exactly as the mask and the ordering operand already are (`auxiliary_rows`). A unit that
  reads no symbol keys byte-identically to before, so every certified path is unchanged.
  *Escalated*: whether the key material should instead carry the referenced declared values is a
  key-construction change (the fixture pins that construction) and is not decided here.
* **One reading is recorded for ratification, not decided** (`specs/c6_design.md` C6-R17): the
  pipeline's dedup key is the canonical hash, which cannot separate two declarations of one text, so
  a candidate that reuses an already-evaluated specification **under a different declaration** is
  refused visibly (a pre-evaluation refusal with its own code, C6-R10's shape) instead of being
  handed a walk that ran under another value. Whether the pipeline's dedup, budget and record
  identity should carry the declared values (so that [G p.27]'s "several caps" really are several
  trials) is a C1/C6 identity question with a record-shape consequence — options in the escalation.

**A reported compiler gap (reported here; fixed by the C2 bound-walk fix D155 commissioned).**
`clip`'s second and third arguments are not visited by the type walk (`types.check_node`'s `clip`
branch checks `args[0]` only), so `clip(close, x, 3)` compiles with `parameter_count: 0` while
`unit_inputs`/`parameter_symbols` see `x`: a tunable
written in a bound escapes `tunable_parameters_max` ([G p.35]) and its type inference. The
evaluation side is fail-closed against it (the symbol must still be declared, and then binds); the
compiler-side count is a C2 finding for the fixture channel (are clip's bounds literals-only, or
typed operands?).

*Resolved (the C2 bound-walk fix D155 commissioned; `specs/c2_design.md` §3.2 FR-6).* The fixture channel's
question is answered **typed operands**: the type walk now visits both bounds and anchors an untyped
one to the clamped series' type by the same rule (R20), so `clip(close, x, 3)` reports
`parameter_count: 1` and `x: price`. Two corrections to this paragraph, measured on the pre-fix tree
(commit `1b1bccf`) and pinned as tests: the count escape was the **parameter table** and the bound
node's type (the [G p.27] parameter-count summary, the [G p.26] trial identity), **not**
`tunable_parameters_max` — `compiler._check_parameter_count` reads the parse-stage symbol walk
`parameter_symbols`, which reads every argument, so a third tunable in a bound always refused
`TOO_MANY_TUNABLE_PARAMETERS` (pinned in
`tests/unit/search/test_dsl_compiler.py::test_two_tunables_plus_one_in_a_clips_bound_refuse_on_the_budget`);
and no canonical byte moves, because CR9 hashes the text the parse stage built
(`test_a_clips_bounds_do_not_move_the_canonical_bytes`). The fail-closed evaluation reading above is
unchanged and stays the belt to this fix's braces.

**Tests with teeth.** `tests/unit/search/test_c3_declared_parameters.py` (the declared value is the
one the mask uses — cells derived from the panel's own `eligible`/`quote_volume`/`close` columns; a
bound symbol and the literal source evaluate identically; two tunables at the certified ceiling; an
undeclared symbol and a malformed declaration refuse typed; a declaration never shadows a field and
an unread one is inert; a declaration-dependent score node is never served by the feature cache)
and `tests/unit/search/test_p1_request_vocabularies.py::test_the_example_passes_the_parser_the_compiler_and_the_evaluation`
(the prompt example's full path, with the undeclared twin refusing).
`tests/unit/campaigns/test_c6_runner.py::test_the_campaign_binds_the_proposals_declared_parameter`
(three declarations of one source admit five, three and none of the world's eligible names end to
end) and `::test_a_redeclared_specification_is_refused_never_handed_another_value` (the C6-R17
reading, with the identical-declaration duplicate asserted beside it). The pre-fix behaviour is
reproduced by reverting the two engine lines: the same tests fail with exactly the campaign's
`ValueError: panel cannot provide the parameter 'cap'`.
