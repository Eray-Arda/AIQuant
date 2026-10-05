# WP10 low-volatility conventions (assumed by the hand fixtures)

Status: v1 — user sign-off 2026-10-05 (docs/decision_log.md D37-D38): item (b) max_gap_sessions = 5 (fixtures already give outputs at 5; those are now the frozen expectations, the value-2 outputs remain illustrative) and P-L1 window = 252 daily returns ending at the formation close (253 closes). Other P-L items remain PROPOSED.
low-vol "specified maximum gap" (plan WP8 sign-off item (b), H09), still need the user's sign-off. Until then every expected value in `tests/fixtures/hand/wp10/` is CONDITIONAL on those items. Each fixture
names the defaults it depends on in its `conditional_on` field.
Author: `quant-fixture-author` (independent oracle role, [G p.34]). Fixtures: `tests/fixtures/hand/wp10/` (layout in `SCHEMA.md` there).
Plan: `docs/plan_phase0a.md`, WP8 and WP10. Thresholds: `docs/traceability.md` H06, H07, H08, H09, H11, H12, H13. Month-end, exclusion-reason and unavailable-rebalance encodings are reused from
`specs/wp9_conventions.md` (M01, P6, P7, P8); execution and corporate-action conventions from `specs/wp3_conventions.md` (approved v1.1).

**Source key.** [G] = *AI Quant Phase 0A to Phase 1 Implementation Guide* (v1.0, 4 Oct 2026). `[G p.N]` is the printed page number, which equals the PDF page index. [G] pages used: 7, 8, 9, 10, 12.
Where [G] is silent, nothing was guessed silently: the choice is stated as a PROPOSED DEFAULT, or listed under "Unspecified" at the end as a spec ambiguity.

Notation. Sessions are NYSE sessions. `t` is the formation session (the last NYSE session of a calendar month, WP9 M01); the portfolio is held in the following month. `s_t` is its close. `P_s` is the
split-adjusted close of one security on session `s`, `D_s` the cash dividend per share (split-adjusted) with ex-date `s`. `r_s` is the daily total return of session `s`. `N` is the number of eligible names,
`k` the number of names per extreme leg. In the fixtures `j` is a session index: `j = 0` is 2023-01-30, `j = 252` is 2024-01-31 (formation F1), `j = 272` is 2024-02-29 (formation F2).

The sentence of [G p.10] that this file implements, verbatim: "Define vol_i,t as the sample standard deviation of daily total returns over the trailing 252 exchange sessions ending at the formation close, multiplied by
sqrt(252). Require at least 240 valid observations, no unresolved terminal event, and a specified maximum gap. Rank the negative of volatility, so low risk is the positive leg. Rebalance monthly and use the same
eligibility/execution rules as the diagnostic universe."

---

## L01 Window and sessions

- Mandated [G p.10]: "the trailing 252 exchange sessions ending at the formation close". The window therefore ends AT the formation close `s_t`, inclusive, and contains no later session. A window ending at `s_(t-1)`
  (formation close excluded by mistake) and any window reaching past `s_t` (a leak) are both wrong; fixture 04 gives the values of both mutations.
- Mandated [G p.9]: low volatility needs "252 sessions" of history. Mandated [G p.7]/WP2: the session calendar is the NYSE calendar. The fixtures use real 2023-2024 sessions: the weekday sessions minus the full-day
  closures 2023-01-02, 01-16, 02-20, 04-07, 05-29, 06-19, 07-04, 09-04, 11-23, 12-25 and 2024-01-01, 01-15, 02-19, 03-29, 05-27, 06-19, 07-04, 09-02, 11-28, 12-25 (2023 has 250 sessions). The verifier
  regenerates this list from holiday rules and checks every session date of every fixture against it.
- **PROPOSED DEFAULT P-L1 (needs sign-off; [G] does not say whether the 252 sessions are 252 closes or 252 returns):** the window is the 252 sessions `s_(t-251) .. s_t`. Each of these sessions is one **return
  slot**: `r_s` is the return from the close of the previous session to the close of `s`. So the window holds 252 return slots and needs 253 closes (the "anchor" close of `s_(t-252)` plus 252 closes). The alternative
  (252 closes, 251 returns) would change `n`, the 240 threshold's meaning and every vol value; it is NOT used.
- Window start and end sessions of the formation dates in the fixtures:

  | formation | formation close (last session of month) | anchor close (session before the window) | first window session | last window session | holding month |
  |---|---|---|---|---|---|
  | F1 | 2024-01-31 | 2023-01-30 | 2023-01-31 | 2024-01-31 | 2024-02 |
  | F2 | 2024-02-29 | 2023-02-28 | 2023-03-01 | 2024-02-29 | 2024-03 |

  F2 is 20 sessions after F1 (Feb 2024 has 20 sessions). Fixture 04 also needs the close of 2023-01-27 (one session before the F1 anchor) for the window-ending-at-t-1 mutation.
- Month-end: the formation close is the last NYSE session of the calendar month (WP9 M01, reused unchanged); the verifier checks this for F1 and F2. Information cutoff of the decision: the close of `s_t`.

## L02 Daily total return

- Mandated [G p.8]: for an unadjusted price P and a dividend D with unchanged share count, the one-period total return is `(P_end + D)/P_start - 1`; a split requires the corresponding change in shares;
  alternatively use a vendor total-return series whose methodology has been verified; "Never use a dividend-adjusted return and add the same dividend again."
- So the daily total return on session `s` is `r_s = (P_s + D_s) / P_(s-1) - 1`, with `P_s`, `P_(s-1)` and `D_s` on the same split basis (the split-adjusted close; the previous close is divided by the split ratio
  when the split takes effect on `s`).
- **PROPOSED DEFAULT P-L5 (needs sign-off):** the dividend is recognised on the **ex-date session** (WP3 C07 (a) reused). One session carries at most one dividend and the return is daily-chained, so the intra-month
  reinvestment question of WP9 P1 does not arise. Fixture 01 cases: plain `(51+0)/50-1 = 1/50`; dividend `(51+1)/50-1 = 1/25` (price-only trap 1/50); 2-for-1 split `55/(100/2)-1 = 1/10`
  (split-ignored trap `55/100-1 = -9/20`); and in the 252-session window of S003 a dividend of 1 on a session with closes 110 -> 100: `(100+1)/110-1 = -9/110` instead of `-1/11`.
- A vendor adjusted-close series is used ALONE (`52/50-1 = 1/25`). An input that declares `price_basis: dividend_adjusted` together with an explicit dividend is rejected before any signal with
  `DOUBLE_COUNTED_DIVIDEND` (WP3 C08, same code and whole-run rejection). Trap value if it were not rejected: `(52+1)/50-1 = 3/50`.
- Not covered: a split and a dividend on the same session (WP3 U5), reverse or fractional splits (WP3 U9), non-positive prices (schema error).

## L03 Valid observation (zero-return days are valid, stale prices are not)

- Mandated [G p.7]: a missing value is never zero and carries a reason code (`pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown`). [G p.10] asks to inspect
  "zero-return stretches, illiquid stale prices" for low volatility.
- **PROPOSED DEFAULT P-L3 (needs sign-off):** the return slot of session `s` is a **valid observation** iff BOTH `P_(s-1)` and `P_s` are genuine closes (present and not stale). Consequences:
  - A genuine unchanged price (two real closes that happen to be equal) gives `r_s = 0`, which IS valid and enters the variance. A name that really traded at the same price all year has vol exactly 0
    (fixture 03 S001).
  - A **stale** close (a carried copy of the previous close, no trade) is not an observation. The slot of the stale session and the slot of the next session (whose previous close is the carried one) are both
    invalid: a stretch of `L` consecutive stale closes invalidates `L + 1` slots. Likewise one missing close invalidates two slots (its own and the next).
  - Invalid slots are DROPPED: never replaced by 0, never bridged by a multi-session return (that would mix horizons), never rescaled. A stale carry counted as a valid zero return makes illiquid names look
    like the safest names; fixture 03 S002/S004/S005 give that mutation's value.
- Reason of an invalid slot: the reason of the earlier-in-time invalid close among `{s-1, s}`; a stale close has reason `no_trade`; a missing close carries its own `missing_reasons` code.

## L04 How stale prices are flagged in the fixture inputs

- **PROPOSED DEFAULT P-L4 (needs sign-off):** the data layer supplies the flag; the signal code does not infer staleness from equal prices (that would destroy the genuine zero-return case).
  Every security has `closes` (one value per session index from `first_index_j`) and a `flags` string of the same length with one character per session:
  `.` genuine bar; `S` stale (the close equals the previous close, carried, reason `no_trade`); `M` missing (`closes` entry `null`, reason in `missing_reasons`, keyed by session date).
  A stale bar carries no explicit reason. The verifier checks that an `S` close equals the previous close and that every `M` has a reason from the [G p.7] list.
- Not specified anywhere ([G] nor the plan): how the real data layer derives the flag from the vendor export (for example volume = 0, or a missing trade timestamp). See U-L3. The fixtures fix only the interface.

## L05 Minimum valid observations

- Mandated [G p.10] (H07): at least **240** valid observations in the window. Exactly 240 is eligible, 239 is excluded (fixture 02 S001 and S002; both isolate the count test with a longest gap of 2).
- With 252 slots, 240 valid means at most 12 invalid slots. Mandated [G p.9] "252 sessions" of history is read as the length of the window; no separate stricter rule is applied (see U-L6).

## L06 Maximum gap (sign-off item (b), H09: UNRESOLVED)

- [G p.10] requires "a specified maximum gap" and does not give the value (plan WP8 item (b)). No agent may choose it. It is therefore an explicit PARAMETER `max_gap_sessions` of every fixture that needs it.
- **PROPOSED DEFAULT P-L2 (definition, needs sign-off; the value stays UNRESOLVED):** a **gap** is a maximal run of consecutive window sessions whose return slot is invalid (no valid return). Its length is the number
  of sessions in the run. Runs at the start of the window (for example before listing) and at the end of the window (stale or missing at the formation close) COUNT as gaps. A security is excluded for the gap rule iff
  `longest gap > max_gap_sessions` (a gap exactly equal to the maximum is allowed). The unit is sessions, not calendar days.
- Minimum gap lengths: one missing or stale close gives a gap of 2 (its own slot and the next), unless it touches the window edge; `L` consecutive invalid closes give `L + 1`. Hence `max_gap_sessions = 1` would exclude
  every name with any invalid interior close, and since at most 12 slots can be invalid when 240 are valid, `max_gap_sessions >= 12` is equivalent to having no gap rule at all.
- **Illustrative values used by the fixtures: 2 and 5. They are NOT project defaults and not recommendations.** They are chosen only so that outcomes differ: 2 tolerates an isolated single invalid close and nothing
  longer; 5 is one trading week. Every expected output that depends on the gap rule is given for both values (fixtures 02, 03, 06). Cases that do not depend on it say so (S003 and S006 in fixture 02 are
  eligible / excluded at both values; the 240/239 cases are decided by the count at both values).
  - Fixture 02 gaps: S003 gap 2 (eligible at 2 and 5), S004 gap 3 (excluded at 2, eligible at 5), S005 gap 5 (excluded at 2, eligible at 5: equality at the maximum is allowed), S006 gap 6 (excluded at both),
    S007 leading run 3 (excluded at 2, eligible at 5), S008 trailing run 3 (excluded at 2, eligible at 5).
- **PROPOSED DEFAULT P-L8 (needs sign-off):** `max_gap_sessions` has no default. A run that does not supply it is rejected before any signal with `MAX_GAP_SESSIONS_NOT_SPECIFIED` (same pattern as D20 for the
  tolerance and WP3 C08 for rejections); there is no "no gap rule" fallback. Fixture 02 `parameter_absent_rejection`.
- Informational alternative (NOT proposed), fixture 02: count only interior runs. The leading run of S007 and the trailing run of S008 would then not count and both would be eligible at 2 and 5.

## L07 The volatility

- Mandated [G p.10]: vol is the **sample** standard deviation of the daily total returns times `sqrt(252)`. "Sample" is stated here as the explicit meaning **divisor n-1**: with `x_1..x_n` the VALID returns of the window,
  `mean = (sum x)/n`, `SSD = sum (x - mean)^2`, `variance = SSD/(n-1)`, `daily sd = sqrt(variance)`, `vol = daily sd x sqrt(252)`, so `vol^2 = 252 x variance` exactly.
- **PROPOSED DEFAULT P-L6 (needs sign-off):** `n` is the number of VALID observations (240..252), not 252: invalid slots are dropped and the divisor is `n-1`. The annualisation factor is the constant `sqrt(252)`
  (H08), independent of `n` and of the number of calendar days.
- Mutation references (fixture 01, on exact values): population sd (divisor n), annualising with `sqrt(365)`, no annualisation, multiplying by 252 instead of `sqrt(252)`, no mean subtraction (zero-mean RMS, divisor
  n-1), a window of 251 returns. Fixture 01 also gives the dividend-ignored and dividend-counted-twice values for S003. The 251-return mutation is algebraically indistinguishable on S001 (two equally frequent values:
  `125 x 126/250 = 63`, noted in the fixture); it is detected on S002.
- Hand-tractable structure of fixture 01 (252 returns each): S001 alternates `+1/10`, `-1/11` (126 each; mean `1/220`; every deviation is `+-21/220`; `SSD = 252 (21/220)^2 = 27783/12100`; variance `27783/3037100`);
  S002 cycles `+1/5, -1/6, -1/5, +1/4` (63 each; mean `1/48`; `SSD = 16989/1600`); S003 is S001 with one dividend.

## L08 No unresolved terminal event

- Mandated [G p.10]: "no unresolved terminal event". Mandated [G p.8]: record the terminal event, available proceeds and timing; where proceeds cannot be reconstructed the event is unresolved (WP3 C12).
- **PROPOSED DEFAULT P-L9 (needs sign-off):** a security has an unresolved terminal event at formation `t` iff a terminal event with `effective_date <= s_t` (known by the close of `s_t`) has no documented proceeds.
  It is excluded with `reason_code: terminated`, detail `UNRESOLVED_TERMINAL_EVENT`, whatever its observation count and gaps (fixture 06: S002 has 248 valid observations and a gap of 4 and is excluded at `max_gap_sessions` 5 by
  the terminal rule alone; S003 has 251 valid and a gap of 1). Closes after the event are missing with reason `terminated`.
- A terminal event dated AFTER the formation close is invisible: the same security is eligible at F1 and, once the event is past, excluded at F2 (fixture 06 S004). This is the leakage guard for terminal information.
- **Not specified (U-L2):** a RESOLVED event (known proceeds) inside the window, and an event before the window start. Fixture 06 S005 records the literal-rule diagnostics only and asserts nothing.

## L09 Exclusion encoding (reuses WP9 P6 and P7)

- A security that fails the validity tests is excluded and is not ranked. Missing is never zero ([G p.7]): its vol is `null`, never 0 (fixture 05 gives the value the leg would take if it were 0).
- **PROPOSED DEFAULT P-L7 (needs sign-off):** `reason_code` = `terminated` if the terminal rule fires (precedence), else the reason of the EARLIEST invalid slot of the window (WP9 P6 pattern: reason of the earliest missing
  required item). `details` = sorted list of the violated tests among `BELOW_MIN_VALID_OBSERVATIONS`, `MAX_GAP_EXCEEDED`, `UNRESOLVED_TERMINAL_EVENT` (code-point order). Diagnostics recorded: valid observation count, invalid slot count,
  gap runs, longest gap. The fixtures avoid mixed reasons inside one stretch.
- The unavailable-rebalance encoding is WP9 P7: `status: unavailable`, `reason_code: unknown`, details `BELOW_MIN_LEG_NAMES` and/or `BELOW_MIN_TOTAL_NAMES`, no legs, no weights.

## L10 Signal sign, ranking and legs (reuses D31-D33, [G p.9])

- Mandated [G p.10]: "Rank the negative of volatility, so low risk is the positive leg." So `signal = -vol`; the winners (long, positive leg) are the LOWEST-volatility names; the short leg is the highest-volatility names.
- Approved D33: one global order by the key (signal descending, security ID ascending, code-point comparison). Applied to `-vol`: vol ascending, ties id ascending. Long leg = positions `1..k`, short leg = positions `N-k+1..N`.
  Consequence at the boundaries, as for momentum (WP9 M05): a tie straddling the LONG boundary loses its LARGEST id to the middle; a tie straddling the SHORT boundary sends its LARGEST ids into the short leg and keeps its smallest id out.
  Fixture 05 has both ties, plus a tie inside the long leg and one in the middle. Mutations given: ranking `+vol` (legs swapped), ids descending, short leg ranked separately from the bottom, missing vol as 0.
- Approved D32: `k = floor(0.2 N)` names per extreme leg, with at least 100 names in total and 20 per leg ([G p.9], H13), otherwise the rebalance is unavailable and the sample is not filled with later-listed names.
  At N = 100 floor, round and ceil agree (k = 20). Fixture 05 availability cases: N = 100 available; N = 99 (one more exclusion) unavailable with details `BELOW_MIN_LEG_NAMES`, `BELOW_MIN_TOTAL_NAMES`.
- Weights as WP9 M08: ECONOMIC FACTOR SPREAD `+-1/k` (gross 2) and FUNDED RESEARCH PORTFOLIO `+-1/(2k)` (gross 1), equal weights, no clipping ([G p.9]); labels are never merged. Counts as WP9 P8: `fraction_excluded = (U-N)/U`.

## L11 Monthly rebalance, eligibility and execution ("same rules as the diagnostic universe")

- Mandated [G p.10]: rebalance monthly, same eligibility and execution rules as the diagnostic universe. So: formation at the close of the last NYSE session of the month (WP9 M01); the portfolio is held in the next month;
  the liquid screens of [G p.9] (prior raw close >= $5 and trailing 60-session median dollar volume >= $1M, H03/H04) and the universe rules apply before the signal tests, `N` is the count surviving all screens;
  execution at the next session's open with costs (WP3 C01-C06), and a separate gross close-to-close academic path labelled as in WP9 M09 (`ACADEMIC_CLOSE_TO_CLOSE_GROSS` / `NEXT_OPEN_EXECUTION`). These
  fixtures test only the signal and the ranking; the screens and the execution path are not exercised.
- [G p.10]: low volatility is "a project benchmark", not betting-against-beta, minimum variance or OSAP IdioVol; the external comparator (OSAP/JKP, closest definition) and the documentation of differences belong to WP12
  and are not fixture material.

## L12 Numeric conventions

- Returns and vols are decimals (0.05 = 5 percent). Fixture numbers are exact fractions: `{fraction, decimal, decimal_is_exact}`. A square root of a rational (every vol that is not a rational) is given as the exact
  SQUARE plus a decimal string: `{exact_square, decimal, decimal_is_exact: false, decimal_significant_digits: 25}`. The decimal is computed with Python `decimal` at **context precision 60**, ROUND_HALF_EVEN, as
  `sqrt(exact square)` and rounded to **25 significant digits**; the verifier recomputes it and cross-checks the first 22 decimals with integer square roots. Compare on the exact square for an exact engine; a Float64 engine
  compares within the absolute tolerance 1e-10 ([G p.12], H01).
- **PROPOSED DEFAULT P-L11 (needs sign-off):** ties between computed vols are decided on exact equality of the stored numbers (no tolerance), consistent with WP9 M12; the ranking fixture therefore gives vols as exact
  inputs. `-0` equals `0`: a zero-vol name (fixture 03 S001) ties with any other zero-vol name and is ranked by id.

## L13 What to inspect ([G p.10]) and where the fixtures cover it

| [G p.10] item | Fixture |
|---|---|
| annualisation | 01 (sqrt(252); mutations sqrt(365), none, x252) |
| zero-return stretches | 03 (S001, S003) |
| illiquid stale prices | 03 (S002, S004, S005), 02 (stale closes) |
| accidental use of forward realised volatility | 04 (calm vs wild future, window ending at t-1, window shifted onto the future) |
| exactly the 240-observation boundary | 02 (S001, S002) |
| no unresolved terminal event | 06 |
| maximum gap | 02, 03, 06 at the illustrative values 2 and 5 |
| negative-vol ranking, tie-break, 20% legs, minimum counts | 05 |

---

## PROPOSED DEFAULT register (needs user sign-off; fixtures are conditional on these)

| # | Default | Convention | Fixtures affected |
|---|---------|-----------|------------------|
| P-L1 | Window = 252 return slots on the 252 sessions ending at (and including) the formation close; 253 closes | L01 | 01-06 |
| P-L2 | Gap = maximal run of consecutive window sessions with an invalid return slot, edge runs included; excluded iff longest > `max_gap_sessions` (equality allowed); unit sessions | L06 | 02, 03, 06 |
| P-L3 | A return slot is valid iff both closes are genuine; genuine zero return valid; stale or missing close invalidates its slot and the next; invalid slots dropped | L03 | 01-03, 06 |
| P-L4 | Stale is an INPUT flag (`.`/`S`/`M` string); stale reason `no_trade`; staleness not inferred from equal prices | L04 | 02, 03 |
| P-L5 | Daily total return `(P_s + D_s)/P_(s-1) - 1`, dividend on the ex-date session, split-adjusted basis; adjusted series + explicit dividend rejected (`DOUBLE_COUNTED_DIVIDEND`) | L02 | 01 |
| P-L6 | Sample variance with divisor n-1 where n is the number of VALID returns (240..252); annualisation constant sqrt(252) | L07 | 01-04 |
| P-L7 | Exclusion: reason `terminated` if the terminal rule fires, else reason of the earliest invalid slot; sorted details `BELOW_MIN_VALID_OBSERVATIONS`, `MAX_GAP_EXCEEDED`, `UNRESOLVED_TERMINAL_EVENT` | L09 | 02, 03, 05, 06 |
| P-L8 | `max_gap_sessions` is required; absent -> rejection `MAX_GAP_SESSIONS_NOT_SPECIFIED`; no default | L06 | 02 |
| P-L9 | Unresolved terminal event = effective on or before the formation close, no documented proceeds; fires regardless of count and gaps; later events invisible | L08 | 06 |
| P-L10 | Signal `-vol`; legs and counts per D31-D33; unavailable and fraction_excluded encodings reused from WP9 P7 and P8 | L10 | 05 |
| P-L11 | Ties on exact equality, `-0 = 0` | L12 | 03, 05 |

## Sign-off items touched by WP10

- **(b) the low-vol "specified maximum gap" (H09): UNRESOLVED. No value is proposed.** The fixtures carry `max_gap_sessions` as a parameter and give expected outputs at the illustrative values 2 and 5
  (neither is a project default). The definition of a gap (P-L2) is proposed and also needs sign-off. The calibration spec cannot be frozen with this item open.
- Reused and already approved (not re-opened): (a) integer allocation floor(0.2 N) (D32), tie-break and one-global-order reading (D33).
- **Recommended for the sign-off list (not in the plan WP8 list):** P-L1 (window length counted in return slots), P-L3/P-L4 (what counts as a valid observation and who flags staleness), P-L7 (exclusion encoding),
  P-L9 (what "unresolved" means and when it fires), P-L11 (exact ties).

## Unspecified, not covered by any asserted fixture value (spec ambiguities to escalate, not guessed)

- **U-L1** Whether "trailing 252 exchange sessions" means 252 return slots (proposed P-L1) or 252 closes (251 returns).
- **U-L2** A RESOLVED terminal event (known proceeds) inside the window, a terminal event before the window start, and partial or contingent proceeds (WP3 U4). Fixture 06 S005 is an unasserted probe.
- **U-L3** How the production data layer derives the stale flag from the vendor export (volume = 0? trade timestamps?). The SimFin free export does not mark stale bars; WP4 must decide before WP10 runs on real data.
- **U-L4** A split and a dividend on the same session (WP3 U5), reverse or fractional splits (WP3 U9), vendor total-return series other than adjusted close, non-positive closes (schema error).
- **U-L5** Tradability at the formation close for a name whose formation-close bar is stale or missing (eligible for the signal under P-L2 if the gap allows, but the next-open order would hit WP3 C10/C13): signal
  eligibility and tradability are separate gates (same as WP9 U4). Fixture 02 S008 and fixture 06 S003 test only the signal gate.
- **U-L6** Whether [G p.9] "252 sessions of history for low volatility" requires a listing history longer than the window (a stricter reading would exclude every name with ANY leading pre-listing slot, regardless of
  the 240 and gap rules). The proposal applies only the count and gap rules; fixture 02 S007 shows a 3-session pre-listing run subject to the gap parameter.
- **U-L7** Action on carried positions when a rebalance is unavailable (WP9 U1), a missing return in the holding month (WP9 U3), interaction with the WP8 price and liquidity screens (WP9 U6).
- **U-L8** Selection of the external comparator (OSAP / JKP) and the difference documentation ([G p.10]); WP12.
- **U-L9** Tie detection between COMPUTED float vols (exact equality proposed, P-L11) and the information-clock treatment of the terminal event itself (the fixtures carry `known_by_formation_close` as a boolean; the
  real rule is the WP2 `available_at <= decision` invariant).
