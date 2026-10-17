# `reports/paper/` — the paper run (PD62) and its PNL record

This directory is the committed record of the user-ordered paper-trading deliverable: the frozen
PB5 baseline rule set replayed over the **validation region** (`2024-01-01 .. 2025-03-31`) day by day
through the crypto ledger engine, with a measured cross-check against the frozen
`reports/pb5/baselines.json`. Design: `specs/paper_trading_design.md`. Authority:
`docs/plan_phase1.md` PD62; [G pp.21, 31].

## Status

The Phase-1 shortlist is **empty** (`reports/phase1/shortlist_freeze.json`, sha256
`8efdbf75…`): no candidate reached `frozen_for_validation` in any campaign (D171). With no discovered
candidate to replay — and because the evaluated specifications' DSL sources were never persisted —
the subject of the run is the **frozen PB5 baseline rule set**: the four [G p.16] books plus the two
[G p.15] comparators (`btc_buy_and_hold`, `cash`). The record states, in words and in keys, that the
run **demonstrates the harness over the declared baselines** and is **not evidence for the
discovery** (PD62; [G p.31]). The holdout is untouched.

## Files

| File | Content |
|---|---|
| `paper_run.json` | the machine record: the window and holdout proof, the shortlist's empty status and hash, the rule/tape/spec/cost/seal identities, the six books' daily net and gross PNL series and summaries (drawdown, turnover, positions, events, identity residual), the measured cross-check against `reports/pb5/baselines.json` with its reasons, the limitations, the detail digest and the content assertions |
| `paper_run.md` | the human rendering of the same values (no value exists only in the Markdown) |
| `manifest.json` | the input identities (the complete tape, the PB5 inputs manifest, the frozen baselines and freeze manifest, the shortlist, the Phase-1 manifest, both specs, the code commit and the paper source digest) and the committed artifacts' own byte counts and sha256 |
| `paper_detail.jsonl.gz` (gitignored, under `data/reports/paper/`) | per book: a day row for the run-series books (trend, xsmom, venue_benchmark, cash; targets, funding plan, skips), the carry decision rows, one row per engine event (positions, marks, equity, deltas, fees, funding, residual, fill notional) and the termination rows. Every row names its book and day. The committed record carries its digest, byte count and row count |

## Regeneration and determinism

```sh
make paper          # write the record (the tape is read-only; the measured run takes about an hour)
make paper-check    # regenerate every byte in memory and compare (the same tape work) ```

The tape is gitignored and lives under `--data-root` (default `<repo>/data`). In a linked worktree
the data directory stays in the main checkout, so pass it explicitly:

```sh
PAPER_ARGS="--allow-dirty --data-root /path/to/AIQuant/data" make paper
PAPER_ARGS="--data-root /path/to/AIQuant/data" make paper-check
```

The artifact contains **no timestamp, no absolute path and no random value**. The record's
`code_commit` is an explicit input (`git rev-parse HEAD`, `<sha>-dirty` when the paper/ledger code is
uncommitted) and its `identity.source_digest` hashes the paper, ledger, baseline and freeze-gate
modules; `paper-check` uses the committed record's own commit and refuses when the present source
digest differs. The detail gzip is deterministic (`mtime=0`). Two runs on identical inputs produce
byte-identical files.

## Read-only guarantees

* `data/**` is read-only: the complete klines manifest, the PB2 membership log, the funding/mark
  manifests and the venue snapshots are opened for reading; the registry is opened with
  `mode=ro` and `PRAGMA query_only=ON`.
* No network, no exchange call and no key is used. There is no live trading.
* The only writes under the repository are the four files listed above; the detail file lives in
  the gitignored `data/reports/paper/`. The tape projection and the filtered membership log are
  written inside an OS temporary directory and removed when the tape is loaded.
* The sealed holdout is never read. The window ends `2025-03-31`, strictly before
  `holdout_start = 2025-04-01`; the seal's status is read from its own sources (the registry's
  counters and the shortlist freeze's holdout block) and is `never_used`. The module never names the
  sealed store (C1's static guard).

## What the record does and does not claim

* It reports the measured PNL of the frozen baseline rule set on the complete tape over the
  validation window, with the engine's own `[G p.17]` identity checked at every event.
* It reports the **measured difference** between the paper series and the frozen full-tape series,
  day by day, and explains it: the paper run is a cold start at the window's first day while the
  frozen books carry their state from `2020-03-31`; the ledger engine is an independent accounting
  path; the daily boundary is the day's last trade close and funding uses the venue mark (D98); the
  frozen artefact pins the PB5 inputs manifest (`4bc5cee3…`) and `FROZEN_v2` while the paper run
  reads the complete tape (`b466046c…`, with a measured entry-identical projection) and
  `FROZEN_v3` (additive). It never claims an identity it did not measure.
* It does **not** claim a discovery, a replay of a discovered candidate, a P5 prospective
  evaluation, or any holdout read. No claim is made about future performance.
