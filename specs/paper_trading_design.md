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
