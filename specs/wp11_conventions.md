# WP11 stage-1 conventions: value, profitability and investment (mapping and June formation)

Status: **PROPOSED (stage 1)** — written before any factor code, fixture or test exists. Every policy value
proposed here is marked **"PROPOSED — controller freeze required"**. Nothing in this file is decided policy:
fixed items cite [G] or an existing frozen decision; proposals wait for the controller. Companion artifacts:
`specs/factor_mapping_sheet.csv` (the machine-readable sheet, [G p.11] "Create a mapping sheet containing the
economic concept, vendor field, units, consolidation basis, fiscal period, publication rule, preferred-equity
treatment and missing-value policy") and `specs/wp11_design.md` (the stage-2/3 implementation plan).

Author: `quant-builder` (WP11 stage 1). Fixtures, factor code and tests are NOT part of this stage.

**Source key.** [G] = *AI Quant Phase 0A to Phase 1 Implementation Guide* (v1.0, 4 Oct 2026); `[G p.N]` is the
printed page number, which equals the PDF page index. Pages read in full for this file: 6, 7, 8, 9, 11. Other
pages are cited only through the decision log or the sibling specs that quote them. `D<n>` = row `n` of
`docs/decision_log.md`; `E<n>` = `docs/exceptions.md`; `U-L<n>`/`P-L<n>` = `specs/wp10_conventions.md`;
`M<n>` = `specs/wp9_conventions.md`; `W<n>`/`P-W<n>` = `specs/wp8_conventions.md`; `P<n>`/`W<n>` (WP7) =
`specs/wp7_conventions.md`; `H<n>`/`T<n>` = `docs/traceability.md`.

**Data basis measured for this file** (read-only queries; aggregates only, no vendor value published):
`data/normalized/simfin_statement_version/v1-f9b3a9622d064ce3/simfin_statement_version.parquet`, release id
`simfin_statement_version@v1-f9b3a9622d064ce3`, file sha256
`88305062f3671689267a69930f882b39092b42eff230595c29bb85ec06706686`, 627,576 rows, published
`2026-10-10T21:09:44Z` (release.json). Also read: `simfin_statement_missing`, `simfin_identifier_map`,
`simfin_equity_bar`, `simfin_company` of the same release, and `reports/wp4/acquisition_audit.md` (the worktree
copy; the release's coverage report is the same audit regenerated on 2026-10-10, `reports/wp4/acquisition_audit.json`
sha256 `f9b3a9622d064ce33fac60c773151c39a7a168b39b66d1e277d1ae2c4cd75583` — the two editions agree on every audit
fact cited here; S11.6 cites the regenerated edition's count). The WP4/WP8 reports and the runner report were
generated on an earlier statement release (`simfin_statement_version@v1-0f3c3c9de525a3f6`, statement sha256
`b55246e9...`); the current release adds `publish_available_at`/`availability_basis` (D44 MINOR-2). All numbers
in section S11 are my own measurements on the current release unless attributed to the audit.

**calibration_spec.** The frozen parameters cited below (`dates.accounting_*`, `signals.value_signal`,
`signals.profitability_signal`, `signals.investment_signal`, `signals.accounting_*`, `labels.fundamental_data_status`,
`missing_data.missing_required_accounting_input`) are identical in v1 (`specs/calibration_spec.yaml` in this tree)
and v2 (`FROZEN_v2`, D79/D81; v2 adds only the D79 price-discontinuity ratio 10 and the D81 readings — verified by
reading the v2 tree of the D79 builder). The WP11 loader must require the frozen status of the day: `FROZEN_v2`
after D79/D81 merge (D81), and must refuse any other status. **U11-8** records the merge dependency.

---

## S1. Scope and non-goals

In scope (plan WP11, [G p.11]): the concept-to-vendor-field mapping with units, consolidation, fiscal period,
publication rule, preferred-equity treatment and missing-value policy; the three recipes as [G p.11] states them;
the June annual formation procedure; the exploratory-panel (E1) rules; the Value = UNRESOLVED rule (E3); the
no-double-count reconciliation; and the measured facts that justify each proposal.

Out of scope for stage 1: factor code, fixtures, tests, the runner report, scores or performance of any kind.
Also out of scope: quarterly fundamentals, French's 2x3 size/value layout, value weights, and any market-equity
validation (E3 closure is a WP6/WP4 matter).

## S2. Definitions

- `d` = a June decision instant: the close of the last NYSE session of June (M01 month-end convention,
  `dates.decision_date`; [G p.11] "At the June decision"). Measured decisions used below: 2024-06-28, 2025-06-30,
  2026-06-30, all 20:00Z (EDT). `y` = the calendar year of `d` in New York; the required formation year is `y − 1`.
- A company's *formation period* = the latest eligible annual fiscal period ending in `y − 1` (WP7 W08 offset 1).
  Its *comparison period* = the latest annual period ending in `y − 2` (offset 2, investment only).
- *Eligible* = the WP7 W08 selection on the exploratory panel: step 1 `available_at <= d`; step 2 latest version
  per `(entity, period, concept)`; step 3 latest `period_end` among `type = FY` periods ending in the required
  calendar year (there are no non-FY rows in the release; measured `fiscal_period_type = FY` on 627,576/627,576).
- *Accounting panel* = the companies selected by the recipes under these conventions. It is a **company-level**
  panel; the portfolio-level universe is the WP8 security-level universe (S9).

## S3. The concept table [G p.11] requires per mapping

### S3.1 Vendor fields, units, consolidation

| concept (recipe) | vendor field: `concept` path / `source_column` | family | units | consolidation |
|---|---|---|---|---|
| common book equity (all recipes) | `simfin:balance:Total Equity` / `Total Equity` | `balance` | USD | **PROPOSED — controller freeze required**: treat the vendor annual statement as consolidated; the export has no consolidation field and no evidence was found in `specs/wp4_design.md` or the audit |
| December market equity (value) | **UNRESOLVED** (E3). Raw inputs only: `simfin_equity_bar` `Close` and `Shares Outstanding` | — | USD | n/a |
| revenue (OP proxy, optional GP) | `simfin:income:Revenue` / `Revenue` | `income` | USD | as above |
| cost of revenue (OP proxy, optional GP) | `simfin:income:Cost of Revenue` / `Cost of Revenue` | `income` | USD | as above |
| SG&A (OP proxy) | `simfin:income:Selling, General & Administrative` / `Selling, General & Administrative` | `income` | USD | as above |
| interest expense (OP proxy) | `simfin:income:Interest Expense, Net` / `Interest Expense, Net` | `income` | USD | as above |
| total assets (investment, optional GP) | `simfin:balance:Total Assets` / `Total Assets` | `balance` | USD | as above |

Units evidence: `units = USD` on 556,717 rows and `shares` on the 70,859 `Shares (Basic)`/`Shares (Diluted)` rows;
`currency = USD` on all 627,576 rows; the WP4 audit found only USD in every statement table
(`currencies_found`). Statement shares are weighted averages (`value_basis = weighted_average`), never to be used
as period-end shares for market equity ([G p.8]; E3).

### S3.2 Fiscal period semantics

- Annual only. The vendor period label is `FY` (income family) or `Q4` (balance family) for the same annual period
  (audit "Fiscal period labels per table"); the release normalises both to `fiscal_period_type = FY`, and the WP7
  W08 rule reads `period_end` only. Fixed by [G p.5] (no quarterly fundamentals in Phase 0A) and the release contract.
- `period_end` is the vendor Report Date: the issuer's actual fiscal end. Off-calendar fiscal years keep their
  actual end; December is never forced ([G p.11] "For an off-calendar fiscal year, use its actual fiscal end
  rather than forcing December").
- `period_start` exists on every row but its basis is `nominal_12_months_not_from_vendor` on 627,576/627,576 rows:
  it is `period_end` minus one nominal year, NOT a vendor-provided start date. **U11-6** escalates what the
  comparable-duration check can then mean (S7).
- Vendor `fiscal_year` is the vendor's label, which differs from `year(period_end)` on 41,646/627,576 rows (6.6%):
  off-calendar issuers whose period ends in Jan–Mar of the following calendar year. The formation year is decided
  by `year(period_end)`, because [G p.11] says "ending in the previous calendar year". This is a reading to freeze
  with the conventions (the vendor label is never used for the year test).

### S3.3 Publication rule

Four clocks exist on every row (WP7 W01; [G p.6]). The release values (measured):

- `published_at` = New York midnight of the vendor Publish Date (`published_at_precision = date` on 627,576/627,576
  rows; WP7 P2).
- `publish_available_at` = the D9 availability of the Publish Date: the close of the first NYSE session strictly
  after the filing day (D9, D50).
- `restated_available_at` = the D9 availability of the vendor Restated Date.
- `available_at` = `restated_available_at` when the vendor Restated Date is later than the Publish Date, else
  `publish_available_at` (D44 MINOR-2, `availability_basis` = `restated_date` on 596,756 rows and `publish_date`
  on 30,820 rows). The WP7 join reads ONLY `available_at` for eligibility (WP7 W03); `publish_available_at` is a
  counterfactual, never an input.

**PROPOSED — controller freeze required**: the exploratory-panel selection uses `available_at <= d` exactly as
the WP7 join defines it (the restated availability), because the value in hand was published at the Restated Date
and cannot be used earlier (D44(2)). The publish-basis counterfactual is reported only as a labelled sensitivity
(S11), never as PIT evidence; exposing it does not create a second selection path.

### S3.4 Preferred-equity treatment (measured situation and proposed rule)

Measured on the release:

- The general `balance` family (the family the recipes run on) has 22 source columns and **no `Preferred Equity`
  concept at all** (0 rows). Its equity-related columns are `Total Equity`, `Share Capital & Additional Paid-In
  Capital`, `Treasury Stock` (negative on 5,458 of 5,538 rows; a contra account) and `Retained Earnings`;
  `Total Equity = SC + RE + TS` holds exactly on only 3,285 of 16,074 joined rows (20.4%), so other components
  (OCI, minority interests and possibly preferred capital) are inside `Total Equity` and are not separable here.
- `Preferred Equity` exists only in the D59-excluded families: `balance-banks` 193 rows on 72 of 307 ids (23.5%)
  and `balance-insurance` 57 rows on 20 of 77 ids (26.0%); 226 of the 250 rows are positive, 24 are exactly zero;
  against the same-period `Total Equity`, 246 of 250 rows are ~0 and 4 rows exceed 10% (max ratio 4 — small or
  near-zero equity denominators). General-family ids and bank/insurance ids are disjoint (0 overlap), so the
  excluded families cannot leak preferred capital into the recipes.
- A general-family company that has both common and preferred stock cannot be identified from the export: the
  balance columns carry no preferred line, and `simfin_company` has no type field. WP8 excludes preferred
  *securities* from the universe ([G p.9]; `excluded_type_codes` contains `security_type_preferred`), but a
  preferred issue of a company whose common is in the universe is not visible at the statement level.

**PROPOSED — controller freeze required**: common book equity = the general-family `Total Equity`, used as-is,
with the treatment and disclosure "the vendor's general balance sheet has no Preferred Equity line; preferred
capital, if present, is not separable and is not deducted". Alternatives, for the controller: (a) exclude any
company that ever reports a bank/insurance-family `Preferred Equity` row — measured impossible, the families are
disjoint; (b) approximate a deduction from `Total Equity − SC − RE − TS` — rejected here, the residual is an
unidentified mix (only 20.4% exact); (c) obtain a preferred field (a new data purchase, out of scope). A future
extension of the recipes to the bank/insurance families must freeze the deduction rule first (the field exists
there and is nonzero on 4 rows).

### S3.5 Missing-value policy

- `value` is never null in the release (0 nulls in 627,576 rows). Missingness is structural: a blank vendor cell
  has no release row and appears in `simfin_statement_missing` (115,568 entries: 115,429 cell-scope
  `reason = unknown`, `detail = vendor_blank`; 139 row-scope `reason = schema_error`,
  `detail = publish_date_before_period_end`). General-family missing entries for the required concepts: Cost of
  Revenue 3,732; Interest Expense, Net 2,129; Revenue 1,812; SG&A 937.
- **PROPOSED — controller freeze required**: a recipe whose required input is absent (no row; or only a
  `simfin_statement_missing` entry) EXCLUDES the company for that recipe ([G p.11] "Exclude missing required
  inputs"; `signals.accounting_missing_input_action` = `exclude_never_substitute_zero`; `missing_data.missing_is_zero`
  = false). The exclusion carries the reason code of the missing entry (`unknown` with detail `vendor_blank`, or
  `schema_error` with detail `publish_date_before_period_end`); no zero is ever substituted; the missing count is
  published per concept per June decision. No interpolation, no cross-period carry.
- The WP7 hierarchy of decision-time details (WP7 P6: `NO_VISIBLE_ROWS`, `NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR`,
  `STALE_OVER_MAX_AGE`; `UNVERIFIED_VINTAGE_ONLY` is vacuous for the exploratory panel) applies to the period
  selection; the missing-entry reason applies after a period is selected.

### S3.6 Expense sign normalization ([G p.11] "Normalize expenses to positive amounts before subtraction")

Measured vendor convention (`reports/wp4/acquisition_audit.md` "Sign convention" + re-measurement): the vendor
stores expenses negative on the general income statement — Cost of Revenue negative on 99.82% of rows, SG&A
99.41%, Operating Expenses 99.30%, Interest Expense, Net 77.19% (22.81% positive: net interest income); identities
confirm the convention: `Gross Profit = Revenue + Cost of Revenue` exactly on 12,859 of 13,011 rows (98.8%) and
`Operating Income = Gross Profit + Operating Expenses` on 12,805 of 13,036 (98.2%).

**PROPOSED — controller freeze required**: `normalized_expense = −value` for Cost of Revenue, SG&A and Interest
Expense, Net (the vendor's signed convention flipped to expense-positive). The recipe then subtracts the
normalized values as [G p.11] writes it: `Revenue − normalized(COGS) − normalized(SG&A) − normalized(interest)`.
Consequences measured and disclosed: the 0.18%/0.59% of COGS/SG&A rows with a positive vendor value become a
negative normalized expense (an income, added by the subtraction), and the 22.81% net-interest-income rows are
added rather than subtracted. Alternative for the controller: `normalized_expense = abs(value)` for the two pure
expense lines (forces an expense sign on the anomalous rows) while keeping `−value` for the net interest line;
both alternatives are listed in the mapping sheet's `sign_normalization` column. Whatever is frozen, the report
publishes the share of rows where the normalization changed direction, per concept.

## S4. The recipes, verbatim from [G p.11]

[G p.11] table, quoted exactly:

| Diagnostic | Exact project recipe | Formation rule and limitation |
|---|---|---|
| Value | Positive common book equity / December market equity | June formation using the latest eligible annual fiscal period ending in year y-1; hold July-June. |
| Profitability | (Revenue - COGS - SG&A - interest expense) / positive book equity | Same fiscal period and availability screen. Label OP proxy unless all source definitions match. |
| Investment | Assets_y-1 / Assets_y-2 - 1 | Two eligible annual periods; long low growth, short high growth. |
| Gross profitability, optional | (Revenue - COGS) / total assets | Separate benchmark; never label it the same signal as operating profitability. |

Operational readings (all **PROPOSED — controller freeze required** except where a frozen decision already fixes
the item):

1. **Value** — common book equity = general-family `Total Equity` (S3.4); numerator requires `Total Equity > 0`
   (measured 6.59–9.85% of general-family company-years by `period_end` year have non-positive equity — 8.94%
   2020, 6.59% 2021, 8.42% 2022, 9.71% 2023, 9.85% 2024, 7.61% 2025 — so the filter is binding);
   denominator = December market equity, **UNRESOLVED** under E3 (S6). Because the denominator is unresolved,
   the stage-2 wrapper must REFUSE to emit a real-data value number ([G p.11] free-data boundary; plan WP11
   "value is UNRESOLVED / LIMITED, not approximated"); the accounting leg (`Total Equity > 0`, measured count)
   is published, the ratio is not.
2. **Profitability (OP proxy)** — the four income concepts and the balance `Total Equity` must resolve to the
   SAME fiscal period and all be available by `d` (WP7 W08 final paragraph; S5.5), and
   `Total Equity > 0` ([G p.11] "positive book equity"). The label is **"OP proxy"** and nothing else unless all
   source definitions match ([G p.11]). The mapping uses vendor aggregate lines, and no definition-match record
   against the source documentation (French's five-factor reference, [G p.11]) exists; until the controller
   signs one, the label is mandatory: **PROPOSED — controller freeze required**: every serialized
   cross-sectional result carries `label = "OP proxy"`; a serialization without it raises
   (`OP_PROXY_LABEL_REQUIRED`). A later "matched" path requires a controller-signed definition-match record,
   not a code option.
3. **Investment** — `Assets(y−1) / Assets(y−2) − 1`; both periods must be eligible (each selected by WP7 W08 with
   the offset-specific age rule: offset 1 with the 18-month staleness, offset 2 with none — approved WP7 P7/D30);
   low growth is the long leg (frozen sign `investment_sign = long_low_growth_short_high_growth`; [G p.11]
   "long low growth, short high growth"). Ranking, legs, tie-break and minimum counts are WP8/WP9 conventions
   (D32, D33, D54): top/bottom 20% of the per-factor eligible count, `floor(0.2 N)`, min 100 names / 20 per leg.
4. **Optional gross profitability** — `(Revenue − COGS) / Total Assets`, same-period screen, kept as a SEPARATE
   benchmark; it is never labelled or presented as the operating-profitability signal ([G p.11]); where the OP
   proxy is shown, GP is shown separately or not at all (never merged, never averaged).
5. **Sign convention per recipe** — value/profitability: high is long (calibration spec `value_sign = high_minus_low`,
   `profitability_sign = robust_minus_weak`); investment: low growth long. The WP9 portfolio encodings
   (`ECONOMIC_FACTOR_SPREAD`, `FUNDED_RESEARCH_PORTFOLIO`, M08/D52) are reused unchanged.
6. **No winsorization** — [G p.11]: "Do not winsorize a suspicious ratio until its underlying records have been
   checked. If winsorization is part of a diagnostic, preregister it and retain the original value."
   **PROPOSED — controller freeze required**: stage 2 applies no winsorization, no outlier exclusion and no
   clipping; the exploratory report lists the largest |growth| ratios for review (S7).

## S5. The June annual formation procedure [G p.11]

### S5.1 Steps

At the June decision `d` of year `y`, for one company `E` and one concept `K` (the WP7 join reused unchanged,
WP7 W03/W08):

1. Keep rows with `available_at <= d` (exploratory panel: all rows, S5.2).
2. Inside each `(E, K, period)`, keep the latest version — on this release `version = 1` on every row, so the
   step is the identity here; the tie/inconsistency checks of WP7 P5 still run and still reject.
3. Candidates = annual periods (`type = FY`) with `year(period_end) = y − 1`. If several exist (a transition
   period), take the latest `period_end` (WP7 W08 rule 1; **U11-7**).
4. If no candidate is visible: missing, no fallback to `y − 2` (D29; [G p.11] "A delayed filing can cause
   exclusion even when its fiscal year would ordinarily qualify"). The detail vocabulary is WP7 P6.
5. If the candidate is stale under the 18-month rule (S5.3): missing, detail `STALE_OVER_MAX_AGE`, no fallback.
6. Otherwise the period is selected, with the concept value from that period (S3.5 for absence).

### S5.2 Vintage availability and the exploratory panel (E1, D1, D39, WP7 W04)

Measured: every statement row of the release is `vintage_status = restated_unknown_vintage`
(627,576/627,576; `vendor_vintage_evidence`: `restated_after_publish` 596,756, `never_restated_per_vendor` 30,346,
`restated_date_before_publish_date` 474). There is no verified original vintage; the entitlement audit confirmed
the as-reported datasets need at least a BASIC subscription (E1).

**PROPOSED — controller freeze required**: every selected row carries `exclude_from_PIT_claim = true`; the panel
is the *exploratory accounting panel* of WP7 W04 and never certifies a PIT fundamental factor; every WP11 result,
report and gate record carries the label **"fundamental-panel evidence LIMITED"** (`labels.fundamental_data_status`
= LIMITED; calibration `accounting_evidence_label`; E1/D39). The sealed [G p.11] free-data result pair is emitted
by the gate/runner as: **"price-factor validation completed"** and **"fundamental-panel evidence limited"**
([G p.11], lowercase "limited" in the body; the frozen spec label is uppercase LIMITED — the stage-2 report uses
both strings exactly where they appear, never one in place of the other). A PIT claim from the exploratory panel
is refused at serialization.

### S5.3 Maximum staleness

[G p.11]: "Set a maximum age of 18 months as a project staleness rule." The comparison is frozen by WP7 P7: stale
iff `period_end <` (the New York local date of `d` minus 18 calendar months, day clamped to the month end);
age exactly 18 months is allowed. **Measured**: under the exact rule the 18-month test excluded **0** companies at
the three June decisions — a period ending in `y − 1` is at most ~18.0 months old at a June `y` decision
(2024-01-01 to 2025-06-30 = 17.97 months), so the rule cannot bind for the offset-1 period of a June decision on
calendar data. It remains implemented and tested because [G p.11] requires it and future/off-calendar data could
reach the boundary; the report publishes the count (0).

### S5.4 Delayed filing

Measured, companies with a `y − 1` period in the release whose **original publish** availability is after `d`:
9 at 2025-06-30 (`y = 2025`) and 0 at 2026-06-30 (`y = 2026`). These are the delayed-filing exclusions in the PIT
sense; under the exploratory panel the larger effect is the restated-availability lag (S11: 2,938 and 108
companies). Both counts are published; neither is substituted (D29).

### S5.5 Same fiscal period and availability screen across concepts

[G p.11]: "Same fiscal period and availability screen." **PROPOSED — controller freeze required**: the W08
selection of S5.1 is called once per concept of a recipe; the recipe's concepts must resolve to the same
`period_end`; if they do not, the company is EXCLUDED for that recipe with a new code
`PERIOD_MISMATCH_ACROSS_CONCEPTS` (all per-concept selections listed). The screen is non-binding on this release:
at the June 2025 and June 2026 decisions the same-period count equals the each-concept-own-latest count exactly
(107 = 107 and 250 = 250, S11). A company may be eligible for one recipe and not another (different concept sets);
each recipe's eligible count is published separately ([G p.9] "Publish both the eligible count and the fraction
excluded each month"; D59 U10).

### S5.6 Off-calendar fiscal years

The candidate set uses the actual `period_end` (S3.2), so a June year-end or a March year-end is treated by its
own end date; the staleness and availability rules are evaluated against that date. The vendor's
`End of financial year (month)` field in `simfin_company` is a CURRENT company attribute (not point-in-time) and
is used only as report context, never as a selection input (D65 "current-value limitations" pattern).

### S5.7 Holding period

Formation at the June decision (close), held July–June ([G p.11]; `dates.accounting_holding_months` =
`july_to_june`; H17). Execution, weighting, costs and terminal-event treatment are the WP9/WP3 conventions
(M01–M09, D49, D55, D68) and are out of scope here. The accounting factors reuse the WP9 month grid; the
formation is one June decision per year, not a monthly rebalance.

## S6. December market equity and the Value = UNRESOLVED rule (E3)

- [G p.11]: "Join December market equity for value only if the security mapping is supported at both dates. Use
  formation-date market equity for portfolio weights where appropriate; the value ratio's denominator and the
  weighting denominator are not necessarily the same date. Reconcile company-level accounting against
  security-level market equity so multiple share classes do not double-count equity."
- Frozen state: historical market equity is UNRESOLVED (`calibration_spec.unresolved.historical_market_equity`;
  E3). The vendor daily `Shares Outstanding` is split-adjusted, has no as-of date, is null on 7.05% of price rows
  (E3; the release's coverage report: 7.01%) and shows 1,710 factor-of-two jumps; statement shares are weighted
  averages ([G p.8]; WP4 audit item 3). WP8
  keeps equal weights only and labels size/value-weight comparisons incomplete (`portfolios.value_weights`).
- **PROPOSED — controller freeze required**: the stage-2 value module and its wrapper implement the refusal
  contract: no real-data value *number* is ever emitted; the module returns status `UNRESOLVED` with reason code
  `market_equity_unvalidated` (E3) plus its accounting leg (`Total Equity > 0` and its period), and a real-data
  emitter that would serialize a value ratio raises. The equal-weight WP8/WP9 portfolio machinery is the only
  real-data path; value enters no real-data portfolio. Unblocking requires E3 closure (SEC verification of the
  audit names' shares plus a reliable shares series), a new decision, and a new freeze.
- If ME were validated later, the December date is the last NYSE session of December `y − 1` (M01/D59 convention;
  **PROPOSED — controller freeze required**), the December ME must be available/supported at the June decision
  date AND at the December date ([G p.11] "supported at both dates"), and the security mapping (WP4 identifier
  map) must be the same identity at both dates. Measured raw availability (not a validation): the 2024-12-31
  session carries 4,850 bars and 4,684 non-null `Shares Outstanding`; 279 of the 301 general-family June-2025
  book-equity companies have a December 2024 shares value (276 in the included identifier map). These raw inputs
  are published as counts only and are not ME.

## S7. Asset growth details ([G p.11] last paragraph of the formation procedure)

- **Two eligible annual periods**: `Assets(y−1)` and `Assets(y−2)` selected as in S5; both must be available by
  the June decision (WP7 W08: the same `d` for both offsets).
- **Comparable fiscal durations**: **PROPOSED — controller freeze required** (escalation U11-6): the release's
  `period_start` is nominal (S3.2), so a duration check on `period_start`/`period_end` is structurally vacuous
  here (measured: all 348/329/336 all-family investment pairs at the three June decisions have exactly equal
  nominal durations; general-only 342/325/335). Proposal: (a) stage 2 computes both nominal durations and the
  difference and publishes them;
  (b) a pair whose nominal durations differ is EXCLUDED with `NOT_COMPARABLE_FISCAL_DURATION` (no numeric
  tolerance invented — equality of the nominal spans is the only statement the release supports); (c) the release
  limitation is disclosed ("true vendor period starts are not in the release; the check can only fail through
  off-calendar/transition shapes, of which the release has 4 entity-years with more than one annual `period_end`");
  (d) if a vendor period start becomes available, the check must be re-derived and re-frozen.
- **Stable currency units**: statements are USD everywhere (S3.1; `universe.statement_currency = USD`;
  [G p.5] rejects mixed units until a conversion is applied — none exists, and WP4's units check rejects a
  non-USD row at load). **PROPOSED — controller freeze required**: a non-USD period is excluded
  (`NON_USD_CURRENCY`) rather than converted; unreachable on this release.
- **Mergers, reorganizations, denominator changes**: [G p.11] "Flag mergers, reorganizations and denominator
  changes for review." The export carries NO merger/reorganization marker (a field search found none; the
  statement families only distinguish operating/bank/insurance). **PROPOSED — controller freeze required**: no
  numeric flag threshold is invented by this file; stage 2 publishes the ranking of the largest |growth| ratios
  with their periods, flags for review every pair whose two periods are not the same nominal duration or whose
  ratio is extreme in the panel, and any exclusion/clip threshold becomes a controller decision recorded as a
  preregistered diagnostic ([G p.11] "Do not winsorize a suspicious ratio until its underlying records have been
  checked"; "If winsorization is part of a diagnostic, preregister it and retain the original value").
- **Sign**: low growth is long (`investment_sign`; [G p.11]).

## S8. Missing values: summary of the rule set

| situation | action | code / detail | source |
|---|---|---|---|
| required concept row absent (vendor cell blank) | exclude the company for that recipe | `unknown` + `vendor_blank` | [G p.7], [G p.11]; `missing_data.missing_is_zero = false` |
| row rejected at build (`Publish Date` before period end) | not a statement_version row; exclude | `schema_error` + `publish_date_before_period_end` | audit; [G p.7] |
| no annual period ending in `y − 1` visible at `d` | exclude; no fallback to `y − 2` | `unknown` + `NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR` | D29; WP7 P6 |
| period stale (> 18 months) | exclude | `unknown` + `STALE_OVER_MAX_AGE` | [G p.11]; WP7 P7 |
| concepts resolve to different periods | exclude for that recipe | `PERIOD_MISMATCH_ACROSS_CONCEPTS` (**PROPOSED**) | [G p.11]; U11 |
| book equity ≤ 0 | exclude | `NON_POSITIVE_BOOK_EQUITY` (**PROPOSED**) | [G p.11] "positive" |
| market equity (value) | refuse to emit; status UNRESOLVED | `market_equity_unvalidated` (**PROPOSED**) | E3; plan WP11 |
| non-USD period | exclude | `NON_USD_CURRENCY` (**PROPOSED**) | [G p.5]; spec |

Missing is never zero, never carried forward, never interpolated, never substituted; every exclusion is counted
and attributed ([G p.7]; [G p.9] "Publish both the eligible count and the fraction excluded each month").

## S9. Banks and insurers (D59) and the security-level universe (WP8)

- [G p.9]: "Financial firms may remain in price-only diagnostics; exclude banks/insurers from the initial
  general-industrial accounting recipes because statement meanings differ. Record the exclusions rather than
  silently mixing definitions." D59 froze the identification (SimFin statement family OR SimFin industry ids
  Banks 104002 / Insurance 104004, 104005, 104006, 104013).
- **PROPOSED — controller freeze required (recipe-level restatement of D59)**: the WP11 recipes read ONLY the
  general `balance`/`income` families; a company that appears in any bank/insurance family is excluded from the
  accounting recipes with `financial_statement_meaning_bank` / `_insurer` and counted; it remains in the
  price-only diagnostics and in the WP8 `N` (the D59 reading, unchanged). Measured: the general and
  bank/insurance family id sets are disjoint (0 overlap), so no company contributes statements to both; the
  exclusion is binding but small: it removes 6/4/2 companies from the value leg and 6/4/1 from the investment
  panel at the 2024/2025/2026 June decisions (all-family counts in S11.4), and the OP/GP counts are unchanged.
- The security-level universe is the WP8 D54/W03 universe: US ordinary common, unambiguous identifier, usable
  quote on the decision session, then the price/coverage/median screens. The accounting panel (company level)
  intersects it at the security level. Measured (general families only): 286 of the 301 June-2025 book-equity
  companies map to an INCLUDED identifier-map security; 15 map to an excluded one (type/alias/overlap/share-class
  reasons), 0 are absent (S11).

## S10. The no-double-count rule ([G p.11] / [G p.5])

[G p.11]: "Reconcile company-level accounting against security-level market equity so multiple share classes do
not double-count equity." [G p.5]: "Company IDs identify issuers, not necessarily individual share classes; when
that distinction cannot be resolved, exclude the ambiguous security with a reason code."

**PROPOSED — controller freeze required**: before the panel join, statements are reconciled to security identities
as follows; each action is logged and counted:

1. Each statement `simfin_id` maps to at most one identifier-map security (measured: 0 of 6,593 ids map to more
   than one security; the multi-class ambiguity was resolved at WP8's identifier stage, not here).
2. Alias groups (D44(2)): statements held by an alias-excluded id are attributed to the group's kept id (the id
   holding the statements and share counts). Measured: 22 alias groups (2 ids each); 13 groups hold statements
   only on the kept member; 8 groups hold statements only on the EXCLUDED member — these must be mapped to the
   kept id or the company would be dropped from the panel and its equity counted nowhere; 1 further group has
   both members excluded (one `alias_of_other_simfin_id`, one `shared_isin`) and its statements are unused and
   counted as excluded; 0 groups hold statements on both members (so no equity is counted twice today — the rule
   exists to keep it that way).
3. A company whose identifier is `multi_class_unresolved` (46 ids; 21 of them have statement rows) is excluded
   from the universe by WP8; its statements seed no panel entry and are counted as excluded. No share-class
   aggregation is invented.
4. The December-ME join (if E3 ever closes) must use the SAME security identity at the December date and the
   June date ([G p.11] "supported at both dates") and the same identity that carries the statements; a mismatch
   is an error, not a fallback.

## S11. MEASURED FACTS (release `simfin_statement_version@v1-f9b3a9622d064ce3`; methods stated)

Method for the coverage tables: entities (distinct `simfin_id`) with a row for the concept, divided by entities
with any row of the same family whose `period_end` falls in that calendar year; "concept exists" means the release
has a (non-null) value row; a blank vendor cell is in `simfin_statement_missing`. Method for the June counts:
WP7 W08 selection per S5 on the release; `d` = close of the last NYSE session of June (20:00Z); company counts
are distinct `simfin_id`s; the value column is the book-equity leg only (E3 blocks the ratio).

### S11.1 Coverage of the required concepts by `period_end` year (general families)

| period_end year | balance entities | Total Assets | Total Equity | income entities | Revenue | Cost of Revenue | SG&A | Interest Exp., Net |
|---|---|---|---|---|---|---|---|---|
| 2020 | 2,897 | 2,897 (100%) | 2,897 (100%) | 2,895 | 2,568 (88.7%) | 2,180 (75.3%) | 2,726 (94.2%) | 2,515 (86.9%) |
| 2021 | 3,642 | 3,642 (100%) | 3,642 (100%) | 3,640 | 3,232 (88.8%) | 2,814 (77.3%) | 3,433 (94.3%) | 3,170 (87.1%) |
| 2022 | 3,600 | 3,600 (100%) | 3,600 (100%) | 3,601 | 3,165 (87.9%) | 2,765 (76.8%) | 3,380 (93.9%) | 3,126 (86.8%) |
| 2023 | 3,274 | 3,274 (100%) | 3,274 (100%) | 3,270 | 2,924 (89.4%) | 2,542 (77.7%) | 3,093 (94.6%) | 2,869 (87.7%) |
| 2024 | 2,943 | 2,943 (100%) | 2,943 (100%) | 2,943 | 2,663 (90.5%) | 2,342 (79.6%) | 2,793 (94.9%) | 2,589 (88.0%) |
| 2025 | 447 | 447 (100%) | 447 (100%) | 447 | 432 (96.6%) | 421 (94.2%) | 434 (97.1%) | 398 (89.0%) |

Total Equity and Total Assets are present on every entity that has any general-balance row (no blank cell in
these columns; the WP4 audit lists no blanks for them). The op-proxy inputs are the binding ones: Cost of Revenue
is the sparsest (75–79% in 2020–2024), so the OP-proxy panel is bounded by the intersection of five concepts
(S11.4). `Operating Expenses` (not used by the recipe) exists on 99.6–100% of income entities — the recipe's
four-line form is deliberately not replaced by it.

### S11.2 Null rates and missingness

- `value`: 0 nulls in 627,576 rows. `published_at_precision = date` on all rows.
- `simfin_statement_missing`: 115,568 entries — 115,429 `unknown`/`vendor_blank` cells, 139
  `schema_error`/`publish_date_before_period_end` rows. General family: 109,130; required concepts' vendor blanks:
  Cost of Revenue 3,732, Interest Expense, Net 2,129, Revenue 1,812, SG&A 937 (Total Equity/Total Assets: none).
- Duplicates: 0 groups on `(simfin_id, concept, period_end)` and 0 on `(simfin_id, concept, period)`;
  `version = 1` on all rows. 4 entity-years have more than one annual `period_end` (transition periods; WP7 U2,
  U11-7).

### S11.3 Preferred equity (S3.4)

General `balance`: 22 columns, no `Preferred Equity` concept (0 rows). Banks: 193 rows / 72 of 307 ids (23.5%);
insurance: 57 rows / 20 of 77 ids (26.0%); 226 positive, 24 zero; ratio to same-period Total Equity ~0 on 246 of
250 rows, > 10% on 4 (max 4). General-family ids and bank/insurance ids: disjoint.

### S11.4 June y−1 panel at the last two June decisions (and June 2024 for context)

Companies (distinct `simfin_id`) qualifying under the proposed rules, **general families only (the D59
bank/insurer exclusion applied)**; "restated" = the D44 panel rule (`available_at <= d`), "publish" = the
labelled counterfactual (`publish_available_at <= d`, NOT PIT evidence):

| decision | companies with any y−1 period avail. | value: book equity > 0 | OP proxy | optional GP | investment (both years) |
|---|---|---|---|---|---|
| 2024-06-28 (y−1 = 2023) | 551 | 325 | 91 | 128 | 342 |
| 2025-06-30 (y−1 = 2024) | 540 | 301 | 107 | 139 | 325 |
| 2026-06-30 (y−1 = 2025) | 410 | 315 | 250 | 323 | 335 |
| 2024-06-28, publish counterfactual | 3,266 | 2,948 | 1,976 | 2,526 | 3,067 |
| 2025-06-30, publish counterfactual | 2,935 | 2,649 | 1,820 | 2,330 | 2,827 |
| 2026-06-30, publish counterfactual | 447 | 413 | 331 | 421 | 440 |

Financial companies are 11 (2024), 16 (2025) and 3 (2026) of the available set, and the D59 exclusion removes
only value/investment companies (OP and GP are unchanged): all-family counts are 331/91/128/348 (2024),
305/107/139/329 (2025) and 317/250/323/336 (2026). Under the frozen D44 availability rule the exploratory panel
is SMALL at a June decision because most FY `y − 1` rows became available at the vendor's Restated Date, which
is ~1 year (balance) to ~2 years (income) after the Publish Date (audit item 4: balance lag p50 364 days, income
721 days). The publish-basis rows show what a PIT dataset with original vintages would look like; they are a
sensitivity only. The compounding of the availability screen across concepts is visible at June 2025: 301
companies with a 2024 `Total Equity` row available and positive; 158 of those with any of the four income
concepts available; 107 with all four (before the same-period screen, which removes none). The 18-month
staleness rule excluded 0; `Total Equity` blank: none.

### S11.5 Availability and vintage effect at the June decisions

- Rows: `restated_date > publish_date` 596,756 (95.09%); equal 30,346 (4.84%); `restated < publish` 474 (0.08%);
  `availability_basis` restated 596,756 / publish 30,820.
- Companies with a `y−1` period whose ORIGINAL publish availability is after `d` (true delayed filings):
  9 (June 2025), 0 (June 2026). Companies whose restated availability is after `d`: 2,938 (June 2025),
  108 (June 2026). No fallback is applied (D29).

### S11.6 Signs (S3.6) and identities

Cost of Revenue negative 99.82%; SG&A 99.41%; Interest Expense, Net 77.19% (positive 22.81%);
`Gross Profit = Revenue + Cost of Revenue` exact 98.8% (12,859/13,011); `Operating Income = Gross Profit +
Operating Expenses` exact 98.2% (12,805/13,036); `Total Liabilities & Equity = Total Liabilities + Total Equity`
exact 16,603/16,793 (190 violations, 1.13%; WP4 audit, release edition: 196 of 16,860 on its row set).

### S11.7 Identifier reconciliation (S10) and the December ME raw inputs (E3)

- June-2025 book-equity companies 301 (general families; all-family 305): 286 in the included identifier map,
  15 excluded, 0 absent (all-family: 290/15/0).
- Alias groups 22: statements only on the kept id 13 groups; only on the excluded id 8; both 0; one further group
  with both ids excluded (statements unused). Multi-class-unresolved ids with statements: 21 of 46.
- 2024-12-31 session: 4,850 bars, 4,684 with non-null `Shares Outstanding`; 279 of the 301 general-family panel
  companies have a December 2024 shares value (276 included; all-family 283 of 305). Raw inputs only — E3 stays
  open; no ME number is produced.

### S11.8 What could not be measured / must be checked later

- Consolidation basis: no field, no evidence anywhere in WP4/WP6/WP7 artifacts (U11-1).
- True vendor period starts: not in the release; the comparable-duration check is vacuous here (U11-6).
- Merger/reorganization markers: absent (S7); only a filing review can flag them.
- A verified ME: blocked by E3; the raw shares series has no as-of date (U11-5).
- The WP6 sample's support for each mapping row is recorded in the CSV `evidence` column (U11-9): the live sample
  covers ONE issuer's equity and assets values and the acceptance-time availability rule; it cannot support the
  preferred-equity, SG&A, interest or market-equity rows.
- The 2026-06-30 decision is a data-availability artifact of the release window (very few FY-2025 rows exist at
  all); the 2024/2025 decisions are the representative ones.

## S12. PROPOSED register (each item needs the controller's freeze before stage-2 code/fixtures)

| ID | Proposed | Basis | Alternatives considered |
|---|---|---|---|
| P11-1 | Value = UNRESOLVED under E3; the wrapper refuses to emit a real-data value ratio (status + `market_equity_unvalidated`) | plan WP11; [G p.11]; E3 | none (approximation forbidden by [G]) |
| P11-2 | Common book equity = general-family `Total Equity`, used as-is, with the treatment + disclosure in S3.4 | [G p.11] "positive common book equity"; measurement | deduct a preferred field (not present in the family); exclude companies with preferred (not identifiable) |
| P11-3 | `normalized_expense = −value` for COGS, SG&A, Interest Expense, Net | [G p.11] "Normalize expenses to positive amounts"; measured vendor sign | `abs()` for COGS/SG&A with `−value` for net interest |
| P11-4 | The OP-proxy label is mandatory on every emission; a serialization without it raises | [G p.11] "Label OP proxy unless all source definitions match" | a definition-match path (needs a signed definition record) |
| P11-5 | Same-period screen across recipe concepts; mismatch excludes with `PERIOD_MISMATCH_ACROSS_CONCEPTS` | [G p.11] "Same fiscal period and availability screen" | per-concept latest periods (economically inconsistent) |
| P11-6 | 18-month staleness exactly as WP7 P7 (offset 1 only); measured 0 exclusions; published | [G p.11]; WP7 P7 (D30) | none |
| P11-7 | The June selection reads `year(period_end)`, not the vendor `fiscal_year` label | [G p.11] "ending in year y-1"; measured 6.6% label divergence | vendor label (would move off-calendar issuers a year) |
| P11-8 | Exploratory-panel flags and labels exactly as E1/D39; the two [G p.11] result strings | E1; D39; [G p.11] | none |
| P11-9 | December ME date = last NYSE session of December y−1, supported at both dates (if E3 closes) | [G p.11]; M01 | mid-December/average December (no basis) |
| P11-10 | Alias statements map to the kept id before the join (D44(2)); actions counted | D44(2); measured 8 groups | dropping them (loses equity); using both (double count) |
| P11-11 | Recipes use the general families only; bank/insurance companies excluded and counted (D59 restated at recipe level) | [G p.9]; D59 | French-style industry variants (out of scope) |
| P11-12 | No winsorization, clipping or outlier exclusion; extremes published for review; any future threshold must be preregistered | [G p.11] | report-only listing of extremes |
| P11-13 | Comparable durations: nominal spans must be equal, else `NOT_COMPARABLE_FISCAL_DURATION` (escalation U11-6); USD-only (`NON_USD_CURRENCY`) | [G p.11] "verify comparable fiscal durations and stable currency units" | no duration rule (vacuous here); vendor period starts (not in the release) |
| P11-14 | Publish per recipe per June decision: entities with a `y−1` period available, per-recipe eligible count, exclusions by reason, fraction excluded, the two availability counts (restated / publish counterfactual) | [G p.9]; [G p.11]; D59 U10 | — |

## S13. Spec ambiguities and escalations (options; nothing chosen silently)

- **U11-1 Consolidation basis (S3.1)** — [G p.11] requires the field; the export has none. Options:
  (a) PROPOSED: record "consolidated (vendor standard), unverified" and disclose; (b) verify a bounded set on the
  WP6 sample against 10-K consolidated statements; (c) require per-filing evidence (a new data source).
- **U11-2 Interest-expense semantics (S3.6)** — "Interest Expense, Net" is a NET line (22.81% positive = net
  interest income). Options: PROPOSED `−value` (direction preserved); `abs()` (forces an expense).
  The OP proxy's label already caps the claim; the controller should freeze the convention.
- **U11-3 Panel size under E1 (S11.4)** — at the representative 2025-06-30 decision the restated availability
  rule reduces the general-family panel from 2,649 to 301 (value leg) and from 1,820 to 107 (OP proxy; investment
  2,827 → 325). Is this the intended scope of "fundamental-panel evidence LIMITED", and should the report
  present the publish counterfactual side by side as a labelled sensitivity? (Default proposal: yes, labelled,
  never merged.)
- **U11-4 The value ratio's accounting leg** — the plan says value is UNRESOLVED; PROPOSED the module still
  computes and publishes `Total Equity > 0` counts and the balance-side selection diagnostics, and refuses only
  the ratio. If the controller prefers a total refusal (no value module at all), stage 2 skips it.
- **U11-5 December ME raw inputs (S6/S11.7)** — E3 closure is external; the module must not "almost" compute ME.
  Confirm the refusal contract's wording (`UNRESOLVED / LIMITED`).
- **U11-6 Comparable durations and merger flags (S7)** — options in the text; the only fully honest position on
  this release is "the check is structurally vacuous; disclose and re-derive when a vendor period start exists",
  plus the report-only extremes. The controller may accept that or order a bounded filing review (WP6).
- **U11-7 Transition periods (S5.1 step 3)** — 4 entity-years have two annual `period_end`s in one year; WP7 U2
  takes the latest. WP11 confirmation requested; alternatives: exclude the company-year, or use the longer period
  (both need a new freeze).
- **U11-8 calibration_spec v2** — this branch carries v1; D79/D81 (v2, `FROZEN_v2`, price-discontinuity ratio 10)
  is the expected merge. Stage 2 must require the status of the merged spec (`FROZEN_v2`), and this file's cited
  parameters were verified identical in both. If the merge changes any accounting parameter, re-freeze the
  conventions.
- **U11-9 WP6 sample support (S11.8)** — [G p.11] "Review filings for each mapping". The current live sample
  supports: the availability rule (acceptance → D9 availability, hand-checked in the WP6 follow-up), one issuer's
  equity (`us-gaap:StockholdersEquity`) and one issuer's assets with a real restatement. It does NOT support the
  preferred-equity, revenue/COGS/SG&A/interest, consolidation or ME rows. Options: (a) PROPOSED: record
  "not supported by the current sample" per row and leave the bounded sample as is; (b) extend the SEC sample
  (new bounded fetches, per-mapping) — a controller call.
- **U11-10 Release-version drift (S11 preamble)** — the WP4/WP8/runner reports were built on the earlier statement
  release; if the controller wants report-to-report comparability, the affected reports are regenerated on
  `v1-f9b3a9622d064ce3` before stage-2 real-data runs.

## S14. Traceability

| plan item | satisfied by |
|---|---|
| T50 mapping sheet | this file S3/S4 + `specs/factor_mapping_sheet.csv` (14 columns as required); filing review recorded per row (U11-9) |
| T51 recipes | S4 verbatim table + operational readings; sign/label rules |
| T52 annual formation | S5 (June, `y − 1`, availability, off-calendar, 18-month, delayed filing, no fallback D29) |
| T53 December ME / reconciliation / durations | S6, S7, S10 |
| T54 free-data boundary / two results | S5.2, S11; the two sealed [G p.11] strings |
| H16, H17 | S5.3, S5.7 |
| T37 | S6 (no present-day share count against historical prices; equal weights; incomplete labels) |
