# PB2 hand-fixture schema (`schema_version: 1`; `specs/crypto_spec.yaml` authored against DRAFT_v1, now FROZEN_v3, `docs/plan_phase0b.md` frozen D82-D88)

Purpose: hand fixtures for **PB2 — the crypto instrument master and the frozen starter eligibility ledger (Gate B1)**
([G p.14, 34]; Days 9-10 [G p.33]). For each 00:00 UTC decision they carry the eligibility set with a primary reason and
**every** failing reason, the lagged-liquidity ranking and the top-50 cut with a genuine boundary tie, the excluded-notional
and not-computable series (PD14 v2), rank turnover (PD15), the min-20 suspension, the PD22 warm-up skips, the PD17 entry
stops, the PD25 symbol-family classification and the PD26 coverage condition.

Source of truth: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, read in full at **pp.13-14**
(acquisition and universe) plus pp.7, 8, 27, 34, 35 for the reason vocabulary, the per-event convention, prefix invariance,
the B1 gate row and the starter-universe field list; `docs/plan_phase0b.md` (frozen 2026-10-11, D82) PB2, its facts table and
plan ambiguities 2, 4, 9, 10; `docs/decision_log.md` **D86, D87, D88**; `specs/crypto_spec.yaml` (authored
against DRAFT_v1; now FROZEN_v3 -- the values this fixture quotes are unchanged by the D105 freeze and the
v2 + v3 additive amendments; the parameter paths are cited per value, and the four rows that were
`unresolved` at authoring and touch PB2 are listed in section 11). No `src/` was read.

The world is **synthetic**. The archive *facts* it reproduces (52 dated-delivery directories, 17 `*SETTLED*` artifacts including
a doubled one, non-ASCII symbols without mark files, `1000X` denomination scaling) are real [G p.14] / plan facts-table facts
reproduced as a world, not copied data.

Files here (SHA-256 of every file except the manifest itself is in `MANIFEST.sha256`):

| file | content |
|---|---|
| `SCHEMA.md` | this file: readings, conditionality of the PD7 lists, the UNRESOLVED list (section 11) |
| `00_inputs.yaml` | the world: calendars and decision dates, the frozen parameters used, the attribution order, the PD7 **input parameters**, the instrument table (identity, metadata, family, coverage, bar rules), the hourly probes, the scenario-B book, the planned-count anchors |
| `bars_daily.csv` | scenario A daily bars: `instrument_id, symbol, day, close, quote_volume, hours` (7,846 rows) |
| `bars_daily_scenario_b.csv` | the second world (min-20 suspension): same columns (2,310 rows) |
| `bars_hourly_probe.csv` | real hourly rows for the days whose hourly structure is asserted, plus two hypothetical rows (73 rows) |
| `01_eligibility.yaml` | per decision: counts, the eligible set, and one record per instrument with every condition, the primary reason and ALL failing reasons |
| `02_top50_and_ties.yaml` | per decision: the PD5 ranking, the top-50 cut, every tie group, the permutation and removal invariance probes |
| `03_exclusions_notional_turnover.yaml` | per decision: excluded notional with its contributors, the not-computable series, and PD15 rank turnover between consecutive decisions |
| `04_boundaries.yaml` | the boundary cases as their own file: 90/89 bars, the inclusive $10,000,000 median, the 23/24-hour day, the D86 instant, the zero-volume day, the PD4 probes |
| `05_suspension_and_stops.yaml` | the min-20 suspension with existing holdings reported separately, the PD22 warm-up skips, the PD17 entry stops |
| `06_families_and_coverage.yaml` | the PD25 family classification, the never-concatenate rule, the PD7 structure with its conditionality, the coverage matrix |
| `build_fixture.py` | the generator that wrote the CSVs and files 00-06 with exact `Fraction` arithmetic |
| `verify_oracle.py` | **INDEPENDENT** re-derivation (stdlib + PyYAML + fractions + decimal; imports no project code and nothing from `build_fixture.py`): `python3 tests/fixtures/hand/pb2/verify_oracle.py` (about 3 s, exit code 0 = all agree) |

Run `sha256sum -c MANIFEST.sha256` inside this directory. Fixtures are generated once and never edited by hand to make a test
pass; a suspected defect goes back to `quant-fixture-author` for a documented re-derivation.

## 1. Encoding rules

- UTF-8 YAML, safe subset. Dates are quoted strings `"YYYY-MM-DD"` / `"YYYY-MM-DDTHH:MM:SS.mmmZ"`; never let a loader build
  date objects. Symbols may be non-ASCII (`哈基米USDT`).
- **Numbers.** Every computed value is `{fraction, decimal, decimal_is_exact}`: `fraction` is the EXACT reduced fraction
  (`"1/13"`, integers as `"500"`); load with `Fraction(text)` and compare on it. `decimal` is a display string, exact when
  `decimal_is_exact`, otherwise rounded to 15 significant digits. Every decision (eligibility, the `>= 10,000,000` threshold,
  the ranking, the cut) is on the exact path; no float is ever used in the generator or the oracle.
- **Derivations.** Every record carrying a number carries (itself or in an enclosing record) a `derivation:` string with the
  arithmetic step by step; `verify_oracle.py` asserts that every number sits under a derivation and that `decimal_is_exact`
  agrees with the fraction's denominator.
- **Missing** is `null` plus a reason code from the [G p.7] set `pre_listing`, `no_trade`, `outage`, `late_publication`,
  `schema_error`, `terminated`, `unknown`; never 0. An instrument whose 30-day median cannot be computed has `median: null`
  and is reported in the not-computable series (PD14 v2).
- **Numbers in `bars_daily*.csv` are decimal STRINGS** with exactly two decimals (`"22900000.00"`, `"0.00"`); the `hours`
  column is an integer 1..24. Load with `Fraction`/`Decimal`, never float.
- List order is significant where stated (`failing_reasons` in the proposed attribution order, `eligible_ids` and `records`
  ascending by instrument id, tie members in code-point id order). Key order inside mappings is not significant.
- **Reason vocabulary** used exactly — the **ten** codes below, each a member of the **eleven**-code frozen
  `specs/crypto_spec.yaml` `eligibility.exclusion_reason_codes` (FROZEN_v3): v2 added
  `non_crypto_contract_type` ("a venue contract family outside this project's crypto perpetual universe",
  measured `TRADIFI_PERPETUAL`) and the ten v1 codes are unchanged. No instrument in this synthetic world
  carries a non-crypto contract type, so the fixture exercises the ten and never the eleventh:
  `not_perpetual_dated_delivery`, `archive_settled_artifact`, `below_min_observed_days`,
  `below_median_daily_quote_volume`, `incomplete_feature_window`, `invalid_or_missing_metadata`,
  `mark_or_funding_coverage_missing`, `stablecoin_underlying`, `leveraged_token`, `outside_top_50`.

## 2. The synthetic world

### 2.1 Calendars and decision dates

Crypto trades every day: **every UTC day is a decision day**, there are no holidays. The information cutoff of a decision at
`t` is `t - 1 day` (PD6 + D86): the daily bar of day `d` carries its last hourly bar's `close_time`, `d`T23:59:59.999Z, which is
strictly before `(d+1)`T00:00:00.000Z.

| | scenario A (main: eligibility, ranking, cut, turnover, families, boundaries, PD17) | scenario B (min-20 suspension) |
|---|---|---|
| calendar | 2023-11-01 .. 2024-02-01 (93 days) | 2024-02-01 .. 2024-05-15 (105 days) |
| decisions | `2024-01-31`, `2024-02-01`, `2024-02-02` | `2024-05-15`, `2024-05-16` |
| instruments | 87 | 22 |
| daily rows | 7,846 | 2,310 |

Liquidity windows (the 30 UTC days ending at the cutoff):

| decision | cutoff | window | slots |
|---|---|---|---|
| D1 `2024-01-31` | `2024-01-30` | `2024-01-01` .. `2024-01-30` | 30 |
| D2 `2024-02-01` | `2024-01-31` | `2024-01-02` .. `2024-01-31` | 30 |
| D3 `2024-02-02` | `2024-02-01` | `2024-01-03` .. `2024-02-01` | 30 |
| B1 `2024-05-15` | `2024-05-14` | `2024-04-15` .. `2024-05-14` | 30 |
| B2 `2024-05-16` | `2024-05-15` | `2024-04-16` .. `2024-05-15` | 30 |

### 2.2 The daily bar model

- One row per instrument and UTC day **on which the instrument has at least one hourly bar**. A day with no bar has **no row**:
  days before an instrument's first bar are `pre_listing`, days listed in `absent_days` carry the declared reason code.
- `hours` = the number of hourly bars in that UTC day. A derived daily bar is **USABLE** iff `hours == 24` **and** `close > 0`
  (PD23). Days with `hours < 24` are gaps handled by PD3 (PD23's `missing_hour_action`).
- A usable day with `quote_volume == 0` is a **stale** bar with reason `no_trade` (PD23): it **counts as a window slot** and
  contributes **0** to the median. `ZEROVOLUSDT` exercises exactly this.
- `bars_hourly_probe.csv` carries the real hourly rows only where the hourly structure itself is asserted: the last complete
  day before D1, PART23's 23-hour first day, the zero-volume day, and two **hypothetical** rows for the D86 strict inequality.
  Minutes are not needed and are not provided. On every probed day the hourly rows reconcile exactly with the daily aggregate
  (`quote_volume` sums, `hours` counts, `close`), and the oracle checks that.
- `close` is constant per instrument except for declared overrides; PB2 does not use returns, so no return realism is claimed
  (PB5 owns returns). Every close is `> 0`, as PD23 says a zero-price bar never exists on this venue; the zero-close clause is
  exercised by a declared **hypothetical** probe only.

### 2.3 Instrument inventory (scenario A, 87 instruments)

Roles are the *intended* status; the exact outcome per decision is in `01_eligibility.yaml`.

| group | symbols | role |
|---|---|---|
| RANK | `PERP01USDT`..`PERP43USDT` | plain USDT perps, constant daily quote volume `10,000,000 + (44-k) x 300,000` (so `PERP01USDT` 22,900,000 down to `PERP43USDT` 10,300,000), gap-free 2023-11-01..2024-02-01; all pass every condition and all survive the cut |
| TIE | `TIEB10USDT`, `TIEB1USDT`, `TIEB2USDT`, `TIEB3USDT` | exactly equal median 10,100,000: the PD5 boundary tie (section 4) |
| RANK_BELOW_TIE | `PERP44USDT`..`PERP48USDT` | 10,050,000 .. 10,010,000: above the $10M threshold, below the tie group, so always cut by the top-50 rule |
| RANK_LOW | `PERP49USDT`..`PERP53USDT` | 9,900,000 / 9,500,000 / 9,000,000 / 8,000,000 / 5,000,000: `below_median_daily_quote_volume` |
| USDC_MARGIN | `ETHUSDC`, `SOLUSDC` | USDC-margined linear perps: both eligible, ranked at par with USDT (PD28); `SOLUSDC` 9,750,000 fails the threshold |
| DATED | `XYZUSDT_210625`, `BTCUSDT_210625` | `BASEQUOTE_YYMMDD` dated delivery contracts: `not_perpetual_dated_delivery` (PD25) |
| SETTLED | `AERGOUSDTSETTLED`, `AERGOUSDTSETTLEDSETTLED` | archive artifacts incl. the doubled one: `archive_settled_artifact` (PD25) |
| PLAIN_OF_SETTLED_PAIR | `AERGOUSDT` | the plain symbol beside the `*SETTLED*` pair: never concatenated (section 6) |
| NON_ASCII | `哈基米USDT` | non-ASCII symbol with klines but no mark files: `mark_or_funding_coverage_missing` |
| STABLECOIN | `USDCUSDT`, `TUSDUSDT` | stablecoin underlyings: `stablecoin_underlying` (PD7, conditional) |
| LEVERAGED_TOKEN | `BTCUPUSDT`, `ETHDOWNUSDT`, `ADADOWNUSDT` | leveraged-token names (PD7, conditional); `ADADOWNUSDT` also fails liquidity (order-sensitive) |
| SCALED_1000 | `1000SHIBUSDT`, `1000PEPEUSDT` | `1000X` = denomination scaling (multiplier 1000), **never** a leveraged token |
| COVERAGE | `NOMARKUSDT`, `NOFUNDUSDT`, `NOKLINEUSDT` | klines without marks / without funding / marks without klines (`mark_or_funding_coverage_missing`, and for `NOKLINEUSDT` also the history and window conditions) |
| HISTORY | `NEW90USDT` (90 bars), `NEW89USDT` (89), `PART23USDT` (89, 23-hour first day), `LATEUSDT` (first bar 2024-01-10) | the >= 90 rule and the PD23 usability rule |
| GAP | `GAPINUSDT` (no bar 2024-01-15), `STOP17USDT` (no bar 2024-01-31) | PD3 gaps; `STOP17USDT` is the PD17 entry-stop case |
| LIQUIDITY | `MEDEQUSDT` (median exactly 10,000,000), `MEDBELOWUSDT` (median 9,999,999.99), `ZEROVOLUSDT` (a zero-volume day) | the inclusive threshold and PD23 |
| MULTI | `MULTIUSDT`, `MULTI2USDT`, `META1USDT` | multiply failing instruments that exercise the attribution order |

Scenario B: `S01USDT`..`S22USDT`, plain perps with constant daily quote volume 30,000,000 down to 10,500,000 for `S01`-`S19`,
`S20USDT` with a monthly schedule, `S21USDT` (9,500,000) and `S22USDT` (5,000,000) below the threshold.

**The instrument master row** ([G p.7] table contract, [G p.14] identity; one per instrument in `00_inputs.yaml`): `symbol`,
`instrument_id` (`binance_usdm:<SYMBOL>`), `contract_type` (`PERPETUAL` for perpetuals, `CURRENT_QUARTER` for the dated
delivery contracts, `null` for the archive artifacts, which have no `exchangeInfo` entry), `margin` (`linear`; inverse
contracts are out of scope, [G p.17]), `quote_asset`, `settlement_currency`, `multiplier` (1000 for the `1000X` contracts),
`tick_size`, `lot_step`, `onboard_date`, `status` (`TRADING` / `CLOSED` / `UNKNOWN`), `effective_interval`
(`{from: onboard_date, to: null}`, never overlapping), `archive_family`, `metadata_confidence`
(`first_archived_bar_is_observed_history_not_listing_time`, `last_archived_bar_is_not_an_announced_delisting`,
`current_spec_applied_to_history` = true, PD8) and an **`evidence_pointer`** naming the archive listing and the
`exchangeInfo` snapshot row, flagged `current_only`. Variants for the specials: `lot_step: null` (`META1USDT`) and
`contract_type: null` (the `*SETTLED*` artifacts) exercise the "a missing field excludes with a reason code, never a default"
rule.

### 2.4 Coverage condition (PD26)

An instrument is eligible only if **mark-price coverage and funding coverage exist** over the decision and holding window.
Coverage is a declared measured input here (the source-by-instrument matrix the plan asks [G p.13] PB1 to publish), carried as
three booleans per instrument and listed in `06_families_and_coverage.yaml`; the fixture does not re-measure it from raw files.
An instrument lacking either is excluded with `mark_or_funding_coverage_missing`.

## 3. Expected headline results

Scenario A (87 instruments; `eligible` = the frozen 50, `excluded` = 37):

| decision | eligible | pass every condition before the cut | cut by the top-50 rule | not computable | excluded notional (USD) | trend-signal skips (PD22) |
|---|---|---|---|---|---|---|
| D1 `2024-01-31` | 50 | 59 | 9 | 8 | 323,697,999.99 | 2 (`NEW90USDT`, `ZEROVOLUSDT`) |
| D2 `2024-02-01` | 50 | 60 | 10 | 9 | 308,999,999.99 | 2 (`NEW89USDT`, `PART23USDT`) |
| D3 `2024-02-02` | 50 | 60 | 10 | 9 | 308,999,999.99 | 0 |

Primary-reason breakdown (sums to `excluded` = 37 at every decision):

| primary reason | D1 | D2 | D3 |
|---|---|---|---|
| `archive_settled_artifact` | 2 | 2 | 2 |
| `below_median_daily_quote_volume` | 11 | 11 | 11 |
| `below_min_observed_days` | 6 | 3 | 3 |
| `incomplete_feature_window` | 0 | 2 | 2 |
| `invalid_or_missing_metadata` | 0 | 0 | 0 |
| `leveraged_token` | 2 | 2 | 2 |
| `mark_or_funding_coverage_missing` | 3 | 3 | 3 |
| `not_perpetual_dated_delivery` | 2 | 2 | 2 |
| `outside_top_50` | 9 | 10 | 10 |
| `stablecoin_underlying` | 2 | 2 | 2 |

Failing-reason **incidence** (the number of instruments whose failure list contains the code; it exceeds `excluded` because
multiply-failing instruments appear once per code): D1 `incomplete_feature_window` 4, `invalid_or_missing_metadata` 5,
`mark_or_funding_coverage_missing` 5, `leveraged_token` 3, `outside_top_50` 9, the rest as above; D2/D3
`incomplete_feature_window` 5, `invalid_or_missing_metadata` 5, `below_min_observed_days` 3, `incomplete_feature_window`
2 as primary.

Rank turnover (PD15, section 5): D1 -> D2 **1/13**, D2 -> D3 **0**.

Scenario B (22 instruments):

| decision | qualifying | cross-sectional benchmark | single-instrument trend | reported equity (USD) |
|---|---|---|---|---|
| B1 `2024-05-15` | 19 | **SUSPENDED** (`fewer_than_min_qualifying_contracts`) | continues | 1,000,250 |
| B2 `2024-05-16` | 20 | active | continues | 1,000,270 |

PD17: **1** entry stop in the decision sequence (`STOP17USDT` at `2024-02-01`).

## 4. The PD5 ranking and the boundary tie

Sort key: **30-day median daily quote volume descending, then instrument id (`binance_usdm:<SYMBOL>`) ascending by CODE
POINT**; the top-50 cut is applied **after** the tie-break (PD5). Instrument ids sort as strings, so
`binance_usdm:TIEB10USDT` < `binance_usdm:TIEB1USDT` < `binance_usdm:TIEB2USDT` < `binance_usdm:TIEB3USDT`
(`0` is 0x30 and `U` is 0x55, so `TIEB10USDT` precedes `TIEB1USDT` — a **numeric** tie-break would put `TIEB1USDT` first).

At D1 the four tied instruments occupy **ranks 50, 51, 52, 53**: rank 50 is the last surviving rank, so the tie-break decides
the membership — `TIEB10USDT` is eligible and `TIEB1USDT`, `TIEB2USDT`, `TIEB3USDT` are excluded with `outside_top_50`. At D2
and D3 two more instruments push the whole tied group below the cut, so all four are cut. Both shapes are asserted.

Invariance probes (also in file 02): removing `NEW89USDT`, `LATEUSDT` or `NOKLINEUSDT` from the input leaves the rank of every
other ranked instrument unchanged, and reversing the input order gives an identical rank map.

## 5. Excluded notional, the not-computable series and turnover

**Excluded notional (PD14 v2)** = per decision, the sum over instruments failing the starter rule of their 30-day median
daily quote volume in USD. An instrument whose median is **not computable** is **never zero-filled**: it is a separate,
reason-coded count and series. The fixture treats the three causes the plan enumerates — pre-listing, an incomplete 30-slot
window, and an **excluded archive family** — as not computable; the last one means a `*SETTLED*` or dated-delivery directory
contributes nothing to the sum even though its directory carries klines (see U-B2-7).

D1 contributors total 323,697,999.99 over 29 instruments; the 8 not-computable instruments are
`XYZUSDT_210625`, `BTCUSDT_210625`, `AERGOUSDTSETTLED`, `AERGOUSDTSETTLEDSETTLED`, `LATEUSDT`, `GAPINUSDT`, `MULTIUSDT`,
`NOKLINEUSDT`. At D2/D3 `STOP17USDT` joins them (9) and the sum falls to 308,999,999.99 because `NEW89USDT` and `PART23USDT`
become eligible while `TIEB10USDT` is pushed below the cut.

**Rank turnover (PD15)** = `|M_t △ M_{t-1}| / |M_t ∪ M_{t-1}|`.

## 6. Symbol families, PD7 and the never-concatenate rule

- **Dated delivery** `BASEQUOTE_YYMMDD` (`XYZUSDT_210625`, `BTCUSDT_210625`) -> `not_perpetual_dated_delivery`.
- **Archive artifacts** whose symbol ends in `SETTLED` or `SETTLEDSETTLED` (`AERGOUSDTSETTLED`, the real
  `AERGOUSDTSETTLEDSETTLED`) -> `archive_settled_artifact`.
- 2 dated + 2 settled in this reduced world; the **real** archive holds 52 and 17 (plan facts table, D87) — the fixture
  asserts only its own counts and says so in file 06.
- **Never concatenate**: `AERGOUSDT` and `AERGOUSDTSETTLED` are separate instrument ids that carry bars on the same 93 days
  (the whole scenario-A calendar); merging them would double-count every one of those days and produce a single instrument with
  93 + 93 bars where 93 exist. The fixture asserts the separation, not a merge.
- **PD7 structure** is asserted, the two lists are **not decided** (section 7).

## 7. CONDITIONALITY: the PD7 lists are INPUT PARAMETERS

When this fixture was authored, `specs/crypto_spec.yaml` carried `unresolved.stablecoin_underlying_list` and
`unresolved.leveraged_token_pattern_list` as unresolved rows with the note that PB2 finalises them. The spec now
(FROZEN_v3; the lists finalised in v2, D110) carries both as value rows, and its own note on the pattern list says the
list "binds in the PB2 fixture world": the seven stablecoins are exactly the fixture's proposed default, and the frozen
pattern list is the four patterns plus two measured `!` exemptions (JUPUSDT, SYRUPUSDT) that match no instrument in this
world, so a test binding the conditional cases to the frozen lists resolves them exactly as this file's illustration
does. This fixture therefore carries the lists as **input parameters** in `00_inputs.yaml`
(`pd7_parameters`) and marks every dependent case in `06_families_and_coverage.yaml` with a `binding:` field:

| case | classification | binding |
|---|---|---|
| `1000SHIBUSDT`, `1000PEPEUSDT` | denomination scaling (multiplier 1000), `leveraged_token: false` | **unconditional** — the PD7 `thousand_x_prefix_rule` is frozen in the spec ("denomination scaling, never a leveraged token") |
| `USDCUSDT`, `TUSDUSDT` | `stablecoin_underlying: true` | **conditional** — binds only once the frozen list contains `USDC` / `TUSD` |
| `BTCUPUSDT`, `ETHDOWNUSDT`, `ADADOWNUSDT` | `leveraged_token: true` | **conditional** — binds only once the frozen pattern list matches `*UPUSDT` / `*DOWNUSDT` |

The fixture ships a *proposed* default list (`USDT, USDC, BUSD, DAI, TUSD, FDUSD, USDP` and
`*UPUSDT, *DOWNUSDT, *BULLUSDT, *BEARUSDT`) **for illustration only**, taken from the PD7 text's own examples. A test must
bind the conditional cases to the list PB2 freezes, not to this file's defaults. `verify_oracle.py` asserts the
*unconditional* part (no `1000X` name is ever a leveraged token) and the *structure* of the conditional part (which
instrument depends on which entry); it also asserts that if a frozen list omits `USDC`/`TUSD` then those two instruments stop
carrying `stablecoin_underlying` and continue through the remaining stages.

## 8. Worked examples (calculator values; `verify_oracle.py` asserts each)

- **The window at D1** is `2024-01-01`..`2024-01-30`: 30 days ending at the cutoff `2024-01-30` (the last day whose derived
  daily bar has `close_time` strictly before `2024-01-31T00:00:00.000Z`, PD6 + D86).
- **`NEW90USDT` exactly 90 bars.** First archived bar `2023-11-02`; every day 24/24 hours with close 7.00 > 0. Days
  `2023-11-02`..`2024-01-30` = 29 (November) + 31 (December) + 30 (January) = **90** >= 90: **eligible**, and skipped for the
  trend signal because 90 returns need 91 closes (PD22).
- **`NEW89USDT` 89 bars.** First archived bar `2023-11-03` -> 28 + 31 + 30 = **89** < 90 -> `below_min_observed_days`; at D2
  28 + 31 + 31 = **90** -> eligible.
- **`PART23USDT` 23/24 hours.** Its first day `2023-11-02` has hourly bars `00:00`..`22:00` only (last `close_time`
  `2023-11-02T22:59:59.999Z` = 1,698,965,999,999 ms): the derived daily bar is **unusable**, so the instrument has the same
  89 usable days as `NEW89USDT` even though its first calendar day is one earlier.
- **The inclusive median.** `MEDEQUSDT` alternates 9,999,990 / 10,000,010, so the 30 ordered slots are 15 of each and the PD4
  median is `(9,999,990 + 10,000,010)/2 = 10,000,000` -- **equal** to `median_daily_quote_volume_min`, and the working choice
  is `>=`, so it **passes** (it is then cut by the top-50 rule because 10,000,000 is the lowest surviving-rank value at D1).
  `MEDBELOWUSDT` alternates 9,999,979.98 / 10,000,020.00 -> `(9,999,979.98 + 10,000,020.00)/2 = 9,999,999.99`, one cent below,
  -> `below_median_daily_quote_volume`.
- **The D86 instant.** The last hourly bar of `2024-01-30` closes at `23:59:59.999Z` =
  `1,706,659,199,999` ms = `1,706,659,200,000 - 1`, and `1,706,659,199,999 < 1,706,659,200,000`, so the day is visible at the
  `2024-01-31T00:00:00.000Z` decision. A row closing exactly at `1,706,659,200,000` would **not** be visible
  (`1,706,659,200,000 < 1,706,659,200,000` is false); with the venue convention it does not occur, so the fixture asserts it
  with a **hypothetical** row.
- **The zero-volume day.** `ZEROVOLUSDT` on `2024-01-20` has 24/24 hours, close 15.00 > 0 and total quote volume 0: a
  **usable** stale bar (`no_trade`). Its window's 30 ordered slots are `0` once and 11,952,000 twenty-nine times, so positions
  15 and 16 are both 11,952,000 and the median is 11,952,000.
- **The PD4 probes.** On the multisets `1..29`, `1..30`, `1..31` the rule gives 15, `31/2` and 16 respectively. The
  eligibility window is fixed at 30 slots, so it is **always** even; the odd branch is exercised only by these probes.
- **The boundary tie.** At D1 the four instruments with median 10,100,000 occupy ranks 50-53; PD5's id-ascending tie-break
  (code point) keeps `TIEB10USDT` at rank 50 and cuts `TIEB1USDT`, `TIEB2USDT`, `TIEB3USDT`.
- **Turnover D1 -> D2.** Entering: `NEW89USDT`, `PART23USDT`; leaving: `STOP17USDT`, `TIEB10USDT`; so `|M2 △ M1| = 4` and
  `|M2 ∪ M1| = 50 + 50 - 48 = 52`, hence `4/52 = 1/13`. D2 -> D3 changes nothing (`0`).
- **Excluded notional D2.** `D1 - 12,450,000 (NEW89USDT becomes eligible) - 12,348,000 (PART23USDT) + 10,100,000
  (TIEB10USDT is pushed below the cut) = 323,697,999.99 - 24,798,000 + 10,100,000 = 308,999,999.99`. `STOP17USDT` joins the
  not-computable series, not the sum, because its window then has 29 usable slots.
- **The min-20 flip.** `S20USDT` runs 12,000,000/month except April 2024 at 9,000,000. The B1 window is 16 April days + 14 May
  days, so positions 15 and 16 are both 9,000,000 -> median 9,000,000 (fails). The B2 window is 15 + 15, so positions 15 and 16
  are 9,000,000 and 12,000,000 -> median `(9,000,000 + 12,000,000)/2 = 10,500,000` (passes). The qualifying count goes
  **19 -> 20** and the benchmark goes **suspended -> active**.
- **The reported book.** Cost basis `20 x 95.00 + (-10) x 60.00 + 5 x 200.00 = 1,900 - 600 + 1,000 = 2,300`; cash
  `1,000,000 - 2,300 = 997,700`. At B1 the marks are 100.00 / 50.00 / 210.00 -> market value `2,000 - 500 + 1,050 = 2,550` and
  equity `1,000,250`. At B2 `S01USDT` closes at 101.00 -> `2,020 - 500 + 1,050 = 2,570` and equity `1,000,270`. The suspension
  does not change the book. **No traded notional is reported**: PB2 takes no trading decision, so the [G p.8] per-event
  convention is satisfied with holdings (signed quantity), mark, market value, cash and equity and nothing else; fills, fees
  and funding belong to PB3.

## 9. Assertions the PB2 test must perform

1. Every value in files 01-06 on the **exact fraction**; strings, integers, booleans and null exactly; reason codes and lists
   exactly; list order as stated.
2. **All failures, not only the primary**: for every excluded instrument `failing_reasons` equals the full list in the
   proposed attribution order, `primary_reason` is its first element, and `failing_reasons_set` is the order-independent set.
   A test that freezes a different order must assert the set and the instruments it re-labels (file 01 `order_sensitive`).
3. **The cut is last**: an instrument with any earlier failure never carries `outside_top_50`.
4. **The tie-break is code point**: `binance_usdm:TIEB10USDT` precedes `binance_usdm:TIEB1USDT`. A numeric tie-break changes
   the D1 eligible set and must fail.
5. **Missing is never zero**: every not-computable instrument has `median: null` and appears in the PD14 v2 series; the sum of
   the contributor medians equals `excluded_notional`.
6. **Turnover**: `|M_t △ M_{t-1}| / |M_t ∪ M_{t-1}|`, with `1/13` then `0`.
7. **PD22**: an eligible instrument with fewer than 91 usable daily bars is **skipped** for that decision but stays in the
   eligible universe and in the benchmark membership; it is never excluded.
8. **PD17**: at the first decision where an instrument fails the PD3 completeness rule its entries stop; exactly one such stop
   exists in this decision sequence.
9. **The min-20 suspension**: 19 qualifying -> the cross-sectional benchmark is suspended for that decision, single-instrument
   trend continues, existing holdings are reported separately and unchanged; 20 qualifying -> active.
10. **PD25**: the dated-delivery and `*SETTLED*` directories are classified and excluded with their codes and are never merged
    with the plain symbol; the published counts match this world.
11. **PD7**: no `1000X` name is a leveraged token; the conditional cases bind to the frozen lists, not to this file's defaults.
12. **Look-ahead**: re-running with every bar at or after the cutoff replaced by an extreme value changes nothing; the D86
    boundary is asserted both ways.
13. **Determinism**: two runs give byte-identical outputs; no clock, no randomness.

## 10. Independence and how the files were verified

`build_fixture.py` and `verify_oracle.py` are two separate implementations written by the fixture author without reading
`src/`. The oracle regenerates every bar from the declared rules and compares it with the CSV row by row, reconciles the
hourly probe file with the daily aggregates, re-implements the whole eligibility pipeline (usable-day sets, slicing medians,
its own sort key, its own PD7 and family classifiers), re-derives every count, ranking, tie group, notional sum, turnover,
suspension, mark and equity, and then checks the encoding (every number under a derivation, `decimal_is_exact` consistent with
the fraction, no NaN/infinity, the ten-code fixture vocabulary — the ten v1 codes the fixture uses, of the frozen eleven
(section 1) — `(instrument_id, day)` uniqueness). It ends with planned counts written
as **independent literals** (50/50/50 eligible, 59/60/60 before the cut, 9/10/10 cut, 8/9/9 not computable,
323,697,999.99 / 308,999,999.99, 1/13 and 0, 19/20 qualifying, 1,000,250 / 1,000,270, one PD17 stop) so that a silent edit of
the world is caught. A mutation check (a median, the observed-day count, a primary reason, the tie order, a rank, the turnover,
the notional, a PD4 probe, the suspension flag, the equity, a family label, a CSV bar row, a probe `close_time`, a removed
derivation) is detected in every case.

## 11. UNRESOLVED / spec ambiguities, and what is not fixtured

**Nothing below was silently decided.** Items marked STOP are the ones a later reviewer must settle; the fixture states which
reading it encodes so a change is mechanical and visible.

**STOP items**

- **U-B2-1 Attribution order.** PB2 has not frozen an order for the starter rule's conditions, and `specs/crypto_spec.yaml`
  has no `base_exclusion_attribution_order` analogue to the equity spec's P-W4 row. This fixture applies the conditions in the
  order `docs/plan_phase0b.md` PB2 and [G p.14] **list** them:
  `archive_family -> observed_history -> liquidity_median -> feature_window -> instrument_metadata -> coverage ->
  stablecoin -> leveraged_token -> top_50_cut`. The first failure is the primary reason and every failure is listed. Under a
  different frozen order the `primary_reason` of the 11 (D1) / 10 (D2, D3) `order_sensitive` instruments could move, and
  nothing else changes; file 01 lists them and also publishes the order-independent `failing_reasons_set`.
- **U-B2-2 The PD7 lists.** See section 7. `unresolved.stablecoin_underlying_list` and
  `unresolved.leveraged_token_pattern_list` were PB2's to fill with per-instrument evidence; the spec's v2 (D110) now
  carries both as value rows (the pattern list adds the two measured `!` exemptions, which match no instrument in this
  world), and the fixture's input-parameter treatment and the conditional cases are unchanged.
- **U-B2-3 A partial first day and PD3.** PD23 says "a day with a missing/failed hour is a gap handled by PD3", so
  `PART23USDT` carries **both** `below_min_observed_days` and `incomplete_feature_window` at D1. A builder that treats the
  first (partial) day as a listing artefact rather than a gap must drop the second code; the fixture's primary reason does not
  change under either reading in this world.
- **U-B2-4 Odd-count medians have no eligibility instance.** The liquidity window is fixed at 30 slots, so PD4's odd branch is
  never reached by an eligibility decision; `04_boundaries.yaml` probes the function on independent 29- and 31-element
  multisets and says so. Whether PB2 wants such probes at all is undecided.
- **U-B2-5 Existing holdings when the benchmark is suspended.** [G p.14] requires the question to be "defined separately from
  whether new positions can be opened"; the plan does not define it. The fixture asserts only the *separation*: the benchmark is
  suspended, single-instrument trend continues, the existing book is reported separately with its marks, cash and equity, and
  new entries are a separate decision it does not invent. Whether the trend book actually trades, and whether the book is held,
  hedged or reduced, is **STOP**.
- **U-B2-6 Does a gap outside the window make an instrument ineligible?** PD3's "all >= 90 observed-history days must be present
  and usable" is read here together with [G p.14]'s "at least 90 days of observed history" as **gap-free history**, so
  `GAPINUSDT`'s single outage day (`2024-01-15`) leaves 89 usable daily bars and it fails **both** `below_min_observed_days`
  and `incomplete_feature_window`. Under the alternative reading (only the 30-day window must be complete) it would fail only
  `incomplete_feature_window`. This is plan ambiguity 4; the fixture pins one reading and flags it. `STOP17USDT` at D2 is the
  reading-independent case (91 usable days, primary `incomplete_feature_window`).
- **U-B2-7 Do excluded archive families belong in the excluded-notional sum?** PD14 v2 lists "excluded family" among the
  not-computable causes, so a `*SETTLED*` or dated-delivery directory contributes **nothing** to the sum even though its
  directory carries klines and a median could be computed. A builder that computes their median would report
  402,697,999.99 at D1 instead of 323,697,999.99.
- **U-B2-8 Are top-50-cut instruments "failing the starter rule"?** The fixture reads [G p.14]'s "Select at most the top 50 by
  that lagged liquidity measure" as part of the starter rule, so cut instruments contribute their median to the
  excluded-notional sum (they have one). PD14 v2 names the plot but not its membership.
- **U-B2-9 `onboard_date` semantics.** [G p.14] distinguishes the first archived bar (observed history) from the listing time.
  The fixture counts observed history from the first archived bar and uses `onboard_date` only for the metadata condition
  (`onboard_date` before the decision). Whether an `onboardDate` that is much later than the first archived bar should
  exclude an instrument on its own is not specified, and no fixture instrument is in that state.

**Disclosed readings, not blockers**

- **U-B2-10 Reduced synthetic world.** 87 and 22 instruments, 93- and 105-day calendars. The real archive counts (1,056 UM
  kline directories, 988 funding, 1,039 mark, 52 dated-delivery, 17 `*SETTLED*`) are cited in file 06 as facts, not reproduced.
- **U-B2-11 The `close > 0` clause of PD23** is not exercised by a real day (PD23: a zero-price bar never exists on this
  venue). It is asserted through a declared **hypothetical** probe.
- **U-B2-12 The equal-to-`t` `close_time`** does not occur with the venue's last-millisecond convention (D86). It is asserted
  through a declared **hypothetical** probe row.
- **U-B2-13 Gap classification from source evidence.** [G p.14] requires a missing bar to be *classified* from source evidence.
  Here the reason codes (`outage`, `no_trade`) are declared inputs in `00_inputs.yaml`; the classifier itself is not exercised.
- **U-B2-14 The membership log** is produced as file 01 plus file 02; the plan's requirement that a decision be *reproduced from
  its recorded inputs* is satisfiable from this directory, but the fixture does not contain a log writer.
- **U-B2-15 Base lineage.** This directory was authored in a git worktree branched from `main`, where
  `docs/plan_phase0b.md` and `specs/crypto_spec.yaml` do not exist (they live on `claude/phase0b` and were read with
  `git show`). Nothing in the fixture depends on the branch; the manifest covers only this directory.

**Not covered (out of scope of PB2's fixtures)**

The ledger, holdings, funding, P&L and equity paths beyond the suspension book (PB3); costs, capacity, risk limits and the
stress fixtures (PB4); the three baselines, the venue return benchmark and the baseline report (PB5); the Gate B record (PB6);
the bias diagnostic *plot* (only the reconstructed universe that feeds it is produced); the `exchangeInfo` snapshot itself and
the raw Zip/`.CHECKSUM` layer (PB1); the spot fallback (PB5/PD29); inverse contracts ([G p.17] different payoff, out of scope);
the real archive byte counts.

## 12. How to use

`python3 tests/fixtures/hand/pb2/verify_oracle.py` (exit code 0, prints `checks: N` and `ALL AGREE`) and, inside this
directory, `sha256sum -c MANIFEST.sha256`. A PB2 test loads `00_inputs.yaml` (parameters, instrument table, bar rules) plus
`bars_daily.csv` / `bars_daily_scenario_b.csv` (`Fraction(close)`, `Fraction(quote_volume)`, `int(hours)`) and
`bars_hourly_probe.csv`, builds the instrument master, runs the frozen starter rule at each 00:00 UTC decision, and compares
every number in files 01-06.
