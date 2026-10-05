# WP9 design: equity momentum signal and diagnostic portfolio

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective: N/A (no UI). Backend and Security perspectives apply.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, pages 8, 9, 10, 12 and 33 read in full. Plan = `docs/plan_phase0a.md` (section 1, WP8, WP9, section 6). Conventions = `specs/wp9_conventions.md`
(APPROVED: P3 = D31, P4 = D32, P5 = D33; PROPOSED, implemented as documented and marked PROPOSED in the docstrings: P1, P2, P6, P7, P8, P9). Execution path = `specs/wp3_conventions.md` v1.1 and `specs/wp3_design.md`
(the WP3 engine is reused unchanged). Fixtures = `tests/fixtures/hand/wp9/` (read-only for the builder, protected by `MANIFEST.sha256`; independent oracle `verify_oracle.py`).
Traceability rows served: H05, H10, H11, H12, H13 (conventions header).

The conventions are the specification. This document adds no research rule. Where an implementation detail is not fixed by the conventions or the fixtures it is listed in section 9 as a builder decision (to be logged or overruled), never silently chosen.
No numeric threshold is introduced here: every number is [G p.9] (20 percent legs, 100 names total, 20 per leg), [G p.10] (the 2-12 month window, eleven returns, skip of month t-1), [G p.9] (funded legs +-0.5, gross 1; spread gross 2)
or [G p.12] (the absolute tolerance 1e-10, used only by tests and passed in by the caller, never defaulted in `src`).

## 1. Scope

In scope (plan WP9 items 1-2 and the "separate account simulation" of [G p.33]; the 2x3 layout of item 3 is out of scope, conventions M09/U8):

1. `factors/months.py`: calendar-month ordinals and the month-end session (last NYSE session, M01) via `aiquant.calendar.nyse`.
2. `factors/tr_index.py` (re-exported from `factors/momentum.py`): month-end total-return (TR) index from a **split-adjusted close plus dividends** (M02, P1), with the WP3/returns double-counted-dividend guard.
3. `factors/momentum.py`: monthly returns, the eleven-return signal `prod_(k=t-12)^(t-2)(1+r_k) - 1` (skip t-1), the independent identity `TR_(t-2)/TR_(t-13) - 1`, validity (D31) with exclusion reasons (P6), formation at the last NYSE session of month t-1,
   exact (`Fraction`) and float64 paths from one generic implementation.
4. `factors/portfolios.py`: one global order (D33), legs `floor(0.2 N)` (D32), minimum 100 total / 20 per leg (P7), equal weights, ECONOMIC_FACTOR_SPREAD and FUNDED_RESEARCH_PORTFOLIO with the WP3 labels, eligible count and fraction excluded (P8), path labels (P9),
   the gross academic close-to-close leg returns, and frozen targets in the WP3 scenario input format.
5. `factors/errors.py`: named errors with stable codes (`FactorError`, `SignalIdentityError`).

Out of scope: the WP8 price and liquidity screens (U6: the caller passes the names that survive them; `eligible_count` here is the momentum-validity count), low volatility (WP10), the French 2x3 layout and value weights ([G p.10], M09), the action on carried positions when a rebalance is
unavailable (U1), TR chaining variants (U2), a missing return in the holding month (U3), tradability at the formation close (U4), plots and the discrepancy log (they need real data and an external comparator, WP12).

## 2. Module map

| Module | Contents |
|---|---|
| `factors/errors.py` | `FactorErrorCode` (StrEnum), `FactorError(ValueError)` with `.code`, `SignalIdentityError`. No dependencies. |
| `factors/months.py` | `month_ordinal`, `year_month`, `month_label`, `month_end_session`, `formation_session`. A month is an `int` ordinal `12 * year + month - 1`; the fixtures' `m = 1..14` map to 2023-01..2024-02. |
| `factors/_numeric.py` | Typed helpers for the two number types (`Fraction` exact, `float` float64): kind detection, positive-and-finite test, sum (`Fraction` sum or `math.fsum`). No global state. |
| `factors/tr_index.py` | `MissingMonth`, `MonthEndObservation`, `build_month_end_tr_index`, `SPLIT_ADJUSTED_BASIS`, `VENDOR_TOTAL_RETURN_BASIS`. |
| `factors/momentum.py` | `SignalWindow`, `signal_window`, `monthly_returns`, `compute_signal` -> `SignalResult`, `compute_universe_signals`, `form_momentum_portfolio` -> `MomentumFormation`, `ValidityRule`, `ExclusionDetail`; re-exports of the TR builder. |
| `factors/portfolios.py` | `leg_size`, `rank_signals` -> `RankedName`, `form_rebalance` -> `RebalanceOutcome`, `PortfolioWeights`, `holding_period_returns` -> `HoldingPeriodReturns`, `freeze_targets` -> `FrozenTargets` (`wp3_target()`, `wp3_target_entry()`), `PortfolioLabel`, `ReturnPath`, constants. |

Dependency direction: `momentum -> portfolios, tr_index, months, _numeric, errors, aiquant.storage.reasons`; `portfolios -> tr_index (the `MissingMonth` marker), months, _numeric, errors, aiquant.engine.scenario (the WP3 `Target` type)`; `tr_index -> months, _numeric, errors, aiquant.equity.returns, aiquant.engine.errors (via the guard)`; `months -> aiquant.calendar.nyse, errors`. `portfolios` takes plain `{id: signal}` mappings and does not know the momentum types, so the formation pipeline lives in `momentum`.
Nothing here imports `aiquant.engine.ref_simulator` or the vector engine; the account path is run by the caller (tests do it) from the frozen targets.

## 3. Data contracts

### 3.1 Month-end TR history (input of the signal)

`tr_by_month: Mapping[int, N | MissingMonth]`, `N` is `Fraction` or `float`. Key = month ordinal; value = the TR level at the close of that month's last NYSE session, or `MissingMonth(reason: MissingReason)`.
A month **absent** from the mapping is missing with reason `unknown` (B2). Levels are comparable only inside a contiguous run (B4). A level that is not positive, or a float that is not finite, is treated as missing with reason `schema_error` (B3, U5).
All values of one call must have the same type (`TypeError` otherwise, code `MIXED_NUMBER_TYPES`); `int` and `bool` are rejected (`TypeError`) so that no silent conversion happens.

### 3.2 Month-end observation (input of the TR builder)

`MonthEndObservation(month, session, close_split_adjusted | None, missing_reason | None, dividends_split_adjusted: tuple[N, ...])`. Exactly one of close and reason is set. `session` must equal the last NYSE session of `month` (M01, P2: no carry-forward of an older close; a
security that did not trade at the month-end session is a `MissingMonth(no_trade)` observation). Closes are on one common split-adjusted basis; dividends are per share on the same basis (M02, P1: summed within the month, not reinvested inside the month).

### 3.3 SignalResult

Frozen. `security_id`, `formation_month` (t-1), `holding_month` (t), `status` (`selected` | `excluded`), `signal`, `identity_ratio` (the independent `TR_(t-2)/TR_(t-13) - 1`), `window_returns` (eleven values, offset -12 first), `reason` (P6),
`detail` (`MISSING_RETURN_IN_WINDOW`), `missing_month_ends` (required range m(t-13)..m(t-2), ascending, each with its reason), `invalid_return_months` (k in t-12..t-2 whose return needs a missing end), `valid_return_count`,
`missing_outside_window` (explicit or absent months of the history up to and including the formation month, outside the required range; never months after the formation close, B6). An excluded result has `signal is None`: missing is never zero.

### 3.4 RebalanceOutcome (P7, P8)

`status` (`available` | `unavailable`), `reason_code` (`None` when available, `MissingReason.UNKNOWN` when unavailable), `details` (sorted `BELOW_MIN_LEG_NAMES`, `BELOW_MIN_TOTAL_NAMES`), `universe_count` (U), `eligible_count` (N), `fraction_excluded` (`Fraction (U - N)/U`, `None` when U = 0),
`leg_size` (k = N // 5), `ranking` (every eligible name with position, signal and leg; empty when unavailable), `winners`, `losers` (ranking order; `None` when unavailable), `economic`, `funded` (`PortfolioWeights`; `None` when unavailable).

### 3.5 FrozenTargets and the WP3 scenario input format

`FrozenTargets(decision_date, formation_month, holding_month, portfolio_label, path, weights)` with `decision_date` the formation session (last NYSE session of month t-1) and `path = NEXT_OPEN_EXECUTION`.
`wp3_target()` returns an `aiquant.engine.scenario.Target(decision_date: str, weights: Mapping[str, Fraction])` (exact). `wp3_target_entry()` returns the parsed-YAML shape of one `inputs.targets` entry
(`{"decision_date": "YYYY-MM-DD", "weights": {id: Decimal}}`, ids sorted); it raises `NON_TERMINATING_WEIGHT` when a weight has no finite decimal expansion (for example 1/21), because the document form accepts only `int` and `Decimal` (no binary float, no silent rounding).
`wp3_inputs_fragment()` returns `{"portfolio_label": label, "targets": [entry]}`. The WP3 loader independently re-checks gross exposure 1 and net 0 (funded) or gross 2 (economic) in exact arithmetic (`PORTFOLIO_LABEL_EXPOSURE_MISMATCH`); this module checks the same before it hands anything over.

## 4. Algorithms

Notation as in the conventions: `f = t-1` is the formation month, `t = f + 1` the holding month, ordinals.

1. `signal_window(f)`: return months `f-11..f-1` (= t-12..t-2, eleven), required TR months `f-12..f-1` (= t-13..t-2, twelve), skipped month `f`.
2. `compute_signal`: read only months `<= f`. Classify each of the twelve required entries (value, `MissingMonth`, absent -> unknown, non-positive/non-finite -> schema_error). `invalid_return_months` = k in `f-11..f-1` with TR_k or TR_(k-1) not a value; `valid_return_count = 11 - len(invalid)`.
   If any required end is missing: excluded (D31), `reason` = reason of the earliest missing required month (P6), `detail = MISSING_RETURN_IN_WINDOW`, no signal, no bridging, no zero. Otherwise `r_k = TR_k/TR_(k-1) - 1`, `signal = prod(1 + r_k) - 1`, `identity_ratio = TR_(t-2)/TR_(t-13) - 1`;
   the two must agree: exactly for `Fraction`, within the caller's `identity_abs_tol` for `float` (required, no default: D20 pattern; the fixture value is 1e-10, [G p.12]); otherwise `SignalIdentityError` (nothing is returned, neither value is "picked"). The returned `signal` is the product form (the definition, [G p.10]).
3. `form_momentum_portfolio`: signals for every id of the security master at the formation date (sorted), `eligible = selected`, `U = len(master)`, then `form_rebalance`.
4. `rank_signals`: sort key `(-signal, id)` (D33: one global order, signal descending, id ascending, code-point comparison). NaN and infinite signals are rejected. Position `p = 1 + #(larger) + #(equal with smaller id)`.
5. `form_rebalance`: `k = N // 5` (= floor(0.2 N), D32, exact integer arithmetic); available iff `N >= 100 and k >= 20` (P7). Winners = positions 1..k, losers = positions N-k+1..N. Weights: economic `+1/k`/`-1/k` (gross 2), funded `+1/(2k)`/`-1/(2k)` (gross 1). Names in the middle get no weight (zero target by absence).
6. `holding_period_returns` (path `ACADEMIC_CLOSE_TO_CLOSE_GROSS`, P9): `R_high = mean(r_i, winners)`, `R_low = mean(r_i, losers)`, economic spread `R_high - R_low`, funded `0.5 (R_high - R_low)`. A missing return of a leg name raises `MISSING_HOLDING_RETURN` (U3: no convention exists; never dropped, never zero).
7. `freeze_targets`: refuses an unavailable rebalance (`REBALANCE_UNAVAILABLE`, U1: no exit order is invented); otherwise freezes the weights of the chosen label for the decision date.

## 5. Invariants

- I1 Identity: for every selected name `signal == identity_ratio` (exact for `Fraction`, within the stated tolerance for `float`); disagreement raises.
- I2 No look-ahead: months after the formation month never enter any field of `SignalResult` (property test: altering them leaves the whole result equal).
- I3 Month t-1 is skipped: `signal` is independent of TR_f; the month f diagnostics may list it as missing but it never excludes a name.
- I4 Missing is never zero: no signal for an excluded name; no return fabricated; every missing month carries one of the seven [G p.7] codes.
- I5 Permutation invariance: ranking, legs, weights and counts do not depend on the iteration order of the input mapping or of the universe ids.
- I6 Tie determinism: equal signals are ordered by id ascending; positions are a permutation of 1..N; winners and losers are disjoint, each of size k, both inside the ranking; for N >= 100 the legs have at least 20 names (so the leg test never binds when the total test passes).
- I7 Weights: economic gross exactly 2, funded gross exactly 1, net 0; funded = economic / 2 for every name and for the leg return.
- I8 Determinism: no clock, no randomness, no iteration over unordered containers; float sums use `math.fsum` (order independent).
- I9 Unavailable rebalance: no legs, no weights, no targets, `reason_code unknown`, details sorted.

## 6. Failure modes and named errors

All raise before any partial output is returned; a failure is never converted into a fallback value.

| Code | Where | Cause |
|---|---|---|
| `DOUBLE_COUNTED_DIVIDEND` (`aiquant.engine.errors.DoubleCountedDividendError`, reused) | `build_month_end_tr_index` | a basis other than split-adjusted (for example `dividend_adjusted`, `vendor_total_return`) together with an explicit dividend, via `equity.returns.guard_against_double_counted_dividend` ([G p.8]) |
| `UNSUPPORTED_PRICE_BASIS` | TR builder | basis not in {split_adjusted, vendor_total_return} and no dividend (U6 analogue: unverified adjusted series) |
| `UNVERIFIED_VENDOR_SERIES` | TR builder | `vendor_total_return` without `vendor_methodology_verified=True` ([G p.8], plan WP4 item 2) |
| `SCHEMA_ERROR` | observations, window, rank | non-consecutive or duplicate months, both/neither close and reason, NaN signal, duplicate ids, universe smaller than eligible set |
| `NOT_MONTH_END_SESSION` | `MonthEndObservation` | `session` is not the last NYSE session of `month` (M01, P2) |
| `MIXED_NUMBER_TYPES` | signal, rank, returns, TR builder | `Fraction` and `float` in one call (a `FactorError` with the code; an `int`, `bool` or `str` level is a plain `TypeError`) |
| `TOLERANCE_NOT_SPECIFIED` | `compute_signal` | float values and no `identity_abs_tol` |
| `SIGNAL_IDENTITY_DISAGREEMENT` (`SignalIdentityError`) | `compute_signal` | product form and TR ratio disagree |
| `REBALANCE_UNAVAILABLE` | `freeze_targets` | target requested from an unavailable rebalance (P7) |
| `MISSING_HOLDING_RETURN` | `holding_period_returns` | a winner or loser has no return in the holding month (U3) |
| `UNKNOWN_PORTFOLIO_LABEL` | `freeze_targets` | label outside the two WP3 labels |
| `NON_TERMINATING_WEIGHT` | `wp3_target_entry` | weight without a finite decimal expansion |
| `CalendarBoundsError` (reused) | `months` | month outside the NYSE calendar bounds; the calendar never extrapolates |

Security checklist (adapted; no auth, network, SQL, HTML, files or secrets in this package): the trust boundary is the caller's data. Every public entry point validates type, range and shape before use (`isinstance` on the number kind, finite and positive levels, consecutive months, known labels); errors
carry a stable code and never swallow; no `eval`, no `float` conversion of exact input, no file is read or written, no network, no secret is read or printed; no global mutable state; output objects are frozen dataclasses with read-only mappings; the fixtures are read only by tests, guarded by the manifest check.

## 7. How each acceptance test of the plan (WP9) is satisfied

| Plan WP9 test | Satisfied by |
|---|---|
| Off-by-one identity on hand-selected months | `test_wp9_fixtures.py` fixtures 01 and 05: per name and formation the eleven returns, product, signal and TR ratio compared on the exact fraction; the three off-by-one mutation values of the fixtures are asserted NOT equal to the implementation, and each is reproduced by a deliberately wrong test helper so the test is shown to be sensitive. Unit: `SignalIdentityError` by forcing a disagreement. |
| Skipped-month inclusion | fixture 01 (S001 jump in m13: A skips it, B has it), fixture 05 (S002, S005), unit test that altering TR_f never changes the signal. |
| Missing-price handling | fixture 02 (every probe: interior gap, t-1 only, pre_listing, t-13 only, m14 only, t-2), reason codes and detail codes compared exactly; the missing-as-zero values are asserted NOT produced (there is no signal). |
| Split dates | fixture 01 corporate action check (S002 2-for-1): the builder on split-adjusted closes reproduces the fixture TR levels exactly; the trap (raw closes across the split) is asserted different. |
| Dividend (M02, P1) | fixture 01 S003 m9 (0.04); price-only trap 0.02 asserted different; `DOUBLE_COUNTED_DIVIDEND` rejection for a dividend-adjusted series plus dividend. |
| Winner/loser sign | fixtures 03, 04, 05: winners = highest signals; swapped-legs spread asserted different; unit test on a hand case. |
| Two manually inspected portfolios | fixture 05 formation A and B: full ranking of 100 positions, signals, legs, named positions, tie groups. Fixture 03 full ranking, tie resolution, weights, leg returns, spread, funded return. |
| Deterministic tie-breaking | fixture 03 (T1, T2, T3) plus the mutation `tie_break_id_descending`, `bottom_leg_ranked_separately...`; hypothesis: permutation invariance and all-equal signals ordered by id. |
| Minimum-count rule triggers unavailable | fixture 04 (N = 99, N = 101 with two ineligible, no back-fill), allocation table N = 95..110, brute force N = 100..20000 for the impossibility claim. |
| Eligible count and fraction excluded published | fixtures 02, 04, 05: `eligible_count`, `universe_count`, `fraction_excluded` compared exactly. |
| Look-ahead trap | hypothesis: altering any TR after the formation month leaves the whole `SignalResult` unchanged; prefix equality on the fixtures. |
| Next-session execution from frozen targets as a separate account simulation ([G p.33]) | integration test: the frozen targets of fixture 03 (both labels) are run through the WP3 reference simulator (exact) and vector engine (float64, 1e-10): the account return over the holding session equals the fixture's funded return `1/1000` and economic spread `1/500` (zero costs, open-to-close), labels `cost_scenario` plus the portfolio label. |
| Exact and float agree | the same fixtures run with `float` inputs: signals within 1e-10 of the exact fractions, leg membership as sets identical. |
| Signal distributions and eligible counts before performance | counts are first-class outputs (`MomentumFormation.eligible_count`, `fraction_excluded`); plotting is WP12. |
| Discrepancy log | needs an external comparator; not applicable to synthetic data. Reported, not built. |
| >= 95 percent branch coverage on `factors/` (plan section 6) | measured with `pytest --cov=aiquant.factors --cov-branch`; reported. |

## 8. Proposed defaults (marked in docstrings)

> Status note (review NIT, D56, D61): the "PROPOSED" wording below is the history of the builder deliverable. P1, P2, P6, P7, P9 were APPROVED by D56 (P8 as revised by D54), so the docstrings of `tr_index.py` and `momentum.py` no longer call them proposed. Nothing in this section is open any more; the text is kept unchanged as the record.

P1 (monthly return form), P2 (no carry-forward), P6 (reason of the earliest missing month, detail `MISSING_RETURN_IN_WINDOW`), P7 (unavailable encoding), P8 (excluded fraction denominator), P9 (path labels) are PROPOSED, not signed off; every test and fixture value built on them is conditional.
P3 (D31), P4 (D32) and P5 (D33) are approved. Nothing here is frozen into `specs/calibration_spec.yaml`.

## 9. Builder decisions not fixed by the conventions (for the decision log or overruling)

> Status note (D54-D56, D63, D68): B3 is covered by the approved P-conventions of the data layer; B8 (U1) is closed by D63 (academic month MISSING, account path flat, D69); B9 (U3) is replaced by D55 (terminal events) and D68 (stale marks); B14 is replaced by D54 / D59 U10 (WP8 gate). The entries are kept as the record.

- **B1** Month representation: `int` ordinal. Fixture `m` maps to `month_ordinal(2023, 1) + m - 1`.
- **B2** A month absent from a TR history is missing with reason `unknown` (a gap in the data is never skipped, never zero, never an error that would stop a universe run).
- **B3** A non-positive or non-finite TR level, close or dividend is treated as missing with reason `schema_error` (conventions M04 define validity as "present, non-missing, positive"; U5 leaves the non-positive case unspecified; this resolves it visibly and contained, with a [G p.7] code). Needs sign-off.
- **B4** TR builder after a gap: the chain restarts at `base_level`; levels are comparable only within a contiguous run. The signal can never straddle a gap because D31 excludes any window with a missing month-end. Dividends of a month with a missing close are not used (no bridging, M04). The conventions do not fix TR level behaviour after a gap (U2).
- **B5** The returned signal is the product form; the TR ratio is retained and must agree. The float tolerance is a required argument. For `Fraction` the comparison is exact and a supplied tolerance is ignored.
- **B6** Diagnostics `missing_outside_window` stop at the formation month (information available at the formation close, [G p.8]). Fixture 02 lists for formation A the missing month m14 (the holding month t) for S006, which is after the formation close; the test compares the fixture list restricted to months `<= f` and asserts that the omitted entries are exactly the later months. The signal and the eligibility are unaffected.
- **B7** An unavailable rebalance reports `leg_size` (k = N // 5, as the fixture lists it) but an empty ranking, no legs, no weights.
- **B8** `freeze_targets` raises for an unavailable rebalance instead of emitting an exit target (U1 unresolved).
- **B9** `holding_period_returns` raises `MISSING_HOLDING_RETURN` when any leg name lacks a return (U3 unresolved).
- **B10** `fraction_excluded` is an exact `Fraction` on both number paths and `None` when the security master is empty (division undefined, never 0).
- **B11** Weights are exact `Fraction` on both number paths; the WP3 document form needs a finite decimal expansion, the typed `Target` does not.
- **B12** Float path: the same generic code, pure Python float64, sums by `math.fsum`; ties compare exactly (no epsilon): the exact path is the oracle for tie logic (conventions M12). Product and ratio forms can differ in the last bits for float inputs, so analytically tied signals can order differently from the exact path; on the fixtures this never moves leg membership (tested).
- **B13** TR builder accepts only `split_adjusted` (dividends allowed) and `vendor_total_return` (verified flag, dividends forbidden); `raw` is not accepted because a raw series is not split-neutral across a split (M02); other bases raise.
- **B14** `eligible_count` is the count of names with a valid momentum signal (U6: WP8 screens are applied by the caller before or by passing a master that already reflects them).
- **B15** Histories of ids outside the security master are ignored; ids of the master without history are excluded with reason `unknown`.

## 10. Implementation status

- [x] Read plan, conventions, decision log D18-D22 and D31-D33, SCHEMA.md and every fixture YAML, WP3 conventions and design, `calendar/nyse.py`, `equity/returns.py`, `storage/reasons.py`, guide pages 8, 9, 10, 12, 33.
- [x] `factors/errors.py`, `months.py`, `_numeric.py`, `tr_index.py`, `momentum.py`, `portfolios.py`.
- [x] `tests/integration/test_wp9_fixtures.py` (manifest guard, fixtures 01-05, mutation references, float path, WP3 engine run of the frozen targets) and `tests/unit/factors/` (months, TR builder, momentum, portfolios, numeric helpers, hypothesis properties with `derandomize=True`).
- [x] ruff, ruff format, mypy --strict, pytest, branch coverage of `aiquant.factors` (numbers in the builder report).
- [x] Mutation self-check (performed by hand, not part of the suite): a deliberately wrong implementation (window lag, id-descending ties, ceil legs, dropped dividend, swapped legs, latest-instead-of-earliest reason, future months in the diagnostics, missing return as zero, minimum leg 19, funded weight, spread sign, raw basis accepted) is rejected by the tests in every case. The reason rule P6 (earliest versus latest missing month) is NOT distinguished by any fixture, because every fixture window has one reason or one missing month; a unit test covers it.

## 11. Observations on the fixtures (no fixture was edited)

- Fixture 02 lists, for formation A and security S006, the missing month-end m14 (the holding month t) under `missing_month_ends_outside_window`. That month lies after the formation close, so the implementation (B6) does not report it; the test compares the fixture list restricted to months up to the formation month and asserts that the omitted entries are exactly the later ones. Not a defect of the expected signal or eligibility.
- Fixture 05 formation B: the unskipped, shifted-window mutation (`TR_(t-1)/TR_(t-12) - 1`) does not change leg membership (empty difference lists). Its detectability at B rests on the named signal values, which the test compares and asserts different from the implementation. The lagged-window mutation at B equals formation A's legs and is detected by membership.

## 12. Review fixes (D53-D55)

Fixer response to the adversarial review (no BLOCKING finding). Decisions: D53, D54, D55 (`docs/decision_log.md`); P1, P2, P6, P7, P9 are approved (D56), so the "PROPOSED" wording of sections 8-9 is superseded for them and P8 is read as revised by D54. Everything below changes `src/aiquant/factors/` only.

### 12.1 Exact decisions (D53, review M1; MINOR 1)

- New `factors/exact.py`: `exact_from_vendor_float(x) = Fraction(Decimal(repr(x)))` (the shortest round-trip decimal, i.e. the vendor's decimal string; float subclasses convert by value; NaN and infinities raise `SCHEMA_ERROR`; `int`, `bool`, `str` raise `TypeError`), `exact_observation` (a month-end observation; a non-finite close or dividend next to a close becomes a missing month with `schema_error`, B3; an already missing month keeps its reason) and `exact_history` (vendor-published TR levels). Convert BEFORE any arithmetic.
- Structural: `rank_signals` and `form_rebalance` take exact `Fraction` signals only and raise `EXACT_PATH_REQUIRED` for float64 (`MIXED_NUMBER_TYPES` for a mixture, `TypeError` for `int`). `form_momentum_portfolio` scans the histories (months up to the formation month only) and raises `EXACT_PATH_REQUIRED` for float64; `RebalanceOutcome`, `RankedName` and `MomentumFormation` are no longer generic. The float64 path stays in `compute_signal`, `compute_universe_signals` and `build_month_end_tr_index` (statistics: signal distributions) and cannot reach a leg member.
- MINOR 1: on the production path the identity check is exact equality (`form_momentum_portfolio` has no `identity_abs_tol` argument); the float tolerance remains for the statistics path only, so a `SignalIdentityError` from the tolerance comparison is unreachable from production.
- Tests: `test_wp9_review_fixes.py::test_tie_straddling_the_leg_boundary_follows_d33_on_the_production_path` (100 names; analytic tie groups of four at the winner boundary, positions 19..22, and at the loser boundary, positions 79..82, whose float64 signals differ in the last bits: 0.5000000000000002 versus 0.4999999999999998 and 0.20000000000000018 versus 0.19999999999999996; the float order would pick A3, A4 over A1, A2 and B1, B2 over B3, B4; the test asserts the D33 order and that the float order differs). The two float-leg tests were rewritten: float64 signal VALUES are compared on the statistics path; float64 formation is asserted refused; float returns are averaged over the exact legs.

### 12.2 The WP8 gate (D54, review M2, S2, S6; D59 U10)

- (Superseded by section 13.1: the mapping / sentinel is replaced by a typed `Wp8Gate` or `synthetic=True`.) `form_rebalance(signals, *, universe_count, pre_excluded)` and `form_momentum_portfolio(histories, ids, month, *, pre_excluded)`: `pre_excluded` is MANDATORY: a mapping `{id: ExclusionRecord}` (an empty mapping means "screens applied, nothing failed"), or the named `NO_WP8_SCREENS_SYNTHETIC_ONLY` (synthetic tests and fixtures only; recorded as `wp8_screens_applied = False`). Anything else raises `WP8_GATE_REQUIRED`.
- `ExclusionRecord(reason, failing_reasons, data_level_reason)` with `PreExclusionReason` = the P-W2 screen codes (`price_below_min`, `price_unsupported_raw_close`, `price_band_straddles_5usd` (D58), `dollar_volume_window_incomplete`, `dollar_volume_below_min`); `failing_reasons` follows P-W4 (price, coverage, median; one per stage; first = primary). Base-universe failures are outside U (W03) and are not injected.
- Semantics: screened ids count in U (`universe_count`), appear in `exclusions` (`ScreenExclusion`, merged with the momentum-history exclusions, ascending id), are never ranked whatever their signal and are not even read in `form_momentum_portfolio` (no `SignalResult`); a pre-exclusion outside U is a `SCHEMA_ERROR`. `fraction_excluded = (U - N)/U` with N the ranked names; counts published: `universe_count` (U), `post_screen_count` (U minus screen failures), `eligible_count` (N, the per-factor count, D59 U10), `signal_excluded_count`; breakdowns `screen_exclusions_by_reason` (primary reason) and `signal_exclusions_by_reason` (P6 codes) sum to U - N. The 100/20 minimum and `floor(0.2 N)` use N.
- Builder decision B16: `U >= N + len(pre_excluded)` is enforced (a screened name is in U and not in N).

### 12.3 Terminal events in the holding month (D55, review M3; WP3 C12)

- `holding_period_returns(outcome, returns, *, terminal_events=None)`. A leg name whose return is missing with reason `terminated` (or absent) AND that has a caller-supplied `TerminalEvent(effective_date, start_close, last_valid_close, dividends_before_termination)` yields three scenarios side by side, recovery fractions `TERMINAL_RECOVERY_FRACTIONS = (1, 7/10, 0)` (D55, exact), with `holding return = (f x last_valid_close + dividends)/start_close - 1`, aligned with WP3 C12 (`specs/wp3_conventions.md`: recovery scenarios are fractions of the last valid close, position value `q x f x V_last`; dividends ex before the event are cash first, C01/C07). The result carries the affected weights per name (`TerminalExposure`: economic `+-1/k`, funded `+-1/(2k)`) and gross sums. `HoldingPeriodReturns.resolved` is `None`; reading `r_high`, `r_low`, `economic_spread` or `funded_return` raises `UNRESOLVED_TERMINAL_EXPOSURE`: no headline picks a scenario. D55: a material unresolved terminal exposure blocks any investment-grade performance claim (materiality is not defined here and not decided).
- A missing return without a supplied event still raises `MISSING_HOLDING_RETURN` (a terminated mark without an event follows the WP3 C23 pattern). Builder decisions B17: an event next to a valid return, or next to a return missing for another reason, is a `SCHEMA_ERROR` (conflicting evidence); an event for a non-leg name is ignored; start close, last close, dividends are on one split-adjusted basis and one number kind with the returns; `dividends_before_termination` is explicit (a stated 0 is a fact, not a missing value).
- The three fractions are a user decision (D55), not an estimate; they are not yet listed in `specs/calibration_spec.yaml` (another agent edits it): to be added there by the orchestrator.

### 12.4 Smaller items

- MINOR 2: `PriceBasis` enum (`SPLIT_ADJUSTED`, `VENDOR_TOTAL_RETURN` accepted; `RAW`, `DIVIDEND_ADJUSTED` exist so that a declared basis is refused with its exact reason). A plain string is refused (`UNSUPPORTED_PRICE_BASIS`), even one that spells a member. `vendor_methodology_verified: bool` became `vendor_verification: VendorVerification | None` with a non-blank `evidence_reference`; a bare bool or string raises `UNVERIFIED_VENDOR_SERIES`. Accepted bases are unchanged.
- MINOR 3: `MomentumFormation.freeze(label)` (own formation month); `freeze_targets` stays for WP10.
- MINOR 4 (tests): float tolerance assertions use `abs(a - b) <= 1e-10`; `test_03_gap_open_makes_the_next_open_path_differ_from_the_academic_path` (open 102 versus formation close 100: next-open return = academic x 100/102, funded 1/1020, spread 1/510, against 1/1000 and 1/500).
- NITs: comment on the `RAW_PRICE_BASIS` use in `tr_index.py` (the WP3 guard's name for "the series does not contain the dividend"); `month_ordinal` rejects `bool` and `float` arguments; `identity_abs_tol` is validated (`None` or a finite non-negative `float`) also for `Fraction` inputs and for an empty universe; `FrozenTargets.weights` is a read-only copy (`MappingProxyType`); `compute_universe_signals` validates the formation month even for an empty universe (tester defect; the strict xfail markers were removed).

## 13. Review fixes M1-M4, m3-m6 and NITs (D54, D63, D68, D70)

Fixer response to the second read-only review (no BLOCKING finding). Everything below changes `src/aiquant/factors/` and its tests only; `aiquant.engine` (the D69 account path is the separate WP3 v1.3 work package) and `aiquant.equity` are untouched.

### 13.1 M1: the typed WP8 gate (D54)

- `portfolios.Wp8Gate(decision_date, universe_ids, pre_exclusions, calibration_spec_sha256)` (frozen). `decision_date` is the formation session the screens were evaluated at; `universe_ids` is `U` (stored as a sorted tuple, unique non-empty strings; any collection is accepted at construction); `pre_exclusions` is `{id: ExclusionRecord}` (every id must be in `U`, stored read-only in ascending id order; an empty mapping states "screens applied, nothing failed"); `calibration_spec_sha256` is 64 lower-case hex digits (the canonical SHA-256 of the FROZEN spec, D66; the factors package never loads the spec: the runner builds the gate from the WP8 output and passes the hash it computed, so there is no import of `aiquant.equity` and no cycle). Validation errors are `SCHEMA_ERROR`.
- Production entry points `form_rebalance`, `form_momentum_portfolio`, `form_lowvol_portfolio`, `form_lowvol_portfolio_from_results` take `gate: Wp8Gate | None = None, synthetic: bool = False` instead of `pre_excluded`. Exactly one of the two: a gate, or the explicit `synthetic=True` (synthetic tests and fixtures only). Neither, both, a mapping, `{}`, `None` without `synthetic=True`, or a non-bool `synthetic` are refused (`WP8_GATE_REQUIRED`, or `SCHEMA_ERROR` for the non-bool). The sentinel `NO_WP8_SCREENS_SYNTHETIC_ONLY` and `resolve_pre_exclusions` are removed (`resolve_gate` replaces the latter).
- Checks with a gate: `gate.decision_date == formation session` (typed `WP8_GATE_DATE_MISMATCH`; `form_rebalance` has no month, so it takes `formation_session` and refuses a gate without it); the universe of the call equals the gate's `U` as a set (`WP8_GATE_UNIVERSE_MISMATCH`; in `form_rebalance`: `universe_count == |U|` and every ranked name in `U`).
- Records: `RebalanceOutcome` carries `wp8_screens_applied`, `calibration_spec_sha256` and `wp8_decision_date` (consistent or `SCHEMA_ERROR`); `MomentumFormation` and `LowVolFormation` expose `wp8_screens_applied` and `calibration_spec_sha256` (review m5: the hash passed in the gate; the runner reads `max_gap_sessions` from the frozen spec); `FrozenTargets` has the required keyword-only `wp8_screens_applied` (no default) and `calibration_spec_sha256`.
- Refusals: `freeze_targets`, `MomentumFormation.freeze`, `LowVolFormation.freeze` and the three emitters of `FrozenTargets` (`wp3_target`, `wp3_target_entry`, `wp3_inputs_fragment`; the first two were added to close a bypass) raise `WP8_GATE_REQUIRED` for an unscreened outcome unless `synthetic=True` is passed (the flag is a permission, not an assertion). `freeze_targets` also checks that a gated outcome was gated at the formation session of `formation_month` (`WP8_GATE_DATE_MISMATCH`). Builder decision B18: because the gate already fixes `U`, the old "pre-exclusion outside `U`" check moved to the construction of the gate.

### 13.2 M2: WP8 screen vocabulary (D65 U8, D70)

`PreExclusionReason` gains `price_split_date_uncertain` at the price stage (stage 0) of the P-W4 order: it replaces pass / fail / straddles there, later stages stay listed in `failing_reasons`, a second price-stage code is refused. Drift guard: `test_pre_exclusion_vocabulary_equals_the_codes_emitted_by_the_wp8_universe` compares the string constants `PRICE_*` / `DV_*` of `aiquant.equity.universe` (imported in the TEST only) with the enum.

### 13.3 M3: stale marks (D68)

`holding_period_returns(outcome, returns, *, holding_month=None, terminal_events=None, stale_marks=None)`. A leg name with a missing holding return (any reason except `terminated`, or absent) and a caller-supplied `StaleMark(last_valid_session, last_valid_close, start_close, dividends_before)` is marked at its last valid close: `r = (last_valid_close + dividends_before)/start_close - 1` (the start close is part of the mark because the return needs `P_start`, like `TerminalEvent.start_close`). The result stays resolved (a headline exists) and carries `stale_marks` (`StaleExposure`: weights, the missing reason) with `stale_mark_count`, per leg counts and the affected gross weights, to be published each month. A missing return with neither event nor mark still raises `MISSING_HOLDING_RETURN`. Contradictory evidence is a `SCHEMA_ERROR` (mark next to a valid return, next to a `terminated` return, or together with a terminal event of the same name). `last_valid_session` must lie in the holding month or at the formation (calendar-month test; when the outcome carries the gate's decision date, not before that session): `STALE_MARK_OUTSIDE_WINDOW`. Open question (not decided here): a name without a valid formation close has no start close (U4); the mark is refused for it.

### 13.4 M4: academic month MISSING (D63)

`UnavailableMonth(formation_month, holding_month, reason_code unknown, details)` holds no number. `academic_holding_result(outcome, returns, *, formation_month, ...)` returns it for an unavailable rebalance and the ordinary `HoldingPeriodReturns` otherwise; `holding_period_returns` keeps raising `REBALANCE_UNAVAILABLE` for direct misuse. The account path (D69) is not part of this package.

### 13.5 Smaller items

- m3 (WP10): `form_lowvol_portfolio_from_results` re-checks every result with `lowvol_window(session)` (anchor and first return session) and `LowVolResult.validate()` (counts, `variance = ssd/(n-1)`, `ssd >= 0`, mean above -1; the mean itself is not derivable from the other numbers).
- m4: the docstring of `momentum._check_identity` states that the exact-path identity is a tautology (both forms read one window; a shifted window still satisfies it) and that the window is guarded by the off-by-one mutation tests of fixtures 01 and 05; `test_the_exact_path_identity_is_a_tautology_and_cannot_see_an_off_by_one_window` demonstrates it.
- m6: a `TerminalEvent` used by a leg name must have its effective date inside the holding month (`TERMINAL_EVENT_OUTSIDE_HOLDING_MONTH`); `holding_month` is therefore required whenever events or marks are supplied.
- NITs: the diagnostics outside the required range in `compute_signal` iterate the allowed months by range (first month of the history .. formation month) and look up only months the history lists; stale "PROPOSED DEFAULT" wording of `tr_index.py` and `momentum.py` replaced by the D56 approval (history kept in sections 8-9 of this document with status notes).
