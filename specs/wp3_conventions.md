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
