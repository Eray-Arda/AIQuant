# WP8 universe and liquid diagnostic screen: conventions (assumed by the hand fixtures)

Status: APPROVED v1 (2026-10-05): P-W1..P-W7 approved by the user (D59); U1 decided by D57 (SEC-based CRSP 10/11 emulation), U3 by D58 (straddle excluded); orchestrator readings of U4, U7, U9, U10 recorded in D59. Remaining UNRESOLVED items (U8, U11-U13) stay open and must not be decided by an agent. Original draft text follows unchanged.
Author: `quant-fixture-author` (independent oracle role, [G p.34]); written from `docs/` and `specs/` only (no `src/`). Fixtures: `tests/fixtures/hand/wp8/` (layout in `SCHEMA.md` there).
Plan: `docs/plan_phase0a.md` WP8. Thresholds: `docs/traceability.md` H03, H04, H11, H12, H13, H35. Reused conventions: `specs/wp9_conventions.md` (M01 month-end, P7 encoding of an unavailable rebalance, P8 as revised by D54), `specs/wp4_design.md` (3.3 quote status, 3.5 and 4.5 identifiers, 4.8 split detection and raw close, dollar volume).

**Source key.** [G] = *AI Quant Phase 0A to Phase 1 Implementation Guide* (v1.0, 4 Oct 2026). `[G p.N]` is the printed page number, which equals the PDF page index. [G] pages used: 5, 7, 8, 9. Decisions: D9, D31-D33, D41, D42, D44, D45, D47, D48, D54 (`docs/decision_log.md`); exceptions E2, E3 (`docs/exceptions.md`).

Notation. `d` is a decision (formation) session, the last NYSE session of a calendar month. `U` is the base universe at `d` (W03). `N` is the number of names that pass every WP8 screen at `d`. `k` is the leg size.

---

## W01 Decision date and information cutoff (DECIDED)

- Month-end decision date = the last NYSE session of the calendar month (`specs/wp9_conventions.md` M01; [G p.8] "At the last exchange close of month m, calculate signals from information available at that close"). A month whose last calendar day is a weekend or a market holiday uses the previous session: 2024-03-29 (Good Friday) gives 2024-03-28; 2023-04-30 (Sunday) gives 2023-04-28.
- Only completed sessions are read ([G p.9] "using only completed sessions"). The decision session is completed at its close and IS included; no session after `d` is ever read (D45 (c): "ending at and including the decision session"; D9 information-available-at-the-close reading). A shortened (early-close) session is a completed session.
- Execution is at the next session's open ([G p.8]); the fixtures list that next session only for reference. It is never read by a screen.

## W02 NYSE calendar (DECIDED for the published holidays; special closures UNRESOLVED U13)

- Sessions are the weekdays that are not NYSE full-day closures. The fixtures use the published closures of 2021 to 2024: 2021-01-01, 01-18, 02-15, 04-02, 05-31, 07-05, 09-06, 11-25, 12-24; 2022-01-17, 02-21, 04-15, 05-30, 06-20, 07-04 (a Monday), 09-05, 11-24, 12-26; 2023-01-02, 01-16, 02-20, 04-07, 05-29, 06-19, 07-04, 09-04, 11-23, 12-25; 2024-01-01, 01-15, 02-19, 03-29, 05-27, 06-19, 07-04, 09-02, 11-28, 12-25. Early closes (sessions, not closures): 2022-11-25, 2023-07-03, 2023-11-24, 2024-07-03, 2024-11-29, 2024-12-24. When 1 January falls on a Saturday the market is NOT closed on the Friday before (2021-12-31 is a session).
- The verifier regenerates the closures from rules (nth weekday, Easter by the Gregorian algorithm, Saturday to Friday and Sunday to Monday observance) and also asserts equality with the published lists above (two independent sources).
- Window arithmetic: "the 60 sessions ending at `d`" are `d` and the 59 sessions before it in this calendar.

## W03 Base universe U at the decision date (DECIDED by D54; reading flagged U9)

- D54: "`U` = the WP8 base universe at the formation date (US ordinary common shares with unambiguous ids, a quote on the formation session)". A security is in `U` at `d` iff all three hold:
  1. B1 security type is ordinary common (W04);
  2. B2 its identifier mapping is unambiguous (W05);
  3. B3 it has a USABLE quote on session `d` itself (W10; a zero-OHLC row is no quote).
- A security that fails B1, B2 or B3 is NOT in `U`: it is recorded in `base_exclusions` with its reason code and is not counted in `fraction_excluded` (the reading of D54 that puts the type, identifier and listing conditions into the definition of `U`; U9). Screen failures (W07-W13) stay inside `U` (D54: "counted in U, listed in `exclusions`, never ranked").
- Order of attribution for a security failing several base conditions: B1, then B2, then B3 (first failing condition is the recorded reason; PROPOSED P-W4, U4).
- PROPOSED code for a B3 failure: `no_quote_on_formation_session` (U2), carrying the data-level reason.
- B3 and no back-fill ([G p.9] "Do not fill the sample with later-listed stocks"; [G p.5], [G p.8]): membership is decided from information available at `d` only. A name whose first quote is after `d` is not in `U` at `d` (data-level reason `pre_listing`, [G p.7]). A name that stops trading after `d` IS in `U` at `d` and is evaluated on its data up to `d` (no hindsight exclusion; its later absence is a terminal-event matter for the holding month, D55). A name with no quote at `d` because it already stopped is outside `U` with reason `terminated` ([G p.7]; unverified, wp4 3.3).

## W04 Security type (DECIDED rule, PROPOSED codes and input; U1, U2)

- [G p.9]: "Use US ordinary common shares ... Exclude ETFs, preferreds, funds and unresolved multiple-share-class mappings. Do not require current index membership." Plan WP8 repeats it.
- The fixtures take the type as a DECLARED input `security_type` in {`ordinary_common`, `etf`, `preferred`, `fund`, `unknown`}. The SimFin export has no documented type field (wp4_design 3.2), so how production derives it is UNRESOLVED (U1).
- PROPOSED codes (U2): `security_type_etf`, `security_type_preferred`, `security_type_fund`; `security_type_unresolved` for `unknown` (PROPOSED: an unproven type is never assumed ordinary; missing is never silently defaulted, [G p.7]).
- Current index membership is never an input.

## W05 Identifier exclusions (DECIDED: D44, wp4_design 3.5 and 4.5, [G p.5])

- [G p.5]: "Company IDs identify issuers, not necessarily individual share classes; when that distinction cannot be resolved, exclude the ambiguous security with a reason code. Keep CIK and ticker mappings time-bounded." The reason codes are the WP4 `ExclusionReason` names, used verbatim.
- Evidence per pair of ids with the same non-null CIK, over the dates on which BOTH have a usable quote:
  - at least one common date differs in Open, High, Low or Close: distinct securities, both `multi_class_unresolved`;
  - all Open, High, Low, Close identical on every common date and at least `MIN_ALIAS_COMMON_DATES` = 60 common dates (D42, engineering default): alias. The primary is the id with more price rows (tie: lower id) and is kept; the other is `alias_of_other_simfin_id`;
  - identical but fewer than 60 common dates (including none) and overlapping observation intervals: both `overlapping_cik_mapping`;
  - no common dates and non-overlapping intervals (a rename successor): no exclusion for either id.
- Two different ids sharing an ISIN: both `shared_isin`, unless an id is already excluded by one of the reasons above (that reason is kept).
- Not exercised (U12): `no_ticker`, `no_price_history`, the D44(2) mapping of an alias group to the id holding statements and share counts.

## W06 Banks and insurers (DECIDED rule; classification source UNRESOLVED U7)

- [G p.9]: "Financial firms may remain in price-only diagnostics; exclude banks/insurers from the initial general-industrial accounting recipes because statement meanings differ. Record the exclusions rather than silently mixing definitions."
- A security declared `financial_class` = `bank` or `insurer` stays in `U` and in every price screen and in `N`. It carries the flag `accounting_recipes: excluded` with PROPOSED reason `financial_statement_meaning_bank` or `financial_statement_meaning_insurer` (U2). The flag never changes a price-only outcome.

## W07 Raw close reconstruction (DECIDED: D41, D45 (a), wp4_design 4.8)

- Prior raw close at `d` (reading U5: the close of session `d`, the last close before the next-open execution of [G p.8]) = `Close_d x F_d`, where `Close` is the split-adjusted, NOT dividend-adjusted, close (never `Adj. Close`) and `F_d` is the product of the factors of every ACCEPTED split whose effective date is STRICTLY AFTER `d`, times any undated post-export factor (applied to every row). The effective date is the first post-split session, so a split effective on `d` is already in the close of `d` and is not applied; a split before `d` is not applied.
- Band: `0.005 x F_d` (the vendor rounds the adjusted close to cents). Raw interval `[Close_d x F_d - 0.005 x F_d, Close_d x F_d + 0.005 x F_d]`.
- [G p.8]: back-adjusted levels never determine eligibility. The adjusted Close alone is never compared with $5.
- Decision sessions inside the date-uncertainty window of an accepted split (D42) are not exercised: every split in the fixtures is at least 14 sessions after the decision date it affects (U8).

## W08 Unsupported raw close (DECIDED: D41, D45 (b), D47)

- A raw close is unsupported when the security carries an event with status `unsupported_split_pattern` (reverse-split signature, level increase, round lot, ...) whose effective date is after `d` (rows BEFORE an unsupported event are unsupported, wp4_design 4.8), or such an event with no date, or the security is `splits_not_assessable`. A decision session on or after the effective date of an unsupported event is on the post-event basis and is supported.
- D47: such a security-month is EXCLUDED from the liquid diagnostic universe with a reason code even if its adjusted Close is at least $5; no dollar-volume-only fallback; it stays in `U` and is counted in the excluded fraction. Data-level missing reason of the raw close: `unknown` (wp4_design 4.8). PROPOSED screen code `price_unsupported_raw_close` (U2).

## W09 Price screen outcome (DECIDED statuses; straddle eligibility UNRESOLVED U3, boundary reading U6)

- [G p.9]: prior raw close >= $5 (H03). D45 (a): `pass` (whole band at or above $5), `fail`, `straddles` (flagged, not decided), `missing`.
- `pass` iff the band low `F (Close - 0.005) >= 5` (equality passes). `fail` iff the band high `F (Close + 0.005) < 5`. `straddles` otherwise, including a band high exactly equal to 5 (reading: "whole band below" is strict; U6) and a point estimate `Close x F >= 5` with a band low below 5.
- `fail` excludes with PROPOSED code `price_below_min`. `straddles` is flagged `price_band_straddles_5usd` and its eligibility is NOT decided by D41, D45 or D47 (U3): the fixtures give both outcomes (`STRADDLE_EXCLUDED`, `STRADDLE_INCLUDED`) and no main count contains a straddling name.

## W10 Dollar volume of one session (DECIDED: D41, D45 (c), wp4_design 4.8)

- `Close x Volume` of a USABLE quote, both on the split-adjusted basis (the product is invariant to splits up to cent rounding; D41 and D45 report the empirical check; U13).
- A zero-OHLC row (Open = High = Low = Close = 0) is a MISSING quote even with a positive volume; it is never a price and never a dollar volume of 0. Data-level reason: `no_trade` when its volume is 0, `unknown` (detail `zero_ohlc_with_positive_volume`) when positive (wp4_design 3.3). A session before the first row of a security is `pre_listing`; an interior absent row is `unknown` (PROPOSED, U11).
- A usable quote with volume 0 has a genuine dollar volume of 0 and counts as 0 in the median (D45 (c); wp4_design 4.8 "a usable quote with zero volume has a genuine 0.0").

## W11 Window and coverage (DECIDED: D48, H35)

- The window is the 60 NYSE sessions ending at and including `d` (W01). ALL 60 must carry a usable quote; otherwise the screen is UNAVAILABLE for that security-month: excluded with PROPOSED code `dollar_volume_window_incomplete`, no median is computed, and `n_usable`, `n_missing` and the missing sessions with their data-level reason codes are recorded. 59 usable sessions is unavailable (the skip-and-continue behaviour of D45 (c) is superseded by D48).
- A second screen (W12) is not evaluated when this one fails (it is not evaluable, not failed).

## W12 Median of 60 and the threshold (DECIDED threshold [G p.9] H04; median definition is the standard one, stated)

- Median of the 60 daily dollar volumes = the mean of the 30th and 31st values of the ascending order (1-based): `(x_(30) + x_(31)) / 2`, exact (Fraction). Neither the lower nor the upper middle value alone (the fixtures show a case where each alternative flips the outcome). [G p.9] says "median" without defining an even count (U14).
- Pass iff `median >= 1,000,000` USD (equality passes; [G p.9] ">= $1 million"). Fail code `dollar_volume_below_min` (PROPOSED, U2).

## W13 Screen order and reason attribution (PROPOSED P-W4, U4)

- Screens are evaluated in the order: price (W07-W09), dollar-volume coverage (W11), dollar-volume median (W12). Every excluded record lists ALL failing screens in that order (`failing_reasons`); the first is the `primary_reason`. The per-reason breakdown that sums to `U - N` uses the primary reason; the incidence (non-exclusive) count per reason is also given. [G] and D54 do not say how a security failing two screens is attributed.

## W14 Counts published each month (DECIDED: [G p.9], D54)

- [G p.9]: "Publish both the eligible count and the fraction excluded each month."
- `U` = base universe at `d` (W03), `N` = names passing every WP8 screen, `fraction_excluded = (U - N) / U` (exact fraction), with the per-reason breakdown of W13. The base exclusions of W03 are published separately with counts per reason. The financial flags (W06) are counted separately.
- History requirements (12 months for momentum, 252 sessions for low volatility, [G p.9]) are signal specific and are NOT applied here (W16). In these fixtures `N` is the count that survives every WP8 screen; it equals the count handed to WP9/WP10 only if every name also has valid history (U10).

## W15 Minimum names (DECIDED: [G p.9], D32, `specs/wp9_conventions.md` M07 and P7)

- Leg size `k = floor(0.2 N)` (D32). The rebalance is available iff `N >= 100` and `k >= 20`; otherwise `status: unavailable`, `reason_code: unknown`, sorted details `BELOW_MIN_LEG_NAMES` and/or `BELOW_MIN_TOTAL_NAMES` (P7, approved D56). N = 99 gives k = 19 and both details; N = 100 gives k = 20. The rule is applied to the post-screen `N` of W14 (D54: "the 100/20 minimum applies to N after all screens").

## W16 Out of scope of these fixtures

Momentum and low-volatility history rules and signals (WP9, WP10), weights and the two portfolio conventions, execution and costs, value weights and market equity (E3), accounting recipes beyond the W06 flag, the action on carried positions when a rebalance is unavailable (wp9 U1), terminal events in the holding month (D55), per-security currency screens (WP4 rejects mixed units at table level).

## W17 Numerics

Closes are decimal strings with two decimals (cents), volumes are integers, dollar volumes, raw closes, bands, medians and fractions are exact (Python `Fraction`). A Float64 implementation compares within 1e-10 (H01) but must decide eligibility on the exact path (D53 principle): a median of exactly 1,000,000 or a band low of exactly 5 must pass.

---

## PROPOSED DEFAULT register (needs user sign-off; fixtures are conditional on these)

| # | Default | Rule | Fixtures affected |
|---|---------|------|-------------------|
| P-W1 | Declared `security_type` input and PROPOSED exclusion codes `security_type_etf`, `security_type_preferred`, `security_type_fund`, `security_type_unresolved` (unknown type excluded) | W04 | 01, 05 |
| P-W2 | PROPOSED screen codes `price_below_min`, `price_unsupported_raw_close`, `price_band_straddles_5usd` (flag), `dollar_volume_window_incomplete`, `dollar_volume_below_min`; base-universe code `no_quote_on_formation_session` (data-level reason per [G p.7]); accounting flag codes `financial_statement_meaning_bank`, `financial_statement_meaning_insurer` | W03, W06, W08-W12 | all |
| P-W3 | "Prior raw close" is the raw close of the decision session `d` | W07 | 02, 05 |
| P-W4 | Attribution order and primary reason of a multiply failing name: base conditions B1, B2, B3 then screens price, coverage, median; first failure is primary, all failures listed | W03, W13 | 01, 05 |
| P-W5 | Band high exactly 5 is `straddles` (fail needs the whole band strictly below 5); band low exactly 5 is `pass` | W09 | 02 |
| P-W6 | A decision session on or after the effective date of an unsupported event is supported (rows BEFORE the event are unsupported) | W08 | 02, 05 |
| P-W7 | Interior absent row inside the 60-session window: reason `unknown`; leading absent rows: `pre_listing` | W10 | 03, 05 |

## UNRESOLVED / PROPOSED DEFAULT list (spec ambiguities; nothing below was silently chosen)

- **U1** Source of the ETF / preferred / fund classification: the SimFin export has no documented security-type field. The fixtures declare `security_type`; how production derives it (company metadata, IndustryId, ticker patterns, SEC data) is UNRESOLVED. PROPOSED default: a type that cannot be established as ordinary common is excluded (`security_type_unresolved`), never assumed ordinary.
- **U2** Names of the WP8 exclusion reason codes: D54 says "with their reason codes" without naming them. PROPOSED vocabulary: `security_type_etf`, `security_type_preferred`, `security_type_fund`, `security_type_unresolved`; the WP4 identifier codes verbatim (`alias_of_other_simfin_id`, `multi_class_unresolved`, `overlapping_cik_mapping`, `shared_isin`); `price_below_min`, `price_unsupported_raw_close`, `dollar_volume_window_incomplete`, `dollar_volume_below_min`; flag `price_band_straddles_5usd`; base-universe code `no_quote_on_formation_session` (a name with no usable quote on the formation session; data-level reason `pre_listing`, `terminated`, `no_trade` or `unknown`); accounting flags `financial_statement_meaning_bank|insurer`. The [G p.7] missing-data reason codes are used for data-level missingness.
- **U3** Eligibility of a name whose raw-close band straddles $5: D41 and D45 say "flagged, not decided" and D47 decides only the unsupported case. Include, exclude, or a third "undecided" status is UNRESOLVED. The fixtures give both outcomes; no main monthly count depends on it.
- **U4** Attribution of a security failing several screens (price and dollar volume): [G] and D54 are silent. PROPOSED: all failures listed in the fixed order; the first is the primary reason used for the breakdown that sums to U - N; the incidence counts are also published.
- **U5** Which close is the "prior raw close" of [G p.9]: PROPOSED reading is the close of the decision session (the last close before the next-open execution); the alternative reading (the session before the decision session) is not used.
- **U6** Band-edge readings: PROPOSED band low exactly 5 = pass (D45 "at or above") and band high exactly 5 = straddles (D45 "fail" read as the whole band strictly below $5).
- **U7** How banks and insurers are identified (the statement-family table of the SimFin export versus an industry/sector label) and whether other financial firms (brokers, asset managers, REITs) are flagged: [G p.9] says only "banks/insurers". The fixtures declare `financial_class`; no other financial class is asserted.
- **U8** A decision session inside the date-uncertainty window of an accepted split (`split_date_uncertain`, D42: the applied factor is then an upper bound): treatment unspecified. Not exercised (all splits are at least 14 sessions after the decision date).
- **U9** D54 puts type, identifier and listing conditions into the definition of U (so they are outside the excluded fraction). That is the literal reading; if the intended denominator also counted them, every `fraction_excluded` changes (the fixtures publish the base exclusions separately so both are recoverable).
- **U10** `N` here is the post-WP8-screen count. The count after the signal history requirements (11 valid monthly returns for momentum, 240 of 252 returns for low volatility) is smaller or equal; which of these counts the "eligible count" of [G p.9] publishes, and which one the 100/20 rule uses when the two differ across signals, is UNRESOLVED (D54 applies the minimum "to N after all screens"). The WP8 fixtures apply it to the WP8 `N`.
- **U11** Data-level reason code of an interior absent price row (no row, not a zero-OHLC row) inside the 60-session window: unspecified. PROPOSED `unknown`; a leading absent run is `pre_listing`. Only fixture 03 case DV16 asserts it (labelled PROPOSED, P-W7); every other assertion about such a session is just "unavailable".
- **U12** Not exercised: alias group to statement-holding id mapping (D44 (2)), `no_ticker`, `no_price_history`, per-security non-USD exclusion.
- **U13** (a) The NYSE special closures after the scheduled holidays (for example 2025-01-09) are not rule-generated; the fixtures avoid windows containing one. (b) Dollar volume on the split-adjusted basis equals the raw-basis value only up to cent rounding of the adjusted close (D45 (c): measured median post/pre ratio 0.97, range 0.23 to 4.69); the fixtures use cent-exact values and no tolerance for real data is specified.
- **U14** The median of an even count (60) is not defined in [G p.9]; the standard mean of the 30th and 31st ordered values is used (user-instructed), the lower and upper middle values are shown as flipping alternatives.
