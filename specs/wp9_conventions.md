# WP9 momentum conventions (assumed by the hand fixtures)

Status: APPROVED v1 — P3, P4, P5 approved 2026-10-04 (D31-D33); P1, P2, P6, P7, P9 approved 2026-10-05 (D56); P8 approved as REVISED in D54 (U = WP8 base universe; WP8 screen failures are pre-exclusions counted in U with reason codes). Terminal events in the holding month: D55 (recovery scenarios 1.0 / 0.7 / 0.0). Ranking on the exact path: D53. The `conditional_on` fields of the manifest-locked fixtures predate these approvals; their values are unchanged.
Until the user signs them off (plan WP8 items (a) and (e), plus the extra items P5, P7 and P8 below), every expected value in
`tests/fixtures/hand/wp9/` is CONDITIONAL on those defaults. Each fixture names the defaults it depends on in its `conditional_on` field.
Author: `quant-fixture-author` (independent oracle role, [G p.34]). Fixtures: `tests/fixtures/hand/wp9/` (layout in `SCHEMA.md` there).
Plan: `docs/plan_phase0a.md`, WP8 and WP9. Thresholds: `docs/traceability.md` H05, H10, H11, H12, H13. Execution conventions are reused from
`specs/wp3_conventions.md` (approved v1.1, decision D8, D18 to D22).

**Source key.** [G] = *AI Quant Phase 0A to Phase 1 Implementation Guide* (v1.0, 4 Oct 2026). `[G p.N]` is the printed page number, which equals
the PDF page index. [G] pages used: 7, 8, 9, 10, 12, 33. Where [G] is silent, nothing was guessed silently: the choice is stated as a
PROPOSED DEFAULT, or listed under "Unspecified" at the end as a spec ambiguity.

Notation. Calendar months are indexed by an integer. A portfolio is **held in month t**. It is formed at the close of month t-1 (the last NYSE
session of month t-1). `TR_k` is the month-end total-return index of one security at the close of the last NYSE session of calendar month k.
`r_k = TR_k / TR_(k-1) - 1`. `S_t` is the momentum signal for holding month t. `N` is the number of eligible names at the formation date and
`k` the number of names per extreme leg.

---

## M01 Month grid and month-end

- Mandated [G p.8]: signals are computed at "the last exchange close of month m" from information available at that close. [G p.10]: "month-end
  total-return index TR". So month-end = the **last NYSE session of the calendar month**, and `TR_k` is read at that session's close.
- The calendar is the WP2 NYSE calendar. The fixtures hand-code the 2023-2024 month-ends and the verifier regenerates them from NYSE holiday rules
  (not a stored list). Edge cases covered in fixture 01: a month ending on a weekend (2023-04, 2023-09, 2023-12, 2024-06, 2024-08), Good Friday
  (2024-03: the month-end session is 2024-03-28), an early-close session (2024-11-29, still the month-end session).
- Formation of the portfolio held in month t is at the close of the last NYSE session of month t-1. Execution is a separate path (M09).

## M02 Total return and the monthly return

- Mandated [G p.8]: for an unadjusted price P and a dividend D, with unchanged share count, the one-period total return is `(P_end + D)/P_start - 1`.
  A split requires the corresponding change in shares. Alternatively use a vendor total-return series whose methodology has been verified. Never use
  a dividend-adjusted return and add the same dividend again (WP3 C08, fixture 13).
- Mandated [G p.10]: `r_(i,k)` is a total return during calendar month k, and the month-end TR index is the object the identity is tested on.
- So `TR` is built from a **split-adjusted close plus dividends**, with `P_start`, `P_end` and `D` on the same split basis:
  `r_k = (P_end,adj + D_k,adj)/P_start,adj - 1` and `TR_k = TR_(k-1) x (1 + r_k)`. A split is neutral: fixture 01 has a 2-for-1 in month 6
  (`55 x 2 / 100 - 1 = 0.10`). The trap value of ignoring it (`55/100 - 1 = -0.45`) is recorded as a mutation reference.
- A dividend month is fixture 01 month 9: `(51 + 1)/50 - 1 = 0.04`. The price-only trap value (`0.02`) is recorded.
- If a vendor `Adj. Close` is used instead (plan WP4 item 2), it is used ALONE, after its methodology is verified; the dividend is never added again.
- **PROPOSED DEFAULT P1 (needs sign-off):** within one calendar month the dividends are summed on the post-split basis and not reinvested inside the
  month: `r_k = (P_end,adj + sum D)/P_start,adj - 1`. [G p.8] gives the formula for one period only. A daily-chained TR (reinvestment at each ex-date) differs
  slightly. Fixtures contain at most one dividend in a month and never a split and a dividend in the same month (WP3 U5).

## M03 The signal

- Mandated [G p.10]: `S_(i,t) = prod_(k=t-12)^(t-2) (1 + r_(i,k)) - 1`. It contains **eleven** monthly returns and **skips t-1**. With the month-end TR
  index the equivalent is `S_(i,t) = TR_(i,t-2) / TR_(i,t-13) - 1`; "test that identity directly to catch an off-by-one error" [G p.10].
- Information: the signal for holding month t uses `TR_(t-13) .. TR_(t-2)` (twelve month-end values). `TR_(t-1)` is known at the formation close but is
  deliberately unused (the skipped month). The decision is taken at the close of month t-1 (M01) from information available at that close [G p.8].
- Index map used in the fixtures (formation A: t-1 = month index 13, i.e. the close of 2024-01-31; formation B: t-1 = month 14, the close of 2024-02-29):

  | quantity | A (t = 14) | B (t = 15) |
  |---|---|---|
  | first return month t-12 | 2 | 3 |
  | last return month t-2 | 12 | 13 |
  | denominator TR (t-13) | TR_1 | TR_2 |
  | numerator TR (t-2) | TR_12 | TR_13 |
  | skipped month t-1 | 13 | 14 |

- Mutation references (what an off-by-one implementation returns; fixtures 01 and 05):
  1. window shifted forward, including t-1: `TR_(t-1)/TR_(t-12) - 1`;
  2. twelve returns including t-1: `TR_(t-1)/TR_(t-13) - 1`;
  3. window lagged by one month, returns t-13..t-3: `TR_(t-3)/TR_(t-14) - 1` (needs a month 0, so only formation B has it in the 14-month fixture; it equals
     formation A's signal, which is a convenient cross-check).
  Fixture 01 makes the ranking of the three securities differ between the correct and the shifted window, so a ranking-level test catches the error.

## M04 Validity of the history (sign-off item (e), H05: UNRESOLVED)

- [G p.9]: "Require 12 months of valid history for momentum." [G p.10]: the signal has eleven returns. [G] does not say what "12 months of valid history"
  means. The plan proposes: all 11 returns t-12..t-2 valid. That proposal is encoded as a PARAMETER, `validity_rule`, in every fixture.
- **PROPOSED DEFAULT P3 (needs sign-off; sign-off item (e)): `ALL_11_RETURNS_VALID`.** A return `r_k` is valid iff both `TR_k` and `TR_(k-1)` are present
  (non-missing, positive). The rule requires all eleven `r_k`, k = t-12..t-2. Equivalent statement: the twelve month-end values `TR_(t-13)..TR_(t-2)` are all
  present, which is also one natural reading of "12 months of valid history" (twelve month-ends give eleven returns).
- A missing month-end TR makes **two** returns invalid (`r_m` and `r_(m+1)`, where both lie in the window). The security is **excluded with its reason code**; the
  signal is not computed. Missing is never zero ([G p.7]): the fixtures contain a mutation that treats missing returns as 0 and the value it would wrongly produce.
  Missing returns are not bridged either (a two-month return replacing two invalid returns).
- Month-end values outside the required range (month t-1, or later) do not matter for the signal. Fixture 02 probes both edges and both sides: missing
  `m(t-13)` (excluded), missing `m(t-2)` (excluded), missing `m(t-1)` (still eligible), missing only `m14` (eligible at both dates), pre-listing months (excluded).
  The same security can be eligible at one formation date and excluded at the next, because the window moves (S003 and S005 in fixture 02).
- Reason code of the exclusion: **PROPOSED DEFAULT P6**: the code of the earliest missing required month-end; `detail = MISSING_RETURN_IN_WINDOW`; the full list of missing
  month-ends and invalid return months is recorded. The code is one of the [G p.7] set (`pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown`).
- **Why the choice matters (flag for the sign-off).** Because `prod (1 + r_k)` telescopes, `TR_(t-2)/TR_(t-13) - 1` needs only the two endpoints. With an interior gap the
  ratio is computable but the product of eleven valid returns is not. The proposed rule follows the product definition ([G p.10] first sentence) and excludes. Two other readings are
  NOT proposed, and fixture 02 gives their outputs only as `informational_alternative_rules`, so the consequence of each is visible:
  `ENDPOINTS_ONLY` (only `TR_(t-2)` and `TR_(t-13)` required) and a reading that additionally requires `TR_(t-1)` (history through the formation close).
  Which reading holds is the user's decision; no agent may choose it.

## M05 Ranking and tie-break

- Mandated [G p.9]: "rank eligible names by the specified signal; break ties using stable security ID." Winners are the **highest** signals (positive leg). [G p.10] confirms the sign
  ("winner/loser signs"; WP9 inspects them).
- **PROPOSED DEFAULT P5 (needs sign-off; [G] does not give the direction):** one global order by the key `(signal descending, security id ascending)`. Position 1 is the
  strongest. Winners = positions 1..k. Losers = positions N-k+1..N (the last k). Security IDs are compared as code-point strings; the fixtures use fixed-width zero-padded IDs
  (`S001`..`S100`), so lexicographic equals numeric order. Equal signals are compared exactly (exact fractions in the fixtures, so there is no float noise).
- Consequence flagged: for a tie that straddles the loser boundary, the ascending-ID rule puts the LARGEST id of the tie at the lower positions, so it is the one that enters the loser leg.
  The competing reading (rank the loser leg separately from the bottom: ascending signal, ties ascending id) picks the SMALLEST id. Fixture 03 gives the alternative membership and
  leg return as a mutation reference, and shows that the wrong choice changes `R_low`.
- The result must not depend on the input order of the names (permutation invariance, plan section 6).

## M06 Leg size and the integer allocation rule (sign-off item (a), H11 + H12: UNRESOLVED)

- Mandated [G p.9]: "Form bottom/top 20% portfolios using a documented integer allocation rule." The 20% is [G p.9]; the integer rule is not given.
- **PROPOSED DEFAULT P4 (needs sign-off; sign-off item (a); the plan proposes none, this one is the task's proposal): `k = floor(0.2 x N)`** names in each extreme leg, from N eligible names.
  The remaining `N - 2k` names are unassigned (zero weight).
- No fixture value depends on the rule for N = 100: `0.2 x 100 = 20`, so floor, round and ceil all give 20. This holds in fixtures 03 and 05 (N = 100 at every date) and in fixture 04 case N100.
  Where the rules **differ** (flagged, never hidden): fixture 04 lists the table for N = 95..110. They disagree for N = 96, 97, 98, 99, 101, 102, 103, 104, 106, 107, 108, 109. `0.2 N` has fractional
  part in {0, 0.2, 0.4, 0.6, 0.8}, so "round" never meets a half and has no tie-to-even ambiguity. The N = 101 case (floor 20, round 20, ceil 21) gives the expected values under floor and the ceil
  alternative for information. The N = 99 case (floor 19, round 20, ceil 20) is unavailable under every rule because the total test fails.
- Not decided here: an allocation that distributes the middle names, a minimum leg of 20 as the leg size instead of 20% (that would change the economic spread).

## M07 Minimum counts and "rebalance unavailable"

- Mandated [G p.9]: "Require at least 100 names total and 20 in each extreme leg; otherwise mark the rebalance unavailable. Do not fill the sample with later-listed stocks." (H13.)
- Rule: available iff `N >= 100` and `k >= 20`; otherwise unavailable. Names are never added to reach the minimum (fixture 04 case `universe101_two_invalid_unavailable`: 101 names exist, 2 are
  ineligible, 99 remain, unavailable, nothing substituted; the later-listed name is not substituted).
- Under floor, `k >= 20` iff `N >= 100`, so the leg test adds nothing and **a case with N >= 100 but a leg smaller than 20 is impossible** (also under round and ceil: both are at least floor).
  Under ceil the leg test never binds for N >= 96, and under round for N >= 98, so the total test alone blocks N = 98 and 99 (both rules) and N = 96 and 97 (ceil). Fixture 04 records the argument; the verifier brute-forces N = 100..20000.
- **PROPOSED DEFAULT P7 (needs sign-off):** an unavailable rebalance is reported as `status: unavailable`, `reason_code: unknown`, with sorted detail codes
  `BELOW_MIN_LEG_NAMES` and/or `BELOW_MIN_TOTAL_NAMES`, and no legs, no weights and no targets. [G p.7] has no reason code for this; `unknown` plus a detail follows the WP7 pattern
  (decision D30).
- **UNRESOLVED (spec ambiguity, not covered by a fixture):** what happens to positions held from the previous formation when the new rebalance is unavailable (carry, exit under the ordinary
  execution convention [G p.9], or the explicit stale-position policy). [G p.9] only says the rebalance is marked unavailable.

## M08 Weights, the two portfolio conventions and their labels

- Mandated [G p.9]: equal weights within each leg first; value weights only where historical market capitalization passes audit (not used here: equal-weight diagnostic, [G p.8]); no clipping of
  individual weights in the academic reconstruction.
- ECONOMIC FACTOR SPREAD [G p.9]: unit long winners minus unit short losers, gross exposure 2, return `R_high - R_low`; each winner `+1/k`, each loser `-1/k` (k = 20: `+-1/20`).
  Displayed as a spread, not as a deployable account return.
- FUNDED RESEARCH PORTFOLIO [G p.9]: +0.5 and -0.5 of starting equity to the two legs, gross exposure 1, return contribution `0.5 (R_high - R_low)` before costs, financing and cash treatment;
  each winner `+1/(2k)`, each loser `-1/(2k)` (k = 20: `+-1/40`). One denominator throughout.
- The two labels (`ECONOMIC_FACTOR_SPREAD`, `FUNDED_RESEARCH_PORTFOLIO`) are never merged (WP3 C14, C15). The fixtures check funded = economic / 2 exactly.
- `R_high = (1/k) sum_(i in winners) r_(i,t)` and `R_low` likewise for the losers (equal weight).
- Holdings: winners are long (positive weight), losers short (negative weight). A short without declared borrow provenance carries the `cost_scenario` label in any account simulation (WP3 C17).

## M09 Two return paths, labelled separately

- Mandated [G p.8]: "Execute at the next session's open with costs. ... The measured return therefore differs slightly from an academic close-to-close monthly series; retain a separate gross
  academic-comparison path with its convention clearly labeled."
- **Gross academic comparison path** `ACADEMIC_CLOSE_TO_CLOSE_GROSS` (the fixtures compute this one): the holding return of name i in month t is `r_(i,t) = TR_(i,t)/TR_(i,t-1) - 1`, from the close of
  month t-1 (the formation close) to the close of month t. No costs, no execution lag, no borrow. Fixture 03 gives one holding month.
- **Next-open execution path** `NEXT_OPEN_EXECUTION` (NOT computed by these fixtures): the signal is computed at the last close of month t-1, targets are frozen, and execution happens at the
  open of the next NYSE session, with costs, using the WP3 conventions unchanged (C01 timeline, C02 fill at the raw open, C03 sizing from pre-trade equity, C05 costs, C06 drifted weights, C13 unfilled
  trades stay cash). Fixture 03 gives the frozen targets (the weights of M08) that this path takes as input. A name excluded at the next decision exits under the ordinary execution convention [G p.9].
- The two paths are never mixed or compared as if identical. Plan WP9 asks to retain both outputs.
- The French 2x3 layout (six value-weight portfolios, NYSE breakpoints) is out of scope: it is built only if reliable exchange flags, market equity and breakpoint inputs exist [G p.10], and
  market equity may be unavailable (plan WP4 item 3). These fixtures cover only the simple equal-weight diagnostic.

## M10 Published counts

[G p.9]: "Publish both the eligible count and the fraction excluded each month." Fixtures 04 and 05 carry `eligible_count`, `universe_count` and `fraction_excluded`.
**PROPOSED DEFAULT P8 (needs sign-off):** `fraction_excluded = (U - N)/U`, with U the number of names present in the security master at the formation date and N the eligible count after the
momentum-validity rule (the WP8 price and liquidity screens would be additional exclusions in the same count).

## M11 What to inspect ([G p.10]) and where the fixtures cover it

| [G p.10] item | Fixture |
|---|---|
| skipped-month inclusion | 01 (mutations), 05 (S002, S005: skipped at A, inside the window at B) |
| missing-price handling | 02 |
| split dates | 01 (S002) |
| winner/loser signs | 03, 04, 05 (winners = highest signal; swapped-sign mutation in 03) |
| hand-checked ranking for two dates | 05 |
| eleven-return identity | 01, 02, 05 (checked on every eligible name) |
| signal distributions and eligible counts before performance | counts in 02, 04, 05 |

## M12 Numeric conventions

Signals and returns are decimals (0.05 means 5 percent). The fixtures give exact fractions (Python `Fraction`) with a decimal display; comparison is on the exact fraction. A float implementation
must agree within the project tolerance 1e-10 [G p.12] (H01). Equal signals (ties) are the only place where exactness matters for the logic, so tie tests must use exact inputs or an exactly tie-preserving construction.

---

## PROPOSED DEFAULT register (needs user sign-off; fixtures are conditional on these)

| # | Default | Convention | Fixtures affected |
|---|---------|-----------|------------------|
| P1 | Monthly return `(P_end,adj + sum D)/P_start,adj - 1`, dividends summed on the post-split basis, no intra-month reinvestment | M02 | 01 (month 9, month 6) |
| P2 | A month-end TR is missing if the security has no valid close on the month-end session; no carry-forward of an older close into the signal | M04 | 02 |
| P3 | `validity_rule = ALL_11_RETURNS_VALID` (sign-off item (e), plan proposal) | M04 | 01, 02, 05 (parameter in each) |
| P4 | Leg size `floor(0.2 N)` (sign-off item (a)) | M06 | 03, 04, 05 (rule-independent at N = 100); 04 table |
| P5 | One global order (signal descending, id ascending); winners = first k, losers = last k; ids compared as code-point strings | M05 | 03, 05 |
| P6 | Exclusion reason = reason of the earliest missing required month-end; detail `MISSING_RETURN_IN_WINDOW` | M04 | 02 |
| P7 | Unavailable rebalance encoded as `unavailable` + `reason_code unknown` + detail codes; no legs | M07 | 04 |
| P8 | `fraction_excluded = (U - N)/U` with U = names in the security master at the formation date | M10 | 04, 05 |
| P9 | Path labels `ACADEMIC_CLOSE_TO_CLOSE_GROSS` and `NEXT_OPEN_EXECUTION` | M09 | 03 |

## Sign-off items touched by WP9 (all UNRESOLVED; no agent may decide them)

- **(a) integer allocation rule for the 20% legs** (H12). Proposed here: P4 floor. Floor/round/ceil agree at N = 100 (all expected membership in fixtures 03 and 05 is rule-independent) and disagree at
  N = 96..99, 101..104, 106..109 (fixture 04 table).
- **(e) meaning of "12 months of valid history"** (H05). Proposed in the plan: all 11 returns valid; encoded as parameter P3. Two alternatives are shown informationally in fixture 02.
- **New, recommended for the sign-off list (not in plan WP8 list):** tie-break direction and one-global-order reading (P5); encoding of an unavailable rebalance (P7); action on existing holdings when a
  rebalance is unavailable; excluded-fraction denominator (P8).

## Unspecified, not covered by any fixture (spec ambiguities to escalate, not guessed)

- **U1** Action on carried positions when the rebalance is unavailable (carry, exit, or stale policy).
- **U2** TR chaining frequency (daily-chained vendor TR versus monthly one-period formula), several dividends in a month, split and dividend in the same month (WP3 U5), reverse splits (WP3 U9).
- **U3** A security with a missing return in the HOLDING month (delisting, terminal event): never 0; WP3 C11/C12 govern the account path, but the academic close-to-close leg return with a missing
  name has no stated convention (drop the name from the leg mean, or flag the month). The fixtures give every name a next-month return.
- **U4** Tradability at the formation close for a name whose own `TR_(t-1)` is missing (eligible for the signal, but no month-end quote): execution at the next open would hit the WP3 stale/blocked
  policy (C10, C13). Signal eligibility and tradability are separate gates; fixture 02 tests only the signal gate.
- **U5** Non-positive or zero TR values (schema error, not exercised).
- **U6** Interplay with the WP8 screens (prior raw close >= $5, 60-session median dollar volume >= $1M, [G p.9], H03/H04): N in these fixtures means the count that survives ALL screens; the screens
  themselves are not exercised here.
- **U7** Security IDs that are not fixed width (string versus numeric comparison for ties).
- **U8** The French 2x3 layout and value weights (out of scope, [G p.10], [G p.8]).
- **U9** Whether the signal for a month with fewer than 12 month-ends of listing may ever be produced by a shorter window (not allowed here; no fixture).
