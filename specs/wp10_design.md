# WP10 design: low-volatility signal and diagnostic portfolio

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective: N/A (no UI). Backend and Security perspectives apply.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, pages 7, 8, 9, 10 and 12 read in full (`pdftotext -layout`). Plan = `docs/plan_phase0a.md` (WP10, section 6). Conventions = `specs/wp10_conventions.md`
(APPROVED: P-L1 and `max_gap_sessions = 5` by D37/D38; P-L2..P-L11 by D61, P-L11 revised for D53: ranking on the exact sample variance). Reused, unchanged: `aiquant.factors.portfolios` (D32, D33, D54, D55, D56), `aiquant.factors.exact` (D53),
`aiquant.factors.momentum.ScreenExclusion`, `aiquant.factors.tr_index.PriceBasis` / `VendorVerification`, `aiquant.equity.returns` (the WP3 double-counted-dividend guard and the total-return formula), `aiquant.calendar.nyse`, `aiquant.storage.reasons.MissingReason`.
Fixtures = `tests/fixtures/hand/wp10/` (read-only for the builder, protected by `MANIFEST.sha256`; independent oracle `verify_oracle.py`). The frozen expectations are those at `max_gap_sessions = 5` (D37); the fixtures also give the illustrative value 2, which the tests exercise as a parameter value only.
Traceability rows served: H06, H07, H08, H09, H11, H12, H13 (conventions header).

The conventions are the specification. This document adds no research rule and no threshold. Every number in `src` is [G p.10] (252 sessions, 240 valid observations, sqrt(252)), D38 (253 closes), [G p.9] (100 names, 20 per leg, 20 percent) or D37 (the value 5, which is
NOT a default of the code: the caller supplies it). Where an implementation detail is not fixed by the conventions or the fixtures it is listed in section 9 as a builder decision, never silently chosen. One point is undecided and is escalated, not guessed (section 10).

## 1. Scope

In scope (plan WP10 and conventions L01-L11):

1. `factors/lowvol.py`: the daily total-return series of the 252 return slots ending at and including the formation close (253 closes), validity of each slot (P-L3, P-L4), gap runs (P-L2), the 240-observation rule, the unresolved terminal event (P-L9), exclusion reasons (P-L7), the exact sample
   variance (divisor n-1 over the n valid returns, P-L6), the float volatility `sqrt(variance) x sqrt(252)` for reporting, the signal `-vol` realised as the exact key `-variance` (P-L10/P-L11 revised).
2. `form_lowvol_portfolio(...)`, mirroring `form_momentum_portfolio`: mandatory WP8 gate (`pre_excluded`), `U`, `N`, `fraction_excluded`, breakdowns, the 100/20 rule on the per-factor eligible count, legs of `floor(0.2 N)`, freeze through the formation's own month.
3. Tests: `tests/integration/test_wp10_fixtures.py` and `tests/unit/factors/test_lowvol*.py` (section 7).

Out of scope (conventions L11, fixtures section 5): the WP8 price and liquidity screens themselves (injected as `pre_excluded`), the next-open execution path and costs (WP3, reached through `freeze`), holding-month returns and terminal scenarios (WP9
`holding_period_returns`, reused unchanged by the caller), the external comparator (WP12), derivation of the stale flag from vendor data (U-L3), the unspecified cases of section 10.

## 2. Module map

| Module | Role |
|---|---|
| `factors/lowvol.py` (new) | constants, input types, `lowvol_window`, `daily_total_return`, `sample_variance_exact`, `compute_lowvol`, `LowVolResult`, `form_lowvol_portfolio`, `form_lowvol_portfolio_from_results`, `LowVolFormation` |
| `factors/errors.py` (one minimal, backward-compatible addition) | two new `FactorErrorCode` members: `MAX_GAP_SESSIONS_NOT_SPECIFIED` (P-L8, fixture 02 `parameter_absent_rejection`) and `UNSPECIFIED_RESOLVED_TERMINAL_EVENT` (section 10). No existing member or behaviour changes. |
| everything else in `factors/` | reused unchanged |

## 3. Data contracts

### 3.1 Input: one close observation per security and session

`CloseObservation(session, close_split_adjusted, stale, missing_reason, dividend_split_adjusted)` (frozen):

- `close_split_adjusted`: exact `Fraction` or `None`. float64 is refused (`EXACT_PATH_REQUIRED`, D53); convert vendor floats with `exact_close_observation` (uses `exact_from_vendor_float`; a non-finite value becomes a missing close with reason `schema_error`, nothing is zeroed).
- exactly one of `close_split_adjusted` and `missing_reason` is set (a `MissingReason`, [G p.7]); `stale = True` (P-L4: the data layer supplies the flag, the code never infers staleness from equal prices) needs a close and no `missing_reason`.
- `dividend_split_adjusted`: cash dividend per share, split-adjusted, on the ex-date `session` (P-L5), `Fraction >= 0` or `None` (no dividend event; a stated zero is a fact, not a missing value).
- `session` must equal the key under which the observation is stored (checked on access).

Per security: `Mapping[date, CloseObservation]`. Only the 253 sessions of the window are ever looked up (`mapping.get(session)`); the mapping is never iterated, measured or scanned, so nothing dated after the formation close is read (forward-vol leakage trap, section 5 I2).
A window session that is absent from the mapping is a missing close with reason `unknown` (B1).

`TerminalEventRecord(effective_date, proceeds_per_share)`: `proceeds_per_share is None` means unresolved (no documented proceeds, WP3 C12); a `Fraction >= 0` means resolved.

Call parameters (all keyword-only, none has a default except where stated): `max_gap_sessions` (P-L8: required; `None` is rejected with `MAX_GAP_SESSIONS_NOT_SPECIFIED`; an `int >= 0`, not a `bool`, otherwise `SCHEMA_ERROR`), `price_basis: PriceBasis` (`SPLIT_ADJUSTED` with explicit dividends, or `VENDOR_TOTAL_RETURN` with a
`VendorVerification` and no dividend; `DIVIDEND_ADJUSTED` or `VENDOR_TOTAL_RETURN` together with an explicit dividend is `DOUBLE_COUNTED_DIVIDEND`, [G p.8], same guard and code as WP3 C08 and `tr_index`), `terminal_events` (default empty).

### 3.2 The window (`LowVolWindow`)

`lowvol_window(formation_session)`: the formation session must be an NYSE session (else `SCHEMA_ERROR`; calendar bounds errors propagate). `return_sessions` = the 252 NYSE sessions `s_(t-251) .. s_t` ascending (the last one is the formation session itself), `anchor_session` = `s_(t-252)`, whose close supplies the previous close of
the first slot (P-L1, D38: 253 closes, 252 return slots). Fixture check: F1 gives anchor 2023-01-30 and first return session 2023-01-31; F2 gives 2023-02-28 and 2023-03-01.

### 3.3 `LowVolResult` (one security at one formation, frozen)

`security_id, formation_session, anchor_session, first_return_session, max_gap_sessions, status (eligible|excluded), reason_code (MissingReason | None), details (sorted LowVolDetail codes), valid_observation_count, invalid_return_count, gap_runs, longest_gap_sessions, mean_return, sum_squared_deviations, variance_sample`.
Eligible: `reason_code None`, `details ()`, the three exact numbers present. Excluded: `reason_code` set, `details` non-empty, the three numbers `None` (missing is never zero: no vol, no signal). Derived (never stored, so they cannot disagree): `variance_annualised = 252 x variance_sample` (the `exact_square` of the fixture vol),
`signal` (the exact ranking key `-variance_sample`), `vol_annualised_float = sqrt(float(variance_sample)) x sqrt(252)` (reporting only), `signal_float = -vol_annualised_float`. `__post_init__` enforces the consistency above, so a hand-built result (fixture 05 builds the 100 ranked names from exact vol inputs) cannot be inconsistent.

### 3.4 `LowVolFormation` (one formation, mirrors `MomentumFormation`)

`formation_month, formation_session, holding_month, max_gap_sessions, results (the names that passed the WP8 gate, ascending id), screen_exclusions (WP8 failures, ascending id), rebalance (RebalanceOutcome)`; properties `universe_count` (U), `post_screen_count`, `eligible_count` (N), `fraction_excluded = (U-N)/U`,
`signal_exclusions`, `exclusions` (screen failures and low-vol exclusions, ascending id), `signal_exclusions_by_reason` ([G p.7] codes), `signal_exclusions_by_detail`, `screen_exclusions_by_reason`, `month_label()`, `freeze(label)` (own formation month, review MINOR 3 of WP9).

## 4. Algorithms

Notation: `s_0` the anchor, `s_1 .. s_252` the return sessions, `s_252 = t` the formation close.

1. Classify each of the 253 closes: absent -> invalid `unknown` (B1); `stale` -> invalid `no_trade` (P-L3: the value of a stale bar is never read); missing -> invalid with its own `missing_reason`; a close `<= 0` -> invalid `schema_error` (B2); otherwise valid.
2. Slot `i` (1..252) is valid iff the closes at `s_(i-1)` and `s_i` are both valid (P-L3); its value is `r_i = (P_i + D_i)/P_(i-1) - 1` through the WP3 formula `equity.returns.total_return` (D_i = 0 when no dividend event). An invalid slot is dropped: never zero, never a multi-session return, never rescaled. The reason of an invalid slot is the reason of the
   earlier-in-time invalid close among `{s_(i-1), s_i}` (L03). A dividend on an invalid slot is not used (no bridging).
3. Gap runs (P-L2): maximal runs of consecutive invalid slots, each `(first_session, last_session, length)`; runs touching either window edge count; `longest_gap_sessions` is the maximum (0 if none).
4. Exclusion tests (all evaluated, details sorted by code point): `BELOW_MIN_VALID_OBSERVATIONS` iff `n < 240`; `MAX_GAP_EXCEEDED` iff `longest > max_gap_sessions` (equality allowed); `UNRESOLVED_TERMINAL_EVENT` iff some terminal event with `effective_date <= t` has no documented proceeds (P-L9; fires regardless of count and gaps;
   events dated after `t` are only compared by date and never change the result). `reason_code = terminated` if the terminal rule fires (precedence), otherwise the reason of the earliest invalid slot (P-L7; at least one invalid slot exists whenever the count or the gap test fails).
5. Eligible: with the `n` valid returns `x`, `S1 = sum x`, `S2 = sum x^2` (exact `Fraction`), `mean = S1/n`, `SSD = S2 - S1^2/n` (algebraically and, in exact arithmetic, identically equal to `sum (x - mean)^2`; about eight times faster on realistic prices, B6), `variance_sample = SSD/(n-1)` (P-L6; `n >= 240`, so `n-1 > 0`).
   `vol = sqrt(variance_sample) x sqrt(252)` is a float for reporting (the constant `sqrt(252)` is independent of `n`, H08); it never decides eligibility or ranking.
6. `form_lowvol_portfolio` (production entry point): validate the month (`formation_session(formation_month)`, last NYSE session of the month, M01), the universe ids (unique, non-empty), `max_gap_sessions`, the WP8 gate (`resolve_pre_exclusions`: a mapping or the named `NO_WP8_SCREENS_SYNTHETIC_ONLY`, else `WP8_GATE_REQUIRED`) and that every
   pre-exclusion id lies in `U` (D54); screened names are not read at all. Then, for each unscreened id in ascending order, `compute_lowvol` on the shared window; then the formation of the rebalance from the results.
7. `form_lowvol_portfolio_from_results`: the same formation from precomputed `LowVolResult`s (every unscreened universe id needs exactly one result, no result outside `U`, all with the formation session and one `max_gap_sessions`). It builds `signals = {id: -variance_sample}` for the eligible results and calls `form_rebalance(signals,
   universe_count=len(U), pre_excluded=...)`: exact `Fraction` keys, so the global order of D33 (signal descending, id ascending) is `variance ascending, ties by id ascending`; legs `floor(0.2 N)`; the 100/20 rule on `N`; unavailable encoding (P7) and weights are those of WP9, unchanged.

## 5. Invariants

- I1 Window: the 252 return slots end AT the formation close, inclusive; the anchor close is the 253rd; nothing later is a slot. A window ending at `t-1` and a window reaching past `t` are wrong (fixture 04 mutations).
- I2 No look-ahead: nothing dated after the formation close is read. Test: a mapping that raises on any lookup of a later date; the full-history result equals the prefix-truncated result; the calm and wild futures of fixture 04 give the identical F1 result.
- I3 Missing is never zero: excluded results carry no vol; an invalid slot is dropped, never replaced; a stale carry is not a zero return; a genuine unchanged price IS a valid zero return.
- I4 Exact decisions (D53, D61): eligibility, variance, ranking key and legs are exact `Fraction`; two names with exactly equal return multisets have exactly equal variances and are ordered by id, whatever the order of their returns (float summation could differ in the last bits; the exact path cannot).
- I5 `vol_annualised_float` equals `sqrt(252 x variance_sample)` within 1e-12 relative; `variance_annualised = 252 x variance_sample`; annualisation never depends on `n` or on calendar days.
- I6 Permutation invariance: ranking, legs, weights and counts do not depend on the order of the universe ids or of the observation mappings.
- I7 Determinism: no clock, no randomness, no unordered iteration; the canonical output hash is identical across runs, interpreters with different `PYTHONHASHSEED`, and input orders.
- I8 Counts: `U - N = len(screen failures) + low-vol exclusions`; the two breakdowns sum to `U - N`; the 100/20 minimum applies to `N`.
- I9 The value of a stale close never influences any output (property test).

## 6. Failure modes and named errors

All raise before any partial output; a failure is never turned into a fallback value.

| Code | Where | Cause |
|---|---|---|
| `MAX_GAP_SESSIONS_NOT_SPECIFIED` | `compute_lowvol`, `form_lowvol_*` | `max_gap_sessions` is `None` (P-L8; a missing keyword is a Python `TypeError`, there is no default and no "no gap rule" fallback) |
| `DOUBLE_COUNTED_DIVIDEND` (`DoubleCountedDividendError`, reused) | `compute_lowvol` | `DIVIDEND_ADJUSTED` or `VENDOR_TOTAL_RETURN` basis with an explicit dividend in the window ([G p.8]); the whole run is rejected |
| `UNSUPPORTED_PRICE_BASIS`, `UNVERIFIED_VENDOR_SERIES` | `compute_lowvol` | a basis other than the two supported; a vendor series without `VendorVerification` (same rules as `tr_index`) |
| `UNSPECIFIED_RESOLVED_TERMINAL_EVENT` | `compute_lowvol` | a RESOLVED terminal event with `effective_date <= t` and no unresolved one (U-L2 is undecided, section 10) |
| `EXACT_PATH_REQUIRED` | `CloseObservation`, `LowVolResult` | float64 input (D53) |
| `SCHEMA_ERROR` | everywhere | bad `max_gap_sessions`, formation session not an NYSE session, observation key/session mismatch, both or neither of close and reason, negative dividend or proceeds, duplicate or empty ids, a pre-exclusion outside `U`, inconsistent or missing results |
| `WP8_GATE_REQUIRED` | `form_lowvol_*` | `pre_excluded` neither a mapping nor the named sentinel (D54) |
| `CalendarBoundsError` (reused) | window, month | outside the NYSE calendar bounds (never extrapolated) |

Security checklist (adapted; no auth, network, SQL, HTML, files or secrets in this package): the trust boundary is the caller's data. Every public entry point validates type, range and shape before use (exact number kind, key/session equality, non-negative parameters, known enum members); errors carry a stable code
and are never swallowed; no `eval`, no float conversion of exact input, no file is read or written, no network, no secret is read or printed; no global mutable state (the only module-level values are immutable constants); outputs are frozen dataclasses with read-only mappings; the fixtures are read only by tests,
guarded by the manifest check.

## 7. How each acceptance test of the plan (WP10) is satisfied

| Plan WP10 test | Satisfied by |
|---|---|
| Annualization factor | fixture 01 (S001-S003 exact `vol^2 = 252 x variance`); `test_lowvol.py`: `sqrt(252)` constant, independent of `n` (n = 240 and 252 give `vol^2 = 252 var`), mutation references (sqrt 365, none, x252) reproduced by wrong helpers and asserted different |
| Zero-return stretches | fixture 03 S001 (genuine constant close: 252 valid zero returns, vol exactly 0, eligible) and S003 (10 genuine zero returns inside the variance); a zero-variance name ties by id with another |
| Illiquid stale prices | fixture 03 S002, S004, S005 and fixture 02 stale closes: stale is not a valid observation, the next slot is invalid too, the gap rule decides; the stale-as-zero mutation value is reproduced and asserted different |
| Forward-vol leakage trap | fixture 04 (calm = wild at F1, differ at F2; mutation window-at-t-1 and window-shifted-forward reproduced and asserted different); guarded mapping that raises on any later date; property test: replacing every observation after the formation close leaves the whole result equal |
| Exactly the 240-observation boundary | fixture 02 S001 (240 kept) and S002 (239 excluded, both with longest gap 2); unit tests that build 240 and 239 valid slots by other layouts |
| Gap 5 kept, 6 excluded; edge runs | fixture 02 S005 (5), S006 (6), S007 (leading), S008 (trailing) at 5 (and 2 as a parameter value); unit tests of runs of 1..7 at several positions |
| No unresolved terminal event, precedence | fixture 06 S001-S004 at both gap values (S002 excluded by the terminal rule alone at 5; S004 eligible at F1, excluded at F2); resolved event: explicit error (section 10) |
| Ranking, ties, 20 percent legs, minimum counts, no zero for missing | fixture 05: 100 ranked names built from exact vols, full ranking order, four tie groups, legs, weights, both availability cases, counts, mutations (+vol, ids descending, short ranked separately, missing as zero) reproduced and asserted different; input order ascending, descending and shuffled |
| Rejections | `test_lowvol_negative_paths.py`: one test per code of section 6 (parameter absent, double-counted dividend, bad basis, float input, bad parameters, bad inputs) |
| Portfolio: gate, counts, 100/20 on the per-factor count, legs, freeze, exact ties at both leg boundaries where naive float vols differ in the last bits | `test_lowvol_portfolio.py` (the tie universe: rotations of one price cycle give exactly equal variances whose naive float vols differ; ids are the opposite of the float order, so a float ranking would pick the other member at the long and at the short boundary) |
| Prefix and permutation invariance, determinism hash | `test_lowvol_properties.py` and `test_lowvol_determinism.py` (hypothesis `derandomize=True`; canonical SHA-256 across runs, interpreters and input orders; exact-variance tie test where naive float vols differ in the last bits) |
| >= 95 percent branch coverage of the new module | measured with `pytest --cov=aiquant.factors.lowvol --cov-branch`; reported |

## 8. Proposed defaults and their status

> Status note (review NIT): there are no open proposed defaults; the "proposed" wording of earlier drafts is superseded by the approvals D37, D38 and D61. Kept as the record.

All conventions are approved (D37, D38, D61); no new proposed default is introduced here. Nothing is added to `specs/calibration_spec.yaml` (it already holds the `lowvol_*` entries, owned by another agent); the code takes `max_gap_sessions` as an argument, so the frozen value 5 is supplied by the caller from the spec.

## 9. Builder decisions not fixed by the conventions (for the decision log or overruling)

- **B1** Input shape: `Mapping[date, CloseObservation]` per security, looked up only on the 253 window sessions; an absent window session is a missing close with reason `unknown`; an id of `U` without any observations is excluded with reason `unknown` (WP9 B2, B15 analogues). Observations outside the window are never inspected.
- **B2** A close `<= 0` is treated as missing with reason `schema_error` (WP9 B3 analogue; L02 says only "non-positive prices (schema error)"). Contained and visible, never zero, never a crash of a universe run.
- **B3** A stale bar must carry a close (a carried copy); the value is never read, so no consistency check against the previous close is made (the verifier of the fixtures does that on its inputs).
- **B4** A terminal event with `effective_date > t` is never used (invisible). An unresolved event with `effective_date <= t` fires P-L9 whatever its date relative to the window start. A resolved event with `effective_date <= t` is the undecided U-L2: it raises unless an unresolved event already excludes the name (section 10).
- **B5** The ranking key is `-variance_sample` (exact), exactly as D61 states; `-vol` and `-(252 x variance)` order identically because `vol` is a strictly increasing function of the variance. `vol_annualised_float` is derived from the exact variance on access (`sqrt(float(var)) x sqrt(252)`), so two names with equal exact variance always report equal floats.
- **B6** `SSD = S2 - S1^2/n` instead of `sum (x - mean)^2`: identical in exact arithmetic (tested against the deviation form on the fixtures and on random series), about eight times cheaper on 252 realistic returns.
- **B7** `price_basis` is a required argument with the `tr_index` rules (B13 of WP9): `SPLIT_ADJUSTED` or `VENDOR_TOTAL_RETURN` with verification; `RAW` and `DIVIDEND_ADJUSTED` exist so that a declared basis is refused with its exact reason. The guard looks at every explicit dividend on the 253 looked-up sessions (also on invalid slots and on the anchor session, whose dividend no slot uses: an explicit dividend next to an adjusted series is evidence of a mixed basis, so the run is rejected conservatively).
- **B8** `compute_lowvol` accepts any NYSE session as the formation close (the signal is defined at a close); the month-end rule (M01) lives in `form_lowvol_portfolio`, which derives the session from the formation month, as `form_momentum_portfolio` does.
- **B9** `form_lowvol_portfolio_from_results` is strict: a missing result for an unscreened universe id, a result for an id outside `U`, mixed formation sessions or mixed `max_gap_sessions` raise `SCHEMA_ERROR` (nothing is guessed, nothing dropped). `form_lowvol_portfolio` ignores terminal-event lists of ids it does not compute (screened or outside `U`), like momentum ignores histories outside the master.
- **B10** The reason of an excluded name without the terminal rule is the reason of the earliest invalid slot (P-L7), even when a later, longer run of another reason caused the exclusion; the conventions say so and the fixtures avoid mixed reasons (a unit test pins the rule).
- **B11** Two members were added to `FactorErrorCode` (section 2); no other existing file is edited.

## 10. Spec ambiguity escalated (not guessed)

**U-L2 (resolved terminal events).** [G p.10] requires "no unresolved terminal event". P-L9 (D61) defines unresolved (no documented proceeds) and says an unresolved event on or before the formation close excludes. Nothing decides what a RESOLVED event (known proceeds) on or before the formation close does to eligibility (the name has no
prices after the event, so the count and gap tests may or may not already exclude it, and the fixture S005 probe says the implementation "must not silently choose"). The conservative implementation: `compute_lowvol` raises `UNSPECIFIED_RESOLVED_TERMINAL_EVENT` for such an input (unless an unresolved event already excludes the name), so
no value is produced by an unapproved rule. The SimFin free export has no delisting proceeds, so production inputs carry unresolved events only; the case cannot arise there until the data layer supplies proceeds. Needs a user decision before proceeds are supplied. Related and also open (not implemented): U-L3 (how the data
layer derives the stale flag), U-L5 (tradability at the formation close), U-L6, U-L7.

## 11. Implementation status

- [x] Read plan WP10, conventions, decision log D31-D33, D37, D38, D51-D56, D59, D61, WP9 conventions and design (section 12), the portfolio, momentum, TR-index, exact, numeric, error and calendar modules, [G p.7-10, 12], SCHEMA.md and every fixture value.
- [x] `factors/lowvol.py`, `factors/errors.py` (two codes).
- [x] Tests (section 7): `tests/integration/test_wp10_fixtures.py`, `tests/unit/factors/test_lowvol.py`, `test_lowvol_negative_paths.py`, `test_lowvol_portfolio.py`, `test_lowvol_properties.py`, `test_lowvol_determinism.py`, shared helper `wp10_world.py` (seeded worlds, an independent flag-string model, a guarded mapping, canonical hash). Measured results are in the builder report.
- [x] Mutation self-check (performed by hand, not part of the suite): 28 deliberately wrong variants of `lowvol.py` (window ending at t-1 or of 251 slots, divisor n, SSD with the wrong n, gap `>=`, 240 with `<=` or 239, latest instead of earliest reason, later close of the pair as reason, terminal events visible when future, strict `<`, no terminal precedence, a resolved event ignored, stale as valid,
  missing as zero, non-positive close accepted, edge runs dropped, the first slot reading the wrong anchor, details unsorted, sqrt(365), float vol without annualisation, ranking on +variance or on a float key, dividend dropped, dividend guard skipped or blind to the anchor, a read after the formation close, screened names computed) are all rejected by the suite. The first run of this check found one survivor (the guard
  ignoring the anchor session's dividend); a test was added and B7 was made explicit.

## 12. Review fixes (D54 gate, m3, m5, m6)

Everything below changes `src/aiquant/factors/` and its tests only (`aiquant.equity` is untouched; the runner builds the gate).

- M1, the typed gate. `form_lowvol_portfolio` and `form_lowvol_portfolio_from_results` take `gate: Wp8Gate | None = None, synthetic: bool = False` instead of `pre_excluded` (section 4 steps 6 and 7 and the failure table of section 6 are superseded accordingly). `Wp8Gate` (decision date, universe `U`, screen failures, SHA-256 of the frozen calibration spec) is defined in `aiquant.factors.portfolios`, see `specs/wp9_design.md` section 13.1. The gate's decision date must equal the formation session derived from `formation_month` (`WP8_GATE_DATE_MISMATCH`) and its universe must be `universe_ids` (`WP8_GATE_UNIVERSE_MISMATCH`); `{}` is not a gate; `synthetic=True` is the only other way and is recorded (`wp8_screens_applied = False`). `LowVolFormation` exposes `wp8_screens_applied` and `calibration_spec_sha256` (m5: the hash the gate carried; the runner reads `max_gap_sessions` from the frozen spec and passes it, there is still no default). `LowVolFormation.freeze(label, *, synthetic=False)` refuses an unscreened formation unless `synthetic=True` is passed.
- M2: the WP8 screen vocabulary gains `price_split_date_uncertain` (D65 U8, D70), see `specs/wp9_design.md` section 13.2.
- m3: `form_lowvol_portfolio_from_results` re-checks every result: formation session and `max_gap_sessions` (as before), and now anchor and first return session against `lowvol_window(session)`, and `LowVolResult.validate()` (counts, `variance_sample = ssd/(n-1)`, `ssd >= 0`, mean above -1). `LowVolResult.__post_init__` calls the same `validate()`, so a hand-built result is checked at construction and again where it is ranked (a result altered after construction is caught). The mean cannot be re-derived from the sum of squares, so only the stated bounds are checked.
- Holding-month evidence (`holding_period_returns`, `academic_holding_result`: terminal events must be dated in the holding month (m6), stale marks (D68), the missing month of an unavailable rebalance (D63)) is shared with WP9 and described in `specs/wp9_design.md` sections 13.3 and 13.4.
