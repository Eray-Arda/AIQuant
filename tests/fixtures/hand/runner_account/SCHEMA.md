# RUNNER ACCOUNT-PATH hand-fixture schema (`schema_version: 1`)

Purpose: hand-calculated expected values for the **runner phase 2b account path** — the WP3 v1.3 `NEXT_OPEN_EXECUTION`
continuous account (D69/C26) driven by a real momentum formation: next-session-open execution with costs, drifted-weight
rebalances, the D49 cost scenarios, the D63/D69 flat (unavailable) period, the D71 segment-boundary attribution, the D72
unfilled flat exit with its retry, the D76 terminal-event variants and the D52 end-of-sample report. Expected values are
stored **before** the production code for this path exists ([G p.8]: "Calculate the answers by hand and store them
independently of the production implementation").
Source of truth: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, pages 7, 8, 9, 10, 12, 33
(and 17-20 where `specs/wp3_conventions.md` cites them); `docs/decision_log.md` D8-D22, D31-D33, D41, D45, D47, D48, D49,
D51, D52, D53-D56, D63, D68, D69, D71-D74, D76-D78 and D81; `specs/wp3_conventions.md` (v1.3, C01-C28, P1-P31, U-items),
`specs/wp3_design.md` section 11 (retry state machine, U23/U26 error codes), `specs/wp9_conventions.md` (M01-M12),
`specs/wp10_conventions.md` (L01-L11: the account path consumes the same legs), `specs/wp8_conventions.md` (W01-W15),
`specs/runner_design.md` sections 4-7 and `specs/d79_conventions.md`.
All securities are **fictional**, all prices are **synthetic**, all dates are **real NYSE sessions**. No vendor data; the
fixture author read no file under `src/`.

**The D79 rule is INERT in this world.** Every consecutive usable split-adjusted close ratio of every security is strictly
inside `(1/10, 10)` — asserted by both `build_fixture.py` and `verify_oracle.py` — so no pair can be flagged and no name is
excluded or flagged by D79. D79 behaviour is fixtured in `tests/fixtures/hand/d79/` and is deliberately not repeated here.

Files (SHA-256 of every file except the manifest itself is in `MANIFEST.sha256`):

| file | content |
|---|---|
| `SCHEMA.md` | this file: conventions, design intent, the state of every name, the readings and the UNRESOLVED list |
| `bars.csv` | the input world: 36,097 daily bars of 102 securities (`id,session,open,close,volume,dividend`), 2023-02-01..2024-06-28 |
| `00_inputs.yaml` | calendar and decision dates, the frozen parameters used, the families and per-security parameters that generate `bars.csv`, the accepted split, the terminal event, the flat-exit input, the cost scenarios, the expected exclusion tables |
| `01_targets.yaml` | per decision date: U, pre-exclusions, signal exclusions, N, k, availability, fraction excluded, the full exact ranking with positions and legs, the target weights and the D69 segment tag |
| `02_accounts.yaml` | the 1x account: every session from the first execution with holdings (shares), cash, equity, traded notional, costs, borrow, the C19 ledger identity, the C27 segment series and the segment records |
| `03_flat_periods.yaml` | the D63/D69 flat period: the flat decision, the D72 blocked exit, the `not_fully_flat` close with the residual exposure, the retry, the flat segment record, the D77 key group, and the tiny U26(a) raise case |
| `04_terminal_variants.yaml` | the D76 terminal event and the three recovery variants (1.0 / 0.7 / 0.0) side by side with the affected weights; no headline |
| `05_cost_scenarios.yaml` | the D49 cost scenarios (1x, 2x, 3x) and the labelled zero-cost gross counterpart, per event and in totals |
| `06_boundary_attribution.yaml` | the D71 boundary attribution at every execution, the account continuity, the D52 end-of-sample report with the candidate readings of the unresolved liquidation |
| `verify_oracle.py` | INDEPENDENT re-derivation (stdlib + PyYAML + fractions + decimal; imports no project code and nothing from the generator): `python3 verify_oracle.py`, exit code 0 = all agree |
| `build_fixture.py` | the generator that wrote `bars.csv` and files 00-06 with exact `Fraction` arithmetic. A SEPARATE implementation from `verify_oracle.py` (dict-of-rows and per-security arrays there, integer cents and a position-counting rank here); the two agree on every number |

Run `sha256sum -c MANIFEST.sha256` inside this directory. Fixtures are generated once and never edited by hand to make a
test pass; a suspected defect goes to `quant-fixture-author` for a documented re-derivation (a note in
`docs/decision_log.md`).

## 1. Encoding rules

- UTF-8 YAML, safe subset. Dates are quoted strings `"YYYY-MM-DD"`, months `YYYY-MM`. Never let a loader build date objects.
- **Numbers.** Every computed number is `{fraction, decimal, decimal_is_exact, derivation}`: `fraction` is the EXACT reduced
  fraction (`"250/3"`, integers as `"8"`), `decimal` a display string (exact when `decimal_is_exact`, else rounded to 15
  significant digits). Load with `Fraction(text)` and compare on the exact fraction.
- **The long-fraction rule** (`specs/runner_design.md` section 4.3, the same rule the runner report uses): a number whose
  exact fraction is longer than 200 characters is written as `{decimal, decimal_is_exact: false, fraction_digest:
  "sha256:...", fraction_chars: N, derivation}`. `fraction_digest` is the SHA-256 of the digest-string form of the exact
  fraction (`"numerator/denominator"`, or `"integer"`); `fraction_chars` its length. This happens for most account-level
  numbers after a few sessions, because 40 positions with 2-decimal prices are summed in exact arithmetic; the value is
  exact, the *display* is not. `verify_oracle.py` recomputes the exact fraction and checks the digest.
- **Derivations.** Every number carries a `derivation:` string with the arithmetic step by step. Operands longer than 24
  characters are shown as a rounded 15-digit decimal prefixed `~`. `verify_oracle.py` asserts that every number sits under
  a derivation and that no prose key carries a number.
- **Missing is never zero.** A missing quote carries a reason code from the [G p.7] set; a zero share count is a fact and
  is omitted from a `positions` map (an asset absent from a map has exactly zero shares at that event, WP3 C03).
- Prices carried from `bars.csv` are plain decimal strings (inputs) unless the value is computed (a share count, a notional,
  a market value, a cash amount). `fill_price` and `price_used` are strings; `shares`, `cash`, `equity`, `traded_notional`,
  `costs`, `borrow` are always numbers.
- **Every event carries the numbers the brief demands**: holdings (shares), cash, equity, traded notional and costs charged
  at every execution, plus the segment series (D71 legs) at every session.

## 2. The world

### 2.1 Why 102 securities and not 30-40

[G p.9] (frozen as D32/D54) requires **at least 100 names total and 20 per leg, otherwise the rebalance is unavailable**.
An *available* rebalance is therefore impossible below 100 eligible names, and the required "unavailable month" needs
fewer: the world carries **102 securities, all in U**, and the eligible count is driven to exactly the boundary:

| decision | formation month | U | pre-exclusions | N | k | rebalance |
|---|---|---|---|---|---|---|
| D1 `2024-02-29` | 2024-02 | 102 | 0 | 102 | 20 | available |
| D2 `2024-03-28` | 2024-03 | 102 | 0 | 102 | 20 | available |
| D3 `2024-04-30` | 2024-04 | 102 | 4 (`PX01`, `PX02`, `PX03`: `price_band_straddles_5usd`; `W15`: `dollar_volume_window_incomplete`) | 98 | 19 | **unavailable** (`BELOW_MIN_TOTAL_NAMES`, `BELOW_MIN_LEG_NAMES`) |
| D4 `2024-05-31` | 2024-05 | 102 | 2 (`STL1`, `W15`: `dollar_volume_window_incomplete`) | 100 | 20 | available (the exact [G p.9] boundary: 100 passes) |

Sessions run over the **real NYSE calendar** from `2023-02-01` to `2024-06-28` (354 sessions; the closures are regenerated
from rules by both scripts and asserted against `00_inputs.yaml`). The window must reach back far enough for the momentum
signal of D1 (month-ends t-13..t-2 = 2023-02..2024-01) and forward to the end-of-sample close.

### 2.2 Families (every bar is derivable from these formulas; both scripts regenerate `bars.csv` from them and require equality)

- `close(s) = x_k + b/100` dollars, `x_k = P0 + s*k` (integer dollars, `k = 1` for 2023-02 ... `k = 17` for 2024-06),
  `b = (me(k) - j) mod 2` (`j` the session index, `me(k)` the last session of the month). The **month-end close is exactly
  `x_k`**, so the momentum signal of a no-dividend name is the ratio of two integers.
- `open(s) = close(s) - offset/100` (a constant per-security intraday offset, so **both legs are live**: the close-to-open
  leg and the open-to-close leg are never degenerate).
- `volume`: alternating parity (`even_j`, `odd_j`, consecutive rows differ so no 60-row window has a common divisor > 1:
  no false split signature); the split name uses the documented D41 signature (pre-split volumes even with gcd 2, 60+ rows
  on both sides, no step in the adjusted close).
- `dividend`: on the ex-date session, on the split-adjusted basis; empty = no event.
- overrides: an explicit close on one session; zero-OHLC rows (`0.00` = a MISSING quote, volume 0 -> `no_trade`).
- `raw(s) = the split-adjusted bar x the cumulative factor of that security's OWN accepted splits effective strictly after
  s` (D41/D45). The account ledger uses these raw prices (WP3 C02); the momentum uses the split-adjusted series (M02).

### 2.3 The accepted split (inside a holding month)

`W01` (a winner at every date, held from the 2024-03-01 open) has an accepted **2-for-1 split effective 2024-03-20**,
inside D1's holding month (March 2024) and inside segment 1's closes. The engine multiplies the share count by 2 and the
valuation reference price by 1/2 at the start of that session (C09): **equity is unchanged by the split**, the share count
doubles, and every later trade, mark and borrow accrual uses the post-split count. The adjusted bars have no step at
2024-03-20 (the split is neutral in the momentum signal, M02), and the raw (account) price halves there.

### 2.4 The dividend (inside a holding month)

`DV1` (a winner at every date, the strongest signal) pays **1.00 ex 2024-03-14**, inside D1's holding month. On the
ex-date the account credits `shares held at the previous close x 1.00` to cash at the session start, before the open and
before that session's execution (C07, P10). The dividend month (k14 = 2024-03) lies inside D3's and D4's momentum windows
and **outside** D1's (k1..k12) and D2's (k2..k13), so it changes DV1's signal at D4 only (`verify_oracle.py` checks
`TR_(t-2)/TR_(t-13) - 1` only where no dividend falls inside the window, because with a dividend inside the window the
product of the eleven monthly returns and the endpoint ratio legitimately differ by the dividend factor).

### 2.5 Every security and its state (all 101 are `ordinary_common`; all pass every screen unless stated)

| ids | role | state |
|---|---|---|
| `DV1` | dividend payer | winner at every date (position 1); 1.00 ex 2024-03-14 |
| `W01` | split carrier | winner at every date; 2-for-1 effective 2024-03-20 (held through it) |
| `W02`..`W14`, `W16`..`W18` | winner core (s=+5) | winners at every date |
| `W15` | stale-mark winner | winner at D1/D2 (held through April 2024); zero-OHLC rows (volume 0, `no_trade`) on **2024-04-08 and 2024-04-09**, inside D2's holding month and inside segment 1's closes: the held position is marked at its last valid close, flagged stale, with no trade and no price p&l (`price_used` = the 2024-04-05 close); it quotes again 2024-04-10. The two missing sessions make its D3 and D4 dollar-volume windows incomplete (excluded at D3 and D4), so it leaves the D4 re-entry |
| `XR_OUT` | D1 winner, out from D2 | winner at D1/D4, position 21 at D2: the ordinary exit at the 2024-04-01 open ([G p.9]) |
| `XR_IN` | D1 middle, winner from D2 | position 21 at D1 (its k13 close is overridden to 186.00), winner at D2, middle at D4 |
| `SPL1` | loser from D2 | out of the D1 loser leg (its k1 close is overridden to 60.00, which touches only D1's window); in the loser leg from D2 |
| `TRM1` | terminal name | loser at every date; last row 2024-06-12; terminal event effective 2024-06-13 (D76) |
| `L01`..`L17` | loser core (s=-5) | losers at every date |
| `STL1` | the D72 blocked exit | loser at every date; zero-OHLC row (volume 0, `no_trade`) on 2024-05-01, the flat execution session; quotes again 2024-05-02 (the retry); its missing session makes its D4 dollar-volume window incomplete (excluded at D4) |
| `XTRA` | D1-only loser | in the loser leg at D1, out at D2/D3 (with 21 s=-5 names the bottom 20 are the most negative), back in at D4, where `STL1` and `W15` are screen-excluded |
| `PX01`, `PX02`, `PX03` | D3 price straddles | flat 6.00 / 7.00 / 8.00 whose 2024-04-30 close is overridden to 5.00: band `[4.995, 5.005]` straddles $5 -> `price_band_straddles_5usd` at D3 only (D58) |
| `M01`..`M57` | middle names | signals of magnitude < 0.05; never in a leg; no events |

The account's **asset set** is the union of the leg memberships: the 42 names
`DV1, L01..L17, SPL1, STL1, TRM1, W01..W18, XR_IN, XR_OUT, XTRA`. The other 59 names never appear in a target.

### 2.6 Design intent (what each special name is for)

1. **Ordinary exits and entries at the next decision** ([G p.9]): at the 2024-04-01 open `XR_OUT` and `XTRA` leave the
   target (an ordinary order with costs) and `XR_IN` and `SPL1` enter; the 38 retained names are rebalanced back to equal
   weight against their **drifted** pre-trade weights ([G p.8], C06).
2. **The D68 stale mark inside a labelled segment**: `W15` (a D1/D2 winner, held) has no usable quote on 2024-04-08 and 2024-04-09, inside D2's holding month and inside segment 1: the position is marked at its **last valid close** and flagged `stale` at those closes, its price p&l is 0, no order exists (no execution session) and its shares are unchanged; it quotes again on 2024-04-10. Its two missing sessions make its D3 and D4 dollar-volume windows incomplete, which is why it is screen-excluded at D3 and leaves the D4 re-entry.
3. **The flat (unavailable) rebalance** (D63/D69): D3 has N = 98 < 100, so the target is all-zero and tagged
   `FLAT_UNAVAILABLE`; the account exits every position at the 2024-05-01 open with costs and holds cash.
4. **The D72 unfilled flat exit**: `STL1` has no usable quote at that open: its order is `blocked` (`no_trade`), the
   position is carried stale inside the flat period at its last valid close, the flat period is marked `not_fully_flat`
   with the residual exposure, and the exit is **retried at the 2024-05-02 open** (where it fills). The flat segment
   therefore holds a stale short at a close and carries `cost_scenario` (C27 rule 7); the account label is
   `[cost_scenario]` only (D73 U20).
5. **The D71 segment switch**: segment 1 (D1, D2 -> labelled), segment 2 (D3 -> flat), segment 3 (D4 -> labelled, since
   consecutive same-label targets form ONE segment, D73 U16). At the 2024-05-01 and 2024-06-03 executions the session is
   split into `prior_close_to_open` (the OLD segment, **no costs**) and `open_to_close` (the NEW segment, **its execution's
   costs and the close's borrow**). The retry session has no switch: both legs belong to the flat segment.
6. **The D76 terminal event**: `TRM1` (a D4 loser, so the affected position is a **short**) terminates in June; the runner
   supplies the event as RESOLVED with `proceeds = recovery_fraction x last valid close`; three account variants are run
   and reported side by side. Because the position is short, a LOWER recovery leaves the account with HIGHER equity
   (`rho = 0` is the best case for this name).
7. **The end-of-sample report** (D52): the account is NOT liquidated by any target; the 1x series ends at the 2024-06-28
   close with positions open, and the liquidation is reported separately in `06_boundary_attribution.yaml` with its
   candidate readings (see UNRESOLVED U-3).

## 3. The account path: conventions applied

Starting cash 1,000,000.00; `FUNDED_RESEARCH_PORTFOLIO` targets (each winner `+1/(2k)`, each loser `-1/(2k)`, gross 1, net 0,
cash weight 1; D52 checks gross and net exactly at every labelled target); one continuous account over the listed sessions
(C26); sizing on `E_pre` (the pre-trade equity at the open, before costs, C03); fills at the raw open (C02) with
`costs = cost_rate x sum |filled notional|` (C05); drifted pre-trade weights (C06); borrow `0.0025/252 x short notional at
the close` (C17, D49); the C19 ledger identity at every close (verified exactly); the C27 segment overlay (legs, segment
series, segment records, labels, `account_continuity`).

Cost scenarios (D49): 1x = 10 bp per side (the main series of `02_accounts.yaml`), 2x = 20 bp, 3x = 30 bp, each scaling the
**execution** cost only; the borrow rate is the single D49 value in every scenario (a reading: D49 evaluates the execution
cost at 1x/2x/3x and gives one borrow rate). A zero-cost, zero-borrow **gross counterpart** is published next to them and
labelled as what it is: a fixture counterfactual for the D49 sentence "gross results are always reported separately" — it
is NOT a D49 scenario and NOT the academic close-to-close path (that path is `tests/fixtures/hand/runner/05`).

## 4. D-case coverage

| required case | where |
|---|---|
| dividend inside a holding month (cash credited on the ex-date) | `DV1` 2024-03-14; 02 close 2024-03-14 (`cash_flow`), 06 corporate-action record |
| accepted split inside a holding month (share count changes, equity unchanged) | `W01` 2024-03-20; 02 close 2024-03-20 (shares x2, reference price /2, `equity_effect` 0) |
| stale-mark holding name that resumes (D68) | inside a labelled segment: `W15` on 2024-04-08/09 (marked at its last valid close, stale, no trade, resumes 2024-04-10); inside the flat period: `STL1` at the 2024-05-01 close, which quotes again 2024-05-02 |
| terminal event in a holding month, three D76 variants, affected weights | `TRM1` 2024-06-13; 04 (`variants`, `affected_weights`), 02 close 2024-06-13 |
| unfilled flat exit (D72) with `not_fully_flat` and the D77 key group | `STL1` at 2024-05-01; 03 (blocked order, residual exposure, retry, D77 group) |
| a name excluded at the next decision exits under the ordinary convention | `XR_OUT`, `XTRA` at the 2024-04-01 open; 02 execution + 01 legs |
| D71 boundary attribution | 06 `boundaries` (both switches) + 02 `segment_series`; the flat/retry attribution in 03 |
| 1x main series | 02 (every event) |
| 2x and 3x costed variants | 05 (`scenarios`, `scenario_isolation`) |
| borrow `0.0025/252` on actual short notional per session | every close of 02 (`short_notional`, `borrow_accrued`) |
| account labels carry only `cost_scenario` (U20) | 02 `account.labels`, 05 `labels` |
| gross and net series separate | 05 (`gross_reference_zero_costs_and_borrow` labelled separately) |
| no renormalization on unfilled trades | 02 flat execution: 39 filled orders, 1 blocked, the other orders keep their size (C13) |
| end-of-sample liquidation reported separately, never relabelled (D52) | 06 `end_of_sample` (no liquidation target, candidate readings listed) |
| segment tags (portfolio label vs `FLAT_UNAVAILABLE`), the merge rule, one label per account | 00 `decision_dates.segment_tag`, 01 per decision, 02 `segment_plan`, 03 |
| every D74/U26 situation kept out of the main world | 03 `raise_case_u26_a` and section 6 below |

## 5. Readings this fixture makes (nothing below is silently decided)

- **R1** `raw = adjusted x the security's own later split factors` (D41/D45) is applied to the account's prices; the
  momentum uses the adjusted series (M02). Both scripts implement this independently.
- **R2** The account's session list is every NYSE session from the D1 decision close (2024-02-29) to 2024-06-28. The
  fixture does NOT use a sparse session list, because the borrow rule is per listed session and a sparse list would
  under-accrue it.
- **R3** The price screen reads `high < 5 -> fail`, `low < 5 <= high -> straddles` (D45 "whole band at or above $5" /
  D58); a band whose low is exactly 5 passes (D59 P-W6).
- **R4** The dollar-volume window uses the split-adjusted close x the adjusted volume (D45 and the runner fixture's
  SCHEMA): it is split-invariant by construction.
- **R5** A flat target's weights are written as explicit zeros for the 42 account assets (C24).
- **R6** The D49 multipliers scale the execution cost only; borrow is unchanged in every scenario.
- **R7** The gross counterpart of the net series is the same trades with zero execution cost and zero borrow, labelled
  `gross_reference_zero_costs_and_borrow` (see UNRESOLVED U-2).
- **R8** The three recovery variants share ONE account path up to the close of 2024-06-12 (the event has not happened);
  02 holds that common path once and 04 holds the three divergent tails. No variant is a headline (D55/D76).
- **R9** `not_fully_flat` and `residual_exposure` are reported at every close inside the flat segment; after the retry
  fills, `not_fully_flat` is false and `residual_exposure` is null (C28 item 2).
- **R10** The D77 key group is emitted because the run contains a flat-exit retry (D77/B30).

## 6. UNRESOLVED / spec ambiguities (nothing below is decided; no agent may decide them)

- **U-1 (conventions U21, D73)** How labelled segments of one account are combined for Sharpe, drawdown and turnover, and
  how WP12 reports a factor with several labelled segments. This fixture reports each segment series on its own and makes
  no combined statistic.
- **U-2 (D49 "gross results are always reported separately")** No spec names an account-level GROSS series. The fixture
  publishes a zero-cost, zero-borrow counterpart labelled as a fixture counterfactual; a test must not treat it as a
  production path, and must not confuse it with the academic `ACADEMIC_CLOSE_TO_CLOSE_GROSS` path.
- **U-3 (conventions U23, D73; D52)** The **end-of-sample liquidation**: the fixture supplies no liquidation target and
  never folds a liquidation into segment 3. Three candidate readings are stated in `06_boundary_attribution.yaml`
  (`i_close_at_the_last_open_with_costs`, `ii_close_at_the_last_close_with_costs`, `iii_no_trade`), each with its own
  final equity, none selected. Until the orchestrator decides, spec law (`specs/wp3_design.md` 11.4) requires the engine to
  raise on the U23 family rather than choose; this file therefore fixtures the readings, not a value.
- **U-4 (corporate actions in or at a flat segment; conventions U23)** The main world keeps EVERY dividend, split and
  terminal event out of the flat window `[2024-05-01, 2024-06-03]` (the load-time `U23_CORPORATE_ACTION_IN_FLAT_SEGMENT`
  check covers `[flat execution, next segment's execution]` inclusive). A fixture for that combination is not written: the
  engine is required to raise on it, so it is left to the new-fixture work D73 asks for.
- **U-5 (D74/U26 (a)-(d))** The main world avoids all four: no decision executes at the retry session (2024-05-02), `STL1`
  quotes again there, there is no `fill_overrides` input, and no position stays stale to the end of the sample. Exactly ONE
  of the four is fixtured, as an explicit raise-assertion, because its error code is fixed in `specs/wp3_design.md` 11.4/11.6:
  `U26_NEW_DECISION_AT_PENDING_RETRY` (D74 a) in `03_flat_periods.yaml` `raise_case_u26_a`. The other three are not
  fixtured here (they need the same tiny-world approach and the same code names:
  `U26_EXIT_STILL_BLOCKED_AT_RETRY`, `U26_RETRY_AFTER_UNFILLED_OVERRIDE`, `U26_STALE_UNTIL_END_OF_SAMPLE`), and the main
  world must not exercise them.
- **U-6 (WP9 U-L2 / D65)** The proceeds of a resolved terminal event on REAL data have no evidence source; here the runner
  supplies them by construction (D76). Nothing about real proceeds is claimed.
- **U-7 (U-R12-style open case)** A ranked name without a usable formation close is unreachable in this world: every member
  of U has a usable quote on the decision session (the price screen reads it).
- **U-8** Whether a runner must publish the three recovery variants' *full* per-event tails (this fixture does) or only the
  affected weights and the final equities. The brief for this work package asks for the three account series; a runner test
  may consume the tails or only their endpoints.
- **U-9** The D72 retry loop beyond one session (an asset still blocked at the retry) is deliberately absent: it is D74 (b)
  and the engine must raise.
