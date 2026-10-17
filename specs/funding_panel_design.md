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

## 10. The funding vocabulary's evaluation wall: the windowed fields computed per cell

**Status: design note written before the fix (the fourth measured wall of the chain).** Authority:
[G pp.25, 27, 32] (measure before committing; publish runtime; cache shared primitives by versioned
keys); PD41; the D162/D164 precedent (`specs/p2_design.md` §19/§20: profile, fix value-preservingly,
guard without a clock).

### 10.1 The measured finding (P1-REAL-0022, the campaign's own world, read-only)

P1-REAL-0022 -- the first campaign under the funding vocabulary -- was stopped after ~70 minutes
with round 1 incomplete: the parent had written the v2 panel at 20:28 (its cold build ran
20:04->20:28), then a 3-4 item evaluation batch ran on three workers at ~100 % CPU with 1.6 GB RSS
each and no progress line (the sink emits one line per finished batch). `sample` showed a flat
profile of small Python operations (mallocs, dict lookups, `_PyLong_FromSTwoDigits`,
`binary_op1`, occasional `_PyLong_GCD`) -- no single hotspot, i.e. a very large number of cheap
operations. The run wrote no registry rows and the id is reusable.

Reproduced here on the same world tables with a funding candidate of exactly the family the
vocabulary was widened for -- `score: rank(past_funding_sum(days=7))`, `mask: eligible`, the frozen
block keys, the campaign's own 1,371 decision days and the warm v2 panel -- under `cProfile`, one
evaluation (a 10-day walk; the score stage evaluates the **whole 1,461-row panel** regardless of
the walk length):

| the pre-fix evaluation | measured |
|---|---|
| `evaluate_trial`, one evaluation | **283.124 s** |
| -- of it `score_rows` (the score/mask/operand arrays) | **283.071 s** (99.98 %) |
| -- of it every other stage (walk, moments, packet, IC) | 0.036 s (10 walked days) |
| `evaluate` calls | 8,704,775 |
| `_cross_sectional` calls (one per asset cell) | 305,349 |
| `_rolling` calls (the windowed fields) | **8,094,077** |
| `panel.column` calls | **56,955,110** |
| `Fraction._add` calls | **54,301,726** |
| `Fraction.__new__` calls | 62,125,732 |
| `sorted` calls (one per eligible asset cell) | 58,994 |

Top call sites by **cumulative** time: `score_rows` 283.071 s; `evaluate_all` 283.071 s; `evaluate`
282.794 s; `_cross_sectional` 275.417 s; `_rolling` 232.029 s; `builtins.sum` 131.489 s;
`Fraction.forward` 124.802 s; `Fraction._add` 105.185 s; the window-cell list comprehension
(`library.py:442`) 55.732 s; `Panel.column` 46.518 s; `Fraction.__new__` 32.217 s; `sorted`
24.622 s; `field_values` 17.729 s; `isinstance` 17.253 s. By **tottime** the leaders are
`Fraction._add` 56.745 s, `Fraction.__new__` 28.086 s, `Panel.column` 17.997 s,
`field_values` 17.729 s, `_rolling` 15.709 s, `isinstance` 13.216 s, `_cross_sectional` 11.866 s.

The denominators are the tape's own, and they are small in absolute terms -- the profile is a large
number of **cheap** exact operations, not a few giant gcds. Over the panel's 170,565 present
`funding_rate` cells (1461 x 209; 126,330 `pre_listing` + 2,127 `outage` + 6,327 `terminated` are
`Missing`), the cell denominators' decimal digit lengths are min 0.30, median **7.22**, max
**8.13** (numerators: min 0, median **3.61**, max **7.53**); the direct 7-day sums (166,370 of the
304,095 windows computable over all rows) have denominator digits min 0.30, median **7.83**, max
**8.13** (numerators: min 0, median **5.12**, max **7.83**). (The example denominators quoted in
the campaign journal are illustrative; the measured tape's are these.) The eligible cross-section
is 50 instruments on the usual decision day (median 50, max 50; 60,401 eligible cells over the
1,461 panel rows; the pre-ledger rows carry 0; 209 declared tape instruments).

The two mechanical causes, both invisible to the D162/D164 fixes (which addressed the world's
per-day scans and the centred moments):

1. **The windowed fields are recomputed inside every cell.** The reference engine's `rank`
   implementation evaluates its operand once **per asset cell** of the cross-section
   (`_cross_sectional`), and an ineligible own cell still evaluates the eligible assets before its
   index, so the pre-change route makes `Σ_d Σ_j (#eligible assets before j)` operand evaluations
   per array -- **7,788,728** on this panel (E=50, N=209: about 5,250 per decision, not just E^2),
   each re-reading the w column cells and re-summing them with exact `Fraction` arithmetic. The
   route made **8,094,077** window computations and 57 million column reads where 305,349 cells
   would do. The superlinear term is the rank cross-section (58,994 sorts, one per eligible cell)
   multiplied by the per-cell window recomputation.
2. **`ret_1d` is derived from `close` on every read.** `Panel.field_values("ret_1d")` calls
   `derive_returns(close_rows())` -- the whole 1,461 x 209 panel -- on every call (measured
   **0.25 s** per derivation), because the column is deliberately never served from the stored
   copy ("the engine always derives it"). `volatility(days=w)` reads w of them per cell. The
   consequence is not a slowdown but a non-termination: one `volatility` cell costs w x 0.25 s =
   1.75 s at w=7, `evaluate_all` has 305,349 cells, and a direct `volatility(days=7)` score is
   ~6.2 days of derivation work; a direct `ret_1d` reference (305,349 reads) costs ~21 hours, and
   `rank(ret_1d)` (7.79 M reads + the operand array) ~23 days. This is the part the controller's
   report saw as the workers pinned with no progress. (`rank(volatility(...))` is a different,
   pre-existing refusal entirely: `_cross_sectional` requires a rational operand and an
   irrational `ExactRoot` raises `TypeError` -- measured, and recorded as a finding, not touched
   here.)

**The panel build itself is not the wall, but it is part of the 70 minutes.** The cold v2 build
is the pre-existing `newest_bar_before` per-(decision, asset) availability scan (the D152 record:
1,438.0 s cold), not the funding aggregation: the funding column sums 515,990 settlement rows by
day slice and the derived `ret_1d` costs one `derive_returns`; both are measured in section 10.4.
The on-disk cache makes the second campaign's build cheap (measured warm read: **2.633 s**), and
within one campaign `PanelCache.load_or_build` runs once in the parent -- every evaluation receives
that same `PanelBuild` through `CampaignRequest.panel` (the workers inherit it by fork), so no
evaluation rebuilds it.

### 10.2 What changed

* **The windowed fields are memoised per panel.** `Panel` gains a private memo keyed by
  `(field, window)` for `past_funding_sum` and `volatility`; the first request computes the whole
  panel's rows with the reference engine's exact per-cell algorithm (the same window cells, the
  same first-missing rule, the same `sum(values, Fraction(0))`, the same mean/variance/`ExactRoot`
  construction), and every later cell of every later expression in that evaluation reads the
  stored row. The memo is populated lazily, so a candidate that never reads a windowed field
  pays nothing. It lives on the panel object (the campaign's candidate-independent primitive),
  which the fork pool inherits copy-on-write; because the memo is lazy, each worker pays its own
  one-time array build (measured 1.06 s for a 7-day funding sum) rather than sharing an array the
  parent never built.
* **`ret_1d` is derived once per panel.** `Panel.field_values("ret_1d")` derives the column from
  `close` on first use -- still from `close`, never from the stored copy -- and serves that same
  tuple afterwards. The stored physical column is unchanged and remains equal by construction.
* **A rank/zscore cross-section is computed once per decision.** `evaluate_all` creates a
  per-evaluation `CrossSectionCache` and threads it through `evaluate`'s recursive calls; the
  first asset cell of a decision evaluates the operand for every eligible asset once
  (`_cross_section_values`), sorts the cross-section once, and every later asset cell of that
  decision reads its own value. A direct one-cell `evaluate(..., cache=None)` keeps the pre-change
  per-call computation. The cache lives for one `evaluate_all` call and is discarded; it stores the
  expression object alongside its values, so an `id` key can never be reused while it is live.
* **`_rolling` dispatches the two windowed fields to the memo.** The generic operators
  (`delta`, `trailing_mean`, `trailing_sd`) keep their existing recursive evaluation verbatim.

No change to the panel builder, the world, the account walk, the moments, the cache format, the
vocabulary or any record field. The per-cell values of a cross-section are the same set the
pre-change loop built in asset-index order; only the number of times the loop runs changes.

### 10.3 The equivalence argument (why no evaluated number moves)

* **The memo computes the pre-change expression, cell by cell.** For row `i` and asset `a`, the
  pre-change code collects `[column[offset][a] for offset in i-w+1..i]`, returns the **first**
  `Missing` in that order if any, else `sum(values, Fraction(0))` (and for `volatility` the same
  mean, centred squares, `squared/(w-1)`, `_rational_sqrt`/`ExactRoot`). The memo runs exactly
  that loop once per (i, a) and stores its result. Exact `Fraction` arithmetic is deterministic,
  so the stored value **is** the value every later read would have produced; no identity is
  substituted and no rounding is introduced.
* **The boundary rule is the same.** A row with `i - w + 1 < 0` is `Missing(pre_listing)` for every
  asset, exactly the pre-change early return; rows at or after the edge are computed from the
  same cells. Degenerate windows (the grammar does not forbid `days=0`) keep the pre-change
  behaviour, including the `ZeroDivisionError` a `volatility` window of 0 or 1 raises at the same
  first cell in the same decision-major/asset-minor order. (The memo computes the whole panel on
  the first read; the evaluator's own entry point evaluates every row of the panel anyway, so the
  row at which that refusal fires is unchanged on the only path a compiled program takes.)
* **The memo keys on immutable data.** `Panel.columns` is a tuple of tuples and the panel is a
  frozen dataclass; the memo fields are excluded from equality and hashing, and every panel
  instance carries its own memo. A hand-built panel is memoised from its own columns, so the
  fixture panels (C2/C3/C5) evaluate exactly as before. A declared parameter cannot affect these
  two fields (they read panel columns only), so a shared panel across a changed parameter table
  cannot serve a stale value.
* **The stored `ret_1d` column is not the source.** The derivation still runs `derive_returns` on
  `close`; the memo serves the result of that derivation. An edited/hand-built panel therefore
  cannot hide behind a stale stored column, which is the invariant the class docstring pins.
* **The cross-section cache computes the same entries, in the same order.** For a decision, the
  pre-change loop evaluated the operand for each eligible asset in panel order, dropped the
  `Missing` cells (an eligible own cell with a missing operand returned that operand), built
  `(value, asset, index)` entries in that order, sorted by `(value, asset)`, and took the position
  of the own asset. `_cross_section_values` performs exactly those steps once, for every asset,
  and each cell reads its own precomputed value: the same `ordered` list, the same positions, the
  same mean/variance arithmetic over the same entry list, the same exact-root construction, and
  the same `not_in_eligible_universe`/`division_by_zero`/own-`Missing` results. The operand is
  evaluated in the same asset order, so a panel whose `eligible` column carries a non-boolean
  raises the same `ValueError` from the same scan. The parameters are fixed for one
  `evaluate_all` call, so the per-evaluation cache cannot mix two declared tables.

### 10.4 The measured before/after

The same read-only world and warm v2 panel; the same candidate (`rank(past_funding_sum(days=7))`,
`mask: eligible`, the frozen block), 1,371 decision days, packet at `screened`:

| | before | after |
|---|---|---|
| one evaluation, no profiler | **86.124 s** | **20.401 s** (4.22x) |
| -- score stage (`score_rows`) | **67.423 s** | **2.411 s** (27.97x) |
| -- walk (`run_account`) | 9.763 s | 9.292 s |
| -- packet / moments / legs / IC / cells | 4.508 / 2.133 / 1.512 / 0.514 / 0.238 s | 4.370 / 2.034 / 1.521 / 0.513 / 0.232 s |
| one evaluation under `cProfile`, 10 walked days | 283.124 s | **7.247 s** |
| -- `score_rows` under `cProfile` | 283.071 s | 7.200 s |
| -- `evaluate` calls | 8,704,775 | **976,448** |
| -- `_rolling` calls | 8,094,077 | **365,750** |
| -- `_cross_sectional` calls / sorts | 305,349 / 58,994 | 305,349 / **1,652** |
| -- `Fraction._add` calls | 54,301,726 | 1,166,938 |
| one cold `past_funding_sum(days=7)` panel array (305,349 cells) | recomputed per cell: 7,788,728 window sums | **1.058 s**, once (warm read 2 µs) |
| one cold `volatility(days=7)` panel array | not computable (w x 0.25 s per cell) | **5.564 s**, once |
| one `derive_returns` per panel (the `ret_1d` memo) | 0.25 s **per read** | 0.25 s once (warm read ~0) |
| `volatility(days=7)` score, full evaluation | ~6.2 days (305,349 x 7 derivations, extrapolated) | **11.240 s** (score 5.781 s) |
| `rank(ret_1d)`, full evaluation | ~23 days (7.79 M + 305,349 derivations, extrapolated) | **19.647 s** (score 1.413 s) |
| funding score + `eligible AND ret_1d > 0` mask, full evaluation | ~21 h (mask derivations, extrapolated) | **18.333 s** (score 3.044 s) |
| a 4-item funding batch, serial | unbounded (the two pure-funding items are 86 s each; the two `ret_1d`-reading items are ~21 h and ~23 days) | **78.026 s** |
| the same 4-item batch on 4 fork workers | unbounded (the pool waits for every item; P1-REAL-0022 was stopped at 70 min) | **25.380 s** wall |
| cold v2 panel build (unchanged) | **1,315.4 s** (21.9 min; `newest_bar_before` ≈ 1,262 s projected) | unchanged |
| -- the funding aggregation inside it | **0.537 s** (1,460 days, 305,140 cells) | unchanged |
| warm v2 panel read | 2.633 s | 2.633 s |

The batch's four candidates: `rank(past_funding_sum(days=7))`, `rank(past_funding_sum(days=3))`,
`rank(past_funding_sum(days=7))` with `eligible AND ret_1d > 0`, and `rank(ret_1d)`; the serial and
pool runs returned the same `result_hash` and `packet_hash` for every item (the pool's per-item
wall is 19.8-25.1 s). The parent still pays the world load (~16.5 s) and the warm panel read
(~2.7 s) once per campaign; the 25.4 s is the evaluation batch the round itself waits on. The memo
arrays are small beside the inherited world: one 7-day array is **15.2 MiB** of exact values on
this panel (305,349 cells), so a worker that reads two windows carries ~30 MiB over its inherited
panel; the benchmark process peaked at 2.9 GB including the world, the decoded panel and the
evaluation's own arrays (the campaign's workers were observed at 1.6 GB each, the inherited
world/panel baseline).

The before/after bit-identity: the same `result_hash` (`sha256:95ecc9c8...`) and `packet_hash`
(`sha256:a26e4860...`), every one of the 1,371 net/gross/no-cost series values, all five equity
paths, the 1,371 day-record texts (one digest), the summary, the packet quantities and the IC
series (one digest) compared field by field before and after: **13 of 13 compared fields
identical** (the D162/D164 comparison). The funding-friction, C2 reference-library and C3/C5/C6
fixture suites re-verify their hand-derived values in the full check.

### 10.5 Scope

In scope: `src/aiquant/search/dsl/library.py` (the `Panel` memos, the two windowed-field dispatch
branches and the per-evaluation cross-section cache with its `evaluate`/`evaluate_all` threading)
and the new guard test. Out of scope: the panel builder and its availability scan, the world, the
account walk, the moments/packet, the panel-cache format, the vocabulary, the progress sink and
every certified path. The cold build's 22 minutes is the pre-existing scan the D152 cache was
designed around; it is measured here, not changed. The `rank(ExactRoot)` refusal (`volatility`'s
irrational value under a cross-sectional rank) is a pre-existing typing question recorded for the
controller, not a performance fix.

### 10.6 Named tests

`tests/unit/search/test_c3_funding_cost.py` (the timing-independent guard, the D162/D164 style):
`::test_the_windowed_field_is_computed_once_per_panel` (a count of large-denominator `Fraction`
additions: a repeated evaluation of the same `rank(past_funding_sum(...))` node adds **zero** --
466 at the first read, 0 and 0 after -- while the per-cell control adds its full pass again,
9,320 each time), `::test_the_rank_cost_is_linear_in_the_cross_section_on_the_fixed_route` (the
count grows 466 -> 928 (~2x) when the eligible cross-section doubles, against 9,320 -> 37,120
(~4x) for the per-cell control; the fixed route's count is more than four times smaller),
`::test_the_ret_1d_column_is_derived_once_per_panel` (one derivation per panel across repeated
evaluations, against the pre-change `decisions x E x E` = 512/2,048 reads for a doubled
cross-section; the memoised values equal the hand-derived returns' own ranks) and
`::test_the_windowed_memos_are_exact_with_holes_and_ineligible_assets` (first-`Missing` reasons,
ineligible assets, and the `volatility` `ExactRoot` branch). Value equality on the real full path
is pinned by the existing `test_funding_panel.py` cases plus the pre/post comparison recorded in
10.4.
