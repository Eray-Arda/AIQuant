# WP3 design: accounting simulator, vector engine, ledger identity

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective: N/A (no UI). Backend and Security perspectives apply.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (pages 7, 8, 9, 12, 17, 18, 19, 20 read in full), [O] not used. Plan = `docs/plan_phase0a.md` (section 1, WP3, section 6). Conventions = `specs/wp3_conventions.md` (APPROVED v1: C01-C22, defaults P1-P22, out-of-scope U1-U12; decision log D8). Fixtures = `tests/fixtures/hand/wp3/` (schema in `SCHEMA.md`; read-only for the builder, protected by `MANIFEST.sha256`).
Traceability rows served: T26, T31, T32, T33, T34, T35, T38, T42, T44, T60, T61 (H01, H14, H15).

The conventions are the specification. This document does not add accounting rules; where an implementation detail is not fixed by the conventions or by the fixtures it is listed in section 9 as a builder decision (to be logged or overruled), never silently chosen. No numeric threshold is introduced except the [G p.12] absolute tolerance 1e-10.

## 1. Scope

In scope (plan WP3, [G p.8, 9, 12, 17-20, 33]):

1. `engine/scenario.py`: strict typed loader of the fixture YAML `inputs` block (never `expected`), with named rejection of U1-U12 and of the double-counted dividend (C08, P11).
2. `engine/ref_simulator.py`: slow, transparent, exact (`fractions.Fraction`) per-event loop implementing C01-C22; emits an event log with the field names and structure of `expected.events` in `SCHEMA.md`.
3. `engine/vector_engine.py`: the fast path (NumPy float64), an independent implementation (shares no code with the reference simulator except the loader and the ledger identity check).
4. `engine/ledger.py`: ledger identity `dE = dividends - costs - borrow + price_pnl` (P21, C19) used by both engines; `LedgerIdentityError`.
5. `equity/returns.py`: total return `(P_end + D)/P_start - 1` for an unchanged share count [G p.8], split-adjusted share handling, and the guard against a dividend-adjusted series plus a dividend.
6. `engine/diagnostics.py`: independent cross-check blocks that `SCHEMA.md` lists as optional (`exposure`, `drift_formula_check`, `research_identity`, `economic_spread_identity`, `dividend_total_return_check`, `target_unchanged_since_previous_decision`), computed from the event log and the inputs.
7. `engine/canonical.py` and `engine/fixture_report.py`: canonical serialisation, stable output hash, and the CLI behind `make fixtures` (plan WP3 test: "output hashes are stable across two runs", [G p.33]).
8. Tests: `tests/integration/test_wp3_fixtures.py` (manifest guard, field-by-field fixture comparison, engine parity, the named rejection), `tests/unit/engine/` (every rejection path, ledger, returns, canonical hash, randomised ref-vs-vector parity).

Out of scope: any data adapter, calendar lookup (C21, WP2), portfolio formation (WP8), cost scenarios (U11), the close-to-close academic path ([G p.8] says it is a separate, labelled path; it is not built here), `engine/costs.py` named in the plan layout (cost is the single product `cost_rate.total x filled notional`, C05, computed inline and independently in each engine).

## 2. Module map

| Module | Contents |
|---|---|
| `engine/errors.py` | `ScenarioError` (base, carries `code`, `location`), `ScenarioSchemaError`, `UnsupportedScenarioError`, `DoubleCountedDividendError`, `UnsupportedCode` and `SchemaCode` StrEnums (the named codes), `LedgerIdentityError`. No dependencies. |
| `engine/scenario.py` | Frozen dataclasses `Scenario`, `Asset`, `Quote`, `Session`, `Dividend`, `Split`, `TerminalEvent`, `RecoveryScenario`, `Target`, `FillOverride`, `CostRate`; `load_scenario(path)`, `parse_scenario(doc, source)`, `load_yaml_exact(path)` (the exact-decimal YAML reader, also used by the tests to read `expected`). |
| `engine/ledger.py` | `ledger_residual`, `check_ledger_identity`, `check_equity_balance`. Generic over `Fraction` and `float`. |
| `engine/ref_simulator.py` | `simulate(scenario) -> SimulationResult` (`labels`, `events`). Private `_Account` state and one function per processing step of C01. |
| `engine/vector_engine.py` | `run_vector(scenario) -> VectorResult` (NumPy arrays indexed `[session]` or `[session, asset]`, plus per-recovery-scenario arrays). |
| `engine/diagnostics.py` | One function per optional cross-check block of `SCHEMA.md`. |
| `engine/canonical.py` | `canonical_json(events)`, `events_hash(events)`. Fractions serialise as exact `p/q` strings. |
| `engine/fixture_report.py` | `python -m aiquant.engine.fixture_report`: manifest check, run every fixture twice through the reference simulator, print per-fixture hashes and one overall hash. |
| `equity/returns.py` | `total_return`, `split_adjusted_total_return`, `guard_against_double_counted_dividend`. |

Dependency direction: `equity.returns -> engine.errors`; `engine.scenario -> engine.errors, equity.returns`; `ref_simulator`, `vector_engine`, `diagnostics -> scenario, ledger, errors` (the vector engine does NOT import `ref_simulator`; a unit test asserts this by inspecting the module's imports); `fixture_report -> ref_simulator, canonical, scenario`. `aiquant.storage.reasons.MissingReason` is not imported (WP1 is being edited concurrently); the seven [G p.7] codes are mirrored in `engine/errors.py` as `MISSING_REASONS` and a unit test asserts equality with `MissingReason` so drift is caught.

## 3. Number types (answer to [G p.7]: "decimals or checked precision for the final ledger")

The reference simulator uses `fractions.Fraction`, not `Decimal`, and not float.

- Every operation in C01-C19 is `+ - * /` of inputs that are finite decimals. Fractions are closed under these operations, so the reference ledger is exact: there is no rounding step to choose, document or check. `Decimal` is closed under `+ - *` only; the divisions in the conventions (`target_notional / open`, `market_value / equity`, `equity / previous_equity - 1`, `price / ratio`) leave a finite expansion in general (fixtures 02, 03, 06 and 08 have denominators such as 2249, 11863, 1474, 1337), so a `Decimal` engine needs a context precision and a rounding policy, which would itself have to be validated ("checked precision"). The exact engine avoids that and gives a stronger oracle for the float engine.
- Inputs are parsed from the YAML text with `Decimal(text)` (exact, preserving the written scale) and converted with `Fraction(Decimal)`. No binary float is ever created from input text: the scenario parser rejects Python `float` and `bool` where a number is required (`SchemaCode.FLOAT_NOT_ALLOWED`).
- Comparison to the fixtures (SCHEMA section 6): a fixture value that is not marked `rounded` must equal the engine value exactly; a `rounded` value must equal `exact_fraction` exactly and also lie within `tolerance_abs` (1e-10) of the printed 15 s.f. value. The vector engine is compared with `tolerance_abs` only.
- Output to disk would use exact `p/q` strings (canonical JSON) or an explicitly rounded `Decimal`; the reference ledger never passes through float.
- The vector engine is float64 ([G p.7]: "Float64 is normally appropriate for returns and statistics"; [G p.12] tolerance 1e-10 for small Float64 fixtures). Its ledger residual is checked against the float tolerance, not exactly.

## 4. Data contracts

### 4.1 Scenario (loader output) [SCHEMA sections 2-3]

`inputs` keys are all required except `portfolio_label`; any other key is rejected (named `U*` code if it names an out-of-scope feature, `UNKNOWN_KEY` otherwise). Top-level keys allowed: `schema_version` (must be `1`), `scenario` (must equal the file stem when loaded from a path), `description`, `guide_refs`, `conventions_used`, `labels`, `inputs`, `expected`. The loader never reads the content of `expected`; a unit test replaces `expected` with garbage and requires an identical `Scenario` and identical engine output.

Types: dates are `str` `YYYY-MM-DD` (quoted in the YAML; an unquoted date is rejected, `UNQUOTED_DATE`), strictly increasing and unique; money, prices, shares, weights and rates are `Fraction`; `price_basis` is `raw` or `dividend_adjusted`; reason codes are the seven [G p.7] codes; asset ids are non-empty strings, unique.

Derived (not input): `Scenario.labels` = `[portfolio_label]` if present, plus `cost_scenario` when `borrow_rate_daily > 0` (C17; fixtures 09, 10, 11 carry exactly these). `Scenario.execution_targets` = decision targets keyed by the next listed session (C01, C21, P22).

### 4.2 Event log (reference simulator output)

A list of `dict[str, Any]` events with the names and structure of `SCHEMA.md` section 4, except that a computed node `{value, derivation}` is represented by the bare `Fraction` (no derivation string), echo fields by the `Fraction` input, and reason codes by their string value. Event order: `initial`; per listed session: `corporate_action` events (splits, then dividends, then terminal events, each class in input-list order), one `execution` event if the session follows a decision date, one `close` event. `seq` is the index. After an unresolved terminal event the `close` events follow SCHEMA section 4.4 (no single equity; per-recovery scenario blocks).

Fields the conventions leave to the implementation, fixed by the fixtures (section 9, items B3-B6): `positions` snapshots of corporate-action events list every declared asset; `orders` lists every asset that is not unresolved; for a missing quote `target_shares`, `intended_shares_delta` and `fill_price` are `null`; after a resolved terminal event the valuation price of that asset is `null` (cleared), while `last_valid_session` stays the last session with a valid quote.

### 4.3 Vector result (`VectorResult`)

Arrays (float64, NaN only where the quantity is genuinely undefined, never 0): per session `cash`, `equity` (NaN after an unresolved terminal event), `previous_equity`, `period_return`, `dividends`, `costs`, `borrow`, `price_pnl`, `ledger_residual`, `short_notional`, `traded_notional`, `pretrade_equity` (NaN if no execution), `turnover_realized`, `executed` (bool); per `[session, asset]` `shares`, `market_value`, `price_used`, `stale`; per recovery scenario `[k, session]` `scenario_equity`, `scenario_return`, `scenario_ledger_residual`; `asset_ids`, `session_dates`, `scenario_keys`, `labels`.

### 4.4 Ledger identity (P21, C19) [G p.17, G p.20]

`residual = (E_close - E_prev) - (dividends - costs - borrow + price_pnl)`, with `dividends` signed, `costs` the execution costs of the session, `borrow` the close accrual, and `price_pnl = sum_i [q_before_i (O_i - V_prev_i) + q_after_i (C_i - O_i)]` with execution, `sum_i q_i (C_i - V_prev_i)` without, plus `q (proceeds - V_prev)` for a resolved terminal event (and `q (f V_prev - V_prev)` per recovery scenario), 0 for an asset without a quote. `price_pnl` is computed from shares and prices only, independently of equity, so `residual = 0` is a real cross-check. `check_ledger_identity` raises `LedgerIdentityError` (message names session, residual and all components) when `abs(residual) > tolerance`: tolerance 0 (exact) for the reference simulator, 1e-10 for the vector engine ([G p.12]; [G p.18] Gate B's $0.01 is for larger ledgers and is not used here). Also `check_equity_balance`: every event satisfies `E = K + sum q_i price_i` (C19).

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
I3 Ledger residual `= 0` at every close (exact; `LedgerIdentityError` otherwise).
I4 A split leaves equity unchanged (`equity_change_vs_prior_close = 0`).
I5 Cash is never negative (else `U1_NEGATIVE_CASH`, section 7); equity is positive where it is a divisor.
I6 Unfilled and blocked orders change neither shares nor cash and cost nothing, and do not change any other order's size (all orders are sized from the same `E_pre`).
I7 Missing is never zero: a stale position is valued at the last valid close, an unpriced one at `null`, never 0; the vector engine's undefined equity is NaN.
I8 Determinism: no clock, no randomness, no iteration over unordered containers; same input gives byte-identical canonical output (hash).

## 7. Failure modes and named errors

All are raised before any event is produced (loader errors) or abort the run (runtime errors); a failure is never converted to a fallback value. Codes are in `engine/errors.py`.

| Code | Where | Cause |
|---|---|---|
| `DOUBLE_COUNTED_DIVIDEND` (`DoubleCountedDividendError`) | loader | asset `price_basis != raw` and an explicit `dividends` entry for that asset (C08, P11, [G p.8]). The message names the asset and the word dividend. Whole-run rejection. |
| `U1_NEGATIVE_CASH` | runtime, both engines | cash < 0 after dividends, execution or borrow (long-only leverage, margin, financing). |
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
- **B14** Cash non-negativity in the float engine uses the 1e-10 [G p.12] tolerance as a noise guard (cash of exactly 0 in exact arithmetic can be -1e-13 in float64).

## 10. Implementation status

- [x] Read plan, conventions, schema, all fixtures, guide pages.
- [x] `engine/errors.py`, `equity/returns.py`, `engine/ledger.py`.
- [x] `engine/scenario.py` and rejection unit tests (`tests/unit/engine/test_scenario_rejections.py`).
- [x] `engine/ref_simulator.py`; matches fixtures 01-12 field by field (exact).
- [x] `engine/vector_engine.py`; parity with the reference (fixtures and randomised, `test_parity_random.py`).
- [x] `engine/diagnostics.py`, `engine/canonical.py`, `engine/fixture_report.py`, `make fixtures`.
- [x] Integration and unit tests, coverage report (section 8).
- [x] ruff, ruff format, mypy --strict, pytest, `make fixtures` twice (results in the builder report).
