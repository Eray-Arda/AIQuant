# WP10 hand-fixture schema (`schema_version: 1`; conventions `specs/wp10_conventions.md`, DRAFT v1, PROPOSED, NOT SIGNED OFF)

Purpose: a builder or tester can write a loader and a comparison harness for the files in this directory without guessing.
Source of truth: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` pages 7, 8, 9, 10, 12; ranking and leg rules from the approved decisions D31-D33 (`docs/decision_log.md`); month-end,
exclusion-reason and unavailable-rebalance encodings from `specs/wp9_conventions.md`; corporate-action conventions from `specs/wp3_conventions.md`.
All securities are fictional (`S001`, `S002`, ...), all prices are synthetic round numbers. No vendor data.

**Conditionality.** Every file has a `conditional_on` list naming the PROPOSED DEFAULTS (`P-L1`..`P-L11` of the conventions) its expected values depend on. The low-vol "specified maximum gap" is sign-off item (b),
UNRESOLVED: every outcome that depends on it is given for the two ILLUSTRATIVE values `max_gap_sessions` = 2 and 5, labelled `ILLUSTRATIVE, NOT a project default`. A test built on these fixtures proves conformance to
the PROPOSED rules at those parameter values only. Do not freeze any of it into `specs/calibration_spec.yaml` before the sign-off.

Files: `01` to `06` (`NN_name.yaml`), `verify_oracle.py` (independent re-derivation: stdlib + PyYAML + fractions + decimal, imports no project code), `MANIFEST.sha256` (SHA-256 of every file here except the manifest).
Fixtures are generated once and never edited by hand to make a test pass. A fixture changes only through a documented re-derivation by `quant-fixture-author` (a note in `docs/decision_log.md`).
Run `python3 tests/fixtures/hand/wp10/verify_oracle.py [dir]` (exit code 0 = all agree) and, inside this directory, `sha256sum -c MANIFEST.sha256`.

## 1. Encoding rules

- UTF-8 YAML, safe subset. Dates are quoted strings `"YYYY-MM-DD"`. Never let a loader build date objects.
- **Numbers.** Every computed number is a mapping, in one of two forms:
  - rational value: `{fraction, decimal, decimal_is_exact}`. `fraction` is the EXACT value as a reduced fraction string (`"11/50"`, integers as `"2"`); load with `Fraction(text)` and **compare on this**. `decimal` is a display
    string: exact when `decimal_is_exact` is true, otherwise rounded to 15 significant digits.
  - square root of a rational (vol, daily sd): `{exact_square, decimal, decimal_is_exact: false, decimal_significant_digits: 25, computed_with}`. `exact_square` is the exact fraction whose square root is the value
    (for `vol` it equals the annualised variance `252 x variance`). `decimal` is the value to **25 significant digits**, computed with Python `decimal` at **context precision 60** (ROUND_HALF_EVEN) as the square root of the exact
    square, then rounded to 25 digits. For a negative value (`signal_negative_vol`) the record has `sign: negative` and the decimal carries a leading `-`. If the square is a perfect square of a rational the value is given in the
    rational form instead (for example vol 0).
  A Float64 engine compares `float(decimal)` within the absolute tolerance 1e-10 [G p.12]; an exact engine compares on the fraction / exact square. Plain YAML integers (counts, indices, closes) are exact.
- **Derivations.** Every record that carries a number also carries (itself or in an enclosing record) a `derivation:` string showing the arithmetic step by step. `verify_oracle.py` re-derives every number independently and
  checks that each number sits under a record with a derivation.
- **Missing** is `null` plus a reason code from [G p.7] (`pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown`), never 0. A stale bar has the implicit reason `no_trade`.
- Key order inside mappings is not significant. List order is significant where stated (`closes`, `flags`, `sessions.dates` are in session order; `eligible` ranking rows and leg lists are in position order).

## 2. Common blocks

- `calendar`: `holidays_excluded_2023`, `holidays_excluded_2024` (the 20 NYSE full-day closures; the verifier regenerates them from rules).
- `sessions`: `{first_index_j, last_index_j, dates}`; `dates[k]` is the NYSE session with index `j = first_index_j + k`. Index `j = 0` is 2023-01-30, `j = 252` is 2024-01-31, `j = 272` is 2024-02-29.
- `formations`: list of `{id, formation_close, anchor_session, first_session, last_session, session_count: 252, return_observation_slots: 252, anchor_index_j, first_index_j, last_index_j}`.
  F1: close of 2024-01-31 (window 2023-01-31..2024-01-31, anchor 2023-01-30, holding month 2024-02). F2: close of 2024-02-29 (window 2023-03-01..2024-02-29, anchor 2023-02-28, holding month 2024-03).
  The return slot of session `s` is the return from the close of the previous session to the close of `s`; slot `j` needs the closes of `j-1` and `j`.
- **Bar input** (`securities[]` and `variants[]` items): `id`, `description`, `first_index_j`, `closes` (list, one entry per session from `first_index_j`; integer split-adjusted close, `null` if missing),
  `flags` (string, one character per entry of `closes`: `.` genuine, `S` stale = carried previous close, NOT a valid observation, `M` missing = null close), `missing_reasons` (map session date -> reason code, one per `M`),
  `dividends_per_share_split_adjusted` (map ex-date session -> amount, may be empty), `terminal_events` (list of `{effective_date, effective_j, status: unresolved|resolved, proceeds_per_share (null when unresolved), known_by_formation_close}`).
  Return slot `j` is valid iff `flags[j-1]` and `flags[j]` are both `.`; its value is `(closes[j] + dividend[j]) / closes[j-1] - 1`.
- `parameters`: `min_valid_observations: 240`, `window_sessions: 252`, `annualisation_factor: sqrt(252)`, and `max_gap_sessions` (or `max_gap_sessions_illustrative_values: [2, 5]`) with its status label.
- **Result block** (a security at one formation and one `max_gap_sessions`): `{max_gap_sessions, max_gap_sessions_status, status (eligible|excluded), reason_code (null when eligible), details (sorted codes),
  valid_observation_count, invalid_return_count, longest_gap_sessions, gap_runs: [{first_session, last_session, length}], derivation}`. Eligible adds `mean`, `sum_squared_deviations`, `variance_sample_n_minus_1`, `daily_sd`,
  `annualised_variance`, `vol`, `signal_negative_vol`. Excluded results carry NO vol field (missing is never zero). Detail codes: `BELOW_MIN_VALID_OBSERVATIONS`, `MAX_GAP_EXCEEDED`, `UNRESOLVED_TERMINAL_EVENT`.
- Mutation references are named wrong values (`wrong_vol`, `wrong_status_if_applied`, legs): a correct implementation must NOT produce them; the verifier asserts each differs from the correct output, except where a
  `mutation_not_distinguishable_on_this_series` note says the series cannot detect it.

## 3. Fixture index

| file | shows | conventions |
|---|---|---|
| `01_vol_definition` | 3 securities on the full F1 window, all bars genuine, periodic returns. S001 alternates `+1/10`, `-1/11` (126 each), S002 cycles `+1/5, -1/6, -1/5, +1/4` (63 each), S003 = S001 plus a dividend. Per security: mean, SSD, sample variance (n-1), daily sd, annualised variance, vol, signal `-vol`; `wrong_values_mutation_references` (population sd, sqrt 365, no annualisation, x252, zero-mean RMS, 251-return window, dividend dropped, dividend counted twice). `daily_total_return_definition_cases` DR1..DR5 (plain, dividend, split, vendor adjusted alone, adjusted + dividend rejected). | L01-L03, L07, L12 |
| `02_obs_boundary` | 8 securities on the F1 window: S001 exactly 240 valid (eligible), S002 239 (excluded `no_trade`, `BELOW_MIN_VALID_OBSERVATIONS`), S003..S006 interior gaps of 2, 3, 5, 6 sessions, S007 leading run of 3 (`pre_listing`), S008 trailing run of 3 (stale at the formation close). Expected result blocks at `max_gap_sessions` 2 and 5 (ILLUSTRATIVE). `parameter_absent_rejection` (`MAX_GAP_SESSIONS_NOT_SPECIFIED`), `informational_alternative_rules` (interior-only gaps, NOT proposed) | L03-L06, L09 |
| `03_zero_and_stale` | S001 constant close genuine (252 valid zero returns, vol 0, eligible) vs S002 identical closes all stale (0 valid, excluded); S003 10 genuine zero-return sessions (eligible, vol with zeros) vs S004 identical closes with those 10 sessions stale (241 valid, gap 11, excluded); S005 3 stale sessions (gap 4, flips between 2 and 5). Mutation references: stale counted as zero, genuine zeros dropped | L03-L07, L09 |
| `04_forward_leakage_trap` | One security (bars from j = -1 to 272), two variants identical to the formation close and different after it (calm 100/110, wild 300/150). `expected.F1`: calm = wild (identical signal, exact fraction). `expected.F2`: both legitimately differ. Mutations: window ending at t-1 (formation close excluded; equals the pure pattern value), window shifted onto the future (calm and wild differ) | L01, L07 |
| `05_ranking` | N = 100 names S001..S100 with vols given as exact inputs (rule in `inputs_construction`), 3 excluded names (S101..S103, vol null, never 0), full ranking rows with derivations, 4 tie groups (one straddles the long boundary, one the short boundary), legs (20 lowest vol long, 20 highest short), weights, availability cases (N = 100, N = 99), mutations (sign flipped, ids descending, short leg ranked separately, missing as zero) | L10, L11 |
| `06_terminal_event` | S001 control; S002 unresolved event 3 sessions before the close (excluded `terminated` at both gap values although count and, at 5, gap pass); S003 event on the formation session (1 invalid slot, excluded `terminated` alone); S004 event after F1 (eligible at F1, excluded at F2); `unspecified_probe` S005 (resolved event, NOT asserted) | L08, L09 |

## 4. Comparison rules for tests

Strings, integers, booleans and `null` exactly; numbers on the exact fraction / exact square (or 1e-10 absolute for Float64); lists of ids exactly in the stated order (ranking order) or as sets where stated. Every ranking
test must also pass when the input names are given in id-ascending, id-descending and a fixed shuffled order (permutation invariance; id-descending is adversarial for a stable sort on ties). The fixture-04 test must prove that
changing the closes after the formation close leaves the formation-date output identical. Never loosen a comparison, skip or delete a fixture to get green; a suspected fixture defect goes to `quant-fixture-author`
for re-derivation.

## 5. Not in scope of these fixtures

The WP8 price and liquidity screens, the next-open execution path and costs (WP3), value weights, the external comparator (OSAP/JKP), action on carried positions when a rebalance is unavailable, a missing return in the
holding month, resolved terminal events (fixture 06 S005 is an unasserted probe), derivation of the stale flag from vendor data. See `specs/wp10_conventions.md` "Unspecified".
