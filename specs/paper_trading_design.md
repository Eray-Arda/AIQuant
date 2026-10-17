# Paper trading and the PNL panel — design (PD62)

Status: built before the code. Authority: `docs/plan_phase1.md` (FROZEN, D147) **PD62**; [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`; `reports/phase1/` (the P6
record and the P3 freeze, D171); `reports/pb5/` (the frozen baseline artefact); `specs/pb5_design.md`
and `specs/phase1_record_design.md` (the patterns followed). This note is the design of record for
the paper adapter and the PNL panel.

## 1. What PD62 authorises, and what this build is

PD62 (`docs/plan_phase1.md` §2, quoted):

> **PD62 — paper trading (optional, post-discovery)** runs the frozen shortlist's rules through a
> paper adapter (no live keys), and the PNL visualisation is the UI's panel over its record. It is a
> benchmark of the discovered candidate, not new evidence for the discovery itself.

[G p.31] treats prospective paper evaluation as evidence **distinct from** the discovery; it cannot
strengthen a discovery claim. The build therefore produces a **benchmark record**, never a verdict
and never a discovery claim.

### 1.1 The state this build lands on

* The real search is concluded as a **measured null** (D171). The frozen shortlist is **empty**:
  `reports/phase1/shortlist_freeze.json` (sha256 `8efdbf7521ed6c5b6fd42f1a9e2d59f43ef762101676b5c9f4ce389f8e168ef8`)
  carries `frozen_selection: []`, `qualifying_families: []`, `reason: "no candidate reached
  ``frozen_for_validation`` in any campaign"`, `I_b_total = R_b_total = 0`.
* The single-use holdout reservation is intact: the freeze's own block records
  `status: "never_used"`, `read: false`, `receipt_count: 0`, `used: 0`.
* The evaluated search candidates **cannot be replayed**: the campaign records persist the
  canonical hashes of the compiled specifications, not their DSL sources. Only a hash is not a rule
  set. This is a limitation of the search build, recorded here and in the artifact as an **owed
  improvement** for any future search (persist the canonical DSL source with every attempt).

### 1.2 The subject of the run, and why

With the shortlist empty, the honest object is the **frozen PB5 baseline rule set** — the four
books of [G p.16] and the two [G p.15] comparators:

| book | rule source | frozen values |
|---|---|---|
| `trend` | `aiquant.crypto.baselines.trend` (`trend_book`) | `reports/pb5/baselines.json` |
| `xsmom` | `aiquant.crypto.baselines.xsmom` (`xsmom_decision`) | the same |
| `carry` | `aiquant.crypto.baselines.carry` (`carry_condition/open/close`) | the same |
| `venue_benchmark` | `aiquant.crypto.baselines.venue_benchmark` (`lagged_membership`) | the same |
| `btc_buy_and_hold` | the [G p.15] two-point comparator | `reports/pb5/baselines.json` `comparators` |
| `cash` | the [G p.15] zero-yield comparator | the same |

These are the rules the programme actually froze and measured; replaying them is a benchmark of a
known, frozen rule set. The artifact states, in words and in keys, that **the shortlist is empty**,
that the run **demonstrates the harness over the declared baselines**, and that it is **not
evidence for the discovery**.

## 2. The window, and the holdout proof

The window is the **validation region** of `specs/search_spec.yaml` (PD30):

* `partition.validation_start` = `2024-01-01`;
* `partition.validation_end` = `2025-03-31`;
* `partition.holdout_start` = `2025-04-01`.

The run covers every decision day of the PB2 universe in `2024-01-01 .. 2025-03-31` (456 days,
50 eligible instruments each on today's log). The window is **strictly inside** the validation
region and **strictly before** the sealed holdout. Four independent proofs are recorded:

1. the builder reads the three spec leaves and refuses unless
   `validation_start <= window.start <= window.end <= validation_end` and
   `window.end < holdout_start`;
2. every decision day is asserted `< holdout_start` by the builder;
3. the projection admits no manifest entry dated at or after the holdout month (`2025-04`), and the
   builder scans every loaded daily, hourly, mark and funding row and refuses if any is dated at or
   after `holdout_start`; the committed record publishes the measured number of entries the
   projection excluded at/after the holdout and the measured number of loaded rows that reach it
   (0);
4. the seal's status is read from its **own** sources — the registry's `holdout_access_receipt`
   and `holdout_access` event counts (opened `mode=ro`, `PRAGMA query_only=ON`) and the freeze
   artifact's `holdout` block — and passed through
   `aiquant.holdout.seal.holdout_access_status`; the record carries the returned status and both
   counts. The module never names the sealed store: C1's static guard (`tests/unit/holdout/`) stays
   green.

## 3. Data identities

The run pins, and the record carries:

| identity | value | source |
|---|---|---|
| complete-tape klines manifest | `b466046c4a660414c818aae4830e08e6517025d83c0241578f64b76fd6972a5d` (`data/reports/pb1/census/staged/pb5_inputs_klines_manifest_with_backfill.json`) | the Phase-1 record's `data_version.groups[1]` (D160's world) |
| world hash | `75e2ac1f9f3651cab28a68251255fdc5be400bf1b4360e103781e7935cb1de16` | the same group; D160 |
| PB5 inputs manifest | `4bc5cee3136b917129a328802715c7739376eb0a08c1d907cb63486c9b78464c` | `reports/pb5/baselines.json` header; D155 |
| membership log | `e3fbe2a26791efd21127338db66696cb16ac24251b341b983e45524bd52d034a` | the campaign receipts; PB2 |
| funding manifest | `4f7ebe8358127d7b4ff4dcc0dca27ea9b2d5adcbeed645207cdf7f7c5c8fa7b8` | PB5 header |
| mark manifest | `42fd7be66445147d4145cd2066cfdcda8e1450d7887f7596efd1909ac9599fa4` | PB5 header |
| exchangeInfo (UM) | `920ed47417d1094b924c608753e8ca0e32f2ccc343a894a674c90ac15049c44b` | PB5 header |
| exchangeInfo (spot) | `bcf36a7a19a29e4fb59ffabe25969aa68adfd7f6e1f57f125653c1737f78772f` | PB5 header |
| frozen baselines | `2b12b896d61fe794e63d4d5d4df87a1e0db3e5af7d045ab123ea2ba9d64c9df5` | committed file |
| PB5 freeze manifest | `47742c946830825be51a577f1b7edf02e7194ce1db54a03e6ad407feb406cee7` | committed file |
| shortlist freeze | `8efdbf7521ed6c5b6fd42f1a9e2d59f43ef762101676b5c9f4ce389f8e168ef8` | committed file |

### 3.1 The complete tape and the loader boundary (measured, not assumed)

The PB5 loader streams **monthly** entries and requires strictly chronological rows; the complete
tape's merged manifest also carries daily entries interleaved with the monthly ones, which the
loader refuses (measured: a real-data probe refused with
`the hourly kline rows must be strictly chronological`). The paper loader therefore projects the
complete tape's entries onto the loaded span and feeds that projection through the existing PB5
loader:

* kept entries: every `um_klines` and `spot_klines` **monthly** entry with `period` in
  `2023-06 .. 2025-03` (the carry legs' BTC/ETH spot tape included); every daily entry is excluded,
  both because the loader's monthly contract cannot merge it and because the interleaved daily rows
  would break its strictly-chronological read;
* the projection preserves each entry's `symbol`, `period`, `snapshot_id`, `sha256` and `feed`;
* the record pins the complete manifest's digest and the projection rule, and **measures** the
  equivalence it relies on: (a) the complete tape carries **0 daily entries** inside
  `2023-06 .. 2025-03` (measured: all 14,044 daily entries are in 2022, 2023-02/03 and 2026-10);
  (b) the projected monthly entries are entry-identical (symbol, period, snapshot_id, sha256) to
  the PB5 inputs manifest's entries in the same span. Both counts are in the record.

The loader's own counted outputs (daily bars, hourly fill bars, mark bars, funding rows, terms
tiers) are carried too, so a regression to a different reader is visible.

## 4. The paper adapter

### 4.1 Day by day through the crypto ledger engine

Each book is replayed through the **fast ledger engine**
(`aiquant.crypto.ledger.engine.run_program_fast`), one `Program` per decision day. A day segment
runs from the previous day's close `D-1 23:59:59.999Z` to `D 23:59:59.999Z` and contains:

* the start mark (the previous day's close, the segment boundary);
* the day's funding settlements at the hours the held instruments' own realized rows declare;
* the PD20 rebalance: decision `D 00:00Z`, fill `D 01:00Z` (the open of the 01:00 hourly bar);
* the final mark at `D 23:59:59.999Z` (the day's close).

State is carried explicitly between segments: final positions, average entries and the wallet are
taken from the previous run's final event and passed as `initial_positions` / `initial_entries` /
`starting_wallet`. The builder asserts equity continuity at every boundary and records the largest
gap. The engine's own `[G p.17]` identity is checked at every event; the maximum absolute residual
is recorded per book. The per-event residual, the daily reconciliation gap and the cross-segment
continuity gap are all gated by the same frozen ledger tolerance
(`tolerance.small_fixture_cash_abs_usd`, 0.01 USD, [G p.19]) that the engine applies by default; no
new numeric threshold is introduced.

The engine's inputs are the real tape's observations:

* **marks** — the venue mark tape (`markPriceKlines`) at every settlement hour, the PD20 fill bar's
  open at the fill hour, and the day's last trade close at the daily boundary. A mark the tape does
  not carry falls back to the last observed daily close (a valuation read only; never an executable
  price). Provenance of every fallback is recorded.
* **bars** — the 01:00 fill bars and the spot legs' 01:00 bars from the same klines release.
* **funding** — the realized settlements only; a settlement the tape does not carry is a hole
  (reason `late_publication`), never a zero. An hour carrying a hole for a held instrument is not
  declared as a funding instant for that segment, and every settlement skipped for that reason is
  recorded.
* **terms** — lot steps and minimum notionals from the exchangeInfo snapshots (the PB2 two-tier
  metadata rule for delisted instruments); tick sizes from the venue's own `PRICE_FILTER`;
  multipliers from PD7's denominator-scaling rule.

### 4.2 The six rule books

* **trend** — `trend_book(inputs, D).final_weights` is the target book; a name absent from the book
  holds (PD22's skips are records, not exits); an explicit zero target exits. The book's own
  risk pipeline applies the instrument cap and gross target; the engine only executes the book.
* **xsmom** — `xsmom_decision(inputs, D)`: when the legs are available the target is the legs'
  weights with every held leaver set to zero; when the min-4 rule suspends, **no rebalance** is
  emitted (the drifted book stands, no charge).
* **carry** — the PB19 condition is evaluated at each decision; a met condition opens the matched
  pair at the PD20 fill, a non-met condition closes it. The pair is replayed as **two ledger
  programs** (the spot leg and the perpetual leg) because the ledger's convention is per account,
  and the pair is never netted for margin (PD16 v2). The combined daily return uses the frozen
  1.15E denominator. `carry_close`'s participation-capped residual stays open, as in PB5.
* **venue_benchmark** — one-decision-lagged membership (PD18), equal weight; leavers are explicit
  zero targets. The benchmark is a return-space comparator ([G p.15]): its replay charges **no
  costs and no funding**, matching its frozen definition.
* **btc_buy_and_hold** — the [G p.15] two-point comparator: a position established at the close of
  the day before the first decision (`2023-12-31`) and held to `2025-03-31`, no costs, no funding,
  valued at the daily trade close.
* **cash** — a zero-yield account (no positions, no costs, no funding).

The book's **cold start** is declared: at `2024-01-01` every book is flat and its equity is the
book's starting denominator. The rule's signal and covariance windows read trailing daily bars from
before the window (loaded from `2023-06`), which [G p.21] calls legitimate warm-up; **no position,
average entry or realized P&L is carried from the frozen full-tape run**.

### 4.3 The PNL series

Per book and day the record carries, in exact-rendered decimal text at the declared 12 significant
digits (D113(b)):

* `gross_return` = the day's price P&L / denominator;
* `net_return` = the day's equity change / denominator (gross less fees and funding);
* `equity_end_usd`;
* `fees_usd`, `funding_usd`, `traded_notional_usd` and the turnover ratio on the day's start
  equity;
* gross/net exposure at the close and the number of open positions;
* the day's rebalance/suspension state (the reason-coded no-trades). The per-day event ledger
  (orders, fills, marks, funding settlements, blocked orders, terminations) is carried in the
  gitignored detail file, whose digest, byte count, row count and content the committed record
  pins; the committed record carries the book-level totals in `books[*].events`,
  `books[*].funding_skipped` and `books[*].terminations` (min-notional rejections are counted
  there from the engine's rejection list, not written as event rows).

The summary carries the cumulative net and gross return, the maximum drawdown (the same
peak-to-trough definition as `aiquant.crypto.baselines.report.max_drawdown`, applied to the
record's own net-return equity curve at the declared working precision), its window and duration,
the turnover/positions summary and the identity residual.

A **gitignored detail file** (`data/reports/paper/paper_detail.jsonl.gz`, gzip `mtime=0`) carries
one row per book, day, event and per-instrument target/fill so the committed record stays small.
The committed record carries the detail file's digest, byte count and row count, and the sizes of
every committed artifact. The 24 MiB repository budget is not approached: the measured committed
record is 2,051,274 bytes (the 456-day series for six books plus the 2,280 per-day cross-check
rows), and the Markdown renders the same summaries.

## 5. The cross-check policy

The frozen `reports/pb5/baselines.json` series are compared **day by day** for
`trend`, `xsmom`, `carry` and `venue_benchmark`: for each window day found in the frozen series'
own calendar (the `eligible_count` keys), the record publishes in `cross_check.per_baseline[*].daily`
the day, the paper net return, the frozen value and their difference, plus the summary
`days_compared`, `max_abs_diff`, `mean_abs_diff`, `sum_diff` and the two cumulative returns.

The policy is explicit and measured:

* **the precision is declared**: each day's paper-minus-frozen difference is an exact
  `Fraction`; the aggregates (mean, sum, cumulative returns and the drawdown path) are computed
  at a declared 60-significant-digit `Decimal` working precision and rendered at the record's
  12-significant-digit declaration. This keeps the builder bounded — an exact sum of 456
  heterogeneous exact fractions would grow multi-thousand-digit denominators and spend minutes in
  GCD normalisation for no published benefit;
* **never claim identity that was not measured**: `difference_zero` is `true` only when every
  published difference is exactly the rendered zero; otherwise the record publishes the measured
  numbers and the reasons;
* **the state difference is named**: the paper run's cold start versus the frozen books' full-tape
  state (positions, entries and P&L carried from `2020-03-31`), with the measured first-30-day and
  last-30-day mean absolute differences published as support;
* **the path differences are named**: the engine's independent sizing/account path versus the
  baseline cores; the daily-boundary mark basis; the complete tape versus the frozen artefact's
  `4bc5cee3…` pin (the span equivalence of §3.1); the current `FROZEN_v3` spec versus the frozen
  artefact's `FROZEN_v2` pin (v3 is additive by its own written reason; no value used by the books
  moved);
* **the benchmark's no-cost convention is named**: the frozen benchmark is a return-space
  comparator with no execution costs, and the paper replay matches that convention;
* **the BTC comparator is not day-comparable**: the frozen artefact carries a **full-sample
  two-point return**, not a daily series. The record says so (`comparable: false`, with the reason),
  carries the frozen full-sample value as context and the paper run's own window two-point return;
  it never compares the two as if they were the same window;
* **cash is the measured-zero case**: both series are the zero return on every day; the difference
  is exactly 0 and the record states why (a constant-cash account has no execution, valuation or
  funding dependence).

The record carries the comparison in `cross_check.per_baseline`; each row's `reason` text is
generated from the measured numbers, not asserted.

## 6. The record

`reports/paper/` contains:

| file | content |
|---|---|
| `paper_run.json` | the machine record: state, subject, window and holdout proof, identities, the six books' series and summaries, the cross-check, the limitations, the detail digest, the size accounting and the content assertions |
| `paper_run.md` | the human rendering of the same values (no value exists only in the Markdown) |
| `manifest.json` | the input identities and the artifacts' own sha256/byte counts |
| `README.md` | the directory's contract (not generated) |

`paper_run.json` carries no timestamp, no generating commit beyond the declared `code_commit`
input, no absolute path and no random value. `--command check` regenerates every byte in memory
and compares; the regenerated `code_commit` is read from the committed record (an input), and the
check additionally refuses when the present paper sources' digest differs from the record's
declared `identity.source_digest` (the digest is over the paper, ledger, baseline and freeze-gate
modules, so a moved source cannot pass as the code that produced the numbers).

## 7. The PNL panel

`ui/src/panels/PnlPanel.tsx` reads `reports/paper/paper_run.json` through the existing
digest-verifying artifact layer (`ArtifactSection`), like the PB5 panel. It renders:

* the run's identity (window, tape pins, rule set, cost model, code commit, seal status);
* the empty-shortlist statement and the four declared statements (harness demonstration; not
  evidence for the discovery; holdout untouched; benchmark, not a P5 evaluation);
* per-book tiles and the daily net-return chart (the record's own series);
* the drawdown, turnover and positions summaries;
* the event summary and the identity residual;
* the cross-check table with each difference and its reason, and the non-comparable BTC row;
* the detail digest and the artifact sizes.

It derives no statistic: every cell is a record key, and an absent key renders as absent with its
reason. It is registered in `App.tsx` under **Outcomes**, after the P2 chain.

## 8. Tests (how each acceptance item is satisfied)

| acceptance item | test |
|---|---|
| byte-identical regeneration + `--check` | `test_paper_trading.py::test_regeneration_is_byte_identical_and_check_detects_a_moved_byte` — a synthetic tape/rules build twice, compare every byte; mutate a committed artifact and assert `check` reports the mismatch |
| the PNL identity residual is 0 | `test_paper_trading.py::test_engine_identity_residual_is_zero_on_the_cash_book` — a synthetic integer-valued day run through the fast engine; assert the measured residual is exactly 0 — and `test_a_position_book_closes_the_identity_within_the_frozen_tolerance` — a position book measured against the frozen 0.01 USD tolerance ([G p.19]); the real record reports every measured residual |
| the window is inside validation and before holdout | `test_paper_trading.py::test_window_is_inside_the_validation_region_and_before_the_holdout` — built from the committed spec; assert the ordering and every decision day |
| the seal's status is unchanged | `test_paper_trading.py::test_seal_status_is_never_used_from_its_own_sources` — the committed freeze block plus a synthetic registry counter; assert `never_used` |
| the cross-check's numbers are present and its difference explained, including 0 | `test_paper_trading.py::test_cross_check_publishes_the_numbers_and_explains_zero` and `..._explains_a_nonzero_difference` |
| the shortlist is empty and cited | `test_paper_trading.py::test_the_record_states_the_empty_shortlist_with_its_hash` |
| the panel renders (vitest) | `ui/src/panels/PnlPanel.test.tsx` |

The full `make check` gate (ruff, format, mypy `--strict`, oracles, pytest) runs on the committed
tree; the UI gate is `npm test`, `npm run typecheck`, `npm run build`.

## 9. Security and read-only posture (checklist applied)

* **Inputs**: every path is explicit; every manifest digest is verified against the identity the
  record pins; the shortlist and Phase-1 record hashes are checked before parsing; the window is
  re-asserted from the frozen spec.
* **Reads**: `data/**` is opened read-only; the registry uses `mode=ro` and `PRAGMA query_only=ON`;
  no network, no live keys, no exchange calls.
* **Writes**: under the repository only `reports/paper/` (committed) and `data/reports/paper/`
  (gitignored detail); the tape projection and filtered membership log live in an OS temporary
  directory and are removed. The detail gzip is deterministic (`mtime=0`).
* **Secrets**: none read, none printed; the module never names the sealed store's path or name
  (C1's static guard).
* **Failure modes**: a missing/differing manifest, a missing bar for a declared fill, a funding
  hole, a spec/shortlist mismatch or a non-empty shortlist all refuse with a typed error and a
  non-zero exit; a missing value is never written as zero.

## 10. Limitations (carried in the artifact)

1. The **evaluated search candidates cannot be replayed** — their DSL sources were not persisted,
   only canonical hashes. Owed improvement for any future search: persist the canonical source.
2. The **shortlist is empty**; the run demonstrates the harness over the frozen baselines and is
   **not evidence for the discovery** (PD62; [G p.31]).
3. The run is **not P5**: a prospective evaluation of a finalist and the [G p.31] handoff do not
   occur; the holdout is untouched.
4. The **cold start** and the independent engine path make the paper series differ from the frozen
   full-tape series; the differences are measured day by day and explained, never assumed away.
5. **Funding holes** skip the whole settlement hour for that segment; every skipped settlement is
   recorded with its reason (never a zero).
6. The **carry pair is two ledger accounts** (spot + perp), summed; there is no cross-margining
   (PD16 v2 says the collateral is never netted for margin).
7. The `FROZEN_v3` spec is used; the frozen PB5 artefact pinned `FROZEN_v2`. v3's own written
   reason is additive (the `records.manifest_form` section), and the run's record states both pins.
8. No claim is made about the future performance of any rule set; the paper run is a benchmark.

## 11. The operational session engine (PD62, post-D188)

### 11.1 Scope and authority

Section 4's adapter is a **one-shot historical replay** of the six frozen baselines. This section
adds the **session engine**: a persistent, resumable paper session over a discovered DSL candidate
or one of the six baselines, advancing one decision day at a time. It does not change the static
record, its `record|check` commands, the evaluator's semantics or the frozen portfolio
specification.

Authority: PD62 and [G p.31] (prospective paper evaluation is evidence distinct from discovery; it
never strengthens a discovery claim), [G p.17] (the event order and the accounting identity), [G
p.18] (costs and the traded notional), [G p.19] (the frozen 10 bp model, the gross limit, the
instrument cap), [G p.21] (the region partition and the warm-up), [G p.7] (missing is never zero),
[G p.26] (the registry is the record of every attempt) and [G p.27] (the evaluator accepts only the
compiled object and the frozen portfolio specification).

The discovered sources are read **read-only from the C1 registry**: `trial_specification.row_json
.canonical_dsl` is the source verbatim (D180), `trial_specification.canonical_hash` is the identity
pin, and `hypothesis.row_json.family` is the family/card. The source is compiled with the frozen
`dsl_limits` and the session refuses if the compiled canonical hash differs from the registry's.
Campaigns before `P1-REAL-0026` carry no recorded source (the owed improvement of §1.1); an
`--attempt-id` that names no specification row, or a row whose `canonical_hash` is null, refuses.

### 11.2 The region, the holdout and the session window

`--region validation` (the default) covers the frozen partition's validation region
(`2024-01-01 .. 2025-03-31`); `--region discovery` covers the frozen first decision through
`partition.discovery_end` (`2023-12-31`). The holdout region is **unrepresentable**: the command
accepts only `validation|discovery`, and the engine's region enum has exactly those two members.
The holdout is never opened; `paper_tape`'s guard (window inside validation and strictly before the
holdout) remains the loader's own proof, and the discovery loader carries the same
`end < holdout_start` assertion.

Decision days are the days the data source's own eligibility ledger carries inside the region
(`start <= day <= end`). This is the evaluator's own grid: the first membership day
(`2020-03-31`) is a lagged row for the first discovery decision, and the campaign grid
(`2020-03-31 .. 2023-12-31`) is reproduced exactly. A session's first decision is the region's
first such day; the first day's segment starts at the previous day's close, so the source tape
must carry the previous day (the loader already does). The session's tape identity restates the
projection rule for its own month span (the frozen `TapeIdentity` sentence names the paper
record's validation span, which would be false for discovery); the measured counts are the
loader's own.

Warm-up: the tape is loaded from `region.start - 92 calendar days` — PD22's
`min_observed_days = 90` complete daily bars plus the two boundary bars that form the first and
last daily return of a 90-return window ([G p.21] calls the warm-up legitimate); the validation
tape uses the same span (the session loader is one parameterized loader, so ``record|check``'s
own loader constants are untouched). No position, average entry or realized P&L is carried from
any earlier run: every session is a cold start at its first decision.

### 11.3 The state machine

Each session lives under `data/reports/paper/sessions/<session_id>/` (gitignored; the only writes
this feature makes). `state.json` is the single source of the account:

| key | content |
|---|---|
| `run_type`, `schema_version` | `paper_session`, `1` |
| `session_id` | the declared id (safe characters only) |
| `identity` | source kind (`candidate` or `baseline`), attempt/campaign ids, canonical DSL hash and source digest, family, declared parameters, baseline name; region; window; crypto/search spec pins; tape identity (`PaperTape.identity.as_mapping()`); cost model; `session_seed` (exactly `0`, with the written reason that the engine has no stochastic step); code commit |
| `starting_cash_usd` | the frozen `risk.starting_equity` (PD21) |
| `state` | the ledger account: `wallet_usd`, `positions`, `entries`, and (carry only) the two account states and the open pair records — every value an exact `n/d` fraction |
| `days_done`, `next_decision_index` | the committed prefix length and the next decision |
| `equity_usd`, `cumulative_pnl_usd`, `cumulative_net_return` | the summary at the last committed day |
| `last_day` | the last committed decision day or `null` |
| `reference` | how `reference.jsonl` was produced (evaluator vs frozen PB5), its definition and provenance |

Every day is one JSONL row in `events.jsonl` (append-only): `day`, `targets`, `orders`
(the day's target orders), `rejections` (the engine's reason-coded refusals), `fills` (instrument,
quantity, fill price, notional, fee, realized delta), the closing `positions`, `cash_usd`,
`equity_start_usd`, `equity_usd`, `daily_net_return`, `daily_net_return_on_denominator`,
`cumulative_pnl_usd`, `fees_usd`,
`funding_usd`, `traded_notional_usd`, `gross_exposure`, `net_exposure`, `positions_count`,
`rebalanced`, `suspended_reason`, `funding_skipped`, `terminations`, `marks_fallback`, the
`identity` residual block, and `state_after` (the complete account after the day, so a committed
event can rebuild a state file that a crash left behind). No timestamp, no random value and no
absolute path appears in either file; two fresh sessions from identical inputs produce byte-identical
`events.jsonl`.

`start` writes `state.json` atomically (temporary + `rename`) and creates an empty
`events.jsonl`. It also writes `reference.jsonl` (§11.5); for a candidate it writes `panel.json`
(the evaluator's own panel, exact-text encoded) and `plan.jsonl` (one row per decision day: the
targets built by the frozen stages at start, so later steps read the frozen decisions rather than
rebuilding the panel).

`step --days N`:

1. takes an exclusive `flock` on the session directory's `lock` file;
2. loads `state.json` and the committed event prefix; if the events carry more rows than
   `state.days_done` (a crash between the event append and the state rename), the state is rebuilt
   from the last event's `state_after` — the committed result is kept, never duplicated;
3. re-reads the registry source and refuses if its canonical hash differs from the state's;
4. for each of up to `N` days from `next_decision_index`: builds the day's targets (candidate:
   `score_rows` → `decision_scores_from_rows` → `legs_of`, the evaluator's own stages; baseline:
   the frozen book's decision function), builds the day's `Program` exactly as §4.1 does (rebalance
   at the decision instant, fill at `D 01:00Z`, the declared funding instants, marks at the same
   precedence, lot rounding and minimum notional from the declared instrument terms), runs
   `run_program_fast`, sums the day's deltas, applies the termination roll, appends the event row
   and atomically replaces `state.json`;
5. a step whose next day is already committed (a lagging state after a crash) appends nothing for
   that day and returns the recovered state (idempotent); a step whose next day is not committed
   advances it.

Refusals (exit 3): unknown session, absent/uncompiled source, a holdout region, a step past the
region's last decision, a state whose source hash disagrees with the registry's, a state whose spec
pins disagree with the loaded specs, and any engine input the tape cannot supply. A missing value
is never written as zero.

### 11.4 The day's decisions

**Candidate.** The panel is the evaluator's own construction (`build_decision_panel`'s rules: the
newest bar strictly before the 00:00 decision per D86, the membership flag keyed at the decision,
the completed prior day's exact funding total per PD19, and `ret_1d` from the library's own
`derive_returns`) built from the paper tape's loaded rows. The panel is built this way rather than
through an evaluator `WorldTables` because the evaluator's `WorldTables` gates every read to **one**
declared region, and a validation session's legitimate warm-up (2023-10..2023-12) lies in the
discovery region; a single context cannot carry both without bypassing the per-row seal (recorded
as a spec ambiguity, §11.9). The stages the decision depends on are the evaluator's own:
`score_rows` evaluates the compiled score and mask; `decision_scores_from_rows` builds the
cross-section; `legs_of(..., frozen_portfolio_specification())` applies the frozen portfolio
specification — rank descending with the PD5 instrument-id tie-break, `floor(N/5)` names per leg,
`leg_weights` at `1/2`, the caps pipeline (instrument `1/10` → leg `1/2` → gross `98/100`, excess
to cash). A leg rule yielding zero names leaves the rebalance unavailable and the previous book
standing (C3-A9); a name with no computed target holds (D128) and an explicit zero exits. The
declared parameter table recorded with the attempt (`row_json.declared_parameters`, `n/d` text) is
bound exactly as `evaluate_trial` binds it; the compilation and the hash check use `load_limits()`.

**Baseline.** The frozen rule books of §4.2 are used unchanged: `trend_book`, `xsmom_decision`,
`lagged_membership`, the carry condition/open/close pair, the BTC two-point comparator's
information close and the cash account. The held book passed to each rule is the session's current
positions, so the "absent from the book holds" and "leavers are explicit zeros" rules retain their
frozen meaning.

### 11.5 The reconciliation (measured, never forced)

`start` produces `reference.jsonl` and records its provenance in `state.identity.reference`:

* **candidate**: the evaluator's own evaluated result — `run_account` over the evaluator panel's
  legs for the same region, with the frozen portfolio specification, the frozen cost model and the
  evaluator's `min_notional` convention (the first declared instrument's terms). The day label is
  the decision day;
* **baseline** (`trend|xsmom|carry|venue_benchmark`): the frozen `reports/pb5/baselines.json` day
  series (`daily_net_account_returns`, keyed by the artefact's own `eligible_count` calendar) over
  the session's days — the same source and rule as §5;
* **`cash`**: the frozen comparator's zero daily series;
* **`btc`**: not day-comparable; the frozen artefact publishes a full-sample two-point return, so
  the reference is recorded as unavailable with its reason and the session's own two-point return
  is reported as context. Never a zero.

`export` compares the recorded days with the reference days present in both calendars and publishes
`days_compared`, `days_missing`, `missing_days` (with the reason), `max_abs_diff`,
`mean_abs_diff`, `sum_diff`, the two cumulative returns and a generated `reason` naming the
measured terms:

* **lot rounding** — the ledger sizes at the declared lot step and minimum notional, so a target's
  notional is truncated to an executable quantity; the evaluator's return model sizes at the exact
  target weights;
* **delay fills** — the ledger fills at the PD20 `D 01:00Z` bar's open (and marks the day's close);
  the evaluator's return model books the same fill instant but models the fill price and the cost
  from its own world's fill-bar read, without the ledger's account, wallet and rounding path;
* **funding partition** — the ledger settles each declared funding instant on the held position at
  that instant; the evaluator charges a settlement at or before the fill on the pre-fill book and a
  later one on the post-fill book. A funding hole skips the whole hour (reason `late_publication`),
  never charged as zero;
* the session's `daily_net_return` is the equity change over the day's start equity (the
  evaluator's headline definition) while `daily_net_return_on_denominator` is the net P&L over the
  frozen denominator (the baseline artefact's definition). The export states which one was
  compared;
* **warm-up** — the session panel starts 90 calendar days before the region's start (PD22's
  `min_observed_days`, [G p.21]'s legitimate warm-up), while the stored evaluator series' panel
  starts at its region's world start. A window longer than that warm-up can read a value in the
  session where the evaluator read missing; the compared days are the same days.

`difference_zero` is `true` only when every compared difference is exactly the rendered zero.
`mean_abs_diff` and `sum_diff` are exact Fraction aggregates rendered at the record's 12
significant digits (D113(b)): the counts are small (one session, not 456 days x 6 books), so an
exact sum is bounded.

### 11.6 CLI and the console

`paper_cli --command start|step|status|list|export` (and `check --session-id S` for a session's
export bytes) are added; `record|check` without a session id are byte-for-byte unchanged. `status`
prints the state and the day rows' equity/PnL summary plus the remaining days; `list` prints every
session with its identity, days done/remaining and latest equity/PnL; `export` writes
`export.json` (identity, every day row, summary, reconciliation, content assertions), with no
timestamp and no absolute path.

The console gains a read-only `/console/paper/sessions` endpoint: it lists
`data/reports/paper/sessions/*/state.json` (validating each session id and the state's own
`run_type`), and returns identity, days done/remaining, latest equity, cumulative PnL and the last
day row (read from the final parseable line of `events.jsonl`). A malformed state is an honest
per-session error, never an empty session; an absent sessions directory is `available: false`.
`PnlPanel` gains a "Paper sessions" section beside the static record: sessions are selectable and
show their equity, PnL, days and the last day's row. The static record's rendering is unchanged.

### 11.7 Tests (how each acceptance item is satisfied)

| acceptance item | test |
|---|---|
| start/step/status/list/export happy paths | `tests/unit/phase1/test_paper_sessions.py::test_start_step_status_list_export_happy_path` |
| idempotent step | `...::test_step_is_idempotent_and_appends_nothing` |
| resume after a simulated crash | `...::test_a_lagging_state_is_rebuilt_from_the_committed_event` |
| refusals (unknown session, absent source, holdout, past the last day, hash mismatch) | `...::test_refusals`, `...::test_the_state_source_hash_is_checked` |
| 3-day decisions equal `decision_scores_from_rows` | `...::test_three_day_decisions_equal_the_evaluator_scores` |
| export's exact keys | `...::test_export_carries_the_declared_keys` |
| region guard (holdout refused, proof by test) | `...::test_the_holdout_region_is_unrepresentable` |
| determinism (byte-identical events) | `...::test_two_fresh_sessions_produce_byte_identical_events` |
| baseline session and its cross-check | `...::test_baseline_session_cross_check` |
| the console endpoint | `ui/scripts/console-paper-sessions.test.mjs` |
| the panel section | `ui/src/panels/PnlPanel.test.tsx` |

### 11.8 Security and read-only posture

Every registry read uses `aiquant.phase1.record.open_registry_read_only` (`mode=ro`,
`PRAGMA query_only=ON`); every tape read is the existing paper loader's read-only path; the frozen
baseline artefact is read-only. No network, no live key, no shell. The only writes are the session
directory's own files; `data/` elsewhere is untouched. Session ids are restricted to
`[A-Za-z0-9][A-Za-z0-9._-]*` and are never interpolated into a path without that check (the console
applies the same rule), so a crafted id cannot escape the sessions root. No secret is read or
printed.

### 11.9 Spec ambiguities recorded (not guessed)

1. The **session seed**: the engine has no stochastic step (the same inputs give the same day), so
   the state records `session_seed: 0` with the written reason "no stochastic step exists"; it is
   not a generated value and it seeds nothing.
2. The **warm-up**: the frozen plan fixes `min_observed_days = 90` (PD22) but does not state a
   paper-session load start; the engine loads `region.start - 92 days`, the 90 complete bars plus
   the two boundary bars a 90-return window needs. This is a proposed default derived from PD22,
   not a [G] number.
3. The **validation candidate reconciliation**: the evaluator's stored campaign series cover the
   discovery region only. The session therefore computes the evaluator's own `run_account` result
   over the validation tape rather than claiming a stored series that does not exist.
4. The **baseline `btc` day series**: the frozen artefact has no daily BTC series (a two-point
   comparator); the export records `comparable: false` with that reason, never a zero difference.
5. The **panel build and the region gate**: the evaluator's `WorldTables` reads are gated to one
   declared region, while a validation session's warm-up (2023-10..2023-12) is discovery data. The
   session therefore builds the panel with the evaluator's own rules from the paper tape's loaded
   rows (which the loader has already proven are strictly before the holdout) and uses the
   evaluator's frozen score/ranking/portfolio stages unchanged; it does not weaken any region gate.
6. The **discovery tape's daily entries**: the complete tape carries daily kline entries inside the
   discovery span (measured; the validation span carries none). The session's loader projects the
   monthly entries, measures the monthly set against the PB5 inputs manifest on the same span, and
   records the excluded daily-entry count in the tape identity; it does not read a daily entry.
