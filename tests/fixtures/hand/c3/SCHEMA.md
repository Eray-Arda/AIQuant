# C3 hand-fixture schema — the 0C deterministic evaluator (`schema_version: 1`)

Status: **fixtures authored by the independent fixture author (`quant-fixture-author`, [G p.34]); every
reading marked `needs ratification` is the author's stated reading of an under-specified point and must
be ratified before code freezes.** No file under `src/` was read; no project code is imported anywhere in
this directory; the values were derived by hand before any C3 code exists ([G p.8]).

Purpose: a builder, tester or reviewer can read every expected value here, recheck it with a calculator,
and know which rule produced it — without guessing and without reading production code.

## 1. Source of truth

| Authority | What it fixes here |
|---|---|
| **[G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`**, pages **7, 17, 18, 19, 20, 27** read in full | p.20 the minimum result packet and the IC/Spearman paragraph (transcribed verbatim in `02`); p.27 the evaluator-accepts-only-the-compiled-object sentence, prefix/extreme future-dependence, the missing/div-by-zero rule; p.17 bar availability, `q·(P_new−P_old)`, `−q·M·f`, filled-notional fees, the suggested event order; p.18 10 bp = 5 taker + 2 half-spread + 3 slippage, fees on filled notional only, turnover `Σ\|target−pretrade\|`; p.19 ±0.5 per side, near-zero net, 10 % instrument cap, **"Unallocated weight remains cash"**, the 1.0 gross limit, the $0.01 parity tolerance; p.7 the storage/cache rule ("Derived caches include data version, operator version, universe version and split in their key. Reusing a cache with a changed mask or vendor revision must fail visibly") and the reason-code vocabulary |
| `docs/plan_phase0c.md` **§6 C3** (the full work-package definition), §6.0 rows S1/S2/S3/S25, §7 | the pipeline order, the packet list, the IC timestamps/overlap rule, the prefix/extreme/boundary obligations, the acceptance list this directory makes derivable |
| `specs/c2_design.md` §3.2/§5.1 and `tests/fixtures/hand/c2/SCHEMA.md` §7 | the `CompiledProgram` contract the evaluator consumes (`canonical_text`/`canonical_hash`/`nodes`/`dependency_graph`/`max_lookback_days`/parameters), readings R4/R6/R9/R10/R15/R17/R18/R19, CR1–CR9, the `eligible` field's `MEMBERSHIP_AT_DECISION` availability and the two availability refusal codes |
| `docs/plan_phase0b.md` **PD5, PD9, PD10, PD20, PD21, PD22, PD23, PD27**; `docs/decision_log.md` **D83, D86, D98** | the deterministic tie-break, toward-zero lot rounding + min-notional-after-rounding, the 10 bp cost scenario, the 01:00 fill (no fill at the signal price), $100,000 starting equity and the 2 % buffer, warm-up skips, the usable-daily-bar rule, the 30-day capacity window; the `close_time < t` boundary (D86) and the settlement mark = the **open** of the hourly mark bar at the settlement instant (D98) |
| `specs/search_spec.yaml` (authored against `DRAFT_v1`; now `FROZEN_v4` — the C0b freeze landed as `FROZEN_v1` and the C5 re-issues superseded it; v2-v4 changed only `generator.fitted_vector`, `metadata` and `unresolved`, so the cited leaves are unchanged) `dsl_limits`, `missing_score`, `search.*` | the PD43 window grid (3 is a member), depth/parameter limits, the missing-score rule (skip with a reason, never universe exclusion), the 10 MiB-free zones |
| `docs/decision_log.md` D128 | a **computed** zero target exits; an **uncomputed** (skipped) name holds — the fixture asserts both directions in `01` |
| PB2 gate (`specs/crypto_spec.yaml` `eligibility.*`, `reports/pb2/universe.json` shape) | the exclusion reason codes and the `universe_member(universe_id, decision_time, instrument_id)` contract the membership ledger reproduces |

`[O]` is not used. No number is invented: every expected value is derived from this world's own inputs by
the arithmetic in its derivation, or is a frozen value quoted with its source.

## 2. Files

| file | shows |
|---|---|
| `bars_daily.csv` | the derived UTC daily bars (PD2/PD23), 6 instruments × 9 days + the gate-only instrument: `instrument_id, symbol, day, date, close, quote_volume, hours, close_time, usable, reason` |
| `bars_hourly.csv` | the hourly bars whose structure is asserted: AAA's complete day-3 day (the PD2 derivation), the 01:00 fill bars and the 23:00 signal-price bars of the traded instruments on days 4–8 |
| `bars_daily_probes.csv` | the three PD23 classification probes (usable / 23-of-24 gap / zero-volume stale) |
| `funding.csv` | realized settlements with the D98 settlement mark and the labelled D86 alternative |
| `hourly_mark_bars.csv` | the hourly mark bars that make the D98-vs-D86 contrast observable on day 5 |
| `universe_member.csv` | the PB2 membership ledger: `eligible`, the PD5 order (with one load-bearing tie), the exclusions and the supporting-information cutoff |
| `00_inputs.yaml` | the world, the compiled program (canonical text **and** hash), the frozen portfolio specification, the parameters used with their sources, every input table, the readings R1–R18 and the scenario index |
| `01_stages.yaml` | the pipeline stages one at a time with hand arithmetic: daily bars → feature → score → portfolio → execution → costs/rounding → funding → the daily net series; plus the eligibility/mask/missing-score cases, the PD5 tie, the min-notional drop, the exit-vs-hold pair (D128) |
| `02_end_to_end.yaml` | the 5-instrument × 5-day trial: every event (holdings, cash, traded notional, equity), the net / gross / no-cost series, and the complete [G p.20] minimum result packet |
| `03_ic.yaml` | the cross-sectional Spearman IC at one decision with hand ranks, its start/end timestamps, and the overlap flag for a label longer than the sampling step |
| `04_no_lookahead.yaml` | prefix-vs-full equality on the whole pipeline, the extreme-value injection after a decision, and the availability boundary (usable at the instant vs refused one hour later) |
| `05_cache_keys.yaml` | the versioned key material ([G p.7]) with the expected key strings and the stale-key refusal |
| `06_engine_agreement.yaml` | the reference expression evaluated by the hand pipeline **and** by a PB3/PB4-style event ledger on the same bars/fills/costs (2 instruments × 3 days), to the same daily series, with the difference decomposition |
| `verify_oracle.py` | the INDEPENDENT re-derivation: stdlib + PyYAML + `fractions`/`decimal` only, imports no project code. `python3 tests/fixtures/hand/c3/verify_oracle.py` (exit 0 = ALL AGREE) |
| `MANIFEST.sha256` | SHA-256 of every file here except the manifest itself |

Run inside this directory: `sha256sum -c MANIFEST.sha256`. Fixtures are generated once and never edited by
hand to make a test pass; a suspected defect goes back to the fixture author for a documented re-derivation.
`make oracles` wiring for `c3/` is **not** added here — the C3 fixture brief reserves `Makefile` for the
orchestrator (the c2 precedent); this directory is ready for the two lines.

## 3. Encoding rules

- UTF-8 YAML, safe subset. Dates and instants are quoted strings; no loader builds datetime objects.
- **Numbers.** A computed value is an exact string: a reduced fraction (`"1/5"`, integers as `"5"`) or an
  exact terminating decimal (`"100.25"`). Compare on the fraction, never on a float. Irrational values are
  `{decimal: "<25 significant digits>", decimal_is_exact: false, decimal_significant_digits: 25,
  exact_square: "<exact rational whose square root it is>"}` (the c2 §3 rule) — for a two-term value the
  `exact_form` string is given instead. An exact rational whose string is longer than 200 characters is
  `{decimal: "<15 significant digits>", decimal_is_exact: false, fraction_digest: "sha256:…",
  fraction_chars: N, derivation: "…"}` (the pb3/pb5 rule); the oracle recomputes the digest.
- **Derivations.** Values sit in a `values:` map and their arithmetic in a parallel `derivations:` map with
  the same keys, step by step with `[bracketed]` labels naming earlier quantities (the c2 shape). The oracle
  asserts that every non-null value has a non-empty derivation and that the arithmetic reproduces the value.
- **Missing is never zero.** A missing or undefined value is `null` and carries `null_reason` (a [G p.7]
  code or a named non-missing reason); a zero value, a skipped instrument and an unheld instrument are three
  different facts.
- CSV line endings LF. `close_time` is the venue's last-millisecond convention (D86).

## 4. The world (synthetic; REAL UTC calendar, 24/7)

- **Days 0–8 = 2026-03-01 … 2026-03-09**; a derived daily bar of day `d` covers `[d 00:00, d+1 00:00)` and
  closes at `dT23:59:59.999Z` (D86), so the 00:00 UTC decision on day `d` sees days `0…d−1` (PD6).
- **Decisions D4–D8** at `2026-03-0(5+d−4)T00:00:00.000Z`; the fill is the **01:00 open** of the same day
  (PD20/D83). The 01:00 open is a declared world input, `open = close(d−1) × 1001/1000` (a +10 bp tape
  gap), so a fill price never equals the signal price (the day-`d−1` close).
- **Instruments.** Five linear USDT-margined perpetuals `AAA…EEE` (`binance_usdm:<SYMBOL>`, multiplier 1,
  lot step 1/1000, tick 1/100, min notional 10, 8-hour funding) plus the gate-only `FFFUSDT` (never bar-ed,
  present to show the PB2 exclusion path). Fictional, synthetic prices.
- **Eligibility is the PB2 gate's output** — `universe_member.csv` is an INPUT of this fixture (the 0B
  fixture-scope rule); the evaluator never re-decides it.
- **Funding** settles at 00:00/08:00/16:00 UTC; the settlement mark is the **open** of the hourly mark bar at
  the settlement instant (D98), and `hourly_mark_bars.csv` makes the difference from the D86 alternative
  observable on day 5. The cash flow is `−q·M·f` ([G p.17]); several settlements in a day are added with
  their actual rates ([G p.18]).

## 5. Readings applied (each [G]-cited or marked)

| # | Reading | Status |
|---|---|---|
| R1 | A value is exact (a fraction or a terminating decimal); no float is compared. | [G p.17] "decimals or checked precision for the final ledger" |
| R2 | The score is the compiled expression's output, in **rank units**: `rank(x)` = `(ascending position − 1)/(N − 1)`, ties by instrument id ascending (PD5); `N = 1` → 0; a missing operand skips the instrument carrying the operand's reason code and is never promoted into a rank. | c2 R10, PD5, PD44 |
| R3 | `delta(x, days=w)` = `x(t) − x(t−w)`, `w` in completed days; `w = 3` is on the PD43 grid. | c2 R5, PD43 |
| R4 | The portfolio specification is **frozen and declared** (§6): the eligible cross-section ranked by score descending; `k = floor(N/5)` names per leg (PD5 tie-break); `±0.5` per side, equal within legs; the 10 % instrument cap is applied **after** scaling with the excess to cash ([G p.19] "Unallocated weight remains cash"); the whole book obeys gross ≤ 0.98 (PD21's 2 % buffer). | PB5 E-PB5-7 (`floor(0.2N)`), [G p.19], PD21 |
| R5 | Sizing: `q_desired = truncate_toward_zero(w × E_pretrade / P_fill, lot_step)`; the min-notional test runs **after** rounding and a residual below it is dropped; fees are charged on the filled notional only. | [G p.17], PD9 |
| R6 | `E_pretrade` = the equity at the trade = the previous equity plus the marked move of the carried book from the previous close to the fill (the pre-trade equity). | [G p.17] "current equity", D102, PB5 xsmom §4.2.4 |
| R7 | The day's price P&L = `Σ q_old·(fill_d − close_{d−1}) + Σ q_new·(close_d − fill_d)` — the carry-into-fill leg plus the post-fill leg. Equity follows `equity_d = equity_{d−1} + gross_pnl_d − costs_d − funding_d`, with `cash = equity − unrealized`, `unrealized = Σ q_new·(close_d − fill_d)` and `realized_d = Σ q_old·(fill_d − fill_{d−1})` (the ledger identity holds exactly; §06 shows it event by event). | [G p.17], PB5 §4.1/§4.2 |
| R8 | Funding is charged on the position **actually held at each settlement instant**: the 00:00 settlement at decision instant `t` settles on the book held from the previous day's fill (it is not a decision input — see §04), so it is charged to that day's record; the 08:00 and 16:00 settlements are charged on the day's new book. | [G p.17] "charged on the position actually held at settlement, not the next target"; PB5 §4.2.4 |
| R9 | The headline daily return is `[G p.20]`'s `equity_d/equity_{d−1} − 1`; the constant-1.0-starting-equity denominator (PB5's xsmom reading) is published beside it as a labelled alternative. | [G p.20]; PB5 §4.2 |
| R10 | The **no-cost** variant is an independent end-to-end path with **neither costs nor funding** ([G p.16]/PB5 E9), with its own equity path and therefore its own sizing; the **gross** line is the net path's price P&L before costs and funding. | [G p.16] "retain a no-cost output"; D122 |
| R11 | Costs are published by component at the [G p.18] decomposition: taker 5 bp + half-spread 2 bp + impact 3 bp, each `bp × filled notional` (proportional to the same notional; no double charge). | [G p.18], PD10 |
| R12 | Turnover = `Σ\|target_weight − pretrade_weight\|` with the pretrade weights the previous target weights drifted by the day's returns and normalised by the book's growth. | [G p.18], PB5 §4.2.4 |
| R13 | `gross_exposure = Σ\|q_i·P_i\|` and `net_exposure = Σ q_i·P_i` at the day's close; the instrument cap is a cap on `\|w_i\|` at the target. The packet's `gross_weight` is the exposure as a multiple of **the account's own equity at the same mark** (the day's end equity): [G p.19] "Begin with total absolute exposure <= 1.0 times equity"; the constant starting-equity denominator is R9's labelled *return-series* alternative only and is **not** a weight denominator. | [G p.19], [G p.20], PD22 |
| R14 | An instrument with a missing/incomplete daily bar in a feature window is **skipped** for that decision (carrying the bar's reason), never excluded from the universe; a masked-out instrument is out of the cross-section, not "missing". | PD3, PD22, PD44, c2 R17 |
| R15 | A **computed** zero score/target means flat and EXITS at the next fill; an **uncomputed** (skipped) name holds its realised position. Asserted in both directions. | D128 |
| R16 | The IC label is the decision-to-next-decision close-to-close return of the score's own cross-section, with the label's start and end instants recorded; a label whose horizon exceeds the sampling step is flagged `overlap: true` and its dependent adjacencies counted. | [G p.20] |
| R17 | Cache keys carry `[G p.7]`'s four components — data version, operator version, universe version **and split** — plus the compiled program's canonical hash and the C2 node key (C2 §5.1). The key string form is `c3feature:v1` + the components, digested with SHA-256. | [G p.7]; C2 §5.1; `needs ratification` on the string form |
| R18 | A fixture-local key/spec/version constant is an INPUT of this directory, not a project value: the release digest, the spec-block digest and the node key are recomputed by the oracle from this directory's own bytes/rows. | fixture construction |

## 6. The frozen portfolio specification (declared; `needs ratification`)

```
portfolio: top_bottom_quintile
gross_limit: 0.98            # PD21: 2 % cash buffer, [G p.19] gross <= 1.0
leg_weight_max: 0.5          # [G p.19] +/-0.5 per side
instrument_weight_max: 0.10  # [G p.19] "Cap each instrument at 10 % of equity"
leg_rule: floor(N/5)         # PB5 E-PB5-7 floor(0.2N); N = ranked cross-section size
excess_to_cash: true         # [G p.19] "Unallocated weight remains cash"
min_per_leg: 4               # PB5's own suspension rule; the suspension case is a PROBE in 01
```

The world's ranked cross-section is `N = 5` at every decision, so `k = floor(5/5) = 1` name per leg and the
target weights are `+0.5` / `−0.5` **before** the cap; the 10 % cap therefore binds on every name and the
book's realised gross is 0.20, with the excess in cash. This is not a defect of the world: with fewer than
five names per leg a `±0.5` leg always exceeds a 10 % instrument cap on a small world, and `[G p.19]`'s own
rule ("Unallocated weight remains cash") is what the fixture exercises. The `min_per_leg = 4` suspension and
the `floor(N/5) = 0` case are exercised as declared probes in `01_stages.yaml`.

## 7. Ambiguities and escalations (reported, not silently resolved)

| # | Ambiguity | Reading applied | Needs |
|---|---|---|---|
| C3-A1 | The portfolio construction `[G pp.16, 19]` describes but does not uniquely fix (leg size on a small world, excess-to-cash arithmetic, the drift normalisation). | §6 + R4/R12 as declared. | controller ratification of the frozen portfolio specification before C3 code freezes |
| C3-A2 | `[G p.20]`'s "account returns use end equity divided by prior equity minus one" vs PB5's constant-1.0 denominator for the xsmom book. | Both are published (R9): the ratio is the headline, the constant denominator the labelled alternative. | a one-line freeze; the two differ by ≤ 4e-9 here |
| C3-A3 | `[G p.20]`'s "Sharpe with uncertainty" on a 5-day sample: PD37's moving-block lengths are 7/14/30 days, all longer than the series. | The uncertainty is `null` with reason `block_bootstrap_block_exceeds_sample`; the point Sharpe is published with its sample length and autocorrelation beside it ([G p.20]'s own reporting rule). | ratification; a minimum-length rule belongs in C4's design |
| C3-A4 | An unheld instrument's `funding_contribution` and `null` semantics ("missing is never zero"). | `null` with reason `no_position` (0 would conflate "never held" with "held and paid zero"); `0` is published only where a held position genuinely paid/received nothing. | C1/C3 to name the convention (the c2-A3 precedent) |
| C3-A5 | `[G p.7]` names four key components (data, operator, universe, **split**); the plan's §6 C3 cites "data/operator/universe/spec". | All five are carried (R17); the split component is `discovery` (PD30/PD51). | a one-line reconciliation |
| C3-A6 | The task-level brief expects `±0.5` legs to be *tradable* at 10 % per name, which needs ≥ 5 names per leg; a 5-instrument world cannot. | Noted in §6 as inherent; the fixture documents the cap binding and the excess to cash rather than inventing a smaller cap. | none (a world-size consequence) |
| C3-A7 | PB3's wallet model (collateral, average entry, realized/unrealized per event) vs the research form `equity_d = equity_{d−1} + gross − costs − funding`. | Both are computed in `06` and agree exactly (residual 0), which is precisely the C3 "engine agreement" acceptance clause. | none |
| C3-A8 | `[G p.18]`'s "Charge fees on filled notional" vs the PB5 real path's `rate × weight-turnover × pre-trade equity`. | The fixture charges on the **filled notional** ([G p.17]/PD9 literal) and publishes the traded notional so either reading can be recomputed. | C3 design to pick one; the gap is ≤ one lot step per order |
| C3-A9 | PB5 baseline 2's `min 4 per leg` suspension versus a 5-name world whose leg rule gives 1 name per leg. | The suspension guard is **not applied** by this fixture's frozen specification (it belongs to PB5's baseline, not to `[G p.19]`'s construction); the `[G p.19]` ranking/legs/weights/caps rule is. The suspension outcome is still exercised as a declared probe (`01_stages.yaml` stage 3: an N = 4 cross-section gives `floor(4/5) = 0` per leg and the previous book stands). | a builder must ratify this before the frozen specification freezes |

## 8. Acceptance map (plan §6 C3 → fixture)

| C3 acceptance clause | Fixture |
|---|---|
| hand fixture per pipeline stage | `01_stages.yaml` (bars, feature, score, portfolio, execution, costs, funding, series) |
| one end-to-end trial with a hand-computed daily net series | `02_end_to_end.yaml` |
| the cache-key test (universe/split/spec change invalidates; a stale cache fails visibly) | `05_cache_keys.yaml` |
| IC timestamp and overlap tests | `03_ic.yaml` |
| prefix / extreme / full equality | `04_no_lookahead.yaml` |
| **every data access names a region and fails closed outside it** (PD51) | `04_no_lookahead.yaml` availability block + `05`'s split component |
| two-run hash equality | `00_inputs.yaml` `determinism.two_runs_identical` + the oracle's re-derivation |
| parity against the ledger on the reference expression | `06_engine_agreement.yaml` |
| a fixture proving the packet fields exist (and an undefined field is `null` with a reason) | `02_end_to_end.yaml` `packet` |
| the evaluator refuses an uncompiled expression and a non-frozen portfolio rule | `01_stages.yaml` `refusals` |
| §6.0 S1/S2 packet completeness + long/short contributions | `02_end_to_end.yaml` |
| §6.0 S3 Spearman IC with timestamps and the overlap flag | `03_ic.yaml` |
| §6.0 S25 prefix/extreme/availability on the whole pipeline | `04_no_lookahead.yaml` |

**Not in scope here:** the DSR/PBO/CPCV/bootstrap (C4), the null worlds (C5), campaigns and Gate C (C6),
the registry and the seal (C1) — `06`'s parity is a C3 artefact and uses no C1/C4 code.

## 9. Mutation probes (evidence the oracle has teeth)

`verify_oracle.py` exits non-zero on any disagreement. Nine deliberate one-line mutations were applied to
a **throwaway copy** of this directory (kept outside the repository, the c2 precedent), each with the copy's
`MANIFEST.sha256` regenerated so the manifest guard is not what trips; every one was detected (exit 1), and
the unmutated copy agreed (`exit=0`, `1,338 checks, ALL AGREE`) in the same run:

| probe | mutation | detected |
|---|---|---|
| baseline | none | `exit=0 RESULT: ALL AGREE` |
| `close_d2_AAA` | `bars_daily.csv` AAA day 2 close `104` → `105` (inside the D6/D7 scoring window) | yes |
| `rank_D5_AAA` | `01_stages.yaml` D5 AAA rank value `1` → `3/4` | yes |
| `tie_D8_swapped` | `01_stages.yaml` the D8 order list: AAA and CCC swapped (the tie-break) | yes |
| `canonical_hash` | `00_inputs.yaml` the pinned canonical hash `e831c8c8…` → `00000000…` | yes |
| `equity_d6` | `02_end_to_end.yaml` the day-6 equity, last digit `3` → `4` | yes |
| `cache_key` | `05_cache_keys.yaml` the expected cache key, last hex digit `f` → `e` | yes |
| `ledger_wallet` | `06_engine_agreement.yaml` the D5 01:00 ledger wallet, last digit `3` → `4` | yes |
| `funding_mark` | `funding.csv` the AAA day-4 08:00 settlement mark `108` → `108.5` (and the D86 alternative) | yes |
| `packet_null` | `02_end_to_end.yaml` `max_drawdown.duration_days: null` → `'0'` (a null turned into a zero) | yes |

The mutation driver is a throwaway script kept outside the repository; the mutations are recorded here so a
reviewer can re-apply them.
