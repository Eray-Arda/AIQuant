# WP11 hand-fixture schema (`schema_version: 1`; conventions `specs/wp11_conventions.md` FROZEN stage 1, D97)

Purpose: hand fixtures for the equity accounting factors (value / profitability / investment) so a builder or
tester can write and check the WP11 panel, the June formation and the recipe modules without guessing.
All 18 entities are fictional (`760001`..`760018`, tickers `OPA1`..`ALKD`), all statement values are exact
synthetic integers, all prices synthetic. **No vendor data, no `src/` import, no project code.**

Source of truth: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, [G p.11] in full
(recipes, June formation, 18-month rule, free-data boundary) plus [G pp.6, 7, 9]; `specs/wp11_conventions.md`
(P11 register + S11 measured facts, FROZEN by D97) and `specs/factor_mapping_sheet.csv`; `docs/decision_log.md`
D29 (no fallback to FY y-2), D30 (WP7 P7 approved), D39/E1 (exploratory panel), D44 MINOR-1 (alias-to-kept-id)
and MINOR-2 (restated availability), D59 (bank/insurer exclusion), D66 (calibration spec), D79/D81 (v2),
D96 (oracle pattern), D97 (the frozen resolutions); `docs/exceptions.md` E1, E3; `specs/wp7_conventions.md`
W03/W08 + P6/P7; `specs/calibration_spec.yaml` (in this tree `FROZEN_v1`; U11-8 expects `FROZEN_v2` after the
D79/D81 merge — the loader must require the frozen status of the day).

**Conditionality.** The conventions are FROZEN (D97) and every expected value below cites its frozen rule.
The readings in §6 are the fixture author's operational readings where the freeze names a rule but not its
literal encoding; each is marked and escalated, never silently decided. The UNRESOLVED list is §7.

Files (SHA-256 of every file except the manifest itself is in `MANIFEST.sha256`):

| file | content |
|---|---|
| `SCHEMA.md` | this file, including the readings (§6) and the UNRESOLVED list (§7) |
| `00_inputs.yaml` | the input world: decisions, calendar and publication rule, frozen parameters with sources, entities, identifier map with the alias group, the one missing entry, the December-ME raw candidate, the statement-row summary |
| `statements.csv` | 203 statement rows, the fixture's small release-style schema (§2) |
| `bars.csv` | 35 price bars: one formation-date close per included security at both decision dates + ONE raw December market-equity candidate row |
| `01_op_proxy.yaml` | the OP proxy per decision (exact, sign-normalized), its exclusions (missing input, non-positive equity, selection details), the zero-substitution mutation, and the optional gross-profitability benchmark with its distinct label |
| `02_investment.yaml` | asset growth per decision: two eligible annual periods, durations (report-only), the transition exclusion, the low-growth-long direction check and the review-extreme ranking |
| `03_formation.yaml` | the June formation per decision per entity per concept, the exclusion cascade details, the hand-worked cases, and the published counts (per recipe, exclusions by reason, fraction excluded, publish counterfactual, both availability counts, staleness probes) |
| `04_value_refusal.yaml` | the Value = UNRESOLVED refusal under E3: the numerator-availability leg and the exact D97 refusal wording; no ratio anywhere |
| `05_panels_and_labels.yaml` | exploratory-panel flags, the LIMITED label and the two sealed [G p.11] strings, the D59 financial exclusions, the alias reconciliation |
| `build_fixture.py` | the deterministic generator (exact `Fraction` arithmetic). It is a SEPARATE implementation from the verifier; re-running it rewrites every generated file and the manifest |
| `verify_oracle.py` | the INDEPENDENT verifier (stdlib + PyYAML + fractions + decimal; imports no project code and nothing from the builder): `python3 verify_oracle.py` (well under a second, about 4,400 checks, exit code 0 = all agree) |
| `MANIFEST.sha256` | hashes of every file above |

Commands: `python3 build_fixture.py && python3 verify_oracle.py`; `sha256sum -c MANIFEST.sha256` (macOS:
`shasum -a 256 -c MANIFEST.sha256`). Fixtures are generated once and never edited by hand to make a test pass;
a suspected defect goes to `quant-fixture-author` for a documented re-derivation (a note in `docs/decision_log.md`).

## 1. Encoding rules

- UTF-8 YAML, safe subset. Dates are quoted strings `"YYYY-MM-DD"`; clock instants are quoted
  `"YYYY-MM-DDTHH:MM:SSZ"` (UTC). Never let a loader build date objects from these strings.
- **Numbers.** Every computed number is `{fraction, decimal, decimal_is_exact}`: `fraction` is the EXACT reduced
  fraction string (`"13/64"`, integers as `"2"`); load with `Fraction(text)` and **compare on it**. `decimal` is a
  display string, exact when `decimal_is_exact`, otherwise rounded to 15 significant digits (ROUND_HALF_EVEN).
  A Float64 engine compares within the absolute tolerance 1e-10 [G p.12] but every decision is on the exact path.
  Plain YAML integers (counts, durations, `simfin_id`) are exact integers. No YAML float exists anywhere (the
  oracle fails the build on one).
- **Derivations.** Every number mapping sits on a record (or under an ancestor record) carrying a
  `derivation:`-style string with the arithmetic step by step; the oracle asserts this for every number.
- **Missing** is `null` plus a reason code from the closed [G p.7] list (`pre_listing`, `no_trade`, `outage`,
  `late_publication`, `schema_error`, `terminated`, `unknown`) and, for the period selection, a WP7 P6 detail
  (`NO_VISIBLE_ROWS`, `STALE_OVER_MAX_AGE`, `NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR`; `UNVERIFIED_VINTAGE_ONLY`
  is vacuous for the exploratory panel). Missing is never 0, never carried, never interpolated. The one
  non-[G]-list code in these files is the E3 refusal reason `market_equity_unvalidated` (D97).
- List order is significant where stated (per-decision entity lists ascending by entity key; `review_extremes`
  and direction orders as documented at their `derivation`). Key order inside mappings is not significant.

## 2. The fixture's own small schema (modelled on the release columns the conventions name)

`statements.csv` columns: `simfin_id`, `source_family` (`income`/`balance` and the excluded
`income-banks`/`balance-banks`/`income-insurance`/`balance-insurance`), `concept` (fixture key), `concept_path`
(`simfin:income:Revenue`, `simfin:income:Cost of Revenue`, `simfin:income:Selling, General & Administrative`,
`simfin:income:Interest Expense, Net`, `simfin:balance:Total Equity`, `simfin:balance:Total Assets`),
`source_column`, `value` (signed integer USD; expenses NEGATIVE as the vendor stores them), `units`, `currency`,
`value_basis` (this world: `as_reported`; the release's `weighted_average` applies to statement shares, which
this world does not model), `fiscal_period_type` (`FY`), `fiscal_year` (the VENDOR label: the fiscal year named
by its start year, so Jan–Mar ends carry the previous year — the label that must NOT drive selection, D97/P11-7),
`period_start` + `period_start_basis` (`nominal_12_months_not_from_vendor` = `period_end` minus one nominal
year, as on 627,576/627,576 release rows; `vendor_reported` on exactly one row of this world, the TRANS
9-month transition stub — a labelled synthetic extension, see §6-R4), `period_end` (the issuer's ACTUAL fiscal
end; December is never forced), `version` (1), `vintage_status` (`restated_unknown_vintage` on every row,
E1/D39), `publish_date`, `published_at` (New York midnight of the date-only filing day, UTC, P2),
`publish_available_at` (D9: close of the first NYSE session strictly after the filing day), `restated_date`,
`restated_available_at` (D9 of the Restated Date), `available_at` (restated when the Restated Date is later than
the Publish Date, else publish — D44 MINOR-2), `availability_basis` (`restated_date`/`publish_date`).
This world: 185 rows `publish_date`, 18 rows `restated_date` (the RSTD entity).

`bars.csv` columns: `security_id`, `date`, `close` (2-dp string), `shares_outstanding` (raw vendor field, only
on the single December-ME candidate row), `row_purpose` (`formation_close` |
`december_market_equity_candidate_raw_only`). **No market equity is computed anywhere**: close × shares is never
multiplied (E3; [G p.8] "statement shares are weighted averages … never period-end shares").

## 3. The world map (entities and the case each one exercises)

| entity | simfin_id | case it pins |
|---|---|---|
| `OP01` | 760001 | clean OP proxy with interest EXPENSE years: D1 `(1000−600−150−50)/800 = 1/4`, D2 `(1200−700−200−100)/900 = 2/9` |
| `OP02` | 760002 | net-interest-INCOME years (vendor `+20`, `+10`): `−value` normalization ADDS: D1 `120/600 = 1/5`, D2 `120/620 = 6/31` |
| `NOSGA` | 760003 | SG&A vendor-blank at FY2023 → OP excluded (`unknown`/`vendor_blank`), never zero; the zero-substitution mutation (`180/400 = 9/20`) is recorded as NOT emitted; GP still computable (`200/600 = 1/3`) |
| `NEGE` | 760004 | Total Equity `−100` at FY2023 → excluded from the value numerator and from the OP denominator (`NON_POSITIVE_BOOK_EQUITY`); GP unaffected (`80/320 = 1/4`); positive again at FY2024 |
| `INVL` | 760005 | low asset growth (D1 `1/5`, D2 `1/10`), balance-only: OP/GP excluded `NO_VISIBLE_ROWS` |
| `INVH` | 760006 | high asset growth (D1 `3/4`, D2 `1/2`): the short side of the direction check |
| `JUNE` | 760007 | off-calendar June fiscal year-end kept at its actual end: D1 selects 2023-06-30 (`3/10`), D2 2024-06-30 (`3/14`) |
| `JAN` | 760008 | January fiscal year-end: `year(period_end)` not the vendor label; the period ending 2024-01-31 at D1 and 2025-01-31 at D2 are visible and NOT chosen (WP7 W08 rule 5); offset-2 period 2022-01-31 is 28.9 months old and allowed (offset 2 has NO age rule, D30) |
| `STALE` | 760009 | latest visible annual period 2022-11-30 < cutoff 2022-12-28 → `STALE_OVER_MAX_AGE` at D1 (and 2022-11-30 < 2023-12-30 at D2) |
| `BND0` | 760010 | 52/53-week FY ending exactly ON the D1 cutoff 2022-12-28: NOT stale → the exclusion detail is the year rule (`NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR`); at D2 the same period is stale |
| `BND1` | 760011 | identical minus one day: FY ending 2022-12-27 < cutoff → `STALE_OVER_MAX_AGE` at D1: the one-day boundary discriminator |
| `TRANS` | 760012 | fiscal-year change: two annual `period_end`s visible in calendar 2023 (2023-03-31 and the 9-month stub 2023-12-31); the latest (the stub) is what W08 selects for the offset-1 asset query, and asset growth is EXCLUDED with `NOT_COMPARABLE_FISCAL_DURATION` + `flagged_for_review` (D97/U11-7) at both decisions (the pair contains the transition entity-year as y−1 at D1 and as y−2 at D2 — see §6-R2) |
| `DLAY` | 760013 | delayed filing: FY2023 filed 2024-07-20 (publish availability 2024-07-22T20:00:00Z > D1) → excluded at D1 although FY2022 is visible and fresh; NO fallback to y−2 (D29); the not-emitted fallback value `180/450 = 2/5` is recorded; at D2 the FY2023 row is visible but there is still no FY2024 candidate |
| `RSTD` | 760014 | restated availability basis: FY2023 usable only from D9(2024-09-05) → invisible at D1 (the S11 "restated lag"), so D1 excludes it while the PUBLISH counterfactual would include it; at D2 FY2024 is selected with `availability_basis: restated_date`, `restated_unknown_vintage`, `exclude_from_PIT_claim: true` (the representative exploratory-panel row of `05`) |
| `BANK` | 760015 | family `balance-banks` + SimFin industry 104002 → excluded from every recipe (`financial_statement_meaning_bank`), keeps its price bars |
| `INSU` | 760016 | family `balance-insurance` + SimFin industry 104005 → `financial_statement_meaning_insurer`, keeps its price bars |
| `ALEX` / `ALKD` | 760017 / 760018 | ONE alias group whose statements sit ONLY on the EXCLUDED member: the map marks 760017 `alias_of_other_simfin_id` → 760018 (D44 MINOR-1); the kept id holds no row itself; its recipes are driven by 760017's rows (D1 OP `150/500 = 3/10`, D2 `180/540 = 1/3`), so the equity is counted once, on the kept id |

Decisions: `D1 = 2024-06-28` (y = 2024, formation year 2023, comparison year 2022, cutoff 2022-12-28);
`D2 = 2025-06-30` (y = 2025, years 2024/2023, cutoff 2023-12-30). Both at 20:00Z (EDT close of the last NYSE
session of June). The accounting panel = the 15 general-family companies after the D59 exclusion (the alias
member is not a company of its own). Financials: 2 per decision, counted separately.

Expected counts (published in `03_formation.yaml`; basis: the 15-company panel of this world):

| decision | any y−1 period available (general / all families) | value numerator leg | OP proxy | optional GP | investment | original-publish-late | restated-late |
|---|---|---|---|---|---|---|---|
| D1 (2024-06-28) | 10 / 12 | 8 | 5 | 7 | 9 | 1 (DLAY) | 2 (DLAY, RSTD) |
| D2 (2025-06-30) | 11 / 13 | 10 | 8 | 8 | 10 | 0 | 0 |

Publish-basis counterfactual (labelled sensitivity, never PIT evidence): D1 value 9 / OP 6 / GP 8 / investment 10
(RSTD added); D2 identical to the restated basis.

## 4. Where each plan-WP11 acceptance item is fixtured

| acceptance item (plan WP11; [G p.11]) | fixture |
|---|---|
| each recipe on hand fixtures | `01` (OP + GP), `02` (investment), `04` (value leg + refusal) — every number hand-computed from the CSV values |
| fiscal-year-end selection incl. off-calendar | `03` entities JUNE (June FYE), JAN (Jan FYE + vendor-label divergence + decision-year rule); `hand_worked_formation` |
| the 18-month staleness exclusion | `03` entities STALE (excluded), BND0/BND1 (the ±1-day cutoff pair), `staleness_probes` (cutoff, cutoff−1, cutoff+1) |
| delayed-filing exclusion, no fallback to y−2 (D29) | `03` entity DLAY at both decisions + the hand-worked D1 walk-through; the fallback value is explicitly not emitted |
| missing inputs excluded, never set to zero | `01` NOSGA (`vendor_blank`) with the zero-substitution mutation labelled NOT emitted; `00` `missing_entries`; 203 rows contain no zero where the vendor cell was blank |
| comparable fiscal durations for asset growth | `02` durations per pair (nominal spans, difference); the report-only rule (D97/U11-6) and the TRANS transition exclusion (D97/U11-7) |
| the "OP proxy" label enforced | `01` `label_rules` (`OP_PROXY_LABEL_REQUIRED`) + `label: OP proxy` on every OP record; GP labelled distinctly, `never_label: operating profitability` |
| D59 banks/insurers excluded and recorded | `03`/`05` BANK, INSU (`financial_statement_meaning_bank`/`_insurer`) with their price rows kept |
| E1 exploratory panel + the two [G p.11] results | `05` (flags, LIMITED label, the sealed pair of strings), `04` (the refusal) |
| Value = UNRESOLVED (E3) | `04`: numerator leg published, ratio refused with the D97 wording, `VALUE_UNRESOLVED_E3` on any emission |
| no winsorization / original values retained | no clip anywhere; `02` `review_extremes` lists |growth| for review only (D97/P11-12) |
| no double counting; alias to the kept id | `05` `identifier_reconciliation` + the ALKD recipes driven by 760017's statements |

## 5. Comparison rules for tests

Strings, integers and booleans exactly; dates as strings; numbers on the exact fraction (or 1e-10 absolute for a
Float64 engine). An excluded entity carries NO signal field. Never loosen a comparison, skip or delete a
fixture to get green; a suspected fixture defect goes to `quant-fixture-author` for re-derivation.
The oracle was validated against 16 deliberate mutations of a scratch copy (a signal value, a border period
end, a restated date, a bar close, a decimal display, the OP label, the label rule, a missing-as-zero row, a
count, an availability count, a cutoff, the alias included flag, the D29 filing date with consistent clocks,
the transition stub removal, a sign flip and the December candidate removal): every mutation is detected
(`DIFFER`, non-zero exit).

## 6. Readings (where the frozen spec names a rule but not its literal; all escalations are listed in §7)

- **R1 — the 18-month rule and the June decision.** With `year(period_end) = y − 1` at a June decision, an
  offset-1 candidate can never be stale (any period ending in y−1 is at most ~18.0 months old; measured 0
  exclusions in the release, S5.3). The rule is therefore fixtured through the WP7 W08 cascade: when no
  candidate ends in the required year and the latest visible annual period is older than the cutoff, the detail
  is `STALE_OVER_MAX_AGE` (STALE, BND1); at the boundary (BND0, exactly on the cutoff) it is NOT stale and the
  detail is `NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR`. `staleness_probes` pins the comparison itself.
- **R2 — the transition exclusion (D97/U11-7).** D97 names the exclusion and the review flag but not the code.
  The fixture carries `NOT_COMPARABLE_FISCAL_DURATION` (the only candidate code; `specs/wp11_conventions.md`
  S7(b)/P11-13) and marks this as an escalation. It applies to any asset-growth pair whose two periods include
  a transition entity-year (two annual period_ends visible in one calendar year) — at D1 the pair uses 2023 as
  y−1, at D2 as y−2; both are excluded and flagged. The would-be growth (`2/9` and `1/11`) is printed as a
  review-only reference and never emitted.
- **R3 — the report-only duration check (D97/U11-6).** The nominal spans and their difference are published per
  pair; no exclusion arises from the duration comparison itself (the release's `period_start` is nominal on
  every row). The fixture's one `vendor_reported` start (the TRANS stub) makes the difference visible.
- **R4 — `vendor_reported` period start.** A labelled synthetic extension: the release has nominal starts on
  627,576/627,576 rows, so a duration other than 12 months is otherwise invisible. One row (TRANS 2023-12-31,
  start 2023-04-01) carries it; without it the transition case could not be shown by duration.
- **R5 — `fraction_excluded` denominator.** D97/P11-14 requires the fraction excluded per recipe but does not
  state the denominator for the company-level accounting panel. The fixture states its basis explicitly at every
  use: `excluded / all general-family companies of this world after the D59 exclusion (15)`.
- **R6 — the value numerator leg (D97/U11-4).** Entities with a SELECTED period and `Total Equity > 0`; the
  count is published with the selected period and the equity value, and nothing else is computed. The refusal is
  at the ratio, per decision, not per entity.
- **R7 — the "restated-only" representative row.** `RSTD` FY2024 (restated 2025-02-20 later than published
  2025-02-10): the usable value is the RESTATED value, available at D9(2025-02-20); carried in the exploratory
  panel with both flags and the LIMITED label.
- **R8 — the December-ME candidate.** Exactly ONE raw candidate row (OPA1, 2023-12-29, the last session of
  December 2023) exercises the refusal path with the raw input PRESENT; at D2 no candidate row is fixtured and
  the refusal is unchanged (present or absent, E3 refuses the ratio).

## 7. UNRESOLVED (nothing here is decided by the fixture author)

1. **The transition exclusion code.** D97/U11-7 says "with a reason code" without the literal. This fixture uses
   `NOT_COMPARABLE_FISCAL_DURATION` (S7(b)/P11-13) — confirm or substitute; the file is then re-derived.
2. **Transition exclusion scope.** D97 excludes the transition entity-years "from asset growth". Whether the
   same entity-year rule should also stop the value/OP/GP period selection is not stated. The fixture avoids the
   question for the income recipes (TRANS carries no income or equity rows, so those exclusions are
   `NO_VISIBLE_ROWS`), but the value leg of a transition issuer with equity rows would need a rule.
3. **`fraction_excluded` denominator** for the accounting panel (R5) — the fixture states its basis; a different
   frozen convention changes the fractions.
4. **Same-period mismatch.** `PERIOD_MISMATCH_ACROSS_CONCEPTS` (frozen at P11-5) is NOT fixtured: this world
   gives every concept the same filing rhythm. A mismatch entity is a separate world-design task.
5. **`NON_USD_CURRENCY`** is unreachable (all rows USD, like the release) and not fixtured.
6. **`publish_date_before_period_end`** (the 139 row-scope missing entries of the release) is not fixtured; a
   schema_error case would need its own row construction.
7. **The 474 `restated_date_before_publish_date` rows** of the release are not modelled (this world has only
   `restated > publish` or no restatement).
8. **Multi-class unresolved ids** (S10.3) are not fixtured: the security-level universe is WP8 work and this
   world has no `multi_class_unresolved` entity.
9. **Operational delay (H19)** is not relevant here: every clock in this world is explicit and date-precision.
10. **U11-8 spec status.** This tree carries `FROZEN_v1`; the conventions require the loader to demand the
    status of the day (`FROZEN_v2` after the D79/D81 merge). The fixture cites the accounting parameters that
    v1 and v2 share (verified identical in the conventions file) and does not test the loader's status check.
11. **U11-9/U11-10** (WP6 filing review, earlier-release comparability) are outside a synthetic world; no filing
    or release document is modelled.

## 8. Not in scope of these fixtures

Portfolios (the 100-name / 20-per-leg minimums, weights, costs — WP8/WP9), the security-level universe and its
price screens, real-data statements or prices, value weights and the French 2x3 layout, quarterly fundamentals,
market equity of any kind, the WP6 filing sample, and any performance number ([G p.10] discipline: counts and
signals only).
