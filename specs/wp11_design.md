# WP11 design: value, profitability and investment — stages 2 and 3 (implementation plan)

Status: builder design, written before any stage-2 code, fixture or test. Stage 1 (this commit) is
`specs/wp11_conventions.md` + `specs/factor_mapping_sheet.csv`; **every policy value in them is PROPOSED and
requires the controller's freeze before stage 2 starts.** Nothing here overrides a frozen file.

Author: `quant-builder` (WP11 stage 1). Fixtures are written by `quant-fixture-author` from the conventions only
(independent oracle, [G p.34] pattern), never from this design's code.

**Source key.** [G] = *AI Quant Phase 0A to Phase 1 Implementation Guide* v1.0; `[G p.N]` = printed page = PDF
index. Pages read for this WP: 6, 7, 8, 9, 11. `D<n>`/`E<n>`/`H<n>`/`T<n>` as in `specs/wp11_conventions.md`.
Sibling specs reused without change: `specs/wp7_conventions.md` (W03/W04/W08, P1–P11), `specs/wp8_conventions.md`,
`specs/wp9_conventions.md` (M01–M12), `specs/runner_design.md` (report/detail conventions),
`specs/wp3_conventions.md` (execution path only, for the July–June holding convention).

---

## 1. Stages, scope and non-goals

**Stage 1 (this commit).** Conventions and mapping sheet: the [G p.11] concept table (economic concept, vendor
field, units, consolidation basis, fiscal period, publication rule, preferred-equity treatment, missing-value
policy), expenses positive before subtraction, the recipes verbatim, the June formation procedure, the
exploratory-panel rule (E1) and the Value = UNRESOLVED rule (E3), with the measured facts (WP11 conventions
S11) and the PROPOSED register (S12) awaiting freeze.

**Stage 2 (after the freeze).** Hand fixtures (`quant-fixture-author`), the exploratory-panel loader over a
release, the three recipe modules, the mapping-sheet validation test, and the full unit/integration/property
suite (§5–§7). No real-data run.

**Stage 3 (after stage 2 passes and the controller authorizes real data).** The real-data exploratory-panel run
over the published release: counts and exclusions only (no return, spread or performance number — the runner
phase-1 discipline, [G p.10]), `reports/wp11/accounting_panel.{json,md}` with the
**"fundamental-panel evidence LIMITED"** label, and the two sealed [G p.11] result strings handed to the
WP12/WP13 artifacts.

Non-goals: any change to `specs/calibration_spec.yaml`; any change to `pit/`, `equity/`, `engine/`, `storage/`;
quarterly fundamentals; value weights or the French 2x3 layout (E3); performance evaluation (WP12); a market-equity
validation (E3 closure is WP4/WP6 work).

## 2. Module map (stage 2)

| module | contents | reuses |
|---|---|---|
| `src/aiquant/factors/panel.py` (name PROPOSED) | `StatementPanel` loader: resolve the newest common release by exact snapshot ids and manifest (D35), verify the release manifest, read the statement-version table plus the missing table and the identifier map; map alias-held statements to the group's kept id (D44(2)); project to typed `PanelRow`s; no decision logic | `storage`/`registry` release resolution as in `runs/real.py`; `pit.parquet_io` |
| `src/aiquant/factors/selection.py` (name PROPOSED) | the June selection: wraps the frozen WP7 join (`pit.statement_versions`) with `PeriodRule(calendar_year=y−1, max_age_months=18)` and the offset-2 rule; same-period screen; exclusion records with WP7 P6 details; no new availability semantics | `pit.statement_versions`, `pit.periods` |
| `src/aiquant/factors/value.py` | book-equity leg (`Total Equity > 0`), the December-ME contract, and the E3 refusal | `factors/selection.py` |
| `src/aiquant/factors/profitability.py` | OP proxy `(Revenue − COGS − SG&A − interest) / positive book equity`; mandatory `"OP proxy"` label; optional GP `(Revenue − COGS)/Total Assets` as a separate value, never merged | ditto |
| `src/aiquant/factors/investment.py` | `Assets(y−1)/Assets(y−2) − 1`; duration and currency checks; extreme-ratio review list; no winsorization | ditto |
| `src/aiquant/factors/errors.py` (extend) | the new typed errors and reason codes of §4 | existing factors errors |
| `src/aiquant/runs/accounting_panel.py` (stage 3, name PROPOSED) | the real-data driver: panel counts and exclusions, atomic report write, `make wp11-panel` | `runs/report.py` conventions |

The plan's T52 reference to `pit/statement_versions.py` is satisfied by REUSING that module unchanged: the
single-concept selection with the year and the max-age is exactly WP7 W08, which was specified as the WP11
contract in advance (WP7 W08 final paragraph). Any needed change there is an escalation, not a silent edit.

## 3. Data contracts

- `PanelRow`: `entity` (str), `concept` (str), `period_end` (date), `period_start` (date, nominal basis
  recorded), `value` (Decimal from the parquet; converted to exact `Fraction` for selection like D53),
  `available_at`/`publish_available_at` (UTC), `vintage_status` (str), `exclude_from_PIT_claim` (bool, true for
  every row of this release), `source_row_id`, `source_family`, `units`, `currency`.
- `CompanyPeriodSelection`: `entity`, `period` (the selected `period_end`), per-concept values, per-concept
  selection records (W07 shape), status `selected|missing|rejected`, `detail`, `reason_code`.
- `RecipeResult`: `entity`, `recipe` (enum `value|op_proxy|gross_profitability_optional|investment`),
  `status` (`selected|excluded|unresolved`), `signal` (exact `Fraction | None`), `label` (str; for the OP proxy
  the only permitted value is `"OP proxy"`), `reason_code`, `detail_codes`, `period`, `exclude_from_PIT_claim`
  (always true), `limited_label` (always `"fundamental-panel evidence LIMITED"`).
- `PanelReport` (stage 3): counts per recipe per June decision (eligible, excluded by reason, fraction
  excluded), the four availability numbers (restated selection, publish counterfactual, original-publish-late,
  restated-late), the measured coverage tables, spec/release hashes, code commit. Aggregates only; no vendor
  value, no security-level payload in the committed report (the pattern of `reports/runner/`).
- The loader refuses any spec whose `metadata.status` is not the frozen status of the day (D81: `FROZEN_v2`
  after the D79/D81 merge) and any release whose content digest disagrees with its manifest (D35, WP7 P11).

## 4. Invariants and failure modes

Invariants (each becomes a test, §6):

1. **No future knowledge.** Every selection reads only rows with `available_at <= d`; a future-perturbation
   test (rows with `published_at` and `available_at` > d changed/added/removed) leaves all decisions through d
   bit-identical (WP7 W10 invariant 1 analog; [G p.6]).
2. **Exploratory labelling.** Every selected row carries `exclude_from_PIT_claim = true`; every result carries
   the LIMITED label; a serialization that would present a PIT claim or omit the label raises.
3. **Missing is never zero** (the S3.5 table); every exclusion carries a reason code from the [G p.7] vocabulary
   plus a detail code; the reason-code constant is drift-tested against the release vocabulary.
4. **Sign normalization** is the frozen convention; the report counts rows where the normalization changed
   direction relative to the vendor sign.
5. **Same-period screen** across the concepts of a recipe; mismatch excludes, never mixes periods.
6. **No fallback** to fiscal year y−2 when the y−1 period is unavailable (D29); the 18-month rule applies to the
   offset-1 period only and its boundary is the WP7 P7 rule.
7. **Value refusal.** With E3 open, a real-data value ratio is never emitted (status UNRESOLVED, reason
   `market_equity_unvalidated`); synthetic fixtures may exercise the ratio path only under an explicit
   `synthetic=True`-style flag that real-data entry points reject (the WP8/WP3 pattern, D75(4)).
8. **No double count.** One statement entity contributes at most once per recipe; alias-held statements are
   mapped to the kept id exactly once; a company whose statements cannot be mapped uniquely is excluded and
   counted (S10).
9. **No winsorization** and original values retained; the extreme-ratio review list is report-only.
10. **Determinism.** Pure functions; no randomness (if a diagnostic ever uses resampling it takes an explicit
    seed); fixed iteration order; run-twice-identical output hashes (the `tests/repro` pattern).

Planned typed failures (names PROPOSED; each raised, never returned as a missing value, and each listed in the
run report): `PERIOD_MISMATCH_ACROSS_CONCEPTS`, `NON_POSITIVE_BOOK_EQUITY` (an exclusion, not an error),
`NOT_COMPARABLE_FISCAL_DURATION` (exclusion), `NON_USD_CURRENCY` (exclusion; unreachable on this release),
`OP_PROXY_LABEL_REQUIRED`, `VALUE_UNRESOLVED_E3` (refusal), `ALIAS_STATEMENTS_WITHOUT_KEPT_ID`,
`RELEASE_MANIFEST_MISMATCH`, `SPEC_STATUS_NOT_FROZEN`. WP7 join rejections (`AMBIGUOUS_VERSION_ORDER`,
`VERSION_ORDER_INCONSISTENT`) propagate unchanged (fail visibly).

## 5. Fixtures (by `quant-fixture-author`, `tests/fixtures/hand/wp11/`, from the conventions only)

| file (planned) | covers |
|---|---|
| `01_recipes/` | one worked example per recipe with exact fractions: value book-equity leg; OP proxy with the four income lines and positive book equity; investment with two periods; optional GP; the sign normalization (vendor-negative lines) |
| `02_fye_selection/` | calendar vs off-calendar fiscal ends; the vendor `fiscal_year` label vs `year(period_end)` divergence; a period ending in the decision year is not chosen (WP7 W08 rule 5) |
| `03_staleness/` | the 18-month boundary: period_end exactly on the cutoff passes, one day older fails; the offset-2 period has no age rule |
| `04_delayed_filing/` | a company whose required period is unavailable at the June decision is excluded; no fallback to y−2 (D29); the missing detail |
| `05_missing_inputs/` | every required input absent at least once; exclusion with the reason/detail; a mutation value showing what zero-substitution would wrongly produce |
| `06_durations_and_currency/` | two periods with equal nominal durations (eligible) and deliberately unequal nominal spans (excluded); a non-USD period (excluded); the period_start nominal-basis disclosure |
| `07_op_proxy_label/` | a result emitted without the `"OP proxy"` label raises; GP is never labelled with the OP label |
| `08_value_refusal/` | a real-data value request refuses (E3) with the accounting leg reported; a synthetic ratio path is reachable only with the synthetic flag |
| `09_same_period_screen/` | a company whose concepts resolve to different periods is excluded with `PERIOD_MISMATCH_ACROSS_CONCEPTS` |
| `10_financials_and_alias/` | a bank/insurer is excluded from the recipes and kept in price-only counts (D59); an alias-held statement is mapped to the kept id exactly once |
| `MANIFEST.sha256` + `verify_oracle.py` | the D46 oracle pattern (manifest-locked, excluded from ruff, run by `make oracles`) |

## 6. Acceptance tests: the plan's WP11 list and where each lives

Cross-cutting layers follow plan section 6 (unit ≥95% branch coverage on `factors/`, property-based, leakage,
regression, reproducibility).

| plan WP11 test / requirement | test location |
|---|---|
| Each recipe on hand fixtures ([G p.11] table; T51) | `tests/integration/test_wp11_fixtures.py` (manifest guard first, then file 01 exact fractions) |
| Fiscal-year-end selection, calendar vs off-calendar (T52) | fixture 02; `tests/unit/factors/test_wp11_formation.py` |
| The 18-month staleness exclusion (T52; H16) | fixture 03; same unit file (boundary: equal passes, older fails) |
| Delayed-filing exclusion, no fallback to y−2 (T52; D29) | fixture 04; same unit file |
| Missing inputs excluded, never zero (T50/T51) | fixture 05; `tests/unit/factors/test_wp11_missing.py` + the reason-code drift test |
| Comparable fiscal durations for asset growth (T53) | fixture 06; `tests/unit/factors/test_wp11_investment.py` (incl. the nominal-basis limitation) |
| The "OP proxy" label is enforced unless definitions match (T51) | fixture 07; `tests/unit/factors/test_wp11_profitability.py` (serialization refuses without the label) |
| Value is UNRESOLVED; the wrapper refuses a real-data value number (T53/T54; E3) | fixture 08; `tests/unit/factors/test_wp11_value.py` |
| Same-period and availability screen across concepts ([G p.11]; WP7 W08) | fixture 09; `tests/unit/factors/test_wp11_selection.py` |
| Banks/insurers excluded from the recipes, recorded (D59) | fixture 10; `tests/unit/factors/test_wp11_financials.py` |
| No double counting; company accounting reconciled to security identities (T53; D44(2)) | fixture 10; same unit file + `tests/unit/factors/test_wp11_panel.py` |
| Mapping sheet completeness: the 14 columns, one row per (factor, concept, vendor field), every concept path resolvable against the release contract, the unresolved ME row, proposed fields marked | `tests/unit/factors/test_mapping_sheet.py` |
| No winsorization; original values retained | property test in `tests/unit/factors/test_wp11_invariants.py` |
| Permutation invariance of ranks under the frozen tie-break (plan section 6) | `tests/property/` (hypothesis, derandomized) |
| Prefix-vs-full equality over the whole factor pipeline ([G p.27]; WP7 W10) | `tests/integration/test_wp11_prefix_invariance.py` |
| Future perturbation of the statement release leaves decisions through d unchanged | same integration file, driven by fixture 04 |
| Determinism: run twice, identical report hashes | `tests/repro/` (existing pattern) |
| Two free-data results: "price-factor validation completed" / "fundamental-panel evidence limited" (T54) | `tests/integration/test_wp11_gate_a.py` (asserts both exact strings and the LIMITED label in the stage-3 records) |
| Real-data run: counts/exclusions only, no performance number | `tests/unit/runs/test_wp11_panel.py` + the stage-3 report review (the runner phase-1 discipline) |

The mapping-sheet review against filings ([G p.11] "Each mapping is reviewed against filings (WP6 sample)") is
recorded per row in the CSV `evidence` column; U11-9 states what the current bounded sample can and cannot
support. If the controller extends the sample, the evidence column is updated with accessions and a new freeze.

## 7. Stage-3 report and the free-data wording

`reports/wp11/accounting_panel.md` (and the canonical `.json`) follows `reports/runner/counts_and_distributions`
conventions: header with spec/release/code hashes, a Limitations section whose FIRST line is
**"fundamental-panel evidence LIMITED (E1): every statement row is `restated_unknown_vintage` and
`exclude_from_PIT_claim`; results are not a point-in-time fundamental-factor reconstruction."**, then the
per-decision tables (S11.4/S11.5 of the conventions), the per-concept coverage and missing counts, the exclusion
attribution, and the two availability numbers. No vendor value appears ([G p.11] free-data boundary; licence).

The WP13 Gate A record (T54, `gates/`) carries the two [G p.11] results as separate, sealed lines —
`price-factor validation completed` (price factors, WP9/WP10) and `fundamental-panel evidence limited`
(accounting factors, WP11) — plus the E1/E3 exceptions on the first-page summary ([G p.34], E1 "results labelled
'fundamental-panel evidence LIMITED'").

## 8. Open dependencies before stage 2 can start

1. The controller's freeze of the PROPOSED register (WP11 conventions S12) and the escalations (S13), above all
   U11-1 (consolidation), U11-2 (interest-expense sign), U11-3/U11-4 (panel size and the counterfactual),
   U11-6 (durations/merger flags) and U11-9 (filings review scope).
2. The D79/D81 calibration_spec v2 merge (`FROZEN_v2`), U11-8.
3. Whether the WP4/WP8/runner reports are regenerated on release `v1-f9b3a9622d064ce3` (U11-10) before the
   stage-3 run, so the report-to-report numbers are comparable.
