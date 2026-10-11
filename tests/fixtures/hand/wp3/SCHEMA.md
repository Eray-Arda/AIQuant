# WP3 hand-fixture schema (`schema_version: 1`; conventions v1 + v1.1 amendments D18, D19, pending user acknowledgement)

Purpose: a builder can implement a loader and a comparison harness for the files in this directory without guessing.
Accounting rules are in `specs/wp3_conventions.md` (conventions `C01` to `C23`). This file defines the data layout only.

Files: `NN_name.yaml` (one scenario each: `01` to `14`, plus `05b`, `07b`, `11b` and `14b`), `verify_derivations.py` (independent self-check, stdlib + PyYAML),
`MANIFEST.sha256` (SHA-256 of each fixture, to detect accidental edits). Fixtures are generated once and must not be edited by hand.
A fixture changes only through a documented re-derivation by `quant-fixture-author` (see `docs/decision_log.md` rules in the plan).

## 1. Encoding rules

- UTF-8 YAML 1.1, safe subset only: mappings, sequences, strings, booleans, `null`, numbers. No anchors, tags or timestamps.
- **Dates and times are quoted strings** `"YYYY-MM-DD"` (do not let the loader build `date` objects). All dates are 2024 NYSE sessions.
- **Numbers** are plain decimal literals, never in exponent form: integers (`1000`) or decimals (`0.0495`, `-13.26`). Load them as exact decimals
  (`Decimal(text)` or `Fraction(text)`) for exact comparison. `yaml.safe_load` turns them into Python floats, which is acceptable only when
  comparing with the tolerance in section 6. `verify_derivations.py` shows an exact-`Fraction` loader.
- **Computed quantities** (everything in `expected` that the engine must reproduce, except the plain echo fields listed below) are mappings
  `{value: <number>, derivation: "<string>"}`. Rounded ones add `rounded: true` and `exact_fraction: "<p>/<q>"`.
  - `derivation` has the form `<expression> = <result>`. The expression uses only numbers, `+ - * / ( )` and `abs( )`. Text in `[square brackets]`
    inside the expression is a label naming the earlier quantity the number came from (it is ignored when evaluating). A negative number substituted from an earlier
    quantity is written in parentheses. Evaluate the expression with exact fractions and it must equal `value`.
  - Rounded values (`rounded: true`): the exact result is not a finite decimal. `value` is the exact result rounded (half-even) to **15 significant digits**; the
    derivation ends `= <rounded value> (rounded to 15 s.f.; exact p/q)`, and `exact_fraction` repeats `p/q`, so a Decimal or Fraction engine can compare against the exact number.
  - Everything else is exact: the decimal in `value` is the exact result.
- **Plain echo fields** (a number written without derivation because it is an input echoed for readability): `ratio_new_shares_per_old`,
  `amount_per_share`, `proceeds_per_share`, `recovery_fraction`, `target_weight`, `fill_price`, `close_price`, `price_used`, `valuation_price`,
  `valuation_price_before`, `last_valid_price`, `price_start`, `price_end`, `dividend_per_share`. The verifier checks the open/close/fill echoes against `inputs`.
  (`valuation_price_after` in a split event and `scenarios.*.position_value` etc. are computed and carry derivations.)
- Missing data is `null` plus a reason code, never `0` ([G p.7]).
- Key order inside mappings is not significant. Event order inside `expected.events` is significant.

## 2. Top-level keys

| key | type | meaning |
|---|---|---|
| `schema_version` | int | always `1` |
| `scenario` | string | equals the file name without `.yaml` |
| `description` | string | what the scenario shows and why |
| `guide_refs` | list of string | `"G p.N"` references to the Implementation Guide pages |
| `conventions_used` | list of string | ids `C01`..`C23` from `specs/wp3_conventions.md` |
| `labels` | list of string, optional (absent = `[]`) | result labels the engine must output with the result: `cost_scenario`, `FUNDED_RESEARCH_PORTFOLIO`, `ECONOMIC_FACTOR_SPREAD`. See "Label rule and order" below. A rejected run has none |
| `inputs` | mapping | everything the engine receives (section 3) |
| `expected` | mapping | what the engine must produce (sections 4 and 5) |

### Label rule and order (v1.1, conventions C17, decision D19)

- `labels` = union of {`cost_scenario` if the rule below holds} and {`inputs.portfolio_label` if present}.
- `cost_scenario` is present **iff** (a) some close event of the run holds a short position (`shares < 0` after that session's execution; judged on realised holdings, not on targets) **and**
  (b) `inputs.borrow_data_provenance` is absent or `null`. The value of `borrow_rate_daily` does not matter: a non-zero rate without provenance is a declared scenario rate, not evidence, and still
  gives the label. Long-only scenarios never get it.
- **Order: ascending code-point (ASCII) order**, i.e. a plain `sorted(labels)`. Upper-case codes sort before lower-case: `["FUNDED_RESEARCH_PORTFOLIO", "cost_scenario"]`,
  `["ECONOMIC_FACTOR_SPREAD", "cost_scenario"]`. Compared as an ordered list (section 6).
- Expected labels per fixture: `cost_scenario` alone in 05b, 08, 11; the two-element lists above in 09 and 10; `[]` in 11b (declares provenance) and in every fixture with no short at any close
  (01, 02, 03, 04, 05, 06, 07, 07b, 12; 13, 14, 14b are rejected).

## 3. `inputs`

| key | type | meaning |
|---|---|---|
| `currency` | string | `"USD"` only |
| `starting_cash` | number | cash before the first session; equity before the first session |
| `cost_rate` | `{fee, half_spread, slippage, total}` | fractions of filled notional; `total = fee + half_spread + slippage` is the rate charged (C05) |
| `borrow_rate_daily` | number | daily borrow rate per listed session on short notional (C17); 0 when unused |
| `borrow_data_provenance` | string or `null`, optional (v1.1) | declared provenance of historical borrow availability and fees. Absent or `null` = no evidence (the `cost_scenario` rule applies if a short is held at a close). A non-empty string = provenance declared, no `cost_scenario` label (11b uses an opaque fixture string; the engine does not interpret it). Fixture 11 sets it explicitly to `null`; every other fixture omits it. Any other value is unspecified (U13) |
| `cash_rate_daily` | number | must be 0 (C16) |
| `portfolio_label` | string, optional | `FUNDED_RESEARCH_PORTFOLIO` or `ECONOMIC_FACTOR_SPREAD` (09, 10) |
| `assets` | list of `{id, price_basis}` | `id` like `SEC_A` (fictional). `price_basis` is `raw` or `dividend_adjusted` (C02, C08) |
| `sessions` | list of `{date, quotes}` | ordered, strictly increasing. `quotes` maps asset id to `{open, close}` of raw prices, or to `{open: null, close: null, missing_reason: <code>}` for a missing quote. The list is exactly the session calendar of the run (C21): sparse lists are allowed |
| `dividends` | list of `{asset, ex_date, amount_per_share}` | cash dividend per share, ex-date session (C07) |
| `splits` | list of `{asset, effective_date, ratio_new_shares_per_old}` | e.g. `2` for 2-for-1 (C09) |
| `terminal_events` | list of `{asset, effective_date, proceeds_per_share, recovery_scenarios}` | `proceeds_per_share` a number (known, C11) or `null` (unknown, C12); `recovery_scenarios` is `[]` when known, otherwise a list of fractions of the last valid close such as `[0.0, 0.5]` |
| `targets` | list of `{decision_date, weights}` | `decision_date` is a listed session; the targets are decided at its close and executed at the open of the **next listed session** (C01). `weights` maps asset id to target weight of pre-trade equity (negative = short); an asset not listed has target 0 (C03). Every decision date must have a later listed session |
| `fill_overrides` | list of `{session, asset, status, reason_code}` | `status: unfilled`: the order of that asset in that execution session does not fill although a quote exists (C13) |

Missing quote reason codes used: `no_trade`, `terminated` ([G p.7] list). Every listed session has a `quotes` entry for every asset.

## 4. `expected` with `outcome: "ok"`

| key | type | meaning |
|---|---|---|
| `tolerance_abs` | number | `0.0000000001` (1e-10, [G p.12]) |
| `outcome` | string | `"ok"` |
| `events` | list | ordered events, each with `seq` = its index (`0`..), `type`, and `session` (except `initial`) |

Event order: `initial` first; then, for each listed session in order, zero or more `corporate_action` events (split, then dividend(s), then terminal), then
one `execution` event if the session follows a decision date, then exactly one `close` event. An `execution` event exists for every such session even if nothing trades.

Notation: **node** = `{value, derivation}` (with `rounded`/`exact_fraction` when rounded). Signs: shares and market values of shorts are negative.

### 4.1 `initial`
`cash` node, `equity` node (both equal `starting_cash`), `positions: {asset: {shares: node}}` (all 0).

### 4.2 `corporate_action`
Common: `subtype`, `session`, `asset`. Snapshots (`positions`) are valued at the **prior marks** (last valid close, split-adjusted), not at the session's
open, because the open mark has not happened yet. Each `positions` entry is `{shares: node, valuation_price: echo-or-null, market_value: node}`.

- `subtype: split`: `ratio_new_shares_per_old` (echo), `shares_before`, `shares_after`, `valuation_price_before` (echo), `valuation_price_after` (= before / ratio),
  `positions`, `cash`, `equity`, `equity_change_vs_prior_close` (must be 0).
- `subtype: dividend`: `amount_per_share` (echo), `entitled_shares` (shares held at the previous close), `cash_flow` (= entitled x amount; negative for shorts), `cash_before`,
  `cash_after`, `positions`, `equity_at_prior_marks`. An event is emitted for every input dividend, also when `entitled_shares = 0` (flow 0).
- `subtype: terminal_resolved`: `reason_code: "terminated"`, `proceeds_per_share` (echo), `last_valid_price` (echo), `shares_before`, `shares_after` (0), `proceeds` (= shares x
  proceeds per share, credited as cash), `realized_pnl_vs_last_valid_price` (= shares x (proceeds - last valid price)), `cash_after`, `positions`, `equity`.
- `subtype: terminal_unresolved`: `reason_code: "terminated"`, `status: "UNRESOLVED_TERMINAL"`, `proceeds_per_share: null`, `last_valid_price` (echo), `shares_retained`,
  `unresolved_exposure_at_last_valid_price` (= shares x last valid price), `cash`, `other_positions` (valued at prior marks, same entry shape), and
  `scenarios: {"recovery_<f>": {recovery_fraction, position_value, realized_pnl_vs_last_valid_price, equity_at_prior_marks}}` where `<f>` is the fraction written as in the input (`0.0`, `0.5`).

### 4.3 `execution`
| key | meaning |
|---|---|
| `decision_date` | the previous listed session; `decision_info_cutoff` is the string `"close of <decision_date>"` |
| `pre_trade` | `{cash, positions, cash_weight, equity}`. `positions[a] = {shares, market_value, weight, valuation_price, price_source, stale}`. Valuation at the **open** (`price_source: "open"`), or at the last valid close if there is no quote (`"last_valid_close_stale"`, `stale: true` when shares are held). `equity = cash + sum market_value` (= `E_pre`). `weight = market_value / equity`, `cash_weight = cash / equity`; weights sum to 1 (C06) |
| `orders` | map asset id to the order record below, for every asset that is live (not unresolved-terminal) |
| `traded_notional` | `sum_a |filled_signed_notional_a|` (C05, C06) |
| `turnover_realized` | `traded_notional / pre_trade.equity` |
| `turnover_intended` | `sum_a |target_weight_a - pre_trade weight_a|` over assets (cash excluded, [G p.18]); equals `turnover_realized` when every order fills |
| `costs` | `cost_rate.total x traded_notional`; deducted from cash |
| `post_trade` | `{cash, positions, equity}`; `positions[a] = {shares, market_value}` at the same valuation prices as `pre_trade`. `cash = pre cash - sum filled_signed_notional - costs`; `equity = pre_trade.equity - costs` |
| `exposure` | optional `{gross, net}` = `sum |post market value| / pre_trade.equity` and `sum post market value / pre_trade.equity` (09, 10) |
| `drift_formula_check` | optional (08): recomputes the pre-trade weights from `weights_at_prior_close`, `return_prior_close_to_open`, `grown_weights`, `updated_equity_factor`; `pretrade_weights` and `pretrade_weight_cash` must equal the directly computed weights |
| `target_unchanged_since_previous_decision` | optional bool (08): the target equals the previous decision's yet `traded_notional > 0` |

Order record (`orders[a]`):
`target_weight` (echo), `target_notional` (`target_weight x pre_trade.equity`), `target_shares` (`target_notional / open`, or `null` when no quote), `intended_shares_delta`
(`target_shares - pre shares`, or `null`), `fill_price` (echo of the open, or `null`), `fill_status`, `reason_code`, `filled_shares_delta`, `filled_signed_notional`
(`filled_shares_delta x open`; **positive = buy = cash out**, negative = sell).
`fill_status` is one of `filled`, `no_order` (target already met, including 0 vs 0), `unfilled` (quote present, input override, `reason_code` = the override's), `blocked`
(no quote and an order would be needed, `reason_code` = the quote's `missing_reason`). For `unfilled` and `blocked`, `filled_shares_delta = filled_signed_notional = 0`.

### 4.4 `close`
| key | meaning |
|---|---|
| `positions[a]` | `{shares, close_price, price_used, stale, market_value}` plus, only when the quote is missing, `missing_reason` and `last_valid_session` (date string or `null`). `close_price` is the raw close (`null` if missing); `price_used` is the close, or the last valid close when stale (`null` if the asset was never priced); `stale` is true only for a missing quote on a non-zero position; `market_value = shares x price_used` |
| `short_notional` | `sum over shorts |shares| x price_used` |
| `borrow_accrual` | `borrow_rate_daily x short_notional` (C17) |
| `cash` | cash after the borrow accrual |
| `previous_equity` | equity at the previous close, or `starting_cash` for the first session |
| `equity` | `cash + sum market_value` |
| `period_return` | `equity / previous_equity - 1` |
| `ledger_identity` | `{equity_change, dividends, costs, borrow, price_pnl, price_pnl_by_asset, residual}` with `equity_change = equity - previous_equity`; `dividends` the signed dividend cash flows of the session; `costs` the execution costs of the session; `borrow` the accrual; `price_pnl` computed independently from shares and prices (C19); `residual = equity_change - (dividends - costs - borrow + price_pnl)` and must be 0 |
| `research_identity` | optional (09): `R_high`, `R_low` (open-to-close returns of the long and short legs), `funded_return_before_costs = 0.5 (R_high - R_low)`, `ledger_return_before_costs = period_return + costs / previous_equity`; the last two must be equal |
| `economic_spread_identity` | optional (10): `R_high`, `R_low`, `spread_return = R_high - R_low` (must equal `period_return`), the 09 funded return on the same data and `spread_over_funded_ratio` (must be 2) |
| `dividend_total_return_check` | optional (05, 05b): `asset_total_return = (price_end + dividend)/price_start - 1`, `weight_at_prior_close`, `contribution_to_period_return = weight x total return`, which must equal `period_return` |

After an unresolved terminal event (07b) a `close` event has no single equity: `status: "UNRESOLVED_TERMINAL"`, `equity: null`, `equity_missing_reason: "terminated"`, no top-level
`previous_equity`, `period_return` or `ledger_identity`, and `scenarios: {"recovery_<f>": {recovery_fraction, unresolved_position: {asset: {shares, market_value}}, equity, previous_equity,
period_return, ledger_identity}}`. The first scenario `previous_equity` after the event is the last single-path equity; later ones are the scenario's own previous close equity.
`positions` then lists only the live (resolved) assets.

## 5. `expected` with `outcome: "rejected"` (fixtures 13, 14, 14b)

`outcome: "rejected"`, `error_code` (upper-case string, `DOUBLE_COUNTED_DIVIDEND` for 13, `TERMINATED_WITHOUT_EVENT` for 14 and 14b), `error_message_must_contain` (list of substrings the message must include, compared case-insensitively),
`rejected_before_any_event: true`, `events: []` (no event of any type is produced, not even `initial`). `diagnostic_only` holds illustrative nodes (with `asserted: false`) that an
engine must NOT be compared against. The run is rejected because an asset with `price_basis != raw` has an explicit `dividends` entry (C08).

Fixtures 14 and 14b (v1.1, C23, decision D18) are rejected because a held (14) or targeted (14b) asset has a quote with `missing_reason: "terminated"` at a session and the input has no
`terminal_events` entry for that asset with `effective_date <=` that session. They add `rejection_trigger: {asset, session, kind, note}` with `kind` `"held"` or `"targeted"`; the
trigger is documentation that `verify_derivations.py` checks against the inputs, and an engine need only reproduce `outcome`, `error_code`, the message substrings and `events: []`.
The `diagnostic_only` number of fixture 14 (shares that would have been held) is not asserted.

## 6. Comparison rules for tests

- Compare every node's `value` with the engine's number using absolute tolerance `expected.tolerance_abs` (1e-10) for Float64 engines. A Decimal engine compares `exact_fraction` (when present) or `value` within the same tolerance.
- Compare strings, booleans and `null` exactly (`fill_status`, `reason_code`, `stale`, `status`, `price_source`, ...). `labels` is compared as an ordered list of strings (ascending code-point order, so list equality is exact; an absent key equals `[]`).
- Events are compared pairwise by index, then by `type`, `session` and (for corporate actions) `subtype` and `asset`. An extra or missing event is a failure.
- For `ok` fixtures the engine must also satisfy the invariants re-checked by `verify_derivations.py` (see its docstring); a reference implementation and the vector engine must agree event by event.
- Never loosen tolerance, skip or delete a fixture to get green; a suspected fixture defect goes to `quant-fixture-author` for re-derivation.

## 7. Scenario index

| file | shows | main conventions |
|---|---|---|
| `01_cash_only` | no holdings, zero-weight target, no cost, returns 0 | C01, C05, C18 |
| `02_one_asset` | buy and sell round trip, cost on both fills | C01-C06 |
| `03_two_assets_rebalance` | two assets, month-end rebalance with drifted weights, netted fills | C03, C05, C06 |
| `04_split` | 2-for-1 split changes shares, not equity; rebalance after the split | C09 |
| `05_cash_dividend` | ex-date credit, `(P_end + D)/P_start - 1`, buyer at ex-open not entitled | C07 |
| `05b_short_dividend_debit` | short pays the dividend; labelled `cost_scenario` (short at close, no provenance) | C07, C16, C17 |
| `06_missing_quote` | stale carry, blocked order with a stale position, no renormalisation | C10, C13, C22 |
| `07_terminal_event` | known proceeds, position closed by the event | C11 |
| `07b_terminal_event_unresolved` | unknown proceeds: retained, scenarios 0.0 and 0.5, no headline equity | C12 |
| `08_drifted_weight_rebalance` | constant 20 percent target still trades; drift formula check; short liability in weights; labelled `cost_scenario` | C06, C17 |
| `09_funded_long_short` | +0.5/-0.5 funded research portfolio; labels `[FUNDED_RESEARCH_PORTFOLIO, cost_scenario]` | C14, C17 |
| `10_economic_spread` | +1/-1 economic factor spread, gross 2; labels `[ECONOMIC_FACTOR_SPREAD, cost_scenario]` | C15, C17 |
| `11_short_borrow_cost_scenario` | borrow accrual on actual short notional; `borrow_data_provenance: null`, labelled `cost_scenario` | C17 |
| `11b_short_with_borrow_provenance` | same numbers as 11 but declares `borrow_data_provenance`; `labels: []` | C17 |
| `12_unfilled_trade` | unfilled order leaves cash, no renormalisation, then fills next decision | C13 |
| `13_double_counted_dividend_trap` | rejection `DOUBLE_COUNTED_DIVIDEND` | C08 |
| `14_terminated_quote_without_event` | held asset, terminated quote, no terminal event: rejection `TERMINATED_WITHOUT_EVENT` | C23 |
| `14b_terminated_quote_targeted_without_event` | targeted asset, terminated quote at execution, no terminal event: rejection `TERMINATED_WITHOUT_EVENT` | C23 |
| `19_same_day_split_and_dividend` | same-day 2-for-1 split and 1.00 dividend on a long and on a short position (U5, decision D112); event-day and holding-period returns both ways | C07, C09, C16, C17 |

## 8. Verifying the files

`python3 tests/fixtures/hand/wp3/verify_derivations.py` re-evaluates every derivation with exact fractions and re-checks the structural identities (carry of cash and shares from event to
event, equity = cash + market values, costs = rate x traded notional, post-trade equity = pre-trade equity - costs, split leaves equity unchanged, dividend = entitled shares x amount, ledger
identity residual 0, period return, input coverage by events, 2024 NYSE session dates, the v1.1 label rule and its order derived from the inputs and the close events, and the `rejection_trigger` of 14 and 14b against the inputs). It exits non-zero on any failure. `sha256sum -c MANIFEST.sha256` (run inside this directory)
detects accidental edits.

## 9. v1.3 segment extension (APPROVED: decisions D69, D71, D72, D73; conventions C24 to C28)

Files: `15_segment_flat_unavailable`, `15b_segment_spread_borrow_flat` (ok), `16a_reject_labelled_segment_net_nonzero`, `16b_reject_flat_segment_nonzero_target`, `16c_reject_flat_segment_carries_label` (rejected),
`17_regression_unsegmented_reuses_09` (regression), `18_segment_flat_exit_unfilled` (ok, D72). Sections 1 to 8 apply unchanged (same event types, node form, derivations, tolerance, verifier checks). The additions below only appear in files
that carry the top-level key `conventions_version: "1.3-DRAFT"` (the literal marker string, kept so that the frozen files and the verifier agree; the conventions are approved); the 18 earlier files have no such key and are verified exactly as before.

### 9.1 Input additions
- `targets[].segment`: `FUNDED_RESEARCH_PORTFOLIO` | `ECONOMIC_FACTOR_SPREAD` | `FLAT_UNAVAILABLE`. A file is segmented iff some target has it (then all targets do).
- `targets[].portfolio_label` (optional): only used by 16c to put a label on a flat target (rejection `FLAT_SEGMENT_CARRIES_LABEL`).
- Segmented files do not set the scenario-level `inputs.portfolio_label` (forbidden, D73). A flat target lists every asset with weight 0.
- Top-level `labels` of a segmented `ok` file is the ACCOUNT-level label list (D73): `cost_scenario` iff some close holds a short and no `borrow_data_provenance` is declared, never a portfolio label.

### 9.2 `ok` segmented files (15, 15b): extra keys
- `execution` event: `segment_tag_of_target` and `target_exposure_check` `{tag, required_gross (null for flat), required_net, target_gross, target_net}` (the D52 check per target, recomputed by the verifier from the weights); `exposure` is given for every execution, flat ones included (0 and 0).
- `close` event: `segment_series` is `null` with `segment_series_reason: "pre_first_execution"` before the first execution; otherwise `{observations: [...]}` with one or two observations in time order, each
  `{segment_id, tag, labels, leg, start_equity, end_equity, return, cumulative_return_in_segment}` (nodes), and on the `open_to_close` / `prior_close_to_close` leg also `costs_charged_at_open`, `borrow_accrued_at_close`.
  `leg` is `prior_close_to_open` (belongs to the segment in force before the execution), `open_to_close` (the segment whose target is executed; base is the pre-trade equity `E_pre` before costs) or `prior_close_to_close`.
  The close of the first execution session also has `unowned_pre_open_leg` (`reason`, `start_equity`, `end_equity`, `return` = 0). `labels` of an observation is the final label list of its segment.
- `expected.segments`: list in segment order, each `{segment_id, tag, labels, opened_by_decision_date, opened_at_session_open, closed_at_open_of_session (null for the last), close_sessions, start_equity, end_equity, return, costs_total, borrow_total, short_held_at_a_close}`.
- `expected.account_continuity`: `{first_segment_start_equity, final_equity, account_return_from_equities, account_return_from_segment_chain}`; the last two must be equal.
- Verifier checks (new, in `verify_derivations.py`): `segment_violations(inputs) == []`; the plan (maximal runs of equal tags; boundary at the opening execution) is recomputed from the inputs; every leg's equities come from the close and execution events; legs chain to `1 + period_return`;
  cumulative returns; labels per segment (C27 rule 7); flat segments hold zero shares at every close, have borrow 0, labels `[]`, first observation `= -costs / E_pre` and later observations exactly 0; segment records; continuity.

### 9.3 `rejected` segmented files (16a, 16b, 16c)
Same form as section 5 (`events: []`, `rejected_before_any_event: true`) with `rejection_trigger: {decision_date, segment, ...}` plus the rule-specific fields (16a `required_gross`, `required_net`, `target_gross`, `target_net`; 16b `nonzero_assets`; 16c `carried_label`).
The verifier requires that `segment_violations(inputs)` returns exactly the stated `(error_code, decision_date)` and nothing else, and for 16a that gross is correct while only net is wrong and that the violating target is a re-entry after a flat segment.

### 9.4 `17_regression_unsegmented_reuses_09`
Inputs and `expected` are identical to those of `09_funded_long_short` (the verifier loads 09 and asserts equality of `inputs`, `expected` and `labels`); the file adds only `conventions_version` and `regression_of`. No target has `segment`, and the output has no segment keys.

### 9.5 Index
| file | shows | main conventions |
|---|---|---|
| `15_segment_flat_unavailable` | funded +0.5/-0.5 (two consecutive targets = one segment) -> FLAT_UNAVAILABLE (exit at next open with 10 bp, borrow rate with declared provenance) -> labelled re-entry; account labels `[]` | C24-C27, C14 |
| `15b_segment_spread_borrow_flat` | economic spread +1/-1 with short borrow at 0.0004 per session, no provenance (`cost_scenario`) -> flat (borrow stops) -> re-entry | C24-C27, C15, C17 |
| `16a_reject_labelled_segment_net_nonzero` | re-entry target FUNDED with gross 1, net 0.2: `PORTFOLIO_LABEL_EXPOSURE_MISMATCH` | C25 rule 6, D52 |
| `16b_reject_flat_segment_nonzero_target` | FLAT_UNAVAILABLE target with SEC_A 0.1: `FLAT_SEGMENT_NONZERO_TARGET` | C25 rule 4 |
| `16c_reject_flat_segment_carries_label` | FLAT_UNAVAILABLE target carrying `portfolio_label`: `FLAT_SEGMENT_CARRIES_LABEL` | C25 rule 3 |
| `17_regression_unsegmented_reuses_09` | no segment tags: v1.x output reproduced exactly (inputs and expected of fixture 09) | C24 |
| `18_segment_flat_exit_unfilled` | D72: flat exit blocked by a missing SEC_B quote -> stale short carried inside the flat period (`not_fully_flat`, residual exposure, borrow on the stale notional), retried at the next open; flat segment labelled `cost_scenario` | C28, C10, C13 |

### 9.6 `18_segment_flat_exit_unfilled` (D72): extra keys
Verified by new verifier functions (`_retry_view`, `verify_segments_d72`, `verify_unfilled_exit_doc`); the file is routed there because its execution events carry `execution_kind`.
- `execution` events of this file carry `execution_kind` (`"decision"` or `"retry"`). A `retry` has no decision date of its own: its `decision_date` / `decision_info_cutoff` are those of the flat decision being retried, and it adds `retry_of_execution_session` (the attempt that did not complete). The verifier shows the unchanged v1 checks a view in which the retry hangs on a synthetic decision at the previous listed session.
- `execution` events of a FLAT target carry `flat_exit: {complete, blocked_assets (sorted), retry_at_next_session_open}`; `complete` is false iff some order is `blocked` or `unfilled`, and then the very next listed session must be a `retry` of the same decision.
- Blocked order rows are as in fixture 06 (`fill_status: "blocked"`, `reason_code` = the quote's `missing_reason`, `target_shares`, `intended_shares_delta`, `fill_price` null; pre-trade `price_source: "last_valid_close_stale"`, `stale: true`); close rows carry `missing_reason`, `last_valid_session` and `stale: true`.
- `close` events inside a flat segment carry `flat_period_status: {not_fully_flat, residual_exposure}`; `residual_exposure` is `null` at a fully flat close, otherwise `{positions: {asset: {shares, price_used, stale, market_value}}, gross, net, gross_over_equity, net_over_equity}` (nodes; the ratios divide by the close equity).
- Flat segment records add `not_fully_flat` (true iff some close of the segment holds a position) and `residual_exposure_closes` (list of sessions). Labelled segment records have neither key. The flat segment's `labels` follow C27 rule 7, so a stale short at a flat close with no provenance gives `["cost_scenario"]`.
- Verifier rules specific to this file: the next listed session after an incomplete flat exit is a retry of the same decision; blocked rows keep shares and have no price; the stale flag and carry price are right; `not_fully_flat` and the residual numbers are recomputed from the close holdings; a close-to-close observation with no position at both ends is exactly 0; legs chain to the session return; costs of the retry belong to the flat segment; continuity.

## 10. U5: same-day split and dividend (decision D112; fixture 19)

Status: authored 2026-10-11 by `quant-fixture-author` under **controller decision D112** (to be recorded in `docs/decision_log.md` by the orchestrator), found on real data: one SimFin id carries a 2-for-1 split AND a 1.00 dividend on 2024-06-18, which the engine currently rejects as `U5_SPLIT_AND_DIVIDEND_SAME_DAY` (`specs/wp3_design.md` section 7 lists that code; U5 is in the conventions' out-of-scope list). Fixture 19 is the frozen expectation for the engine change that follows; **until that change lands the engine rejects this file by design** (it is a new fixture, so the manifest grows by one line and any directory-count pin in the engine tests is expected to be updated with the D112 engine work).

Resolution, verbatim (controller, D112): **the split applies FIRST (share count x F, price / F), and the same-day dividend — which the vendor stores on the split-adjusted (post-split) basis (D45: "Dividend is rounded to cents after split adjustment"; D56: "dividends summed on the post-split basis") — is paid per POST-SPLIT share on the post-split count.** [G p.8] requires only that a split change the share count (not equity) and that a dividend is never added to an already dividend-adjusted series. U1-U12 otherwise stay raises.

**Arithmetic reading of D112's day formula (flagged for the orchestrator, not silently chosen).** D112's shorthand `(P_pre/F + D_post)/P_pre − 1` is evaluated here as `(P_pre/F + D_post)/(P_pre/F) − 1`: a total return divides by the start-of-period value on the SAME basis, and D112 states that consistency requirement itself ("consistent with the holding-period formula `(P_end + ΣD)/P_start − 1` on the adjusted basis"). The literal shorthand divides a post-split numerator by the pre-split price, which mixes bases and is not a return (for P_pre = 100, F = 2, D_post = 1 it gives −0.49 while the position's day return is 0.04 at price continuity). The fixture pins both bases of the same return, which agree identically: post-split marks `(P_end + D_post)/(P_pre/F) − 1` and pre-split units `(F x P_end + F x D_post)/P_pre − 1` (`F x D_post` is the dividend per PRE-split share; SEC_A/SEC_C each hold 30 / −75 pre-split shares and receive 60 / −150 at 1.00 per post-split share).

The fixture (no new top-level key; a plain v1 file with no segment tags):

- SEC_A (long, 30 pre-split shares), SEC_C (short, −75 pre-split shares): both 2-for-1 effective 2024-06-18 and 1.00 ex on 2024-06-18; SEC_B is the control (no event). Sessions 2024-06-13 to 2024-06-21 (2024-06-19 is the Juneteenth holiday); decisions at the 2024-06-13 and 2024-06-18 closes (executions at the 2024-06-14 and 2024-06-20 opens).
- The event day carries **no execution**: it is the close of the holding month that spans the event and the formation close of the next one (the formation/execution boundary D112 requires); traded notional 0 on the event day.
- Extra `expected` blocks (new, this file only, both on the 2024-06-18 close event):
  - `split_dividend_same_day_checks`: one entry per asset that has both a split and a dividend on that date — echoes (ratio, prior close pre/post split, ex-date close, amount per share) plus `entitled_shares_post_split`, `dividend_cash`, `day_total_return_adjusted_basis`, `day_total_return_pre_split_units` and `formulas_agree`.
  - `holding_period_across_event_check`: `start_session`, `end_session`, `note` and `returns` per asset = `(P_end + ΣD)/P_start − 1` on the adjusted basis (start restated by every split in the period; dividends ex in the period summed on the post-split basis).
- `verify_derivations.py`: new appended section (renumbered docstring item 8) with `u5_same_day_pairs`, `_derivation_texts` and `verify_u5_same_day`, reached through a final re-binding of `verify_file` whose trigger is the input pattern itself (at least one `(asset, date)` with both a split and a dividend). It re-derives every number from the inputs (prior close, ratio, amount, event-day close), requires the split event to precede the dividend event, requires the entitlement to be the post-split count, cross-checks both declared blocks, and requires the in-file derivations to cite D112 and U5. The unchanged v1 structural checks already derive the post-split entitlement (the split branch of `verify_ok_doc` restates the prior-close count in `start_shares`); that line now carries a D112 comment. No existing check was loosened, skipped or deleted.
- `MANIFEST.sha256`: one appended line for the new fixture, exactly the format of the existing entries (the wp3 manifest lists the `[0-9]*.yaml` fixtures only; `SCHEMA.md` and `verify_derivations.py` are not manifest entries here, so editing them changes no manifest line).
- Key numbers: SEC_A prior close 104 → post-split mark 52, event-day close 51, entitlement 60, dividend +60, day total return (51 + 1)/52 − 1 = 0; SEC_C prior close 40 → post-split 20, close 20, entitlement −150, dividend −150, day total return (20 + 1)/20 − 1 = 0.05; the event-day equity falls from 10112 to 9962 (ledger identity: −150 = −90 dividends + 0 costs + 0 borrow − 60 price pnl); holding-period (2024-06-13 close → 2024-06-18 close) returns 0.04 / 0 / 0.05 for SEC_A / SEC_B / SEC_C.
- Labels follow C17 unchanged (a short is held at closes, no `borrow_data_provenance`): `["cost_scenario"]`.

