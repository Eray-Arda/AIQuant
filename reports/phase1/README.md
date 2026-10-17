# `reports/phase1/` — the Phase-1 record (P6) and the shortlist freeze (P3)

This directory closes the Phase-1 discovery. The artifacts are built from **committed inputs and a
read-only registry snapshot**; nothing here is hand-edited. Design:
`specs/phase1_record_design.md`. Authority: `docs/plan_phase1.md` (FROZEN, D147) rows P3/P6,
D153 §7 (the pre-registered end rule), D146/PD56 (the operating budget), D168 (the certified
bound's scope), D169 (the matched-null design ratified and unrun), D170 (0014's refusal and the
per-round registry fix). [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`.

## Status

The discovery is a **measured null**: no candidate reached `frozen_for_validation` in any campaign,
the frozen shortlist is empty, and the single-use holdout reservation is intact (no receipt, no
event, status `never_used`). A null result is a legitimate outcome [G p.2]; it is recorded as such,
never converted into a promotion.

## Files

| File | Content | Authority |
|---|---|---|
| `phase1_record.json` | The P6 record: chain, PD36 accounting, primary-test evidence, verdict and scope, D168's bound scope, holdout proof, runtime/cost, data versions, the 0021 exhaustion row, exceptions/limitations, sign-off reservations, the [G p.36] enduring rule, content assertions | [G pp.2, 21, 25, 26, 28, 31, 32, 34, 36] |
| `phase1_record.md` | The human rendering of the same values (no value exists only in the Markdown) | the same pages |
| `shortlist_freeze.json` | The P3 freeze: zero qualifying families, the frozen selection rule and cap cited, the content hash, the P4-does-not-occur statement | [G pp.28, 31]; `specs/search_spec.yaml` |
| `manifest.json` | The inputs (campaign-record hashes, registry query digest, spec hash, Gate C pins, exceptions hash) and the artifacts' own sha256/byte counts | [G p.26] |

## Regeneration and determinism

```sh
make phase1-record          # write the four artifacts
make phase1-record-check    # regenerate in memory and compare every byte
```

When `data/` is not inside the checkout (for example in a linked worktree, where the gitignored
`data/` directory stays in the main checkout), pass the read root explicitly:

```sh
PHASE1_RECORD_ARGS="--data-root /path/to/AIQuant/data" make phase1-record
PHASE1_RECORD_ARGS="--data-root /path/to/AIQuant/data" make phase1-record-check
```

The artifact contains **no timestamp, no generating commit, no absolute path and no random value**.
Two runs on identical inputs produce byte-identical files; `check` fails on any missing or
differing byte. The campaign records' `code_commit` values and the input hashes are pinned instead.

## Read-only guarantees

* `data/**` is only read. The registry is opened with `file:...?mode=ro` and
  `PRAGMA query_only = ON`; a write through that connection fails.
* `reports/gate_c/`, `specs/search_spec.yaml` and `docs/exceptions.md` are read and hashed, never
  written.
* The only writes are the four files in this directory (plus this README, which the generator does
  not write).

## What the record does and does not claim

* It reports the measured chain's accounting under PD36 (distinct evaluated specifications from the
  registry: proposals and neighborhood slots stated separately, reuse hits, ceiling arithmetic).
* It carries every recorded primary-test evidence row and names the arrivals whose p-values predate
  the evidence field (P1-REAL-0009's three).
* It states D168's limitation: the certified 2.95% bound was measured at zero cost-screen survivors
  and a two-decision-day tape and does **not** transfer to Phase 1's operating depth; the
  matched-null harness is designed and unrun, and no promotion claim rests on any bound.
* It does **not** claim a discovery, a holdout read, an independent review, or that the matched-null
  check ran. The sign-off rows are reserved for the user with the D134 marker convention
  (`CONTROLLER-SIGNOFF-REQUIRED`; [G p.34]: agent output is not a sign-off).

## Era boundary (2026-10-17)

This record documents the **null search under Gate C v1** (`a5c8f754…`): its vocabulary was
`close`/`eligible`/`quote_volume`, and its certified realized budget was 9 unique evaluations per
campaign. **Gate C v2 (`07d1b6b0…`, the funding recertification, D175/D176) supersedes the
certification**: it widens the readable vocabulary to include `funding_rate`, `ret_1d`,
`past_funding_sum` and `volatility`, and raises the certified realized budget to 12. The record is
deliberately **not** regenerated against v2 — it is the historical record of what the chain
searched, and its verdict's scope must name that chain's vocabulary, not the current one. A
regeneration against the current tree therefore reports a supersession mismatch in
`make phase1-record-check`; that mismatch is the era boundary, not a defect. The successor chain
(the funding-vocabulary search) will produce its own record.
