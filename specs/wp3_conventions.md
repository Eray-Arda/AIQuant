# WP3 accounting conventions (assumed by the hand fixtures)

Status: APPROVED v1 + v1.1 amendments (orchestrator decisions D18, D19 aligned to [G p.8]; user acknowledged 2026-10-04). v1: user signed off P1–P22 on 2026-10-04 (docs/decision_log.md D8); U1–U12 remain out of scope and must be rejected at runtime. v1.1 changes only C17 (label rule, optional input `borrow_data_provenance`), adds C23 (rejection `TERMINATED_WITHOUT_EVENT`) and the register rows P23 and P24; no numeric expected value of any v1 fixture changes (labels only). Author: `quant-fixture-author` (independent oracle role, [G p.34]).
Fixtures: `tests/fixtures/hand/wp3/` (schema in `SCHEMA.md` there). Plan: `docs/plan_phase0a.md`, WP3.

**Source key.** [G] = *AI Quant Phase 0A to Phase 1 Implementation Guide* (v1.0, 4 Oct 2026). `[G p.N]` is the printed
page number, which equals the PDF page index. [G] pages used: 7, 8, 9, 12, 17, 18, 19, 20, 33.
Every convention below is tagged either with the [G] provision that mandates it, or **PROPOSED DEFAULT — needs user
sign-off** where [G] is silent. A convention can be partly mandated and partly defaulted; each part is labelled.
Rule applied throughout: where [G] does not specify, nothing was guessed silently. The choice is stated here, and
anything that no fixture needs is listed under "Unspecified, not covered" at the end as a spec ambiguity.

Notation used in this file: asset i, session s. `O` and `C` are the raw open and close of the session. `q` is the signed
share count (negative = short). `K` is cash. `V_i` is the valuation price of asset i: the last valid close, on the split
basis of the current date (the "prior mark"). `E` is equity = K + sum_i q_i x price_i. `c` is the total cost rate.
`E_pre` is equity marked at the execution session's open before trading and before costs.

---

## C01 Event timeline per session

Mandated [G p.8, "A deterministic execution convention"]: at the last exchange close of month m, signals are computed from
information available at that close; target holdings are frozen; execution happens at the **next session's open
with costs**; positions are marked through time and at close / rebalance at the next scheduled execution. A separate
close-to-close gross academic path is a different, labelled path and is NOT part of this simulator.

Processing order inside one listed session `s` (this exact order is what the fixtures assume):

1. Corporate actions effective on `s`, applied at the start of the session, before any trade and before the open mark:
   splits (C09), then dividends going ex on `s` (C07), then terminal events (C11, C12).
   **PROPOSED DEFAULT — needs user sign-off** for the "start of session, before execution" placement and for the order
   split, dividend, terminal. [G p.8] fixes only that a split changes shares and that dividends and terminal events must
   be recorded. It gives no intra-session order.
2. Execution, only if `s` is the next listed session after a decision date `d` (C03): positions are marked at the open of
   `s` (pre-trade), orders are sized, fills happen at the open (C02), costs are charged (C05).
   The first listed session never executes, because no earlier decision exists. Every decision date must have a later
   listed session (fixture rule).
3. Close of `s`: positions marked at the close (C10 for missing quotes), borrow accrues (C17), equity and the period return
   are computed (C18), and the ledger identity holds (C19).

The decision uses only information available at the close of `d`: in the fixtures targets are given inputs keyed by decision
date and carry `decision_info_cutoff = "close of d"`. No target may depend on prices after that close. This is checked
by the later PIT tests (WP7 and WP9 to WP11), not by the accounting oracle.

## C02 Prices and the fill price

- Mandated [G p.8, "Corporate actions and identifiers"]: the ledger uses **contemporaneous raw prices**. A raw quote is the
  quote as it traded on that date, so pre-split dates keep pre-split levels and post-split dates carry post-split levels.
  Back-adjusted levels are not used.
- Mandated [G p.8]: execution occurs at the next session's open. So the fill price is the **raw open** of the execution
  session.
- [G p.18]: fee, half-spread and slippage are fractions of fill notional and are charged as costs (C05). If the fill price
  already includes spread or impact they are not deducted again. The fixtures use the plain open as the fill price, so
  there is no price slippage: all execution frictions are in the cost line.
- Each asset declares `price_basis`. **PROPOSED DEFAULT — needs user sign-off**: the account simulator accepts only
  `raw`. `dividend_adjusted` together with an explicit dividend is rejected (C08). Other non-raw cases are unspecified
  (see U6).

## C03 Targets, sizing and simultaneous fills

- Mandated [G p.8]: targets are frozen at the decision close and executed at the next open.
- Mandated [G p.9, "A security excluded at the next decision is exited under the ordinary execution convention"]: an asset
  absent from a decision's target map has target weight 0 and is exited through an ordinary order.
- Mandated [G p.19, "Unallocated weight remains cash"]: the target weights need not sum to 1 and the remainder is cash.
- Target weights are fractions of **E_pre**. This follows the shape of the [G p.18] traded-fraction formula
  `sum |target_weight - pretrade_weight|`, whose pre-trade weights are relative to pre-trade equity.
  **PROPOSED DEFAULT — needs user sign-off** for the exact base: pre-trade equity at the open, before costs. The target
  notional is `w_target x E_pre`, and costs are NOT added into the sizing equity (no fixed-point solution for post-cost
  weights). So post-trade weights differ from targets by the cost, and cash absorbs it.
- **PROPOSED DEFAULT — needs user sign-off**: all orders of a session fill simultaneously at the same open against the same
  `E_pre`. Sells and buys net in cash. There is no intra-open sequencing. The fixtures never let cash go negative on a
  long-only leg (U1).

## C04 Share quantities are fractional

**PROPOSED DEFAULT — needs user sign-off.** [G p.9] mentions an integer rule only for the allocation of names to quintile legs
("documented integer allocation rule"), and [G p.17] lot-size rounding is for the crypto contracts. [G] does not say whether
the equity account trades whole shares. The accounting simulator uses exact fractional share quantities
`q_target = w_target x E_pre / O`, with no lot size, no rounding and no minimum notional. Prices in the fixtures are chosen
from {2,5}-smooth numbers at execution opens, so every share count and every amount in the fixtures is an exact finite decimal.
The portfolio-formation integer rule (WP8 item (a)) is separate and unaffected.

## C05 Cost model

Mandated [G p.18, "Charge actual traded notional"]: for each fill, `fee + half-spread + slippage` as fractions of fill notional.
So `cost = c x sum_i |filled notional_i|` with `c = fee + half_spread + slippage`, every filled leg (buy or sell, long or short) is
charged on its absolute notional, and the cost reduces **cash** ([G p.8] "with costs"). Funding is a separate realised cash
flow ([G p.18]). It is zero here except borrow (C17).

- The numbers used in the fixtures (fee 5 bp, half-spread 2 bp, slippage 3 bp, total 10 bp) are the **illustrative** example of
  [G p.18] ("These are illustrative assumptions, not a venue fee quote"). They are NOT a project cost scenario. [G] gives no
  equity cost numbers (plan WP8 item (d)). Fixture 10 uses all-zero costs.
- **PROPOSED DEFAULT — needs user sign-off**: no cost is charged on corporate actions, on terminal events (they are not
  trades) or on unfilled and blocked orders (zero filled notional).

## C06 Drifted pre-trade weights and turnover

Mandated [G p.8]: holdings drift between rebalances. If yesterday's weights were `w` and today's asset returns are `r`, the
pre-trade weights are `w_i (1 + r_i)` divided by the updated portfolio equity, with **cash and short liabilities included**. Turnover
is charged against these drifted weights, not against yesterday's targets. "A constant 20% target can still require a trade
after price moves." Mandated [G p.18]: traded fraction `= sum_i |target_weight_i - pretrade_weight_i|`.

In the fixtures:

- `pre-trade weight_i = q_i x price_i / E_pre`, where `price_i` is the open (or the last valid close if the quote is missing, see
  C10), and `cash weight = K / E_pre`. The weights, with cash, sum to 1. Short market values are negative.
- Equivalence checked in fixture 08: this equals `w_i (1 + r_i) / (sum_j w_j (1 + r_j) + w_cash)`, with `w` the weights at the previous
  close mark and `r_i = O_i / C_prev_i - 1`.
- `turnover_intended = sum_i |target_i - pretrade_i|` over assets (cash excluded) and
  `turnover_realized = traded_notional / E_pre`. They are equal when every order fills. If an order is unfilled or blocked (C13)
  only the realised one reflects actual trading.
  **PROPOSED DEFAULT — needs user sign-off** for reporting both numbers and for `traded_notional = sum |filled notional|`
  (gross, both sides).

## C07 Cash dividend

- Mandated [G p.8]: for an unadjusted price P and dividend D, the one-period total return with an unchanged share count is
  `(P_end + D)/P_start - 1`. So cash is credited to a long holder, and by the same identity a short holder pays D per share
  (cash debited): the position's total return is the negative of the asset's. Never use a dividend-adjusted price and add
  the dividend again (C08).
- **PROPOSED DEFAULT — needs user sign-off** (timing and entitlement, which [G] does not fix):
  (a) the dividend is recognised on the **ex-date**, not on the pay-date, as a cash flow at the start of the ex-date session, before the
  open mark and before that session's execution;
  (b) the entitled share count is the shares held at the **previous close** (negative for shorts). A buyer at the ex-date open
  receives nothing, and a seller at the ex-date open still receives the dividend. Fixture 05 tests the buyer case with SEC_B;
  (c) `cash_flow = entitled shares x amount_per_share`, with no withholding tax and no reinvestment, and the cash earns nothing
  (C16);
  (d) the raw ex-date quotes already reflect the price drop, because they are the as-traded raw prices.
- Verified identity (fixtures 05, 05b): over the ex-date session with an unchanged share count, the account return equals
  `weight at prior close x ((C_end + D)/V_prev - 1)`, because the rest of the account is cash.

## C08 Double-counted dividend: rejection

Mandated [G p.8]: "Alternatively, use a vendor total-return series whose methodology has been verified. Never use a
dividend-adjusted return and add the same dividend again." Rule used by fixture 13: an asset whose declared `price_basis` is
not `raw` (here `dividend_adjusted`) combined with an explicit dividend event for the same asset makes the **whole run be
rejected before any event is produced**. No partial run. No silent drop of the dividend.
**PROPOSED DEFAULT — needs user sign-off**: the error code name `DOUBLE_COUNTED_DIVIDEND`. (The plan's WP3 test says
"rejected or flagged"; the fixture asserts rejection.)

## C09 Split

Mandated [G p.8]: "A split requires the corresponding change in shares"; equity is unchanged (plan WP3 test: a split changes the
share count, not equity).

- `shares_after = shares_before x ratio` (`ratio` = new shares per old share, so 2 means 2-for-1), and the valuation reference price
  becomes `V / ratio` so that `q x V` is unchanged. This also holds for short positions.
- **PROPOSED DEFAULT — needs user sign-off**: the split is effective at the start of `effective_date`, before dividends and trading.
  Raw quotes from `effective_date` on are on the post-split basis, and earlier raw quotes stay unadjusted (C02). The split
  reference price is used to measure price p&l (C19). Cash in lieu of fractional shares: none (C04). Integer ratios only in the
  fixtures (U9).

## C10 Missing quote and the stale-position policy

[G p.9]: "missing tradability invokes the explicit stale-position policy." [G p.7]: a missing value is never zero and carries a
reason code (`pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown`).
[G] does not state what the explicit stale-position policy is. Everything below is
**PROPOSED DEFAULT — needs user sign-off**:

1. A quote is missing when both open and close are null, with a `missing_reason` from the [G p.7] list. Half-missing
   quotes are not supported (U2). A `terminated` quote is additionally subject to C23 (v1.1): it needs a matching terminal event.
2. A position without a quote is carried at the **last valid (split-adjusted) close** and flagged `stale: true` on each pre-trade and close row. The row
   records `missing_reason` and `last_valid_session`. The stale value is never 0.
3. **No trade is possible** in that asset that session. A needed order is `blocked` with `reason_code` equal to the quote's missing reason,
   and the shares do not change (C13).
4. Equity, E_pre and the sizing of other assets include the stale value, with the same last-valid price.
5. Price p&l on a stale session is 0. Borrow on a stale short accrues on the stale notional (C17).
6. No maximum stale age is applied in the fixtures (U3).

## C11 Terminal event with known proceeds

Mandated [G p.8, "Terminated securities"]: do not drop a position, or liquidate at a conveniently chosen last price without evidence; record
the terminal event, available proceeds and timing. Mechanics are **PROPOSED DEFAULT — needs user sign-off**: on the
`effective_date` the position is closed by the event at the documented `proceeds_per_share`, credited as cash at the start of that session
(before any trading). Shares go to 0. No trading cost is charged. The realised p&l versus the last valid close
(`q x (proceeds - V_prev)`) is a price p&l item of the session (C19). There is no later quote (`missing_reason: terminated`) and no
later trading. Only `proceeds_date == effective_date` is modelled (U4).

## C12 Terminal event with unknown proceeds: alternative scenarios

Mandated [G p.8]: "Where proceeds cannot be reconstructed, show alternative conservative loss/recovery scenarios and affected portfolio
weights. A material unresolved terminal exposure blocks a claim of investment-grade equity performance, even if the engine's arithmetic is correct."
Mechanics are **PROPOSED DEFAULT — needs user sign-off**: the position is retained with `status: UNRESOLVED_TERMINAL`, nothing is credited, and no
headline equity is produced (`equity: null`, reason `terminated`). The input lists `recovery_scenarios`, fractions of the last valid close.
The fixture uses `0.0` (total loss) and `0.5`. **The value 0.5 is an arbitrary documented alternative, not a project estimate**, and the full list
must be fixed in `calibration_spec.yaml`. For each scenario the ledger gives position value, equity, period return
and ledger identity. It also reports the exposure at the last valid price (`q x V`). No rebalance after the event is in the fixtures because
sizing equity would depend on the scenario (U4).

## C13 Unfilled and blocked trades

Mandated [G p.9]: "Cash left by an unfilled trade stays cash. Renormalizing other positions instantly can hide capacity and missing-data problems."
[G p.17]: a rejected or partial order changes realised holdings; the intended weights are not substituted in the next return calculation.
In the fixtures an order that does not fill leaves shares unchanged, charges no cost, stays recorded with a `reason_code`, and does **not** change any other order's
size (they are sized from the same `E_pre`). Returns use the shares actually held. Two kinds, **PROPOSED DEFAULT — needs user sign-off**:
`unfilled` (quote exists; the input `fill_overrides` says no fill; all-or-nothing, no partial fills, U8) and `blocked` (no quote, C10).
The reason code used for a venue non-fill is `no_trade` (the nearest member of the [G p.7] list). There is no automatic retry. Only the targets of the next decision matter.


**v1.2 amendment (decision D52, user sign-off 2026-10-05):** a labelled scenario must satisfy its label at EVERY target, in exact arithmetic: `FUNDED_RESEARCH_PORTFOLIO` gross 1 and net 0, `ECONOMIC_FACTOR_SPREAD` gross 2 AND net 0; a flat (all-zero) target inside a labelled scenario is rejected (`PORTFOLIO_LABEL_EXPOSURE_MISMATCH`); an end-of-sample liquidation is reported separately. No v1 fixture value changes (fixtures 09 and 10 satisfy the rule).

## C14 Funded research portfolio

Mandated [G p.9]: allocate +0.5 and -0.5 of starting equity to the two legs: gross exposure 1, about zero net exposure. Return contribution
`0.5 (R_high - R_low)` before costs, financing and cash treatment. Keep one denominator for Sharpe, drawdown and turnover.
In fixture 09, "starting equity" is the pre-trade equity at the entry, the exposure ratios use it as the single denominator, and
`R` is measured from the fill (open) to the close of the entry session. The check `ledger return + costs / previous equity = 0.5 (R_high - R_low)` is part of the fixture. Short proceeds go to cash (C16).

## C15 Economic factor spread

Mandated [G p.9]: unit long portfolio minus unit short portfolio, gross exposure 2, return `R_high - R_low`; displayed as a spread, not as a deployable account return.
Fixture 10 reproduces it in the account simulator with +1.0 / -1.0 of `E_pre`, zero costs and zero borrow, over the first holding period only. Cash
is unchanged because the short proceeds fund the long. Cross-check: spread return = 2 x funded return before costs (fixture 09 on identical market data). After the first
period the legs drift, the account return is no longer `R_high - R_low` of the new day's moves, and the fixture says so. The two portfolio labels are never merged
(`FUNDED_RESEARCH_PORTFOLIO` / `ECONOMIC_FACTOR_SPREAD`). Both fixtures hold a short at the close, so since v1.1 they also carry `cost_scenario` (C17).

## C16 Short mechanics and cash

**PROPOSED DEFAULT — needs user sign-off** ([G p.8] says "short borrow, financing and cash/rebate conventions" are required for net diagnostics but gives
none): negative share counts are allowed. Short sale proceeds are credited to cash at the fill. No margin requirement and no leverage limit are modelled. Cash earns nothing
(`cash_rate_daily` must be 0) and short proceeds earn no rebate. A short's market value is negative in the equity. Dividends on shorts are debited (C07).
Following the spirit of [G p.17] (test long and short books separately before combining them), 05b and 11 are short-only and 09, 10 and 08 are long/short.

## C17 Short borrow cost: accrual and label (label rule amended in v1.1, decision D19)

Mandated [G p.8]: "Accrue borrow cost on actual short notional using the declared daily rate. If historical borrow availability and fees are absent, label the result a cost
scenario, not an executable net equity strategy."
**PROPOSED DEFAULT — needs user sign-off** (the exact notional and calendar):
- one accrual per **listed session**, at the **close**, on `sum over short positions of |q| x price_used` where `q` is the share count held after that session's execution and `price_used` is the
  close of that session (the last valid close if stale). It is the overnight-loan notional the position carries at the close;
- `borrow = borrow_rate_daily x short_notional`, debited from cash before equity is computed. No accrual on a position that is covered at that session's open. A position opened at the open accrues for that session;
- weekends and holidays are not accrued as extra days (calendar-day accrual is an alternative, U7);
- no hard-to-borrow premium, no rebate.

**Label rule (v1.1 amendment, orchestrator decision D19 per [G p.8]; pending user acknowledgement; replaces the v1 sentence "the result carries `labels: [cost_scenario]`", which attached the label to fixture 11 only).**
- Optional input field `borrow_data_provenance` (string). Absent or `null` means: no evidence of historical borrow availability and fees. A non-empty string means the scenario declares its provenance
  (the engine does not interpret or validate the content).
- A result is labelled `cost_scenario` **if and only if** (a) at least one close of the run holds a short position (some `q < 0` after that session's execution, including a stale short), AND
  (b) `borrow_data_provenance` is absent or `null`.
- "Holds a short" is judged on the **realised holdings at a close**, not on targets: a negative target that never fills, or a short opened and covered at the same open, gives no short at any close
  and no label. A long-only scenario gets no `cost_scenario` label, whatever its `borrow_rate_daily`.
- A non-zero `borrow_rate_daily` without provenance is a declared scenario rate, not evidence: the label still applies. A non-zero or zero rate with provenance and a short does NOT get the label.
  The label is independent of the rate value.
- The result `labels` is the union of the label set {`cost_scenario` if the rule holds, `portfolio_label` if declared (C14, C15)}, written as a list **sorted ascending in code-point (ASCII) order**.
  Upper-case codes sort before lower-case ones, so the only multi-label orders in the fixtures are `["ECONOMIC_FACTOR_SPREAD", "cost_scenario"]` and `["FUNDED_RESEARCH_PORTFOLIO", "cost_scenario"]`.
  A result without any label has `labels: []` (the `labels` key may be absent in a fixture file, which means the same).
- A rejected run (C08, C23) produces no result and therefore no labels.
- Fixtures: label `cost_scenario` is expected in 05b, 08, 09, 10, 11 (each holds a short at a close and declares no provenance); 11b declares provenance and has `labels: []`; fixtures with no short at any close are unlabelled.
The prior-close notional and calendar-day accrual are possible alternatives and are NOT used.

## C18 Account return

Mandated [G p.20]: "Account returns use end equity divided by prior equity minus one, adjusted for external deposits/withdrawals. Store price P&L, funding and costs alongside that
total." Used as `period_return = E_close / E_prev_close - 1` per listed session, where for the first session `E_prev` = starting cash. There are no external flows in the fixtures. The return includes costs, borrow
and dividends. [G p.20]: the components are stored next to it (`ledger_identity`).

## C19 Ledger identity (equity analogue of [G p.17])

[G p.17] states for a linear contract: "Mark-to-market account change equals the sum of all cash flows plus the change in unrealized P&L. Reconciliation must hold at every event to the ledger's
rounding tolerance." For equities the identity is **PROPOSED DEFAULT — needs user sign-off** as stated here, evaluated at each session close:

`E_close - E_prev_close = dividends - costs - borrow + price_pnl`

with `dividends` signed (debits for shorts), and
`price_pnl = sum_i [ q_before_i x (O_i - V_prev_i) + q_after_i x (C_i - O_i) ]` for a session with execution, `sum_i q_i x (C_i - V_prev_i)` without one, plus `q x (proceeds - V_prev)` for a known-proceeds terminal event
(and the scenario analogue for C12). A stale or missing-quote asset contributes 0. `V_prev` is split-adjusted when a split happened. Buying or selling
at the open exchanges cash for shares at the open price and is not a cash flow. In the fixtures `price_pnl` is computed from shares and prices only, so
`residual = 0` is a real cross-check on equity. Besides, every event satisfies `E = K + sum q_i x price_i`, and every post-trade equity equals pre-trade equity minus costs.

## C20 Numeric conventions

Mandated [G p.12]: absolute tolerance **1e-10** for small Float64 fixtures. [G p.7]: a Decimal or checked-precision final ledger. Fixture values are exact decimals whenever the exact
value has a finite decimal expansion. Otherwise the value is rounded to 15 significant digits and carries `rounded: true` plus the exact fraction in `exact_fraction`.
A Decimal engine compares such values within 1e-10 too. Currency is USD only. Returns are decimals (0.05 means 5 percent). Converting vendor percent files to decimals exactly once ([G p.12]) is a WP5 concern, not an accounting one.

## C21 Session list is explicit

**PROPOSED DEFAULT — needs user sign-off**: the simulator iterates over exactly the `sessions` supplied in the input, and "next session" means the next listed one. It does not consult the NYSE
calendar (that is WP2). Fixtures 02, 03 and 08 list the month-end decision session and the next session, and skip the days between, to keep hand arithmetic small: the
period return is then defined between the two listed sessions. All dates are verified 2024 NYSE sessions (weekday, none of 2024-01-01, 01-15, 02-19, 03-29, 05-27, 06-19, 07-04, 09-02, 11-28, 12-25).
The month-end sessions used are 2024-01-31, 2024-02-29 and the following first sessions 2024-02-01 and 2024-03-01.

## C22 Missing is never zero

Mandated [G p.7]: do not encode missing values as zero; every missing value carries a reason code. In the fixtures a missing quote is `null` with `missing_reason`, a missing
price in a stale row is the last valid price, and a null without a reason is a schema error. The reason codes used are `no_trade` (06, 12) and `terminated` (07, 07b).

## C23 Terminated quote without a terminal event: rejection (v1.1, orchestrator decision D18, review finding M1)

Mandated [G p.8, "Terminated securities"]: "Do not drop a position when its data end or liquidate at a conveniently chosen last price without evidence. Record the terminal event, available
proceeds and timing." A quote marked `missing_reason: terminated` is not evidence of proceeds. Rule (**PROPOSED DEFAULT — needs user sign-off** for the exact trigger and the code name):
- Let asset `a` have a quote with `missing_reason: "terminated"` at listed session `s`. If the input has NO `terminal_events` entry for `a` with `effective_date <= s` (an entry with a later date does not
  match), and `a` is **held** at the previous close (non-zero shares) or **targeted** with a non-zero target weight in the decision executing at `s`, the whole run is **rejected** with error code
  `TERMINATED_WITHOUT_EVENT` before any event is produced (same rejection form as C08: `events: []`, no partial run). The error message names the asset and the word "terminated".
- A matching entry with known proceeds is C11, with unknown proceeds C12. A terminated quote for an asset that is neither held nor targeted at `s` (and not part of a trade) is not rejected by this rule.
- The C10 stale-carry policy therefore never applies to the reason `terminated` for a held or targeted asset: terminated positions are never silently carried at the last close and never silently dropped.
- Fixtures: 14 (held case), 14b (targeted case, no position); counterparts with evidence: 07 and 07b.

---

## PROPOSED DEFAULT register (requires user sign-off before the engines are built against these fixtures)

| # | Default | Convention | Fixtures affected |
|---|---------|-----------|------------------|
| P1 | Intra-session order: corporate actions (split, dividend, terminal) at the start of the session, then execution at the open, then close marks | C01 | 04, 05, 05b, 07, 07b |
| P2 | Fill price = raw open, no price slippage (frictions only in the cost line) | C02 | all with trades |
| P3 | Only `raw` price basis accepted by the account simulator | C02, C08 | 13 |
| P4 | Targets are fractions of pre-trade, pre-cost equity at the open; sizing does not include costs | C03 | all with trades |
| P5 | All fills of a session simultaneous at the open against the same E_pre, sells and buys netted | C03 | 03, 05, 06, 08, 12 |
| P6 | Fractional share quantities, no lot size | C04 | all with trades |
| P7 | No cost on corporate actions, terminal events, unfilled or blocked orders; cost applies to gross absolute filled notional both sides | C05 | 05, 06, 07, 12 |
| P8 | Fixture cost rates are the illustrative [G p.18] example (10 bp), not a project cost scenario | C05 | all except 10 |
| P9 | Report both `turnover_intended` and `turnover_realized` | C06 | all executions |
| P10 | Dividend recognised on the ex-date at session start, entitlement = shares held at the previous close, no withholding, no reinvestment | C07 | 05, 05b |
| P11 | Error code name `DOUBLE_COUNTED_DIVIDEND`, whole-run rejection before any event | C08 | 13 |
| P12 | Split effective at session start, valuation reference price divided by ratio, no cash in lieu | C09 | 04 |
| P13 | Stale-position policy: carry at last valid close, flag, no trade, reason code retained, no maximum age | C10 | 06 |
| P14 | Terminal event with known proceeds: cash at session start on the effective date, shares to 0, no cost, realised p&l through price p&l | C11 | 07 |
| P15 | Terminal event with unknown proceeds: position retained, no headline equity, scenario list from input (0.0 and 0.5 in the fixture) | C12 | 07b |
| P16 | Unfilled (input override) vs blocked (no quote), all-or-nothing, `no_trade` reason, no retry | C13 | 06, 12 |
| P17 | Funded portfolio denominator = pre-trade equity at entry; R measured fill-to-close | C14 | 09 |
| P18 | Economic spread reproduced as +1/-1 of E_pre with zero costs, first period only | C15 | 10 |
| P19 | Shorts: proceeds to cash at fill, no margin limit, no interest on cash, no rebate | C16 | 05b, 08, 09, 10, 11 |
| P20 | Borrow: one accrual per listed session at close on `|q| x close` of the post-execution short, rate per listed session | C17 | 11, 11b |
| P21 | Ledger identity form `dE = dividends - costs - borrow + price_pnl` with the stated `price_pnl` | C19 | all |
| P22 | The simulator iterates the supplied session list (sparse allowed), decision to next listed session | C21 | 02, 03, 08 |
| P23 | (v1.1, D19) `cost_scenario` label iff a short is held at some close AND `borrow_data_provenance` is absent/null; optional string input `borrow_data_provenance`; labels sorted in code-point order | C17 | 05b, 08, 09, 10, 11, 11b |
| P24 | (v1.1, D18) Held or targeted asset with a `terminated` quote and no matching terminal event: whole-run rejection `TERMINATED_WITHOUT_EVENT` | C23 | 14, 14b |

## Unspecified, not covered by any fixture (spec ambiguities to escalate, not guessed)

- **U1** Behaviour when costs or purchases would make cash negative (long-only leverage, margin, financing). Fixtures stay non-negative.
- **U2** A half-missing quote (open present, close missing, or the reverse).
- **U3** Maximum stale age or forced-exit rule for stale positions.
- **U4** Proceeds paid after the terminal date, partial or contingent proceeds, the choice of recovery fractions for the calibration spec, and rebalancing after an unresolved terminal event.
- **U5** Split and dividend on the same day (is the dividend per pre-split or post-split share), pay-date based dividends, withholding tax, stock, special and in-kind dividends, spin-offs.
- **U6** A non-raw (vendor total-return or split-adjusted) price series without explicit dividends used in the account ledger.
- **U7** Calendar-day borrow accrual, hard-to-borrow fees, rebates on short proceeds, interest on cash.
- **U8** Partial fills, liquidity caps, retry of unfilled orders. [G p.18] participation caps are crypto-scope.
- **U9** Reverse splits, fractional split ratios, cash in lieu.
- **U10** External deposits and withdrawals ([G p.20] mentions them; the fixtures have none).
- **U11** Equity cost scenarios (plan WP8 item (d)); the fixture rates are only illustrative.
- **U12** Gross vs net leverage caps (the [G p.19] 1.0x gross cap is a risk constraint for the research portfolio, not an accounting rule; fixture 10 deliberately has gross 2 as the economic spread).
- **U13** (v1.1) An invalid `borrow_data_provenance` (not a string, or an empty or whitespace-only string): the fixtures use only absent, `null` and a non-empty string. The runtime must reject other values explicitly; the error code is not fixed. Also open: whether a provenance string should ever be validated against a catalogue of borrow-data sources (the engine currently treats it as an opaque declaration).
- **U14** (v1.1) A `terminated` quote for an asset that is neither held nor targeted and has no terminal event (not rejected by C23, not covered by a fixture).

---

## v1.3 amendment (D69): segment tags

Status: **APPROVED v1.3** (user decisions D71, D72, D73, 2026-10-05, on top of D69). D71 fixes the boundary convention (U17, U18), D72 the unfilled flat exit (U22, fixture 18) and D73 approves the remaining readings as a set (U15, U16, U19, U20, U24, U25). Still UNRESOLVED and out of scope until WP12 or new fixtures: U21 and U23 (see the end of this section). Written by `quant-fixture-author`. The hand fixtures `tests/fixtures/hand/wp3/15_*`, `15b_*`, `16a_*`, `16b_*`, `16c_*`, `17_*` and `18_*` are derived against it (`conventions_version: "1.3-DRAFT"` remains the literal marker string inside those files and the verifier; the fixtures are frozen by `MANIFEST.sha256`). Existing fixtures 01 to 14b, their expected values, their manifest lines and the golden hash are untouched.

Sources: D69 (account path = ONE continuous engine account per factor and label; each target carries a segment tag, either the portfolio label with the strict D52 check per target or `FLAT_UNAVAILABLE`, an all-zero target exited at the next session open with costs; reporting splits the series into labelled segments and flat periods; a flat period is never relabelled); D63 (unavailable rebalance on the account path: positions closed at the next open with costs, held as cash, reported as a separate "flat (unavailable)" period outside the labelled portfolio); D52 (strict labels, gross 1 / 2 and net 0 at every target); D8 (unspecified cases raise); D49 (cost scenario); [G p.8] (execution at the next open with costs; borrow on actual short notional at the declared daily rate; cost-scenario label when borrow availability and fees are absent); [G p.9] (two portfolio conventions never one label; "a security excluded at the next decision is exited under the ordinary execution convention"; "cash left by an unfilled trade stays cash"); [G p.12] (failed results are kept; tolerance 1e-10 for fixtures); D68 and C10 (stale carry of a position without a quote); D71, D72, D73 (above).

### C24 Input schema extension (segment tags)

- `targets[].segment` (string, optional per file, see segmented mode). Allowed values: `FUNDED_RESEARCH_PORTFOLIO`, `ECONOMIC_FACTOR_SPREAD` (labelled segment targets) and `FLAT_UNAVAILABLE` (flat target). Source: D69.
- `targets[].portfolio_label` (string or `null`, optional). On a labelled target it may repeat the segment value (same string) and is redundant; on a `FLAT_UNAVAILABLE` target it must be absent or `null`. D73 (U24): this key is the encoding of "a flat segment carrying a portfolio label" that D69 forbids (rejection C25 rule 3).
- **Segmented mode**: a scenario is segmented if and only if at least one target has a `segment` key. In segmented mode every target must have one (C25 rule 1). A scenario with no `segment` key anywhere is unsegmented and follows v1 to v1.2 exactly (strict D52 labels from the scenario-level `portfolio_label`, flat target rejected inside a labelled scenario, v1.1 labels). Fixture 17 is the regression for this.
- Scenario-level `portfolio_label` under segments is FORBIDDEN (D73, U15): the label of a labelled segment comes from its targets' `segment` tag, and a segmented scenario that also sets `inputs.portfolio_label` is rejected with an explicit error. The fixtures never set it. (The error code is an engineering name, not fixtured.)
- One account carries one portfolio label: all labelled segment tags of a scenario are equal (D69, "one continuous engine account per factor and label"; a second label is a second account). Rule 7 of C25. D73 (U25): mixed labels are rejected.
- Everything else in the input (`sessions`, `cost_rate`, `borrow_rate_daily`, `borrow_data_provenance`, `fill_overrides`, ...) is unchanged. `weights` of a flat target are written out as explicit zeros for every asset; an asset missing from a map keeps its C03 meaning (target 0).

### C25 Validation (whole-run rejection before any event)

Same rejection form as C08 and C23: no event of any type is produced (not even `initial`), `events: []`, no partial run, no relabelling. Checked at load, in target order; a run is rejected with the code of the FIRST violation found, where within one target the order below applies (D73, U24: code names and check order approved; the order is not exercised by a fixture because each fixture holds exactly one violation). Gross and net are computed in exact arithmetic (`Fraction`) on the weights of the target, never with a tolerance (D52).

| # | Rule | Code | Fixture |
|---|------|------|---------|
| 1 | A target without `segment` in a segmented scenario | `SEGMENT_TAG_MISSING` | none |
| 2 | `segment` not one of the three allowed values | `SEGMENT_TAG_UNKNOWN` | none |
| 3 | A `FLAT_UNAVAILABLE` target that carries a portfolio label (`portfolio_label` present and not `null`): a flat period is never relabelled (D69) | `FLAT_SEGMENT_CARRIES_LABEL` | 16c |
| 4 | A `FLAT_UNAVAILABLE` target with any non-zero weight: a flat target is all-zero (D63, D69) | `FLAT_SEGMENT_NONZERO_TARGET` | 16b |
| 5 | A labelled target whose `portfolio_label`, if present, differs from its `segment` | `SEGMENT_LABEL_CONFLICT` | none |
| 6 | A labelled target that fails its label strictly (D52): `FUNDED_RESEARCH_PORTFOLIO` gross 1 and net 0, `ECONOMIC_FACTOR_SPREAD` gross 2 and net 0. This applies to EVERY labelled target, including re-entries after a flat segment. An all-zero target tagged with a portfolio label has gross 0 and is rejected here: a flat exit must be tagged `FLAT_UNAVAILABLE` | `PORTFOLIO_LABEL_EXPOSURE_MISMATCH` (existing D52 code) | 16a |
| 7 | More than one distinct portfolio label among the labelled segment tags (reported after the per-target rules) | `SEGMENT_LABEL_MIXED` | none |

The error message names the decision date of the violating target and the tag (and for rule 6 the word `net` or `gross`; for rule 4 the asset). Rejections 3, 4 and 6 are fixtured so that exactly one violation exists in each file; the labelled targets before and after the violating one are valid (16a checks the re-entry target, so the per-target nature of D52 is tested).

### C26 Execution, costs, borrow and cash inside a segmented account

- **One continuous account**: a single ledger runs through all segments. Segment tags do not reset cash, holdings or equity; the events (C01 order, C03 sizing on `E_pre`, C05 costs, C06 turnover, C18 return, C19 identity) are exactly those of an unsegmented scenario with the same targets. The tag changes only the validation (C25) and the reporting (C27). Therefore holdings, cash, traded notional, costs, borrow and equity of fixtures 15 and 15b are the values an UNLABELLED v1.1 account (no scenario-level `portfolio_label`, so no D52 check and no rejection of the all-zero target) produces for the same weights (the all-zero target is an ordinary target with weight 0).
- **Exit of a flat target** (D63, D69, [G p.9] "exited under the ordinary execution convention"): the all-zero target decided at the close of `d` is executed at the open of the next listed session like any target: every position is sold or covered at that open at the raw open price (C02) and the cost `c x sum |filled notional|` (C05) is charged on the absolute notional of every closing leg, long or short. The fixtures use the illustrative 10 bp of [G p.18] (C05, P8); the project scenarios are D49 (10, 20, 30 bp).
- **Re-entry**: the first labelled target after a flat segment is sized on the pre-trade equity `E_pre` at the re-entry open (C03), which at that moment is cash only (entry has no drift). Entry costs are charged as in C05.
- **Cash**: during a flat segment the account holds cash only. Cash earns nothing and short proceeds earn no rebate (C16, `cash_rate_daily` must be 0). Equity is therefore constant from the exit trade to the re-entry open, apart from the exit costs. The flat close-to-close return of a fully flat close is a genuine 0 (an exact zero from an account that holds only cash), not a missing value (C22). The academic path treats an unavailable rebalance as MISSING, never zero (D63); the two statements are about different paths and never mix.
- **Borrow** (C17, unchanged): one accrual per listed session at the close on `sum over shorts |q| x close`, with `q` the shares held after that session's execution, rate `borrow_rate_daily` per listed session. Borrow therefore accrues only at closes where a short exists: no accrual at the close of the session whose open covers the short (fixture 15b, 2024-02-05), none at any close of the flat segment, and accrual resumes at the close of the re-entry session (fixture 15b, 2024-02-07). The fixture rates (0.0002 in 15, 0.0004 in 15b per listed session) are illustrative fixture inputs chosen for hand arithmetic, not calibration values; the project rate is D49's 0.0025/252.
- **Labels of borrow**: the `cost_scenario` rule of C17 is unchanged and is applied per segment and to the whole account (C27).
- An exit order that does not fill (no usable quote, C10 / C13) is C28 (D72): fixture 18. Fixtures 15 and 15b always fill the exit.

### C27 Reporting split into labelled segments and flat periods

The continuous account series of C18 (one close event, one `period_return` per listed session) is unchanged and complete. The segment split is an overlay with these rules (D69, with D71 and D73 where marked):

1. **Segment**: a maximal run of consecutive targets with the same `segment` tag is ONE segment (labelled or flat). Segments are numbered 1, 2, ... in order. (Merge rule approved in D73, U16.)
2. **Boundaries** (D69): a segment runs from the OPEN of the session in which its first target executes to the open of the session in which the next segment's first target executes. A flat period therefore runs from the execution of the flat target to the execution of the next labelled target; the last segment runs to the final close of the run. A decision close does not start a segment; the execution does.
3. **Legs** (D71, U18): the account return of a session with an execution (after a decision, or a C28 retry) is the chain of two observations: `prior_close_to_open` (previous close to the pre-trade open mark; belongs to the segment in force BEFORE the execution; no costs) and `open_to_close` (from `E_pre`, the pre-trade equity at the open and before costs, to the close; belongs to the segment whose target is executed; it is net of that execution's costs and of the close's borrow). A session without execution is one observation `prior_close_to_close` of the segment in force. For every session the product of `(1 + observation return)` equals `1 + period_return` of C18, and the product of `(1 + segment return)` over all segments equals `E_final / E_first_start` (continuity, checked in the fixtures).
4. **Segment series**: each close event carries `segment_series.observations`, each with `segment_id`, `tag`, `labels`, `leg`, `start_equity`, `end_equity`, `return` (`end / start - 1`) and `cumulative_return_in_segment` (`end_equity / E_segment_start - 1`, where `E_segment_start` is `E_pre` at the opening execution), plus `costs_charged_at_open` and `borrow_accrued_at_close` on the `open_to_close` and `prior_close_to_close` legs. A segment record (`expected.segments`) holds `segment_id`, `tag`, `labels`, `opened_by_decision_date`, `opened_at_session_open`, `closed_at_open_of_session` (`null` for the last), `close_sessions`, `start_equity`, `end_equity`, `return`, `costs_total`, `borrow_total`, `short_held_at_a_close`.
5. **Costs** (D71, U17): the costs of an execution belong to the segment whose target is executed, so the exit costs reduce the first observation of the flat period and the entry costs reduce the first observation of the re-entered labelled segment. The previous labelled segment ends at the pre-trade mark `E_pre` of the exit.
6. **Before the first execution** (D73, U19; a flat first target is allowed: nothing to exit, zero traded, zero cost, a flat segment from the first execution): closes before the first execution belong to no segment (`segment_series: null`, `segment_series_reason: "pre_first_execution"`), and the `prior_close_to_open` leg of the first execution session is unowned (`unowned_pre_open_leg`, return exactly 0, cash only).
7. **Labels** (builds on C17 and D52): the labels of a segment are the ascending code-point sorted union of {its portfolio label, for a labelled segment} and {`cost_scenario`, iff at least one CLOSE of that segment holds a short (shares below 0 after that session's execution) and `borrow_data_provenance` is absent or `null`}. A segment's closes are the closes from its opening execution session through the session before the next segment's execution session. A flat segment never has a portfolio label. When its exit filled completely (fixtures 15, 15b) it has no short at any close and its labels are `[]`; when the exit is blocked (C28, fixture 18) a residual stale short is held at a close of the flat segment and the same rule gives it `cost_scenario` (no provenance declared). The label rule is unchanged and judged on realised holdings. A flat period is never relabelled (D69), and the tag `FLAT_UNAVAILABLE` is not a portfolio label.
8. **Account-level `labels`** in a segmented result (D73, U20): only `cost_scenario`, iff some close of the whole run holds a short and no provenance is declared (the existing C17 rule); never a portfolio label, because the account contains flat periods. This is what the verifier's inherited label check derives when the scenario has no scenario-level `portfolio_label`.
9. **Not defined here** (U21, still UNRESOLVED): statistics (Sharpe, drawdown, turnover denominators, [G p.9] "keep one denominator") across several labelled segments of one account, and whether flat observations are skipped or shown. This amendment fixes only the split; each segment series is reported on its own.
10. Failed results stay in the registry ([G p.12]); a rejected run (C25) produces no result and no labels.

### C28 Unfilled FLAT_UNAVAILABLE exit (D72, fixture 18)

Mandated by D72 (user sign-off 2026-10-05) on [G p.8, 9], D68 and D69. A flat target is executed like any target (C26), but its exit order for an asset may not fill: the asset has no usable quote at the execution open (C10, order `blocked` with the quote's `missing_reason`, C13), or an input `fill_overrides` entry says `unfilled` (C13). Then:

1. **Stale carry**: the position is NOT dropped and not liquidated at a chosen price. It stays held, carried at its last valid close (split-adjusted) and flagged `stale: true` (D68, C10), inside the flat period. Equity, `E_pre` and sizing include the stale value (C10 item 4); price p&l of the stale asset is 0 until it quotes again (C10 item 5); borrow keeps accruing on the stale short notional at every close where it is held (C10 item 5, C17). A fill of the other assets of the flat target (for example the long leg) is unaffected (C13: nothing is renormalised).
2. **Marker and residual exposure**: the flat period is marked `not_fully_flat` (segment record `not_fully_flat: true` with `residual_exposure_closes`, and `flat_period_status.not_fully_flat` at each close event of the flat segment). At every close that still holds a position the residual exposure is reported in `flat_period_status.residual_exposure`: the positions (shares, `price_used`, `stale`, market value), `gross` and `net` in USD and `gross_over_equity`, `net_over_equity` (market values divided by the close equity). At a fully flat close `not_fully_flat` is false and `residual_exposure` is `null`. The segment tag stays `FLAT_UNAVAILABLE` and the period is never relabelled (D69).
3. **Retry**: the exit is retried at the next listed session open. The retry is an `execution` event with `execution_kind: "retry"`, `retry_of_execution_session` (the attempt that did not complete), the SAME `decision_date` and `decision_info_cutoff` as the flat decision (no new information), the flat weights as target, normal fills at the raw open and costs `c x sum |filled notional|` (C05). If an asset still does not fill, it is retried at the following session open again, until it fills (**the repetition is the natural reading of D72 and is not fixtured**, see U26). `flat_exit: {complete, blocked_assets, retry_at_next_session_open}` is reported on every execution of a flat target.
4. **Segment attribution** (D71): the retry is an execution of the flat target, so its costs and its `open_to_close` leg belong to the flat segment; the `prior_close_to_open` leg of the retry session also belongs to the flat segment, because no segment switch happens. The realised price effect of closing the residual position at the retry open versus its stale carry value is part of the flat period's return (fixture 18: the stale short carried at 49 is covered at 40). The flat period ends at the open of the next labelled execution as before (C27 rule 2).
5. Labels follow C27 rule 7 (a stale short at a flat close gives the flat segment `cost_scenario` when no provenance is declared).

Fixture 18: sessions 2024-01-31 to 2024-02-09; SEC_B (the short leg, -10 shares) has no quote on 2024-02-05, the execution session of the flat decision of 2024-02-02, so only SEC_A is sold; SEC_B is carried at 49 stale with borrow 0.0004 x 490 accrued at that close; the retry at the 2024-02-06 open covers SEC_B at 40 with 10 bp costs; the labelled re-entry executes at the 2024-02-08 open (decision 2024-02-07, no decision shares an open with the retry).

### v1.3 register (approved: D71, D72, D73)

| # | Rule | Convention | Fixtures | Decision |
|---|------|-----------|----------|----------|
| P25 | Segmented mode iff any target has `segment`; then every target must; scenario-level `portfolio_label` forbidden; one label per account | C24, C25 | 15, 15b, 16a to 16c | D73 (U15, U25) |
| P26 | Rejection codes `FLAT_SEGMENT_CARRIES_LABEL`, `FLAT_SEGMENT_NONZERO_TARGET`, `SEGMENT_TAG_MISSING`, `SEGMENT_TAG_UNKNOWN`, `SEGMENT_LABEL_CONFLICT`, `SEGMENT_LABEL_MIXED`, `PORTFOLIO_LABEL_EXPOSURE_MISMATCH` (D52); check order of C25; per-target `portfolio_label` as the flat-label encoding | C25 | 16a, 16b, 16c | D73 (U24) |
| P27 | Segment = maximal run of equal tags (consecutive same-label targets are one segment); boundary = open of the execution session; last segment ends at the final close | C27 | 15, 15b, 18 | D73 (U16), D69 |
| P28 | Execution session at a segment switch split into `prior_close_to_open` (old segment, no costs) and `open_to_close` (new segment, base `E_pre`); legs chain to the session return | C27 | 15, 15b, 18 | D71 (U18) |
| P29 | Costs of an execution belong to the segment whose target is executed | C27 | 15, 15b, 18 | D71 (U17) |
| P30 | Closes before the first execution belong to no segment; a flat first target is allowed; account-level labels carry only `cost_scenario` | C27 | 15, 15b, 18 | D73 (U19, U20) |
| P31 | Unfilled flat exit: stale carry inside the flat period, `not_fully_flat` marker with residual exposure, retry at the next session open | C28 | 18 | D72 (U22) |

### UNRESOLVED (v1.3)

U15, U16, U17, U18, U19, U20, U22, U24 and U25 of the draft are DECIDED (D71, D72, D73) and are now the rules above. Open items:

- **U21** How labelled segments of one account are combined for Sharpe, drawdown and turnover (single denominator, skipping or showing the flat observations), and how WP12 reports a factor with several labelled segments. Not defined; segments are reported separately. Stays UNRESOLVED until WP12 (D73).
- **U23** Corporate actions and terminal events (C07, C09, C11, C12) in a flat segment or at the exit session, and the end-of-sample liquidation inside the last segment (D52: reported separately, never relabelled): their interaction with segments is not fixtured. The ledger rules (C07 to C12) are unchanged. Stays UNRESOLVED until new fixtures exist (D73); until then the engine must raise on such a combination rather than choose. This includes a dividend or split on a stale residual position held in a flat period (fixture 18 has none).
- **U26** (new, raised while deriving fixture 18; not covered by D72) Details of the retry that D72 leaves open: (a) a NEW decision whose execution open coincides with a pending retry (the fixture avoids it; the engine must raise until decided; candidate reading: the newer decision's target governs); (b) an asset that is still blocked at the retry (candidate reading: retried at every following open until filled); (c) the retry after an `unfilled` input override (C13) rather than a missing quote: the rule above covers it in words but fixture 18 uses a missing quote only; (d) a position that stays stale until the end of the sample.

---

## v1.4 amendment (D112): U5 same-day split and dividend resolved

Status: **APPROVED** by controller decision D112 (recorded in `docs/decision_log.md` by the orchestrator; found on real data: a SimFin id with a 2-for-1 split AND a 1.00 dividend on 2024-06-18). This amendment APPENDS to the file; it does not rewrite the v1, v1.1, v1.2 or v1.3 text above. The engine change that implements it was verified against the frozen fixture `tests/fixtures/hand/wp3/19_same_day_split_and_dividend.yaml` (its expectation, `SCHEMA.md` section 10 there, and the independent oracle `verify_derivations.py` were authored first, under D112).

### C29 Same-day split and dividend (U5, resolved)

Verbatim resolution (controller, D112): **the split applies FIRST (share count x F, price / F) and the same-day dividend — which the vendor stores on the split-adjusted (post-split) basis (D45: "Dividend is rounded to cents after split adjustment"; D56: "dividends summed on the post-split basis") — is paid per POST-SPLIT share on the post-split count.**

The exact processing, inside the C01 step-1 order (splits, then dividends):

1. **Split first** (C09, unchanged): `shares_after = shares_before x F`; the valuation reference price becomes `V/F`, so `q x V` is unchanged and the split moves no equity. It applies to longs and shorts alike.
2. **Dividend on the post-split count** (C07, with the entitlement read after step 1): the entitled count is the shares held at the previous close on the split-adjusted basis (fixture 19: 30 pre-split shares become 60, and the dividend is 60 x 1.00 = 60.00 for the long; -75 become -150, and the short pays -150 x 1.00 = -150.00). The per-share amount is the vendor's post-split amount, exactly as stored; it is never restated again by the engine.
3. **Day total return on the adjusted basis**: `(P_end + D_post)/(P_pre/F) - 1`, identically `(F x P_end + F x D_post)/P_pre - 1` in pre-split units (`F x D_post` is the dividend per PRE-split share). D112's day-formula shorthand `(P_pre/F + D_post)/P_pre - 1` is read with the same denominator `(P_pre/F)` on both sides, as its own consistency requirement with the holding-period formula `(P_end + sum D)/P_start - 1` [G p.8] demands: dividing a post-split numerator by the pre-split price mixes bases and is not a return. Fixture 19 pins both bases of the same return; they agree identically.
4. **Marks and ledger**: the event day marks against the split-adjusted prior mark (C09/C19 already state `V_prev` is split-adjusted), so the event-day `price_pnl` is measured from `V/F`; the C19 identity `dE = dividends - costs - borrow + price_pnl` holds unchanged. Fixture 19: equity 10112 -> 9962, `price_pnl` SEC_A = 60 x (51 - 52) = -60, dividends 60 - 150 = -90, residual 0.
5. **Nothing else changes**: C10 (missing quotes, stale carry, `price_used` on the current split basis), C13 (fills), C19 (identity) and C20 (tolerance/format) are untouched. The event day may be a formation close with no execution; targets and the formation/execution boundary are unaffected (fixture 19: decision at the 2024-06-18 close, execution at the 2024-06-20 open).

### What this replaces, and what still raises

- The loader raise `U5_SPLIT_AND_DIVIDEND_SAME_DAY` is REPLACED by the semantics above; the code is removed from `engine/errors.py`. A run with a same-day split and dividend now produces events instead of being rejected.
- The **other U5 limbs stay out of scope and keep raising explicitly**: pay-date-based dividends, withholding tax, stock, special and in-kind dividends, and spin-offs (`U5_DIVIDEND_VARIANT`, key-level rejections). Reverse splits, fractional split ratios and cash in lieu still raise `U9_REVERSE_OR_FRACTIONAL_SPLIT`. [G p.8] fixes only that a split changes the share count (not equity) and that a dividend is never added to an already dividend-adjusted series.
- **Fixtures 01 to 18 are unaffected**: no expected value, event, label or golden hash of an existing fixture changes (the LEGACY-18 overall hash is unchanged). Fixtures 15-18 keep their v1.3 text untouched. Fixture 19 is the new frozen expectation of this resolution (U5 row of the list above is superseded for its first limb only).

### v1.4 register

| # | Rule | Convention | Fixtures | Decision |
|---|------|-----------|----------|----------|
| P32 | Same-day split and dividend: split first (shares x F, price / F), dividend per POST-SPLIT share on the post-split count at the vendor's post-split amount; day return on the adjusted basis; other U5/U9 limbs still raise | C29 (C01 step 1, C07, C09, C19) | 19 | D112 |

---

## v1.5 amendment (D123): U23 zero-position flat-segment corporate actions resolved

Status: **APPROVED** by controller decision D123 (recorded in `docs/decision_log.md` by the orchestrator; fixtures `tests/fixtures/hand/wp3_u23/19_*` and `19b_*`, commit aff3af4, oracle ALL AGREE and manifest-checked; controller re-run). This amendment APPENDS to the file; it does not rewrite the v1, v1.1, v1.2, v1.3 or v1.4 text above. It implements what the v1.3 U23 text called "new fixtures" and narrows that item to its still-open half. The engine change that implements it is verified against the frozen fixtures in `tests/integration/test_wp3_u23_fixtures.py` and `tests/unit/engine/test_v13_segments.py`.

### C30 Flat-segment corporate actions (U23, resolved for the zero position and the interior case)

Verbatim resolution of the ratified halves (controller, D123(a)(b)): **a corporate action with a zero position across the event is RECORDED, never skipped, and economically inert; the decision-to-fill interior case is NOT inert and its effects belong to the OLD segment's `prior_close_to_open` leg.**

The processing, inside the C01 step-1 order (splits, then dividends, then terminal events):

1. **Zero position - recorded, never skipped** (D123(a), fixture 19). The event is emitted exactly as SCHEMA.md section 4.2 and fixtures 04/05 require ("An event is emitted for every input dividend, also when `entitled_shares = 0`"). The unchanged ledger rules give exact zeros: C07(b) entitlement is the shares at the previous close, so C07(c) `cash_flow = 0 x amount = 0`; C09 `shares_after = 0 x ratio = 0` and `V_after = V / ratio`, so the mark IS rebased and reported while `q x V` stays 0; C11 proceeds are `0 x proceeds_per_share = 0` for a RESOLVED terminal event. These are genuine exact zeros from a zero quantity (C26's reading for a flat close's zero return), so no [G p.7] reason code attaches to the amount. The account series equals the no-event series elementwise (the fixture's `u23_no_event_twin`). The engines record the disposition `recorded_inert_zero_position` next to the event - the fixture author's PROPOSED engineering name (D123(a), user review pending; not a fixtured value). The event day is the flat segment's execution session, a session inside the flat window, or a session before the first execution (C27 rule 6: no segment, and the pre-open leg is the unowned one).
2. **Decision-to-fill interior case - the OLD segment's pre-open leg** (D123(b), fixture 19b). At the flat segment's execution session the account is flat only BY THE CLOSE: the position at the previous close is still held when the corporate actions apply (C01 order: session start, before the open), so the entitlement is judged there (C07(b), "a seller at the ex-date open still receives the dividend") and a split rebases the position BEFORE the exit fill (C09). Both effects land in the cash and the marks before the open, i.e. in the OLD labelled segment's `prior_close_to_open` leg (D71, specs/wp3_design.md 11.4); the flat segment's own return is only its exit cost (19b: pre-open leg 1119 -> 1164 credited to segment 1, flat leg `-1.105 / 1164`).
3. **What still raises.** A HELD position that the flat exit does not take to zero - the **stale residual** half, D123(d): a dividend or split on a position held in a flat period (fixture 18 has none; the P31 unfilled flat exit is its shape) - raises `U23_CORPORATE_ACTION_IN_FLAT_SEGMENT` at run time, with the session, and the account publishes no partial series. So does a RESOLVED terminal event on a held position in the window (neither 19/19b nor any other fixture reads it) and an UNRESOLVED terminal event in a segmented run (`U23_UNRESOLVED_TERMINAL_IN_SEGMENTED_RUN`, unchanged: C12 removes the single headline equity the C27 legs need, even at zero shares).

The window that U23 talks about is D77's: from a flat segment's execution session through the execution session of the next segment, inclusive (the end of the sample for the last one). The raise is no longer decided at load for dividends, splits and resolved terminals, because the disposition depends on the REALISED position at the event, which the inputs alone do not determine; the engines decide it at run time by the three cases above (D123(c)(d)). Terminal events keep their load-time check ONLY through the `U23_UNRESOLVED_TERMINAL_IN_SEGMENTED_RUN` rule above.

### What this changes, and what it does not

- The load-time blanket rejection of dividends/splits in a flat window (`specs/wp3_design.md` 11.4, D77) is REPLACED by C30; the code `U23_CORPORATE_ACTION_IN_FLAT_SEGMENT` remains, now raised by the engines at run time for the unresolved halves, and `U23_UNRESOLVED_TERMINAL_IN_SEGMENTED_RUN` is unchanged.
- The v1.3 U23 item is narrowed: resolved for the zero position (all corporate-action kinds) and for the decision-to-fill interior case (dividends and splits); **still UNRESOLVED** for the stale-residual position, which needs its own fixture before any change.
- **Fixtures 01-18 and the whole v1.3/v1.4 set are unaffected**: no event, expected value, label or golden hash of an existing fixture changes; the account report gains one account-level block (`corporate_action_dispositions`, the count of each disposition; the name is D123(a)'s proposed default).
- The D80-style data-level precounts of the flat months keep counting these events (D123 sub-ratification): the account path is what changes.

### v1.5 register

| # | Rule | Convention | Fixtures | Decision |
|---|------|-----------|----------|----------|
| P33 | Flat-segment corporate actions: a zero position is recorded and economically inert (flow/share effects exactly 0, the split's mark rebase still reported; resolved terminal proceeds 0); the decision-to-fill interior case lands in the OLD segment's `prior_close_to_open` leg; a held stale residual and a held/unresolved terminal still raise | C30 (C07, C09, C11, C12, C27 rule 3, D71) | 19, 19b | D123 |
