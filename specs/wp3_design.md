# WP3 design: accounting simulator, vector engine, ledger identity

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective: N/A (no UI). Backend and Security perspectives apply.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (pages 7, 8, 9, 12, 17, 18, 19, 20 read in full), [O] not used. Plan = `docs/plan_phase0a.md` (section 1, WP3, section 6). Conventions = `specs/wp3_conventions.md` (APPROVED v1: C01-C22, defaults P1-P22, out-of-scope U1-U12; decision log D8; v1.1 amendments D18 and D19: C17 label rule, C23 `TERMINATED_WITHOUT_EVENT`, P23, P24, U13, U14, pending user acknowledgement). Review-fix decisions D20 (tolerance policy), D21 (precision policy) and D22 (deferred) are recorded in section 9, items B17-B26. Fixtures = `tests/fixtures/hand/wp3/` (schema in `SCHEMA.md`; read-only for the builder, protected by `MANIFEST.sha256`).
Traceability rows served: T26, T31, T32, T33, T34, T35, T38, T42, T44, T60, T61 (H01, H14, H15).

The conventions are the specification. This document does not add accounting rules; where an implementation detail is not fixed by the conventions or by the fixtures it is listed in section 9 as a builder decision (to be logged or overruled), never silently chosen. No research threshold is introduced; the only numbers are the [G p.12] absolute tolerance 1e-10 (fixture scale only, D20) and engineering constants listed in section 9 (B15 file-size guard, B20 decimal34 context `prec=34` and the 1e-20 comparison bound from decision D21, the O3 rounding budget, the 2000-bit switch of the integer formatter).

## 1. Scope

In scope (plan WP3, [G p.8, 9, 12, 17-20, 33]):

1. `engine/scenario.py`: strict typed loader of the fixture YAML `inputs` block (never `expected`), with named rejection of U1-U12 and of the double-counted dividend (C08, P11).
2. `engine/ref_simulator.py`: slow, transparent per-event loop implementing C01-C23, in `precision="exact"` (`fractions.Fraction`, the oracle) or `precision="decimal34"` (checked 34-digit decimals); emits an event log with the field names and structure of `expected.events` in `SCHEMA.md`, plus a `RunMetadata` record.
3. `engine/vector_engine.py`: the fast path (NumPy float64), an independent implementation (shares no code with the reference simulator except the loader and the ledger identity check); it takes an explicit `ToleranceSpec` and has no default tolerance (D20).
4. `engine/ledger.py`: ledger identity `dE = dividends - costs - borrow + price_pnl` (P21, C19) used by both engines; `LedgerIdentityError`.
5. `equity/returns.py`: total return `(P_end + D)/P_start - 1` for an unchanged share count [G p.8], split-adjusted share handling, and the guard against a dividend-adjusted series plus a dividend.
6. `engine/diagnostics.py`: independent cross-check blocks that `SCHEMA.md` lists as optional (`exposure`, `drift_formula_check`, `research_identity`, `economic_spread_identity`, `dividend_total_return_check`, `target_unchanged_since_previous_decision`), computed from the event log and the inputs.
7. `engine/canonical.py` and `engine/fixture_report.py`: canonical serialisation, stable output hash, and the CLI behind `make fixtures` (plan WP3 test: "output hashes are stable across two runs", [G p.33]).
8. Tests: `tests/integration/test_wp3_fixtures.py` (manifest guard, field-by-field fixture comparison, engine parity, the named rejection), `tests/unit/engine/` (every rejection path, ledger, returns, canonical hash, randomised ref-vs-vector parity).

Out of scope: any data adapter, calendar lookup (C21, WP2), portfolio formation (WP8), cost scenarios (U11), the close-to-close academic path ([G p.8] says it is a separate, labelled path; it is not built here), `engine/costs.py` named in the plan layout (cost is the single product `cost_rate.total x filled notional`, C05, computed inline and independently in each engine).

## 2. Module map

| Module | Contents |
|---|---|
| `engine/errors.py` | `ScenarioError` (base, carries `code`, `location`), `ScenarioSchemaError`, `UnsupportedScenarioError`, `DoubleCountedDividendError`, `TerminatedWithoutEventError` (C23), `UnsupportedCode` and `SchemaCode` StrEnums (the named codes), `LedgerIdentityError`, `ToleranceNotSpecifiedError`. No dependencies. |
| `engine/numeric.py` | `Arithmetic` (generic over `Fraction` / `CheckedDecimal`), `ExactArithmetic`, `DecimalArithmetic`, `CheckedDecimal` (34-digit `decimal` arithmetic that counts Inexact operations), `RunMetadata`. No engine dependencies. |
| `engine/scenario.py` | Frozen dataclasses `Scenario`, `Asset`, `Quote`, `Session`, `Dividend`, `Split`, `TerminalEvent`, `RecoveryScenario`, `Target`, `FillOverride`, `CostRate`; `load_scenario(path, validate_sessions=None)`, `parse_scenario(doc, ...)`, `load_yaml_exact(path)` (the exact-decimal YAML reader, also used by the tests to read `expected`), `result_labels(scenario, short_held_at_close)` (the C17 label rule). |
| `engine/ledger.py` | `ledger_residual`, `check_ledger_identity`, `check_equity_balance`; `ToleranceSpec(return_abs, cash_abs)` and `FIXTURE_TOLERANCE`. Generic over `Fraction`, `float` and `CheckedDecimal`. |
| `engine/ref_simulator.py` | `simulate(scenario, precision="exact") -> SimulationResult` (`labels`, `events`, `metadata`). One generic `_Simulation` class and one method per processing step of C01. |
| `engine/vector_engine.py` | `run_vector(scenario, tolerance=ToleranceSpec(...)) -> VectorResult` (NumPy arrays indexed `[session]` or `[session, asset]`, plus per-recovery-scenario arrays; `labels`, `tolerance`). |
| `engine/diagnostics.py` | One function per optional cross-check block of `SCHEMA.md`. |
| `engine/canonical.py` | `canonical_json(events)`, `events_hash(events)`, `format_int`. Fractions serialise as exact `p/q` strings, decimals as exact positional text, integers of any size without `str(int)` limits (B20). |
| `engine/fixture_report.py` | `python -m aiquant.engine.fixture_report`: manifest check, run every fixture twice through the reference simulator, compare each outcome and its labels with the fixture's own expectation (exit 1 on any difference), print per-fixture hashes and one overall hash (over hashes and labels). |
| `equity/returns.py` | `total_return`, `split_adjusted_total_return`, `guard_against_double_counted_dividend`. |

Dependency direction: `equity.returns -> engine.errors`; `engine.scenario -> engine.errors, equity.returns` (and lazily `aiquant.calendar.nyse`, only for `validate_sessions="nyse"`); `ledger -> errors, numeric`; `ref_simulator`, `vector_engine`, `diagnostics -> scenario, ledger, errors` (`ref_simulator` also `numeric`) (the vector engine does NOT import `ref_simulator`; a unit test asserts this by inspecting the module's imports); `fixture_report -> ref_simulator, canonical, scenario`. `aiquant.storage.reasons.MissingReason` is not imported (WP1 is being edited concurrently); the seven [G p.7] codes are mirrored in `engine/errors.py` as `MISSING_REASONS` and a unit test asserts equality with `MissingReason` so drift is caught.

## 3. Number types (answer to [G p.7]: "decimals or checked precision for the final ledger")

The reference simulator has two precision modes (`simulate(scenario, precision=...)`, decision D21, item B20); one generic implementation serves both so that they cannot drift apart.

- `"exact"` (default, the oracle): `fractions.Fraction`. Every operation in C01-C19 is `+ - * /` of inputs that are finite decimals. Fractions are closed under these operations, so the reference ledger is exact: there is no rounding step to choose, document or check. `Decimal` is closed under `+ - *` only; the divisions in the conventions (`target_notional / open`, `market_value / equity`, `equity / previous_equity - 1`, `price / ratio`) leave a finite expansion in general (fixtures 02, 03, 06 and 08 have denominators such as 2249, 11863, 1474, 1337). The exact engine avoids a rounding policy and gives a stronger oracle for the float engine. Its cost: numerators and denominators grow with every rebalance (a 2520-session x 20-asset run took about 60 s and produced integers of thousands of digits), so exact mode is for fixtures and audits, not for long production runs.
- `"decimal34"`: `decimal.Context(prec=34, rounding=ROUND_HALF_EVEN, traps=[InvalidOperation, DivisionByZero, Overflow])` ("checked precision"). Every operation goes through that context via `CheckedDecimal`, which counts the operations (`metadata.operations`) and those whose result lost digits (`metadata.inexact_operations`, the Inexact flag, one count per operation). A run with zero inexact operations is exact. Invalid operations, division by zero and overflow raise. Fixtures must pass in both modes, and decimal34 must lie within 1e-20 of the exact run in every numeric field (tested at fixture scale and for a 1e7 book). Measured: the 2520-session x 20-asset case runs in about 1 s in decimal34 mode (about 450,000 operations, about half inexact).
- Because decimal rounding makes an exactly-zero ledger residual impossible, the decimal34 checks (ledger identity, post-trade equity balance, cash sign) use a rounding budget instead of 0: `(inexact operations of this session + of the previous session) x 1 unit in the last place of the largest magnitude of the session` (`DecimalArithmetic.budget`); it is exactly 0 when no operation of those sessions was inexact, and always 0 in exact mode. This is an engineering bound derived from the precision (one ulp per inexact operation covers the half-ulp rounding error plus its propagation), not a [G] number; it is listed as open item O3.
- Inputs are parsed from the YAML text with `Decimal(text)` (exact, preserving the written scale) and converted with `Fraction(Decimal)`. No binary float is ever created from input text: the scenario parser rejects Python `float` and `bool` where a number is required (`SchemaCode.FLOAT_NOT_ALLOWED`). In decimal34 mode inputs are converted into the 34-digit context once (counted; finite decimals with at most 34 digits convert exactly).
- Comparison to the fixtures (SCHEMA section 6): a fixture value that is not marked `rounded` must equal the exact engine value exactly; a `rounded` value must equal `exact_fraction` exactly and also lie within `tolerance_abs` (1e-10) of the printed 15 s.f. value. The decimal34 and vector runs are compared with tolerances only.
- Output to disk uses canonical JSON: exact `p/q` strings for fractions, exact positional text for decimals, integers of any size written through `decimal.Decimal` (not `str(int)`), so that hashing never hits CPython's 4300-digit integer-string limit; the process-wide limit is never changed (B20). The reference ledger never passes through float.
- The vector engine is float64 ([G p.7]: "Float64 is normally appropriate for returns and statistics"; [G p.12] tolerance 1e-10 for small Float64 fixtures). Its ledger residual is checked against a caller-supplied `ToleranceSpec`, not against a hard-coded constant (D20, B19).

## 4. Data contracts

### 4.1 Scenario (loader output) [SCHEMA sections 2-3]

`inputs` keys are all required except `portfolio_label`; any other key is rejected (named `U*` code if it names an out-of-scope feature, `UNKNOWN_KEY` otherwise). Top-level keys allowed: `schema_version` (must be `1`), `scenario` (must equal the file stem when loaded from a path), `description`, `guide_refs`, `conventions_used`, `labels`, `inputs`, `expected`. The loader never reads the content of `expected`; a unit test replaces `expected` with garbage and requires an identical `Scenario` and identical engine output.

Types: dates are `str` `YYYY-MM-DD` (quoted in the YAML; an unquoted date is rejected, `UNQUOTED_DATE`), strictly increasing and unique; money, prices, shares, weights and rates are `Fraction`; `price_basis` is `raw` or `dividend_adjusted`; reason codes are the seven [G p.7] codes; asset ids are non-empty strings, unique.

Optional inputs: `portfolio_label` and (v1.1) `borrow_data_provenance` (absent or `null` = no evidence, otherwise a non-blank string, else `U13_INVALID_BORROW_PROVENANCE`). Derived (not input): `Scenario.execution_targets` = decision targets keyed by the next listed session (C01, C21, P22). Result labels are NOT derived from the inputs: since v1.1 (C17, D19) `cost_scenario` depends on the realised holdings, so each engine computes `labels` itself (`result_labels`, item B18); the old input-only `Scenario.labels` (which attached the label to `borrow_rate_daily > 0`) was removed.

### 4.2 Event log (reference simulator output)

A list of `dict[str, Any]` events with the names and structure of `SCHEMA.md` section 4, except that a computed node `{value, derivation}` is represented by the bare `Fraction` (no derivation string), echo fields by the `Fraction` input, and reason codes by their string value. Event order: `initial`; per listed session: `corporate_action` events (splits, then dividends, then terminal events, each class in input-list order), one `execution` event if the session follows a decision date, one `close` event. `seq` is the index. After an unresolved terminal event the `close` events follow SCHEMA section 4.4 (no single equity; per-recovery scenario blocks).

Fields the conventions leave to the implementation, fixed by the fixtures (section 9, items B3-B6): `positions` snapshots of corporate-action events list every declared asset; `orders` lists every asset that is not unresolved; for a missing quote `target_shares`, `intended_shares_delta` and `fill_price` are `null`; after a resolved terminal event the valuation price of that asset is `null` (cleared), while `last_valid_session` stays the last session with a valid quote.

### 4.3 Vector result (`VectorResult`)

Arrays (float64, NaN only where the quantity is genuinely undefined, never 0): per session `cash`, `equity` (NaN after an unresolved terminal event), `previous_equity`, `period_return`, `dividends`, `costs`, `borrow`, `price_pnl`, `ledger_residual`, `short_notional`, `traded_notional`, `pretrade_equity` (NaN if no execution), `turnover_realized`, `executed` (bool); per `[session, asset]` `shares`, `market_value`, `price_used`, `stale`; per recovery scenario `[k, session]` `scenario_equity`, `scenario_return`, `scenario_ledger_residual`; `asset_ids`, `session_dates`, `scenario_keys`, `labels` (computed from the vector engine's own realised shares), `tolerance` (the `ToleranceSpec` used).

### 4.4 Ledger identity (P21, C19) [G p.17, G p.20]

`residual = (E_close - E_prev) - (dividends - costs - borrow + price_pnl)`, with `dividends` signed, `costs` the execution costs of the session, `borrow` the close accrual, and `price_pnl = sum_i [q_before_i (O_i - V_prev_i) + q_after_i (C_i - O_i)]` with execution, `sum_i q_i (C_i - V_prev_i)` without, plus `q (proceeds - V_prev)` for a resolved terminal event (and `q (f V_prev - V_prev)` per recovery scenario), 0 for an asset without a quote. `price_pnl` is computed from shares and prices only, independently of equity, so `residual = 0` is a real cross-check. `check_ledger_identity` raises `LedgerIdentityError` (message names session, residual and all components) when `abs(residual) > tolerance`: tolerance 0 (exact) for the exact reference simulator, the rounding budget of section 3 for decimal34, and for the vector engine the caller's `ToleranceSpec` (`cash_abs` bounds the residual in USD, `return_abs` bounds residual / previous equity; fixture runs pass `FIXTURE_TOLERANCE` = 1e-10 for both, [G p.12]; [G p.18] Gate B's $0.01 is for larger ledgers and is not used here; the production value is unresolved, B19). Also `check_equity_balance`: every event satisfies `E = K + sum q_i price_i` (C19).

## 5. Processing algorithm (C01-C19) in one place

State: `cash`; per asset `shares`, `V` (valuation reference = last valid split-adjusted close, `None` if never priced or cleared by a resolved terminal event), `last_valid_session`; `prev_equity` (`None` after an unresolved terminal event); optional single `UnresolvedTerminal(asset, shares, V, scenarios)`.

For each listed session `s`:

1. Corporate actions (C01 step 1, P1): splits (`shares *= ratio`, `V /= ratio`, equity unchanged, C09); dividends (`entitled = shares` held at the previous close, `cash += entitled x amount`, debit for shorts, event emitted even when `entitled = 0`, C07); terminal events (known proceeds: `cash += shares x proceeds`, `shares = 0`, `V` cleared, realised p&l `shares x (proceeds - V)` kept for the close ledger, C11; unknown proceeds: position retained, nothing credited, scenarios listed, C12).
2. Execution, only if `s` is the next listed session after a decision date (C01 step 2, C03, P4-P6, P16): value every asset at the open (`price_source: open`), or at `V` with `price_source: last_valid_close_stale` and `stale = shares != 0` when there is no quote (C10); `E_pre = cash + sum market values`; `weight_i = mv_i / E_pre`; for each asset `target_notional = w x E_pre`, `target_shares = target_notional / open`, `intended = target_shares - shares`; status `no_order` when `intended = 0`, `unfilled` when an input override says so (all-or-nothing, reason from the override), `filled` otherwise; with no quote the order is `blocked` (reason = the quote's `missing_reason`) when `target_notional != mv`, else `no_order`; `traded_notional = sum |filled notional|`, `turnover_realized = traded / E_pre`, `turnover_intended = sum |w_target - w_pre|` over assets, `costs = cost_rate.total x traded` (C05, P7), `cash -= sum filled signed notional + costs`; `E_post = E_pre - costs`. All orders use the same `E_pre` (P5); nothing is renormalised (C13, [G p.9]).
3. Close (C01 step 3): per asset `price_used = close` or `V` (stale if shares held, `null` if never priced), `market_value = shares x price_used`, `V = close` if quoted; borrow `= borrow_rate_daily x sum_{shorts} |shares| x price_used` debited from cash (C17, P20); `E = cash + sum market values`; `period_return = E / prev_equity - 1` (C18; first session: starting cash); ledger identity checked (section 4.4).

After an unresolved terminal event, each close reports per recovery scenario `f`: position value `shares x f x V`, equity `cash + live market values + position value`, return against the scenario's own previous equity (the first one against the last single-path equity), and its ledger identity; the headline `equity` is `null` with `equity_missing_reason: "terminated"` (C12, [G p.8]: a material unresolved terminal exposure blocks an investment-grade claim; the engine reports it, it does not hide it).

## 6. Invariants (asserted at run time in the reference simulator, re-asserted by the tests)

I1 `E = K + sum q_i price_i` at every event with a defined equity (exact).
I2 `E_post_trade = E_pre_trade - costs` (exact).
I3 Ledger residual `= 0` at every close (exact mode; within the rounding budget in decimal34; within the caller's `ToleranceSpec` in the float engine; `LedgerIdentityError` otherwise).
I4 A split leaves equity unchanged (`equity_change_vs_prior_close = 0`).
I5 Cash is never negative (else `U1_NEGATIVE_CASH`, section 7); equity is positive where it is a divisor.
I6 Unfilled and blocked orders change neither shares nor cash and cost nothing, and do not change any other order's size (all orders are sized from the same `E_pre`).
I7 Missing is never zero: a stale position is valued at the last valid close, an unpriced one at `null`, never 0; the vector engine's undefined equity is NaN.
I8 Determinism: no clock, no randomness, no iteration over unordered containers; same input gives byte-identical canonical output (hash).
I9 No look-ahead (prefix invariance): truncating a scenario after session `k` leaves every event up to the close of `k` byte-identical, and a failure of the full run in the future never makes a truncated run fail in the past (`tests/integration/test_wp3_prefix_invariance.py`, all fixtures and random scenarios).

## 7. Failure modes and named errors

All are raised before any event is produced (loader errors) or abort the run (runtime errors); a failure is never converted to a fallback value. Codes are in `engine/errors.py`.

| Code | Where | Cause |
|---|---|---|
| `DOUBLE_COUNTED_DIVIDEND` (`DoubleCountedDividendError`) | loader | asset `price_basis != raw` and an explicit `dividends` entry for that asset (C08, P11, [G p.8]). The message names the asset and the word dividend. Whole-run rejection. |
| `TERMINATED_WITHOUT_EVENT` (`TerminatedWithoutEventError`) | targeted case at load; held case at run time in both engines | an asset with a quote `missing_reason: terminated` at session `s` has no `terminal_events` entry with `effective_date <= s` and is held at the previous close (non-zero shares) or has a non-zero target in the decision executing at `s` (C23, D18, [G p.8]). The message names the asset and "terminated". Whole-run rejection; no event is returned. |
| `U1_NEGATIVE_CASH` | runtime, both engines | cash < 0 after dividends, execution or borrow (long-only leverage, margin, financing). The message names the cause (sizing excludes costs, C03) and the explicit remedy (a declared cash buffer: target weights summing to less than 1); sizing itself is unchanged (D22 deferred, B25). |
| `U1_NON_POSITIVE_EQUITY` | runtime | `E_pre <= 0` (target sizing undefined) or a non-positive `previous_equity` divisor. |
| `U2_HALF_MISSING_QUOTE` | loader | open xor close missing. |
| `U3_STALE_AGE_RULE` | loader | input names a stale-age or forced-exit rule. |
| `U4_PROCEEDS_AFTER_TERMINAL_DATE`, `U4_PARTIAL_OR_CONTINGENT_PROCEEDS` | loader | terminal event with `proceeds_date`, partial or contingent proceeds. |
| `U4_REBALANCE_AFTER_UNRESOLVED_TERMINAL` | loader | an execution on or after the effective date of an unresolved terminal event (equity would be scenario dependent). |
| `U4_ACTION_AFTER_UNRESOLVED_TERMINAL`, `U4_MULTIPLE_UNRESOLVED_TERMINALS`, `U4_UNRESOLVED_SHORT_POSITION` | loader / runtime | builder decision (section 9, B8): the conventions give per-scenario equity only for the fixture-shaped case, so anything beyond it is rejected rather than implied. |
| `U5_SPLIT_AND_DIVIDEND_SAME_DAY`, `U5_DIVIDEND_VARIANT` | loader | split and dividend of the same asset on one date; pay-date, withholding, stock, special or in-kind dividend keys. |
| `U6_NON_RAW_PRICE_BASIS` | loader | non-raw `price_basis` with no explicit dividend (vendor total-return or adjusted series in the account ledger). |
| `U7_CASH_INTEREST`, `U7_BORROW_VARIANT` | loader | `cash_rate_daily != 0`; calendar-day, hard-to-borrow or rebate keys. |
| `U8_PARTIAL_FILL`, `U8_LIQUIDITY_OR_RETRY` | loader | override status other than `unfilled`; liquidity cap or retry keys. |
| `U9_REVERSE_OR_FRACTIONAL_SPLIT` | loader | split ratio not an integer, or below 1; cash-in-lieu key. |
| `U10_EXTERNAL_FLOWS` | loader | deposit / withdrawal keys. |
| `U11_COST_SCENARIO` | loader | cost scenario keys. |
| `U12_LEVERAGE_CAP` | loader | gross / net / concentration cap keys. (Gross 2, as in fixture 10, is accepted: no cap is modelled.) |
| `U13_INVALID_BORROW_PROVENANCE` | loader | `borrow_data_provenance` present but neither `null` nor a non-blank string (C17 v1.1, D19). |
| `PORTFOLIO_LABEL_EXPOSURE_MISMATCH` (`SchemaCode`) | loader | `FUNDED_RESEARCH_PORTFOLIO` whose target gross exposure is not 1 or net not 0, `ECONOMIC_FACTOR_SPREAD` whose gross is not 2, or a labelled scenario without a target (C14, C15, [G p.9]; B18). |
| `YAML_TOO_DEEP`, `SESSION_NOT_NYSE`, `SESSION_GAP` (`SchemaCode`) | loader | YAML nesting beyond the parser's recursion limit; with `validate_sessions="nyse"` a listed date that is not an NYSE session (or outside the calendar bounds) or a session skipped between the first and last date (B23). |
| `ToleranceNotSpecifiedError` (`ValueError`) | `run_vector` | no `ToleranceSpec` passed (D20, B19). |
| `SchemaCode.*` (`ScenarioSchemaError`) | loader | malformed input: wrong type, missing or unknown key, unquoted date, duplicate key, anchor, tag, exponent number, binary float, non-increasing dates, quote for an unknown asset, missing quote for a listed asset, null price without reason, decision date without a later session, corporate action on an unlisted date, duplicate dividend, inconsistent `cost_rate.total`, non-USD currency, non-positive price or starting cash, ... |
| `LedgerIdentityError` | runtime | residual above tolerance (an accounting defect, never to be tolerated by loosening). |

Security checklist (adapted; no auth, network, SQL or HTML output here): untrusted-input boundary is the YAML file. It is parsed with `yaml.SafeLoader` subclass restricted to plain scalars, rejects anchors/aliases/tags/duplicate keys/timestamps, builds numbers from text exactly (no `eval`, no `float`); every field is type- and range-checked before use; errors carry a code and a path, never swallow; no file is written by the engines; no secret is read or printed; no network access; the manifest guard in the tests makes a modified fixture fail loudly.

## 8. How each acceptance test of the plan is satisfied

| Plan WP3 test | Satisfied by |
|---|---|
| Absolute tolerance 1e-10 on Float64 fixtures [G p.12] | `test_wp3_fixtures.py::test_vector_engine_matches_fixture` compares every close-level quantity (and `E_pre`, traded notional, costs, turnover, post-trade cash and equity of every execution) with `expected.tolerance_abs`; the exact engine additionally matches rounded values to `exact_fraction`. |
| Both engines agree event by event | `test_engines_agree_at_every_close` (every close and execution quantity, independent of `expected`) plus the randomised parity test in `tests/unit/engine/test_parity_random.py` (hypothesis, `derandomize=True`). |
| Double-counted dividend trap rejected | fixture 13 test asserts `DoubleCountedDividendError`, code `DOUBLE_COUNTED_DIVIDEND`, message contains `dividend` and `SEC_A`, and that no event is produced; unit tests cover the accepted counterpart (fixture 05) and the guard in `equity/returns.py`. |
| A split changes the share count, not equity | fixture 04 comparison (`equity_change_vs_prior_close = 0`) and a unit test on a short position and on a two-asset book. |
| Unfilled trade leaves cash, no renormalisation | fixtures 06 (blocked) and 12 (unfilled), unit test I6. |
| Ledger identity | residual compared to the fixture (0) at every close in both engines; `LedgerIdentityError` tested with a deliberately broken component. |
| `make fixtures`, stable hashes over two runs | `make fixtures` runs `verify_derivations.py`, then `pytest tests/integration/test_wp3_fixtures.py tests/unit/engine`, then `python -m aiquant.engine.fixture_report`, which runs every scenario twice in-process, fails on any difference and prints the overall hash; the integration suite also asserts equality of two runs. |
| Negative tests for each rejection path (plan section 2.1) | `tests/unit/engine/test_scenario_rejections.py`, one case per code in section 7. |
| Labels computed by the engine, `cost_scenario` rule, portfolio-label exposure (v1.1) | fixtures 05b, 08, 09, 10, 11, 11b compared with their `labels` in both engines; `tests/unit/engine/test_v11_labels_and_termination.py`; a hypothesis test recomputes the rule from the event log. |
| `TERMINATED_WITHOUT_EVENT` (v1.1) | fixtures 14 (held, both engines and decimal34) and 14b (targeted, at load); unit tests for later-dated events, matching events, neither-held-nor-targeted. |
| Tolerance and precision policies (D20, D21) | `tests/unit/engine/test_tolerance_and_precision.py` (reviewer case at 1e7 cash, decimal34 within 1e-20, 2520 x 20 timing, large-integer hashing); `test_wp3_fixtures.py::test_decimal34_*`. |
| No look-ahead | `tests/integration/test_wp3_prefix_invariance.py`. |
| Stable output hashes | `tests/integration/test_wp3_golden_hash.py` pins the per-fixture hashes and the OVERALL hash. |
| >= 95 % branch coverage on `engine/` (plan section 6) | measured with `pytest --cov=aiquant.engine --cov-branch`; the result is reported, not asserted. |

## 9. Builder decisions not fixed by the conventions (for the decision log or overruling)

Each is the minimal reading that keeps the fixtures exact; none changes a fixture number.

- **B1** Within one class of corporate action on one session (two splits, two dividends, two terminal events) the order is the input-list order. Fixtures never need it.
- **B2** An input `fill_overrides` entry must name an execution session and an asset with a quote, otherwise it is a schema error (an override that could never apply is a mistake, not a no-op). When the order is not needed (`intended = 0`) the status is `no_order`, not `unfilled`.
- **B3** `positions` snapshots in `corporate_action` events list all declared assets (fixture 05 lists SEC_B with 0 shares); `terminal_unresolved.other_positions` lists all assets except the unresolved one.
- **B4** For a missing quote: `target_shares`, `intended_shares_delta`, `fill_price` are `null`; status is `blocked` iff `target_notional != market_value` at the carried price (so target 0 with 0 shares is `no_order`, fixture 07 SEC_B).
- **B5** After a resolved terminal event the asset's valuation price is cleared (`null`), as shown in fixture 07; a later pre-trade row carries `price_source: last_valid_close_stale` and `stale: false` (zero shares). `last_valid_session` is kept.
- **B6** `stale` is true iff the quote is missing and shares are held (SCHEMA 4.4).
- **B7** Recovery fractions must lie in [0, 1] and be unique; unknown proceeds require at least one scenario; known proceeds require none (`RECOVERY_*` schema codes). The scenario key is `recovery_<text as written>` (`recovery_0.0`).
- **B8** Beyond the fixture-shaped unresolved case (one unresolved asset, long position, no later execution, no later corporate action) the conventions would need new rules, so the loader/engine rejects with named `U4_*` codes instead of implying behaviour. This follows D8 (unspecified cases must raise).
- **B9** After a terminal event (known or unknown) the asset's quotes on and after the effective date must be missing with reason `terminated`; a quote after termination is a schema error (C11: "There is no later quote").
- **B10** `E_pre <= 0` or a non-positive equity divisor raises `U1_NON_POSITIVE_EQUITY` (C03 sizes on `E_pre`; no rule exists for non-positive equity).
- **B11** The double-counted check applies to any non-raw `price_basis` with an explicit dividend for the asset (C08 wording "not raw").
- **B12** Split ratio 1 (integer, no change) is accepted; it is neither reverse nor fractional.
- **B13** The `research_identity` and `economic_spread_identity` diagnostics use the constant 0.5 of the funded research portfolio ([G p.9], H14) and require exactly one long and one short asset in the entry execution; otherwise they raise.
- **B15** `MAX_SCENARIO_BYTES = 5_000_000` rejects pathological input files. It is an engineering guard (like the hash prefix length in WP1), not a research threshold; no [G] page applies.
- **B16** Optional analytic blocks of the fixture schema (`exposure`, `drift_formula_check`, ...) are produced by `engine/diagnostics.py` from the event log, not emitted by the simulators; the integration test requests exactly the blocks present in `expected`, and compares all other keys by exact key-set equality.
- **B14** Cash non-negativity in the float engine uses the caller's `ToleranceSpec.cash_abs` as a noise guard (cash of exactly 0 in exact arithmetic can be -1e-13 in float64; the fixture value is 1e-10, [G p.12]); the exact engine uses 0 and decimal34 its rounding budget (B19, B20).

### Review-fix decisions (conventions v1.1 and review items M1-M5; for the decision log or overruling)

- **B17 (D18, C23, review M1)** The `TERMINATED_WITHOUT_EVENT` rule is split by what is decidable. The targeted case (non-zero target for an asset whose execution-session quote is `terminated`, no event with `effective_date <= session`) depends only on the inputs, so the loader rejects it and no engine can run. The held case depends on the realised holdings (fills, overrides, blocked orders), so BOTH engines check it independently at the start of every session, before any corporate action: terminated quote, non-zero shares at the previous close (stale or unresolved positions included), no terminal event with `effective_date <= session` (an event with a later date does not match). The run raises and returns no event, which is the rejection form of C08. A terminated quote for an unheld, untargeted asset is accepted (U14).
- **B18 (D19, C17, review M2)** Labels are computed by each engine from its realised holdings (`shares < 0` after execution at some close, stale shorts included; the vector engine from its own share array), then `result_labels` applies the rule (`cost_scenario` iff a short at some close and `borrow_data_provenance` absent or `null`; plus `portfolio_label`) and sorts in code-point order. `Scenario.labels` was removed so that an input-only label cannot be echoed. `borrow_data_provenance`: absent or `null` means no evidence; a non-blank string is accepted and not interpreted; anything else (number, boolean, list, mapping, empty or whitespace string) is `U13_INVALID_BORROW_PROVENANCE`. Portfolio labels are validated against the targets with exact arithmetic: `FUNDED_RESEARCH_PORTFOLIO` needs gross exposure exactly 1 and net exactly 0 (no tolerance: weights are exact decimals; the brief says "net ~ 0"), `ECONOMIC_FACTOR_SPREAD` needs gross exactly 2 (net is not checked: the brief names only gross). Strict reading chosen, for the orchestrator to confirm: the check applies to EVERY target of the scenario (a later all-zero exit target of a labelled scenario is therefore rejected) and a labelled scenario with no target is rejected.
- **B19 (D20, [G p.12], review M3)** `ToleranceSpec(return_abs, cash_abs)` is a required argument of `run_vector` (`None` raises `ToleranceNotSpecifiedError`). `cash_abs` bounds the ledger residual (USD) and the cash-sign noise guard, `return_abs` bounds the residual divided by the previous equity. `FIXTURE_TOLERANCE` (1e-10, 1e-10, [G p.12]) is for fixtures only. Evidence (test): for 10,000,000 starting cash, 250 sessions, 5 assets, monthly rebalance the exact ledger residual is 0 at every close while the float64 residual reaches about 2e-9 (first exceedance 2.8e-10 at the first rebalance), so the fixture tolerance fails loudly and a cash-scale tolerance passes. **The production tolerance is UNRESOLVED and needs user sign-off** (open item O1); the value 1e-6 USD in the test is a test-local choice, not a proposal.
- **B20 (D21, [G p.7], review M4)** `precision="decimal34"` as described in section 3; the Inexact count is one per operation (conversions of inputs included); `RunMetadata` is returned with every result and is not part of the event hash. Canonical JSON: integers are written through `decimal.Decimal` above 2000 bits (the text equals `str(int)`; hashes of small values are unchanged, and the v1 per-fixture hashes are reproduced); a Decimal is serialised as its exact positional string; non-finite Decimals and floats are rejected. The reviewer's 2520 x 20 case: exact mode about 59 s to simulate and about 130 s to hash (it used to fail with `ValueError: Exceeds the limit (4300 digits)`), decimal34 about 1 s to simulate and 1 s to hash.
- **B21 (review: look-ahead)** Prefix invariance is a test property (I9), not a runtime feature.
- **B22 (review MINOR)** `fixture_report` reads each fixture's own `expected.outcome`, `expected.error_code` and `labels` and exits non-zero on any difference (an `ok` fixture rejected, a `rejected` fixture that runs or has another code, different labels, an unreadable expectation, a failed ledger identity, two runs that differ). The OVERALL hash covers `name:hash:labels=<labels>`, so a label regression changes it. The pin lives in `tests/integration/test_wp3_golden_hash.py`: v1 OVERALL `c1191d12efd3053aeb328cfd3b2f9080d173bc9ffbc60e5f2f8a855a59518f2a` (15 fixtures, labels not hashed), v1.1 OVERALL `4de5e9b0e8b8375370baf841ccb514392562f2654e532c7aeaee398d50522c71`. No event byte of fixtures 01-12 changed (each per-fixture hash is identical to v1 and the v1 OVERALL is reproduced from them); the new value comes from the labels now being hashed and from the added fixtures 11b, 14 and 14b.
- **B23 (review MINOR)** Deeply nested YAML (recursion limit) is `ScenarioSchemaError` code `YAML_TOO_DEEP`. `parse_scenario`, `parse_scenario_text` and `load_scenario` accept `validate_sessions=None` (default: the list is taken as given, C21) or `"nyse"` (every date an NYSE session, none skipped between first and last, dates outside the calendar bounds rejected; imports `aiquant.calendar.nyse` lazily). Fixtures 02, 03 and 08 are intentionally sparse and keep the default; they fail `"nyse"` with `SESSION_GAP` (tested), all other loadable fixtures pass it.
- **B24** Decimal34 control flow (`intended == 0`, `target != market value`, sign tests) uses exact `Decimal` comparisons on rounded values; a dust trade because of rounding would show up as a `fill_status` difference against the oracle. None occurs in the fixtures or in the tested random and 1e7 books.
- **B25 (D22, review M5, deferred)** Sizing is NOT changed. The U1 negative-cash message now says that sizing excludes the costs (C03) and that the explicit remedy is a declared cash buffer (target weights summing to less than 1).
- **B26** `engine/numeric.py` keeps the exact path free of wrapper cost (`ExactArithmetic` returns the `Fraction` inputs unchanged); the generic simulator is type-checked for both number types under `mypy --strict`.

### Open items (not decided here)

- **O1** Production `ToleranceSpec` value (return and cash scale): needs user sign-off (D20).
- **O2** Whether labelled portfolios may have a later flat exit target, and whether `ECONOMIC_FACTOR_SPREAD` should also require net 0 (B18).
- **O3** The decimal34 rounding budget (one ulp of the session's largest magnitude per inexact operation of this and the previous session) is an engineering bound; the user may prefer another policy.
- **O4** Sizing with costs and automatic cash buffers (D22).

## 10. Implementation status

- [x] Read plan, conventions, schema, all fixtures, guide pages.
- [x] `engine/errors.py`, `equity/returns.py`, `engine/ledger.py`.
- [x] `engine/scenario.py` and rejection unit tests (`tests/unit/engine/test_scenario_rejections.py`).
- [x] `engine/ref_simulator.py`; matches fixtures 01-12 field by field (exact).
- [x] `engine/vector_engine.py`; parity with the reference (fixtures and randomised, `test_parity_random.py`).
- [x] `engine/diagnostics.py`, `engine/canonical.py`, `engine/fixture_report.py`, `make fixtures`.
- [x] Integration and unit tests, coverage report (section 8).
- [x] ruff, ruff format, mypy --strict, pytest, `make fixtures` twice (results in the builder report).
- [x] Conventions v1.1 and review fixes (M1-M4, MINORs; M5 deferred): TERMINATED_WITHOUT_EVENT in both engines, engine-computed labels with provenance and portfolio validation, `ToleranceSpec`, `precision="decimal34"`, large-integer canonical hashing, prefix invariance, golden-hash pin, strict `fixture_report`, `YAML_TOO_DEEP`, `validate_sessions="nyse"` (section 9, B17-B26).
