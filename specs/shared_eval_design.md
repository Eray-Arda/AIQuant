# Shared-panel, day-chunked evaluation (WP `shared-eval`)

Status: implemented; gates measured (see §9). Authority: [G p.32] ("Measure memory on a
representative slice and **cap concurrent workers**"; "Cache shared primitives by versioned keys";
"Measure evaluation seconds, memory peak, failed-job rate and model cost per campaign"), [G p.25]
("Publish runtime and cost alongside error/power estimates"), [G p.26] ("Exact duplicates can reuse a
cached evaluation, but every attempt remains in the log"; determinism), and the user directive of
2026-10-18 recorded as **D210** in `docs/decision_log.md`. Design note: `specs/p2_design.md` §25.

## 1. Scope

The campaign evaluator (`aiquant.search.eval.evaluate_trial`, reached through
`aiquant.campaigns.pipeline._evaluate` and the Phase-1 entry `phase1.campaign.run_p2_campaign`)
gains a **shared, immutable panel** published to `multiprocessing.shared_memory` as raw exact
buffers and a **day-partitioned** evaluation of the compiled score / mask / ordering-operand
expressions. The account walk, the summary and every downstream statistic are unchanged and stay
in the parent. `--workers` remains the only knob (cap raised from 8 to **12**, the host's core
count per the user directive); `--workers 1` is the existing serial path, byte for byte.

Out of scope: the frozen spec, the DSL semantics and compiler, the evaluator's arithmetic, the
record's frozen fields, the registry and the campaign protocol. No campaign was run.

## 2. The measured problem

The campaign's evaluation pool used `multiprocessing.get_context("fork")`
(`src/aiquant/campaigns/parallel.py`). Each worker inherited the parent's Python panel
(1,461 rows × 209 instruments × 5 columns of `Fraction`/`bool`/`Missing` objects) and the loaded
world. CPython reference counting writes a refcount on every read, so read-only access dirties
pages and defeats copy-on-write: 4 workers pushed ~20 GB into swap on a 16 GB host (D208), while 2
workers kept pageouts near zero (D209). The host has 12 cores; one evaluation is a sequential
exact walk of ~50–90 s.

## 3. Data contract: the shared panel

### 3.1 Built once, by the existing builder

The parent obtains the panel exactly as it always did (`PanelCache.load_or_build(world)` →
`build_decision_panel` or its versioned cache). `SharedPanel.from_build(build)` **serializes that
object**; it never re-derives a value. Rows, days, instruments and values are therefore the same
panel the serial path evaluates. The builder's own `ret_1d` column is stored
(`derive_returns(close)`), but the view derives `ret_1d` from `close` on demand exactly as
`dsl.library.Panel.field_values` does (the stored column is never read by the engine); this keeps
slice boundaries from changing the derivation rule.

### 3.2 Encoding (declared scheme)

One `multiprocessing.shared_memory.SharedMemory` block per shared panel. Its layout is a pure
function of `(row_count, asset_count, columns)`, computed by the same `_layout` function in the
parent and the workers:

* For every column of `build.panel.columns`, in declared order:
  * `present`: `uint8`, one per cell (1 = value present, 0 = `Missing`);
  * `reason`: `uint8`, one per cell (0 when present, else the index of the reason in the ref's
    declared reason table; the table is the panel's own `MissingReason` values in enum order);
  * a value part:
    * `bool` column (`eligible`): `uint8` value, 0/1;
    * rational column (`close`, `quote_volume`, `funding_rate`, `ret_1d`): an `int64` numerator
      array and an `int64` denominator array. Denominators are positive; the pair is the exact
      rational the panel holds (`Fraction` is always normalised).
* Anything that is neither a `bool`, a `Fraction` nor `Missing` refuses
  (`PanelNotShareableError`); no value is approximated, coerced or skipped.

`SharedPanelRef` carries the block name, its size, `decisions` (instants), `days` (ISO dates),
`assets`, the column table (name → kind, offsets) and the reason table. It is a frozen dataclass
and is the only object sent to a worker.

### 3.3 int64-fit rule (fail closed)

Before a block is allocated, `scan_int64_fit(build)` checks every rational cell of every column:

    -(2**63) <= numerator <= 2**63 - 1     and     0 < denominator <= 2**63 - 1

A single value outside the range stops the run with `PanelNotShareableError` naming the column,
row, asset, value and the bound. **No fallback approximation exists.** The scan result on the real
tape is in §9.1. The windowed fields' sources (`funding_rate` for `past_funding_sum`, `ret_1d` for
`volatility`) are physically encoded columns, so the scan covers them by construction; `close` and
`quote_volume` are the other panel inputs.

### 3.4 Worker side

`SharedPanelView` subclasses `dsl.library.Panel` so the reference engine accepts it unchanged. It
attaches the block read-only, maps `(local row, asset)` to the global cell, and materialises
`Fraction(num, den)`, `bool`, or `Missing(reason)` on demand. It implements `column`,
`field_values`, `close_rows` and inherits `window_values` (which memoises per `(field, window)` on
the view). No world, registry, ledger or file is reachable from a worker.

## 4. The day-partitioned rule

### 4.1 Chunk plan

For a panel with `n` rows, `c` chunks and `lookback = program.max_lookback_days`:

* `c = min(requested_workers, n)`; chunk `i` covers global rows `[start_i, stop_i)`, contiguous,
  in order; sizes differ by at most one (`base = n // c`, the first `n % c` chunks get one extra
  row). This is the declared rule; there is no threshold.
* `read_start_i = max(0, start_i - (lookback + 1))`. The **+1** is the derived-return guard: the
  earliest rational row a path can read is `start_i - lookback`, and `ret_1d` at that row is
  derived from its own previous close (a row the slice must contain). With this guard every
  `ret_1d` the engine can read sits at local index ≥ 1, where the slice's derivation is exact.
* The worker evaluates the full slice `[read_start_i, stop_i)` and returns only rows
  `[start_i, stop_i)`.

### 4.2 Why the concatenation is byte-identical

The engine is per-cell pure given the panel rows it reads: references read their own row, `lag` and
`delta` read row `i - n`, rolling operators read `[i - w + 1, i]`, and `rank`/`zscore` read one
row's cross-section. A path's total lookback is bounded by `max_lookback_days` (the compiler's sum
of every window step along the path, including windowed fields, rolling operators and lags). For a
desired row `i ≥ start_i`, every row it can read is `≥ start_i - lookback ≥ read_start_i + 1`, so it
is present, at a local index that reproduces the full-panel values:

* a rolling window's local start is ≥ 0 (near the global start the slice begins at 0 and the
  library's `pre_listing` boundary is the global one);
* a `ret_1d` read is at local index ≥ 1, so its derived previous close is present.

The parent concatenates the returned rows in chunk order, which is global row order. Each row's
cells are computed by the same `evaluate_all` call with the same declared parameter table and a
fresh cross-section memo per expression, exactly as `score_rows` does serially. The score, mask and
ordering-operand arrays are therefore equal element for element; every later stage (legs, the
account walk, IC, summary, packet, hash) runs unchanged in the parent on those arrays.

### 4.3 Cross-day state, identified and threaded

The **account walk** is path-dependent: `holdings`, `previous_fill`, `targets` and `equity` carry
from day `d-1` into day `d`, and sizing/rounding read `equity`; no chunk can start from a
reconstructed state. It is therefore **not** distributed: it stays in the parent, in decision
order, exactly as before. The score stage's only cross-day dependency is the lookback window, and
that is the warm-up dependency above: each chunk reads the **real panel history** before its
start, never a previous chunk's output. This is the complete list of cross-day state in one
evaluation.

## 5. The pool

* `multiprocessing.get_context("spawn")` only; no fork dependency. The pool is created for one
  evaluation when `chunks ≥ 2`, with `processes = chunks`, `pool.map` over module-level tasks
  (order preserved), and is closed before the parent continues. Workers import the package but
  inherit nothing from the parent: no world, no panel objects, no registry, no ledger, no file.
* When `chunks == 1` (or `--workers 1`) the serial `score_rows` path runs; the chunked path is
  never used to replace it.
* A worker exception propagates through `pool.map`; the pipeline's existing
  `_evaluate_one`/`_FailedEvaluation` capture turns it into the same candidate-level failure
  (same exception class and message) the serial path records.
* Pool lifetime is one evaluation. The shared block is created once per campaign in the Phase-1
  entry (`phase1.campaign.run_p2_campaign`), passed through `run_campaign` to the pipeline, and
  unlinked in that entry's `finally`.

## 6. Integration

* `src/aiquant/search/eval/panel_sharing.py` (new): `SharedPanel`, `SharedPanelRef`,
  `SharedPanelView`, `DayChunk`, `plan_chunks`, `scan_int64_fit`, `chunked_score_rows`.
* `src/aiquant/search/eval/evaluate.py`: `EvaluationRequest` gains `shared_panel:
  SharedPanelRef | None` and `day_chunks: int = 1`. When both are set and `day_chunks ≥ 2`, the
  score/mask/operand arrays come from `chunked_score_rows`; every other line is unchanged.
  The feature-cache path is preserved: a hit still serves the stored score array and recomputes
  only the mask/operand (chunked, since those are pure panel expressions).
* `src/aiquant/campaigns/pipeline.py`: `execute_campaign` takes an optional
  `shared_panel: SharedPanel | None`. When the request supplies a panel and the capped workers
  exceed 1, one shared panel is used for every evaluation batch — the 1x stage, the PD42 2x/3x
  cost scenarios and the PD52 neighborhood slots alike (all three call the same `_evaluate`, so
  all three receive the plan). The batch runs its items **serially in the parent** and parallelizes
  **inside each evaluation** over day chunks; the fork pool is not used on this path. The
  `workers` block reports `mode = shared_panel_day_chunks`, the chunk count actually used, and no
  reason; `CampaignExecution.workers_strategy` carries the distinction while `workers_mode` keeps
  its old meaning for every other caller.
* `src/aiquant/campaigns/parallel.py`: `MAX_WORKERS = 12` (the user directive's cap; [G p.32]'s
  host-local ceiling); the fork pool remains available for callers without a panel (the C6 phases
  and tests).
* `src/aiquant/phase1/campaign.py` (`run_p2_campaign`): builds the shared panel once per campaign
  when `workers > 1` and passes it through the runner; the CLI `--workers` option is unchanged.

**What stays serial, stated:** the account walk, the summary/packet, the IC series, the feasibility
and cost screens, and every ledger/budget/registry write. **What is parallel:** the compiled
expression’s per-row evaluation (score, mask, ordering operand) over contiguous day chunks.

**The throughput trade-off, stated.** The shared-panel path runs a batch's candidates one at a time
in the parent and parallelizes inside each evaluation; the old fork pool ran several candidates at
once and parallelized nothing inside one. For a program whose score stage dominates (the measured
P1-REAL-0036-A0009: 34.9 s of 54.8 s), the new path is faster on a single evaluation and keeps
memory flat; for a program whose serial tail dominates (P1-REAL-0026-A0001: 5.7 s score of 25.3 s),
a single evaluation gains less and a multi-candidate batch can be slower than the old pool. The
measured table is in §9.5 and the final report; the choice is the user directive's (more cores
without more RAM), and the record names which path ran.

## 7. Failure modes

| Failure | Behaviour |
|---|---|
| A panel value does not fit int64 | `PanelNotShareableError` before the block exists; the run stops (never an approximation). |
| A worker cannot attach the block / block unlinked | `FileNotFoundError` propagates to the parent and becomes that candidate’s failed evaluation; no silent serial retry. |
| A chunk worker raises | `pool.map` re-raises the same typed exception; `_FailedEvaluation` records its class/message exactly as the serial path. |
| `shared_panel` supplied without `panel` | `EvaluationInputError` in `evaluate_trial` (the parent needs the build for the decisions/membership). |
| `day_chunks < 1` | `EvaluationInputError` (a chunk plan is at least one). |
| Worker count > rows | `chunks = min(workers, rows)`, so no empty chunk. |
| A cache hit | The cached score array is served; mask/operand are recomputed (chunked), never served stale. |
| A campaign with `workers = 1` | The existing serial path; no shared block is created. |

## 8. Determinism

The shared panel is a pure function of the build; chunk boundaries are a pure function of
`(rows, chunks)`; `pool.map` returns tasks in declared order. The result is independent of the
chunk count and of scheduling. Measured: the serial path, 2, 4 and 8 chunks produce the same
`result_hash` for the recorded candidates (§9.2).

## 9. Gates (measured)

Run on 2026-10-18 on the real tape, checkout with the gitignored `data/` tree, read-only.

### 9.1 int64-fit scan (the real tape, P1-REAL-0026/0036 world)

`scripts/shared_eval_gates.py scan` on the real panel (1,461 rows × 209 instruments = 305,349
cells per column): **fits**, every value. Measured per column:

| column | kind | cells | missing | max abs numerator | max denominator |
|---|---|---|---|---|---|
| close | rational | 305,349 | 133,048 | 6,556,839 | 10,000,000 |
| eligible | bool | 305,349 | 0 | — | — |
| quote_volume | rational | 305,349 | 133,048 | 27,845,696,641,988,071 | 10,000,000 |
| funding_rate | rational | 305,349 | 134,784 | 17,166,137 | 100,000,000 |
| ret_1d | rational | 305,349 | 133,260 | 760,207 | 6,700,998 |

Every name is inside signed 64-bit (`2**63 - 1 = 9,223,372,036,854,775,807`), so the direct
int64 representation is used; no fallback design is needed. The windowed fields' sources are these
same columns (`past_funding_sum` reads `funding_rate`, `volatility` reads `ret_1d`).

### 9.2 Byte identity against recorded candidates

`scripts/shared_eval_gates.py identity` (read-only over `data/registry.sqlite` and the campaign
worlds), three families:

| candidate | family | canonical hash | net/gross values | recorded array sha256 | serial vs chunked result hash |
|---|---|---|---|---|---|
| P1-REAL-0026-A0001 | trend | `d7d9ab1e…0847b4` | equal (1370 rows) | equal (both) | `sha256:ede105a6…19464d` equal |
| P1-REAL-0036-A0009 | cross_sectional_momentum | `2019cb3f…293c5f` | equal (1370 rows) | equal (both) | `sha256:891e204c…560379` equal |
| P1-REAL-0036-A0017 | past_funding_interaction | `229cefd7…c75b8` | equal (1370 rows) | equal (both) | `sha256:bcdb39d7…b5ab2a` equal |

“Recorded array sha256” means the re-evaluated series was written with the registry writer's own
frame and compression into a temporary directory, and the file hash equalled the recorded
`result_array.sha256` for both `net_return` and `gross_return`. `tests/unit/test_shared_eval_gates.py`
pins the same three candidates.

### 9.3 Determinism across chunk counts

The same evaluation at `day_chunks ∈ {1 (serial), 2, 4, 8}` produces identical `result_hash`
values; the unit test also asserts the concatenated score arrays are element-for-element equal.

### 9.4 Fixture equivalence

The existing fixture-world walk tests (`tests/unit/search`, `tests/unit/campaigns`,
`tests/unit/phase1`) pass unchanged except the workers-mode pins, which accept the new mode name.

### 9.5 Memory and timing

Measured with a sampled `ps` harness (no `psutil` dependency) for the worker set and
`resource.getrusage(RUSAGE_SELF).ru_maxrss` for the parent. One real evaluation per candidate, on
the campaign's own world and grid; the result hash is identical in every run (the identity gate's
hashes above).

**Timing (wall seconds, one evaluation):**

| candidate | score stage share (serial) | serial | 4 chunks | 8 chunks | 4-chunk speedup | 8-chunk speedup |
|---|---|---|---|---|---|---|
| P1-REAL-0026-A0001 (trend, `trailing_mean(sign(ret_1d), 7)`) | 5.7 s / 25.3 s = 23% | 26.782 | 22.752 | 22.277 | 1.18× | 1.20× |
| P1-REAL-0036-A0009 (xsmom + `volatility(30)`) | 34.9 s / 54.8 s = 64% | 56.762 | 34.699 | 28.864 | 1.64× | 1.97× |
| P1-REAL-0036-A0017 (funding, `past_funding_sum(7)`) | 3.7 s / 24.4 s = 15% | 24.310 | 22.788 | 22.259 | 1.07× | 1.09× |

The speedup is exactly the score-stage share that moves to the workers: a program whose compiled
expressions dominate gains ~2× at 8 chunks, while a program dominated by the serial account walk
and packet gains little. The serial tail (account walk 9.6–10.3 s, summary 2.2 s, packet 4.7–4.9 s,
IC 0.5–0.6 s, decisions/legs 1.9–2.9 s) does not depend on the chunk count.

**Memory (peak resident memory, MiB; one A0009 evaluation, the same result hash in every row):**

| mode | workers | sampled peak sum | sampled peak single worker |
|---|---|---|---|
| shared_panel_day_chunks | 2 | 276.3 | 147.5 |
| shared_panel_day_chunks | 4 | 383.7 | 108.1 |
| shared_panel_day_chunks | 8 | 646.0 | 88.1 |
| fork_pool (certified path) | 2 | 4281.5 | 2136.5 |
| fork_pool (certified path) | 4 | 4306.5 | 1081.5 |
| fork_pool (certified path) | 8 | 4690.5 | 978.5 |

The parent holds the world and the panel (2,714.2 MiB with the block mapped) and the shared block
is 21.84 MiB. The shared path's eight workers together peak at 646–652 MiB (interpreter + one day
chunk each; the panel's pages are mapped once physically and are counted per process by RSS), and
each worker's peak does not grow with the worker count. The fork baseline's workers each inherit
the world and panel; the sampled RSS reaches 2.1 GiB per worker at 2 workers. At 4 and 8 workers
macOS compressed/swapped the duplicated pages instead of keeping them resident: at 4 the sampled
sum stayed ~4.3 GiB while the compressor held ~7.5 GiB; at 8 the sampled sum was 4.7 GiB while the
host's swap **grew from 4.0 GiB to 6.1 GiB** (~5.5 GiB used at peak), the compressor held ~7.7 GiB,
and the eight children were throttled to 25–60 % CPU under the pressure (the 57 s serial
evaluation took ~90 s wall). The sampled RSS is therefore a **lower bound** on the fork path's true
footprint under pressure — the D208 lesson, that resident numbers understate the swap footprint by
an order of magnitude — while the shared path's numbers are stable, small and independent of the
worker count. The 8-worker fork run expanded the host's swap; it is the host-endangering case the
user reported, and the harness's default measures the fork path at 2 and 4 (an isolated machine may
extend it with `AIQUANT_FORK_MEMORY_WORKERS=8`).

The target is met: the panel is resident once (21.84 MiB shared) and each shared-path worker's
private working set is its interpreter plus one day chunk (tens of MiB), not a copy of the world.

## 10. Acceptance tests

* `tests/unit/test_shared_eval_gates.py` (new; presence-conditional on the gitignored tape, outside
  `tests/unit/phase1/` because that package forbids data paths):
  * `test_the_int64_scan_covers_every_real_panel_value` (the scan passes; the report names the
    columns and the maximum magnitudes);
  * `test_recorded_candidates_re_evaluate_to_their_recorded_series` (≥3 families; canonical hash,
    net/gross decimals, serial vs chunked result hash);
  * `test_the_result_hash_is_independent_of_the_chunk_count_and_the_pool` (1/2/4/8);
  * `test_workers_one_is_the_serial_path` and `test_workers_n_reports_the_shared_mode` on the
    fixture world (no data/).
* `tests/unit/search/test_panel_sharing.py` (new; fixture world): encoding round-trip equals the
  built panel cell for cell (values, presence, reasons); chunked `score_rows` equals serial for
  score/mask/operand at 2/3/5 chunks; a `ret_1d`-reading program at a chunk boundary equals the
  serial array; the int64 refusal names the offending value; separate processes attach and read;
  and a feature-cache hit serves the stored score array while recomputing the chunked mask/operand
  to the same result hash.
* Existing tests updated **only** where they pin the mode word (`fork_pool` → the new mode for
  a campaign that supplies a panel and workers > 1); no assertion is removed or loosened.
  `tests/unit/phase1/test_p2_progress.py::test_the_shared_panel_path_names_itself_in_every_stage`
  is added to prove the 1x, cost-scenario and neighborhood-slot batches all report the path.
* `uv run pytest -q tests/unit/search tests/unit/campaigns tests/unit/phase1`, `ruff check`,
  `ruff format --check`, `mypy --strict src`.

## 11. Escalations and observations

No spec ambiguity required a guess: every number here is a measured value, a [G] citation, or an
algorithm (the chunk-splitting rule) with no tunable threshold. The int64 bound is the
representation's own limit; the worker cap 12 is the user directive recorded at D210.

Two observations are recorded but **not** changed by this package:

1. **The throughput trade-off** (§6): a batch's items run serially in the parent, so a campaign
   whose programs are dominated by the serial tail can be slower than the old cross-candidate fork
   pool, while its memory stays flat. The measured table shows both sides; the choice is the user
   directive's.
2. **A cold panel build on the complete tape is quadratic** (`WorldTables.newest_bar_before` scans
   the whole daily table per instrument per panel cell). The gates use the versioned on-disk panel
   cache (the campaign's own path, `hits=1`); a cold build did not complete in twelve minutes and
   is out of this package's scope. The cached panel is the builder's own output and the shared
   encoding is byte-for-byte the values it holds, so the gate's evidence is unaffected; a future
   performance package could index the daily bars by `(instrument, day)`.
