# Runner phase 2a: the academic gross close-to-close performance path (design, written before code)

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective:
N/A (no UI); Backend and Security perspectives apply (section 11).
Sources read in full before coding: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`
pages 8, 9, 10, 12 (quotations in section 2); `specs/runner_design.md` (phase 1, especially section 1
"out of scope (phase 2)" = this work package); `specs/d79_design.md` (the D79 (b) holding flag this
module publishes); the manifest-locked oracle `tests/fixtures/hand/runner/` (`SCHEMA.md`, `00_inputs.yaml`,
`05_academic_returns.yaml`, `bars.csv`, `MANIFEST.sha256`; never edited); `tests/integration/test_runner_fixtures.py`
(how phase 1 drives `runs.synthetic`, mirrored here); `specs/wp9_conventions.md` M08, M09, P1, P9;
`specs/wp10_conventions.md` L10; `specs/calibration_spec.yaml` (FROZEN_v2, D66/D79/D81);
`docs/decision_log.md` D31, D45, D49, D52, D53, D55, D56, D59, D63, D64, D66, D68, D75, D76, D78, D79,
D81, D96; and `src/aiquant/runs/` in full (`phase1.py`, `holding.py`, `results.py`, `report.py`,
`world.py`, `histories.py`, `numbers.py`, `synthetic.py`, `real.py`, `counts_cli.py`) plus
`src/aiquant/factors/{tr_index,portfolios,discontinuity}.py` and `src/aiquant/equity/returns.py`.

No research number is introduced. Every number this module publishes is `(P_end + D)/P_start - 1` on
the split-adjusted close basis (P1, [G p.8]), a mean of such numbers, a difference of two means, half
of such a difference ([G p.9], D56), a compounding of such monthly numbers, or a recovery fraction of
the last valid close ([G p.8], D55) read from the frozen spec.

## 1. Scope

In scope (`src/aiquant/runs/phase2a.py`, new): for each factor (momentum, lowvol) and each decision
date of a completed phase-1 run (`Phase1Result`), on the ACADEMIC path only
(`ACADEMIC_CLOSE_TO_CLOSE_GROSS`, M09, P9):

1. the holding-month return of every leg name with a usable close at the holding month-end
   (the "regular" case): `r = (P_end + D)/P_start - 1`, `P_start` the split-adjusted close of the
   formation session `d`, `P_end` the split-adjusted close of the last NYSE session `M(t)` of the
   holding month `t`, `D` the sum of the vendor `Dividend` of the rows ex-dated in `(d, M(t)]` on
   the same (post-split) basis (P1, D56);
2. a STALE MARK (D68, D78 U-R5/U-R6) when the holding month-end close is missing and a usable quote
   exists later in the data (the phase-1 classification): valued at the LAST VALID close at or
   before `M(t)` with the dividends ex-dated in `(d, last valid session]`;
3. a TERMINAL EVENT when no usable quote exists after `M(t)` (D68/D55): the last valid close `P_last`
   and the dividends before it, valued by the three D55 recovery fractions `rho` of the frozen spec,
   `r(rho) = (rho P_last + D_before)/P_start - 1`, reported SIDE BY SIDE as three full
   recomputations of the month (`R_high`, `R_low`, spread, funded) with the affected leg names and
   their weights (`+-1/k` economic, `+-1/(2k)` funded, M08); NO headline value, no scenario is
   selected ([G p.8], D55, D76);
4. `R_high` (plain mean of the winners' returns), `R_low` (plain mean of the losers'), the economic
   factor spread `R_high - R_low` (label `ECONOMIC_FACTOR_SPREAD`, gross exposure 2, [G p.9]) and the
   funded research portfolio = exactly half the spread (label `FUNDED_RESEARCH_PORTFOLIO`, gross
   exposure 1, [G p.9]) — all exact `Fraction`s (D53);
5. an UNAVAILABLE rebalance gives NO factor return for that month: status `MISSING` (the file-05
   vocabulary), reason code and details of the rebalance, never zero, never carried forward;
   comparisons skip the month (D63);
   a holding month that is not complete in the data gives status `holding_month_beyond_data` with no
   value either (design R-2 of `specs/runner_design.md`);
6. the D79 (b) holding-discontinuity flags of the phase-1 run: for each factor-month the month flag
   `price_discontinuity_in_holding`, the flagged leg names with their unexplained pairs, and the
   return KEPT (the rule never changes a return, D79 (b), D81); every flagged case is listed in the
   report (D79 (c)); ranked middle names with pairs are listed and never flagged;
7. cumulative series of the spread and of the funded path per factor over the decision dates, missing
   months skipped and the skip recorded (section 7 states the reading of the unresolved U-R8);
8. the report `reports/runner/performance.{json,md}` (committed aggregates, deterministic, exact
   numbers or the documented decimal / `fraction_digest` forms) and the CLI
   (`runs.performance_cli`, `make runner-performance`).

Out of scope (phase 2b, by construction not reachable from this module): costs, borrow, financing,
cash/rebate treatment, any account simulation, flat periods, unfilled trades, end-of-sample
liquidation, benchmark comparison, the WP12 comparison of flagged and unflagged months, the NEXT_OPEN_
EXECUTION path. No cost, borrow or account parameter is read, computed or published here.

## 2. [G] page map

| [G] | Used for |
|---|---|
| p.8 | one-period total return `(P_end + D)/P_start - 1` with an unchanged share count; split-adjusted returns; the vendor-total-return alternative (not used: the price basis is declared); "retain a separate gross academic-comparison path with its convention clearly labeled"; terminated securities: do not drop or liquidate at a conveniently chosen price, show alternative conservative loss/recovery scenarios and the affected portfolio weights, a material unresolved terminal exposure blocks an investment-grade claim |
| p.9 | ECONOMIC FACTOR SPREAD = unit long minus unit short, gross 2, `R_high - R_low`, "useful for published factor comparisons ... not automatically as a deployable account return"; FUNDED RESEARCH PORTFOLIO = `+0.5`/`-0.5`, gross exposure 1, return contribution `0.5 (R_high - R_low)`; equal weights within each leg; "Publish both the eligible count and the fraction excluded each month" (phase 1; this module consumes it); form bottom/top 20 % portfolios, at least 100 names and 20 per leg else the rebalance is unavailable |
| p.10 | the momentum and low-vol definitions this module's legs come from; "Plot signal distributions and eligible counts before performance plots" (phase 1 runs first; this module cannot run without a completed `Phase1Result`) |
| p.12 | "preserve missing months"; "Compare only overlapping dates, preserve missing months, and convert percentage returns to decimal exactly"; tolerance `1e-10` applies to Float64 fixtures only — every decision here is exact; "Preserve the original failed results" (a failed run writes nothing) |

## 3. Module map and dependency direction

| Module | Contents | Depends on |
|---|---|---|
| `runs/phase2a.py` (new) | `Phase2aParameters.from_spec`, `run_phase2a`, the typed result types, the report builders (`build_performance_report`, `render_performance_markdown`, `no_account_path_keys`) | `factors.portfolios`, `factors.months`, `runs.{holding,numbers,report,results,world}`, `equity.{calibration,returns?}` (no import of `total_return`, see section 6), `calendar.nyse` |
| `runs/performance_cli.py` (new) | `python -m aiquant.runs.performance_cli` (`make runner-performance`): FROZEN spec, release resolution (D35), real world, phase 1, phase 2a, the two report files | `runs.{phase1,phase2a,real,provenance,report}` |
| `runs/counts_cli.py`, `runs/phase1.py`, `runs/report.py`, `runs/results.py` | UNCHANGED. `build_report`/`canonical_json`/`write_atomic`/`sha256_bytes`/`exact_number_json` are reused read-only | — |

Dependency direction: `phase2a` imports `runs.phase1` only for the type `Phase1Result` (via
`runs.results`) and `PHASE1_STAGES` for the "counts first" invariant; `phase1` does NOT import
`phase2a` (tested, section 10). Nothing in this work package imports `aiquant.engine`.

## 4. Data contracts

### 4.1 Inputs

* `world: RunnerWorld` (frozen): `bars` (`security_id`, `Date`, `Close` Float64 on the vendor's
  split-adjusted basis, `Volume`, `Dividend` Float64, `quote_status`, `missing_reason`,
  `missing_detail`), `export_first_date`, `export_last_date`. Float64 prices and dividends are
  converted with `exact_decimal_from_float` (D53) BEFORE any arithmetic.
* `phase1: Phase1Result` (frozen): `months` in ascending decision-date order; per factor
  `FactorMonth.formation.rebalance` (legs `winners`/`losers` in position order, `leg_size`, the
  `economic`/`funded` `PortfolioWeights`), `FactorMonth.holding` (`HoldingMonthEvents`: status,
  `stale_mark_ids`, `terminal_event_ids` of the leg names) and `FactorMonth.holding_discontinuity`
  (`HoldingDiscontinuity`: status, `month_flag`, `flags`, `non_leg_flags`).
* `parameters: Phase2aParameters` from the FROZEN spec (`require_frozen`): the three recovery
  fractions, the labels, the funded leg weight, the path label, every cross-checked value.

### 4.2 Output (`Phase2aResult`, frozen dataclasses; no cost, no borrow, no account number)

`months: tuple[FactorMonthPerformance, ...]` ordered by (decision date, momentum before lowvol);
`cumulative: Mapping[str, tuple[CumulativeTrack, ...]]` per factor, one track per recovery fraction;
`stages: tuple[str, ...]` = `PHASE2A_STAGES`.

`FactorMonthPerformance`: `factor`, `decision_date`, `formation_month`, `holding_month`, `path_label`,
`status` (`available` | `MISSING` | `holding_month_beyond_data`), `reason_code`, `details`,
`leg_size`, `winners`, `losers`, `members: tuple[NameHoldingReturn, ...]` (winners then losers, in
ranking order), `stale_mark_ids`, `terminal_event_ids`, `holding_status`, `month_flag`,
`flagged_names`, `non_leg_flagged_names`, `r_high`, `r_low`, `spread`, `funded` (`None` when the
month has no headline value), `recovery_cases` (the three full recomputations when a terminal name is
in a leg, else empty) and `affected_weights` (the terminal names with their exact weights).

`NameHoldingReturn`: `security_id`, `leg` (`winner`/`loser`), `kind`
(`regular` | `stale_mark` | `terminal`), `start_close`, and per kind: (`end_close`, `dividends`,
`holding_return`) for a regular name, (`last_valid_session`, `last_valid_close`, `dividends_before`,
`holding_return`) for a stale mark, (`last_valid_session`, `last_valid_close`, `dividends_before`,
`recovery_cases`) for a terminal name — a terminal name has NO `holding_return` (never zero, never a
chosen scenario). Plus `weight_economic` and `weight_funded` from the formation's own
`PortfolioWeights` (never recomputed: `+-1/k` and `+-1/(2k)` by construction, M08).

`CumulativeTrack`: `factor`, `recovery_fraction`, `points: tuple[CumulativePoint, ...]` (one per
decision date, ascending). `CumulativePoint`: `decision_date`, `status`
(`compounded` | `skipped_missing_month` | `skipped_holding_month_beyond_data`), `monthly_spread`,
`monthly_funded` (the month's values, `None` when the month has none), `cumulative_spread`,
`cumulative_funded` (the running total, unchanged across a skipped month).

### 4.3 Report (`reports/runner/performance.json`, schema `runner_phase2a_performance_v1`)

Sorted keys, no wall-clock time, no float, no cost/borrow/account key. `header`: the caller's facts
for a real run (release ids `table@version`, per-table file SHA-256, release version, input snapshot
ids, the SEC facts and the WP8 cross-check as in `counts_cli`), `calibration_spec` (path, status,
SHA-256, the parameters checked against the code), `code_commit`, `code_source_sha256`, the path
label, `no_cost_statement`, export first/last date, decision dates (first, last, count),
`recovery_scenarios` (the frozen fractions), the phase-1 stages of the run, and the computed counts:
`stale_marks`, `terminal_events`, `holding_flags` (leg names and months), `months_missing_unavailable_rebalance`,
`months_holding_month_beyond_data` (with the decision dates per factor). Then `scope`, `limitations`,
`months` (one entry per factor-date: status, the leg counts, the aggregates, the three recovery
cases, the affected names/weights and the flags), `cumulative` (the tracks per factor) and
`flagged_cases` (every D79 (b) holding flag with the pair(s) and the kept return, D79 (c)).

The committed report is a SUMMARY (the 0A pattern): the per-name academic holding returns and their
inputs (start/end prices, dividends, the exact derivation) are NOT in it. They are written to the
gitignored zone, `data/reports/runner/performance_detail.parquet` (one row per leg name and
factor-month, explicit schema, exact fraction text), and the committed header references that file
by `path`, `sha256`, `rows` and `columns`. The first real commit of this report was 68.9 MB because
the per-name records were inlined; the summary keeps the committed aggregates well under 1 MB.

Exact numbers are `{fraction, decimal, decimal_is_exact}`; with `max_fraction_chars` set (the CLI
uses 200) a longer fraction is published as `{decimal, fraction_chars, fraction_sha256}` — the
fixtures use no limit so every value is comparable exactly. The member values of the detail are
ratios of two 2-decimal prices and a dividend, so their fraction text is short by construction and
is published as text; the routing of `runs/numbers.py` guards the (unbounded) cumulative values.

## 5. Behaviour (per factor, per decision date)

0. `Phase2aParameters.from_spec`: `require_frozen` (FROZEN_v2, D66/D81) then cross-check every
   constant this module uses against the spec: the path label, the total-return formula string, the
   monthly-dividend rule, the return price basis, `rf_subtracted...` false, the three recovery
   fractions (equal to `TERMINAL_RECOVERY_FRACTIONS`, in order), `headline_selects_a_scenario` false,
   `scenarios_reported`, both portfolio labels, the funded weights and gross exposure, the equal-weight
   rule and the unavailable-rebalance academic rule. A mismatch is a `RunnerError` before any data is
   read and no report is written.
1. Entry invariants: `phase1.stages == PHASE1_STAGES` (the counts and distributions were produced
   first, [G p.10]); `phase1.spec_sha256 == parameters.spec_sha256`;
   `phase1.export_*_date == world.export_*_date`; the decision dates strictly ascending. Otherwise
   `RunnerError`.
2. For each month and factor: `rebalance.available` false -> status `MISSING`, the rebalance's
   reason
   code and sorted details, no legs, no weights, no return (D63). `fm.holding.status ==
   holding_month_beyond_data` -> status `holding_month_beyond_data`, legs published, no return.
3. Otherwise the holding window `(d, M(t)]` is read from the bars of the leg names:
   * a usable close at `M(t)` (`quote_status == 'ok'`, `Close` not null; a Volume 0 bar is usable,
     D64) -> regular: `P_end`, `D` = sum of `Dividend` of the rows with `d < Date <= M(t)`;
   * no usable close at `M(t)`: the phase-1 classification decides (asserted against the ids):
     stale mark when a usable quote exists after `M(t)`, terminal event otherwise. The last valid
     session is the latest session with a usable close in `(d, M(t)]`; if there is none the
     formation close at `d` is the last valid close (a documented reading, no fixture name sits
     there, D78 U-R5);
     `D_before` = sum of `Dividend` of the rows with `d < Date <= last valid session` (U-R6);
   * a leg name without a usable close at `d` is an `InvariantViolationError` (the WP8 gate and the
     U-R12 count make it 0; nothing is defaulted).
4. `r = (P_end + D)/P_start - 1` (regular and stale, exact `Fraction`s). Terminal: one
   `RecoveryCase` per frozen fraction, `r(rho) = (rho P_last + D_before)/P_start - 1`.
5. `R_high` = plain mean of the winners' returns; `R_low` = plain mean of the losers' returns;
   `spread = R_high - R_low`; `funded = spread x FUNDED_LEG_WEIGHT` (exactly half, from the
   formation's own funded weights). With a terminal name the headline fields are `None` and each
   recovery case recomputes `R_high`, `R_low`, spread and funded with that case's `r(rho)`;
   `affected_weights` lists the terminal names with their exact economic and funded weights (D55).
6. The month's D79 (b) flag and flagged names come from the phase-1 `holding_discontinuity` (the
   evaluation itself is phase 1's, D81): the returns computed in step 4 are KEPT and never adjusted.
7. Cumulative tracks (section 7): compound the monthly spread and funded values per recovery
   fraction; a `MISSING` or `holding_month_beyond_data` month is skipped and the skip is recorded in
   the point; the running total is published unchanged across a skipped month (a missing month is
   not a zero return, D63).

## 6. Invariants (asserted at run time or by the tests)

* I1 `funded = spread / 2` exactly, for every month and every recovery case (M08, [G p.9]); the
  funded weights are exactly half the economic weights (`PortfolioWeights` of the formation).
* I2 The published member returns reproduce the fixture's independent oracle exactly (file 05), and
  every one of them equals `total_return(P_start, P_end, D)` of `equity.returns` (proved by a unit
  test on a table of cases: this module computes the same [G p.8] identity; the imported NAME
  `total_return` stays out of the package, see section 12).
* I3 A month with an unavailable rebalance or a holding month beyond the data has NO value field
  (missing is never zero, never carried; D63); the stale/terminal ids of the phase-1 counts equal the
  ids this module values.
* I4 No look-ahead: perturbing the bars AFTER a month's holding month-end does not change that
  month's published academic output (legs, members, aggregates, flags).
* I5 Determinism: two runs give byte-identical report JSON and markdown; sorted keys and defined list
  orders; no clock, no randomness.
* I6 Exactness (D53): only `Fraction` arithmetic; floats appear nowhere in the result types or the
  report (the decimals are strings derived from the exact fractions).
* I7 No cost, borrow or account number: `no_account_path_keys(report) == []` (keys scanned for
  `cost`, `borrow`, `financing`, `account`, `rebate`, `slippage`), and the module imports no engine
  module.
* I8 Counts first ([G p.10]): `run_phase2a` refuses a `Phase1Result` whose stages are not the
  complete phase-1 stage list, so the counts and distributions exist before any return is computed.
* I9 The phase-1 entry point does not reach this module: the import closure of `runs.phase1` contains
  neither `aiquant.runs.phase2a` nor `aiquant.runs.performance_cli`, and no module of that closure
  mentions the phase-1 forbidden return identifiers (structural test, section 10).

## 7. The cumulative series and U-R8 (a stated reading, not a silent decision)

D78 leaves U-R8 ("how comparisons treat months with an unresolved terminal exposure") UNRESOLVED and
defers it to WP12. A cumulative series must not select a scenario (D55). Reading adopted here, stated
in the report, in the design and in the build report:

* one track per recovery fraction (1.0 / 0.7 / 0.0) per factor, each compounding its own monthly
  values; in months without a terminal exposure the three tracks are identical by construction (the
  three recovery cases of a month without a terminal name are the same number) — the tracks are the
  "carry three series" option of U-R8 and they select nothing;
* a `MISSING` month (D63) and a `holding_month_beyond_data` month are skipped, never zero, never
  carried: the point keeps the running total and records the skip status; the skip counts are in the
  report header.

This is the only reading that keeps D55 intact while publishing a cumulative series; it is flagged
for the orchestrator (final report) and does not change any month value.

## 8. Failure modes

| Failure | Behaviour |
|---|---|
| spec not FROZEN_v2, unreadable, or a cross-checked value differs | `RunnerError` before any data is read; no report written |
| `Phase1Result` not from a complete phase-1 run, or from another spec / export window | `RunnerError` |
| a leg name without a usable formation close (U-R12) | `InvariantViolationError` (nothing defaulted) |
| a leg name with a usable close at `M(t)` whose value is NEGATIVE or not finite | `InvariantViolationError` (a missing quote is never a price, [G p.7]); a usable close of exactly 0 is a QUOTE, not this failure (D65, D104; reading R-7) |
| a leg name without a usable formation close (missing quote at `d`), or a formation close of 0 | `InvariantViolationError`: the return divides by `P_start`, and a ranked name passed the $5 screen (D65), so `P_start > 0` |
| the phase-1 stale/terminal ids differ from what the bars show | `InvariantViolationError` |
| a factor-month of the phase-1 result is missing from the run (dates not aligned) | `RunnerError` |
| reports are written only after the whole run succeeds; a failed run writes nothing (atomic write, `write_atomic`) | keeps the previous outputs |

## 9. Readings and ambiguities (nothing here is a silent research decision)

* R-1 A leg name with no usable close in the holding month but a later quote (stale) is marked at the
  formation close: `D_before = 0`, `r = 0 - ...` — the D68 formula read literally. No fixture name
  sits at this edge (SCHEMA.md U-R5).
* R-2 Dividends on a row whose quote is missing (zero-OHLC) inside the holding window are counted:
  the ex-date event happened (the same reading as the phase-1 TR index, `runner_design.md` R-4).
* R-3 The dividend window is `(d, last valid session]` (the fixture's own reading, U-R6): a dividend
  ex-dated at `d` itself belongs to the previous holder.
* R-4 The cumulative series reading of U-R8 (section 7). U-R8 stays unresolved; the shape of the
  tracks may be revised by WP12 without changing any monthly value.
* R-5 The per-month figures are the phase-1 formation's own legs: this module never re-ranks and
  never re-screens (a D79 (a) exclusion therefore propagates automatically, D81).
* R-6 The D79 (b) holding flag is phase 1's (the pair evaluation is not duplicated here); this
  module publishes it next to the kept return (D79 (b)/(c)).
* R-7 A row the world classified usable (`quote_status ok`, not a zero-OHLC row) whose vendor Close
  rounds to 0.00 is a QUOTE (D65: "a usable Close 0.00 is a quote that fails the $5 screen"; D104):
  the 2-decimal rounding of a sub-cent price. A period ending on it is a catastrophic but GENUINE
  return computed by the [G p.8]/D56 P1 formula, never an error; a terminal name whose last valid
  close is 0 publishes its three D55 cases at the coinciding value `D_before/P_start - 1`. A
  zero-OHLC row stays a MISSING quote with its reason code (stale mark or terminal event). Added
  after the first real-data run raised the original, over-strict invariant on 2024-09-06 (D104);
  the phase-1 path already read it this way.
* U-R1 (prefix invariance and later split evidence) does not arise here: the holding window is read
  from the same bars frame and the perturbation test (I4) perturbs after the holding month end.

## 10. Acceptance tests (how each is satisfied)

| Acceptance (task and plan) | Test |
|---|---|
| manifest guard first | `tests/integration/test_phase2a_fixtures.py::test_manifest_intact` + the module-scoped autouse guard (the phase-1 pattern) |
| every value of file 05 for both factors and every decision date (per-name returns, derivations, stale/terminal marks, legs, aggregates, spread, funded, scenarios, affected weights, MISSING months) | `test_series_headline_values`, `test_series_members`, `test_stale_and_terminal_members`, `test_missing_month_entries` (parametrized over all 8 series entries) |
| stale-mark and terminal handling (D68/D78 U-R5/U-R6, D55, D76) | `test_stale_mark_uses_the_last_valid_close`, `test_terminal_month_has_no_headline_and_three_scenarios` |
| missing-month handling (D63): no value, never zero, never carried, comparison skips | `test_missing_months_are_never_zero_and_skipped_in_the_series` |
| flagged months/names (D79 (b)/(c)): none in the fixture world, every case listed when present | `test_no_holding_flags_in_the_fixture_world`, `test_a_flagged_holding_month_keeps_its_return` |
| two-run hash equality | `test_two_runs_are_byte_identical` (the report JSON and markdown bytes AND the detail parquet bytes) |
| the committed summary carries no per-name return; the gitignored detail carries every member | `test_the_committed_summary_is_small_and_the_detail_carries_every_member`, `test_the_committed_summary_carries_no_per_name_return_and_the_detail_does`, `test_write_outputs_are_byte_identical_on_two_runs` (the header's path/SHA-256/rows reference) |
| no look-ahead (perturb after the holding month end) | `test_perturbation_after_the_holding_month_end_changes_nothing` |
| unit test per new helper | `tests/unit/runs/test_phase2a.py` (identity with `equity.returns.total_return`, recovery cases, means, windows, parameters, cumulative, report, invariants, and the D65/D104 usable-0.00 close cases: the value is computed, never raised, while a zero-OHLC row stays missing) |
| the phase-1 entry point does not import this module | `tests/unit/runs/test_phase2a_module.py::test_phase1_closure_does_not_reach_phase_2a` (import closure + forbidden identifiers) |
| branch coverage of `runs/phase2a.py` >= 95 % | `uv run pytest --cov=aiquant.runs.phase2a --cov-branch`: measured 100 % (466 statements, 128 branches, 0 missed) |
| the report schema, counts and header facts | `test_report_header_and_counts`, `test_report_has_no_cost_borrow_or_account_key` |

## 11. Security checklist (backend perspective; no UI, no network)

* Auth/authz: not applicable; the module reads a `RunnerWorld` and a `Phase1Result` in memory and
  writes two files under `reports/runner/`. The CLI reads local files only (normalized release,
  registry, SEC index), no network, no `.env`, no API key, nothing from the environment except the
  optional `--allow-dirty` flag and paths.
* Input validation: the spec by the frozen loader plus the cross-check table; the phase-1 result by
  the entry invariants (stages, spec hash, export window, date alignment); the bars by the
  usable-quote rule and the exact-decimal conversion; every fixture by the manifest guard.
* Output: counts, ids and exact numbers only (no SEC text, no security-level text); atomic writes;
  no float in any document (a float in a report would be a determinism defect).
* Secrets: none read or written; nothing from `data/` is committed; the report paths are arguments.
* Determinism as a security property: no clock, no randomness, sorted keys, defined list orders,
  two runs byte-identical.
* The scope boundary is enforced by a key scan (`no_account_path_keys`) so a later edit cannot leak a
  cost, borrow or account field into the academic report unnoticed.

## 12. Deliverables checklist

- [x] this design document before code
- [x] `src/aiquant/runs/phase2a.py` (typed, `mypy --strict`, ruff clean)
- [x] `src/aiquant/runs/performance_cli.py` + `make runner-performance` (+ `.PHONY`), documented like
      `runner-counts`; the crypto stubs are untouched
- [x] `tests/integration/test_phase2a_fixtures.py` (manifest guard first, file 05 for both factors
      and every decision date, two-run hashes, no look-ahead)
- [x] `tests/unit/runs/test_phase2a*.py` (a test per helper; the structural closure test)
- [x] branch coverage of `aiquant.runs.phase2a` = 100 % (466 statements, 128 branches, none missed)
- [ ] `reports/runner/performance.{json,md}`: produced by `make runner-performance` on the real data
      (the orchestrator runs it; this worktree has no `data/`)
- [ ] `docs/decision_log.md` / `docs/verification_log.md` / traceability are the orchestrator's; the
      unresolved items are listed in the build report (U-R8 reading, the real-data report run)
