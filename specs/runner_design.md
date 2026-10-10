# Runner design (phase 1): real-data counts and signal distributions, no performance

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective: N/A (no UI); Backend and Security perspectives apply.
> Status note (2026-10-11): the frozen equity spec is now `FROZEN_v2` (D79/D81; `specs/calibration_spec.yaml` v2, the loader refuses any other status). References to `FROZEN_v1` below describe the v1 era and are kept as history.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, pages 5, 6, 7, 8, 9, 10, 12, 27 and 33 read in full. Plan = `docs/plan_phase0a.md` (WP8, WP9, WP10, section 6, status section). Decisions D31-D78 (`docs/decision_log.md`, all read), `specs/calibration_spec.yaml` (FROZEN_v1, D66), `specs/wp8_*`, `wp9_*`, `wp10_*`, `specs/wp3_conventions.md` (C27, C28, U23, U26) and the hand oracle `tests/fixtures/hand/runner/` (SCHEMA.md, 00-06 YAML, `bars.csv`; manifest-locked, never edited).
Traceability rows served: H03-H09, H11-H15, H18, H35 (through the reused modules); new: "publish signal distributions and eligible counts before performance" ([G p.10] "Plot signal distributions and eligible counts before performance plots"), "publish both the eligible count and the fraction excluded each month" ([G p.9]).
No research threshold is introduced. Every parameter is read from the frozen spec (`load_frozen_calibration_spec` only) or is a code constant that the runner cross-checks against the spec at start (section 5, step 0).

## 1. Scope

In scope (phase 1):

1. `src/aiquant/runs/` (new package): for every month-end decision date of the export window the runner
   1. builds the WP8 `MonthUniverse` through `equity.universe.build_month` (U, base exclusions, screens, N, breakdowns);
   2. converts it to a typed `factors.portfolios.Wp8Gate` (decision date, `U` ids, pre-exclusions with the P-W2/D65/D70 codes, calibration spec SHA-256);
   3. builds month-end TR levels (`factors.tr_index.build_month_end_tr_index`, split-adjusted Close + Dividend, P1/P2) and daily `CloseObservation`s (`equity.close_observations`, D64);
   4. runs `factors.momentum.form_momentum_portfolio` and `factors.lowvol.form_lowvol_portfolio_from_results` (with `compute_lowvol` per name; `max_gap_sessions` from the frozen spec) with the gate;
   5. records U, base exclusions, post-screen N, per-factor eligible N, `fraction_excluded` (per factor and WP8 level), exclusion breakdowns by reason, rebalance status, leg size, the stale-mark and terminal counts of the FOLLOWING holding month (D68, D55), the open-case counts (U-R12, D74/U26, U23) and signal distribution summaries (count, min, max, median; D78 U-R7; low-vol on the exact annualised variance plus a 25-significant-digit decimal of the volatility).
2. A synthetic-input entry point (`runs.synthetic`) that loads `tests/fixtures/hand/runner/` (`bars.csv` + `00_inputs.yaml`): the declared split events are injected (D78 U-R2) and security type and financial class are injected (U-R3). It goes through exactly the same month builder, gate conversion and factor calls as the real run.
3. Real-data driver (`runs.counts_cli`, `make runner-counts`): newest common normalized release (exact ids resolved and verified against the release manifests, D35), writes `reports/runner/counts_and_distributions.{json,md}` (committed aggregates, no performance) and `data/reports/runner/` detail parquet (gitignored).
4. Tests: `tests/integration/test_runner_fixtures.py` (manifest guard first, then every value of files 01-04 on exact fractions, file 06 variant a plus perturbation and permutations, and "no return output" for file 05), `tests/unit/runs/` (gate conversion, reason-code drift against the universe constants, determinism, distributions, holding-month classification, open cases, report, CLI helpers).

Out of scope (phase 2 and later, by construction not reachable from phase 1): any holding-month return, `R_high`, `R_low`, spread, funded return, terminal recovery scenario values, cumulative series, benchmark comparison, the account path (costs, borrow, flat periods through the WP3 engine). File 05 of the oracle (academic returns) is phase 2: phase 1 only asserts that it produces no return output.

Structural guarantee: the phase-1 entry point (`runs.phase1.run_phase1`) and every module it imports never import `holding_period_returns`, `academic_holding_result`, `StaleMark`, `TerminalEvent`, `TerminalScenario`, `LegReturns`, `total_return`, `daily_total_return`, `monthly_returns` or any engine module, and no result type has a field that holds a return. A unit test scans the package source (AST) for those names and scans the JSON output for return-like keys. The factor modules compute daily total returns internally for the low-vol variance; those values never leave `factors/` (only the exact variance does).

## 2. [G] page map

| [G] | Used for |
|---|---|
| p.5 | terminated listings are an unresolved risk, never a zero return (terminal counts, `terminated` reason of an absent session after the last row, U-R4) |
| p.6 | prefix invariance: appending later data must not change earlier decisions (variant a of file 06) |
| p.7 | immutable snapshots; every run resolves all logical tables to exact snapshot ids (release ids and file digests recorded); missing is never zero, reason codes `pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown`; "Use decimals or checked precision where exactness matters" (exact `Fraction` signals and variance) |
| p.8 | month-end close, signal from information at that close; one-period total return `(P_end + D)/P_start - 1`; terminated names are never dropped (counted, three recovery scenarios are phase 2); contemporaneous raw prices for the dollar-price filter (rebuilt raw close, D41/D45) |
| p.9 | universe, liquid diagnostic screen, 12 months / 252 sessions, "Publish both the eligible count and the fraction excluded each month", ties by stable id, `floor(0.2 N)` legs, at least 100 names and 20 per leg else unavailable, never back-fill |
| p.10 | momentum eleven-return signal and TR identity, low-vol 252 sessions / 240 valid / specified maximum gap, "Plot signal distributions and eligible counts before performance plots" |
| p.12 | tolerance 1e-10 applies to Float64 fixtures only; every decision here is exact; failed results are kept |
| p.27 | prefix-versus-full, injected extreme values after the decision, order independence (file 06) |
| p.33 | the first fixed factor: counts and distributions before any spread |

## 3. Module map and dependency direction

| Module | Contents | Depends on |
|---|---|---|
| `runs/errors.py` | `RunnerError`, `InvariantViolationError` (a run stops; nothing is smoothed over) | - |
| `runs/results.py` | frozen result types (`Phase1Result`, `MonthResult`, `FactorMonth`, `SignalExclusions`): counts, exact signals, no return field | `factors`, `equity.universe` |
| `runs/provenance.py` | `code_commit` (HEAD, `-dirty` only with `--allow-dirty`), `source_digest` of every package `.py` file | stdlib `subprocess` with a constant argument vector |
| `runs/numbers.py` | exact JSON numbers (`{fraction, decimal, decimal_is_exact}`), 25-digit square roots, `summarize_exact` (count, min, max, median with the even rule of U-R7) | stdlib |
| `runs/gate.py` | `pre_exclusion_reason` (code string to `PreExclusionReason`, closed map), `build_wp8_gate(month, spec_sha256)` | `equity.universe`, `factors.portfolios` |
| `runs/world.py` | `RunnerWorld` (typed inputs, no I/O), `build_security_inputs`, `month_universe`, `first_rows`, `declared_split_detection` | `equity.universe`, `equity.corporate_actions`, `equity.liquidity`, polars |
| `runs/histories.py` | month-end TR histories, daily close observations for the low-vol window | `factors.tr_index`, `equity.close_observations`, `factors.exact` |
| `runs/holding.py` | `BarIndex`, `classify_holding_month` (stale-mark vs terminal counts, D68/D55, no return), `formation_close_open_cases` (U-R12) | polars, `factors.portfolios` (leg names only) |
| `runs/open_cases.py` | `flat_period_precounts` (D74/U26 and U23 data-level counts of the account path, section 7) | `calendar.nyse` |
| `runs/phase1.py` | `Phase1Parameters.from_spec`, `run_phase1` -> `Phase1Result` (months in order, summary) | all of the above, `factors.momentum`, `factors.lowvol` |
| `runs/report.py` | canonical JSON of a result, markdown, detail rows, `sha256` | stdlib, polars |
| `runs/synthetic.py` | fixture loader and `synthetic_world` (declared splits, types, financial classes injected) | `runs.world`, yaml |
| `runs/real.py` + `runs/counts_cli.py` | release resolution (`storage.catalog.resolve_run`, digest check), SEC profiles, world construction, the WP8 cross-check, the CLI | `adapters.sec_submissions`, `storage`, `registry`, `equity.security_types`, `equity.corporate_actions` |

Dependency direction: `runs` imports `equity`, `factors`, `calendar`, `storage`, `registry`, `adapters` (read-only); none of them imports `runs`. Nothing in `runs` imports `aiquant.engine`.
No file under `factors/`, `equity/` or `engine/` is changed.

## 4. Data contracts

### 4.1 Inputs (`RunnerWorld`, frozen, no I/O)

* `bars: pl.DataFrame` with `SimFinId` (Int64, the numeric key), `security_id` (Utf8, the id string used everywhere: `simfin:N` in production, the fixture id such as `K001` in the synthetic world), `Date`, `Close` (Float64: the vendor's split-adjusted, not dividend-adjusted close, never `Adj. Close`), `Volume` (Int64, nullable), `Dividend` (Float64, nullable), `quote_status` (`ok` | `missing`), `missing_reason`, `missing_detail`. Float64 prices are converted to the vendor's decimal by `Fraction(Decimal(repr(x)))` before any arithmetic (D53).
* `raw_close: pl.DataFrame`, the output schema of `reconstruct_raw_close` (production: from `detect_splits`; synthetic: from the injected declared events through the same function).
* `type_decision(key, d) -> (type_exclusion code | None, basis | None)`, `financial_class(key, d) -> 'bank' | 'insurer' | None`, `identifier_exclusion: {key: code | None}`: production reads SEC profiles, the identifier map and the SimFin industry; the synthetic world injects the declared values (U-R3).
* `accepted_splits: {security_id: tuple[date, ...]}` (dated accepted split effective dates, for the U23 precount only), `export_first_date`, `export_last_date` (data end).
* No row after `export_last_date` can exist; the runner never reads a row after a decision date to form a decision: windows are built by session lookup (`decision_window`, observation maps by exact date), the first-row date after `d` is treated as "no row yet" by `build_month`, month-end TR observations beyond the formation month are never read by the signal (`compute_signal` classifies only its twelve months).

### 4.2 Month output (`MonthResult`, frozen dataclass; everything a test or report needs, no returns)

`decision_date`, `formation_month`, `holding_month`, `universe: MonthUniverse` (records, counts), `gate: Wp8Gate`, `momentum: FactorMonth`, `lowvol: FactorMonth`, `wp8_fraction_excluded` (the WP8-level `(U - post-screen N)/U`), `base_exclusion_counts`, `holding_data_status`.
`FactorMonth`: `formation` (the `MomentumFormation` / `LowVolFormation`), `eligible_count` N, `leg_size`, `rebalance` (status, reason_code, details), `fraction_excluded` `(U - N)/U` exact, `signal_exclusions` (count, by reason code, by detail, ids), `holding_month_events` (`status` `counted` | `unavailable_rebalance` | `holding_month_beyond_data`, stale-mark ids, terminal ids), `open_case_no_valid_formation_close` (ids), `distribution`, `precounts` (D74/U26, U23 for that month as a flat-month entry, or `None`).
Distribution (U-R7): momentum `{count, min, max, median, median_rule, middle_values}` exact; low-vol `{count, annualised_variance: {min, max, median...}, signal_min / signal_max / signal_median as exact squares + 25-digit decimals}`; months with N = 0 publish count 0 and null statistics (undefined is never 0); distributions are published also for unavailable months (D78 U-R7).

### 4.3 Report (`reports/runner/counts_and_distributions.json`)

Schema `runner_phase1_counts_v1`; sorted keys, no wall-clock time, no float; integers, strings and exact-number objects only. Header: run kind, release ids (`table@version`) and file SHA-256 of every table, release version, calibration spec (path, status, SHA-256, the parameters used), code commit (`git rev-parse HEAD`, `-dirty` only on explicit `--allow-dirty`) and a digest of the package source, SEC index digest, export first/last date, decision dates, open-case totals (U-R12, D74/U26, U23), limitations. Then `months` (counts, breakdowns, rebalance, distributions, holding-month counts) and `summary` (first/last available month per factor, N ranges, unavailable months, totals). No security-level text.
Exact numbers longer than 200 characters are written as `{decimal, fraction_sha256, fraction_chars}` (the low-vol exact variance of real data has thousands of digits); the exact value is recomputed by the tests on the fixtures, and the detail parquet carries the same digest.

### 4.4 Detail (`data/reports/runner/security_months.parquet`, gitignored)

One row per (decision date, security of U): ids, WP8 outcome (primary reason, failing reasons), momentum status/reason/detail/signal fraction/position/leg, low-vol status/reason/details/n_valid/longest gap/25-digit annualised variance decimal/variance digest/position/leg. Sorted by (date, id); deterministic content.

## 5. Behaviour (per run, per month)

0. Load the frozen spec with `load_frozen_calibration_spec` (refuses anything but `FROZEN_v1`, D66). `Phase1Parameters.from_spec` reads `history.lowvol_max_gap_sessions` (5) and cross-checks the other values the factor code hard-codes (240 valid, 252 slots, 253 closes, 252 annualisation, 11 returns, 100 names, 20 per leg, 0.2 / `floor(0.2 N)`) against the spec and against the code constants; a mismatch is a `RunnerError` before any data is touched.
1. Decision dates: real run: `nyse.month_end_sessions(export_first, export_last)` (the WP8 definition); synthetic: the dates the caller passes (fixture file 00).
2. WP8 month: `month_universe(world, d)` assembles the 60-entry windows by session lookup and the price evidence from the raw-close frame and calls `build_month` (`keep_series=False` for the real run). It is the single month builder of the real and the synthetic run.
3. Gate: `build_wp8_gate(month, spec_sha256)`: `universe_ids` = ids with `in_universe`; `pre_exclusions` = every member of U that is not eligible, `ExclusionRecord(reason=primary, failing_reasons=all failing in P-W4 order)`; `calibration_spec_sha256` = the canonical hash of the loaded spec. A failing reason not in `PreExclusionReason` raises (closed map; drift test).
4. Momentum: month-end observations of every id of U for the months of the export up to the last decision month (`MonthEndObservation`, usable close exact, otherwise the missing reason; dividends of the calendar month on the same split basis), `build_month_end_tr_index(PriceBasis.SPLIT_ADJUSTED, base_level=1)`, `form_momentum_portfolio(histories, U, formation_month, gate=gate)`.
5. Low-vol: for each unscreened id the observation map of the export window (D64: usable bar with volume 0 is stale `no_trade`; zero-OHLC rows missing with the WP4 reason; absent session `pre_listing` before the first row, `unknown` otherwise), `compute_lowvol(..., max_gap_sessions=<spec>, price_basis=SPLIT_ADJUSTED)` (no terminal events: an id of U has a row on `d`, so no terminal event can be on or before the formation close, P-L9), then `form_lowvol_portfolio_from_results`. Observations are built once per id and reused for every month (the window of a month only looks up its own 253 sessions).
6. Counts and distributions from the formations (exact), `fraction_excluded = (U - N)/U` from the formation, the WP8-level fraction from the month.
7. Holding-month events (counts only): for an available rebalance with the holding month complete in the data (`month_end_session(holding_month) <= export_last_date`): every leg name whose month-end close of the holding month is missing is a STALE MARK when a usable quote exists after that session in the data (D68, D78 U-R5), else a TERMINAL EVENT (D55); counts and ids. Unavailable rebalance: no legs, nothing to count, status `unavailable_rebalance` (zero is a fact there and the status says why). Holding month beyond the data: status `holding_month_beyond_data`, counts `null`, never 0.
8. Open cases (section 7).
9. Output order (assertion 2 of the oracle schema): counts and distributions are fully built and stored before anything else; there is no later stage in phase 1.

## 6. Invariants (asserted by the code at run time or by the tests)

I1 `U - N = len(pre_exclusions) + signal_excluded_count` for each factor; the primary-reason breakdown of the screens sums to `U - post_screen_N` (`build_month` asserts).
I2 The gate's universe equals the call's universe (the factor code raises `WP8_GATE_UNIVERSE_MISMATCH` otherwise); the gate's decision date equals the formation session; the gate hash equals the spec hash recorded in the header.
I3 No look-ahead: for every decision date the formation-time outputs (files 01-04 minus the holding-month block) are identical on the data truncated at `d` (with the same dated split table, variant a), on the full data, on the full data with every bar after `d` replaced by an extreme value, and under three input row orders. Holding-month counts are excluded from this assertion (they read the holding month by definition).
I4 Determinism: two runs give byte-identical JSON, markdown and detail parquet bytes; no clock, no randomness, sorted keys and lists, no iteration over a set without sorting.
I5 Exact decisions only: eligibility, ranking, leg membership, the 1,000,000 and 5 thresholds are on `Fraction`; floats appear nowhere in the result types.
I6 Missing is never zero: an excluded name has no signal and no variance; an undefined fraction (`U == 0`) is `null`; a count that cannot be computed is `null` with a status.
I7 Real-data cross-check: the per-month `U` and post-screen `N` of the run are compared with the committed WP8 report when it is for the same release and spec; a difference stops the run (`InvariantViolationError`).
I8 The runner never mutates its inputs; the world and every result are frozen dataclasses.

## 7. Open cases (counts, never decisions)

* U-R12 (D75 (2), WP9 U4): ranked names (valid signal, passed the gate) of each factor whose formation-session close is not a usable positive close. Reading: checked independently on the bars at `d`; B3 and the $5 screen make it 0 by construction; counted per factor and month.
* D74 / U26 and U23 concern the WP3 account path (phase 2). The engine raises on them at run time (D74, D77); phase 1 has no engine run, so it publishes DATA-LEVEL PRECOUNTS of the situations the engine would meet, stated as such in the report. READINGS needing confirmation (listed in section 9, none of them changes a result):
  * flat month of a factor: the rebalance is unavailable (D63, D69); held names = winners and losers of the previous month's rebalance if that one was available (else nothing is held); the flat execution session is `next_session(d)`; the flat period runs to the execution session of the next available rebalance (`next_session(d_j)`), or to the last data session;
  * U26 precondition (D72): held names without a usable quote at the flat execution session (`flat_exit_blocked`);
  * U26(b): of those, names also without a usable quote at the following session (the retry open);
  * U26(a): names without a usable quote at EVERY session from the flat execution session through the next available rebalance's execution session (a new decision would meet a pending retry);
  * U26(d): names without a usable quote at any session from the flat execution session to the end of the data;
  * U26(c) (retry after an `unfilled` input override): 0 by construction (a data-driven run supplies no override), stated as such;
  * U23 (D77): over the flat period, for the assets of the factor (the union of the leg names of every available rebalance of the factor over the whole run): the number of dividend events (a non-null vendor `Dividend`), accepted dated split events and terminal events (a name whose last row is before the data end, event date = the session after its last row) with a date in `[flat execution session, end of period]`. U23 also names the end-of-sample liquidation; that is not a data count and is not published.
  The three U26 counts and U23 are published per factor per flat month and as totals in the header. A flat period with nothing held has zero U26 counts by definition and still counts U23 events of the factor's assets.

## 8. Failure modes

| Failure | Behaviour |
|---|---|
| spec not `FROZEN_v1`, unreadable, or its parameters disagree with the code constants | `RunnerError` before any data is read |
| release version missing for a table, manifest digest differs from the file, duplicate `(SimFinId, Date)` | `InvariantViolationError` (the run stops) |
| a member of U without raw-close evidence at `d`; an id of U without a TR history | `InvariantViolationError` (nothing defaulted) |
| gate failure reason outside `PreExclusionReason`; unknown base code | `RunnerError` (closed maps) |
| factor-layer errors (`FactorError`, `SignalIdentityError`) | propagate with their code; the run stops and writes nothing |
| real run cross-check with the WP8 report fails | `InvariantViolationError` |
| dirty `src/aiquant` without `--allow-dirty` | refuse (provenance); with the flag the commit is `<sha>-dirty` and the digest of the package source is also recorded |
| reports written only after the whole run succeeds; a failed run writes nothing and keeps the previous outputs | atomic write via temporary file + rename |

## 9. Readings and ambiguities (nothing here was silently decided as research policy)

* R-1 `ExclusionRecord.data_level_reason` is left `None` (fixture 02 gate content has primary and failing reasons only).
* R-2 Stale vs terminal needs "a later usable quote": any usable quote after the holding month-end session in the data (D78 U-R5). For a holding month that is not complete in the data the counts are `null` (status `holding_month_beyond_data`), not 0. How far a halted name must be followed is the open part of U-R5 and stays open; the real run's last holding month is affected (decision 2025-09-30, data ends 2025-10-09).
* R-3 D74/U26 and U23 data-level precounts (section 7): the definitions are the builder's readings of D72, D74, D77 and conventions C28/U23/U26, flagged for the orchestrator. They are not engine outcomes.
* R-4 Dividends of a calendar month for the TR index include a vendor `Dividend` on a missing-quote row of that month (the event happened; dropping it would understate the total return); the daily low-vol path keeps the engine rule (a dividend next to a missing close is not used, P-L3).
* R-5 A month-end after a security's last row carries the reason `terminated` (D78 U-R4, unverified); it matters only for months after the last row, which no signal of a name in U reads.
* R-6 The low-vol exact annualised variance is thousands of digits long on real data; the report keeps the 25-digit decimal and a SHA-256 of the exact fraction.
* R-7 SPEC AMBIGUITY (found by the first fixture run, not decided here): the DETAIL text of the B3 data-level reason of an absent row. The fixture writes `before_first_row` for `pre_listing` (LTA1, LTA2 at D1) and `null` for `terminated` (TRM1, "no detail string is specified", SCHEMA.md U-R4); `equity.universe._decision_quote_data_reason` writes `no_row_on_or_before_decision_session` and `no_row_on_decision_session_after_earlier_rows`. `specs/wp8_design.md` section 4.3 specifies only the reason codes. The reason CODE agrees everywhere and is asserted for every case; the detail text is asserted only where a vendor row decides it (zero-OHLC rows). Neither file was changed.
* R-8 The "no return output" key scan treats key names containing `return`, `spread`, `performance`, `sharpe`, `pnl`, `alpha`, `funded`, `r_high`, `r_low` as forbidden, with one allow-listed key: the momentum validity detail code `MISSING_RETURN_IN_WINDOW` (P6, D31), which names a missing monthly return as the REASON of an exclusion and counts exclusions. Spec parameter paths in the header are stored as `{path, value}` list entries, never as keys.
* U-R8 (comparisons with terminal exposure) is not touched in phase 1; U21, U23 (engine side), U-L2 stay unresolved.

## 10. Acceptance tests (how each is satisfied)

| Acceptance (task and plan) | Test |
|---|---|
| manifest guard first | `test_runner_fixtures.py::test_manifest_guard` (also `sha256sum`-equivalent: unlisted file fails) |
| every value of 01 (U, base exclusions, N, per-factor N, fractions, breakdowns, rebalance, leg size, holding-month counts, open cases, distributions) | `test_file_01_*` |
| every value of 02 (gate content, per-security WP8 records: raw close, band, status, dollar volume, failing reasons) | `test_file_02_*` |
| every value of 03 and 04 (exact signals and variance, positions, legs, weights, ties, exclusions with codes and details, gap runs, 25-digit vol) | `test_file_03_*`, `test_file_04_*` |
| file 06 (variant a) + perturbation after `d` + three input orders | `test_prefix_vs_full_*` |
| file 05 is phase 2: no return output | `test_phase1_has_no_return_output` (JSON key scan, AST scan of `aiquant.runs`) |
| counts before performance | order of stages in `Phase1Result` (counts stored; no later stage) and the same test |
| gate conversion, reason-code drift | `tests/unit/runs/test_gate.py` (every `universe.py` code constant maps; `PreExclusionReason` members equal the emitted set) |
| determinism, two runs identical hashes | `tests/unit/runs/test_determinism.py` |
| real data twice with identical hashes, header with release ids, commit, spec hash, open cases | `make runner-counts` run twice; hashes printed |
| spec hash stored in every run (WP8 plan) | gate + header |
| branch coverage of `aiquant.runs` >= 95% | `pytest --cov=aiquant.runs --cov-branch` |

## 11. Security checklist (backend perspective; no UI, no network)

* Auth/authz: not applicable; the run reads local files only. No network access, no API key, no `.env` access, nothing from the environment except the optional `--allow-dirty` flag and paths.
* Input validation: the spec by the frozen loader; releases by manifest digests; fixtures by the manifest guard; every `yaml.safe_load`; paths are `Path` arguments with no shell use; `git` is called with a fixed argument list (no shell, no user text).
* Output: reports hold counts and exact numbers only (no SEC text, no security-level payload in the committed JSON); the detail parquet is under `data/` (gitignored); atomic writes.
* Secrets: none read or written; nothing from `data/` is committed.
* Logging: the CLI prints paths, counts, hashes and elapsed seconds, never secrets.
* Determinism and reproducibility are security properties here (nondeterminism is a defect): no clock in outputs, no randomness, sorted iteration.

## 12. Deliverables checklist

- [x] this design document before code
- [x] `src/aiquant/runs/` package, typed (`mypy --strict`), ruff clean
- [x] synthetic entry point (`runs.synthetic`) and fixture-consuming integration tests (`tests/integration/test_runner_fixtures.py`, manifest guard first, files 01-04 exact, file 06 variant a + perturbation + permutations, file 05 "no return output")
- [x] unit tests under `tests/unit/runs/` (numbers, gate and the drift test, world, histories, holding, open cases, phase 1, report, provenance, synthetic, real path and CLI on a tiny published release)
- [x] branch coverage of `aiquant.runs` >= 95% (`pytest --cov=aiquant.runs --cov-branch`)
- [x] `make runner-counts` (and `.gitignore` covers `data/`), `reports/runner/counts_and_distributions.{json,md}`
- [x] real-data run twice, identical hashes (JSON, markdown and the detail parquet), runtime measured (the final report lists it)
- [ ] `docs/decision_log.md` / `docs/verification_log.md` / traceability are the orchestrator's; unresolved items are listed in the final report
