# Paper run — the frozen PB5 baseline rule set (PD62)

> The frozen Phase-1 shortlist is empty: no candidate reached `frozen_for_validation` in any campaign (reports/phase1/shortlist_freeze.json, freeze_id P1-SHORTLIST-0001, sha256 8efdbf7521ed6c5b6fd42f1a9e2d59f43ef762101676b5c9f4ce389f8e168ef8).

> This run demonstrates the paper harness over the frozen PB5 baseline rule set (the four [G p.16] books plus the two [G p.15] comparators). It is a benchmark of rules that were frozen before the search; it is not a replay of a discovered candidate.

> This run is NOT evidence for the Phase-1 discovery. PD62 and [G p.31] make a prospective paper evaluation distinct evidence; it cannot strengthen, repair or re-open the measured null. The discovered-candidate replay is impossible on this tree because the evaluated specifications' DSL sources were never persisted.

> The sealed holdout is untouched: no receipt, no access event and status `never_used`, read from the registry's own counters and the shortlist freeze's holdout block. The window ends 2025-03-31, strictly before holdout_start = 2025-04-01.

## Window

`2024-01-01` .. `2025-03-31` — 456 decision days. Validation region `2024-01-01` .. `2025-03-31`; holdout starts `2025-04-01`. The window is strictly inside the validation region and strictly before the holdout.

## Identity

| identity | value |
|---|---|
| complete tape | `b466046c4a660414c818aae4830e08e6517025d83c0241578f64b76fd6972a5d` |
| world hash | `75e2ac1f9f3651cab28a68251255fdc5be400bf1b4360e103781e7935cb1de16` |
| PB5 inputs manifest | `4bc5cee3136b917129a328802715c7739376eb0a08c1d907cb63486c9b78464c` |
| membership log | `e3fbe2a26791efd21127338db66696cb16ac24251b341b983e45524bd52d034a` |
| funding manifest | `4f7ebe8358127d7b4ff4dcc0dca27ea9b2d5adcbeed645207cdf7f7c5c8fa7b8` |
| mark manifest | `42fd7be66445147d4145cd2066cfdcda8e1450d7887f7596efd1909ac9599fa4` |
| crypto spec | `FROZEN_v3` `2a750ba9302705f823c5b6263a612702e68f4f57ae324f93bbf2a972d04d5ce4` |
| search spec | `FROZEN_v4` |
| frozen baselines | `2b12b896d61fe794e63d4d5d4df87a1e0db3e5af7d045ab123ea2ba9d64c9df5` |
| freeze manifest | `47742c946830825be51a577f1b7edf02e7194ce1db54a03e6ad407feb406cee7` |
| code commit | `dc88d06cf1ddae34938af703cd3966dee9aa30ad-dirty` |
| holdout seal | `never_used` (receipts 0, events 0) |

## Books

| book | cumulative net | cumulative gross | max drawdown | events | identity |
|---|---|---|---|---|---|
| `trend` | 0.0455339943242 | 0.106972980184 | 0.155830594312 | 207382 | passed |
| `xsmom` | 0.322868130920 | 0.497826575696 | 0.248021878978 | 96384 | passed |
| `carry` | 0.170114647833 | 0.00128507326172 | 0.00652138125938 | 4495 | passed |
| `venue_benchmark` | -0.566214112344 | -0.566214112344 | 0.756892241729 | 20447 | passed |
| `btc_buy_and_hold` | 0.574943116995 | 0.574943116995 | 0.552450584965 | 912 | passed |
| `cash` | 0 | 0 | 0 | 912 | passed |

## Cross-check against `reports/pb5/baselines.json`

| book | comparable | days | max abs diff | mean abs diff | sum diff | zero |
|---|---|---|---|---|---|---|
| `trend` | True | 456 | 0.0704971352676 | 0.00348114208436 | 0.124203248037 | False |
| `xsmom` | True | 456 | 0.213564685959 | 0.0274325327904 | -0.167311660836 | False |
| `carry` | True | 456 | 0.00316624050702 | 0.000200195635281 | -0.0438799747656 | False |
| `venue_benchmark` | True | 456 | 0.0928925481170 | 0.00643508374914 | -0.305277558116 | False |
| `btc_buy_and_hold` | False | 0 | None | None | None | None |
| `cash` | True | 456 | 0 | 0 | 0 | True |

Every difference is explained by the record's `reason` field: the cold start versus the frozen full-tape state, the independent ledger path, the daily mark basis and the tape/spec pins.

## Detail and limitations

The gitignored detail file `data/reports/paper/paper_detail.jsonl.gz` carries 333274 rows (44604659 bytes, sha256 `a1837ca548684af5a47d3656e5793ccdce0385b213bb48bf28ea6e4f7f49cb95`).

- The evaluated search candidates cannot be replayed: the campaign records persist the canonical hashes of the compiled specifications, not their DSL sources. Owed improvement for any future search: persist the canonical DSL source with every attempt.
- The shortlist is empty, so the subject is the frozen PB5 baseline rule set; the run is a harness demonstration and a benchmark, not a replay of a discovered candidate (PD62).
- The run is not P5: a prospective evaluation of a finalist and the [G p.31] handoff do not occur. The single-use holdout reservation remains intact.
- The paper run is a cold start at the window's first day: no position, average entry or realized P&L is carried from the frozen full-tape run. The frozen series' state is the measured reason its values differ from the paper series (see the cross-check).
- The ledger engine is an independent implementation of the [G p.17] accounting; its sizing, cost and marking path is not the PB5 driver's path. The measured differences are published, never assumed away.
- The paper run reads the complete tape (b466046c…) through a measured projection of its monthly entries: the complete tape carries no daily entries inside the loaded span and its monthly entries are entry-identical to the PB5 inputs manifest's in that span. The frozen artefact itself pins the PB5 inputs manifest (4bc5cee3…).
- The current crypto spec is FROZEN_v3; the frozen PB5 artefact pinned FROZEN_v2. v3's own written reason is additive (the records.manifest_form section), and no value the books read moved; both pins are recorded.
- A funding settlement hour carrying a hole for a held instrument is not declared for that segment; every due settlement at it is recorded as skipped with reason late_publication, never charged as a zero.
- The carry pair is replayed as two ledger accounts (spot + perpetual) whose equities are summed; the collateral is never netted for margin (PD16 v2).
- The venue benchmark is a return-space comparator ([G p.15]); its replay charges no costs and no funding, matching its frozen definition, and uses 100000 as a declared account level because the engine's lot/min-notional constraints cannot size a 1.0 account. The cross-check compares returns, not account dollars.
- No claim is made about the future performance of any rule set; the paper run is a benchmark.

The committed artifacts' byte counts are recorded in `manifest.json`. The record is read-only over `data/**`; the run makes no network call and uses no key.
