# D79 price discontinuities: builder design (phase 1: formation exclusion and holding flag)

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective:
N/A (no UI); Backend and Security perspectives apply.
Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` pages 5, 7, 8, 9,
10, 12 and 34; `docs/decision_log.md` D79 (price discontinuities) and D81 (the approved readings);
`specs/d79_conventions.md` **APPROVED v1 (2026-10-07, D81)** with readings R1-R12 and U-D79-1..9;
the manifest-locked oracle `tests/fixtures/hand/d79/` (SCHEMA.md, 00-07 YAML, `bars.csv`,
`probes_bars.csv`; never edited); `specs/runner_design.md`; `specs/wp8_conventions.md` (P-W4, W13);
`specs/wp9_conventions.md` (M01, M03, M09, P6); `specs/wp10_conventions.md` (L01, P-L1, P-L7);
`specs/wp4_design.md` 3.3 (quote status, zero-OHLC) and 4.8 (accepted splits, D42 date-uncertainty
window, D45 band); `docs/plan_phase0a.md`.
No research number is introduced. Every parameter is either the D81-approved reading recorded in the
FROZEN_v2 calibration spec, a code constant cross-checked against it at start (the existing
`Phase1Parameters.from_spec` pattern), or the reciprocal `1/F` of an accepted split's own factor.

## 1. Scope

In scope (the last piece of the phase-1 pipeline):

1. **The rule** (`src/aiquant/factors/discontinuity.py`, new): the exact pair test
   `c >= 10 c_prev or 10 c <= c_prev` on the vendor's split-adjusted `Close`, the factor windows
   (momentum B, low-vol 253 closes), the pair membership readings (U / Ad, both / later), the
   "explained by an accepted split" test (D42 uncertainty window, D45 cent band, forward splits
   only), and the typed per-name outcome. Exact `Fraction` everywhere; no float participates in a
   decision (D53).
2. **Formation exclusion** (D79 (a), D81): a per-factor SIGNAL-stage test evaluated after the WP8
   gate and BEFORE the history tests. A name with an unexplained flagged pair whose both closes lie
   in its factor's window is excluded with reason code `unknown` ([G p.7]) and detail
   `PRICE_DISCONTINUITY_UNVERIFIED`; the lowercase test code
   `price_discontinuity_unverified` is listed among the failed tests (last, after the history
   tests); a name that fails both the history test and this test keeps BOTH failures listed
   (P-W4 "all failures listed"). A name that failed a WP8 screen is never evaluated (S1 of R8b:
   the signal stage never sees a pre-excluded name). The exclusion lowers `N`, shrinks
   `fraction_excluded = (U - N)/U` and moves the legs; the excluded name has no signal and no
   variance (missing is never zero, [G p.7]).
3. **Holding flag** (D79 (b), D81): for every factor-month of an available rebalance whose holding
   month is complete in the data, the pairs with the LATER session in `(d, M(t)]` and BOTH closes in
   `[d, M(t)]` are evaluated. A leg name with an unexplained pair is flagged
   `price_discontinuity_in_holding`; the month carries the flag too. A ranked name outside the legs
   is listed with its pairs and never flagged; a name the factor excluded at formation is not held
   and is never flagged. The computed return is KEPT: this is a statement about the phase-2 path.
   The typed marker (`HoldingDiscontinuity`, the flag code and the flagged names) is the field the
   phase-2 account path will read; **no phase-2 code and no return value is built here**.
4. **Report listing** (D79 (c), D81): `build_report` publishes a `flagged_cases` block (forming
   exclusions with their first pair and pair count; holding flags with their pair) plus a per-month
   per-factor `discontinuity` block (windows, counts, holding flags, non-leg names); the markdown
   gets a "Flagged cases" section. Report schema id becomes `runner_phase1_counts_v2`.
5. **Calibration spec v2** (D79, D81, D66): `metadata.spec_version` 2, `metadata.status`
   `FROZEN_v2`; the eleven new frozen parameters of the rule under `history.price_discontinuity`
   (each `source: "D79; D81"`); every other byte of the file unchanged. The loader
   (`equity.calibration.FROZEN_STATUS`) accepts exactly `FROZEN_v2`; `Phase1Parameters.from_spec`
   cross-checks the new parameters against the code constants.
6. **Tests**: `tests/integration/test_d79_fixtures.py` (manifest guard first; the declared world
   driven through `runs.synthetic` + `runs.phase1`; every phase-1 value of files 01-05 and 07 under
   the headline reading `B_U` and the three other combinations where the fixtures give them; file 06
   executed) and unit tests for the boundaries, the windows, the split explanation, the holding
   window and no look-ahead.

Out of scope (phase 2; by construction not reachable): the holding-month returns, `R_high`,
`R_low`, spread, funded return, the academic and account paths, the WP12 comparison "with and
without flagged months" (D79 (b) says the comparison is WP12's job). File 04 of the d79 oracle
holds those return values; the phase-1 test asserts the FLAG content of that file and that the
return keys are phase 2, exactly as `test_runner_fixtures.py` treats file 05 of the runner oracle.
The account path (NEXT_OPEN_EXECUTION) inside a flagged month (R9, U-D79-7) is not touched.

Structural guarantee carried over: no result type gains a field that holds a return, and the
package AST/key scan of `tests/integration/test_runner_fixtures.py` (forbidden names include
`holding_period_returns`, `academic_holding_result`, `StaleMark`, `TerminalEvent`, `total_return`,
`monthly_returns`) stays satisfied: the holding flag is a code string, a name and a pair of
sessions, never a value.

## 2. [G] page and decision map

| Source | Used for |
|---|---|
| [G p.5] | an ambiguous security is excluded with a reason code; nothing is silently repaired |
| [G p.7] | missing is never zero; the seven reason codes; "Use decimals or checked precision where exactness matters" (the exact pair test, D53); immutable raw snapshots |
| [G p.8] | the one-period return `(P_end + D)/P_start - 1` of the holding month (kept by D79 (b), phase 2); signals from information at the close |
| [G p.9] | calibration spec: every exclusion and missing-data action is in it; a change is a new version with an explanation; "Record the exclusions rather than silently mixing definitions"; ties by stable id; never back-fill |
| [G p.10] | "inspect split dates, stale prices and forward-looking volatility"; signal distributions and eligible counts before any performance (the run report) |
| [G p.12] | 1e-10 tolerance applies to Float64 fixtures only; every decision here is exact |
| D79 | (a) formation exclusion with `price_discontinuity_unverified`, `>= 10` / `<= 1/10` (equality counts), no look-ahead; (b) holding month kept and flagged; (c) every flagged case listed; ratio 10 is a new FROZEN value (spec v2, D66 reason: data integrity, not tuning) |
| D81 | the readings: window B; pairs = consecutive usable closes; explanation = D42 uncertainty window + D45 cent band; daily bars; per-factor signal stage before the history tests, `unknown` / `PRICE_DISCONTINUITY_UNVERIFIED`, all failures listed; holding flag per name and factor-month over `(d, M(t)]`, leg names only; report lists exclusions and flags; loader requires `FROZEN_v2` |
| D42, D45 | the split date is an upper bound with an uncertainty window of `ceil(ln(1/alpha)/ln N)` rows; the value band is `0.005 x factor` dollars; only accepted forward splits explain; adjusted `Close` is never transformed |
| D53 | exact comparisons: vendor floats are converted with `Fraction(Decimal(repr(x)))` before any arithmetic |
| D54, D59 | the WP8 gate is mandatory; the P-W4 failure order and "all failures listed, the first is primary"; counts `U`, post-screen `N`, per-factor `N`, `fraction_excluded` |
| D64 | a usable bar with Volume 0 is a usable close (stale only for the low-vol return slot) |
| D66 | a spec change is a new version with a written reason |
| D31, P6, P-L7 | the history tests and their reason/detail codes, kept in the "all failures" listing |

## 3. Module map and dependency direction

| Module | Contents | Depends on |
|---|---|---|
| `factors/discontinuity.py` (new) | `RATIO_FACTOR` (10), the reading enums (`MomentumWindow` A/B, `PairConvention` U/Ad, `WindowEdge` both/later, `SplitDateRule` X/W, `SplitBand` d1/d1s/d2), `DiscontinuityReadings`, `AcceptedSplit`, `UsableClose`, `FlaggedPair`, `FlaggedSeries`, `PairRecord`, `SplitExplanationRecord`, `PairEvaluation`, `DiscontinuityOutcome`; `is_flagged_pair`, `split_explanations`, `pair_record`, `flagged_series`, `flagged_series_pairs`, `momentum_window`, `lowvol_window_sessions`, `evaluate_window`, `validated_exclusions` | `calendar.nyse`, `factors._numeric`, `factors.errors`, `factors.months`, `storage.reasons` |
| `factors/momentum.py` (extended) | `form_momentum_portfolio(..., discontinuity=...)`: builds the exclusion result (reason `unknown`, detail `PRICE_DISCONTINUITY_UNVERIFIED`, history failure fields kept, outcome attached); new `ExclusionDetail.PRICE_DISCONTINUITY_UNVERIFIED`; new defaulted `SignalResult.discontinuity` | + `factors.discontinuity` |
| `factors/lowvol.py` (extended) | `form_lowvol_portfolio_from_results(..., discontinuity=...)`: replaces a precomputed result by its exclusion form (`discontinuity_result`); new `LowVolDetail.PRICE_DISCONTINUITY_UNVERIFIED`; new defaulted `LowVolResult.discontinuity`, `LowVolResult.history_reason_code`; validation | + `factors.discontinuity` |
| `runs/world.py` (extended) | `RunnerWorld.accepted_split_events: Mapping[str, tuple[AcceptedSplit, ...]]` (effective date, factor, D42 uncertainty window start, kind); `accepted_split_events_by_name` | `factors.discontinuity` |
| `runs/synthetic.py` (extended) | builds `accepted_split_events` from the same declared detection (variant a: same table for a prefix run) | `runs.world` |
| `runs/real.py` (extended) | one line: build `accepted_split_events` from the accepted detected events | `runs.world` |
| `runs/holding.py` (extended) | `HoldingFlagRecord`, `NonLegPairRecord`, `HoldingDiscontinuity`, `classify_holding_discontinuity` (the `(d, M(t)]` window, legs only, month flag, non-leg listing, statuses `counted` / `unavailable_rebalance` / `holding_month_beyond_data`) | `factors.discontinuity` |
| `runs/results.py` (extended) | `DiscontinuityPairRecord`, `DiscontinuityNameRecord`, `DiscontinuityMonth`; `FactorMonth.discontinuity`; `Phase1Result.readings` | `factors.discontinuity`, `runs.holding` |
| `runs/phase1.py` (extended) | builds the usable-close series per name, evaluates the windows per date and factor, passes the flagged names into the two formations, builds the published records and the holding flags; `Phase1Parameters.discontinuity` read from the spec and cross-checked | all of the above |
| `runs/report.py` (extended) | `discontinuity` block per factor, top-level `flagged_cases`, readings in the header, markdown section, detail columns, `REPORT_SCHEMA = runner_phase1_counts_v2` | `runs.results` |
| `equity/calibration.py` (changed) | `FROZEN_STATUS = "FROZEN_v2"` and the docstrings | - |

Dependency direction: `runs` -> `factors` -> `equity`/`calendar`/`storage` as before; nothing in
`factors` imports `runs`; `factors/discontinuity.py` imports no other factor module, so
`momentum.py` and `lowvol.py` can import it without a cycle. `src/aiquant/{adapters,storage,registry}`
is not touched.

## 4. Data contracts

### 4.1 Usable closes and pairs

* A **usable close** is a bar row with `quote_status == "ok"`, a non-null `Close` and
  `Close > 0` (R3a; a zero-OHLC row is a missing quote and is stored as `quote_status`
  `missing`). A usable bar with Volume 0 IS a usable close (D64, R3a). The exact value is
  `Fraction(Decimal(repr(x)))` (D53). A row with `Close == 0` (or non-positive) is not a price and
  never part of a pair; under GP=U it is skipped (it does not break the pair), under GP=Ad the two
  closes are not adjacent anyway (documented reading, R-D79-5 below).
* A **pair** is two consecutive usable closes `(prev, cur)` of one security's series, ascending by
  session. Its ratio is `cur / prev` (exact). `adjacent_sessions` is `cur.session ==
  next_session(prev.session)`.
* A pair is **flagged raw** iff `cur >= 10 x prev` or `10 x cur <= prev` (equality counts, D79/R1),
  evaluated on the exact Fractions. The float64 quotient is NEVER used for a decision: it misses
  `200.10/20.01` (9.999999999999998 for an exact 10) and `20.17/201.70` (1.0000000000000002e-1 for
  an exact 1/10). Equivalent integer-cent form: `c_cents >= 10 x c_prev_cents` etc.
* **Counted under the pairs reading**: GP=U counts every pair (consecutive usable closes, gaps
  allowed); GP=Ad counts only pairs with `adjacent_sessions` (a zero-OHLC row or an absent session
  between them breaks it).

### 4.2 Windows

* Momentum (formation month `f = t - 1`, decision session `d = M(f)`):
  * window B (D81, `MomentumWindow.B`): the contiguous session range
    `[M(f-12), M(f)]` = `[month_end_session(f-12), d]`;
  * window A: `[M(f-12), M(f-1)]` (the sessions that feed `TR_(t-13)..TR_(t-2)`).
* Low-vol (D81, D79): the 253-session range `[s_(d-252), d]` (the formation close and the 252 prior
  NYSE sessions; `LOWVOL_WINDOW_CLOSES = 253`, cross-checked against
  `factors.lowvol.REQUIRED_CLOSES`).
* A pair is **inside** a window iff `window_first <= cur.session <= window_last` and (EDGE=both,
  D81) `prev.session >= window_first`. EDGE=later is supported for the probe world only.
* Only sessions up to `d` are ever read: the series handed to an evaluation is truncated (checked),
  and the published records are exactly the pairs the window admits, so a pair after `d` can never
  appear (no look-ahead; the prefix run of file 06 gives identical records).

### 4.3 "Explained by an accepted split" (D81; D42/D45; R6a-c, R6f)

A pair is explained iff there is an accepted split event of the security with
`event.kind == "forward_split"`, an effective date `E <= d` (information boundary; R6e stays open,
see 8), the pair's step session `cur.session` inside the date-uncertainty window
(`uncertain_from_date <= cur.session <= E` when the window exists — the W reading; X is
`cur.session == E`, probes only) and the amount test

```
abs(cur x F - prev) <= band,  band = 0.005 x F dollars  (d1, equality allowed)
```

with `F` the event's factor and the closes in exact dollars. `d1s` is the strict `<`; `d2` is
`0.005 x (F + 1)` dollars. The amount test is one-sided (`|c F - c_prev|`), which is the fixture's
own deviation formula; it implies the direction rule R6c (a forward split never explains a RISE:
for a rise `cur >= 10 prev` and `F >= 2`, `|cur F - prev| >> band`). The accepted split table never
transforms the series (R6, D45); it only explains.

### 4.4 Result types of the rule (`factors/discontinuity.py`)

* `DiscontinuityReadings(momentum_window, pairs, edge, split_date, split_band)`; the FROZEN set of
  D81 is `DiscontinuityReadings()` (B, U, both, W, d1).
* `FlaggedPair(prev_close, close, ratio, adjacent_sessions)`: the flagged pairs of a whole series
  without readings; `FlaggedSeries(pairs)` is built once per security and looked up by window
  (`within(first, last)`), so the evaluation never reads a pair after its window (the low-vol
  "mapping is never iterated" pattern).
* `PairRecord(prev_close, close, ratio, adjacent_sessions, counted, explanations)` (per decision;
  `pair_record` refuses an unflagged pair); `SplitExplanationRecord(effective_date, factor,
  uncertainty_window_start, step_session_equals_effective_date, in_uncertainty_window,
  deviation_usd, band_usd, date_test_passes, amount_test_passes, explained)`.
* `PairEvaluation(pair, decisive)`; the pairs of an outcome are always inside the window and
  counted, so `decisive = not explained`.
* `DiscontinuityOutcome(security_id, window_first_session, window_last_session, evaluations)`,
  `flagged = any(e.decisive)`; properties `unexplained_pairs`, `first_unexplained`.
* `validated_exclusions(mapping, unscreened)`: the one validation of the formation parameter
  (a key outside the unscreened universe, an outcome of another name or an unflagged outcome is a
  `SCHEMA_ERROR`).

### 4.5 Formation results

* `SignalResult` (momentum): new defaulted field `discontinuity: DiscontinuityOutcome | None`
  (set exactly for a signal-stage exclusion by this test). An excluded name keeps the history
  result's `missing_month_ends`, `invalid_return_months`, `valid_return_count` and
  `missing_outside_window` (so the history failure and its data-level reason are published), with
  `status = EXCLUDED`, `signal = identity_ratio = window_returns = None`, `reason =
  MissingReason.UNKNOWN`, `detail = ExclusionDetail.PRICE_DISCONTINUITY_UNVERIFIED`.
* `LowVolResult`: new defaulted fields `discontinuity: DiscontinuityOutcome | None` and
  `history_reason_code: MissingReason | None` (the data-level reason P-L7 would publish when the
  history test alone decides; kept because the primary reason is now `unknown`). An excluded name
  has `details` = its history detail codes plus `PRICE_DISCONTINUITY_UNVERIFIED`, sorted by code
  point, and no statistics.
* `form_momentum_portfolio(..., discontinuity: Mapping[str, DiscontinuityOutcome] | None = None)`
  and `form_lowvol_portfolio_from_results(..., discontinuity=...)`: every key must be an unscreened
  universe id with `outcome.security_id == key` and `outcome.flagged is True` (a name without a
  decisive pair is never excluded; a screened name is never evaluated). The default `None` leaves
  every existing caller (WP9/WP10 oracles, the runner fixture) bit-identical.

### 4.6 Runner additions

* `DiscontinuityPairRecord(prev_session, session, ratio, adjacent_sessions, explained, decisive)`:
  the runner's publication of a pair (exact `ratio`, no price level; `prev_close_usd`/`close_usd`
  are NOT published — the report holds no price level).
* `DiscontinuityNameRecord(security_id, window_first_session, window_last_session, pairs,
  unexplained_pairs, flagged, failed_tests, history_reason_code)`: `failed_tests` is the listing
  (history test codes first, then the lowercase `price_discontinuity_unverified`), empty for an
  eligible name.
* `DiscontinuityMonth(window_first_session, window_last_session, names)`: every post-screen name of
  that factor-date, ascending by id.
* `HoldingDiscontinuity(status, month_flag, flags, non_leg_flags)`: `flags` are the flagged leg
  names (`HoldingFlagRecord(security_id, leg, pairs)`), `non_leg_flags` the ranked middle names with
  unexplained pairs (`NonLegPairRecord(security_id, leg, pairs)`, `leg` = the ranking leg); `None`
  lists exactly when the holding month is not complete in the data.
* `Phase1Result.readings: DiscontinuityReadings`.
* `RunnerWorld.accepted_split_events` (4.3's `AcceptedSplit`), built in `synthetic_world` from the
  declared detection and in `build_real_world` from the detected accepted events.

## 5. Behaviour

### 5.1 The run (per decision date, per factor)

1. The WP8 gate is built as today (unchanged). `post_screen = U minus gate.pre_exclusions`.
2. For every name of `post_screen` the rule evaluates its factor's window on the name's usable
   closes (built once per name from the bars, sessions up to the last decision date; each window
   lookup reads only its own range, the low-vol pattern).
3. The flagged names (with their `DiscontinuityOutcome`) are passed to the factor formation, which
   excludes them at the signal stage before the history tests (4.5). The history test still runs for
   every flagged name so the full failure list is published.
4. `eligible_count` (N), `leg_size`, `fraction_excluded`, the ranking and the legs follow from the
   formation, unchanged; the counts invariant `U - N = len(pre_exclusions) + signal_exclusions`
   still holds (the discontinuity exclusions are signal exclusions).
5. The per-name records (`DiscontinuityNameRecord`) are built from the outcomes and the formation
   results in ascending id order.

### 5.2 The holding flag (per factor-month)

* Only for an available rebalance whose holding month-end `M(t)` is on or before the data end
  (`holding_month_beyond_data` otherwise: `month_flag` and both lists are `None`, never false/0).
  `unavailable_rebalance`: no legs exist; `month_flag = None`, empty lists (a fact there).
* Candidate window: the pairs with `d < cur.session <= M(t)` and `prev.session >= d` (both closes
  inside `[d, M(t)]`), counted under the frozen GP reading, explained pairs skipped. The series is
  built from all bars up to `M(t)` (the holding month is read by definition).
* A LEG name (winner/loser for momentum, long/short for low-vol of that available rebalance) with an
  unexplained pair is flagged: `HoldingFlagRecord` with its unexplained pairs (ascending), and the
  month carries `month_flag = "price_discontinuity_in_holding"`.
* A ranked middle name with unexplained pairs is listed in `non_leg_flags` and never flagged. R-D79-H1
  (below): the candidate set is the factor's ranked names (post-screen and eligible); a name the
  factor excluded at formation is not held and is not listed (its formation exclusion is listed
  separately).
* The computed return is untouched (phase 2); the flag is the only output.

### 5.3 Report (D79 (c), D81)

* `REPORT_SCHEMA = runner_phase1_counts_v2`; the header records the readings
  (`discontinuity_readings`: momentum window, pairs, window membership, split date rule, split band
  and the exact ratio). Each month's factor block gains a FORMATION-TIME `discontinuity` block
  (window first/last session, exclusion count and ids, the failed-test listing of every excluded
  name). Nothing whose value depends on the holding month lives there: the prefix-versus-full
  comparison of `tests/integration/test_runner_fixtures.py` filters `holding_month_events` and the
  `*_holding_event` detail columns, so every holding-month output is published in the top-level
  `flagged_cases` block (which that comparison does not read).
* A top-level `flagged_cases` block lists every formation exclusion
  (`kind, decision_date, factor, id, code, first_pair, pair_count`) and every holding flag
  (`kind, decision_date, factor, id, leg, code, prev_session, session, ratio`), in the fixture's
  order (decision date, factor in the fixed momentum/lowvol order, and the ranking order of the
  flagged names), plus the D79 (b) `holding_status` of every factor-month (`counted` /
  `unavailable_rebalance` / `holding_month_beyond_data`, never a silent absence) and `counts`.
  Exact-number objects only; no price level, no float, no clock.
* `render_markdown` adds a "Flagged cases" section with the same entries.
* `detail_rows` gains `momentum_discontinuity_failed_tests` / `lowvol_discontinuity_failed_tests`
  (comma-joined failed test codes), `*_discontinuity_excluded` and, for the holding month,
  `*_price_discontinuity_holding_event` (the flag code when flagged; the name ends in
  `holding_event` so the prefix comparison filters it like the stale-mark/terminal column); the
  schema stays explicit.

### 5.4 Calibration spec v2 and the loader

* `metadata.spec_version` 2, `metadata.status` `FROZEN_v2`, the header comment records v1 (D66) and
  v2 (D79/D81, reason: data integrity, not tuning).
* New frozen parameters (all `source: "D79; D81"`), under `history.price_discontinuity`:
  `ratio` ("10"), `momentum_window` ("B"), `pairs` ("U"), `pair_window_membership` ("both"),
  `split_explanation` ("step_in_d42_uncertainty_window_within_d45_cent_band"),
  `exclusion_reason_code` ("unknown"), `exclusion_detail` ("PRICE_DISCONTINUITY_UNVERIFIED"),
  `exclusion_code` ("price_discontinuity_unverified"),
  `stage` ("per_factor_signal_stage_before_history_tests"),
  `holding_flag` ("price_discontinuity_in_holding"),
  `holding_window` ("later_session_after_d_both_closes_inside_holding_month"),
  `report_lists_flagged_cases` (true). Everything else in the file is byte-identical.
* `equity.calibration.FROZEN_STATUS = "FROZEN_v2"`; `iter_parameters`, the hash and the format rules
  are unchanged. The runner's `from_spec` cross-checks the new parameters against the code constants
  (`RATIO_FACTOR`, `MOMENTUM_WINDOW_SPEC`, ..., `REPORT_LISTS_FLAGGED_CASES`) before any data is read.

## 6. Invariants

I1 `flagged` iff at least one pair is counted, inside the window (both closes) and unexplained; an
   explained pair never excludes (fixture `SPL_10`) and a pair outside the window never decides.
I2 Exactness: no float enters a decision; every published ratio is a `Fraction`; the two float traps
   are excluded by the exact test (`BND_FT10`, `BND_FTM10`).
I3 No look-ahead: the rule reads closes with `session <= d` only; the published records are exactly
   the pairs the window of `d` admits. Truncation at `d`, an extreme value after `d` and permuted
   input rows cannot change any formation-time output (file 06, mirrored by the runner test).
I4 Every excluded name has no signal and no variance; missing is never zero.
I5 P-W4: the discontinuity code is listed last among the signal-stage failures; for a name that also
   fails the history test the primary code is `price_discontinuity_unverified` (D81: evaluated
   before the history tests), and the history failure's data-level reason stays published.
I6 A pre-excluded (WP8) name is never evaluated and never appears in the formation-exclusion list;
   its primary reason stays `price_below_min` (fixture `ATT_P5*`).
I7 Determinism: no clock, no randomness, sorted iteration; two runs give byte-identical reports.
I8 The holding flag never changes a count, a signal or a vote: only the flag fields and
   `flagged_cases` change (D79 (b): the return is kept).
I9 The rule module is pure: the same inputs give the same output regardless of call order; no
   module-level mutable state.

## 7. Failure modes

| Situation | Behaviour |
|---|---|
| a discontinuity key that is not in the unscreened universe of the formation | `FactorError` `SCHEMA_ERROR` (a screened or outside name is never evaluated) |
| a `DiscontinuityOutcome` with `flagged is False` passed as an exclusion | `FactorError` `SCHEMA_ERROR` (a name without a decisive pair is never excluded) |
| an `AcceptedSplit` with factor < 2 or a missing effective date | rejected at construction (`SCHEMA_ERROR`); an event without a D42 window explains nothing |
| a `UsableClose` with a non-positive close | rejected at construction (missing is never zero) |
| a holding month not complete in the data | status `holding_month_beyond_data`, flag fields `None` (never false, never 0) |
| the spec is not `FROZEN_v2`, or a new parameter disagrees with the code constant | `RunnerError`/`CalibrationSpecNotFrozenError` before any data is read |
| a duplicate `(SimFinId, Date)` row | already an `InvariantViolationError` in `iter_security_rows` |

## 8. Readings and ambiguities (nothing here is silently decided; items R-D79-* are new)

* R-D79-1 (R6e, open in the conventions): an accepted event whose effective date is AFTER `d` can in
  principle explain a step at or before `d` through its uncertainty window. The information boundary
  of D79 (a) ("only data up to the decision session are read") is implemented literally: only
  events with `effective_date <= d` explain. The fixtures are identical under both readings (every
  declared event is dated before every decision date). Flagged for the orchestrator.
* R-D79-2 (`u-d79-5`, primary within the signal stage): D81 says the discontinuity test is evaluated
  before the history tests, so for a name that fails both, the PRIMARY code is
  `price_discontinuity_unverified` and `reason` is `unknown`; the fixture leaves the primary of
  `hx` names reading-dependent (file 05 `primary_by_ordering_reading`) and asserts only the SET of
  failed tests, so the D81 reading is asserted here.
* R-D79-3 (window membership of a row with `Close == 0` and `quote_status ok`, the D65
  "usable bar with a zero close"): not a price (missing is never zero) and never part of a pair; it
  is skipped, so under GP=U it does not break a pair. No fixture case exists.
* R-D79-4 (`u-d79-8`): "every flagged case" is read as both lists: the formation exclusions and the
  holding flags (file 04 gives both; the report publishes both, as D81 requires).
* R-D79-H1 (holding non-leg scope): the fixture lists only ranked middle names in
  `non_leg_names_with_unexplained_holding_pair` and no name excluded at formation has a holding-month
  pair anywhere in the world, so the scope is not pinned. The reading here: the candidate set is the
  factor's ranked names (middle names listed, never flagged); a name excluded at formation is not
  held and is not re-listed there.
* R-D79-H2: the flag granularity is published per name AND per factor-month (the fixture gives both;
  per-name vs per-month is UNRESOLVED in R9).
* R-D79-H3 (flag order): the fixture lists the flagged names and the non-leg names in RANKING order
  (D1 lowvol: the long name before the short name) while `flagged_by_reading` lists them by id;
  `HoldingDiscontinuity.flags` keeps the ranking order of the classification call and the test
  compares `flagged_by_reading` on the sorted ids.
* R-D79-H4 (which names are classified): every name of the factor's RANKING (the eligible names of
  that factor-month) is classified; the leg names can be flagged and the middle names are listed.
  A name the factor excluded at formation has no ranking position and is not re-listed (its
  formation exclusion is in `formation_exclusions`); no fixture case distinguishes the two scopes.
* R-D79-H5 (the `leg` field): the report publishes the production leg value
  (`winner`/`loser`/`middle` for momentum AND low-vol); the d79 fixture labels the low-volatility
  legs `long`/`short`, and the test maps (fixture `long` = production `winner`, `short` = `loser`).
  The runner oracle's own file 04 uses the production labels, so the production encoding is kept.
* R-D79-5 (GP=Ad adjacency of a pair across a zero-OHLC row or an absent session): GP=Ad requires
  `next_session`; the pair is dropped. Asserted by `GAP_J` (`B_Ad`/`A_Ad` states).
* The account path (NEXT_OPEN_EXECUTION) inside a flagged month (U-D79-7) stays untouched.

## 9. Acceptance tests (how each fixture file is satisfied)

| Fixture | Test |
|---|---|
| manifest guard first | `test_d79_fixtures.py::test_manifest_intact` (SHA-256 of every file, no unlisted file) |
| file 01 (pairs, ratios, float traps, split explanation, whole-series counts under U and Ad) | `test_01_*` on the production rule functions over `bars.csv` (exact Fractions; the float64 quotient of the two trap names computed in the test asserts the trap) |
| file 02 (U, pre-exclusions, counts per reading, per-name states, `tests_failed`, windows, in-window pairs) | `test_02_*`, four pipeline runs (B_U, A_U, B_Ad, A_Ad for counts/states; the headline for the pair lists) |
| file 03 (ranking rows, legs, weights under the headline; legs/N/k and entering/leaving names under the three other combinations) | `test_03_*` |
| file 04 (k, leg names, holding flags, month flags, non-leg names, `flagged_by_reading`, `flagged_case_list`) | `test_04_*` through `run_phase1` + `build_report`; the return values of that file are phase 2 and are asserted only as "not produced" |
| file 05 (WP8 reasons, discontinuity per window, failed-test sets, history data-level reasons, D81 primary) | `test_05_*` |
| file 06 (prefix vs full, extreme values after `d`, input orders) | `test_06_*` with `synthetic_world` bar substitutions |
| file 07 (probes: explanation date/band, daily vs month-end levels, window edge with a gap) | `test_07_*` on the probe world through the rule functions under the D81 reading (and the other reading columns where the probe gives them) |
| the runner oracle keeps passing | `tests/integration/test_runner_fixtures.py` unchanged (no ratio >= 10 pair exists there) |
| unit boundaries, windows, holding window, no look-ahead | `tests/unit/factors/test_discontinuity.py`, additions to `tests/unit/runs/test_holding.py` and `tests/unit/runs/test_phase1.py` |
| calibration v2 | `tests/unit/equity/test_calibration.py` (status inverted, the new hash pinned, every other status still refused) |

## 10. Security checklist (backend perspective; no UI, no network)

* No new input surface: the rule reads the in-memory bar frame only; no file, no network, no
  environment, no clock, no randomness.
* Input validation: every constructor validates (dates, exactness, positivity, factor >= 2); the
  formation validates the exclusion mapping against the gate (closed worlds, no silent defaults).
* Output: the report holds counts, ids, sessions, codes and exact ratio objects only; no price
  level, no return; sorted keys and lists; atomic writes unchanged.
* Missing is never zero: an uncomputable holding month is `None` with a status; an excluded name has
  no signal.

## 11. Deliverables checklist

- [x] this design document before code
- [x] `factors/discontinuity.py`, the formation extensions, the runner wiring, the report block
- [x] `specs/calibration_spec.yaml` v2 (FROZEN_v2) and the loader change
- [x] `tests/integration/test_d79_fixtures.py` (manifest guard first) and the unit tests
- [x] `uv run ruff check` / `ruff format --check` / `mypy --strict src` / `uv run pytest -q` green
- [x] the d79 oracle in `make oracles` keeps passing; the runner oracle unchanged
- [ ] `reports/runner/*` regeneration (the orchestrator runs `make runner-counts` after re-acquiring
      the data; not run here - the data is absent in this worktree) and the D80/decision-log entries
      (orchestrator)
