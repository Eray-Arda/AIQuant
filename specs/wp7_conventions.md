# WP7 conventions: point-in-time statement-version join (Gate A2)

Status: APPROVED v1 — user signed off 2026-10-04 (docs/decision_log.md D28-D30): P5 recency = latest published_at with ties/contradictions rejected; June rule excludes a company whose FY ending y-1 is unavailable (no fallback to y-2); P1-P4 and P6-P11 approved as proposed. UNRESOLVED: operational delay H19 (explicit input). Author: `quant-fixture-author` (independent oracle role, [G p.34]).
Fixtures: `tests/fixtures/hand/wp7/` (layout in `SCHEMA.md` there). Plan: `docs/plan_phase0a.md`, WP7. Sibling documents: `specs/wp2_design.md` (clocks and calendar), `docs/decision_log.md` (D9, D10, D12, D13).

**Source key.** [G] = *AI Quant Phase 0A to Phase 1 Implementation Guide* (v1.0, 4 Oct 2026). `[G p.N]` is the printed page number, which equals the PDF page index. [G] pages read for this file: 6, 7, 11, 27, 35. `D<n>` = row `n` of `docs/decision_log.md`.
No file under `src/` was opened. Every expected value in the fixtures was derived from [G], the plan, the decision log, `specs/wp2_design.md` and this file.

Notation. `d` is a decision instant (UTC). `E` is an entity (company). `P` is a fiscal period. `K` is a concept. A *group* is one `(E, P, K)`. A *row* is one `statement_version` record. `local date of d` is the calendar date of `d` in `America/New_York`. `y` is the calendar year of that local date.

---

## W01 The `statement_version` table [G p.7]

[G p.7] fixes the unique key `(entity, period, concept, version)` and the minimum payload "value, units, form, accession, published_at, available_at, fiscal period and vintage status". [G p.6] adds `event_time` and `ingested_at` as the other two clocks.

Row fields (all required unless the table says a missing value is allowed):

| Field | Meaning | Source |
|---|---|---|
| `entity` | stable company id (string). Company id, not share class | [G p.7] key |
| `period` | the fiscal period identity inside the key | [G p.7] key; encoding PROPOSED DEFAULT P1 |
| `concept` | accounting concept id (string) | [G p.7] key |
| `version` | positive integer, one per revision inside a group | [G p.7] key; semantics PROPOSED DEFAULT P1 |
| `value` | exact decimal | [G p.7] ("Use decimals or checked precision for the final ledger") |
| `units` | e.g. `USD` | [G p.7] |
| `form` | e.g. `10-K`, `10-K/A`; may be `null` only with a reason code | [G p.7]; null rule from [G p.7] ("Do not encode missing values as zero. Keep a reason code") |
| `accession` | SEC accession; may be `null` only with a reason code | [G p.7] |
| `fiscal_period` | `{type, period_start, period_end}`; `type` is `FY` for annual | [G p.7] ("fiscal period"); shape PROPOSED DEFAULT P1 |
| `vintage_status` | `original`, `amendment` or `restated_unknown_vintage` | [G p.7]; values PROPOSED DEFAULT P3 |
| `event_time` | what the observation describes | [G p.6] |
| `published_at` | when it became public | [G p.6] |
| `published_at_precision` | `instant` or `date` or `reconstructed` | PROPOSED DEFAULT P2 |
| `available_at` | when the simulated process could use it. The only clock the join reads for eligibility | [G p.6] |
| `ingested_at` | when this project downloaded it. Provenance only, never read by the join | [G p.6] |

Row-level schema rules, checked once at load (the release gate of [G p.7]: "A normalized release is published only after schema checks, duplicate reconciliation and a coverage report"). A failing row makes the dataset invalid, not a decision:

1. The key `(entity, period, concept, version)` is unique. A duplicate key is a schema error.
2. All clocks are tz-aware UTC (`specs/wp2_design.md` I1).
3. `available_at >= published_at` and `available_at >= event_time` (D10; `specs/wp2_design.md` I2). `published_at >= event_time` is not required (D10).
4. `vintage_status` is one of the three values of P3.
5. `fiscal_period.period_start <= fiscal_period.period_end`, and `period` agrees with `fiscal_period` (P1).

Rows of one group are expected to share `units`. Mixed units inside a group are outside this work package (see W11, U7).

## W02 Availability: how `available_at` is assigned

[G p.6]: "When only a filing date is supplied, make the data usable after the end of that local calendar day plus one trading session. With a precise accepted timestamp, add a fixed operational delay and use the next scheduled decision. The equity calendar must handle holidays and daylight saving time before converting to UTC."

**Filing date only (frozen by D9, [G p.6]).** `available_at` = the close of the first NYSE session strictly after the local filing day, in UTC. The filing day itself is skipped even when it is a session. Weekends, holidays and special closures are skipped. Early closes use the early close instant (13:00 ET). Regular close is 16:00 ET = 20:00Z in EDT and 21:00Z in EST. Consequence used by the fixtures: a filing made on the last session of a month is NOT available at that month's close decision.

**Precise acceptance timestamp.** `ready = accepted_at + operational_delay`; `available_at` = the first scheduled decision STRICTLY after `ready` (D12). A filing ready exactly at a decision instant is used at the following decision. The decision schedule is an input of the availability function (`specs/wp2_design.md` 3.5).

- **UNRESOLVED (H19, sign-off item (c)): the operational delay.** [G p.6] says "a fixed operational delay" and gives no number. Fixtures that use acceptance timestamps carry the delay as an explicit input, `operational_delay_hours`. The fixtures use two ILLUSTRATIVE values, **0 hours and 48 hours**. These values are NOT project defaults, are not proposed as defaults, and must not be copied into `calibration_spec.yaml`. A test that passes only for 0 h or only for 48 h is wrong.
- **Illustrative decision schedule.** The fixtures use `month_end_close` = the close of the last NYSE session of each calendar month, because [G p.8] makes month-end close the decision point. The project's real schedule is a calibration choice (plan WP8). It is labelled illustrative wherever used.

**published_at for date-only rows and the other clock stand-ins: PROPOSED DEFAULT P2.**

## W03 The join: order of operations [G p.6]

[G p.6]: "At decision time d, filter candidate statement versions to available_at <= d. Within each company, fiscal period and accounting concept, choose the most recent version satisfying that rule. Then choose the eligible fiscal period required by the factor. Never select the latest fiscal period globally and lag it afterwards; the selection itself can already have used future knowledge."

The join is a pure function of `(rows, d, panel, period_rule)`. It runs three steps in exactly this order:

1. **Step 1, eligibility.** Keep rows with `available_at <= d` (equality counts as available: `specs/wp2_design.md` 4.5). For the PIT panel also keep only rows with a verified vintage (W04). The step reads `available_at` and `vintage_status` and nothing else.
2. **Step 2, latest version per group.** Inside each group `(E, P, K)` of the step-1 set, keep the most recent version, defined in W05. This happens BEFORE any fiscal period is chosen.
3. **Step 3, fiscal period.** From the step-2 output of one `(E, K)`, choose the period the factor requires (`period_rule`, W08). The rule is applied to periods that survived steps 1 and 2 only.

Forbidden, and covered by fixture 04: choosing the latest fiscal period over the whole table and then removing or lagging it by availability; choosing a period before restricting to `available_at <= d`; choosing a version before restricting to `available_at <= d`.

Concepts are independent: a new version of concept `K1` never changes the version selected for concept `K2` of the same period.

## W04 Vintage status and the FREE-FIRST rule [G p.6, 35, 11, 4]

[G p.6]: "A current restated value paired with the original publication date can leak future information." "Adding a six-month lag to the fiscal year-end does not fix a database containing only the revised value." "Choose one of three explicit paths: retrieve the original accession for a bounded sample; obtain a verified original-vintage dataset; or retain the observation only in an exploratory accounting panel. Do not let the last path certify a PIT fundamental factor."
[G p.35] (starter manifest): `unavailable_vintage: exclude_from_PIT_claim`. [G p.11]: if only latest-restated values exist, "fundamental-panel evidence limited". [G p.4] and decision D1: SIMFIN FREE FIRST.

Rules:

- **Verified vintage** = `vintage_status` in {`original`, `amendment`}. The row traces to its own accession and acceptance time. `restated_unknown_vintage` = a value whose vintage cannot be verified (the SimFin case: a latest-restated value, possibly carrying the original publication date). Exact spelling of the three values: PROPOSED DEFAULT P3.
- **PIT panel.** Only verified rows are candidates. Rows with `restated_unknown_vintage` are removed in step 1, so they can never be returned, never block an older verified row (P4), and never be "fixed" by a lag.
- **Exploratory accounting panel.** All rows are candidates (steps 1 to 3 are identical). Every selected row carries `exclude_from_PIT_claim`: `true` iff the selected row has `vintage_status = restated_unknown_vintage`. The exploratory panel is never used to certify a PIT fundamental factor.
- **FREE-FIRST default path** for a missing original: path 3 of [G p.6] (exploratory panel only). In the PIT-panel result the missing value is reported with `route: "exploratory_panel_only"`. Paths 1 and 2 are not selected by this file; they are separate evidence steps (WP6, user decision).
- A dataset consisting only of `restated_unknown_vintage` rows yields only missing PIT results. This is a data limitation, not an engine failure ([G p.6]): it is reported as such in the Gate A decision (WP13), and the fixture expects missing values, not an error.

## W05 "Most recent version", ties and ordering: PROPOSED DEFAULT P5

[G p.6] says "choose the most recent version satisfying that rule" and does not say how recency is measured or what happens when two versions are indistinguishable. P5:

1. **Recency is publication order.** Among the step-1 rows of a group, the most recent version is the one with the greatest `published_at`. `available_at` is only the eligibility filter. Two versions with the same `available_at` are NOT automatically ambiguous: with precise acceptance timestamps, batching by the decision schedule gives many versions the same `available_at` while their `published_at` differ, and the later publication wins (fixture 07 case B).
2. **Tie, then reject.** If two or more eligible versions of a group share the greatest `published_at` instant, the join REJECTS (does not guess). Two versions whose `published_at` fall on the same New York local date, where at least one has `published_at_precision = date`, are also a tie (a date-only stand-in cannot be ordered against anything on the same day). Error code `AMBIGUOUS_VERSION_ORDER`.
3. **Version ordinal consistency.** Among the eligible rows of a group, a higher `version` must not have a strictly earlier `published_at`. A violation is rejected with `VERSION_ORDER_INCONSISTENT`. This check runs BEFORE the tie check of item 2 (if both apply, the code is `VERSION_ORDER_INCONSISTENT`).
4. **Decision-scoped.** The checks in 2 and 3 look only at rows with `available_at <= d` (and, for the PIT panel, verified). A tie or an inconsistency among rows that are not yet available never changes a decision at `d` (needed for invariant 1, W10). A tie among OLDER eligible versions is harmless when a strictly later unique version is also eligible: the later version is selected.
5. **Reject means fail visibly.** The scope of a rejection is the group that step 3 chooses as the candidate (the period ending in the required year): a defective group of any OTHER period does not make the query fail. The query for that `(E, K, d)` raises an error carrying the code, the entity, concept, period, and the colliding versions. It does not return a missing value and does not fall back to an older version ([G p.12]: failed results are kept; [G p.7]: duplicates are reconciled before release, so a tie that reaches the join is a data defect).
6. Equal values do not rescue a tie: two tied versions with identical `value` still reject (duplicate reconciliation is a release step, not a join step).

The conservative reject was preferred to a tie-break by accession or by version number because [G] gives no basis for either. If the user prefers "higher version number wins" or "higher accession wins", only fixture 07 cases A and D change.

## W06 Missing values and reason codes [G p.7]

Every missing PIT result carries a `reason_code` from the closed [G p.7] list: `pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown`. Missing is never zero.

**PROPOSED DEFAULT P6 (two layers).**

*Layer 1, decision-time (PIT-pure).* Computed only from rows with `available_at <= d`, so it satisfies invariant 1. For every missing result in Phase 0A the `reason_code` is `unknown`, because nothing visible at `d` says why the value is absent. The project-level `detail` distinguishes the cause (cascade in W08):

| detail | meaning |
|---|---|
| `NO_VISIBLE_ROWS` | no row of the `(E, K)` is visible at d for the panel (for the PIT panel: no verified row with `available_at <= d`) and no unverified row for the required year is visible |
| `UNVERIFIED_VINTAGE_ONLY` | the required year has visible rows but none with a verified vintage (PIT panel only; carries `route: "exploratory_panel_only"`) |
| `NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR` | verified annual periods are visible but none ends in the required calendar year |
| `STALE_OVER_MAX_AGE` | the latest visible verified annual period is older than the maximum age (18 months for the June formation, [G p.11]) |

*Layer 2, hindsight audit (NOT PIT, reporting only).* A separate function, run after the fact on the full dataset, may look at rows with `available_at > d` to attach the cause that [G p.7] calls `late_publication`. It never feeds a decision, a factor or a portfolio, and is excluded from every invariant test. Rule: any missing layer-1 result (whatever its detail) gets `reason_code: late_publication`, `cause: LATE_PUBLICATION_AFTER_DECISION` iff the full dataset has a verified annual row for the same `(E, K)` whose period ends in the required year and whose `available_at > d`. Otherwise `reason_code: unknown`, `cause: NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET`. For an `(E, K)` with no row at all in the dataset: `unknown`, `NO_ROW_IN_DATASET`.

Reason for the split: if layer 1 read future rows to say `late_publication`, deleting a row published after d would change an output through d, which breaks invariant 1.

## W07 Output record

Each query `(E, K, d, panel, period_rule)` returns one record with status `selected`, `missing` or `rejected`:

- `selected`: `period`, `version`, `value`, `row_id`, plus the step-1 row ids and the step-2 map `period -> version` for audit.
- `missing`: `reason_code`, `detail` (layer 1), optional `route`.
- `rejected`: `error_code` (`AMBIGUOUS_VERSION_ORDER`, `VERSION_ORDER_INCONSISTENT`, `NOT_A_JUNE_DECISION`, `UNSUPPORTED_OFFSET`, `SNAPSHOT_CONTENT_MISMATCH`), a message naming entity, concept, period and versions.
- Every record carries `snapshot_id` when the join runs on a registered snapshot (P11).

## W08 Choosing the fiscal period: `period_rule` and the June formation [G p.11]

**Period rule (generic step 3).** `period_rule = {annual: true, calendar_year: Y, max_age_months: N or null}`. From the step-2 output of one `(E, K)`:

1. Candidates = periods with `fiscal_period.type = FY` whose `period_end` falls in calendar year `Y`. If there are several (a transition period), take the one with the latest `period_end`.
2. If a candidate exists and `max_age_months` is not null and the candidate is stale (W08.age), the result is missing with detail `STALE_OVER_MAX_AGE`. Otherwise it is `selected`.
3. If no candidate exists, the missing detail is the first that applies:
   1. `UNVERIFIED_VINTAGE_ONLY` (PIT panel): some row of `(E, K)` visible at `d` (`available_at <= d`, any vintage) has an annual period ending in `Y`, and no verified one does.
   2. `NO_VISIBLE_ROWS`: no row of `(E, K)` is visible at `d` for the panel.
   3. `STALE_OVER_MAX_AGE`: `max_age_months` is not null and the annual period with the latest `period_end` among the step-2 output is stale.
   4. `NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR`.
4. There is NO fallback to an earlier fiscal year. A company whose required period is not available at `d` is excluded, even if the previous year would be fresh enough. This is the literal reading of [G p.11]: "find the issuer's latest eligible annual fiscal period ending in the previous calendar year. Require that the particular statement vintage was available by the decision." and "A delayed filing can cause exclusion even when its fiscal year would ordinarily qualify." Fixtures 04 and 06 pin it.
5. A fiscal year that ends in the decision year (for example a January year-end that ended 2024-01-31 at a June 2024 decision) is NOT chosen even though it is more recent and available. The required year is `y - 1` (fixture 05).

**Staleness (W08.age).** [G p.11]: "Set a maximum age of 18 months as a project staleness rule." The exact comparison is PROPOSED DEFAULT P7: the cutoff is the local date of `d` minus `N` calendar months (day clamped to the last day of the target month); a period is stale iff `period_end < cutoff`. A period ending exactly on the cutoff is NOT stale (age equal to 18 months is allowed).

**June formation (specification for WP11).** `june_formation_rule(d, offset)`:

- Defined only when the local date of `d` is in June; otherwise it is rejected with `NOT_A_JUNE_DECISION` (PROPOSED DEFAULT P7, from [G p.11] "At the June decision" and [G p.35] `accounting_formation: june`). An `offset` other than 1 or 2 is rejected with `UNSUPPORTED_OFFSET`.
- `calendar_year = y - offset`; `annual = true`.
- `offset = 1` is the formation period: `calendar_year = y - 1`, `max_age_months = 18` ([G p.11]: "latest eligible annual fiscal period ending in year y-1", "maximum age of 18 months").
- `offset = 2` is the comparison period of the investment recipe ([G p.11]: "Assets_y-1 / Assets_y-2 - 1", "two eligible annual periods"): `calendar_year = y - 2`, `max_age_months = null`. [G] sets the age rule on the formation period only; applying 18 months to year `y - 2` would exclude every early-year fiscal year end (PROPOSED DEFAULT P7). Comparable fiscal durations and the same-vintage-date screen across periods belong to WP11 and are out of scope here.
- Both offsets use the same `d`, so both periods must be available by the June decision.

**Same-period screen across concepts** ("Same fiscal period and availability screen", [G p.11]) is WP11: it calls this selection once per concept and requires the same `period` for all concepts of one recipe. This file specifies the single-concept selection only.

## W09 Calendar facts the oracle relies on

- NYSE full holidays 2024: Jan 1, Jan 15, Feb 19, Mar 29, May 27, Jun 19, Jul 4, Sep 2, Nov 28, Dec 25. Early closes (13:00 ET): Jul 3, Nov 29, Dec 24. Also used: 2025-01-01 closed; 2023 sessions only on dates that are ordinary sessions (2023 holidays: Jan 2, Jan 16, Feb 20, Apr 7, May 29, Jun 19, Jul 4, Sep 4, Nov 23, Dec 25).
- DST: 2023-03-12 to 2023-11-05, 2024-03-10 to 2024-11-03, 2025-03-09 (start). Regular close is 20:00Z during EDT and 21:00Z during EST; early close is 17:00Z in EDT and 18:00Z in EST.
- The fixtures were also self-checked with `verify_oracle.py` in the fixture directory.

## W10 The two invariants [G p.6] (regression fixtures 02 and 03)

**Invariant 1 (future perturbation).** For any decision `d`, let `R` be the dataset and `R'` a dataset that differs from `R` only in rows whose `published_at` and `available_at` are both strictly after `d` (rows changed, added or removed, any field except the key). Then the layer-1 results of all queries at every decision `<= d` are identical for `R` and `R'` (selected value, version, period; missing reason and detail; rejected code). Layer 2 (hindsight audit) is excluded. Corollaries: `ingested_at` is never read; rows that are ineligible at `d` never influence any validation at `d` (W05.4). Decisions after `d` must be able to differ: each fixture contains at least one query where the perturbation is visible, otherwise the invariant is vacuous.

**Invariant 2 (append later versions).** The join runs against a snapshot id that resolves to an exact, immutable row set ([G p.7]: "Every run resolves all logical table names to exact snapshot IDs"). Appending rows creates a NEW snapshot id; the old id keeps resolving to the old rows. Hence (a) replaying with the old id before and after the append gives identical results, and (b) replaying with the new id gives results identical to the old id for every decision before the appended rows become available; later decisions may differ, and the appended rows that became available earlier (a back-filled row) may also change earlier decisions, which is allowed because the snapshot id changed ([G p.6]: "unless the snapshot identifier deliberately changes"). Presenting different content under an existing snapshot id must fail visibly (P11; [G p.7] "Reusing a cache with a changed mask or vendor revision must fail visibly").

Prefix-versus-full equality over the whole factor pipeline ([G p.27]) is a WP9 to WP11 test and is not specified here.

## W11 Not specified here (spec ambiguities left for later WPs or the user)

- U1. Quarterly and other non-annual periods: out of scope for Phase 0A ([G p.5]; plan section 9). Step 3 filters on `type = FY`.
- U2. Several annual periods ending in the same calendar year (transition periods): the rule takes the latest `period_end`; whether that is economically right is a WP11 review item.
- U3. Mergers, reorganizations, denominator changes, comparable durations ([G p.11]): WP11.
- U4. Same-period screen across concepts: WP11 (W08).
- U5. What a decision at a non-month-end instant means for the factor: the join is defined for any instant; the decision schedule is a WP8 choice.
- U6. Mixed publication-time methods inside one group beyond the same-local-day tie rule of P5: not fixtured.
- U7. Mixed `units` inside a group: [G p.5] says to reject mixed units until a conversion is applied; the check belongs to the WP4 normalization and is not part of the join.
- U8. Behaviour for a row whose `published_at` is `null`: not allowed (clocks are required); reconstructed rows use P2.
- U9. The three "original value missing" paths of [G p.6]: the join implements path 3 only (exploratory panel, flagged). Paths 1 and 2 supply new rows; they are WP6 and a data purchase decision.

---

## PROPOSED DEFAULTS register (needs user sign-off before WP7 code or fixtures are accepted)

| ID | Proposed default | Why [G] leaves it open | Fixtures affected |
|---|---|---|---|
| P1 | `period` in the key is the string `"<type>:<period_end>"`, e.g. `"FY:2023-12-31"`; `fiscal_period = {type, period_start, period_end}`; `version` is a positive integer, one ordinal per revision of a group, assigned in publication order | [G p.7] names "period", "fiscal period" and "version" without a format | all |
| P2 | For a filing date only, `published_at` = the start of the local filing day (New York midnight) in UTC, with `published_at_precision: date`. For a reconstructed stand-in (lag rule of [G p.6]) `published_at = available_at` with precision `reconstructed`. `event_time` = 00:00:00Z of the calendar day after `period_end` (the first instant after the period). Both choices are the conservative ones for the D10 checks | [G p.6] and D10 require the clocks to exist and be ordered but do not say what a date-only `published_at` is | all |
| P3 | `vintage_status` values spelled `original`, `amendment`, `restated_unknown_vintage`; verified = the first two | [G p.7] only says "vintage status" | 01, 02, 03, 05, 07 |
| P4 | In the PIT panel rows with `restated_unknown_vintage` are removed in step 1 and do not block older verified versions; the exploratory panel selects among all rows and flags each selected row | [G p.6] says such rows go only to the exploratory panel; the mixed case is not described | 01 (case E) |
| P5 | Recency = `published_at` order; equal `published_at` (or same local date with a date-only row) rejects with `AMBIGUOUS_VERSION_ORDER`; a higher version with an earlier `published_at` rejects with `VERSION_ORDER_INCONSISTENT`; both checks are decision-scoped; equal values do not rescue a tie | [G p.6] says "most recent version" without defining recency or ties | 07 |
| P6 | Two-layer missing reporting: decision-time `reason_code: unknown` plus a `detail` vocabulary of four codes; `late_publication` only from a separate hindsight audit | [G p.7] gives the reason-code list but not the mapping | 01 to 06 |
| P7 | Staleness: stale iff `period_end` is before (local date of `d` minus 18 calendar months, clamped to month end); age exactly 18 months is allowed. `y` = year of the New York local date of `d`. The June formation rule is rejected outside June. The 18-month limit applies to the formation period (offset 1) only; offset 2 has none | [G p.11] gives "18 months", "June" and "y-1" but no boundary or month-arithmetic rule | 04, 05, 06 |
| P8 | Illustrative availability inputs (NOT defaults): operational delay 0 h and 48 h; decision schedule `month_end_close`. H19 stays UNRESOLVED | [G p.6]: "a fixed operational delay" with no value | 01, 06, 07, 09 |
| P9 | Exceptions are fail-visible: ties and inconsistencies raise for that query instead of returning a missing value | [G p.12], [G p.7] | 07 |
| P10 | Missing `form` / `accession` of a vendor-only row is `null` with a stated reason code (`unknown`); the fixtures use it for `restated_unknown_vintage` rows | [G p.7] | 01 |
| P11 | Join results carry `snapshot_id`; supplying rows whose content differs from the registered content of the same id is an error `SNAPSHOT_CONTENT_MISMATCH` (integration with WP1) | [G p.6], [G p.7] | 03 |

Not a proposed default but a restatement: the filing-date availability instant is `NEXT_SESSION_CLOSE` (D9, frozen); decision `d` equality counts as available (`specs/wp2_design.md` 4.5); "strictly after" for timestamp availability is D12.
