# WP7 hand-fixture schema (`schema_version: 1`; conventions `specs/wp7_conventions.md`, APPROVED v1, user sign-off 2026-10-04, D28-D30)

Purpose: a builder or tester can write a loader and a comparison harness for the files in this directory without guessing.
The join rules are in `specs/wp7_conventions.md` (sections `W01` to `W11`, proposed defaults `P1` to `P11`). This file defines the data layout only.
Source of truth: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` pages 6, 7, 11, 27, 35, plus decision-log rows D9, D10, D12, D13.

Files: `01` to `09` (`NN_name.yaml`, one topic each), `verify_oracle.py` (independent self-check: stdlib + PyYAML, imports no project code),
`MANIFEST.sha256` (SHA-256 of every file here except this one and the manifest, to detect accidental edits).
Fixtures are generated once and are never edited by hand to make a test pass. A fixture changes only through a documented re-derivation by `quant-fixture-author`
(a note in `docs/decision_log.md`). Run `python3 tests/fixtures/hand/wp7/verify_oracle.py` (exit code 0 = all agree) and, inside this directory, `sha256sum -c MANIFEST.sha256`.

## 1. Encoding rules

- UTF-8 YAML, safe subset: mappings, sequences, strings, booleans, `null`, numbers. No anchors, tags or timestamp scalars.
- **Dates and instants are quoted strings.** Dates `"YYYY-MM-DD"`. Instants are UTC `"YYYY-MM-DDTHH:MM:SSZ"` (always with seconds and the `Z`). Never let the loader build date objects.
- **Numbers**: `value` is a plain decimal literal (integers in all fixtures). Load it as an exact decimal (`Decimal(text)` or `Fraction(text)`). Equality is exact (no tolerance): selection logic returns the stored input value unchanged. The only computed numbers are the investment ratios of fixture 04, given as exact `value_fraction` plus a decimal.
- **Derivations.** Every expected record and every derived `available_at` carries a `derivation:` string that shows the arithmetic or the rule application step by step in words and dates (selection logic, not floating-point arithmetic). `verify_oracle.py` re-derives all of them mechanically.
- Missing data is `null` plus a reason code, never `0` ([G p.7]).
- Key order inside mappings is not significant. List order is not significant except where stated (the `decisions` list and `expected` lists are keyed by id, not by position).

## 2. Row (`statement_version`) fields

Each element of a `rows` list (and of `add` lists) is a flow mapping with these keys, all required:

| key | type | meaning |
|---|---|---|
| `row_id` | string | fixture-local handle, unique inside a dataset; not part of the table key |
| `entity` | string | fictional company id, `ENT_<letter>` |
| `concept` | string | `StockholdersEquity` or `Assets` |
| `period` | string | `"<type>:<period_end>"` e.g. `"FY:2023-12-31"` (P1) |
| `version` | int >= 1 | ordinal of the revision inside `(entity, period, concept)` |
| `value` | number | exact decimal |
| `units` | string | `"USD"` |
| `form` | string or `null` | `10-K`, `10-K/A`; `null` only with `form_missing_reason: "unknown"` (P10) |
| `accession` | string or `null` | fictional accession `NNNNNNNNNN-YY-NNNNNN`; `null` only with `accession_missing_reason: "unknown"` |
| `fiscal_period` | mapping | `{type: "FY", period_start, period_end}` |
| `vintage_status` | string | `original`, `amendment`, `restated_unknown_vintage` (P3). Verified = the first two |
| `event_time` | instant | 00:00:00Z of the calendar day after `period_end` (P2) |
| `published_at` | instant | filing day start in New York in UTC for a date-only row (P2); the acceptance instant for a timestamp row |
| `published_at_precision` | string | `date`, `instant` or `reconstructed` (P2) |
| `available_at` | instant | the only clock the join reads for eligibility |
| `ingested_at` | instant | provenance only; never read by the join |

Row-level schema rules checked at load (W01): unique key, version >= 1, vintage value, `available_at >= published_at`, `available_at >= event_time`, `period` agrees with `fiscal_period`.
`verify_oracle.py` applies them to every dataset.

## 3. Availability blocks

How `available_at` was obtained, checked by the verifier. Either `availability` (a list inside a case) or `availability_derivations` (top level) or `availability_cases` (fixtures 08 and 09). Entry fields:

| key | meaning |
|---|---|
| `row_id` | the row it describes |
| `method` | `filing_date_only` (D9), `acceptance_timestamp` (D12, with an explicit delay), or `reconstruction_lag_then_filing_date_rule` (fixture 01 case F) |
| `filing_date_local` | New York local filing date (filing-date-only rows) |
| `accepted_at_utc`, `operational_delay_hours`, `ready_utc` | timestamp rows. `operational_delay_hours` is an explicit INPUT. Its values 0 and 48 are ILLUSTRATIVE test inputs and not project defaults (H19 UNRESOLVED) |
| `decision_schedule` | `month_end_close (illustrative)` = the close of the last NYSE session of each calendar month. Illustrative, not the project schedule (WP8) |
| `expected_published_at`, `expected_available_at` | the oracle's instants |
| `derivation` | words and dates |

A `rows` entry always repeats the resulting `available_at` (the join input). A test of the availability functions uses the blocks; a test of the join uses the rows.

## 4. Decisions

`decisions`: list of `{id, time_utc, session, kind, note?, period_rule?, rule?, derived_period_rule?}`.

- `time_utc` is the decision instant `d`. `session` is the NYSE session date the instant lies in. `kind` is `close` (the instant is exactly the session close, 20:00Z in EDT, 21:00Z in EST, 17:00Z or 18:00Z on early closes) or `intraday` (strictly inside the session, used for one-second boundary probes).
- `period_rule` selects how step 3 is parameterised: `june_formation_offset_1` or `june_formation_offset_2` (W08; the oracle gives the derived rule in `derived_period_rule` for checking), `explicit` (the decision carries `rule`), or absent (the case or fixture `period_rule_default` applies).
- A rule is `{annual: true, calendar_year: Y, max_age_months: N or null}`.

## 5. Expected records

`expected` (and `expected_base`, `expected_P1_after_d`, `expected_SNAP_S1`...) are lists of flow mappings, one per `(decision, entity, concept[, panel])`:

| key | meaning |
|---|---|
| `decision` | decision id (also `dataset`, `snapshot_id`, `offset` where the fixture has several datasets, snapshots, or period offsets) |
| `entity`, `concept` | the query |
| `panel` | `pit` or `exploratory`; absent means `pit` |
| `step1_row_ids` | row ids with `available_at <= d` (and, in the PIT panel, a verified vintage). Compare as a set |
| `step2` | map `period -> version` of the most recent eligible version per period. Absent for `rejected` |
| `status` | `selected`, `missing` or `rejected` |
| selected: `period`, `version`, `value`, `row_id` | the step-3 result. `exclude_from_PIT_claim` (bool) on exploratory-panel records |
| missing: `reason_code`, `detail`, `value: null`, optional `route` | layer 1 (decision-time, PIT-pure). `reason_code` is always `unknown`; `detail` is one of `NO_VISIBLE_ROWS`, `UNVERIFIED_VINTAGE_ONLY`, `NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR`, `STALE_OVER_MAX_AGE` (W06, P6). `route: "exploratory_panel_only"` accompanies `UNVERIFIED_VINTAGE_ONLY` |
| `hindsight` | layer 2, `{reason_code, cause}`. NOT PIT, reporting only, excluded from the invariants (W06). Present on missing records of the PIT panel |
| rejected: `error_code`, `error_message_must_contain` | `AMBIGUOUS_VERSION_ORDER`, `VERSION_ORDER_INCONSISTENT` (W05). The message must contain the listed substrings (case-insensitive) |
| `forbidden_values` | values the result must NEVER equal (negative assertions, for example the revised value 80 in the PIT panel) |
| `derived_period_rule` | the rule the June formation produces for this decision |
| `derivation` | words and dates |

Comparison rules for tests: strings, booleans and `null` exactly; `value` exactly (decimal/fraction equality); `step1_row_ids` as a set; `step2` as a map; every decision of a case has at least one expected record.
Never loosen a comparison, skip or delete a fixture to get green; a suspected fixture defect goes to `quant-fixture-author` for re-derivation.

## 6. Fixture index

| file | shows | conventions |
|---|---|---|
| `01_worked_example` | [G p.6] worked example on real 2024 dates. Case A filing-date-only (D9); B timestamp with illustrative 0 h delay; C timestamp with illustrative 48 h delay; D revised-only dataset (80 must not reach the PIT panel, exploratory panel flagged `exclude_from_PIT_claim`); E mixed vintages; F six-month-lag reconstruction does not make it PIT | W02 to W08, P2 to P4, P6, P8 |
| `02_future_perturbation` | invariant 1: base, P1 (rows published after d changed or added), P2 (ingested_at only) | W10 |
| `03_append_later_version` | invariant 2: SNAP_S1 replay unchanged after appends; SNAP_S2 equal to S1 until the appended version is available; SNAP_S3 back-filled row differs (allowed); same id with different content rejected | W10, P11 |
| `04_latest_period_trap` | X delayed FY, Y normal, Z amended after d; offsets 1 and 2 (investment ratio); three named wrong strategies with their wrong outputs | W03, W08 |
| `05_off_calendar_fye` | Dec, Sep, Jan (two FYs) and Nov (stale) year ends; staleness predicate unit cases incl. month-end clamping; June rule cases incl. a New York local-date edge | W08, P7 |
| `06_delayed_filing` | FY2023 filed 2024-07-15: excluded at the June formation, no fallback to FY2022; filing-date and timestamp variants | W06, W08 |
| `07_same_day_versions` | same-publication-instant ties (reject), same `available_at` with different `published_at` (not an error), contradicting version ordinals, mixed precision on one local day, equal-value tie | W05, P5 |
| `08_weekend_holiday_filing` | 26 filing dates (Saturday 2024-03-09, 2024-07-04, 2024-11-28 and neighbours, early closes, DST week, year end) with exact UTC `available_at`; join boundary probes | W02 |
| `09_timestamp_delay_cases` | acceptance timestamps with delay 0 h / 48 h (illustrative): a delay that moves a filing past a decision, D12 strictness at equality | W02, P8 |

## 7. Calendar facts relied on (self-checked by `verify_oracle.py`)

NYSE 2024 closed days: Jan 1, Jan 15, Feb 19, Mar 29, May 27, Jun 19, Jul 4, Sep 2, Nov 28, Dec 25. Early closes (13:00 ET): Jul 3, Nov 29, Dec 24. Also used: 2025-01-01 closed; the 2023 holidays Jan 2, Jan 16, Feb 20, Apr 7, May 29, Jun 19, Jul 4, Sep 4, Nov 23, Dec 25 (no 2023 date used in the fixtures falls on one of them).
DST: 2023-03-12 to 2023-11-05 and 2024-03-10 to 2024-11-03 (EDT, UTC-4); otherwise EST, UTC-5. Regular close 20:00Z in EDT, 21:00Z in EST; early close 17:00Z in EDT, 18:00Z in EST.

## 8. Not in scope of these fixtures

Quarterly periods, mixed units, mergers and comparable fiscal durations, the same-period screen across concepts, prefix-versus-full equality of the whole factor pipeline ([G p.27]), the real decision schedule and the operational delay (H19). See `specs/wp7_conventions.md` W11.
