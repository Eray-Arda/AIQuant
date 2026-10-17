# The funding panel: exposing the funding data to the search's decision panel

Status: design note written before the implementation (the `fullstack-guardian` design-doc workflow;
the frontend perspective is N/A). Authority: [G pp.7, 27, 28, 29, 32]; the frozen plan is
`docs/plan_phase0a.md`; the work package is the controller's "funding panel" brief (2026-10-17).
This note records the evidence, the exact semantics, the identity analysis, the fixture/oracle
proof, the real-tape coverage measurement and the acceptance-test map.

**Scope.** In scope: `src/aiquant/search/eval/features.py` (the panel build and the vocabulary),
`src/aiquant/search/eval/world.py` (the instrument-day funding reader and its reasons),
`src/aiquant/search/eval/panelcache.py` (the version and the column set),
`src/aiquant/search/eval/scores.py` (the windowed-field dependency refusal),
`src/aiquant/campaigns/pipeline.py` (`READABLE_FIELDS`), comments in
`src/aiquant/search/proposer/prompt.py`, the tests, and this note. Out of scope: the DSL
grammar/compiler and the reference engine (unchanged — they already declared and implemented the
fields), the account walk's funding cash flows (unchanged; the panel is a signal, not the ledger),
the PB5 baselines and the frozen benchmark (unchanged), the certification re-issue (escalated to
the controller, section 9), and any data repair (the real-tape measurement is read-only).

## 1. The evidence and the gap

* The controller's frozen baselines over the discovery region (2020-04-01..2023-12-31) and the
  validation region (2024-01-01..2025-03-31), measured from `reports/pb5/baselines.json` with exact
  rationals and compounding: **carry +152.63% / +22.26%**, cross-sectional momentum +18.74% /
  +34.36%, trend +2.45% / -6.95%, venue benchmark +478.52% / -39.53%. Profitable algorithms exist,
  and the carry (funding) family is by far the strongest.
* D171 measured the real search's **null**, and its binding structural gap is the decision panel:
  `src/aiquant/search/eval/features.py` `PANEL_FIELDS` and
  `src/aiquant/campaigns/pipeline.py` `READABLE_FIELDS` carried only `close`, `eligible`,
  `quote_volume`.
* The grammar already declares `funding_rate` and the windowed fields `past_funding_sum` and
  `volatility` ([G p.27]: "Begin with fields for lagged returns, volatility, volume, past realized
  funding and eligibility"; the guide's own example is
  `mask: eligible AND past_funding_sum(days=7) < cap`). `library.py` implements
  `past_funding_sum(days=w)` by summing `panel.column("funding_rate", …)` — a column the panel
  never built — and `volatility(days=w)` from `panel.column("ret_1d", …)`. The pipeline's
  feasibility screen refused every compiled program whose `dependency_graph.field_ids` named any
  of those fields (`reliance_on_an_unavailable_input`, [G p.29]); the critic and the prompt could
  not turn the family into a variant.
* The world already carries the data: `funding.csv` in every campaign world root (P1-REAL-0009's
  world: 515,990 rows, 209 instruments, 2020-01-01..2023-12-31), built from the funding archives
  with the PD19 settlement semantics and the D98 settlement marks.

The change makes the family **expressible** by carrying the two columns the engine already reads and
publishing the readable vocabulary truthfully. It also **measures the identity consequences**: the
feature cache keys and the panel's own builder identity are analysed below, and the certified
fixture records are found to move because the fixture's own funding candidates now evaluate — an
escalated certification event, not forced (sections 5 and 9).

### 1.1 Requirements (EARS)

* While a decision panel is built, when an instrument's completed prior UTC day carries funding
  settlements, the system shall publish their exact rational sum as `funding_rate` for that
  decision day.
* While a completed day carries no settlement row for an instrument, when the panel builds that
  cell, the system shall publish `Missing` with a `[G p.7]` reason derived from the world's own
  bar/funding spans — never a zero and never an inferred settlement.
* While the panel is loaded through a region-scoped context, when any funding day is read, the
  system shall gate the day through `require_in_region(store=normalized_bars, day_iso=…)` before
  returning a value, and shall fail closed outside the declared region.
* While a compiled program reads `funding_rate`, `ret_1d`, `past_funding_sum` or `volatility`,
  when the evaluator's panel does not declare the underlying column, the system shall refuse with
  `EvaluationInputError` naming the available fields rather than invent a column.
* While a panel from an earlier builder revision is stored on disk, when it is addressed, the
  system shall derive a different key (the version participates) and rebuild — never serve it.
* While the request's readable vocabulary is published, when the proposer renders it, the system
  shall publish exactly `PANEL_FIELDS` (the physical columns plus the windowed fields they make
  evaluable) under the unchanged `p1-proposal-request-v2` schema.

## 2. Data contracts

### 2.1 `funding_rate`: one completed day's realized settlements

For an instrument `i` and a decision day `d` (decision instant `dT00:00:00.000Z`), the panel cell at
row `d` is

```
funding_rate[i, d] = Σ { row.rate : funding rows with instrument_id = i and
                         row.calc_time ∈ [d-1 00:00:00.000Z, d 00:00:00.000Z) }
```

i.e. the exact rational sum of the realized settlement rates **of the calendar day before the
decision day**. This is the "one completed day strictly before the decision" of PD19 and of
`library._rolling`'s docstring ("`past_funding_sum(days=w)` sums the `funding_rate` settlements of
the `w` completed days strictly before the decision (PD19)"). The window operator reads panel rows
`decision_index - w + 1 .. decision_index`; with contiguous daily rows those are the funding days
`d-w .. d-1` — exactly `w` completed days, every settlement strictly before `dT00:00`. A settlement
at exactly `dT00:00` belongs to day `d`, is **not** strictly before the decision instant, and is
therefore excluded (PD19/D86).

Why the sum of the day's rows, not one settlement: a funding payment is `-q·M·f` per settlement; a
position held through a day pays every settlement that day. The unweighted sum of the realized
rates is therefore the day's carry multiple (an 8-hour contract contributes three rates; a 4-hour
contract six; a partial listing/delisting day only the settlements the venue published). This is
also what makes `past_funding_sum(days=w)` the total realized funding rate over the window, which
is the quantity `[G p.27]`'s funding-cap mask compares. The grammar's `funding_rate` field row
describes the atomic event ("the realized funding rate of one settlement"); the **panel column** is
its declared per-day aggregate, the same quantity `past_funding_sum(days=1)` returns. The design
note pins that distinction so `score: funding_rate` is not misread as a single settlement.

The funding table's own schema (the five release tables' contract) is
`instrument_id, calc_time, funding_interval_hours, rate, settlement_mark,
settlement_mark_alternative_d86`; the loader parses `rate` exactly (`Fraction`), groups rows by the
UTC date of `calc_time`, and never constructs a float. The synthetic worlds emit three settlements
per day at 00:00/08:00/16:00 UTC with `funding_interval_hours = 8` (the c3/c5 convention); the real
table additionally carries 4-hour and 2-hour instruments and interval changes.

### 2.2 Gaps: every missing cell carries a reason, never a zero

`WorldTables.funding_day_cells(day_iso)` returns one `Fraction | Missing` per declared instrument
for one completed UTC day. When no settlement row exists for `(i, day)`:

| condition (the world's own tables) | reason |
|---|---|
| the day is earlier than the instrument's first derived daily bar (no bars at all: earlier than its first funding day) | `pre_listing` |
| the day is later than the instrument's last derived daily bar (no bars at all: later than its last funding day) | `terminated` |
| otherwise (inside the instrument's observed life, no realized settlement) | `outage` |

The panel row whose **prior calendar day lies before the world's first day** (row 0 of a full-grid
panel) is `pre_listing` for every instrument without a funding read: a slot before the panel's
first row is `pre_listing` (`world.py`'s own convention, the same reason `derive_returns` gives row
0). The day is always region-gated (`Store.NORMALIZED_BARS`) before a row is returned; a day
outside the context's declared region fails closed rather than reading anything.

`late_publication` is **not** used here: it is the reason `WorldTables.funding_row` gives when a
*declared* settlement is absent from the realized stream, and the panel has no declared settlement
schedule to compare against. `no_trade` is a bar-observation reason (a stale zero-volume day that
still carries a price); funding still settles on such a day, so a missing settlement row is a feed
hole (`outage`), not `no_trade`. `schema_error` remains the loader's refusal (a malformed row
aborts the load; it never becomes a `Missing`). Nothing is zero-filled: only a **present** row with
`rate = 0` contributes an exact zero (the W-FN funding null's declared construction).

### 2.3 `ret_1d`: the exact 1-day close return

`ret_1d` is the DSL's declared lagged return ([G p.27]; `FieldSpec.ret_1d`):
`close(d)/close(d-1) - 1`, both bars strictly before the decision instant. The panel builder
computes it with the reference engine's own `derive_returns` over the panel's `close` rows:
`close_row[t]/close_row[t-1] - 1` as an exact `Fraction`. Consequences, pinned:

* row 0 is `Missing(pre_listing)` for every instrument (no prior panel row);
* a missing current or prior close propagates that cell's own reason (`pre_listing`, `outage`, an
  unusable bar's own code, …) — a missing operand is never zero (PD44). A stale (`no_trade`) bar is
  *usable* and carries its close, so it contributes a real return;
* the stored column is byte-for-byte the value `Panel.field_values("ret_1d")` derives, because
  `Panel.ret_1d` remains **always derived from `close`** (an edited input column can never hide
  behind a stale derived one). The physical column exists so the panel is self-describing (the
  published vocabulary, the cache payload and `PANEL_COLUMNS`), not to change the engine's source
  of truth.

Because the panel's `close` row `t` is the newest bar strictly before decision `t` (the close of
day `t-1`), `ret_1d[t]` is the return of day `t-1`, and `volatility(days=w)` over rows
`t-w+1..t` is the sample standard deviation of the `w` completed daily returns strictly before the
decision — exactly `FieldSpec("volatility")`'s declared definition.

### 2.4 The vocabularies

The distinction the change made explicit:

* `PANEL_COLUMNS` — the physical columns the builder produces:
  `("close", "eligible", "quote_volume", "funding_rate", "ret_1d")`.
* `PANEL_FIELDS` — the **readable vocabulary** published in the request's
  `available_inputs.readable_fields`: `PANEL_COLUMNS` plus the two windowed fields the engine
  evaluates from those columns, `("past_funding_sum", "volatility")`. A `source` reads a windowed
  field as `name(days=w)`; the compiler's dependency graph names it as a field id, so the
  pipeline's pre-evaluation screen must accept it — otherwise the family stays refused even though
  the panel can compute it. `dollar_volume` (an alias of `quote_volume` in the grammar) is the one
  declared field the panel does not carry and stays outside the vocabulary.

`READABLE_FIELDS` (the pipeline) is `frozenset(PANEL_FIELDS)` — one source of truth, and the
existing three-way pin (prompt limits == panel == pipeline screen) continues to hold. The request
schema stays `p1-proposal-request-v2`; no request key is added, removed or renamed. The fixed
prompt text is **not** changed: its v8 sentence ("a start-list family whose mechanism requires an
input outside that set cannot be turned into a variant here") is now truthfully satisfiable for
the funding family, because `past_funding_sum`/`funding_rate` are inside the set. A new test
proves that truth (the family's canonical expression compiles, clears the availability screen and
evaluates); the policy version therefore stays `llm-p1-proposer-v10`.

## 3. Invariants

1. **Missing is never zero**; every missing cell carries a `[G p.7]` reason (section 2.2/2.3).
   Only a present settlement row with rate 0 is an exact zero.
2. **Strictly before the decision**: no settlement at or after the decision instant enters the
   cell; no return uses a bar whose `close_time` is not strictly before its decision.
3. **Exactness**: every cell is `Fraction`, `bool` or `Missing`; no float is constructed from a
   rate, a price or a return.
4. **Region discipline** (PD51): every funding day read is gated through
   `require_in_region(store=Store.NORMALIZED_BARS, day_iso=…)`; an out-of-region day fails closed.
5. **Determinism**: the panel is a pure function of the world's rows and its day grid; no clock, no
   randomness, no iteration-order dependence (instrument sets are sorted, columns are tuples).
6. **The derived column is the engine's own**: `ret_1d` is computed by `derive_returns` (the same
   function the reference engine uses), and `Panel.field_values("ret_1d")` keeps deriving from
   `close` — the stored column is equal by construction, never a second implementation.

### 3.1 Security and data-access checklist (the fullstack-guardian checklist, backend mapping)

The change is backend-only (no frontend, no endpoints, no secrets). Its security-relevant surface
is data access and input validation, and it maps as follows:

| checklist item | this change |
|---|---|
| authentication / authorization | the evaluator's `AccessContext` role/region capability model (PD51); the panel holds the context and every funding read is region-gated — a read outside the declared region raises before a row is returned |
| input validation | the world tables are validated at load (duplicate settlements, non-positive intervals, exact rational rates); a malformed row refuses the world rather than becoming a missing value |
| output filtering | the published vocabulary is the closed, authored set; `dollar_volume` and every non-panel field stays outside it; the panel never publishes a value it did not read |
| sensitive data | no credentials, no network surface, no filesystem write in the evaluator; the measurement read `data/**` only and wrote nothing |
| audit/logging | every missing cell carries a reason code; the panel cache publishes its provenance; the design note records the measured coverage and the holes |
| rate limiting / DoS | the panel build reads each funding day once from a pre-grouped day slice (O(rows of the day)); no new unbounded scan is introduced |

## 4. Failure modes

| failure | behaviour |
|---|---|
| a funding row is malformed (bad rate, unknown reason, duplicate `(instrument, calc_time)`) | `load_world_tables` refuses the world (`EvaluationInputError`); the load never guesses |
| an instrument-day has no settlement rows | `Missing(pre_listing/outage/terminated)` per section 2.2; the window operator propagates it ([G p.7], R3) |
| the prior calendar day of a panel row lies outside the region | never read: row 0 of a full-grid panel is `pre_listing`; any other out-of-region day fails closed |
| an old on-disk panel (v1, no new columns) is addressed | the version bump changes the key: a cold rebuild, never a stale hit |
| a stored panel is missing a column or its payload digest differs | a miss that rebuilds and records the reason (`panelcache`) |
| an evaluation asks for a field the panel does not declare | `EvaluationInputError` naming the available fields (the existing refusal) |

## 5. Identity analysis (what moves and what must not)

* **Feature-cache keys do not change** for any existing node: `score_key_request` derives its key
  from the program hash, the release-table bytes (including `funding.csv`), the membership bytes,
  the split, the frozen spec block, the canonical node, its required history, its universe and the
  compiler version. No existing program's node text or world bytes change. A node that reads the
  new fields could not previously be evaluated (the reference engine raised on the absent column),
  so no stale cached array exists to be served under an unchanged key. The C3 fixture's pinned key
  components and string (`test_c3_05_cache_key_components_and_string`) still re-derive exactly.
* **The panel build's identity moves by design**: the builder's conventions changed, so
  `PANEL_CACHE_VERSION` moves `p2panel:v1` -> `p2panel:v2` (its own documented rule: "bump it
  whenever the builder's conventions change"). `panel_key` = sha256(version + the world's own
  digest) therefore changes for every world: one cold rebuild per world; the old files are never
  served. The panel cache's provenance block (`version`, `keys`, `hits`, `misses`, `reasons`)
  records this; it is written by the Phase-1 campaign path only.
* **The panel identity is not recorded in the certified records**: the C6 fixture campaign's
  record (`41beacce…`) and the certification phase records (`ebdfb193…`) are produced by the
  frozen campaigns runner, which records neither the panel columns nor the panel-cache
  version/key. Their *candidates*, however, do read the new fields (the next bullet): the records
  move because the scripted funding family now evaluates, not because a panel digest moved. The
  Phase-1 record's `scope.readable_fields` is `sorted(READABLE_FIELDS)` and therefore legitimately
  gains the new names for **future** campaigns; it is a report of the run, not a certified pin,
  and this change regenerates no historical report.
* The panel cache payload's `payload_sha256` changes for rebuilt panels (two new columns) — it is
  recomputed on read and stored, never pinned.
* **The certified fixture records DO move — escalated (not forced).** The brief's premise that the
  certified fixture campaigns' candidates "read none of the new fields" is measurably false: the
  C6 scripted proposer's `past_funding_interaction` variants are
  `rank(past_funding_sum(days={window}d))`, so widening the vocabulary turns three previously
  availability-refused candidates into evaluations. Measured on the certified fixture campaign
  (the exact `_campaign` of `test_c6_rounds.py` with its `ScriptedCritic`, `world_root` removed):
  the record digest
  `41beacce85088ac73bdb46c4d7e55a52e1de70053da30f3efd243d1bebb3d6a6` becomes
  `82872d581adea84e44cf34685028155fd90be3a272811b90fa04c93eeee5d57b`; evaluations attempted /
  completed 9 -> 12, unique evaluations 14 -> 19, feasibility rejections 6 -> 4, cost-reaching
  6 -> 8, frozen families 2 -> 3. The phase-record pin
  `ebdfb193871cdcda2bd1a35f514cb2bd2727e591cd5ae6f3c42a11a96ace9196` becomes
  `183979ba5414680c7d95e6dad8bc418eed86cd25a9584bca369d510459e313c1`. This is a
  **certification event for the controller**: the pins are left untouched in
  `tests/unit/campaigns/test_c6_rounds.py` (never updated, skipped or deleted here), and the
  fixture-campaign behaviour tests that encode the old arithmetic (`test_c6_rounds.py`,
  `test_p2_campaign.py`, `test_p2_per_round_registry.py`, `test_p2_reuse.py`,
  `test_p2_rounds.py`) fail on the measured new arithmetic until the controller re-issues the
  certification. The panel build's own identity is *not* recorded in those records; the movement is
  the family becoming evaluable in the fixture's own scripted draw — precisely the effect this
  change was commissioned for.

## 6. Fixture/oracle proof and the real-tape measurement

* The C3 fixture (`tests/fixtures/hand/c3/funding.csv`) carries AAAUSDT/BBBUSDT/CCCUSDT/DDDUSDT/
  EEEUSDT settlements for 2026-03-05..03-09 at 00/08/16 UTC. Hand-derivable cell values: for
  AAAUSDT at decision 2026-03-06 the prior day 2026-03-05's rates `0, 1/10000, 1/10000` sum to
  `1/5000`; DDDUSDT's `0, -1/5000, 1/10000` sum to `-1/10000`. The full-path test compiles
  `score: rank(past_funding_sum(days=2))` and evaluates it on the fixture world, cross-checking
  those exact values and the mask/section behaviour.
* The W-FR economic-friction world (`src/aiquant/nulls/worlds/friction.py`: nine days, a constant
  `f = 1/10000` at all three settlements of every day from tape day 1) is the full-path fixture for
  the required `days=7` window: at decision day 8 the window's seven cells are tape days 1..7,
  each `3·f = 3/10000`, so `past_funding_sum(days=7) = 21/10000 = 0.0021` exactly. The panel's
  first row (tape day 0) and the decision-day-1 window are `pre_listing` — the synthetic funding
  table starts at tape day 1 — and are asserted to be `Missing`, never zero.
* The C5 null/planted/cross-sectional/broken-link worlds are rendered through
  `nulls.worlds.common.tables_of`, which emits a `funding.csv` for every world (the funding null W-FN
  uses rate 0; the friction world 1 bp), and are loaded through the same `load_world_tables` /
  `build_decision_panel` path, so their panels construct the columns too. Their oracles
  (c3 1361, c4 535, c5 802, c6 865 checks in this environment) stay green; `make check` is the gate.
* **The real-tape measurement** (read-only, P1-REAL-0009's world root
  `data/reports/phase1/P1-REAL-0009/world`): computed with the implemented builder and recorded in
  section 8, so the controller can judge whether the family is evaluable on the real tape.

## 7. Acceptance-test map (the controller's brief)

1. Panel build (`features.py` and the campaign site via `PanelCache`) gains the two columns with
   the semantics above -> section 2; tests in `tests/unit/search/test_funding_panel.py`.
2. Vocabularies gain the names; `available_inputs.readable_fields` publishes them; schema stays
   `p1-proposal-request-v2`; the v8 sentence is truthful ->
   `test_the_request_publishes_the_funding_vocabulary` (new), the updated
   `test_p1_expressibility.py::test_the_sentence_is_factual_about_the_machinery`, and the updated
   `test_p1_request_vocabularies.py` (the negative control moves from `past_funding_sum` to
   `dollar_volume`, and the published set is asserted equal to PANEL_FIELDS).
3. Identity: feature-cache keys unchanged for existing nodes; panel-cache version bumped and its
   round trip pinned (`test_the_panel_cache_version_is_v2_and_round_trips_the_new_columns`). The
   certified pins **do not re-verify**: they are the escalation (section 5), left failing
   deliberately.
4. The null/planted worlds construct the columns
   (`test_the_null_and_planted_worlds_panels_carry_the_columns`), the funding-friction world's
   full path is exact (`test_the_seven_day_funding_window_is_exact_on_the_friction_world`), and the
   oracles/`make check` results are recorded in the final report.
5. Full-path funding and volatility programs with hand-checked values
   (`test_the_past_funding_sum_program_runs_the_full_path_with_hand_checked_values`,
   `test_the_volatility_program_runs_the_full_path_with_an_exact_hand_checked_value`).
6. The real-tape coverage measurement -> section 8 (produced by a read-only probe).
7. This design note (`specs/funding_panel_design.md`; pointed to from `specs/p2_design.md` §23).
8. Tests: columns (incl. holes as Missing-with-reason:
   `test_the_funding_reasons_are_derived_from_the_worlds_own_tables`,
   `test_a_missing_close_propagates_its_own_reason_into_ret_1d`), full path, vocabulary
   publication, the certified pins (re-measured, escalated) and the certified campaign record's
   byte-identity (measured, not preserved — the escalation).

## 8. The real-tape measurement (P1-REAL-0009, read-only)

Measured by the implemented `WorldTables.funding_day_cells` (the panel column's own builder) over
the campaign's world root (`data/reports/phase1/P1-REAL-0009/world`, the discovery region
2020-01-01..2023-12-31, 1,461 world days, 209 instruments, 1,371 campaign decision days
2020-03-31..2023-12-31, consecutive) and by exact re-derivation from the funding table's own rows.
Nothing was written; the world was loaded read-only under its declared discovery context.

**The day cells (the `funding_rate` column at the campaign's decisions).** 286,539
decision/instrument cells (1,371 x 209): **169,067 present (59.00%)**, 109,028 `pre_listing`,
2,117 `outage`, 6,327 `terminated`. The coverage restricted to the cells whose funding day lies
inside the instrument's own daily-bar life is **168,908 / 171,025 = 98.76%** — the signal is there
where the instrument was trading. (The difference, 159 cells, is the small set of instruments whose
funding tape begins before their bar tape.) Over the whole world, **170,587 of 172,714 daily
instrument-days carry at least one settlement (98.77%)**. 1,369 of the 1,371 prior funding days
carry at least one instrument settlement; the two absent days are the global feed gaps
**2022-10-02** and **2023-02-24**.

**The holes and their reasons.** The 2,117 `outage` cells are not noise: they are 690 distinct
days, dominated by systematic funding-feed gaps —

| hole | instrument-days |
|---|---|
| 2023-02-24 (global) | 165 |
| 2022-10-02 (global) | 146 |
| 2021-07-24, 2021-07-25, 2021-07-26, 2021-07-27 (74 each) | 296 |
| 2021-07-01 | 73 |
| 2022-07-31 | 44 |
| leading gaps: TLMUSDT 2021-07-16..2023-02-28 | 593 |
| leading gaps: ICPUSDT 2021-05-11..2022-08-31 | 480 |
| leading gaps: BNXUSDT 2022-04-01..2023-01-31 | 307 |

The leading gaps mean the funding feed does not cover the first ~1-1.5 years of three instruments'
daily tapes: the cells are `outage` (an in-life coverage hole), never a zero, and a
`past_funding_sum` window touching them is `Missing(outage)`. The other 109,028 + 6,327 missing
cells are `pre_listing` / `terminated` — the instruments were not listed yet or had ended, derived
from their own daily tapes. The 2,117 are the only cells the controller may want to treat as a
data-quality question.

The world's own accounting record splits the outage cells into two measured causes:

* **2,503 settlement events across 840 instrument-days were read from the funding archives and then
  skipped because their mark hour was missing** (`accounting.json` `holes_without_mark`; the
  builder records every skipped row). 837 of those 840 instrument-days carry **no** settlement row
  at all, so their panel cell is `outage`; only 3 carry a partial row (their cell is the sum of the
  rows that survive — a residual partial-day understatement, visible in the 240 partial days
  below). The clusters 2023-02-24 (164 events), 2022-10-02 (144), 2021-07-01 / 2021-07-24..27 (72
  each), 2022-07-31 (41) and BNTUSDT (352) are this class: a mark-tape gap, not a funding-rate gap.
* **The TLMUSDT / ICPUSDT / BNXUSDT leading gaps have no skipped settlement events at all**
  (0 / 6 / 3 skipped) — those months are absent from the funding table's archive coverage. They
  are a feed-coverage gap in the *signal* source, distinct from the PB5 settlement backfill.

**Settlements per present instrument-day** (the table's own counts): 169,270 days carry 3
settlements (8-hour contracts), 1,239 carry 6 (4-hour), 16 carry 12 (2-hour), and 240 carry a count
outside {3, 6, 12} (71 with 1, 129 with 2, 10 with 4, 21 with 5, 7 with two, 8 with two, 9 with two,
10 with one, 11 with two) — listing/delisting partial days and interval-change days. The column
sums exactly the settlements the venue published that day; a partial day is a real, published
partial day, not an inferred zero.

**`past_funding_sum(days=7)` over the campaign's decisions.** 165,016 of the 286,539
decision/instrument windows are computable (57.59%); the rest are `Missing` with the first absent
slot's reason (`pre_listing` 110,103, `outage` 5,093, `terminated` 6,327). Exact-rational
distribution (rendered at 12 significant digits; the underlying values are `Fraction`s):

| quantile | 7-day funding sum (rate over notional) |
|---|---|
| min | -0.47502151 |
| p01 | -0.02184599 |
| p05 | -0.00586202 |
| p25 | 0.00040833 |
| median | 0.00181619 |
| p75 | 0.00228814 |
| p95 | 0.01260571 |
| p99 | 0.03358214 |
| max | 0.0820701 |
| mean | 0.00181438 |

35,346 windows are negative (21.42%), 85 are exactly zero (0.05%), 129,585 are positive (78.53%).
The family is therefore **evaluable on the real tape**: a trailing 7-day funding signal exists for
more than half of all decision/instrument windows (and for ~98.8% of in-life cells), varies in sign,
and its median weekly carry is positive. The measurement is read-only and regenerable from the
world root; no number here is a threshold, and none enters any evaluation.

## 9. Escalations

1. **The certification event (blocking the pins).** The C6 certified fixture campaign's and the
   certification phase's records move because the fixture's own funding candidates now evaluate
   (section 5). The pins are intentionally not edited; the controller must re-issue them. The
   measured new digest and the count deltas are recorded above and in `specs/p2_design.md` §23.
   Consequence to decide: the committed Gate C record (`reports/gate_c/gate_c.json`, D149) is
   assembled from the certification phase's campaign evidence — if it is regenerated, its
   certification counts/bounds are re-derived from campaigns whose funding family now evaluates,
   so the controller should treat the Gate C record as superseded for any future re-issue. The
   committed copy is untouched here, and no test regenerates it.
2. **The funding feed's instrument coverage (a data finding, not a code decision).** Three
   instruments (TLMUSDT, ICPUSDT, BNXUSDT) trade for months before their funding tape begins
   (section 8), and there are systemic one-to-four-day feed gaps (2021-07-01, 2021-07-24..27,
   2022-07-31, 2022-10-02, 2023-02-24). The panel represents them honestly as `outage`; whether
   the PB5 backfill should also repair the *signal* feed's early months is the controller's call
   (it would move the world digest and is a separate identity event).

The two semantics questions (the per-day sum and the reason classification of an in-life hole as
`outage`) are stated and pinned above; the brief directs the per-day aggregate and the
"never zero-filled" rule, and the classification is derived only from the world's own tables.

**Resolution (2026-10-17).** Escalation 1 was executed as a recertification, never as a pin edit:
`specs/recertification_v5.md` records the two runs, the re-issued Gate C record, the old -> new pin
mapping and the ledger (`reports/gate_c/recertification.json`; the D149 package preserved under
`reports/gate_c/previous_v1/`). The new record's status is
`proceed_to_phase_1_at_certified_budget`; the certified realized budget moved 9 -> 12 unique
evaluations per campaign, and D174 records the event.
