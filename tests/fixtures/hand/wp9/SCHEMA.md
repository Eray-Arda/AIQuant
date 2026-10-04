# WP9 hand-fixture schema (`schema_version: 1`; conventions `specs/wp9_conventions.md`, DRAFT v1, PROPOSED, NOT SIGNED OFF)

Purpose: a builder or tester can write a loader and a comparison harness for the files in this directory without guessing.
Source of truth: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` pages 7, 8, 9, 10, 12, 33; execution conventions from `specs/wp3_conventions.md`.
All securities are fictional (`S001`, `S002`, ...), all prices and TR values are synthetic round numbers. No vendor data.

**Conditionality.** Every file has a `conditional_on` list naming the PROPOSED DEFAULTS (P1..P9 of the conventions) its expected values depend on. Until the user signs off sign-off items (a)
(integer allocation rule) and (e) (meaning of "12 months of valid history") and the extra items P5, P7, P8, a test built on these fixtures proves conformance to the PROPOSED rules only.
Do not freeze them into `specs/calibration_spec.yaml` before that sign-off.

Files: `01` to `05` (`NN_name.yaml`), `verify_oracle.py` (independent re-derivation: stdlib + PyYAML + fractions, imports no project code), `MANIFEST.sha256` (SHA-256 of every file here except the manifest itself).
Fixtures are generated once and never edited by hand to make a test pass. A fixture changes only through a documented re-derivation by `quant-fixture-author` (a note in `docs/decision_log.md`).
Run `python3 tests/fixtures/hand/wp9/verify_oracle.py` (exit code 0 = all agree) and, inside this directory, `sha256sum -c MANIFEST.sha256`.

## 1. Encoding rules

- UTF-8 YAML, safe subset. Dates are quoted strings `"YYYY-MM-DD"`; calendar months are strings `YYYY-MM`. Never let a loader build date objects.
- **Numbers.** Every computed number is a mapping `{fraction, decimal, decimal_is_exact}`:
  - `fraction`: the EXACT value as a reduced fraction string (`"11/50"`, integers as `"2"`). Load with `Fraction(text)`. **Compare on this** (exact equality for an exact/Decimal engine).
  - `decimal`: a display string; exact when `decimal_is_exact` is true, otherwise rounded to 15 significant digits. A Float64 engine compares `float(decimal)` (or `float(Fraction)`) within the absolute tolerance 1e-10 [G p.12].
  - Plain YAML integers (counts, `k`, `pos`, TR index values) are exact integers.
- **Derivations.** Every record that carries a number also carries a `derivation:` string (or a key containing `derivation`) showing the arithmetic step by step so a human can recheck it with a calculator. `verify_oracle.py`
  re-derives every number independently and also checks that each number sits under a record with a derivation.
- **Missing** is `null` plus a reason code from [G p.7] (`pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown`), never 0.
- Key order inside mappings is not significant. List order is significant only where stated (`ranking` lists are in position order; `tr` lists are in month order).

## 2. Common blocks

- `month_ends`: list of `{m, calendar_month, month_end_session, derivation?}`; `m = 1..14` are the calendar months 2023-01..2024-02 and `month_end_session` is the last NYSE session of the month (M01).
- `securities`: list of `{id, tr, ...}`. `tr` is the month-end TR index for `m = 1..14` in order (list position p holds month `m = p + 1`); `null` = missing, with `missing_reasons` (fixture 02) mapping `"m<i>"` to the reason code.
- `formations`: two formation dates. `A`: close of 2024-01-31 (`t-1 = m13`, holding month t = m14 = 2024-02). `B`: close of 2024-02-29 (`t-1 = m14`, holding month 2024-03). `index_map` gives the month indices of `t`, `t-1`, `t-2`, `t-12`, `t-13`.
- `validity_rule_param`: `ALL_11_RETURNS_VALID` (PROPOSED P3; the only rule with expected outputs). Fixture 02 additionally shows `informational_alternative_rules` (NOT proposed).

## 3. Fixture index

| file | shows | conventions |
|---|---|---|
| `01_signal_identity` | 3 securities, 14 month-ends, 2 formation dates. Per security and date: the 11 monthly returns (offset -12..-2), the product, the signal `prod(1+r) - 1`, the TR ratio identity (equal exactly), mutation references (`wrong_window_t_minus_11_to_t_minus_1`, `wrong_twelve_returns_t_minus_12_to_t_minus_1`, `wrong_window_t_minus_13_to_t_minus_3` (null for A: needs month 0), `split_ignored_signal`, `dividend_dropped_signal`), rankings under the correct and the shifted window (they differ). `corporate_action_checks`: S002 2-for-1 split in m6 (0.10), S003 dividend in m9 (0.04) with trap values. `month_end_edge_cases`: weekend, Good Friday, early-close month-ends | M01 to M04 |
| `02_missing_month` | 7 securities, 2 dates. Excluded with reason code and detail (`MISSING_RETURN_IN_WINDOW`, list of missing month-ends and invalid return months, valid count < 11); eligible names with the signal; missing month-end outside the window listed. Edge probes: interior gap (S002), only t-1 (S003: eligible at A, excluded at B), pre_listing (S004), only t-13 (S005: excluded at A, eligible at B), only m14 (S006), t-2 (S007). Missing-as-zero mutation, `ENDPOINTS_ONLY` informational output | M04, M05 |
| `03_ranking_and_legs` | N = 100, ids S001..S100, given signals `(37 n mod 101 - 50)/100` with 3 tie groups (T1 winner boundary, T2 three-way at the loser boundary, T3 adjacent). Full ranking with derivations, 20 winners / 20 losers, tie resolution, weights (economic +-1/20 gross 2, funded +-1/40 gross 1), next-month returns, `R_high`, `R_low`, economic spread, funded return (= half). Mutations: ids descending, loser leg ranked separately, swapped legs, divide by N | M05 to M09 |
| `04_min_count` | cases N = 99 (unavailable), N = 100 (available, 20/leg), 101 universe with 2 ineligible (unavailable, no backfill), N = 101 (floor/round/ceil differ), N = 200; allocation table N = 95..110 (floor, round, ceil, agreement flag, status); the impossibility argument | M06, M07, M10 |
| `05_two_dates_manual` | 8 named securities with hand-designed TR paths plus 92 fillers (rule in `filler_rule`), N = 100, formation A and B: signals, full ranking of 100 with position derivations, legs, named positions, mutation references (shifted window for both, lagged window for B), exact ties, skipped-month probes (S002, S005), window drop-out (S003) | M03 to M08 |

## 4. Result record fields

- Signal record (01, 02): `security`, `eligible`, `status` (`selected` | `excluded`), `signal` (number or `null`), and for excluded: `reason_code`, `detail`, `missing_month_ends_in_required_range`, `invalid_return_months`, `valid_return_count`.
- Ranking row (03, 05): `{pos, id, signal, leg (winner|middle|loser), derivation}`; `pos = 1 + #(larger signal) + #(equal signal with smaller id)`.
- Availability (04): `{status: available|unavailable, reason_code (unknown when unavailable), details (sorted detail codes), winners, losers, weights}`; unavailable has `null` legs and weights.
- `k_by_rule`: leg size under `floor`, `round`, `ceil` (round never meets a half: N/5 has fractional part 0, .2, .4, .6 or .8). Expected membership uses the PROPOSED `floor`.

## 5. Comparison rules for tests

Strings, integers, booleans and `null` exactly; numbers on the exact fraction (or `1e-10` absolute for Float64); lists of ids exactly in the stated order (ranking order) or as sets where the field says `sorted`. Every ranking test must also pass under
a random permutation of the input names (permutation invariance). Never loosen a comparison, skip or delete a fixture to get green; a suspected fixture defect goes to `quant-fixture-author` for re-derivation.

## 6. Not in scope of these fixtures

The next-open execution path (WP3 engine, from the frozen targets of fixture 03), costs, borrow, value weights, the French 2x3 layout, the WP8 price and liquidity screens, action on carried positions when a rebalance is unavailable,
missing return in the holding month, reinvestment conventions within a month. See `specs/wp9_conventions.md` "Unspecified".
