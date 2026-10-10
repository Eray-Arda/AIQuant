# AI Quant — Phase 0B Implementation Plan (Crypto mechanics → Gate B)

## Context

Phase 0B answers one question: **does the engine account correctly for the target crypto market?** [G p.2]. The required product is a **historical universe, crypto baselines and an event ledger** [G p.2], ending in a signed **Gate B** record [G p.2, 34]. **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (v1.0, 4 Oct 2026, 39 pp.) and takes precedence over everything else; **[O]** = `Project Documents/AI Quant.pdf` applies only where [G] is silent. Page numbers are PDF pages (= printed footer "NN / 39"). Pages 13–19 are the 0B core; this plan mirrors `docs/plan_phase0a.md` in structure and rigor.

0B is not an alpha search: no LLM, no strategy search, no learned parameters. Its three baselines are fixed, deterministic rules whose purpose is "to validate mechanics and provide a target-market baseline" [G p.15, 16]. "Permit crypto work after the shared engine passes and limitations are documented, provided no unverified equity data or learned equity parameters determine crypto search settings" [G p.12]. The shared engine passed (Gate A1 evidence, WP3 v1.3, runner oracle), E1–E3 are documented, and crypto settings come from the new crypto spec only.

Start conditions already decided by the controller (`docs/status.md` §4, 2026-10-11), reproduced here so the plan is self-contained:

- 0B proceeds now on the [G p.12] permission above; 0A closure (D79 implementation, runner phase 2, WP11–WP13) runs **in parallel** (status §4.2, §4.4).
- Crypto parameters live in a **new** `specs/crypto_spec.yaml`; `specs/calibration_spec.yaml` stays FROZEN_v1 and its loader refuses other statuses (status §4.3, D66).
- Work happens on `claude/phase0b`; parallel WPs use worktree isolation and topic branches merged only after `make check` is green (status §4.1).
- The user is AFK as of 2026-10-11. [G p.3] requires defaults to be frozen before any result is viewed; the controller therefore froze the values in section 5 under that mandate. Each carries **"user review pending"** and is recorded in `specs/crypto_spec.yaml` and the decision log.

One recorded conflict applies throughout: **cash-and-carry is not a guaranteed funding yield** — funding can change sign, schedules vary, basis can move, and separate accounts can liquidate despite a market-neutral aggregate position; record actual funding events and capital committed to both legs [G p.3] (traceability C4, updated for 0B by PB0).

### Facts verified while planning (not assumed)

Rows 1 and 6–7 were re-probed by the plan author on 2026-10-11; all rows reproduce the orchestrator's verification list of 2026-10-11.

| Check | Result | Consequence |
|---|---|---|
| Archive reachability and layout | `https://data.binance.vision` reachable. Monthly archives exist for `klines` (1h), `fundingRate`, `markPriceKlines` under `data/futures/um/monthly/...`, plus `data/spot/monthly/klines/...`; a `.CHECKSUM` file (sha256, standard `sha256sum -c` format — the BTCUSDT 1h 2023-01 line reads `b9ac60cc...  BTCUSDT-1h-2023-01.zip`) sits next to every zip; daily files exist for the incomplete current month (`data/futures/um/daily/...`). Exact URL shapes confirmed by HEAD: klines/fundingRate/markPriceKlines/spot/daily all 200. | PB1 can build the archive adapter, checksum verification and monthly/daily reconciliation exactly as [G p.13] specifies. |
| Symbol enumeration | S3-style listing `https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?delimiter=/&prefix=...` works, paginated with NextMarker. As of today: 1056 UM monthly klines symbol directories, 988 fundingRate, 1039 markPriceKlines (includes non-ASCII symbols such as 哈基米USDT). Delisted instruments stay in the archive (BTSUSDT monthly klines 2023-01 returns 200). | The archive is the historical symbol evidence for PB2; `exchangeInfo` proves only the current universe [G p.14]. |
| Feed schemas | UM kline CSV: no header, 12 columns (`open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore`), futures timestamps in **milliseconds**. fundingRate monthly CSV: header `calc_time,funding_interval_hours,last_funding_rate`, same ms timestamps. markPriceKlines: same 12-column layout, volume fields are 0. The SPOT archive switched to **microsecond** timestamps (verified in `BTCUSDT-1h-2025-02.zip`); the futures unit did not change. | Schema contracts per feed (PB1); timestamp units must be **detected, never assumed** [G p.13], fixtures for both units. |
| `fapi.binance.com` REST | Reachable. `exchangeInfo` carries `contractType=PERPETUAL`, `status`, `onboardDate`, `pricePrecision`, `quantityPrecision`, filters; `fundingRate` returns `fundingTime` (ms), `fundingRate`, `markPrice`, `rateType`. | Gap-filling and "last returned timestamp" recording [G p.13]; PB2 metadata and the verification hand-check. |
| Kraken | Public REST reachable (spot OHLC); the documented Kraken OHLCVT archive is the [G p.13] spot fallback and is **not** a perpetual substitute. | The spot-only branch fires only if its [G p.13] trigger conditions do; carry legs use Binance spot klines (same venue). |
| Host | macOS; `uv` 0.13.0; project Python 3.11 via `uv` (system `python3` is 3.12.6 — always use `uv run`); `/sbin/sha256sum` works; git tree clean at `ce828ae` apart from untracked `Project Documents/` and `docs/status.md`; `.env` holds `SIMFIN_API_KEY`/`SEC_USER_AGENT` (values never printed). `data/` does not exist on this host (previous container lost). | 0B needs **no key** (public archives); `data/` is created by PB1 and stays gitignored; snapshot ids created now are the Gate B evidence [G p.5]. |
| Size estimate (**engineering estimate, not measured**) | Full-history UM monthly downloads ≈ several GB compressed, ~10–15 GB unpacked; 214 GiB free measured on this host. [G p.32] sizing: ~5.26M instrument-bars for 100 instruments over six years of hourly data, ≈337 MB for eight dense Float64 fields alone. | PB1 enumerates first and records real byte sizes before the full pull [G p.13]; concurrency is capped from a measured slice [G p.32]. |

### Spec ambiguities found while planning (PB0 records each in the traceability register)

1. **[G p.17] funding notation.** "At a funding event with signed rate f and settlement mark M, the position's cash flow is −q times M times f" is read as M = the settlement **mark price**, so `−q·M·f` is a cash amount. The PB1 slice (one real settlement, [G p.33]) and the PB3 always-short fixture must both reconcile a hand-computed payment before any baseline runs.
2. **[G p.14] "above $10 million" vs [G p.35] `median_daily_quote_volume_min: 10000000`.** "Above" is exclusive, the manifest field name is inclusive. Working choice: **≥** (inclusive), with a boundary fixture; if the user prefers exclusive, exactly one comparison changes and the spec row records it.
3. **[G p.16] signal price basis vs [G p.17] marking.** "Daily close-to-close returns" for the trend signal is not specified against mark or trade prices, while the ledger marks positions. Working choice: signals and baseline returns use **daily trade closes** (derived per PD2); valuations, P&L and funding settlement marks use `markPriceKlines`; the [G p.19] mark/trade dislocation stress measures the difference.
4. **[G p.14] "≥ 90 days observed history" vs "complete required feature windows".** The two conditions overlap; PD3 reads them together as gap-free. The alternative (gaps allowed when the feature windows are complete) is a one-line relaxation if the user prefers it at review.
5. **[G p.15] "lagged membership" comparator.** No lag length is given; PD18 fixes a one-decision lag.
6. **[G p.16] "trailing seven-day realized funding sum".** No boundary rule is given; PD19 fixes the window and the strict-before-decision rule.
7. **[G p.13] "reconcile overlaps".** Defined here as: overlapping hourly bars from the monthly archive and the daily files must be equal after unit normalization; a mismatch stops the release with `schema_error` until classified (PB1 test).
8. **[G p.14] "the lagged liquidity measure" for the top-50 cut.** The guide does not restate which measure; it is read as the same 30-day median daily quote volume used in the rule, so the ranking input and the eligibility input are one series.

---

## 1. Ground rules (apply to every agent and every work package)

1. **Precedence:** [G] over [O]; conflicts are logged in `docs/traceability.md`. Cash-and-carry is not a guaranteed funding yield [G p.3] — record actual funding events and capital committed to both legs (C4).
2. **No invented numbers.** Every threshold cites a [G] page or the section-5 label "proposed default — frozen by the controller (user AFK mandate 2026-10-11), user review pending". Nothing is changed after a baseline number is viewed [G p.3, 16].
3. **Do not assume coverage.** Coverage is a measured output [G p.13]; never substitute a survivor and never assume every advertised file exists for every contract and year [G p.13, 14].
4. **Missing is not zero.** The shared reason-code vocabulary applies ([G p.7]: `pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown`); a stale valuation is carried with a flag, never forward-filled into an executable price or nonzero capacity [G p.14].
5. **Immutability.** A refreshed vendor file is a new snapshot with a new id; old evidence is never overwritten [G p.5]. Replacement versions are saved [G p.13]. Failed results are preserved [G p.12].
6. **Units and signs are detected and tested, never assumed** ([G p.13] timestamp units; [G p.17] funding sign; [G p.33] "validate timestamp units, interval endpoints and funding signs").
7. **One venue, one contract convention** [G p.13]. Venue choice is separate from eventual trading access; 0B performs no live-deployment eligibility review.
8. **No equity leakage.** No unverified equity data and no learned equity parameters determine crypto search settings [G p.12].
9. **Labels are load-bearing.** Verdicts are `VENUE ADAPTATION` with venue/sample/spec version; never call the equal-weight benchmark "total crypto market return"; a low-volume-minus-high-volume sort is a liquidity sort, not the LTW size factor; a volatility target is a convention, not a promise [G p.15, 19].
10. **Determinism.** Nondeterminism is a defect, never a "flaky test". Baselines are frozen (spec hash + code commit) before any agent search [G p.16].
11. **Licensing.** Binance and Kraken rows enter `docs/data_license_register.md` **before** acquisition (the register's own rule); raw market data never enters git ([G p.4, S9–S11]; plan_phase0a §1 rule 8).
12. **Exceptions are narrow and visible** [G p.34]; every open exception appears on the Gate B record's first page as well as the appendix.

## 2. Agent operating model (plan_phase0a §2 applies; 0B deltas)

The agents (`quant-fixture-author`, `quant-builder`, `quant-tester`, `quant-fixer`, `quant-reviewer`; Sonnet 5.5, high effort, D4), the vendored skills (D3) and the per-WP loop (fixture-author → builder → tester → reviewer → fixer, with the main session re-running every test and reading every diff adversarially) carry over unchanged.

0B deltas:

- **Fixture scope.** `quant-fixture-author` writes the crypto hand fixtures under `tests/fixtures/hand/pb*/` with written derivations, an independent `verify_oracle.py` and a `MANIFEST.sha256` — before the WP's production code exists. It may read `docs/`, `specs/` and `tests/fixtures/`, never `src/`.
- **Adapters.** PB1 builders load the security-reviewer / secure-code-guardian checklists: secret-free URLs (D15), the D24 zip/response caps, and WP5's allow-list discipline (D25) for the three endpoints.
- **Review focus.** `quant-reviewer` checks every WP for: look-ahead in eligibility and baselines, funding-sign errors, forward-filled capacity, any number without a citation or the frozen-default label, and any label drift (rule 9).
- **Parallelism.** PB3 ∥ PB4 run as isolated worktrees on topic branches, merged into `claude/phase0b` only after `make check` is green (status §4.1).
- **Escalation.** A spec ambiguity is escalated to the controller, never resolved silently; the fixture-defect vs code-defect vs spec-ambiguity classification of plan_phase0a §2.1 applies.

## 3. Prerequisites and environment

1. **No new secrets.** 0B uses public Binance archives/REST and Kraken public REST only. No 0B path reads `SIMFIN_API_KEY` or `SEC_USER_AGENT`; `.env` values are never printed.
2. **Network re-verification at acquisition time.** [G p.37]: vendor facts describe a check, not a guarantee. A reachability failure defers acquisition; it never weakens a test.
3. **Disk.** 214 GiB free measured 2026-10-11; the full-history estimate fits, but PB1 records real byte sizes in the snapshot registry before the full pull [G p.13].
4. **Persistence.** `data/` is gitignored and absent on this host (status §2). Re-acquisition creates **new** snapshot ids — honest per [G p.5] — so Gate B evidence is only reproducible while `data/raw/` survives; copy it to your own storage if you want the exact Gate B snapshots, as in plan_phase0a §3.

## 4. Repository layout (0B additions)

Everything in plan_phase0a §4 stays. Shared infrastructure is **reused, not rebuilt**: `storage/snapshot.py`, `storage/catalog.py`, `registry/sqlite_events.py`, `clocks.py`, `adapters/http.py` (rate limit, retry/backoff, D15 URL screens), the `gates/` pattern, and the hand-oracle harness (`verify_oracle.py` + `MANIFEST.sha256`, D46).

New (planned names; each WP fixes exact names in `specs/pb*_design.md`):

```
docs/  charter_phase0b.md
specs/ crypto_spec.yaml (versioned; NOT calibration_spec.yaml, status §4.3), pb*_design.md, pb*_conventions.md
src/aiquant/
  adapters/  binance_archive.py (S3-style listing, monthly/daily zips, .CHECKSUM), binance_rest.py (exchangeInfo, fundingRate gap-fill), kraken.py (spot fallback)
  crypto/
    instruments.py      # identity, effective-dated mappings, rename/reuse/migration detection (PB2)
    eligibility.py      # frozen starter rule, min-20 suspension, gap/outage/delisting classification (PB2)
    universe_audit.py   # counts, entrants/exits, rank turnover, excluded notional, bias diagnostic, membership log (PB2)
    funding.py          # settlement events, sign convention, realized vs forecast separation (PB3)
    ledger/  reference.py (slow event reference), engine.py (fast path), costs.py, risk.py (PB3, PB4)
    baselines/  trend.py, xsmom.py, carry.py, venue_benchmark.py, report.py (PB5)
  gates/  gate_b.py (PB6)
tests/ fixtures/hand/pb1/ … pb5/ (YAML + derivations + verify_oracle.py + MANIFEST.sha256), unit/, property/,
       pit/, integration/, regression/, repro/  (0B additions)
reports/gate_b/  (PB6)
data/  (gitignored; created by PB1)
```

## 5. Proposed defaults — frozen by the controller (user AFK mandate 2026-10-11), user review pending

[G] is silent on the parameters below and the work packages need them before any result exists [G p.3]. Values are frozen now, carry this label in `specs/crypto_spec.yaml` and the traceability register (H-rows), and each row's last column is the proposed decision-log text to append when this plan is frozen. **No value here alters a [G] number.**

| # | Parameter | Frozen value | Reason (one line) | Proposed decision-log text |
|---|---|---|---|---|
| PD1 | Timestamp-unit detection rule ([G p.13] mandates detection) | 13-digit integer = ms; 16-digit = µs; any other length or an intra-file inconsistency rejects the file (`schema_error`) | The unit changed for spot in Jan 2025 and differs across feeds; a detector is required, guessing is not | "0B: timestamp unit detected per file (13-digit ms / 16-digit µs); ambiguous files rejected; no unit assumed; user review pending." |
| PD2 | Daily bar derivation from hourly bars ([G p.13]) | Daily bar = the UTC 00:00–24:00 window aggregated from hourly bars; only a complete 24/24-hour day finalizes; derived bars must reconcile with archive daily files on overlaps | The day boundary is silent; UTC matches `decision: daily_00_UTC` and the 00:00 UTC rule [G p.14, 35] | "0B: daily bars are UTC calendar days, complete 24h only, reconciled against daily archives; user review pending." |
| PD3 | Meaning of "complete required feature windows" ([G p.14]) | All 30 daily slots of the liquidity window and all ≥90 observed-history days must be present and usable; any gap makes the instrument ineligible at that decision with a reason code | [G] requires complete windows without defining them; mirrors the 0A all-60 rule (D48) | "0B: complete feature windows = every slot present; a gap makes the instrument ineligible that decision; user review pending." |
| PD4 | Even-count median | Mean of the two middle ordered values (30 slots → 15th and 16th), over usable daily bars | [G p.14] says "median" only; mirrors the 0A rule (D59) | "0B: even-count median = mean of the two middle values; user review pending." |
| PD5 | Liquidity rank tie-break / top-50 cut ([G p.14, 16]) | 30-day median daily quote volume descending, then stable instrument id ascending (code-point); stable id = `binance_usdm:<SYMBOL>`; the cut is applied after the tie-break | [G] requires a lagged liquidity measure and deterministic ties, not an id scheme; mirrors D33 | "0B: liquidity ties broken by instrument id ascending; top-50 cut after tie-break; user review pending." |
| PD6 | Decision cutoff ([G p.14]) | The 00:00 UTC decision uses only bars whose `close_time` is strictly before the decision instant | "[D]ata ending before that decision" [G p.14]; makes the look-ahead test mechanical | "0B: decision cutoff = close_time strictly before 00:00 UTC; user review pending." |
| PD7 | Leveraged-token / stablecoin-underlying detection ([G p.14]) | Frozen base-asset list of stablecoins (USDT, USDC, BUSD, DAI, TUSD, FDUSD, USDP, …) excluded as underlyings; leveraged-token products detected from the venue's leveraged-token symbol family plus a frozen name-pattern list; evidence recorded per instrument; `1000X`-style prefixes are denomination scaling (multiplier), never leveraged tokens | [G] names the exclusions without a rule; today's taxonomy is not the historical one, so the list and its evidence must be frozen | "0B: frozen stablecoin list and leveraged-token pattern list; 1000X is scaling, not a leveraged token; user review pending." |
| PD8 | Historical contract specifications | The current `exchangeInfo` precision/step/min-notional values apply to all history, flagged `current_spec_applied_to_history`; rounding stress uses one step coarser; margin buffers conservative and labelled "liquidation realism limited" [G p.19] | The archive carries no dated contract-spec history; [G p.14] asks for metadata confidence flags | "0B: current contract specs applied to history with a flag; coarser-step and margin stress; user review pending." |
| PD9 | Rounding direction ([G p.17]) | Order base quantity rounded **toward zero** to the lot step; minimum notional tested after rounding; a residual below the minimum is dropped; fees only on filled notional | [G] mandates rounding/min-notional and fees on fills, not a direction; never over-trade | "0B: quantity rounds down to the lot step; min notional tested after rounding; user review pending." |
| PD10 | Cost scenario ([G p.18]) | Taker fee 5 bp + half-spread 2 bp + slippage/impact 3 bp = 10 bp per side of fill notional, at 1x/2x/3x; no maker rebate; funding separate; an obtainable archived fee schedule is recorded as evidence, otherwise the scenario stands | [G p.18]'s own illustrative decomposition (5+2+3), and it forbids inserting today's discounted maker fee; bar data does not establish passive fills | "0B: cost scenario = taker 10 bp/side (5+2+3) at 1x/2x/3x, declared scenario unless a historical schedule is archived; user review pending." |
| PD11 | Trend volatility-target covariance window ([G p.19]) | 10% annualized target from a covariance estimated on the trailing 30 completed daily returns through the preceding UTC day (one-day lag) | [G] permits the 10% target "from a lagged covariance estimate" without a window; reuses the trend baseline's 30-day window [G p.16] | "0B: trend vol target uses a 30-day lagged covariance; user review pending." |
| PD12 | Collateral currency reporting ([G p.19]) | Results are stablecoin-denominated with an explicit currency limitation; no FX conversion series is acquired; a depeg is a stress fixture | [G p.19] allows "report both when reliable conversion data exist, or state the currency limitation"; 0B has no reliable conversion data | "0B: stablecoin-denominated returns with a stated currency limitation; depeg as stress; user review pending." |
| PD13 | Parity tolerance for larger ledgers ([G p.19]) | Cash tolerance = 2 × Σ over events of (the lot-step notional applied at that event) + $0.01; small fixtures use $0.01 | [G] says "define tolerance from rounding units and event count" without a formula; two engines may each round at every rounding event | "0B: parity tolerance = 2 × Σ rounding units per event + $0.01; user review pending." |
| PD14 | Excluded-notional series ([G p.14]) | Per decision, excluded notional = Σ over instruments failing the starter rule of their 30-day median daily quote volume (USD) | [G] names the plot without its measure; a quote-volume sum is reproducible from PB1 outputs and needs no position data | "0B: excluded notional = summed 30-day median daily quote volume of rule-failing instruments; user review pending." |
| PD15 | Rank turnover ([G p.14]) | \|membership_t △ membership_{t−1}\| / \|membership_t ∪ membership_{t−1}\| over the eligible set | [G] names "rank turnover" without a formula | "0B: rank turnover = symmetric-difference fraction of consecutive eligible sets; user review pending." |
| PD16 | Carry notional and buffer ([G p.16, 19]) | Each leg = 50% of the strategy's starting equity; derivative collateral reserved = 1.3 × the short leg's notional (covers the [G p.19] 30% adverse move) and held separately from the spot account; the legs are never netted for margin | [G p.16] requires fixed notional and buffer rules but gives none; the 30% stress is [G p.19] | "0B: carry legs 50%/50% of starting equity; derivative collateral 1.3 × short notional, not netted; user review pending." |
| PD17 | Delisting entries trigger ([G p.14]) | With no delisting-notice feed in the chosen sources, new entries freeze at the first decision where an expected bar is missing (the unresolved-outage rule); the instrument is classified from source evidence and exits use contemporaneously available execution | [G p.14] conditions entries on the notice being public; no notice source exists in the archive | "0B: no notice feed; entries freeze at the first expected-bar gap; exits on contemporaneous execution; user review pending." |
| PD18 | Comparator lag ([G p.15]) | The equal-weight venue benchmark's membership is the eligible set as of the **preceding** 00:00 UTC decision (one-decision lag), equal-weight within it; BTC buy-and-hold and cash need no membership; the benchmark is never labelled "total crypto market return" | [G p.15] says "lagged membership" without a lag length; a one-decision lag uses only information completed by the comparison instant | "0B: venue benchmark membership lags one daily decision; user review pending." |
| PD19 | Carry condition window ([G p.16]) | The 168 completed hours ending at the decision instant; only settlements with `calc_time` strictly before the decision instant count | [G p.16] says "trailing seven-day realized funding sum" without a boundary rule; the PB5 fixture injects a later settlement and proves it is ignored | "0B: carry window = 168 completed hours, settlements strictly before the decision; user review pending." |

## 6. Work packages

Each WP lists its guide basis, deliverables and **acceptance tests**. A WP is done only when all tests pass, the reviewer's findings are closed and the main session has verified the results. The orchestrator's PB0–PB6 skeleton was checked against [G pp.13–19]; no additional WP was required. The spot-only branch and the open-interest archive audit are triggers, not WPs (section 11).

### PB0 — Protocol and specs for 0B ([G p.33 Days 1–2 pattern]; status §4)

- `docs/charter_phase0b.md`: scope 0B only — the [G p.2] question and product, the B1/B2 sub-gates with their "decision if missing" [G p.34], the "who signs what" role table [G p.34], the evidence-label rule [G p.3], out of scope (section 11).
- `specs/crypto_spec.yaml` **v1, a new file** (status §4.3; `calibration_spec.yaml` stays FROZEN_v1 and its loader refuses other statuses, D66). Same frozen-spec format and discipline: every parameter is `{value, source[, note]}`; `source` is a [G] page or the section-5 label; undecided items carry no value. Its loader refuses any status other than `FROZEN_v1` for real-data runs. Drafted in PB0; **frozen after PB1's coverage audit and before any baseline number exists** ([G p.3, 16, 35]; see section 9). Format detail: non-integer values are quoted decimal strings (YAML floats rejected) and the canonical-JSON SHA-256 is stored in every run, mirroring `calibration_spec.yaml`; each run also records the spec path, status and hash.
- Spec contents (v1): venue and sources [G p.13, 35]; bar interval and day boundary (PD2); decision time and cutoff (PD6); eligibility (PB2); accounting and event order (PB3); costs/capacity/risk (PB4); the three baselines and comparators (PB5); the report field list; missing-data actions; labels and tolerances.
- `docs/traceability.md` 0B additions: new T-rows (next free **T75**) mapping every [G pp.13–19] provision used to a module and a test; threshold-register rows (next free **H36**) for every crypto number, cited or `proposed default — user review pending`; the C4 row updated to name its 0B WPs. `docs/exceptions.md`: 0B exceptions continue the register (next free **E4**) in the [G p.34] narrow form. `docs/decision_log.md`: the status §4 controller decisions and the section-5 defaults are recorded as D-entries when this plan is frozen.
- `docs/data_license_register.md`: add Binance archive, Binance REST/API and Kraken rows **before** acquisition; terms verified at acquisition [G p.4, S9–S11].
- The charter adopts the [G p.34] sign-off model unchanged (data reviewer signs snapshots and mappings; implementation reviewer signs deterministic fixtures; statistical reviewer signs split, null and inference code; final reviewer signs holdout access and disposition; the same person may fill every role at different times). The PB6 record names who signed what and when; agent output is not a sign-off.
- **Acceptance:** charter, plan and spec exist; every later-PB parameter appears in the spec with a [G] page or the frozen-default label; no [G] number is altered (diff the PB1/PB2/PB4/PB5 values against [G p.14, 18, 19, 35] once); the plan_phase0a §3.3 traceability acceptance test is extended to the 0B rows.

### PB1 — Binance USD-M acquisition adapter ([G p.13]; Days 7–8 [G p.33])

- **BTC/ETH validation slice first**: a short interval containing at least one funding settlement and a day boundary [G p.13]. Row-by-row check against the documented schema; timestamp unit detection (rule 6; PD1); daily bars derived from hourly observations [G p.13]; funding signs validated against the venue's convention and one real settlement [G p.33].
- **Archive enumeration**: S3-style symbol listing INCLUDING inactive symbols, coverage summaries before any larger download [G p.13]. The archive is the historical symbol evidence; `exchangeInfo` is the current one only [G p.14].
- **Full starter-universe download**: monthly 1h klines, `fundingRate` and `markPriceKlines`; daily files for the incomplete month; reconcile monthly/daily overlaps [G p.13]. `.CHECKSUM` verification (standard `sha256sum -c` line format, facts table), refuse on mismatch; replacement versions become **new snapshots**, never overwrites [G p.5, 13]; resumability across interrupts; snapshot registry rows with SHA-256, byte size, row count, schema version, license note and adapter commit [G p.5, 7].
- `exchangeInfo` snapshot (current specs only, flagged a current-value reconstruction [G p.14]) for identity metadata and PB3 rounding evidence.
- BTC/ETH **spot** klines for the carry legs [G p.13]; no other spot data in 0B.
- **REST only for gaps and recent data**: explicit pagination, retry/backoff, rate limits; record query bounds and the last returned timestamp; deduplicate at the event key [G p.13]. Funding records and funding-interval information are distinct endpoints [G p.13].
- **Funding realism**: a downloaded finalized rate is a settlement **outcome**, never a forecast; historical forecasts are stored separately with observation times if they exist, otherwise features use only past realized settlements [G p.13].
- Size discipline: [G p.32] bar-count/memory estimates are measured on a slice and concurrent workers capped from the measurement.
- **Deliverable: the source-by-instrument matrix** (first/last bar, funding coverage, mark coverage, metadata evidence, observed gaps, archive/API conflicts, outstanding ambiguities) — coverage is a MEASURED output [G p.13].
- **Raw zone and provenance** follow the shared storage contract [G p.5, 7]: `raw/source/snapshot/`; the `source_snapshot` row carries provider, URL, `fetched_at`, checksum, byte size, row count, schema version, license note, coverage and adapter commit; the coverage note records the final URL and, where present, ETag/Last-Modified (the D25 pattern).
- **Acceptance:**
  - Offline recorded responses (tests need no network).
  - Checksum mismatch refuses; a refreshed file (same URL, new bytes) yields a NEW snapshot id [G p.5].
  - Unit-change detection with ms and µs fixtures; an ambiguous file is rejected (PD1).
  - Monthly-vs-daily overlap reconciliation on the BTC slice [G p.13]; the working definition is ambiguity item 7.
  - A delisted-symbol regression probe (the archive retains inactive symbols; facts table).
  - Zip-member/uncompressed and response caps per D24 (64 MiB member, 256 MiB response); a zip-bomb fixture refuses.
  - Secret-free URL screens reused from WP1 (D15); no key is needed and none is read.
  - A schema contract per feed (headerless 12-column kline; headered fundingRate; zero-volume markPriceKlines; facts table).
  - Pagination/dedup: an overlapping two-page response yields no duplicate events; the last-returned timestamp is recorded.
  - Two-run reproducibility: the second run reuses the registry, manifest hashes are identical and recomputed row counts match. The exchangeInfo snapshot is flagged `current_only` and is never used to prove the historical universe [G p.14].

### PB2 — Instrument master and the frozen starter eligibility ledger (Gate B1) ([G p.14, 34]; Days 9–10 [G p.33])

- **Instrument identity**: venue, contract type, base, quote, settlement currency, multiplier, status, onboard time, evidence pointer; effective-dated mappings. Token renames, symbol reuse and migrations create a new economic instrument: **never concatenate similarly named histories** without proven continuity and quantity adjustment [G p.14]. Metadata confidence flags distinguish the first archived bar (observed history) from the listing time and the last bar from an announced delisting [G p.14].
- **Frozen starter eligibility rule**, applied at each 00:00 UTC daily decision using data strictly before it (PD6): linear stablecoin-margined perpetual; ≥90 days observed history (`min_observed_days` 90); 30-day trailing median daily quote volume ≥ $10M (`liquidity_window_days` 30, `median_daily_quote_volume_min` 10,000,000); complete required feature windows (PD3); valid instrument metadata; at most the top 50 by the lagged liquidity measure (`max_contracts` 50). These are proposed operational defaults in [G], "not claims about optimal profitability" [G p.14, 35].
- **Table contract** [G p.7]: `instrument(instrument_id, venue symbol, base/quote, contract multiplier, linear/inverse, tick/lot sizes, status and effective interval)` with an evidence pointer per row; effective-dated mappings never overlap; the archived first bar is observed history, not the listing time [G p.14].
- **No retroactive exclusion**: "do not exclude an instrument retrospectively if it later failed" [G p.14]. Stablecoin-underlying and leveraged-token exclusions use the frozen list and detection rule (PD7), with per-instrument evidence; `1000X`-style denomination scaling is not a leveraged token.
- **Fewer than 20 qualifying contracts**: suspend the cross-sectional benchmark for that decision; single-instrument trend tests may continue; existing holdings and new entries are decided separately [G p.14].
- **Gaps, outages and disappearing contracts**: classify a missing bar from source evidence (no trade, broken archive, venue outage, inactive instrument) [G p.14]. A stale valuation may be carried with a flag but never creates executable prices or nonzero capacity by forward-filling; freeze new orders during unresolved outages; keep and stress existing exposure [G p.14]. A known delisting stops entries only after the notice would have been public, and exits are simulated with contemporaneously available execution [G p.14] (PD17). An unexplained terminal gap keeps the exposure in the risk report, investigates settlement/recovery and shows a conservative alternative loss path; a material unresolved exposure makes the affected candidate inconclusive [G p.14].
- **Universe audit output** [G p.14]: eligible counts, entrants/exits, rank turnover (PD15), excluded notional over time (PD14); the current-survivor versus reconstructed-universe comparison as a **bias diagnostic only**, never an alternative to select by Sharpe; a per-decision membership log that answers "why was this exact instrument tradable on this exact date?"
- **Acceptance:**
  - Hand fixtures for the eligibility rule (each condition pass/fail and the top-50 cut) and for every gap-classification case, derived from the spec before code.
  - A min-20 suspension fixture: the cross-sectional benchmark is suspended, single-instrument trend continues, and existing holdings are reported separately from the new-entry decision [G p.14].
  - Deterministic tie-break test (PD5) and permutation invariance under id-stable ties.
  - Look-ahead test: perturb rows at or after the cutoff and re-derive; nothing changes [G p.27].
  - Bias-diagnostic output exists, is labelled a diagnostic, and the headline uses the reconstructed universe [G p.14].
  - The membership log reproduces a decision from its recorded inputs (the section-10 hand-check is automated as a fixture).

### PB3 — Perpetual ledger engine: slow event reference + fast engine (Gate B2 core) ([G p.17, 19]; Days 7–8 [G p.33])

- **Bar semantics**: bars are `[open_time, close_time)` with a declared availability rule; only completed and available observations enter the feature graph at a decision [G p.17]. A bar is finalized at its `close_time`, and a decision at instant `t` may use it only if `close_time < t` (PD6). The next hourly open is a coarse execution proxy, not a guaranteed zero-latency fill: add a fixed delay and an adverse-price allowance, and replay finalists on finer data where available [G p.17].
- **Accounting for a linear contract** [G p.17]: `q` = signed base-asset quantity after applying the contract multiplier; price P&L = `q·(P_new − P_old)`; at a funding event with signed rate `f` (positive `f` means longs pay) and settlement mark `M`, the position's cash flow is `−q·M·f`, charged on the position actually held at settlement, not the next target. Mark prices mark positions (marks from `markPriceKlines`, fills from the traded bar). Inverse contracts use a different formula and are out of scope [G p.17].
- **Separate state** [G p.17]: cash/collateral, positions, average entry/cost basis, realized P&L, unrealized P&L, fees, funding and equity; the mark-to-market change equals the sum of all cash flows plus the change in unrealized P&L, reconciled at every event to the ledger's rounding tolerance.
- **Ledger rows** follow the shared contract [G p.7]: `ledger(trial_id, event_sequence)` with timestamp, position before/after, fill, fee, funding, realized and unrealized P&L, cash and equity — appended to the append-only registry like every 0A event.
- **Rebalance sizing** [G p.17]: desired quantities from current equity, target weights, reference prices and multipliers; round with the effective lot size (PD9), test minimum notional after rounding, cap the order against liquidity; fees only on FILLED notional; a rejected or partial order changes realized holdings and the intended weights are never substituted in the next return calculation.
- **Event order** [G p.17]: observe available data → settle due events on existing positions according to venue rules → mark equity → compute targets at scheduled decisions → apply risk limits → create orders → simulate fills after the declared delay → book fees → mark again. The event sequence is persisted so it can be replayed exactly.
- **Within-timestamp ordering** (funding, mark updates, liquidation checks, trades): where the venue does not publish the order at a shared boundary, compute **both plausible orderings** and report the sensitivity; guarantee no costless "open just before funding using a rate learned afterwards" opportunity [G p.17].
- **Deliverable**: a worked ledger spanning at least two rebalances, a positive and a negative funding event, an unfilled trade and an outage; long and short books are tested separately, then combined [G p.17].
- **Acceptance:**
  - Hand fixtures with expected holdings/cash/equity at **every** event ([G p.8] convention carried into crypto).
  - Funding-sign fixture on an always-short fixed-quantity book [G p.16], reconciled against the PB1 slice's real settlement [G p.33].
  - Prefix-invariance / no-look-ahead [G p.27], including an injected future settlement that must not change an earlier decision.
  - Parity of slow reference vs fast engine on identical bars and fills: exact apart from declared rounding; small-fixture cash tolerance **$0.01**; larger ledgers the PD13 tolerance from rounding units and event count [G p.19].
  - The difference decomposition exists (timing, fills, rounding, costs, margin events); an unexplained P&L residual blocks promotion [G p.19].
  - Both plausible within-timestamp orderings are computed and the sensitivity is reported; the no-costless-pre-funding property holds [G p.17].
  - The ledger identity is checked per event, including under the PB4 outage and collateral fixtures.

### PB4 — Cost model, risk constraints and stress fixtures ([G p.18, 19])

- **Costs per fill**: fee + half-spread + slippage/impact as fractions of fill notional; if the fill price already includes spread or impact they are not deducted again; taker execution; historical fee schedules where available and the account tier that could actually apply, else the declared conservative scenario (PD10) — never today's discounted maker fee; bar data does not establish queue position or passive-fill probability [G p.18]. Funding is a separate realized cash flow [G p.18]. OHLC bars do not identify true spread or stressed depth: calibrate against observed quotes and paper fills where possible, retain a wider scenario before that evidence exists, and note that a few sampled order-book days cannot establish multi-year tails [G p.18].
- **Turnover** = `Σ|target_weight − pretrade_weight|`; a move from +10% to −10% trades 20% [G p.18].
- **Capacity**: each order ≤ 0.1% of trailing median hourly quote volume (`hourly_volume_participation_max` 0.001 [G p.18, 35]); secondary impact sensitivity `Y × daily_vol × sqrt(order_notional / daily_volume)` with `Y ∈ {0.5, 1, 2}` — scenario coefficients, not estimates [G p.18].
- **Risk**: total absolute exposure ≤ 1.0× equity; cross-sectional long-short ±0.5 per side with near-zero net — dollar neutrality is never called beta neutrality; instrument cap 10% of equity (`instrument_weight_max` 0.10); unallocated weight stays cash [G p.19, 35]. Trend sizes inversely to trailing 30-day daily-return volatility and may target 10% annualized portfolio volatility from a lagged covariance estimate (PD11); caps apply after scaling and the realized exposure is reported; the volatility target is a convention, not a promise — jumps and covariance changes can overwhelm it [G p.19].
- **Collateral and currency**: explicit; a stablecoin-denominated return is not automatically a USD return during a depeg (PD12); no Treasury yield on collateral by default; spot holdings, derivative collateral and borrowed capital have separate balance-sheet treatment [G p.19]. PD16 fixes the carry notional/buffer.
- **Margin and liquidation**: effective margin rules and mark prices where reconstructable, else conservative buffers and the label **"liquidation realism limited"** (PD8); the two-leg carry short leg is stressed under a large adverse price move **without assuming instantaneous transfers from the spot account** [G p.19].
- **Stress fixtures** (explicit project scenarios, never historical frequency claims [G p.19]): a 30% overnight move; a mark/trade-price dislocation; a negative funding spike; an untradeable held asset; a collateral depeg. Cost/delay/volume stress: 1x/2x/3x execution costs, delay by one extra bar, cut available volume, and an outage during a rebalance [G p.18]. Funding stress is a separate adverse scenario that increases payments or reduces receipts — signed funding is never multiplied mechanically by two [G p.18].
- **Acceptance:**
  - Cost arithmetic fixtures including the [G p.18] worked example verbatim: a $10,000 account trading $4,000 notional at 5 bp fee + 2 bp half-spread + 3 bp slippage = 10 bp costs $4 (= 4 bp of equity); a gross 6 bp account return becomes 2 bp before funding and −2 bp at 2x.
  - Funding arithmetic: a $2,000 long at a settlement rate of +0.01% debits $0.20 and the corresponding short receives $0.20; several settlements in one day are added with their actual rates and notionals, never on an imposed eight-hour schedule [G p.18].
  - Turnover definition test (+10% → −10% = 20% of equity) [G p.18].
  - A boundary test per cap and limit (0.1% participation, 1.0 gross, 10% instrument, ±0.5/±0.5, minimum notional after rounding).
  - Every stress fixture asserts losses and failed executions stay **inside equity** — they never vanish from the record [G p.19].

### PB5 — Three fixed crypto baselines + venue return benchmark + baseline report ([G p.16])

- **Baseline 1, time-series trend** [G p.16]: trailing 90 completed daily close-to-close returns through the preceding UTC day; long when the cumulative return is positive, short when negative, and **flat at exactly zero**; size inversely to trailing 30-day daily-return volatility, normalized under the PB4 caps (PD11); execute on the following hourly bar under the latency/cost convention; no lookback selection in 0B. A spot-only fallback, if its [G p.13] trigger ever fires, is long/cash with identical signal timing and a reported changed payoff [G p.13, 16]. A negative trend result in a range-bound sample is not evidence of an engine bug [G p.16].
- **Baseline 2, cross-sectional momentum** [G p.16]: cumulative return over the last 30 completed UTC days; rank the eligible perpetual universe; +0.5 to the top quintile and −0.5 to the bottom quintile, equal within legs, deterministic tie-break (PD5); at least four instruments per leg or the rebalance is unavailable; once-daily rebalance; deduct realized fees AND funding; retain a **no-cost** output for arithmetic comparison. This is a project adaptation, not an exact Liu–Tsyvinski–Wu claim.
- **Baseline 3, funding accounting and carry** [G p.16]: first the always-short fixed-quantity fixture (shared with PB3, [G p.33]) that tests funding signs; then a matched long-spot/short-perpetual position in BTC and ETH where both histories and contract specifications exist — matched base-asset quantities, the spot purchase funded, separate derivative collateral reserved (PD16), both execution legs charged; positive funding normally credits the short; settlement timing and the venue's rules determine the amount [G p.16]. The discretionary-free benchmark opens the two-leg only when the trailing **7-day realized funding sum** is positive, using settlements already observed only — the condition forecasts nothing [G p.13, 16]. Closing, failed hedges and basis changes flow through the ledger [G p.16]. The research framing is financing and limits to arbitrage, not a constant yield [G p.16].
- **Comparators** [G p.15]: an equal-weight venue return benchmark with LAGGED membership — **never called "total crypto market return"**; BTC buy-and-hold; cash.
- **Baseline report** [G p.16]: daily net account returns, gross P&L, funding, trading costs, exposure, turnover, drawdown, missing-data decisions and the eligible count; 1x/2x/3x cost scenarios without selecting the most flattering window. Daily account returns are the primary inference unit even though execution uses hourly bars; the crypto annualization convention is daily mean × 365, and sample length, frequency convention and autocorrelation are reported beside every metric. The [G p.20] minimum result packet fields that apply to fixed baselines — cumulative equity, maximum drawdown and duration, worst day/week, daily mean and standard deviation, costs by component, funding contribution and instrument concentration — are included per baseline.
- **Storage and compute discipline** [G p.32]: daily strategy returns are stored for the report; high-resolution ledgers are reconstructed for the frozen baselines; memory is measured on a representative slice and concurrent workers are capped from the measurement.
- **Freeze:** all three baselines (crypto_spec hash + code commit) are saved **before any agent search**; all later comparisons use their exact frozen versions [G p.16].
- **Acceptance:**
  - Hand fixtures per baseline, derived from the frozen spec before code (fixture-author).
  - The trend sign test including exactly-zero → flat, and the vol-scaling arithmetic under the caps [G p.16, 19].
  - Xsmom leg composition (quintiles, equal within legs, deterministic tie-break) and the min-4-per-leg suspension.
  - The carry-condition **leakage trap**: a future settlement injected after the decision must not change the decision or the position [G p.13, 16].
  - The no-cost variant is retained alongside the net output [G p.16].
  - Implementation checks independent of expected alpha [G p.15]: a one-contract long reproduces that contract's price P&L before fees and funding; a short reverses price P&L and funding direction subject to fees; equal-weight contributions sum to the reported account change; turnover includes entrants and exits; a quiet and a disrupted interval both exercise the ledger.
  - The baseline report regenerates twice with identical hashes; its header carries the spec hash and the code commit.

### PB6 — Gate B record + literature anchor note ([G p.15, 19, 34])

- `reports/gate_b/`: a machine-readable **signed** record [G p.2, 34] — source snapshot ids, code commit + lockfile hash, checks performed, exceptions, decision and next permitted work.
- **B1 (market data)** [G p.34]: historical symbols, the eligibility ledger and gap classification; if missing, restrict the sample or the market branch explicitly.
- **B2 (mechanics)** [G p.34]: the funding/mark/fee ledger, contract rounding and the independent replay; if missing, block crypto strategy promotion.
- **Engine agreement** [G p.19]: the fixed baselines are run on identical bars and fills in the slow event reference and the fast engine — position changes, funding and fees reconcile exactly apart from declared rounding; only then is a realistic delayed/finer-data replay compared with the coarse simulator, and the difference decomposed into timing, fills, rounding, costs and margin events. Unexplained P&L residuals block promotion, and the record states this verdict explicitly; a broad Sharpe agreement rule is not enough, because offsetting accounting errors can produce similar Sharpe ratios [G p.19].
- The record's decision follows the [G p.2] style: insufficient independent evidence must not be converted into a positive result by relaxing a threshold.
- **LTW literature anchor note** ([G p.15], [S13]): pin the paper version and any available author data/code; transcribe its sample, price filters, market-cap inputs, return interval, sorting timing, breakpoints, weights and missing-value rules into a definition sheet; attempt numerical reconstruction ONLY if those inputs and dates are available. Coin-market-cap/author data and a trustworthy point-in-time market-cap panel are **not** available in 0B: state exactly what prevents replication and keep the paper as an economic reference [G p.15]. A low-volume-minus-high-volume portfolio must NOT be called the LTW size factor — name it a liquidity sort and report true size replication unavailable [G p.15].
- Verdicts are labelled `VENUE ADAPTATION` with venue, sample and spec version [G p.15]. "Gate B can pass the venue engine while marking exact LTW replication LIMITED"; it cannot claim the original requirement was completed exactly when market-cap or author-sample data are missing [G p.15]. The LTW limitation and every open exception stay prominent on the report's first page and in the appendix [G p.15, 34].
- **Acceptance:** the record regenerates bit-identically from the manifest; every open exception appears on page one and in the appendix in the [G p.34] narrow form (missing evidence, claim prevented, work still permitted, fallback, closure condition); every baseline verdict traces to frozen artefacts (spec hash, code commit, snapshot ids).

## 7. Testing strategy (cross-cutting additions)

The 0A layers (plan_phase0a §6) apply unchanged; 0B adds:

| Layer | 0B addition |
|---|---|
| Crypto hand fixtures | `tests/fixtures/hand/pb1/ … pb5/`: YAML + written derivations + independent `verify_oracle.py` (no project imports) + `MANIFEST.sha256`, added to `make oracles` like wp7/wp8/wp9/wp10/runner/d79 (D46). Written before the WP's code. |
| Unit | Crypto adapters, instruments/eligibility, ledger, funding, costs, risk, baselines — every rejection path; ≥95% branch coverage on `crypto/` (engineering default, the 0A H32 parallel). |
| Property | Ledger identity under randomized bar/funding streams (fixed seed); funding sign flips with the position sign on a fixed-quantity book; lot rounding never increases exposure; permutation invariance of ranks under id-stable ties. |
| Invariants | high ≥ open/close ≥ low and volume ≥ 0 on derived daily bars; strictly increasing funding settlement times per instrument; unique `(instrument_id, open_time)`; availability never precedes the information event [G p.7]. |
| Leakage / PIT | Future-settlement injection (a settlement after a decision must not change it); prefix-vs-full equality; cutoff perturbation with extreme values [G p.27]. |
| Engine parity | Slow event reference vs fast engine on identical bars and fills; the [G p.19] difference decomposition. |
| Regression | Recorded archive schema contracts; the delisted-symbol probe; frozen fixture readings (ms/µs files, checksum lines). |
| Reproducibility | Run twice → identical output hashes; the manifest resolves every logical table to exact snapshot ids [G p.7]. |
| Adapters | Offline recorded responses; checksum-mismatch refusal; zip caps; unit detection; pagination/dedup; rate-limit and backoff timing; secret-free URL screens (D15). |
| Static | `ruff`, `mypy --strict` (unchanged). |

## 8. Makefile targets

`crypto-acquire` (PB1), `crypto-audit` (PB2), `crypto-baselines` (PB5) and `gate-b` (PB6) are added now as **deliberate stubs** — the existing `acquire`/`gate-a` pattern: print what will implement them, exit 2, never fake success. Each becomes real in its WP, with a recipe documenting the exact command like `runner-counts`. `make oracles` gains the pb*/ manifest and oracle lines when the first crypto fixtures land. `make check` is unchanged and stays the gate before every push.

## 9. Sequencing

1. PB0 → adversarial review of this plan (quant-reviewer + independent architect, status §5.2) → controller freeze; `crypto_spec.yaml` v1 in DRAFT.
2. PB1 **BTC/ETH validation slice** first [G p.13, 33]; no full-universe download until the slice's schema, unit and funding-sign checks pass.
3. PB1 enumeration → full download → source-by-instrument matrix; `docs/data_license_register.md` rows filled with verified terms.
4. `crypto_spec.yaml` v1 **FROZEN** with the measured dataset dates and coverage filled from the acquisition audit [G p.35] — before any baseline number is computed or viewed [G p.3, 16].
5. PB2 (B1 evidence).
6. PB3 ∥ PB4 (independent once PB2 exists; run as isolated worktrees, merged after `make check` is green).
7. PB5 (needs PB1–PB4); all three baselines frozen (spec hash + code commit) before any agent search [G p.16].
8. PB6 (Gate B); the record is reviewed and committed.

Parallel workstreams: 0A closure (D79 implementation, runner phase 2, WP11–WP13) and the equity re-acquisition chain (status §4.4, §5.5) continue alongside — [G p.32] explicitly allows 0A and crypto acquisition to overlap once shared schemas are stable. All 0B work runs on `claude/phase0b`; PB0 may start immediately, but PB1+ waits for the 0A closure merge to `main` and the branch's creation (status §5.1). Effort: [G p.32] estimates Phase 0B at 2–4 weeks with exit artifact "Crypto universe, funding ledger, three baselines and Gate B" — a planning judgment, not a guarantee. If acquisition runs long the schedule moves; point-in-time and ledger tests are never skipped to preserve a calendar milestone [G p.33]. Exit artifacts per [G p.32]: the crypto universe (PB1/PB2), the funding ledger (PB3/PB4), the three frozen baselines (PB5) and the Gate B record (PB6).

## 10. Verification (end-to-end)

- `uv sync --frozen && make check` green on this host (macOS; always `uv run`); `make oracles` covers the pb*/ manifests and oracle scripts in the same gate as the 0A fixtures (D46).
- `make crypto-acquire` twice → the second run reuses snapshots and the manifest hashes are identical; a genuine vendor refresh creates NEW snapshot ids [G p.5] and says so.
- `make crypto-baselines` twice → identical report hashes (JSON + markdown); `make gate-b` twice → a bit-identical record.
- Orchestrator hand-checks (main session, not an agent): recompute ONE funding payment from a raw archive zip by hand (`−q·M·f` on the position actually held at settlement); verify ONE contract spec (e.g. `LOT_SIZE` step and multiplier) against a live `exchangeInfo` response; re-derive ONE eligibility decision from the membership log's recorded inputs; verify one `.CHECKSUM` with `sha256sum -c`; recompute the [G p.18] cost/funding worked example by hand; re-check the PD13 parity-tolerance arithmetic on one larger fixture.

## 11. Explicitly out of scope

- Phase 0C–1: LLM or agentic search, the strategy DSL, null campaigns, power curves, candidate promotion [G p.2, 32].
- Paper and live trading: the handoff only; "live deployment requires a separate current eligibility review" [G p.13, 31]. The [G p.13] Turkey legal/tax discussion is not refreshed.
- Inverse contracts ([G p.17] different payoff formula) and any second venue (one venue, one contract convention, [G p.13]).
- Historical open interest as a required feature: the documented endpoint exposes only the latest month; a separate archive audit would be needed first [G p.13].
- The spot-only branch: it fires only if perpetual history proves inadequate, and then it is a clearly labelled spot long/cash study that leaves the perpetual branch unvalidated [G p.13, 16].
- Minute/tick histories, options, order-book reconstruction, multi-venue routing, reinforcement learning, a full filings warehouse — deliberately deferred [G p.32].
- Numerical LTW replication, any "total crypto market return" label and any "size factor" label for a volume sort [G p.15].
- Crypto live P&L, exchange keys and any authenticated trading API: 0B uses public archive and REST data only.

## Status at drafting (2026-10-11)

This plan is a draft awaiting adversarial review and controller freeze (status §5.2). 0A: WP0–WP10 merged and green on the Linux container; the runner phase-1 commit `ce828ae` awaits re-verification on this host before the merge to `main` (status §2); D79/D81 implementation, runner phase 2, WP11–WP13 and the equity re-acquisition chain remain open and run in parallel. 0B: nothing is built; `data/` is absent on this host, so PB1 starts from zero and needs no key. The section-5 defaults are frozen under the AFK mandate with **user review pending**; every one of them is provisional on that review before PB5 produces any baseline number.
