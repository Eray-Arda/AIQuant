# Runner phase 2b design: the equity ACCOUNT path through the WP3 segmented engine

Status: builder deliverable, written before code (fullstack-guardian step 3, project rule
"First write `specs/<wp>_design.md`"). Frontend perspective: N/A (no UI); Backend and Security
perspectives apply (section 11). This file is NEW; no existing spec is modified.

Sources read in full before writing this: `tests/fixtures/hand/runner_account/SCHEMA.md` and all of
its YAML/CSV/`MANIFEST.sha256`; `docs/decision_log.md` (D49, D51, D52, D55, D63, D68, D69,
D71-D78, D80, D81, D82-D88, D96, D99); `specs/wp3_conventions.md` v1.3 in full (C01-C28,
P1-P31, U15-U26); `specs/wp9_conventions.md` M08/M09; `specs/runner_design.md` sections 4 and 7;
`src/aiquant/runs/` in full; `src/aiquant/engine/{ref_simulator,vector_engine,scenario,ledger,
numeric,errors}.py`; `src/aiquant/equity/{calibration,corporate_actions,universe}.py`;
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` pages 7, 8, 9, 10, 12, 20, 33.

Traceability: plan WP3/WP9/WP10/WP12, [G p.8] "A deterministic execution convention", [G p.8]
"Terminated securities", [G p.9] ("Cash left by an unfilled trade stays cash"), [G p.12]
("failed results are kept"), [G p.20] ("Minimum result packet").

## 1. Scope

In scope:

1. `src/aiquant/runs/phase2b.py`: for each factor (`momentum`, `lowvol`) and each portfolio label
   the phase-1 factor code fixes (`FUNDED_RESEARCH_PORTFOLIO`, `ECONOMIC_FACTOR_SPREAD`; D69 "one
   continuous engine account per factor and label", M08), drive the REAL-DATA legs into ONE
   continuous segmented WP3 account (C26) over every NYSE session from the first decision date to
   the data end (fixture reading R2: "every NYSE session", because the borrow rule is per listed
   session and a sparse list would under-accrue it), at each D49 cost multiplier (1x/2x/3x) and for
   each D76 recovery variant.
2. `src/aiquant/runs/report2b.py`: `reports/runner/account_performance.{json,md}` (committed
   aggregates) and `data/reports/runner/account_daily.parquet` (gitignored detail).
3. `tests/integration/test_phase2b_fixtures.py` + `tests/unit/runs/test_phase2b*.py`.
4. `make runner-account`.

Out of scope, by construction not reachable: the academic `ACADEMIC_CLOSE_TO_CLOSE_GROSS` path
(that is the phase-2 academic deliverable, not this one); any combination of segments for Sharpe,
drawdown or turnover (U21); the WP12 comparison packet; a crypto or benchmark path.

## 2. [G] page map

| [G] | Used for |
|---|---|
| p.7 | missing is never zero, every missing value carries a reason code; decimals or checked precision for the ledger |
| p.8 | signals at the close of month m, targets frozen, execution at the next session's open **with costs**; drifted pre-trade weights; borrow accrued on actual short notional at the declared daily rate; "If historical borrow availability and fees are absent, label the result a cost scenario, not an executable net equity strategy"; terminated securities are never dropped, never liquidated at a convenient price |
| p.9 | equal weights within each leg; the two portfolio conventions and their distinct labels; "A security excluded at the next decision is exited under the ordinary execution convention"; "Cash left by an unfilled trade stays cash"; unavailable rebalance below 100 names / 20 per leg |
| p.12 | "Preserve the original failed results"; a rejected run produces no result |
| p.20 | the minimum result packet: cumulative equity, maximum drawdown and duration, worst day/week, daily mean and standard deviation, Sharpe with uncertainty, gross/net exposure, turnover, costs by component, funding contribution, monthly return panels, long-only and short-only contributions; "Report sample length, autocorrelation and the frequency convention beside the metric" |
| p.33 | the account is built from hand-calculated answers first; the next-session execution path is a separate, labelled account simulation |

## 3. Data contracts

### 3.1 Inputs

* `world: RunnerWorld` (real or synthetic) and `dates: Sequence[date]` (the month-end decision
  sessions, `runs.real.decision_dates_for`) and `phase1: Phase1Parameters`; the phase-1 pipeline is
  run inside this module (see 3.2) so the legs are exactly the phase-1 factor code's.
* `Phase2bParameters.from_spec(spec, starting_cash=...)` reads from the FROZEN spec only
  (`require_frozen`, D66/D81: `FROZEN_v2`) and cross-checks every value against the code constants:

  | spec path | code use |
  |---|---|
  | `costs.execution_cost_bp_per_side` (10, D49) | 1x cost rate `10/10000` |
  | `costs.cost_scenario_multipliers` (`[1, 2, 3]`, D49) | the scenario multipliers |
  | `costs.borrow_rate_per_year` (`0.0025`, D49) | cross-check |
  | `costs.borrow_rate_per_session` (`0.0025/252`, D49) | `borrow_rate_daily` |
  | `costs.borrow_sessions_per_year` (252, D49) | cross-check of the two above |
  | `costs.rebate` (`none`, D49) | cross-check |
  | `costs.net_result_label` (`cost scenario`, D49) | cross-check of the engine's label |
  | `terminal_events.recovery_scenarios_fraction_of_last_valid_close` (`["1.0","0.7","0.0"]`, D55) | the D76 variants |
  | `terminal_events.headline_selects_a_scenario` (`false`, D55) | the report states no headline |
  | `labels.strict_portfolio_label_exposure` (`true`, D52) | cross-check |
  | `labels.end_of_sample_liquidation` (D52) | the end-of-sample statement |
  | `labels.funded_gross_exposure` / `economic_factor_spread_gross_exposure` / net | cross-check |

  **`starting_cash` is not a frozen spec value.** It is a scale-only runner parameter
  (`--starting-cash`, default `1000000`, the value the hand fixture uses). [G p.9] fixes the weights
  `+0.5 / -0.5` and returns are scale-invariant, so the level changes no ratio. Reported in the
  header as a runner parameter and escalated (section 9, E-4).

### 3.2 The account plan (per factor, per label)

`plan_factor_months(phase1, factor)` yields, per decision date, the phase-1 `RebalanceOutcome`:
`available`, `reason_code`, `details`, `leg_size`, and the target weights
`outcome.weights_for(label).weights` (exact `Fraction`, M08: `+1/(2k)`/`-1/(2k)` funded, `+1/k`/`-1/k`
spread). The segment tag is the label for an available month and `FLAT_UNAVAILABLE` with an empty
(all-zero, C24) weight map for an unavailable one (D63, D69). Consecutive equal tags are ONE
segment (C27 rule 1, D73 U16).

The account **asset set** is the union of the leg names of every available month of the factor
(a factor whose whole run is flat has no leg name and holds cash only: a legal degenerate account,
never an error).
Names that enter later must still be quotable after they leave (a position persists until an
ordinary exit), and a name that is not in a month's target map has target weight 0 (C03).

### 3.3 The engine scenario

The `Scenario` is built as the engine's typed model (section 9 E-1 explains why the YAML loader
cannot be used for real-data weights) and then validated by the engine's own whole-scenario
dispatcher `aiquant.engine.scenario._cross_check` — C08, then U6, U5, C25 (segments) or
`PORTFOLIO_LABEL_EXPOSURE_MISMATCH`, then the terminal-event and U23 rules, in the documented order.
No rule is re-implemented here.

* **The C02 fill price comes from the release, not from the phase-1 world.**
  `runs.real.build_real_world` reads a close-oriented subset of `simfin_equity_bar` (the phase-1
  count path never needs an open), so `world.bars` has no `Open`; the normalized release does carry
  it. `runs.phase2b.with_open_prices` reads the release's `(SimFinId, Date, Open)` slice and
  left-joins it onto `world.bars` — leaving the shared builder's column set CLOSED for every
  phase-1 call — refusing duplicate release keys, refusing a bar row with no matching release row,
  checking the row count, and re-sorting by `(SimFinId, Date)`. The report header records the
  release id and file digest the fill prices came from (`fill_price_source`). This was the one
  integration gap the fixture world could not catch: the fixture supplies `Open` itself, so the
  first real run died with "the bar frame has no Open column" at `_market_rows`.
* `assets`: `Asset(id, "raw")` (C02, P3). Prices are the RAW contemporaneous prices:
  `raw = split-adjusted bar x cumulative_split_factor` (`equity.corporate_actions.
  reconstruct_raw_close`, D41/D45) applied to BOTH `Open` and `Close` (the engine needs the fill
  price at the open, C02).
* `sessions`: every NYSE session in `[first decision date, export_last_date]`, ascending, each with a
  quote for every asset. A quote is missing (`open` and `close` both `None`, C10/C22) when the bar
  is not usable (zero-OHLC row -> the WP4 reason: `no_trade` for volume 0, else `unknown`), when
  there is no row before the first row (`pre_listing`), no row after the last row (`terminated`,
  D65/D78 U-R4) or an interior gap (`unknown`).
* **D104 (real-data edge): a usable row whose Close rounds to `0.00` is a QUOTE, not a missing
  price.** The position is marked at `0.00` at that close and the one-period return is `-1` in the
  limit ([G p.8] `(P_end + D)/P_start - 1`), never a stale carry and never a rejection; nothing in
  this package divides by a price. A raw OPEN of `0.00` is a different case: C03 sizes an order as
  `target_notional / open`, so a zero open cannot price a fill, and a quote with an open and no
  close (or the reverse) is the half-missing quote U2 leaves unspecified and the engine refuses.
  Such a row is therefore not tradable and is reported unusable with reason `unknown` (reading
  D104-R); the last valid close still carries the position (C10). The hand fixture encodes a zero
  bar as a MISSING row (`synthetic_account_world`, its SCHEMA section 2.2), so the two conventions
  never meet in the fixture world.
* `dividends`: every non-null vendor `Dividend` of an account asset dated inside the session list
  (C07: credited on the ex-date, entitlement = the shares held at the previous close).
* `splits`: every accepted dated split event of an account asset inside the session list (C09).
* `terminal_events`: the D76 RESOLVED events (D76: "the runner supplies the terminal event as
  RESOLVED with proceeds = fraction x the last valid close"), effective on the first session after
  the asset's last row, for every account asset whose data end inside the window. An asset with zero
  shares receives proceeds of zero, which is the exact effect of the event.
* `targets`: one per decision date, with the tag of 3.2.
* `fill_overrides`: none. A data-driven run supplies no override (D80 R-3, U26 (c) is 0 by
  construction); the runner therefore never exercises `U26_RETRY_AFTER_UNFILLED_OVERRIDE`.
* `cost_rate`: `total = multiplier x 10 bp` with the whole amount in `fee` and `half_spread =
  slippage = 0`. D49 fixes only "10 bp per side of traded notional"; the [G p.18] 5/2/3 split is
  explicitly "illustrative assumptions, not a venue fee quote ... NOT a project cost scenario"
  (C05 P8), so no component split is invented (escalation E-3).
* `borrow_rate_daily` = `0.0025/252` in EVERY scenario (D49: the multiplier scales the execution cost
  only; the fixture's reading R6 agrees).
* `borrow_data_provenance`: `None` (absent), so the C17 label rule applies (D19).

Cost-scenario runs share one built document; the 2x/3x and the recovery variants are
`dataclasses.replace` on the validated `Scenario` (only `cost_rate.total` resp. the terminal
`proceeds_per_share` change, and neither can affect any validation rule that reads weights or tags).
2x/3x differ from 1x in their realised path, so they are simulated separately, never scaled.

### 3.4 Output

`reports/runner/account_performance.json` (schema `runner_phase2b_account_v1`, sorted keys, no
clock, no float, exact numbers as `{fraction, decimal, decimal_is_exact}`, a fraction longer than
200 characters as `{decimal, fraction_sha256, fraction_chars}` — the runner's existing rule,
`runs/report.py` design 4.3). Header: run kind, release ids (`table@version`), file SHA-256 of every
table, date of the run's decision dates, calibration spec (path, status `FROZEN_v2`, SHA-256, every
checked parameter), code commit and package source digest, the SEC index digest, the phase-1
readings used, and the limitations. Then `accounts` (one entry per factor x label x cost multiplier
x recovery variant), `months`, `raises`, `segment_combination` and `summary`.

Per account entry: `status`, `path` (`NEXT_OPEN_EXECUTION`, M09), the engine's `labels` (C17/D19),
the account-level **facts of the continuous ledger** (starting cash, final equity, total execution
costs, total borrow, total traded notional, total dividends, executions, retries, corporate actions
by kind, the daily-series SHA-256, the session count) and `segments`. Per segment the [G p.20]
packet: cumulative equity path (start/end, return), maximum drawdown and its duration (peak session,
trough session, peak-to-trough sessions, recovery sessions or `null`), worst day and worst week,
daily mean and sample standard deviation, Sharpe with uncertainty, the closing gross/net exposure
and their maximum, traded notional, per-execution `turnover_realized` / `turnover_intended` (C06,
P9), costs and borrow totals, the monthly return panel, and the long-only / short-only
contributions.

`data/reports/runner/account_daily.parquet`: one row per (factor, label, cost multiplier, recovery
variant, session) with the close equity, cash, net and gross market value, short notional, borrow
accrued, period return, segment id and the execution's traded notional/costs. Sorted; deterministic.

## 4. Invariants

* I1 **Ledger identity on the account series** (C19, P21): at every close of every run
  `equity - previous_equity == dividends - costs - borrow + price_pnl` exactly, which the engine
  already checks (`check_ledger_identity`); the runner re-derives it from the published event log
  and refuses to publish a series whose residual is non-zero. Under `decimal34` the residual is
  bounded by the engine's rounding budget (`numeric.Arithmetic.budget`), reported per run.
* I2 **Continuity** (C27 rule 3): `prod(1 + period_return) == final_equity / first_start_equity`
  for the whole account, and `prod(1 + segment return) == the same` for the segment chain. The
  engine computes both; the report publishes both and the equality flag.
* I3 **Legs chain**: for every session, the product of `(1 + observation return)` over the
  `segment_series` observations equals `1 + period_return`.
* I4 **No headline**: the report contains no key that selects one recovery variant (D55/D76); each
  variant is a peer entry, and the summary states `headline_available: false`.
* I5 **U21 is not decided**: no statistic combines labelled segments. Sharpe, drawdown, worst
  day/week, daily mean/sd and the monthly panel are published per segment; the account level
  publishes only arithmetic facts of the continuous ledger (levels and totals). The report carries
  `segment_combination: {status: "withheld", unresolved: "U21", reason: ...}`.
* I6 **A raise is a recorded outcome, never a swallow** (D74, D77): every `U23_*` / `U26_*`
  `UnsupportedScenarioError` raised by the engine — at LOAD (the C25/U23 whole-scenario rules) or at
  RUN time (the four U26 cases) — is caught, recorded with its exact code, session (only when the
  location IS a listed session), decision date, message and affected names, and published; the
  month it belongs to is `unavailable`; the run CONTINUES with every other factor, label, scenario
  and recovery variant. The engine produces no partial event log, so an account with a recorded
  raise publishes no series (`status: "unavailable"`, `final_equity: null`): nothing is invented to
  fill the gap. No other engine error is caught.
* I7 **Determinism**: two runs give byte-identical JSON, markdown and detail parquet; no clock, no
  randomness, sorted keys and lists, no iteration over an unordered set.
* I8 **Missing is never zero**: an undefined statistic (zero standard deviation, fewer than two
  observations, no recovery, an empty month) is `null` with a reason string, never 0.
* I9 **The end-of-sample report is never relabelled** (D52): no liquidation target is added and no
  liquidation is folded into the last segment; the last close equity is the last published equity.
* I10 **The real run uses `decimal34`** (D21: "exact mode is impractical beyond fixture size"),
  the synthetic fixture run uses `"exact"`. The precision is recorded in the header. The engine
  returns `Fraction` in exact mode and `Decimal` in decimal34 mode, so every numeric leaf of the
  event log is converted to an exact `Fraction` (`Fraction(Decimal)` is exact) ONCE, in place, before
  any statistic reads it; a copy would double the peak memory of an account that holds one position
  entry per asset per session, and no arithmetic mode is handled twice. The two modes are asserted
  to land on the same account (final equity within 1e-10 relative, `tests/unit/runs/test_phase2b.py`).

## 5. Behaviour

1. Validate the dates (`_validate_dates` of phase 1 is reused through `run_phase1`).
2. Run the phase-1 pipeline once (`run_phase1`) to obtain the formations of both factors.
3. For each factor and label: build the plan (3.2), the asset set and the session/quotes/corporate
   actions (3.3), the engine `Scenario` and its `_cross_check`.
4. For each cost multiplier and recovery variant: validate and simulate. A `U23_*` / `U26_*`
   raise is recorded against the account and the month it names, the account publishes no series,
   and the loop continues with the next multiplier, variant, label and factor.
5. Compute the [G p.20] statistics from the event log.
6. Build every artifact in memory, then write atomically; a failure writes nothing.

## 6. Failure modes

| Failure | Behaviour |
|---|---|
| spec not `FROZEN_v2`, or a spec value disagrees with a code constant | `RunnerError` before any data is read |
| a value of `costs.borrow_rate_per_session` that is not `borrow_rate_per_year / borrow_sessions_per_year` | `RunnerError` |
| a phase-1 formation missing for a factor/date | `InvariantViolationError` |
| a decision date with no later listed session in the account's session list | `InvariantViolationError`: nothing is defaulted (C01) |
| engine `U23_*` / `U26_*` | recorded (I6), the account publishes no series, the run continues |
| engine `U1_*`, `U2`, `U3`, `U4`, `U6`, `U7`, `U8`, `U9`, `U11`, `U12`, `U13`, `TERMINATED_WITHOUT_EVENT`, `DOUBLE_COUNTED_DIVIDEND`, `LedgerIdentityError` | propagate: the run stops and writes nothing (these are runner or data defects, not documented open cases) |
| ledger residual beyond the mode's budget | `InvariantViolationError` |
| the detail parquet cannot be written | nothing is written |
| the release has no `Open` column, a duplicated `(SimFinId, Date)` key, or a bar row with no matching release row | `RunnerError` before any account is built (the C02 fill price is never defaulted) |

## 7. Acceptance tests

| Acceptance | Test |
|---|---|
| manifest guard first | `test_phase2b_fixtures.py::test_manifest_guard` |
| every value of 01 (U, pre-exclusions, N, k, availability, ranked positions, legs, weights, segment tag) | `test_file_01_*` |
| every value of 02 (per-event holdings, cash, equity, traded notional, costs, borrow, the C19 identity, the segment series and the segment records) | `test_file_02_*` |
| 03: the flat decision, the D72 blocked exit, `not_fully_flat`, the residual exposure, the retry, the flat segment record, the D77 key group, the U26 (a) raise | `test_file_03_*` |
| 04: the three D76 variants side by side with the affected weights, no headline | `test_file_04_*` |
| 05: the 1x main series, the 2x and 3x scenarios, the label reading | `test_file_05_*` |
| 06: the D71 boundary attribution at both switches, the account continuity, the end-of-sample report | `test_file_06_*` |
| the ledger identity on the account series | `test_ledger_identity_*` (I1) |
| determinism, two runs identical | `test_determinism_*` (I7) |
| the D74/U26 recording path | `tests/unit/runs/test_phase2b_raises.py` |
| the report contains no variant headline (I4) and no combined segment statistic (I5) | `tests/unit/runs/test_phase2b_report.py` |
| branch coverage of the new modules >= 95% | `pytest --cov=aiquant.runs.phase2b --cov=aiquant.runs.report2b --cov-branch` |

## 8. Readings taken (escalated in section 9, not decided)

* R1 The account session list is every NYSE session from the first decision date to the data end
  (the fixture's R2, applied to the run's own window).
* R2 The `prior_close_to_open` leg of an execution carries no `costs_charged_at_open` /
  `borrow_accrued_at_close` keys (the engine) although the fixture writes explicit zeros there;
  the runner compares on values, not on key presence, and publishes the engine's shape.
* R3 The engine's `orders` map holds every live asset including `no_order` rows; the fixture lists
  only real orders. The runner reports the engine's own map.
* R4 An asset of the account set whose data end inside the window costs nothing when it is not
  held: the RESOLVED terminal event with proceeds = `fraction x last valid close` moves zero shares.
* R5 The three recovery variants are ALWAYS published side by side (D55/D76). They are simulated
  separately whenever the window holds at least one terminal event; when it holds none the event
  list is byte-identical for every fraction, so ONE simulation serves all three entries and the
  report says so (`identical_by_construction: true`) instead of pretending to run three worlds.
* R7 **The missing reason of a zero-OHLC row** is read from the DECLARED volume of the fixture's
  `00_inputs.yaml` (`zero_ohlc_rows: {session: volume}`), which is what the fixture's own family
  rule and its independent oracle use (0 -> `no_trade`, > 0 -> `unknown`); the `bars.csv` volume
  column of such a row carries the security's volume FAMILY (the dollar-volume screen's input),
  not the stated volume of the missing quote. For the real export there is no declaration and the
  bar's own volume decides, exactly as in the runner fixture
  (`runs.synthetic.synthetic_bar_frame`).
* R8 A factor whose whole run is flat has no leg name and therefore no position: its account holds
  cash only. That is a legal degenerate continuous account, not an error.
* R9 (D104-R) A usable bar whose raw OPEN is `0.00` cannot price a fill (C03) and a half-missing
  quote is U2; the session is reported unusable with reason `unknown` rather than handed to the
  engine, which would divide by zero. The Close of the same row is not the issue: when the open is
  positive and the close is `0.00`, the row IS a quote and marks at `0.00` (unit-covered).
* R6 Gross results are NOT published as an account series: D49's sentence "gross results are always
  reported separately" names no account-level GROSS series and U-2 of the fixture's SCHEMA leaves
  the naming unresolved. The report carries `gross_reported_separately: false` with the reason.

## 9. Escalations (nothing here is decided by this work package)

* **E-1 (BLOCKING, worked around): the scenario input contract cannot carry an exact equal-leg
  weight.** `engine.scenario._number` accepts only `int` and `Decimal`; the M08 weight is
  `1/(2k)` / `1/k`, and for `k` with a prime factor other than 2 or 5 (real data: `k = 21, 22, 23`)
  that fraction has no terminating decimal expansion. Writing a rounded decimal makes the strict
  D52 gross check fail by ~1e-30, and writing a residual-carrying allocation would change the
  portfolio. The runner therefore builds the engine's typed `Scenario` directly with exact
  `Fraction` weights and validates it with the engine's own `_cross_check`. Reading: the YAML
  loader is the HAND-FIXTURE reader; the runner's programmatic input path is the typed model. A
  public programmatic builder in `engine.scenario` would remove the private-function dependency.
* **E-2 (U21)** No segment combination is decided: see I5.
* **E-3** D49 fixes the 10 bp/side TOTAL only. The [G p.18] fee/half-spread/slippage decomposition
  is illustrative and explicitly not a project cost scenario (C05 P8), so the runner books the whole
  amount as `fee`. A frozen decomposition would let the report publish true cost components.
* **E-4** `starting_cash` is not in `specs/calibration_spec.yaml`. It is a runner parameter
  (default `1000000`). A spec entry would make the account reproducible from the spec alone.
* **E-5 (U23/U26)** The engine's raise message carries no structured asset field, so the affected
  names are re-derived from the runner's own inputs: for a U26 code the names without a usable quote
  at the raise session or at the preceding listed session (the flat exit that left the retry
  pending, or the retry that is still blocked), for a U23 code the names with a corporate action
  inside a flat segment window. A structured field on `UnsupportedScenarioError` would remove that
  inference.
* **E-6 (changed a test file owned by the phase-1 work package)**
  `tests/integration/test_runner_fixtures.py::test_05_the_runner_package_has_no_return_code_path`
  walked EVERY module of `aiquant.runs` and asserted that none imports `aiquant.engine` and that
  none uses a return-path name. The phase-2 account path `runs/phase2b.py` MUST import the engine
  (that is what it is for) and drives `TerminalEvent`, `simulate` and its own monthly panel, so the
  package-wide form of that assertion cannot hold once phase 2b exists. The assertion was NOT
  weakened: the engine ban and the forbidden-name scan are now enforced on every module EXCEPT
  `phase2b.py` — exactly the phase-1 set of `specs/runner_design.md` section 1 ("the phase-1 entry
  point and every module it imports") — and the exemption is pinned in both directions
  (`phase2b.py` MUST be the only engine importer, and the return-path names it may use are an
  explicit four-name allow-list). Widening either set is a phase-2 decision. The orchestrator owns
  the final call on this edit; the phase-1 owner should review it.

* **E-7 (fixed; recorded because the fixture world cannot see it)** the phase-1 `RunnerWorld.bars`
  frame is close-oriented and the account path needs the execution open. The fix is additive and
  local (`with_open_prices`); the shared builder's contract is untouched. If the shared builder ever
  grows the column for phase 1, this function must stay the account path's single source of the fill
  price (it drops and re-reads `Open`, so the two can never disagree).
* **U-2, U21, U23, U26 (b)(c)(d), U-L2 and the fixture's U-1/U-3..U-9 stay unresolved.** Nothing
  here decides them.

## 10. Performance

The account is `O(sessions x assets)` per (factor, label, multiplier, variant) run and the account
set is the union of every leg name of the factor (real data: hundreds of names over ~1,000
sessions). The reference simulator is the exact oracle the fixture is written against; it is not
fast. Mitigations: `decimal34` on real data (D21), one built document per (factor, label) with
`replace` for the multiplier and the recovery variant, one simulation shared by the three variants
when no terminal event is in the window (R5), and at most one extra prefix run per raise. The run
time is measured and reported by `make runner-account`; the measured figure on the synthetic
fixture is in the final report.

## 11. Security checklist (backend perspective; no UI, no network)

* Auth/authz: not applicable. Local files only, no network, no environment read except the optional
  `--allow-dirty` flag and paths.
* Input validation: the calibration spec by the frozen loader; releases by manifest digests (the
  existing `runs.real.resolve_releases`); every engine scenario by `_cross_check`; fixtures by the
  manifest guard.
* Output: the committed JSON holds aggregates and exact numbers only — no vendor text, no
  security-level payload (the per-session detail goes to the gitignored parquet). Atomic writes.
* Secrets: none read, written or printed. URLs are never built here.
* Determinism and reproducibility are security properties (I7): no clock in outputs, no randomness,
  sorted iteration, one seed-free path.
