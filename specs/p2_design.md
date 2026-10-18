# P2 — the bounded discovery campaign on the REAL panel (design)

Status: **P2 build, dated 2026-10-16** (revised the same day for **D148**, the C6-R8 ratification).
Authority: `docs/plan_phase1.md` (FROZEN, D147) row P2 and §5.3-§5.4; **D148** (the outstanding 0C
ratifications: C6-R8 binding on Phase 1 — the frozen PB5 benchmark artefact is the declared venue
baseline); PD56 (revised at the freeze; D146 ruling (1)); PD52 (the neighborhood, identically
constructed); PD53/PD54/PD55 (the proposer/critic roles and the feedback discipline); PD51 (region
discipline); PD36/[G p.26] (the registry counts); [G p.28-29, 32, 35-36].

[G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`; `[G p.N]` is the printed
page number (= PDF page index + 1, as every other spec in this repo uses it). This document adds no
threshold: every number it needs is read from the frozen `specs/search_spec.yaml` (FROZEN_v4,
canonical `00dde96a…`), the Gate C record (`reports/gate_c/`, D146) or the locked partition. Where a
number is *not* in a frozen artefact, it appears in §12 **Escalations** and nowhere else.

Companion: `docs/phase1_llm_proposer.md` (P1's roles and the manual smoke procedure), `specs/c6_design.md`
(the campaign machinery this package drives, unchanged), `specs/c5_fit_design.md` (the real-panel
readers this package reuses).

## 0. The one thing to know first

**P2 adds a site, not a pipeline.** The frozen decision function (C6's `run_campaign` →
`execute_campaign`), the C3 evaluator, the C4 statistics, the registry and the region seal are
untouched. This package supplies what C6 deliberately left outside: a *real-data* `WorldTables` +
`WorldManifest` + `AccessContext` (the "site"), the Phase-1 LLM proposer/critic wired to it, and the
command that runs the ONE bounded campaign.

**And one boundary was blocked by the frozen code (§12 E-P2-1) — ruled and closed (§13.1).**
`aiquant.campaigns.runner.run_campaign` binds a campaign to the worlds declared in
`aiquant.nulls.manifest._INDEX` (`require_campaign_design`): the real-panel world has no declared
index row in the build of this package, so a real P2 campaign **refused**
(`WORLD_NOT_DECLARED`) until the row was declared by its owner. The controller's ruling declared it
(§13.1: `W-RD` / `real_panel` / `real_discovery`), and the acceptance of that ruling is that the
real row is runnable while the scenario refusals and the [G p.25] bound's exclusion are unchanged.
The rest of this document describes the package as built; where a ruling supersedes it, the ruling's
section (§13) is named in place.

## 1. Scope

In scope:

* `src/aiquant/phase1/site.py` — the real site: the five M2 tables from the frozen 0B releases, the
  discovery-region context, the per-instrument accounting, the manifest builder;
* `src/aiquant/phase1/benchmark.py` — the **D148** declared venue baseline: the frozen PB5
  `venue_benchmark` artefact read, verified and aligned against the campaign's decision grid (§5.1);
* `src/aiquant/phase1/campaign.py` — the campaign entry: settings from the frozen spec, the [G p.28]
  request, the LLM proposer/critic, the C1 registry budget, the campaign receipt, the accounting
  check (runner counts == registry counts, PD36);
* `src/aiquant/phase1/cli.py` + `make p2` — the operator entry: plan, fixture-scale dry run, and the
  one real campaign, behind the live-call gate and a printed cost bound.
* `tests/unit/phase1/**` — the acceptance tests of §11.

Out of scope (owned elsewhere, do not duplicate): the C5 worlds and the null campaigns (C5/C6), the
matched-budget null check (D146: it runs **after** P2, on its own record), the shortlist freeze (P3),
the holdout (P4), the LLM provider layer and the prompt contract (P1, `aiquant.search.proposer`), the
Makefile's other targets. **No real campaign is run by this package** ([G p.32]: the moment real
discovery performance is first viewed is the controller's; a test never reads `data/`).

## 2. The [G] pages this work package discharges (read before coding)

| [G] page | What it fixes here |
|---|---|
| p.28 | The bounded agent cycle: 20 hypothesis proposals, ≤ 5 declared variants each, a hard total ceiling of unique evaluations, the hypothesis card, **stopping rules** ("stop at its fixed budget or on an infrastructure/data defect"), the shortlist cap (P3's, not P2's). |
| p.29 | Neighborhoods chosen **before** evaluating; the screen (median retains ≥ half the selected variants' positive net mean). PD52 supplies the construction; the certification's is reused identically (PD57). |
| p.21, 26 | The partition, the region-named access paths, the one-time receipt, the three roles: the proposer sees discovery-only summaries, never validation/holdout metrics. |
| p.25 | "Match candidate budgets, adaptive feedback and number of hypothesis families"; "Record model randomness, data-generator parameters and prompts as part of each campaign"; "Publish runtime and cost alongside error/power estimates". |
| p.26 | The registry is the research memory: attempt/trial ids above the hypothesis and a campaign above the search; the six record groups; append-only transitions; counts reported separately; the reproducibility receipt. |
| p.31-32 | Compute planning ("about 5.26 million instrument-bars at 100 instruments and six years of hourly data"), "measure on a slice", and the rule that Phase 1's budget may only grow once throughput, storage and matched-budget null controls are demonstrated (the D146 obligation, not P2's). |
| p.36 | The enduring rule: every reported return connects to a known data version, a permitted decision, an actual simulated holding and a recorded selection history. |

## 3. Module layout (exact names fixed here)

```
src/aiquant/phase1/__init__.py      the package's public surface (site, benchmark, campaign)
src/aiquant/phase1/site.py          the real panel -> M2 tables, the context, the manifest builder
src/aiquant/phase1/benchmark.py     the D148 declared venue baseline (the frozen PB5 artefact)
src/aiquant/phase1/campaign.py      the P2 campaign entry (runner + LLM roles + registry accounting)
src/aiquant/phase1/cli.py           `python -m aiquant.phase1.cli` / `make p2`
tests/unit/phase1/                  one test module per acceptance row of §11, plus `p2_support.py`
                                    (a uniquely named helper: a bare ``support`` would collide with
                                    the campaigns suite's own helper in the shared ``sys.path``)
```

No module of `src/aiquant/campaigns/**`, `src/aiquant/nulls/**` (imports only), `src/aiquant/search/eval/**`
or the fixtures under `tests/fixtures/hand/**` is edited by this package.

## 4. Data contracts

### 4.1 The five M2 tables and their real sources

The C3 evaluator reads exactly five release tables (`aiquant.search.eval.world.RELEASE_FILES`), whose
headers are fixed by `aiquant.nulls.tables.M2_HEADERS` (the c3 fixture's SCHEMA §4 contract). The real
site emits the **same** files with the **same** headers, rendered by the **same** rules
(`render_12_significant` for prices, `render_fraction` for exact rationals, `render_bool`,
`render_instant_text`). The build reads:

| M2 table | real source (frozen) | row construction |
|---|---|---|
| `bars_daily.csv` | PB5 inputs manifest (`data/reports/pb5/inputs/klines_manifest.json`, the C5 fit's own reading) → the raw `um_klines` monthly archives under `data/raw/binance/<snapshot_id>/` | one row per (panel instrument, UTC day) over the locked span; derived by `aiquant.crypto.universe_audit.daily_bars_for_rows` (the project's own PD2/PD23 derivation), values converted exactly once from the vendor's decimal literals (`exact_from_float`, D53) |
| `bars_hourly.csv` | the same archives' **1-hour rows** | two rows per (panel instrument, decision day): the `signal_price_bar` opening at 23:00 of the preceding day and the `fill_bar` opening at 01:00 of the decision day (PD20/D83's fill instant, `world.fill_instant_text`); the archived OHLCV is published verbatim |
| `funding.csv` | PB1 funding manifest (`data/reports/pb1/funding/archive_manifest.json`) → `um_funding_rate` monthly archives | one row per realized settlement: `calc_time` = the archived `calc_time` floored to the hour (the 0B convention); `funding_interval_hours` and `rate` as published; `settlement_mark` = the **D98** read (the open of the hourly `markPriceKlines` bar opening at the settlement instant); `settlement_mark_alternative_d86` = the D86 sentence (the close of the bar ending at that instant, falling back to the D98 bar's own open when the hour is absent — `panels.settlement_mark_read`'s own declared fallback) |
| `hourly_mark_bars.csv` | PB1 mark manifest (`data/reports/pb1/mark/archive_manifest.json`) → `um_mark_price_klines` monthly archives | one row per (instrument, settlement instant present in `funding.csv`), from the same published bar `funding.csv` read its settlement mark from — so `world.assert_settlement_mark` (the D98 cross-check) agrees by construction |
| `universe_member.csv` | the PB2 gate's published ledger (`data/reports/pb2/membership_log.jsonl.gz`), restricted to the locked discovery region | one row per **ranked** ledger row, mapped cell-for-cell (§4.2) |

Every archive read is re-hashed against its manifest `sha256` before it is parsed (the C5 fit's rule;
a mismatch is a typed refusal). `rows_scanned`/`rows_in_region`/per-reason counts of the ledger and
every per-table row count are recorded in the site's accounting (§7) and printed by the CLI.

### 4.2 The ledger mapping (PB2 row → `universe_member` cell)

| M2 cell | PB2 log field | rule |
|---|---|---|
| `universe_id` | `universe_id` | verbatim (`binance_usdm_starter_v1`) |
| `decision_time` | `decision_time_utc` | rendered to the venue's millisecond UTC form (`2020-03-31T00:00:00.000Z`) |
| `instrument_id` | `instrument_id` | verbatim |
| `eligible` | `eligible` | `true`/`false` |
| `lagged_rank` | `lagged_liquidity_rank` | the integer, incl. ranks beyond the top-50 cut (the gate publishes them) |
| `lagged_median_daily_quote_volume` | `median_daily_quote_volume_usd` | the exact rational of the published decimal string |
| `exclusion_reasons` | `failing_reasons` | `;`-joined, in the gate's own order (empty for an eligible row) |
| `supporting_information_cutoff` | `information_cutoff_day` | `<day>T23:59:59.999Z` (the D86 close of the decision's information day) |

**Rows without a computable median are dropped from the table, with their reasons recorded.** The M2
row contract requires a rank and a median for every row (`world._int`/`_fraction`: an empty cell is a
load-time refusal), and the ledger's unranked rows carry `null` for both with a
`not_computable_reason`. Filling them would be a zero that reads as a value, so they stay out of the
table; the site's accounting publishes how many were dropped and by which primary reason (in the
discovery region: 1,311,747 of 1,440,921 rows — the `below_min_observed_days`/`non_crypto_contract_type`
population, i.e. instruments the gate screened but never ranked). The C3 consumer reads an absent
membership row as "not eligible at this decision", which is exactly what the dropped rows mean.
The published rows are validated against the frozen PB2 rule with the project's own reader
(`aiquant.nulls.tables.validate_pb2_ledger`, threshold read from `specs/crypto_spec.yaml`
`eligibility.median_daily_quote_volume_min` via `load_frozen_crypto_spec`).

### 4.3 The panel, the span and the decision grid

* **Span**: `partition.first_discovery_date` … `partition.discovery_end` (2020-01-01 … 2023-12-31,
  the locked region). The world's day index is the **calendar offset** from the span's first day, so
  `_previous_day_iso` always resolves inside the span; a span day with no daily row for any
  instrument is a typed build refusal (it would break the carried-book valuation silently).
* **Panel instruments**: the union of the ledger's **ranked** instruments over the region (209 in the
  locked region; the 166 that are ever eligible are a subset — the C5 fit's own panel).
* **Decision grid**: `aiquant.nulls.real_fit.read_membership_log`'s `days` (the C5 fit's reading of
  the same log: 1,371 decisions, 2020-03-31 … 2023-12-31); the site **asserts** that this reading and
  the row-level ledger it builds agree on the eligible set of every decision, so the campaign's grid
  is the fit's panel grid by construction, not by resemblance.
* **`return_days` = `decisions`** (the certified convention: the position entered at 01:00 of day `d`
  is valued at `d`'s close; `CampaignSite` uses the same).

### 4.4 Availability and reason codes (missing is never zero)

* A daily bar is `usable` iff it has 24/24 hourly slots and a positive close (PD2/PD23); a complete
  day with a zero quote volume is usable **with** the stale `no_trade` reason (its return is a genuine
  zero, the 0A D64 reading);
* a day with 1..23 slots is unusable with reason `outage` (a gap in the derived bar; `specs/pb2_design.md`
  §2.6 "a day with 1..23 hours is unusable and is a gap (PD3)"; the C3 world names the same code for
  the 23-of-24 gap);
* a non-positive close is unusable with reason `schema_error` (the contract forbids the value; the
  count is published and must be zero on the real panel);
* a day inside the panel with no row at all keeps the world's own code (`outage`), a day before an
  instrument's first bar is `pre_listing` — both produced by `WorldTables`, neither fabricated here;
* an instrument the venue stopped listing keeps its real bars and is absent afterwards: the M2 daily
  contract carries no termination cell, so the gap reads as `outage` (recorded, §12 E-P2-4).

*Reading recorded*: `aiquant.nulls.real_fit.read_panel_bars` labels an incomplete day `no_trade` (its
reason string only feeds the fit's missingness accounting, where unusable days are excluded from
returns either way). The site uses the C3 consumer's own vocabulary (§4.4) because the value it
produces becomes a `DailyBar.reason` a strategy can read.

### 4.5 The world manifest and the region context

`WorldManifest` carries `world_id`, the index row's role fields, the generator parameters, the moment
vector and the world's tables hash. For a real panel the manifest is built **from the declared index
row** (`aiquant.nulls.manifest.make_manifest`), with:

* `tables_hash` = `TableSet.world_hash()` of the real tables (the same digest the C5 worlds print);
* `generator_parameters` = the **real** provenance: the two lock dates, the coverage digest, the spec's
  canonical hash, the PB2/PB5/PB1 source digests, the row counts and the decision/instrument counts
  (`key=value` strings, the same shape the fitted vector uses) — so "generator parameters … as part of
  each campaign" ([G p.25]) is answered with the real world's own parameters, not a synthetic draw;
* `moment_vector` = the C5 fit's published measured vector digest (`fit_report_sha256` from the frozen
  spec's `generator.fitted_vector`), i.e. the panel the fit measured, cited rather than recomputed.

The context is `AccessContext.for_evaluator(RegionCalendar.from_search_spec(spec))` — declared region
`discovery` — and every table row is loaded through `load_world_tables`, whose per-row
`require_in_region` call fails closed on any row outside the region. The holdout seal and its receipt
store are not referenced anywhere in this package.

## 5. The campaign entry

`run_p2_campaign(*, settings, site, config, provider, summary, registry=None, arrays_root=None,
seed_manifest=None, cost_log=None, declared_baseline=None)` builds the P1 `LlmProposer` and
`LlmCritic` from one provider and calls the **frozen** `run_campaign` with the site's world,
manifest, decisions, return days and root, the C1 budget authority and the propose-stage critic
filter:

* **provider discipline** — the proposer/critic are built from a `Provider` (the in-process
  `FakeProvider` by default); a live vendor needs `--allow-live-call` *and* its key in the environment
  (P1's own refusal, reused verbatim: `DRY_RUN_LIVE_PROVIDER_REFUSED` / `PROVIDER_KEY_MISSING`);
* **the [G p.28] request** is the runner's own (`campaign_id`, `world_id`, `seed`,
  `max_hypotheses`, `max_variants_per_hypothesis`, the recorded feedback payload) — this package
  declares no ceiling of its own;
* **the summary** the proposer sees is discovery-only by type: `build_proposer_context` over the
  site's own accounting (panel shape, decision/instrument counts, missingness by reason code, the
  frozen portfolio and cost block, the budget leaves, the stopping rules). No scorecard number exists
  before the campaign, so the block says so rather than inventing one (the P1 dry run's own rule);
* **the budget** is C1's `RegistryBudget` when a registry is open (its reservation rule enforces the
  ceiling and the refusals are recorded in the same transaction) and `InMemoryBudget` otherwise;
* **the registry accounting** (PD36/[G p.26]) is checked, not asserted: after the campaign,
  `aiquant.registry.trials.counts(registry, campaign_id)` must equal the runner's own
  `execution.counts` for the unique-evaluation count (and its `attempts`/`authorized` counts must be
  ≥ it), and the CLI prints both;
* **the receipt** ([G p.26], `registry.trials.CampaignReceipt`): the digest-pinned source files
  (the PB2 log and the three manifests — each digest identifies every archive id and byte hash
  below it), the five tables' own digests, the spec's canonical hash, the code commit, the uv
  lock's digest, the declared M2 schema mapping and the machine-readable decision table (span,
  decision count, instrument count, the tables' world hash);
* **the D148 baseline** is passed in explicitly (§5.1): `declared=None` is the fixture-scale path
  (C6-R8's in-world series), and a non-null `DeclaredVenueBaseline` is the real campaign's frozen
  artefact — which the entry hands to the runner's `declared_baseline` parameter on the covered grid
  (§13.2, §13.3), never a re-derivation.

### 5.1 The declared venue baseline (D148)

C6-R8 (``specs/c6_design.md``) recorded that "the real (Phase 1) campaigns must take the frozen
benchmark artefact instead"; **D148 ratified it and made it binding on Phase 1**. The artefact is the
PB5-frozen `venue_benchmark` series of `reports/pb5/baselines.json` (2,375 daily items; the report's
`header.code_commit 76fcb878…`; the freeze manifest `reports/pb5/baseline_freeze.json` pins the
baseline module), and `src/aiquant/phase1/benchmark.py` is the P2 reader:

* **identity** — `aiquant.search.merne`'s own readers verify the report marker, the freeze manifest
  (`frozen_before_search`, a full 40-hex commit, the `venue_benchmark` module pin) and the report's
  commit against the freeze's; the two arms (`daily_net_account_returns`, `no_cost_daily_net_returns`)
  must be the same series (they are, for a baseline with no fees, no funding and no impact: verified
  on the committed artefact and asserted by a test), so the C6-R8 "no cost" reading is provable
  rather than assumed;
* **shape and calendar** — the items are read with C0b-18's conventions (`merne._exact_series`: a
  plain exact string or the encoded `{fraction | fraction_sha256(+fraction_chars), decimal,
  decimal_is_exact}` mapping, per-item precision recorded, no item skipped), and the per-day calendar
  is the artefact's own (`eligible_count` keys, C0b-7) — never an assumed grid;
* **alignment** — `alignment_of` reports, day by day, which decision days the artefact covers, which
  it does not, and which published days the campaign does not use; `declared_venue_baseline` returns
  a `DeclaredVenueBaseline` — the artefact's items for the **covered** days, the covered grid itself
  and the days the ruling drops (§13.3) — or refuses with `BENCHMARK_GRID_MISMATCH` when the
  artefact covers no day of the grid at all. **Nothing is trimmed and nothing is re-derived**;
* **the two deltas, both ruled (§13.2-§13.3)** — (1) the artefact's own grid starts **2020-04-01**
  (the venue benchmark's first day has no item: its construction holds the eligible set from the
  *previous* decision; the other three baselines start 2020-03-31), so inside the locked region it
  covers 1,370 of the campaign's 1,371 decision days, and the campaign's return/baseline grid is
  that covered intersection with the uncovered day dropped and recorded; (2) the frozen runner gains
  the declared-baseline parameter the pass-through needs (`run_campaign(..., declared_baseline=…)`),
  so the artefact reaches `venue_series` and takes precedence over the in-world series.

`run_p2_campaign(*, settings, site, seed, expected_block, proposer, critic, budget, registry=None,
seed_manifest=None, code_commit=…)` calls the **frozen** `run_campaign` with the site's world, manifest,
decisions, return days and root, the P1 `LlmProposer` and `LlmCritic`, and the C1 budget authority:

* **provider discipline** — the proposer/critic are built from a `Provider` (the in-process
  `FakeProvider` by default); a live vendor needs `--allow-live-call` *and* its key in the environment
  (P1's own refusal, reused verbatim: `DRY_RUN_LIVE_PROVIDER_REFUSED` / `PROVIDER_KEY_MISSING`);
* **the [G p.28] request** is the runner's own (`campaign_id`, `world_id`, `seed`,
  `max_hypotheses`, `max_variants_per_hypothesis`, the recorded feedback payload) — this package
  declares no ceiling of its own;
* **the summary** the proposer sees is discovery-only by type: `build_proposer_context` over the
  site's own accounting (panel shape, decision/instrument counts, missingness by reason code, the
  frozen portfolio and cost block, the budget leaves, the stopping rules). No scorecard number exists
  before the campaign, so the block says so rather than inventing one (the P1 dry run's own rule);
* **the budget** is C1's `RegistryBudget` when a registry is open (its reservation rule enforces the
  ceiling and the refusals are recorded in the same transaction) and `InMemoryBudget` otherwise;
* **the registry accounting** (PD36/[G p.26]) is checked, not asserted: after the campaign,
  `aiquant.registry.trials.counts(registry, campaign_id)` must equal the runner's own
  `execution.counts` for the unique-evaluation count (and its `attempts`/`authorized` counts must be
  ≥ it), and the CLI prints both;
* **the receipt** ([G p.26], `registry.trials.CampaignReceipt`): the snapshot ids of every archive
  read, the close digests of the PB2 log and the manifests, the spec's canonical hash, the code
  commit, the uv lock's digest and the machine-readable decision table (span, decision count,
  instrument count, the tables' world hash).

### 5.2 Stopping rules (read from the spec, never restated)

The campaign stops per `proposer.stopping_rules` (three declared strings, printed by `plan`): at the
fixed budget (`search.unique_evaluations_max`), or on an infrastructure/data defect; a family stops
when all its declared variants fail the cost/feasibility screen; reopening a family is a new campaign
carrying its selection history (PD52/§5 rule, none of which this package re-implements — the frozen
pipeline owns the screens).

## 6. The command (`make p2`) and the cost bound

```
uv run python -m aiquant.phase1.cli --mode plan     # the data map, counts, spec leaves, no read of data/
uv run python -m aiquant.phase1.cli --mode dry-run  # fixture-scale synthetic real-shaped panel, fake provider
uv run python -m aiquant.phase1.cli --mode campaign # the ONE real campaign (refuses today: §12 E-P2-1)
```

* `--site real|synthetic` (default `real`), `--spec`, `--campaign-id` (default `P2-DISCOVERY-0001`),
  `--seed` (**required** for `campaign`: the seed is a declaration, never invented), `--provider`,
  `--allow-live-call`, `--registry`, `--out-dir`, the declared source paths and the D148 artefact
  paths (`--benchmark-report` / `--benchmark-freeze`, defaulting to the committed `reports/pb5`
  pair); `--mode plan` prints the artefact's identity, its per-item precision and its coverage of
  the locked region **before** anything is read, and `--mode campaign` aligns it against the
  campaign's own decision grid before the run;
* **before any call** the CLI prints the cost plan: the call count (the proposer's attempt cap plus
  at most `search.hypotheses_max` reviews times the critic's attempt cap — §13.6), the exact prompt
  byte counts and an **upper bound** in USD from the declared `PRICE_TABLE`, computed with the
  byte-bound (every token is at least one byte, so `prompt_tokens ≤ prompt_bytes`) and the declared
  `max_output_tokens`; the critic calls' bound is printed after the proposer response, once the
  proposals (hence their prompts) exist — never a predicted token count presented as a measurement;
* exit codes follow the campaign CLI: 0 ok, 1 failed, 2 input missing, 3 refused.

## 7. Provenance and the accounting block

`PanelAccounting` (printed by `plan`/`campaign`, summarised into the manifest's
`generator_parameters` and written as `accounting.json` next to the tables under the gitignored
`data/reports/phase1/<campaign_id>/world/`):

```
spec{path,status,sha256} lock{first_discovery_date,discovery_end,coverage_digest}
sources{membership_log{path,sha256}, klines_manifest{path,sha256}, funding_manifest{path,sha256},
        mark_manifest{path,sha256}, raw_root, provider}
panel{decisions, decision_first, decision_last, instruments_ranked, instruments_eligible,
      instruments_bars, span_first, span_last}
ledger{rows_scanned, rows_in_region, rows_published, rows_dropped, dropped_by_reason{...}}
tables{rows{bars_daily, bars_hourly, funding, hourly_mark_bars, universe_member},
       sha256{...}, world_hash}
bars{usable_days, stale_no_trade_days, incomplete_outage_days, nonpositive_close_days,
     files_read, hourly_rows_read}
settlements{settlements, mark_bars, holes_without_mark, hole_rows, instruments_without_archive,
            funding_files_read, mark_files_read}
```

Every count is a count of rows actually read or written; every "missing" carries its reason. `bars.*`
counts are per-day (one daily bar each); `settlements.*` are per published settlement. Note the two
row-level facts the accounting cannot express as table cells and therefore publishes here: the
dropped ledger rows by primary reason, and the settlement holes (the class-13 decision).

## 8. Refusal boundaries (all typed, all fail closed)

| Code | Condition |
|---|---|
| `SPEC_NOT_FROZEN` / `PARTITION_NOT_LOCKED` | the spec is not FROZEN_v4 / a lock leaf is unresolved (the runner's own gates) |
| `SOURCE_MISSING` | a declared source file is absent (log, manifest, archive) |
| `ARCHIVE_DIGEST_MISMATCH` | an archive's bytes disagree with its manifest `sha256` |
| `LEDGER_SCHEMA_UNSUPPORTED` | a ledger row is not the PB2 `universe_member` shape |
| `LEDGER_RULE_VIOLATED` | `validate_pb2_ledger` refuses the built ledger (threshold from the crypto spec) |
| `PANEL_EMPTY` / `NO_DECISIONS` | the region carries no ranked row / no decision |
| `SPAN_DAY_WITHOUT_BARS` | a day of the locked span has no daily row at all |
| `SETTLEMENT_WITHOUT_MARK` (recorded, not raised) | a realized settlement whose mark hour the venue's tape does not carry is **skipped and recorded** (the class-13 decision; the hole count is published, never valued at a guess) |
| `LEDGER_DECISION_MISMATCH` | the fit's ledger reading and the row-level ledger disagree on a decision |
| `WORLD_NOT_DECLARED` | the world id has no declared index row (the runner's `DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET`, raised before any data is read) |
| `REAL_PANEL_WORLD_MISMATCH` | the site is asked to build the **real** panel under a world row that is not the real discovery panel's (§13.1: a real-data run is never labelled a synthetic world) |
| `BENCHMARK_UNREADABLE` / `BENCHMARK_SERIES_MISSING` / `BENCHMARK_IDENTITY_MISMATCH` | the D148 artefact is missing, is not the writer's shape, carries no `venue_benchmark` record, or contradicts its own freeze (§5.1) |
| `BENCHMARK_GRID_MISMATCH` | the frozen series covers **no** day of the campaign's decision grid (the covered intersection of §13.3 is otherwise the rule; nothing is trimmed — §12 E-P2-3) |
| `BASELINE_MISSING` (the runner's own) | a declared baseline's row count is not the campaign's return-day count: a declared series is aligned one-for-one and is never trimmed or filled (§13.2) |
| `LIVE_PROVIDER_REFUSED` / `PROVIDER_KEY_MISSING` | a live vendor without `--allow-live-call` / without its key (P1's own codes) |
| `CAMPAIGN_COUNT_MISMATCH` | the registry's counts disagree with the runner's (PD36), or a canonical hash is not the 64-hex form C1's schema stores |

## 9. Failure modes considered

1. **A silent panel drift**: the site is built from archives whose bytes moved → archive digests are
   re-verified against the manifests, and the manifests' digests are recorded.
2. **A wrong decision grid**: the campaign could run on a grid the C5 fit never measured → the
   eligible-set cross-check (§4.3) refuses instead.
3. **A fabricated zero**: an unranked ledger row or a missing mark could become a 0 → dropped with a
   reason / refused; no cell is ever invented (§4.2, §4.4).
4. **A region leak**: a row outside the locked region reaching the evaluator → `load_world_tables`
   gates every row; the negative test asserts the refusal (§10 R3).
5. **A cost overrun**: a live call could be made before the operator sees the price → the plan prints
   the bound before the call and the live path needs the explicit flag.
6. **A budget that does not match the nulls**: the ceiling is read from the frozen spec only
   (`search.unique_evaluations_max`), and the realized counts are recorded for the D146 check's
   inputs; this package never selects a budget.
7. **A registry that disagrees with the run**: the counts check (§5) refuses and prints both sides.
8. **A prompt that leaks the sealed region**: the summary is a `ProposerContext` (typed redaction) and
   the feedback payload is the runner's own recorded block; any validation/holdout token refuses.

## 10. Recorded readings (decisions taken here, all cited)

| # | Reading | Authority |
|---|---|---|
| R1 | The site's daily span is the **discovery region only** (no pre-2020 warm-up read): a window longer than the available history is a missing feature that the DSL's own warm-up rules handle, not a licence to read before the lock. | PD30/PD51; `partition.coverage_rule`; [G p.21] |
| R2 | An incomplete day is `outage` in the M2 table (the C3 consumer's vocabulary) even though the C5 fit's `read_panel_bars` labels the same day `no_trade` in its own accounting. | `specs/pb2_design.md` §2.6; `world.py` module docstring |
| R3 | Prices are published at 12 significant digits (`render_12_significant`) and volumes/rates as exact rationals, i.e. the M2 contract of `aiquant.nulls.tables`; the evaluator therefore computes returns from the published cells exactly as it does on the certified worlds. | `specs/c5_design.md` §11 item 1; `nulls/tables.py` |
| R4 | `bars_hourly` publishes the `signal_price_bar` (23:00 of the preceding day) beside the `fill_bar` (01:00 of the decision day) — the certified construction's two kinds; the evaluator reads only `fill_bar` (`account._fill_prices`). | `nulls/worlds/common.py`; `world.fill_bar` |
| R5 | The funding/mark tables carry the **ranked union**'s realized stream (209 instruments — superseded by §13.4's ruling: the tradeable set is the 209 the evaluator can rank or hold, since a mask need not consult `eligible`, and the extension costs +17.7 % archives / +17.2 % bytes). An instrument with no archive at all stays recorded, never silently zeroed. | the E-P2-5 census (§13.4); `execution.day_funding_charges`; [G p.14] |
| R6 | The declared baseline is the **no-cost** arm of the frozen `venue_benchmark` (C6-R8's "no cost"), and the reader refuses unless the artefact's net and no-cost arms are the same series — so the choice is provable, never assumed. | D148; C6-R8; the committed artefact's own values |
| R7 | The registry stores the **bare** 64-hex canonical hash (C1's frozen schema) while the C2 compiler writes `sha256:<64 hex>`; the conversion is explicit (`registry_digest`) and refuses anything that is not a 64-hex digest. | C1's `trial_attempt` schema; `dsl/canonical.py` |
| R8 | The execution terms the real campaign's orders are sized with (lot step `0.001`, tick `0.01`, minimum notional `10`, an 8-hour funding interval) are the **frozen construction's declared constants** (`evaluate.py`'s declared block, `world._instruments`), not the venue's per-instrument metadata: P2 runs the same procedures the certification ran, and the Phase-1 record must state that a real-panel campaign's fills are lot-rounded to the declared step. Changing them is a recertification matter, not a P2 edit. | `evaluate.py` `_declared_terms`; PD56; [G p.25] |
| R9 | The [G p.26] attempt states are mapped from the C6 pipeline's stages as §5 declares (a pre-evaluation feasibility rejection is `invalid` with its hash and claims no `running` transition), and the attempt's `hypothesis_id` is `HYP-<family>`, its deterministic `trial_id` is `TR-<digest[:16]>`. | [G p.26]'s state list; `registry/sqlite_events.TRIAL_TRANSITIONS` |

## 11. How the acceptance tests are satisfied (named tests)

| Acceptance (plan/D146) | Test |
|---|---|
| the site builds the real panel's tables (real mode) | `tests/unit/phase1/test_p2_site.py::test_the_synthetic_panel_builds_the_five_m2_tables` — the real builder, fed a **generated real-shaped** input set (gz ledger, PB1-shaped manifests, zipped kline/funding/mark CSVs) in `tmp_path`; the real-path unit of the builder is the same function the real run calls |
| the ledger mapping and its drop accounting | `test_p2_site.py::test_unranked_ledger_rows_are_dropped_with_their_reasons` |
| the region gate fails closed | `test_p2_site.py::test_a_validation_region_row_is_refused_at_load` (and a direct `require_in_region` negative) |
| the tables load through the frozen evaluator | `test_p2_site.py::test_the_built_tables_load_through_load_world_tables` |
| propose → evaluate → screen, end to end, in-process | `test_p2_campaign.py::test_propose_evaluate_screen_end_to_end` (fixture-scale declared world, `FakeProvider`, propose/compile/evaluate/screen stages asserted), plus `test_p2_campaign.py::test_the_pipeline_runs_on_the_synthetic_real_shaped_panel` (the synthetic panel's tables through the pipeline) |
| the registry's counts == the runner's (PD36) | `test_p2_campaign.py::test_the_registry_counts_equal_the_runner_counts` |
| a live provider is refused without the flag; the cost bound prints before any call and is never below the measured cost | `test_p2_cli.py::test_a_live_provider_is_refused_without_the_flag`, `::test_the_cost_bound_is_never_below_the_measured_cost`, `::test_the_dry_run_runs_the_synthetic_panel_and_a_campaign` |
| the real campaign reaches the campaign-start binding (E-P2-1 ruled: the real row runs) | `test_p2_world_binding.py::test_the_real_world_row_runs_the_binding_path`, `test_p2_cli.py::test_the_real_campaign_no_longer_refuses_at_the_declaration_boundary` |
| the scenario and bound exclusions are unchanged by that row | `test_p2_world_binding.py::test_the_friction_world_still_refuses_at_the_campaign_start`, `::test_the_campaign_error_bound_never_sees_the_real_row` |
| D148: the frozen artefact's identity, its grid, its precision and its delta | `test_p2_benchmark.py::test_the_frozen_artefact_verifies_its_own_identity`, `::test_the_artefacts_grid_is_its_own_and_one_day_short`, `::test_the_discovery_region_coverage_is_the_reported_delta` |
| D148/Fix 3: the covered intersection, the dropped day and the untouched artefact | `test_p2_benchmark.py::test_the_covered_intersection_is_the_campaign_grid`, `::test_the_dropped_day_is_named_and_the_artefact_is_not_mutated`, `test_p2_campaign.py::test_the_campaign_runs_on_the_declared_grid_and_records_the_drop` |
| a grid the artefact does not carry at all refuses, typed | `test_p2_benchmark.py::test_a_grid_outside_the_artefact_refuses_with_the_options`, `test_p2_campaign.py::test_a_declared_grid_the_artefact_never_covers_refuses` |
| D148/Fix 2: the declared series takes precedence and is never trimmed | `test_p2_campaign.py::test_a_declared_baseline_takes_precedence_over_the_in_world_series`, `::test_a_declared_baseline_that_does_not_cover_the_return_days_refuses` (the in-world path's own assertions are in `::test_propose_evaluate_screen_end_to_end`) |
| D148/Fix 2: the record carries the artefact's identity | `test_p2_campaign.py::test_the_record_carries_the_declared_artefacts_identity` |
| E-P2-5: every tradeable instrument has funding and mark coverage | `test_p2_site.py::test_the_funding_and_mark_tables_cover_every_tradeable_instrument` |
| the campaign record's limits state the accepted deviations | `test_p2_campaign.py::test_the_record_limits_state_the_accepted_deviations` |
| the campaign's own record is an artifact (§13.9) | `test_p2_campaign.py::test_the_real_site_layout_puts_the_record_beside_the_world`, `::test_the_record_and_its_exit_breakdown_are_persisted`, `test_p2_cli.py::test_the_campaign_branch_prints_the_counts_and_persists_the_record` |
| a zero-evaluation campaign names the gate that stopped it (§13.9) | `test_p2_campaign.py::test_a_campaign_the_critic_stops_before_the_pipeline_names_the_gate`, `::test_the_record_and_its_exit_breakdown_are_persisted` |
| the neighborhood's evaluations reach the registry (§13.10) | `test_p2_campaign.py::test_the_registry_records_the_neighborhoods_own_evaluations` |
| a delisted instrument is closed at its last observed close (§13.11) | `test_p2_real_data_edges.py::test_a_delisted_instrument_is_closed_at_its_last_observed_close`, `::test_a_termination_reads_the_last_day_the_venue_published` |
| a live instrument the cross-section drops is marked at the day's own close (§13.11) | `test_p2_real_data_edges.py::test_a_live_instrument_dropped_by_the_cross_section_is_marked_at_the_days_close` |
| an acquisition hole refuses, and the certified path is untouched (§13.11) | `test_p2_real_data_edges.py::test_a_hole_inside_the_tape_refuses_and_is_never_marked_from_a_stale_price`, `::test_the_committed_fixture_world_terminates_nothing` (plus the whole `tests/integration/test_c3_fixtures.py` oracle) |
| the screen does not call a resolved terminal unresolved (§13.11) | `test_p2_real_data_edges.py::test_a_resolved_termination_is_not_an_unresolved_terminal_to_the_screen`, `::test_the_screen_still_refuses_a_held_name_the_world_does_not_price` |
| a crash inside an evaluation is a recorded exit (§13.12) | `test_p2_real_data_edges.py::test_a_crash_inside_an_evaluation_is_a_recorded_exit_not_a_death`, `test_p2_campaign.py::test_a_crash_in_a_cost_scenario_is_a_recorded_refusal`, `tests/unit/campaigns/test_c6_runner.py::test_a_failed_neighborhood_evaluation_is_counted_by_the_ledger_and_the_runner` (both shapes) |
| a failed evaluation's attempt records its run, and the registry's count is the runner's (§13.13) | `test_p2_real_data_edges.py::test_a_failed_evaluation_publishes_the_missing_instrument_and_day`, `::test_a_crash_inside_an_evaluation_is_a_recorded_exit_not_a_death` (both with a registry, on the campaign path), `test_p2_campaign.py::test_the_registry_records_the_neighborhoods_own_evaluations` |
| an order with no fill bar is unfilled (`no_trade`), never a refusal (§13.13) | `test_p2_real_data_edges.py::test_an_order_without_a_fill_bar_is_unfilled_and_the_record_says_so`, `::test_an_unfillable_entry_never_invents_a_position` |
| a held position marks on an incomplete day, a row-less covered day and never across a hole (§13.13) | `test_p2_real_data_edges.py::test_a_held_position_on_an_incomplete_day_marks_at_that_days_own_close`, `::test_a_row_less_day_inside_a_covered_month_is_a_venue_no_trade_day`, `tests/unit/search/test_c3_eval_units.py::test_the_held_mark_reads_the_books_own_three_cases` |
| a terminal closes at the tape's last real observation, class 8 included (§13.14) | `test_p2_real_data_edges.py::test_a_terminal_whose_tape_ends_on_an_incomplete_day_closes_at_that_close`, `::test_a_terminal_whose_last_row_has_no_traded_close_refuses`, `tests/unit/search/test_c3_eval_units.py::test_the_terminal_read_takes_the_tape_s_last_real_observation` |
| the evaluation pool is byte-identical to serial, deterministic and crash-isolated (§13.15) | `test_p2_campaign.py::test_the_evaluation_pool_is_byte_identical_to_serial`, `::test_the_evaluation_pool_is_deterministic_at_four_workers`, `::test_a_worker_crash_is_that_candidates_recorded_failure` |
| the run publishes the workers it actually used (§13.15) | `test_p2_campaign.py::test_the_evaluation_pool_is_byte_identical_to_serial` (the declared block), `test_c6_runner.py::test_a_phase_with_a_registry_reports_the_serial_mode_it_actually_used` (the phase reason, unchanged) |
| a huge fraction is counted and digested, never rendered (§13.17) | `tests/unit/search/test_c3_eval_units.py::test_a_huge_fraction_is_counted_and_digested_never_rendered` |
| the panel cache is byte-identical cold and warm, and never serves a stale hit (§13.16) | `test_p2_campaign.py::test_the_panel_cache_is_byte_identical_cold_and_warm`, `::test_the_panel_cache_refuses_a_version_or_world_mismatch` |
| the exit evidence names the missing instrument and day (§13.13) | `test_p2_real_data_edges.py::test_a_failed_evaluation_publishes_the_missing_instrument_and_day` |
| the D148 block is printed before any data read | `test_p2_cli.py::test_the_plan_prints_the_d148_benchmark_block` |
| the [G p.26] attempt mapping is the registry's own (`attempts`, `unique_evaluated_specifications`, the arrays) | `test_p2_campaign.py::test_the_registry_counts_equal_the_runner_counts` |
| the real panel's bars read the venue's daily archives where the monthly ones are short (§17) | `test_p2_site.py::test_the_union_reads_a_day_the_monthly_archive_lacks`, `::test_the_union_prefers_the_monthly_archive_hour_for_hour`, `::test_the_union_is_independent_of_manifest_order`, `::test_the_klines_projection_carries_the_period_kind_and_is_monthly_by_default`, `tests/unit/test_p2_real_tape.py` (the 38 real instrument-days and the unchanged eligible sets; presence-conditional) |
| the refusal evidence names the compiler's and the screen's own reasons (§18) | `test_p2_campaign.py::test_a_compile_refusal_names_the_dsl_code_and_the_detail`, `::test_a_feasibility_refusal_names_the_screens_code_and_detail`, `test_p2_real_data_edges.py::test_the_screen_still_refuses_a_held_name_the_world_does_not_price`, `tests/unit/campaigns/test_c6_rounds.py::test_the_certified_fixture_compiles_every_proposal_and_carries_no_refusal_key` |
| no test reads `data/` | `test_p2_cli.py::test_no_phase1_test_names_a_data_path` (a static scan of the test package) |
| the ledger rule is the frozen PB2 gate's own | `test_p2_site.py::test_the_ledger_satisfies_the_frozen_pb2_rule` (`validate_pb2_ledger`, threshold from the crypto spec) |
| a moved archive refuses before it is parsed | `test_p2_site.py::test_an_archive_digest_mismatch_refuses` |
| the summary is discovery-only and carries the panel's own counts | `test_p2_campaign.py::test_the_discovery_summary_is_discovery_only`, `::test_the_llm_proposer_cannot_see_a_benchmark_or_region_leak` |
| the cost plan's prompt is the proposer's own | `test_p2_campaign.py::test_the_proposer_prompt_is_the_one_the_campaign_sends` |

## 12. Escalations (controller to rule; nothing here is guessed)

* **E-P2-1 (BLOCKING) — the real world has no declared identity.** `run_campaign` binds `design` to
  `manifest.world_id` through `aiquant.nulls.manifest.design_index`, whose `_INDEX` declares the eight
  C5 synthetic worlds only. A real-panel world therefore has **no** legal `(design, manifest)` pair:
  passing `zero_edge` would record the campaign as a principal null design with
  `counts_toward_campaign_error: true` and would pool a real-data run into the [G p.25] campaign-error
  estimate (PD38/[G p.24] forbid exactly that), and passing an undeclared id refuses. **Options, in
  order of preference**: (1) the C5/C6 owner declares a real world index row —
  `world_id="W-RD"` ("real discovery"), `guide_name="real_panel"`, `design_role` ∈ the declared enum
  (a new role `real_discovery` is the honest one; `DesignRole` is C5's file), `counts_toward_campaign_error=False`,
  `base_tape="pb2_pb5_pb1_locked_region"`, `seed=None` with a reason (`the_real_panel_is_not_drawn`),
  `holdout_days=None` with a reason (`the_real_holdout_is_the_C1_sealed_region_never_a_world_holdout`);
  (2) the runner exposes the design binding as data (a `WorldIndexRow` parameter) instead of looking it
  up. Until one lands, `make p2 --mode campaign` refuses with `WORLD_NOT_DECLARED` (exit 3) before
  reading a single archive.
* **E-P2-2 — the Phase-1 campaign's seed block is undeclared.** The runner accepts
  `expected_block ∈ {calibration, certification}` with no seed manifest (its proof path needs the
  frozen 0C manifest, whose 400 seeds belong to the certification). A real Phase-1 campaign must not
  present itself as either block (`seeds.seed_reuse_across_blocks_invalidates`, PD39). The CLI
  therefore requires `--seed` and records its provenance as a **declared** seed, and §12 E-P2-1's
  unblocking should add a `phase1` block (or an explicit `expected_block` value) to the same change.
  **Ruled (§13.8):** the third declared block value is `phase1`, legal exactly when no seed manifest
  is passed, and the record's `seed_block` block states it with its provenance.
* **E-P2-3 — the declared baseline (D148), two deltas.** D148 makes the frozen PB5 artefact the
  declared venue baseline and forbids a re-derivation; the P2 reader (§5.1) verifies, aligns and
  builds it, and **two gaps block the pass-through**:
  1. **The runner's interface.** `run_campaign` calls
     `baseline.venue_series(world, decisions=..., return_days=...)` with `declared=None` — it has no
     parameter for a declared baseline. Options: (a) the runner's owner adds
     `declared_baseline: DeclaredBaseline | None = None` and forwards it to `venue_series` (the
     smallest change; `venue_series` already implements the declared path and its
     `BASELINE_MISSING` refusal); (b) the phase driver/caller passes it through the same channel.
     Until one lands, `--mode campaign` refuses with `RUNNER_DECLARED_BASELINE_UNSUPPORTED` rather
     than running the in-world series.
  2. **The artefact's own grid.** The frozen `venue_benchmark` series carries 2,375 items from
     **2020-04-01**, while the campaign's decision grid (the C5 fit's ledger reading) is 1,371 days
     from **2020-03-31**: the artefact covers 1,370 of them. A declared baseline is aligned
     one-for-one with the return days, so the controller must rule: (a) the campaign's grid is
     declared as the artefact's covered days (1,370; the first decision day, whose eligible set is
     BTC/ETH/BCH, is dropped and the deviation recorded), or (b) the runner's declared-baseline rule
     gains a declared treatment for an uncovered day (a reason-coded missing value — but the frozen
     primary test's arithmetic (`daily_net_excess`, PD33) has no missing-value branch, so this is a
     real design decision, not a plumbing one), or (c) the artefact is re-frozen with a first-day
     item (a PB5 re-run, not a P2 edit). Nothing is trimmed, filled or re-derived here.
* **E-P2-4 — terminated instruments.** The M2 daily contract has no `terminated` cell, so post-delisting
  gaps read as `outage` (the world's own code for a gap inside the panel). A per-instrument termination
  marker needs a table-contract change (C3's file).
* **E-P2-5 — the funding/mark tables' span.** They carry the eligible union's settlements over the
  locked span (§10 R5). If the controller wants the full ranked union (209) or the full screened
  population, the change is a parameter, not a redesign; the row-count cost of each option is printed
  by `--mode plan`.
* **E-P2-6 — the campaign's own runtime estimate.** [G p.32] asks for a slice measurement before a
  full run; P2's real build has never been executed (no real run in this package), so no measured
  seconds/campaign exist and none is invented. The first `--mode campaign` run prints its measured
  wall clock beside the counts for the record.
* **E-P2-7 — the execution terms of a real-panel campaign (§10 R8).** The certified evaluator sizes
  orders with its own declared constants (lot step `0.001`, tick `0.01`, minimum notional `10`,
  8-hour funding) and takes the *first instrument's* terms as the month's terms (`evaluate.py`);
  the M2 tables carry no venue metadata, so a real campaign cannot supply the venue's
  per-instrument lot steps through the frozen path. The deviation is bounded by one lot step per
  order and must appear in the Phase-1 record's limitations; changing it is a recertification
  matter ([G p.25]: the certified procedures), not a P2 edit.

**Status after the controller's rulings (§13).** E-P2-1, E-P2-2, E-P2-3 (both parts) and E-P2-5 are
ruled and implemented in §13.1-§13.4 and §13.8; E-P2-4, E-P2-6 and E-P2-7 are **accepted as
bounded, recorded deviations** and are carried by the campaign record's `limits` block (§13.5).
Nothing in §12 remains open.

## 13. The controller's rulings (the pre-launch fix package)

The seven §12 escalations were ruled on before P2 launches. This section is the delta the rulings
add to this design: it is the authority for the code and the tests that follow it, and it changes
nothing of §0-§11 that it does not name.

### 13.1 E-P2-1 — the real world is declared (the ninth index row)

`aiquant.nulls.manifest._INDEX` gains the real discovery panel's row, in the shape the escalation
proposed:

| field | value |
|---|---|
| `world_id` | `W-RD` |
| `guide_name` | `real_panel` |
| `design_role` | `real_discovery` — a new member of `DesignRole`; the four PD38 roles are unchanged |
| `counts_toward_campaign_error` | `False` |
| `base_tape` | `pb2_pb5_pb1_locked_region` |
| `seed` / `seed_null_reason` | `None` / `the_real_panel_is_not_drawn` |
| `holdout_days` / `holdout_null_reason` | `None` / `the_real_holdout_is_the_C1_sealed_region_never_a_world_holdout` |

`DESIGN_WORLD["real_panel"] = "W-RD"` and `WORLD_IDS` carries the ninth id, so the canonical design
name, the world id and the guide name resolve to the same row through `design_index`.

**The scenario-vs-real distinction, mechanically.** Two readers with two different jobs must not be
confused with each other:

* the **campaign start** (`campaigns.runner.require_campaign_design`) refuses a row whose role is
  `scenario_only` — the [G p.24] "separate economic-friction stress world". `W-RD`'s role is
  `real_discovery`, so the real row is **runnable**, and `W-FR` is refused exactly as before;
* the **[G p.25] bound reader** (`nulls.manifest.require_campaign_error_set`, reached by
  `campaigns.bound.require_principal_design_set` and `nulls.cli`) refuses **any** row whose
  `counts_toward_campaign_error` is false — so the friction scenario and the real discovery panel
  are both refused, and a real-data run can never be pooled into the bound. `principal_design_set()`
  (the Gate C certification's own design list) stays at the four PD38 rows.

`real_site` additionally refuses to build a **real** panel under a synthetic world id
(`REAL_PANEL_WORLD_MISMATCH`): a real-data campaign labelled `W-ZE` would be precisely the pooling
the bound machinery must never see, and the site is the one component that knows its tables are real.

### 13.2 E-P2-3(1) — the runner's declared baseline (D148/C6-R8)

`campaigns.runner.run_campaign` gains `declared_baseline: DeclaredBaseline | None = None` and
forwards it to the baseline's own reader
(`baseline.venue_series(world, decisions=…, return_days=…, declared=…)`), which already implements
the precedence: **when a declared series is present it is the series** — the in-world equal-weight
construction is not computed at all, so nothing is re-derived (D148).

* **Coverage is never repaired.** A declared series whose row count is not exactly the campaign's
  return-day count refuses with `BASELINE_MISSING` (`venue_series`'s own one-for-one rule); no
  declared value is dropped, repeated or filled, and the phase1 entry never trims a series.
* **The identity is recorded.** `baseline.DeclaredBaseline` carries an optional
  `identity: tuple[tuple[str, str], ...]`, and `run_campaign` writes the baseline's
  `{"source", "identity", "identity_reason"}` block into the record's `baseline.declared`. The P2
  reader fills it with the artefact's own facts — `path`, `sha256`, `freeze_path`, `freeze_sha256`,
  `code_commit` — so the record names the bytes it was taken against. A series declared without an
  identity says so (`the_declared_series_carries_no_artefact_identity`), never with an empty claim.
* **`declared=None` is unchanged**: C6-R8's in-world series is still the fixture-scale path and its
  note is still `baseline.BASELINE_NOTE`.

`P2Refusal.RUNNER_DECLARED_BASELINE_UNSUPPORTED` is removed with the gap it named: the refusal
existed only because the runner had no parameter for the declared series.

### 13.3 E-P2-3(2) — the campaign's grid is the covered intersection

**Ruling.** The campaign's return/baseline grid is the **covered intersection** of the campaign's
decision grid and the frozen artefact's own calendar — 1,370 days from **2020-04-01** inside the
locked region; the one uncovered day (**2020-03-31**, the artefact's first published item's
predecessor: the venue benchmark's construction holds the eligible set from the *previous* decision)
is **dropped and recorded**, the decision grid is kept as-is, and the artefact is not touched.

The mechanical reading, stated once here because the frozen pipeline fixes it: `execute_campaign`
requires `len(decision_days) == len(return_days)` (`pipeline._check_alignment`), and the certified
convention is `return_days = decisions`. The campaign *run* therefore receives the covered grid as
both lists — the first decision day is not evaluated, which is what "the baseline-relative test
starts one day later" means. The **site's** decision grid is untouched: it is still the C5 fit's
1,371-day ledger reading, validated row-by-row against the published ledger and published in the
receipt's decision table, and no decision day is re-derived, re-dated or re-numbered. The deviation
travels in the record (§13.5). **The controller confirmed this reading**; no runner change was
wanted.

`phase1.benchmark` implements it: `declared_venue_baseline` returns a `DeclaredVenueBaseline`
carrying the artefact's items for the covered days, **the covered grid itself** and the dropped
days; it refuses with `BENCHMARK_GRID_MISMATCH` only when the artefact covers *no* day of the grid
(an empty grid cannot run) or a day is not a quoted date. The runner is never asked to trim: it
receives a series and a grid of equal length that already agree.

### 13.4 E-P2-5 — the tradeable set (the measurement first)

**Measurement** (a read-only census of the PB2 ledger `membership_log.jsonl.gz` over the locked
region `2020-01-01 … 2023-12-31`, and of the two PB1 archive manifests; every figure below is a
count of rows read, not an estimate):

| fact | value |
|---|---|
| ledger rows scanned / in region | 2,497,176 / 1,440,921 |
| ranked (published) rows | 129,174 |
| dropped rows, by primary reason | 1,311,747 (`below_min_observed_days` 867,544; `non_crypto_contract_type` 292,023; `not_perpetual_dated_delivery` 71,292; `below_median_daily_quote_volume` 35,466; `archive_settled_artifact` 23,307; `invalid_or_missing_metadata` 11,659; `incomplete_feature_window` 10,456) |
| decisions (1,371) / decision span | 2020-03-31 … 2023-12-31 |
| ranked instruments (the panel) | 209 |
| ever-eligible instruments | 166 |
| ranked but never eligible | 43 |
| largest ranked cross-section | 181 names (2023-12-28) |
| signed `lagged_rank > 50` rows | 68,773 (the gate publishes ranks beyond the top-50 cut) |

**Which set can be ranked/traded?** The evaluator's panel is built over `world.instrument_ids()`
(the daily bars ∪ the membership rows — the 209 ranked instruments, §4.3), and a proposal's `mask`
is a declared DSL expression that need not consult `eligible` at all. A ranked-but-never-eligible
instrument is therefore **rankable and holdable**, and `execution.day_funding_charges` charges only
the settlements the funding table carries: an instrument outside the table's span is charged a
**silent zero**. The tradeable set is the ranked union (209), not the eligible union (166).

**Read cost of the extension** (all monthly archives of the feed, as the build reads them today):
funding 9,883 archives / 8.56 MB for 166 symbols → 11,554 / 9.97 MB for 209 (+1,671 archives,
+1.41 MB, +16.9 %); mark 10,360 / 166.7 MB → 12,274 / 195.5 MB (+1,914 archives, +28.8 MB,
+18.5 %). The whole extension is +17.7 % archives and +17.2 % bytes on a build that already reads
20,243 archives — proportionate, so the ruling is implemented rather than escalated.

**Ruling implemented**: `build_settlement_tables` is fed `ledger_read.ranked_instruments`, so the
funding and mark tables cover every instrument the evaluator can rank or hold; an instrument with
no archive at all stays recorded in `instruments_without_archive` (never silently zeroed). §10 R5
is superseded by this section.

### 13.5 The campaign record's `limits` block

The P2 entry writes `record["limits"]` (built from the run's own facts, once) so the accepted
deviations travel with the campaign rather than in a document:

* **`terminated_instruments`** — E-P2-4, accepted: the M2 daily contract has no termination cell, so
  a delisted instrument's post-listing gap reads as `outage` (the world's own code for a gap inside
  the panel); a termination marker is a C3 table-contract change, not a P2 edit.
* **`measured_slice`** — E-P2-6, accepted: `value=None` with the reason that no real build has been
  executed yet ([G p.32]'s slice measurement); the first `--mode campaign` run prints its measured
  wall clock beside the counts. None is invented.
* **`execution_terms`** — E-P2-7, accepted: the order sizing reads the certified evaluator's own
  declared constants (`world.terms`, `_instruments`: lot step `1/1000`, tick `1/100`, minimum
  notional `10`, an 8-hour funding interval) rather than venue metadata, which the M2 tables do not
  carry; the deviation is bounded by one lot step per order and changing it is a recertification
  matter. The values are **read from the loaded world**, never restated as literals here.
* **`baseline_grid`** — §13.3's deviation: the covered grid's length, the dropped days and the
  reason, read from the same block the record's `baseline.grid` carries (one source, no drift).
  With no declared baseline the field is `None` with a reason (the in-world series covers the
  campaign's own grid), never a zero.

### 13.6 The printed cost bound prices the re-ask caps

The live-proposer/critic resilience package (merged as `2c670ea`) introduced the bounded re-ask on
both roles: a response the parser refuses with `RESPONSE_MALFORMED` / `CRITIC_CHECK_MISSING` is
re-asked up to `MAX_PROPOSER_ATTEMPTS` / `MAX_CRITIC_ATTEMPTS` calls, each attempt its own billed
call. The P2 plan printed before that merge priced **one** call per role, which made its "upper
bound" a floor. It now prices the caps, imported rather than restated:

* `proposer` line: `calls=PROPOSER_ATTEMPTS` (`= MAX_PROPOSER_ATTEMPTS`), in the priced and the
  unpriced (`PRICE_TABLE` miss) variants alike;
* the pre-call plan's `critic` line: `calls = search.hypotheses_max × CRITIC_ATTEMPTS` (the ceiling
  on reviews [G p.28] declares, times the critic's cap);
* every per-review line `_LoggedCritic` prints: `calls=CRITIC_ATTEMPTS`.

The **recorded** cost was already exact (`LlmProposer.last_recording` + `CriticLedger` sum every
attempt); only the pre-call printed bound changed, and `COST_ASSUMPTION` now names the caps beside
the byte-bound. `--mode campaign`'s first printed line names them too. The tests pin the arithmetic
and its purpose: `test_propose_evaluate_screen_end_to_end` reads the printed call counts off the
plan, and `test_the_printed_bound_covers_a_reasked_critique` drives a scripted malformed critique
(the stub provider), asserts the re-ask really happened (three provider calls for one proposal) and
that the measured cost still sits under the sum of the printed bounds.

### 13.7 The digest-mismatch tamper is chosen, not picked

The fixture's input set writes eighteen archives under hash-named snapshot directories, and
`rglob` returns them in no stable order across processes. The digest-mismatch test therefore
**chooses** its tamper from the declared manifest (an eligible symbol's feed entry) instead of
picking the first archive it finds: an archive the builder never reads would make the refusal
invisible (`DID NOT RAISE`), which is exactly the flake the pre-ruling tree could produce. The
companion test tampers the funding and the mark archive of an eligible symbol as well, so all three
read paths are pinned by construction rather than by directory order.

### 13.8 E-P2-2 — Phase 1's own declared seed block

**Ruling.** A Phase-1 campaign declares the third block value `phase1`. PD39's seed-manifest
identity belongs to the 0C blocks (the frozen manifest proves `calibration` and `certification`
seeds and holds no Phase-1 seed), so a real campaign must not label itself with either.

`campaigns.runner` now declares:

* `PHASE1 = "phase1"` — Phase 1's own block;
* `DECLARED_SEED_BLOCKS = (calibration, certification, phase1)` — the values legal **without** a
  seed manifest, which is exactly the Phase-1 case;
* the guard reads: with a manifest, the seed is proved against it (`unused_seed_probe(…,
  expects=expected_block)`), and only **without** one is the declared set admitted — so `phase1`
  with a manifest refuses (`SEED_MANIFEST_MISMATCH`: no seed of the manifest belongs to that block),
  and the two 0C blocks without a manifest behave exactly as before.

**The record states it.** `record["seed_block"]` (written by the runner, beside its other blocks)
carries `{block, seed, provenance, manifest_id, manifest_frozen_at, manifest_null_reason}`:
`provenance` is `manifest_verified` when a manifest proved the seed (with the manifest's id and
freeze instant) and `declared` otherwise, where the manifest fields are `None` with
`no_seed_manifest_was_passed` — there is no manifest identity for Phase 1, and the record says so
rather than implying one. The CLI admits the three values (`--expected-block`, argparse choices) and
prints the block in `--mode campaign`; the **dry run** declares `phase1` too (it is a P2 campaign
path and has no 0C manifest to be named by), and an unknown value still refuses, naming all three.

Tests: `test_p2_campaign.py::test_phase1_is_the_declared_block_and_the_record_says_so`,
`::test_an_unknown_block_refuses`, `::test_the_two_0c_blocks_without_a_manifest_behave_as_today`,
`::test_phase1_is_not_a_claim_a_seed_manifest_can_verify` (with the manifest-verified control), and
`test_p2_cli.py::test_the_cli_admits_the_three_declared_blocks`.

### 13.9 The campaign record is an artifact, and the campaign branch explains itself

The first real campaign (P1-REAL-0001, 2026-10-16) exposed an evidence gap on the operator's surface:
the dry run printed the pipeline's counts and the campaign branch did not, the record was never
written anywhere, and "zero evaluations" arrived with **no visible reason**. Three additions close it
(the acceptances are §11's rows and `test_p2_cli.py::test_the_campaign_branch_prints_the_counts_and_persists_the_record`):

* **the record is persisted** by the entry, through `write_campaign_record(record, directory=…)` and
  `campaign_directory(site.root)`: the real layout writes
  `data/reports/phase1/<campaign_id>/record.json` **beside** `world/` (the campaign directory is the
  world root's parent; a fixture-scale site keeps its tables in its root, so the record sits with
  them). The bytes are the record's canonical JSON — **exactly** the bytes the printed SHA-256 is
  taken over — and `P2CampaignResult` carries `record_path`/`record_sha256` so the CLI prints the
  value it wrote rather than recomputing one. The Phase-1 evidence artifact is therefore the
  **world + the record + the registry receipt**; the record names its `world_root` and the tables'
  hash, so the three cross-reference. (The receipt's own `release_ids` stay the five release tables;
  the record joins them by the world hash and the campaign id.)
* **the counts line is printed by both branches** (`_counts_line`, one shape): proposals, duplicates,
  distinct specifications, evaluations completed/failed, feasibility rejections, the unique-evaluation
  count, `reached_primary_test` and `R_b`.
* **the reason behind the counts is printed too**: `_critic_line` (the [G p.28] propose-stage filter's
  `reviewed`/`accepted`/`refused` and its per-check refusal counts — the gate that runs *before* the
  pipeline, so an all-refused round is why a campaign can show zero evaluations) and `_exits_line`
  (the record's `pipeline_exits`: every proposal classified **once**, by `stage:code`, from the
  pipeline's own outcomes — `compile_refused:<DslError>`, `duplicate:…`, `pre_evaluation_refused:…`
  (the C6-R10 field-availability check), `evaluation_failed:<Exception>`, `feasibility_screen:<code>`,
  `cost_screen:<code>`, `neighborhood_screen:<code>`, `kept:frozen_for_validation` /
  `kept:reached_the_primary_test`). The map sums to the proposal count, it is written into the record
  (so the artifact carries it, not only the console), and an empty map means the pipeline received
  nothing — which the critic line then explains.

### 13.10 The neighborhood's own evaluations reach the registry

Writing §13.9's end-to-end test surfaced a second, older defect of this package — one the re-run
would have hit. `record_campaign_trials` walked `execution.candidates` (one per **proposal**), but
PD52's neighborhood variants are distinct executable specifications the pipeline *also* authorizes
against the budget and evaluates: they joined the runner's `unique_evaluations_used` (and C1's
authorizations) without any attempt row or return array. The entry's own PD36 check therefore
**refused** any campaign that formed a neighborhood — after the campaign had run. The fix, [G p.26]
("give every distinct executable specification a trial_id and canonical hash"; store the evaluated
candidates' returns):

* `campaigns.pipeline` publishes what it ran: `CampaignExecution.neighborhood_trials`, one
  `NeighborhoodTrial` per variant that actually ran (its owner, slot index, source, canonical hash,
  and either its `EvaluationOutcome` or the refusal code) — captured where the pipeline already
  authorizes and evaluates the slots, no behaviour change for any existing caller (the field is
  additive and defaults to empty);
* `phase1.campaign` records them: one attempt row per ran variant
  (`<owner attempt>-N<slot index>`, `screened` with a return vector when it completed, `failed`
  without one when it raised) plus the two result arrays per completed variant.

The registry's `unique_evaluated_specifications` is then the runner's own count — PD36's headline N —
and `statistically_analyzable_trials` covers the variants' returns. Tests:
`test_p2_campaign.py::test_the_registry_records_the_neighborhoods_own_evaluations` (the counts'
identity, the row arithmetic and the arrays) and the CLI branch test above (its printed
`accounting.registry` block).

### 13.11 A held instrument the world stops pricing: the walk's class-8/9/10 readings

The first real evaluation of P1-REAL-0002 (2026-10-16) died **inside the account walk**:
`search/eval/account.py` built the day's carry leg as `Σ q · (fill_prices[name] − close_before)`
over every held name, and the name the book held that day was `binance_usdm:DASHUSDT`, a **delisted**
contract: its ranked rows stop mid-region, so its cell leaves the cross-section (no target, hence no
PD20/D83 fill price) while the position is still on the books — `KeyError`. Gate C never saw the
edge: every fixture instrument has a full tape, and a held name always carried a target there.

The reading is **already declared**, in the PB5 crypto books, and is reused verbatim rather than
invented (`_carry_marks`; `MissingReason.TERMINATED` exists for exactly this fact,
`search/dsl/errors.py:173-183`):

* **class 10 — the venue ENDED the instrument.** No row on the day and no row later: a delisted
  contract's record simply stops (the M2 daily contract carries no termination cell, §12 E-P2-4).
  The held position is **closed at its last observed close** — D52/D55's last-valid-close convention,
  as the PB5 books do it (`crypto/baselines/daily.py:82-84,135-140`: "the held positions CLOSED this
  day because the venue terminated their instrument … realized at that day's close … with no cost
  … and gone from the book afterwards"; `crypto/baselines/trend.py::held_mark:1054-1096` returns
  `terminated(<last day>)` when the day's month is strictly after the symbol's last archived period)
  — **realized with no cost** (a venue that stopped publishing produces no fill to charge: [G p.18]'s
  traded notional is zero), **gone from the book afterwards**, and **still attributed to the side it
  was held on** ([G p.20]'s "market direction cannot hide a failing leg", so the C3 oracle's
  `long_only_total + short_only_total = Σ gross_pnl` identity keeps holding).
* **class 8/9 — the instrument is live but today's row is not in the cross-section** (the mask or
  the score excluded it): a held position is marked at a **fresh, real observation**, never an old
  mark carried forward (D68), so the mark is today's own close — which is also the day's
  `closes_after` value, leaving the post-fill leg zero and the position held.
* **an acquisition hole — no row today and the tape continues**: there is nothing real to observe,
  so the walk refuses with the world's own reason code (`outage`); a data gap is never masked by a
  stale price. (The *unresolved* terminal — a holding the world does not price and that no rule
  resolves — is what `screen.py:187-201`'s `unresolved_terminal_positions` rejects; D130.)

The implementation keeps the walk's shape: `world.tape_has_ended` (the class-10 fact, read from the
daily table alone) plus **one** opening-price mapping per day — the fill price where a fill exists,
the class-8/9 close or the class-10 exit price otherwise — which the carry leg, the realized leg and
the side attribution all read, together with the day's **opening** book. Nothing else is
special-cased, and the day's own record publishes what happened
(`DayRecord.terminations`, `DayRecord.carry_mark_provenance`, read by the paper trail only; the
certified paths' bytes are unchanged — `tests/integration/test_c3_fixtures.py` and `make oracles`
are green, and the C3 oracle's side-attribution identity
(`long_only_total + short_only_total = Σ gross_pnl`, `test_c3_fixtures.py:720`) holds on the new edge
too). Tests: `test_p2_real_data_edges.py::test_a_delisted_instrument_is_closed_at_its_last_observed_close`,
`::test_a_live_instrument_dropped_by_the_cross_section_is_marked_at_the_days_close`,
`::test_a_termination_reads_the_last_day_the_venue_published` (both cut points),
`::test_a_hole_inside_the_tape_refuses_and_is_never_marked_from_a_stale_price` and
`::test_the_committed_fixture_world_terminates_nothing` — each driven over a copy of the committed C3
fixture world under `tmp_path`, with one instrument's tape cut exactly as a venue's record stops.

**The feasibility screen had to follow.** The crash had masked a second face of the same edge, found
and measured while pinning the fix: the screen's `unresolved_terminal_positions` check read
`DayRecord.pretrade_weights` — the previous day's targets, drifted — as a proxy for the book held.
On the day after a name that was *targeted while still covered* loses its tape, that name is still in
the drifted targets and the world no longer prices it, so the screen refused the whole candidate with
the [G p.29] reject **even though the walk had just resolved it** (class 10, recorded as
`terminated(<last day>)`), i.e. it called a resolved terminal "a terminal holding with no recovery
scenario" — the one thing D130 says is inert. The check now reads the day's own book
(`DayRecord.held_before`) and skips the day's recorded `terminations`; the reject then means exactly
what [G p.29] says. The change is provably inert on every certified path (a name in the drifted
targets that is unpriced today is either resolved — and now skipped — or the walk refuses before the
screen runs), and the full suite plus `make oracles` keep the fixtures byte-identical. Tests:
`test_p2_real_data_edges.py::test_a_resolved_termination_is_not_an_unresolved_terminal_to_the_screen`
(the measured shape, asserted) and `::test_the_screen_still_refuses_a_held_name_the_world_does_not_price`
(the reject keeps its teeth on a record that really carries the unresolved state).

### 13.12 An unexpected crash inside an evaluation is a recorded exit, never a process death

P1-REAL-0002's second failure mode: the `KeyError` above escaped `execute_campaign`, so the whole
campaign — the money already spent included — produced **no record and no reason**. [G p.26] is
explicit that a failed contribution is counted to the attempted-search accounting and **carries no
return vector**; the candidate is dropped and the campaign carries on. `campaigns/pipeline.py` now
catches `Exception` (after the typed `EvaluationError` branch, which keeps its own code) on all
three evaluation paths — the 1x trial, the PD42 2x/3x scenarios (where the crash turns into a
non-passing `CostOutcome` with the exception's name as its code, since a candidate with no 2x/3x
mean cannot be screened) and PD52's variant slots — records `unexpected:<ExceptionName>` in
`failure_reasons`, consumes the run's slot in `unique_hashes`, and appends the candidate with the
exception's name as its **reason code**. §13.9's machinery then surfaces it without a traceback: the
record's `pipeline_exits` names `evaluation_failed:KeyError` (or `evaluation_failed:<code>`), the
CLI's exits line prints it, and the next candidate is evaluated normally. The counters keep the
declared identity `attempted − failed == completed`. Tests:
`test_p2_real_data_edges.py::test_a_crash_inside_an_evaluation_is_a_recorded_exit_not_a_death` (a
fixture-scale campaign whose first `_evaluate` raises, with the other candidates still evaluated)
and `test_p2_campaign.py::test_a_crash_in_a_cost_scenario_is_a_recorded_refusal` (the PD42 scenario
path, where the synthetic panel is the only fixture that reaches the cost stage: the refused
candidate's `CostOutcome` carries the exception's name, `net_mean_2x`/`3x` are `None` rather than
invented, and the 1x mean is the candidate's own). The variant slots' own catch extends C6-R3's
existing ledger/runner accounting test, which now runs both shapes
(`tests/unit/campaigns/test_c6_runner.py::test_a_failed_neighborhood_evaluation_is_counted_by_the_ledger_and_the_runner[a_typed_refusal]`,
`[an_unexpected_crash]`): a failed variant is attempted-and-failed, consumes its slot, and keeps
the runner's unique-evaluation count equal to the ledger's authorizations either way.

### 13.13 P1-REAL-0003: what a failed evaluation is called, and what the walk does without a bar

The third real campaign reached the evaluator for the first time (2 proposals admitted, deduped,
authorized and attempted; the critics accepted 2 of 3) and ended in **two recorded evaluation
failures** — the machinery of §13.9/§13.12 working — followed by a PD36 refusal at the campaign's
own reconciliation. Two findings, one per side:

**The registry's count of a failed run.** Both attempts were written `proposed → invalid` and the
registry's `unique_evaluated_specifications` — *"distinct canonical hashes among the attempts that
were handed to the evaluator (they recorded a `running` transition)"* — read 0 against the runner's
2. `_state_sequence`/`_attempt_record` classified **any** candidate without an evaluation as the
pre-evaluation refusal, so an evaluation that *ran and raised* claimed no run at all: the attempt
ledger lost the fact that the specification consumed a ledger authorization, and the campaign's
headline N (PD36, read from the registry) could not be reconciled. The fix separates the two ways a
candidate ends with no evaluation — `_reached_the_evaluator` is true exactly when the pipeline did
not refuse it before `_authorize` (no feasibility outcome, or a passed one) — and such a candidate
now records `proposed → queued → running → failed` with `outcome="failed"`, exactly as the
neighborhood path already did and as §13.12's mapping declares. The reconciliation itself is
unchanged in kind but explicit: `require_registry_counts` compares the registry's attempt ledger
against the runner's attempted count (like for like — both count the failed runs), and it is the
check that catches a specification that ran unrecorded (§13.10's, now pinned by its own unit test).

**The walk without a fill bar.** Both candidates died of `MissingObservationError`; loading the
campaign's own panel and walking it through `evaluate_trial` with a trend candidate of the run's own
shape pinned the cell: `binance_usdm:LTCUSDT: no hourly bar opens at **2022-02-26**T01:00:00.000Z …
a fill cannot occur at the signal price` (reason `no_trade`, after ~23 min — the same wall the real
evaluations took). The measurement over the panel: **38 eligible (instrument, decision) cells carry
no fill bar, on exactly two days** — 2022-02-26 (18 names) and 2022-04-01 (20 names). The declared
rule for exactly this is the PB5 books': *"an order with no PD20 fill bar is unfilled, reason
`no_trade`"* (`crypto/baselines/daily.py` design section 6; PD24; `test_pb5_daily.py::
test_trend_carried_position_without_a_fill_bar_does_not_refuse` — *"the superseded `carry_into_fill`
raised and refused the whole run; the position now stands"*). The walk now follows it: a targeted
name with no fill bar produces **no order**, the position stands (a new position is never invented),
nothing is charged, and the day's record publishes `DayRecord.unfilled = ((name, "no_trade"), …)`.
The day's other names still trade — the campaign runs through the gap instead of dying on it.

Two further readings of the same family, both already declared in the books that ran this panel and
both now applied to the walk's **held** marks (`WorldTables.held_mark_at_day`, the M2-table twin of
`trend.py::held_mark`, routed through `_carry_marks`, `_closed_values` and `_pretrade_weights`):

* **class 8 — an incomplete day** (fewer than 24 hourly slots, a positive close): the held position
  marks at that day's **own** published close — the last hour that traded is a fresh, real
  observation, and PD23's complete-day rule governs signals, fills and eligibility, never this mark
  (`pb5_design.md` §12) — with the books' provenance `incomplete_day_last_close(hours=…,reason=…)`.
  Measured exposure in this panel: **218 such cells**, 197 inside the campaign's span, 206
  instruments (163 ever eligible).
* **class 9 — a row-less day of a month the instrument's own archive carries** (the venue omits
  hours without trades; `pb2_design.md` §8, `pb5_design.md` §13): the mark is **unchanged** — the
  prior observation — the day's contribution is exactly zero, and the provenance is
  `venue_no_trade_day(prior_mark=<day>)`. A row-less day of a month the archive does **not** carry
  stays an **acquisition hole** and refuses (never a stale mark), and a tape with no later row is
  class 10 as before. All three cases are pinned on one small world in
  `tests/unit/search/test_c3_eval_units.py::test_the_held_mark_reads_the_books_own_three_cases`.

**The exit evidence.** `pipeline_exits` names the class; the record (and the CLI's new
`evaluation failures` line, and `P2CampaignResult.as_mapping`) now carries `evaluation_failures`:
one row per failed evaluation with its `code` and the exception's own **message**, which for a
missing observation names the instrument and the day. The 0003 record could say only
`evaluation_failed:MissingObservationError: 2`, and the site had to be reloaded and re-walked to
learn what was missing — the PB5 books' skip receipts are the precedent for naming it in the
artifact.

**A data finding (for the data channel, not this codebase).** The 2022-02-26 cell is not a venue
hole: the PB1 klines manifest's single `LTCUSDT`-`2022-02` entry declares a **stale snapshot** —
600 rows, `last_close_time_utc = 2022-02-25T23:59:59.999Z` — while a complete `2022-02` archive
(673 rows, every hour of 2022-02-26 present) sits in `data/raw/binance/` under a snapshot the
manifest does not name. Measured over the manifest's 24,597 monthly entries: **184 `um_klines`
snapshots are short of their own month's end** (52 of them in 2022-02 alone), which is what makes
both the missing fill bars and the row-less tails of those months. The walk's new readings make the
campaign runnable through them and record exactly what happened; a refreshed/backfilled PB1
manifest (the D135 class-13 "backfill FIRST" precedent) would remove the cells themselves.

### 13.14 P1-REAL-0004: the terminal close reads the class-8 observation

The fourth real campaign (RC=0, registry reconciled 2 == 2, the receipt and the record persisted)
still carried one recorded evaluation failure, and it is the same family: both candidates held
`binance_usdm:YFIIUSDT` when its tape ended and the walk refused with *"held on 2022-04-13 and the
venue's tape carries no observation at all … the terminal position has no last close to be realized
at"*. Read-only measurement of the campaign's own panel and the same code path:

* YFIIUSDT's last daily row is **2022-04-12 with 10 of 24 hours and a published non-zero close**
  (the panel carries no row after it, no hourly bar after 2022-04-12T01:00, and the membership
  ledger's last row is the 2022-04-01 decision);
* so `tape_has_ended` was true (class 10) and the terminal read was
  `newest_bar_before` — the **strict, signal-grade** read, which refuses an unusable bar. That is
  the defect: the class-10 close must go through the books' own reader for the last observation,
  `crypto/baselines/trend.py::_prior_mark`, which accepts any row with a positive close and at
  least one traded hour — **class 8's fresh, real observation** — and refuses only when there is no
  traded close at all (`pb5_design.md` §12/§14: closed at its last observed close, provenance
  `terminated(<last usable day>)`). `WorldTables.last_observation` now implements exactly that, and
  `_carry_marks`'s class-10 branch reads it.

The shape is not exotic: any candidate holding an instrument whose archive ends mid-month ends on
such a row, and a refusal there strands the candidate rather than closing it.

**The precedent, from the books' own record.** The PB5 `trend` book's `missing_data_decisions`
carries YFIIUSDT **598 times** — all `no_trade` (494) or `min_notional_after_rounding` (104), from
2020-12-03 to 2022-05-01, including **every day from 2022-04-13** (the day this walk refused on)
**through 2022-04-30 and the 2022-05-01 period boundary**. On this same tape the books therefore
recorded the gap as a run of no-trade days and closed the position at the **same last observed
close** (the incomplete 2022-04-12 row, read through `_prior_mark`), dating the class-10 closure at
the first day of the month after the last archived period. This walk's closure fires one day after
the tape's last row (2022-04-13): the M2 tables carry no archive-period cell, so "the venue's rows
stop" is the computable form of the same fact. Both readings mark and realize at the identical
close and charge nothing, so the equity path is the same and only the receipt dates differ.

**The YFIIUSDT tape end is the same stale-manifest artifact, one step worse.** The manifest's
`um_klines` coverage for YFIIUSDT stops at a **short 2022-04 snapshot** (226 rows,
`2022-04-03` … `2022-04-12T09:59:59.999Z`) and has **no entries at all** for 2022-05 or later,
while `data/raw/binance/` carries a complete `2022-04` (721 rows, the whole month) plus `2022-05`
(744), `2022-06` (721) and `2022-07` (272 rows: the venue's YFIIUSDT tape really ends
2022-07-12T06:00) under snapshot ids the manifest never names. So the panel's tape ends three
months early, on an incomplete day. The code now handles that shape by the declared rule; the
months themselves are the data channel's (the D135 class-13 refresh).

### 13.15 The evaluation pool: the walks go wide, the ledger stays ordered (E-P2-8)

**The serial-forcing condition, found and quoted.** The C6 build's phase driver parallelizes whole
campaigns through a fork pool, and it forces the serial path whenever a registry is open
(`src/aiquant/campaigns/phases.py:445-455`):

```python
    if registry is None and cap > 1 and len(tasks) > 1:
        return (tuple(map_declared(_worker, tuple(tasks), workers=workers).results), cap, None)
    reason = (
        "registry_open_no_worker_touches_the_registry"
        if registry is not None
        else ("worker_cap_is_one" if cap <= 1 else "a_single_task_has_no_pool")
    )
```

with `parallel.py`'s rule 1 behind it: *"A worker never writes to the registry: registry writes stay
in the parent, in deterministic order."* That reason is **fundamental at the campaign
granularity** — a whole `run_campaign` in a worker would authorize, record and write arrays from a
forked child — and it stays exactly where it is (`test_c6_runner.py:604` still pins it). It is
**not** fundamental at the *evaluation* granularity, and that is where the P2 wall lives: a real
campaign is a handful of ~25-minute pure walks (the 1,370-day exact-Fraction account walk) and one
process runs them one after another.

**The design: authorize in the parent, fork the walk, record in the parent.** `execute_campaign`
now runs each stage as *prepare → batch → consume*:

* the **preparation** walks the proposals (or slots) in declared order and does every ledger-side
  decision there — compile, the digest dedup, the C6-R10 field check, then `_authorize` — so the
  budget's authorizations and the attempt ledger's order are exactly the serial ones;
* the **batch** (`_evaluate_batch`) hands the prepared `(program, multiplier)` items to
  `parallel.map_declared`, whose fork pool inherits the loaded world **once per campaign**
  (copy-on-write: the world is never pickled per item and never reloaded per candidate) and returns
  the results in declared order. The worker function (`_evaluation_worker`) is module-level, pure,
  and touches no ledger, budget, registry or file; a raised evaluation travels back as data
  (`_FailedEvaluation`, carrying the class's name, its message and whether it is a typed
  `EvaluationError`), so one bad walk never loses its batch and §13.12's recorded-exit semantics
  survive verbatim — typed refusals keep their own code, unexpected crashes keep
  `unexpected:<Name>`, the cost stage treats both as unexpected, and the counters keep
  `attempted − failed == completed`;
* the **consume** pass applies the screens, the counters and the outcome construction in declared
  order, with the candidate list addressed by the proposal's own index, so the candidates, the exit
  map, the pass rates and the registry rows keep the declared order even when a later round
  evaluates a repeat of a failed specification.

The same shape covers the PD42 2x/3x scenarios (one batch over the feasibility-passing candidates)
and PD52's variant slots (one batch per survivor, deduped by canonical hash). A campaign that
carries a `FeatureCache` stays serial (`a_feature_cache_is_parent_state`): a forked child would
copy the cache, not share it, so its hits would stop being hits. The run reports the parallelism it
**actually used** — `CampaignExecution.workers/workers_reason` (+ the derived `workers_mode`, one
shape with the C6 phases) — and the record publishes it (`record["workers"]`: workers, mode, reason
and the `MAX_WORKERS` cap), so a run never claims workers it did not use. The CLI carries
`--workers` for both campaign modes with the declared default **4** (`DEFAULT_WORKERS`, E-P2-8:
four walks in flight inside the host-local cap of 8).

**The proof.** `test_p2_campaign.py::test_the_evaluation_pool_is_byte_identical_to_serial` runs the
same fixture-scale campaign (the panel-backed site, where candidates really evaluate and form
neighborhoods) at `workers=1` and `workers=4` with a registry and array roots and asserts: the
record is identical in every field **except** its declared `workers` block (which must differ — a
record claiming workers it did not use would be worse); the registry's rows are identical (attempt
rows, their lifecycle events **in the order the parent wrote them**, the specification rows, the
result-array pointers and the counts); the counts and the budget authorizations are identical; and
every return array is the same bytes under the same attempt/trial identity.
`::test_the_evaluation_pool_is_deterministic_at_four_workers` runs the same width twice and gets
one record digest; `::test_a_worker_crash_is_that_candidates_recorded_failure` pins the isolation
through the pool (the failing specification is pinned by the digest a serial baseline discovers, so
the crash is one candidate's, not every worker's).

**The measurement.** **Measured on the campaign's own panel** (read-only, /tmp harness; the machine also ran P1-REAL-0005 and a parallel profile, so these are conservative): the four walks of a 90-day slice took **181.4 s serially and 48.1 s on four workers — a 3.77× speedup** — with identical results; the per-walk rate is 45.3 s at 90 days, i.e. **~690 s for a full 1,370-day walk**. A real campaign is 6-8 such walks; serial that is ~70-90 min of walks **per campaign**, on top of the shared setup below, and the pool takes it to ~1/4 of that (the tail is one walk: 9 walks / 4 workers = 3 rounds ≈ 35 min).

### 13.17 The packet's exact-text rule counts the length, never rendering it first

Profiling one real-panel evaluation (§13.16) surfaced a **hard failure**, not a slow path:
`evaluate_trial` on a completed 1,370-day walk raised

```
ValueError: Exceeds the limit (4300 digits) for integer string conversion
  src/aiquant/runs/numbers.py:82 in fraction_text -> f"{value.numerator}/{value.denominator}"
  src/aiquant/search/eval/packet.py:191 in _fraction_fields -> text = fraction_text(value)
```

The packet's >200-character rule (D136/D137's rule: exact text while it fits, a digest form above)
was implemented as *render the whole text, then measure it* — and the render is exactly what cannot
happen once a value's numerator or denominator passes CPython's int-to-str guard. A real campaign's
completed walk produces such values (compounded exact-Fraction equity), so every candidate that
would have finished died in the packet step; the pipeline's §13.12 catch records it as
`unexpected:ValueError` rather than crashing the campaign, which is how it would have appeared in
P1-REAL-0005.

The fix uses the project's own declared technique (`runs/numbers.py`, the D137 threshold's rule:
*"tested by bit-length bounds, never by text conversion"*): `_fraction_fields` now counts the length
with `exact_fraction_chars` (bit-length bounds, exact when they straddle the limit) and digests the
value with `fraction_sha256` — the **text digest** while the text is producible (byte-identical to
every value this function ever wrote, and to every certified fixture value) and the **documented
byte digest** (`fraction_bytes_sha256`) when it is not. No arithmetic changes and no certified byte
moves: the certified C3/C5 suites and the oracles pass unchanged, and the revert probe reproduces
the exact `ValueError` above. **The sweep** (the directive's step 2) found four sibling sites, all on the same evaluation →
array → registry-write path, all now routed through the class-7 conventions (`runs/numbers.py`,
reused, never re-implemented): the packet's ``_fraction_fields`` (the first failure), the
``TrialResult.content_mapping`` renderings (both the scalar `str(value)` calls and the five
per-series list comprehensions — `exact_text(..., max_fraction_chars=MAX_FRACTION_CHARS)`, the
class-7 threshold declared beside them), the packet's `day_record_text` (the day-by-day digest
text), and `WorldTables.injected_closes`'s `price_variant` label (`_factor_label`: the exact factor
while its text fits, the declared digest when it does not — a cache-key component must be
producible). The array columns (`stored_decimals`) were already safe: they render 15-significant
digit decimals.

**Tests with teeth.** `tests/unit/search/test_c3_eval_units.py::
test_a_huge_fraction_is_counted_and_digested_never_rendered` (the renderer: counted, digested,
never rendered; the revert probe reproduces the exact `ValueError`) and
`tests/unit/phase1/test_p2_real_data_edges.py::
test_an_evaluation_whose_equity_exceeds_the_int_str_guard_completes` — the **full path** on the
committed C3 fixture world with one day's closes injected by `10**5000` (the declared injection
machinery), where the equity reaches 5,023 characters: the evaluation completes, the huge fields
carry `{"fraction_sha256": …}` (re-derived by the test from the value's own documented byte
encoding), and the small fields keep the plain exact text (`starting_equity == "100000"`). Below
the threshold nothing moved: the certified C3/C5 suites, the registry suite and `make oracles` are
green, and the cold/warm cache and serial==parallel proofs of §13.15/§13.16 hold with the new
encoding.

### 13.16 The versioned panel cache: one world's panel, built once (E-P2-8)

The directive's binding order was *profile first*: the profile below is what decided what to cache,
and what **not** to claim. cProfile over a 300-day slice of the real panel (the campaign's own tables, a trend candidate of the run's shape) attributed **73% of the wall to `world.newest_bar_before`** (2,452.7 s of 3,369.7 s, 305,349 calls, each re-parsing bar timestamps through `parse_instant_text` — 252 million calls) — i.e. to the **decision panel's** per-(decision, asset) availability scan, not to the account walk; the walk's own functions (`run_account`/`_walk`, the DSL library) sat below it. That single measurement decided this section: the panel is the candidate-independent hot spot, and it is what is cached. (The same profile also caught the class-7 `ValueError` of §13.17 on the way out.)

What is cacheable is exactly the **candidate-independent** primitive: the decision panel
(`PanelBuild`) is a pure function of the loaded world — its rows, its day grid and its membership
link — and of the builder's conventions. Every candidate of a campaign, and every later campaign
**on the same world** (`world_hash=8071f31b…` across P1-REAL-0002/0003/0004), may reuse one build.
The walk itself is each candidate's own book and is not cacheable; nothing here claims otherwise.

`search/eval/panelcache.py` (new) implements the two layers under one versioned key:

* the **in-process** layer is a dictionary keyed by the key, so the parent builds the panel once per
  campaign and the fork pool inherits it copy-on-write — the same reason the workers inherit the
  world (§13.15);
* the **on-disk** layer is one JSON document per key under a declared cache directory
  (`--cache-dir`, default `<out-dir>/cache`), so a later campaign on the same world starts warm.

The key is [G p.32]'s: the cache **version** (`PANEL_CACHE_VERSION`, bumped whenever
the builder's conventions change; v1 at this section's writing, **v2** after the funding panel's
two columns — see §23) plus the **world's own digest**
(`WorldTables.cache_data_version()` = the release tables' R18 digest, with the explicit price
variant when the world is an injection), and the stored document carries its payload's SHA-256 over
the exact bytes. The values are written as **exact text** (`Fraction` strings, `bool`s, `Missing`
reason codes), never floats, so the class-7 exact-encoding discipline carries through.

The honesty rules are what the tests pin
(`test_p2_campaign.py::test_the_panel_cache_is_byte_identical_cold_and_warm`,
`::test_the_panel_cache_refuses_a_version_or_world_mismatch`):

* **a hit is byte-identical to a cold build** — three runs of the same fixture-scale campaign
  against one cache directory (cold, warm, and after tampering with the stored payload) produce
  records whose every field except the declared cache block is identical, identical registry rows,
  identical counts and identical return arrays;
* **a mismatch is a MISS that rebuilds**, with its reason recorded — a version, world-digest or
  payload-digest mismatch is never served stale (the tampered run records
  `panel_cache_payload_digest_mismatch` and rebuilds the same panel the cold run built);
* **the run publishes the provenance**: `record["cache"]` (version, world digest, keys, hits,
  misses, reasons, the directory, and the rule) and the CLI prints it, so a reader sees exactly
  what was reused — and the undeclared alternative (a silent reuse) does not exist.

**Measured cold vs warm** (same harness, the production `PanelCache`): the cold build of the world's panel took **1,438.0 s** and wrote one document; the warm read took **1.5 s** (a ~950× saving on the primitive) with identical frames; the on-disk document is `<key>.panel.json` under the cache directory. Projected onto a real campaign (3 evaluations observed at ~2 h in P1-REAL-0005): the panel was rebuilt inside **every** evaluation — ~24 min each — and is now built once per campaign and read by every later campaign on the same world; with the pool the walks ride on top at ~690 s each ÷ 4. The projected wall for a 2-candidate campaign (8 walk-units) is ~45-50 min cold and ~25 min warm, against ~4.7 h rebuilt-per-evaluation today.


## 14. The campaign's proposal rounds (E-P2-9): the driver loop, its stops and its record

**The finding.** C6-R15's ratified reading (`specs/c6_design.md:306`) is *"a round is one proposer
call"* and *"a driver that runs another round passes this instance and the campaign's selection
history accumulates"*; [G p.28]'s feedback fires only *"after the campaign budget is exhausted"*,
i.e. a campaign proposes until its budget or its stopping rules end it. `run_campaign` executes
exactly one round: the critic's cross-round state (`accepted_variants`, `represented_families`) and
the selection-history plumbing exist, but **the driver loop does not**, so every real campaign so
far proposed once (1-3 hypotheses) against a certified budget of 20 hypotheses / 1,000 unique
evaluations.

**The loop (the design delta).** One round is: **propose** (one proposer call, the *same* request
every round — no mid-campaign feedback, PD55/[G p.28]; the round-to-round variation is the model's
own sampling, D150, and each call's response hash is recorded, [G p.25]'s "model randomness
recorded") → the **critic reviews all of the round's proposals** against the round-start state →
the accepted proposals enter the existing pipeline (evaluate/screen, with the parent/worker
machinery of §13.15 unchanged) → the round closes → the critic instance advances through its own
`accept` (the campaign's selection history accumulates) → the next round. One campaign stays **one
campaign**: one registry campaign row, one receipt, one budget authority, one set of counters; the
rounds are internal and recorded (below).

**The stopping rules.** The frozen leaves are `proposer.stopping_rules`
(`specs/search_spec.yaml:521-523`, [G p.28]'s own wording): stop at the fixed budget or on an
infrastructure/data defect; stop a family when all its fixed variants fail the cost or feasibility
screen; reopening a family is a new campaign carrying its selection history. The driver implements
them as:

* **the budget stop** — the campaign stops before a round that would push its proposals past
  `search.hypotheses_max` (20) or its unique evaluations past `search.unique_evaluations_max`
  (1,000, the budget authority's own ceiling: the driver never authorizes a round it cannot pay
  for);
* **the family stop** — a family whose *fixed variants have all failed* the cost or feasibility
  screen (or the critic's checks) is **stopped**: the driver refuses any later proposal of that
  family with the recorded code `stopped_family_all_variants_failed` instead of evaluating it
  (re-proposal is the model's choice, and it cannot be asked not to; refusal is the driver's
  action), and the family is never re-evaluated in this campaign;
* **the no-progress stop (PROPOSED DEFAULT, this document; the frozen spec carries no such leaf)** —
  **K = 2 consecutive rounds with zero accepted-and-evaluable proposals** end the campaign with the
  recorded reason `no_progress_two_empty_rounds`. Rationale: the request is *identical* every
  round, so a second empty round is the model's own draw failing the same gates again; with the
  critic's `already_represented` check and the family stop both active, K = 2 bounds a genuinely
  stuck loop at two extra calls while never cutting a round that still makes progress. The value is
  a driver default (not a frozen leaf), carried by the entry's parameter and recorded per campaign;
  the controller may rule it differently and the record will show which rule stopped the campaign;
* an **infrastructure/data defect** (a refused world/manifest/registry state) stops the loop by
  raising, exactly as today.

**The record.** `record["rounds"]` carries the loop's own evidence —
`{"count": n, "stop_reason": …, "per_round": [{index, proposed, reviewed, accepted, refused,
rejected_per_check, evaluated, failed, screened, kept, repeated_specifications,
stopped_families}, …]}` — beside the existing counts, which become the **campaign totals** over
the rounds (the per-round `StageCounts` summed, the derived rates recomputed once), and the
existing `critic`/`exits`/`evaluation_failures` blocks read the campaign as a whole. The per-round
cost plan is printed before each round's proposer call (the pattern the campaign plan already uses:
[G p.29]'s licence to spend is priced before it is spent).

**Scope — the safety property.** The loop is a **new option**: `run_campaign(rounds=1)` is the
default and the one-round path is the existing code path, so every certified caller (the phases'
calibration/certification/power runs, `run_power`, every fixture C6 test) is byte-identical; the
phase-1 entry passes `rounds` explicitly. A test pins the default and the certified suites +
oracles prove the bytes.

## 15. Cross-campaign evaluation reuse: the registry's prior evaluations, and the input-identity guard

**The defect (measured on the real chain).** The Phase-1 campaign chain re-walked an identical
specification. In `data/registry.sqlite`, `trial_attempt` rows `P1-REAL-0006-A0001` and
`P1-REAL-0007-A0001` share the canonical hash `73dd25ad654d…`, both carry `return_vector = 1`, and
both recorded `evaluation_reused = 0`; the two campaigns' receipts carry **identical** snapshot
ids, release ids, `spec_sha256`, `world_id` and `world_hash`. The same compiled specification was
evaluated twice, in two campaigns, at the same inputs, producing (deterministically) the same
outcome — zero new evidence, and one specification counted twice toward attempted-N.

**The diagnosis.** `campaigns/pipeline.py` builds its `_Ledger(evaluated={}, …)` **per campaign**,
and the duplicate branch consults only that dict, so the registry's already-recorded evaluations
are invisible to a new campaign. The C1 schema already carries the cells (`evaluation_reused`,
`reuses_evaluation_of`, `inputs_changed`, `predecessor_canonical_hash` on `trial_attempt`) and the
downstream handling is already in place (`_state_sequence` → `("proposed", "duplicate")`,
`pipeline_exits` → `duplicate:reused_an_evaluated_specification`, exclusion from the survivors via
`duplicate_of is None`). Only the **seeding** was missing.

**The authority.** [G p.26]: *"Exact duplicates can reuse a cached evaluation, but every attempt
remains in the log"* and *"Failed compilation contributes to attempted-search accounting but has no
return vector; report attempt, unique evaluation and statistically analyzable trial counts
separately."* [G p.28]'s stopping rules: *"Reopening the family is a new campaign with inherited
selection history, not a fresh clean slate"* (the frozen leaf `proposer.stopping_rules`,
`specs/search_spec.yaml:521-523`). PD36's like-for-like accounting: the headline N is **unique
evaluated specifications** — so re-walking a known specification buys nothing and inflates the
attempted count a reader would take for evidence.

**The controller's ruling (recorded as given).** *Family-level selection history stays per-campaign
(a reopened family may propose new variants), while specification-level reuse carries across
campaigns at identical inputs — that is the "carrying its selection history" mechanism at the
resolution that matters (no evidence is re-bought).*

**The option (opt-in, explicit, recorded).** `run_campaign(..., reuse_prior_evaluations: bool =
False)` and, behind it, the phase-1 entry (`run_p2_campaign(..., reuse_prior_evaluations=False)`)
and the CLI (`--reuse-prior-evaluations`, off by default; `--mode campaign` only — the dry run opens
no registry and refuses the flag rather than ignoring it). The option and its memory are passed
**together**: a declaration with no memory refuses (`REUSE_PRIOR_EVALUATIONS_MISSING`) and a memory
with no declaration refuses — the option is never honoured silently and never dropped silently
(the `rounds`/`declared_baseline` pattern: the caller declares the campaign's shape).

**The semantics (one specification, one evaluation).** When the option is on and a compiled
proposal's canonical hash resolves to a prior evaluation:

* the candidate is recorded as a **duplicate** — outcome `duplicate`, `evaluation_reused = 1`,
  `reuses_evaluation_of = <prior trial id>`, `return_vector = 0`, state sequence
  `("proposed", "duplicate")` (`_state_sequence`/`_attempt_record`, `phase1/campaign.py`);
* **no walk runs and no evaluation budget is consumed** — the resolution happens in the **parent,
  before authorization and before any batch is dispatched** (workers still never touch the registry,
  `parallel.py`'s rule 1), so C1's ledger records no reservation for it and the ceiling is
  untouched;
* the candidate is **excluded from the survivors** (`duplicate_of is not None`) and therefore from
  the cost/neighborhood stages, the primary test and the promotion counts;
* the campaign's `duplicate_attempts` counts it and `distinct_specifications` does not — the
  registry's own `unique_evaluated_specifications` and the runner's `unique_evaluations_used` both
  stay zero for it, and PD36's reconciliation (registry == runner) is unchanged;
* the **within-campaign duplicate path is untouched** (same branch order, same counts, same
  `deferred` handling): cross-campaign seeding changes nothing inside a campaign.

**Where the resolution sits (and one named corner).** The reuse branch runs where the in-campaign
duplicate branch runs — first, before the C6-R10 field check and before authorization. For an
in-campaign duplicate that position is immaterial (a digest in the campaign's own ledger passed the
check to get there). For a cross-campaign reuse it means the reuse claim wins over a field check the
current code would refuse; this can only differ if `READABLE_FIELDS` is narrowed by a later code
change (a C6-R10 recertification matter), and the resolution still requires the prior attempt to
have run on this campaign's own tape — so the record says "this specification was evaluated at
these inputs", which is true and names where the evidence lives, rather than "this pipeline cannot
execute it". Keeping the resolution ahead of the field check also keeps the two duplicate paths
adjacent: one question, one place.

**Only successful evaluations seed.** A prior row must have `return_vector = 1` **and**
`evaluation_reused = 0`: a `failed` or `invalid` attempt stays re-tryable (P1-REAL-0005's class-7
failures were fixable exactly because a failure is not evidence — the second campaign re-draws and
walks them), and a prior `duplicate` is not a root (its own evaluation lives in the evaluated
attempt it points at, which carries the same canonical hash in this recording, so resolving by hash
resolves the chain's root). The **newest** matching attempt wins (`created_at_utc`, then
`attempt_id`): deterministic for a fixed registry, and the recorded target is the specification's
trial id (`_trial_id_of`), which every attempt of the hash shares.

**The input-identity guard.** Reuse is valid only when the prior attempt ran on **this campaign's
own inputs**. `RegistryPriorEvaluations` (the parent's resolver) compares the prior attempt's
`campaign_receipt` — `snapshot_ids_json`, `release_ids_json`, `spec_sha256`, and the decision
table's `world_id`/`world_hash` — against the campaign's own identity, computed as
`campaign_identity(site, spec, spec_path)`: the pinned sources, the five tables' release digests,
the spec's canonical hash, the world id and the world hash. The receipt is built **from** that
identity, so the recorded cells and the compared cells cannot drift. A prior receipt that is absent
or carries no readable world identity proves nothing and is a miss. The receipt's other cells (the
uv lock, the calendar version, the code commit) are not part of the identity: they name the software
and the recording, not the experiment — and the real 0006/0007 pair ran on different code commits
with the same inputs and the same specification. An identity mismatch means **evaluate fresh** (the
prior evaluation is not evidence for this tape); it is not a refusal.

**The record.** The campaign record gains a `reuse` block **only when the option is declared** (the
`rounds` block's precedent — a certified record's key set is unchanged, byte for byte):
`{"declared": true, "evaluations_reused": n, "reused": [{attempt_id, canonical_hash, trial_id,
prior_attempt_id, prior_campaign_id}, …], "reason": null}` — and on a run that reused nothing the
`reason` is `"no_proposal_matched_a_prior_evaluation_at_identical_inputs"` (one string, declared in
`campaigns/runner.py`; zero reuse carries its reason, never a bare 0), while the block names the
prior attempt and campaign that ran the walk, so a reader follows a reuse to its evidence without a
query.
The CLI prints the block (and only it) when the flag was declared; a declared flag whose record
carries no block refuses.

**Scope — what the option does not do.** It applies to the campaign's **proposals** (its draws).
PD52's neighborhood slots are the survivors' own study: the neighborhood screen needs each slot's
own mean in-process, so a slot is always evaluated unless this campaign already evaluated that
specification, and it is recorded as a neighborhood trial — never as a duplicate. A slot whose
digest a prior campaign evaluated may therefore be walked again inside a reuse-enabled campaign's
neighborhood stage (its candidate-side row, if that specification was also a proposal, still records
the reuse). Reading the registry's stored arrays back to serve the neighborhood instead is a
deliberate future change (the C1 pointer/checksum reader exists), not this package.

**Escalation (carried, not invented).** On an identity mismatch the new attempt's `inputs_changed`
and `predecessor_canonical_hash` stay **NULL**. The frozen C1 semantics cannot express the case:
`AttemptRecord` refuses `inputs_changed` without a retry predecessor (`trials.py`
`__post_init__`), `validate_retry` requires the predecessor to be in the `failed` state, and even
against a genuinely failed predecessor the declaration must equal `canonical_hash(retry) !=
canonical_hash(predecessor)` — while this case is *the same specification* re-drawn at different
inputs, so the hash comparison says "unchanged". The controller ruled: leave the columns NULL and
escalate the point rather than invent a semantics.

**Scope — the safety property.** `reuse_prior_evaluations` defaults to `False` and the certified
callers never pass it, so the C6 fixture campaign record (`41beacce…`) and the certification phase
records (`ebdfb193…`) stay byte-identical (the pins in `tests/unit/campaigns/test_c6_rounds.py`
re-verify them); `tests/unit/phase1/test_p2_reuse.py` proves the measured behaviours — the two-campaign
reuse with a counting evaluator (zero calls), the same-specification/different-tape refusal, the
failed-prior redraw, the budget authority's untouched counters, the serial == pool byte-identity
with the option on, the flag-only-when-on record, and the refusals.

## 16. The campaign-accounting package: the hard hypothesis ceiling, the declaration twin, the per-round counts, the runtime/cost actuals and the reuse misses

**What this section is.** The controller's package brief of 2026-10-16 (the E4 ruling, the D155 §(2)
commission, the D154 §(3) bundle, and the runtime/cost-actuals and reuse-miss obligations) closes the
campaign-accounting area in five parts. This section is the design of record for all five: it cites
[G pp.25, 28, 32], the E4 escalation it supersedes (`specs/p2_rounds_design.md` §3.1 and §10 E4),
D153 (the reuse ruling and the total-budget reading) and D155 (the declared-tunable binding and
§(2)'s "the neighborhood-slot twin is **NOT** acceptable as-is"). Every scope claim below is proved
by a named test; the certified byte-pins (`tests/unit/campaigns/test_c6_rounds.py`) re-verify.

### 16.1 The declared hypothesis ceiling is hard (E4's ruling; supersedes `p2_rounds_design.md` §3.1 and §10 E4)

**The finding.** `run_campaign`'s pre-round guard stopped only when a ceiling was *already* reached
(`specs/p2_rounds_design.md` §3.1), so a round's draw could push the campaign past
`search.hypotheses_max = 20` — `tests/unit/campaigns/test_c6_rounds.py` pinned 24 proposals against a
maximum of 20. Acceptable while draws were thin (2-3 proposals: the real chain, D152), it is a large
overshoot now that the proposer policy asks for fuller draws (D154 §(1)): [G p.25]'s "A
1,000-evaluation null campaign cannot certify a 100,000-evaluation real search. Match candidate
budgets, adaptive feedback and number of hypothesis families" forbids certifying at one budget and
searching at another, and [G p.28]'s "Use 20 hypothesis proposals … with a hard total ceiling" is a
declared ceiling, not a target.

**The ruling (the controller's; implemented as given).** *A campaign must never exceed the declared
hypothesis ceiling.* When a round's draw would exceed the remaining ceiling, the round **admits only
the first `remaining` proposals in the model's declared order**; the rest are **refused, recorded,
never evaluated**, with their own refusal code `hypothesis_ceiling_reached`, reconciling exactly
(`drawn = admitted + refused_by_ceiling`). The same rule applies to a `rounds=1` campaign.

**The reading of "refused, never truncated" ([G p.28], the parser's rule).** The *response* is still
parsed in full: the draw is the model's own and its size is what the record publishes. What the
campaign refuses is the **admission** of the tail — a typed refusal with a code, counted and
recorded, never a silent drop of a proposal (the distinction `p2_rounds_design.md` §3.1 named when
it invited this ruling).

**Where it sits.** In `rounds.admit_to_the_ceiling` (pure: the draw, the campaign's already-admitted
total, the ceiling), called by the driver on the re-identified draw **before the critic**: the critic
reviews exactly the admitted proposals, so `reviewed = admitted` and no review is spent on a proposal
the campaign cannot hold. A refusal is a *round* refusal, like the family stop: it carries no attempt
row and no registry state (the proposal never became the campaign's attempt) — its evidence is the
round row, the exits map and the campaign's own counts.

**The guard.** `rounds.budget_reached` now reads the **admitted** totals (the ceiling's own unit) and
keeps its position (before a round is authorized): the driver never makes a proposer call whose
admission capacity is already spent. The **evaluation** ceiling is not duplicated here: it stays hard
in the budget authority ([G p.28] "The scheduler refuses further evaluations when the budget is
exhausted"; `campaigns/budget.py`: C1's ledger reservation rule and the pure counter both refuse with
`BUDGET_CEILING_REACHED`, and C6-R3's like-for-like accounting makes the two counts agree). This
package adds no second evaluation-ceiling check; it proves the existing one with a test.

**The record (`campaigns/rounds.py`, `campaigns/runner.py`).** The per-round row gains `drawn`,
`admitted` and `refused_by_ceiling` (§16.3), its `rejected_per_check` carries the round's refusals
**by code** (the critic's checks plus the ceiling refusal when one fired), and the campaign's
`budget` block gains `hypothesis_proposals_drawn`, `hypothesis_proposals_admitted` and
`hypothesis_proposals_refused_by_ceiling` — **written exactly when a refusal fired**. The
unconditional form is not available: the certified fixture record's bytes are a pinned artifact
(`41beacce…`) and a new key would move them, while a record in which nothing was refused is exactly a
record in which `drawn == admitted` (the reconciliation is trivially satisfied and the campaign is
below its ceiling). `budget.hypothesis_proposals` keeps its documented meaning — the proposals that
**entered the pipeline** (`StageCounts.proposals`, `specs/lpr_design.md` §"the real chain",
`specs/p2_rounds_design.md` §6.4): the ceiling's own number is the admitted one, and a campaign that
reaches the ceiling says so with the three new keys rather than by redefining an existing one (the
real chain's readings — 0007's "2 proposals entering of 20" — stay true).

**The exits.** The refused proposals are classified once, in the campaign's own exit map
(`phase1.campaign.pipeline_exits`), under the stage `hypothesis_ceiling_refused` with the code
`hypothesis_ceiling_reached` — the map the operator reads to see *why* a proposal left, so a
truncated draw is visible without parsing the per-round rows. `CampaignExecution.ceiling_refused`
carries their attempt ids (the driver's own declaration), so the exit map and the round rows are
computed from one source.

### 16.2 The neighborhood slot's declaration twin fails closed (D155 §(2))

**The finding (verified three ways).** `_declaration_conflict` (`campaigns/pipeline.py`) guards the
**candidate** reuse paths (the direct and the deferred one), but the PD52 neighborhood path reuses a
walk's mean from `_Ledger.evaluated` with no declaration check — the code comment named it the
"unguarded twin". The three cases the brief names behave today as: (a) candidate/candidate — guarded;
(b) candidate/slot and (c) slot/slot — the mean is served from a differently-declared walk, silently,
and measurably: measured on the fixture planted world, a candidate's study was completed with the
**other** candidate's mean in its median (refusing a candidate on evidence that was not its own) and a
slot-slot collision **froze a candidate for validation** on evidence that included a walk produced
under a declaration it never stated. The ledger's `declarations` map is written for **proposal** walks
only, so the slot path had no declaration to compare against at all — `_Ledger.declarations` was
silently partial, and the candidate path's own lookup would have raised `KeyError` had a
slot-originated walk ever been reachable there (it is not, today: the candidate walks all happen in
the 1x stage and the rounds' pipelines each carry their own ledger, so a slot's walk is visible only
to the reuse gate — kept fail-closed anyway, because a reuse site must never serve an unproved value
if a future flow makes it reachable).

**The rule.** Wherever a mean or an outcome could be served from a differently-declared walk, the
pipeline **fails closed, exactly as `_declaration_conflict` does**: the reuse is refused visibly, the
refusal is recorded, and no value is ever served from a declaration the requester did not state.

**The fix.** One helper (`_reuse_conflict`) answers "may this digest's recorded walk be reused under
this declared table?" for every reuse site: the candidate's direct path, the candidate's deferred
path, and the slot path. A walk whose declaration was not recorded is **not** a match (the reuse
cannot be proved to be the requester's own, so it is refused, never guessed). Slot walks register
their declaration like proposal walks do (`_Ledger.declarations` covers every walked digest, under
the owner's table — the same table the slot's own walk would run under, per `_walk`), so the map is
total; the missing-declaration branch stays as a fail-closed guard (refused, never raised), because
a reuse site must never serve an unproved value if a future flow makes that state reachable.

**The refusal's shape (neighborhood).** A slot that collides with a differently-declared walk refuses
the **candidate's neighborhood study**: the study cannot be completed at the candidate's own
declaration, and dropping the slot silently would weaken the study ([G p.25]'s "Match candidate
budgets" cuts both ways: a screen is not silently reduced). The candidate carries a
`NeighborhoodOutcome` with `passed=False`, `code="declared_parameters_conflict"` and
`median_net_mean=None` (a refused study has no median — missing is never zero), it is counted in
`neighborhood_rejected`, and it lands in the exits as
`neighborhood_screen:declared_parameters_conflict` — the same code the candidate gate uses, one code
for one condition. **Nothing is authorized or walked for a refused study**: the guard runs in the
slot-preparation pass, before any `_authorize`, so a refusal leaves no dangling budget reservation
(C1's ledger counts authorizations, not intentions, and `pending` would hold the slot forever) and no
partial batch is walked.

### 16.3 The per-round hypothesis counts (D154 §(3), bundled)

The per-round row gains `drawn` (the draw the proposer returned for that round), `admitted` (what the
ceiling let in) and `refused_by_ceiling`; the round block (`record["rounds"]`) gains the campaign's
own totals of the three. The row is self-reconciling: `drawn == admitted + refused_by_ceiling`,
`proposed == drawn`, `reviewed == admitted`. The `rounds` block exists exactly when the campaign
declared more than one round (§14's E7 and `p2_rounds_design.md` §10 E7), so no certified record
moves; a `rounds=1` campaign's ceiling accounting is the `budget` block's (§16.1) and the exits'.

### 16.4 The runtime/cost actuals ([G p.25] "publish runtime and cost beside the error/power estimates"; [G p.32] "Measure evaluation seconds, memory peak, failed-job rate and model cost per campaign")

**The finding.** `record["runtime_cost"]` was always `null`: no caller passed it
(`campaigns/record.py`, `campaigns/runner.py`), and the per-round cost plan (calls, prompt bytes,
completion tokens, USD upper bounds) was only printed to stdout. [G p.25]'s *beside* is not satisfied
by a printed line: the artifact the decision cites carried no measurement.

**The design: measured terms, real path only, nothing invented.** `phase1.campaign.run_p2_campaign`
— the only path a real campaign takes — populates the block with values read from the run's own
objects:

| term | where it is measured |
|---|---|
| `campaign_seconds`, `per_round_seconds` | the **declared clock** (below): one read at each round's proposer call and one at the campaign's end; a round's seconds are the interval between its own call and the next round's (the last round ends at the campaign's end) |
| `panel_seconds` | around `PanelCache.load_or_build`: the [G p.32] candidate-independent primitive, built once per world (a cold build is minutes; a hit is ~0) |
| `model_calls.proposer` / `.critic` | the roles' own recordings: `call_count`, `prompt_bytes` (the exact prompts the roles built), `prompt_tokens`/`completion_tokens` (the providers' reported usage; the role's own reason when a provider reported none), `reattempts`, `refused_calls` |
| `usd_upper_bounds` | the printed plans' own numbers: each round's proposer bound (the plan's exact line) plus each review's critic bound, summed; the plan's own reason when a price is not declared |
| `model_cost_per_campaign` | the measured total (`_combined_cost`: the providers' reported usage priced by the declared table), the role's own reason when one is unknown |
| `evaluation_seconds` | a **timer on the evaluation batches** (`CampaignRequest.timer`, default `None`): read in the parent around each batch, so the fork pool's work is timed and a worker never reads a clock (the walk's determinism is untouched — the timer observes, it does not enter any computation) |
| `seconds_per_evaluation` | `evaluation_seconds / unique_evaluations_used` (exact `Decimal`), `null` + reason when either is missing |
| `failed_job_rate` | the counts' own ratio `evaluations_failed / evaluations_attempted` ([G p.32]; C6-R3's denominator), rendered as the house `"a/b"` string |
| `workers` | the run's own `workers_block` (count, mode, reason): how the measured time was produced — a wall time without the parallelism it ran under is uninterpretable ([G p.32] "cap concurrent workers"). It is read in the same call as the record's own `workers` block, so the two cannot drift |
| the panel cache | **not** duplicated into the block: the record's own `cache` block is the one source of the version, the world digest and the hits/misses ([G p.32]'s "cache shared primitives by versioned keys") — one measurement, one place |
| `memory_peak_mib`, `host_cost` | **not measured** by this path: `null` with an explicit reason (never a zero standing for unknown) |

**The clock.** `run_p2_campaign(..., clock: Callable[[], float] = time.monotonic)`: the wall-clock
measure is a **declared input**, not a hidden global (the repo's own pattern, `adapters/http.py`).
Two consequences, both intended: a measured record is reproducible *given its declared clock*, and
the certified/fixture paths (which pass no measurements: `runtime_cost` stays `None`) keep their byte
identity, which is what §14's scope guarantee and `p2_rounds_design.md` §6.8's determinism invariant
("same inputs … byte-identical records") state — that invariant is amended here to name the clock
among the inputs, and it holds literally again.

**Scope.** The block is written by the phase-1 entry only: `run_campaign`'s own `runtime_cost=None`
parameter (and every certified caller of it) is unchanged, so the C6 pins (`41beacce…`, `ebdfb193…`)
re-verify byte for byte; the key already existed as `null` in the record schema, so a Phase-1
record's key set is unchanged and only values appear. `docs/ui.md`'s "`runtime_cost: null` is a
missing measurement, not a zero" reading stays true for every record that carries none.

### 16.5 The reuse block's miss breakdown (D153 §(2); the reuse package's escalation)

**The finding.** With `--reuse-prior-evaluations` on and nothing reused, the record said zero with
the single reason `NO_PRIOR_EVALUATION_MATCHED`. That cannot distinguish *no prior attempt of this
specification exists* from *a prior attempt exists but ran at different inputs* — the two facts an
operator needs to tell "this is new ground" from "the tape moved" (D155 §(5): the refresh re-opens
every specification, which is exactly the second fact).

**The design.** `RegistryPriorEvaluations` keeps its `resolve(canonical_hash) -> PriorEvaluation |
None` protocol unchanged (the runner's `PriorEvaluations` protocol is not touched) and gains a
`misses()` accessor: the resolver already reads every attempt row of a hash to check the
input-identity guard, so it tallies the three reasons on the way —

* `no_prior_attempt_of_this_specification` — the registry's attempt ledger holds no row of this
  canonical hash;
* `prior_attempt_at_other_inputs` — rows exist, none whose campaign receipt matches this campaign's
  own identity (a different tape, spec hash or world): a **miss, not a refusal** (§15: a fresh
  evaluation is correct there);
* `prior_attempt_not_successfully_evaluated` — a row at these inputs exists but is not a seed
  (`return_vector = 0`, or a prior `duplicate` whose evaluation lives elsewhere): re-tryable, never
  re-bought.

**The record.** The phase-1 entry reads the accessor after the run into `record["reuse"]["misses"]`:
`{"resolutions", "reused", "no_prior_attempt_of_this_specification", "prior_attempt_at_other_inputs",
"prior_attempt_not_successfully_evaluated"}` with `resolutions == reused + the three miss counts`
(the reconciliation). `resolutions` counts **calls**, one per compiled specification the parent
asked about: a multi-round campaign asks once per round (each round's pipeline carries its own
ledger, `p2_rounds_design.md` §10 E1), while a repeat inside one round is answered from that round's
own ledger and never reaches the resolver. The block's existing `reason` stays for the zero-reuse
case; the breakdown explains it. The runner's own `reuse_block` is unchanged in shape, so a
`run_campaign` record (no phase-1 entry) keeps the block it always wrote.

**Not invented.** `inputs_changed` / `predecessor_canonical_hash` stay **NULL**: the frozen C1
semantics cannot express "the same specification re-drawn at different inputs" (§15's recorded
escalation, D153). The miss breakdown reports the fact in the campaign artifact; it does not force a
retry semantics into the registry.

### 16.6 Scope — the certified bytes and the tests this package moves

The certified pins (`tests/unit/campaigns/test_c6_rounds.py`: `CERTIFIED_FIXTURE_RECORD_SHA256`,
`CERTIFIED_PHASE_RECORDS_SHA256`, and the fixture's own `unique_evaluations_used`/`R_b` readings) are
re-verified unchanged: the fixture draws 12 < 20, so no ceiling refusal fires, and `run_campaign`'s
record path gains no key and no value there.

Tests moved on purpose, with their subject restated (never weakened):

* the 24-vs-20 reading in `test_the_family_stop_refuses_a_dead_family_and_never_reevaluates_it`
  becomes the ruling's own arithmetic — 20 admitted, 4 refused and recorded, the campaign ending with
  `fixed_budget_reached` after the round that filled the ceiling;
* the multi-round scenarios that want three rounds of twelve proposals **declare** a ceiling that can
  pay for them (the tests' subject is the loop, not the ceiling): the ceiling is a spec value, so the
  override goes through the real loader, exactly as the fixture-span overrides do;
* the phase-1 byte-identity runs (serial vs pool, cache cold/warm/tampered, the default-vs-explicit
  `rounds=1` pair) pass a **declared stub clock**, so their property — same inputs, byte-identical
  records — holds literally with measured terms in the record, and the block itself is asserted
  separately against the stub's arithmetic.

Every other part's scope claim is a named test: the ceiling (fixture and phase-1, `rounds=1` and
multi-round, the reconciliation, the exits), the declaration twin (candidate/candidate,
candidate/slot, slot/slot, the missing-declaration refusal and the still-reused same-declaration
duplicate), the per-round counts, the runtime/cost block against a stub clock and the printed plans,
and the three miss reasons end to end (a new specification, a moved tape, a failed prior attempt).

### 16.7 The parameter step is an exact-literal perturbation (PD52's declared grid; PD57's one construction)

**The finding (reproduced, on the real slot path).** `screen._with_parameter` built a declared
parameter step by appending `# parameter <name> = <value>` to the owner's **canonical text**. The
frozen grammar has no production for a comment line: `parse_unit` reads it as a block line with the
empty key and refuses the whole unit —

    UNRESTRICTED_CODE_EXECUTION at parse: unknown block key ''; the closed key set is
    ['strategy', 'score', 'mask', 'portfolio', 'gross_limit', 'decision', 'execution']

Measured on the fixture planted world with one declared parameter: the study declared **5** slots
(2 window steps, 2 parameter steps, 1 universe variant), recorded **3** evaluations, and both
parameter steps carried `canonical_hash = ""` with **no reason**. So for **any** candidate that
declares a parameter — the v5 prompt teaches one (`floor`) — the study's median was computed without
its parameter steps while `neighborhood_variant_slots` counted them, and the gap
(`neighborhood_variant_slots > neighborhood_evaluations`) had no published explanation. PD52's grid
is part of the frozen decision function (PD57: identically constructed in null campaigns,
calibration, certification and Phase 1), so this was a silent reduction of the declared study
exactly for the candidates that use a tunable, and [G p.29]'s "Choose neighborhoods before
evaluating them … Evaluate all members and keep their trials" was not satisfied by a slot that was
neither evaluated nor refused.

**The rule (the controller's).** Every declared slot of PD52's grid must be a **genuine, compilable
perturbation**, and a declared slot that has no walk must carry a **published refusal reason** in
the study's record: *declared slots = distinct walks + duplicates + refusals*, with nothing dropped
silently and nothing approximated.

**The construction: exact-literal substitution.** The step's source is the owner's own text with
every reference the program reads as the declared symbol replaced by the stepped value rendered as a
**literal the grammar accepts** (`dsl.grammar.literal_text`, the compiler's own renderer, so the
literal's canonical rendering is byte for byte the text the compiler would have written). The
declaration lines are kept unchanged and the replacement is a leaf-for-leaf rewrite of the owner's
own expression trees, so:

* the **evaluated program is the owner's program at that value**: the reference engine resolves a
  declared symbol to the declared exact rational and a literal to its own value "exactly where a
  numeric literal would" sit (T7's unit-polymorphic rule; `dsl.library.evaluate`), and
  `tests/unit/search/test_c3_declared_parameters.py::test_a_bound_symbol_and_its_literal_evaluate_identically`
  already pins the symbol/literal pair's evaluated equality;
* the **unit** is the position's own: T7 makes the literal adopt the sibling operand's unit, exactly
  as R20 anchored the symbol it replaces. Nothing is converted or guessed — the value is written
  where the symbol was and nothing else moves — and a value that cannot be written there is a
  refusal (below), never a conversion;
* the slot's **canonical text differs from the owner's** (a literal stands where a symbol stood), so
  a step never collides with its own owner's text: the accounting package's `_reuse_conflict` /
  `_declaration_conflict` gates and the C6-R17 interim identity question stay exactly where D155
  §(2) left them (§16.2).

The step is `screen.PARAMETER_VALUE_STEP = Fraction(1)` — PD52's "±1 step on each declared
parameter", the value the construction always carried (`step = Fraction(1)`, unchanged).

**Refusals — a code and a detail, never a guess.** Two cases are recorded refusals on the slot:

* **the value has no exact literal**: the declared value is not an exact rational (a float, a
  string). `literal_text` of the float's binary expansion is not the declared decimal, and the
  evaluator's own rule refuses a non-rational declaration rather than approximating it
  (`eval.evaluate._declared_parameters_of`), so no *exact* step exists → `parameter_value_not_exact`.
  (This branch is defensive today: `proposer.prompt.variant_from_mapping` already converts every
  declared value with `Fraction(str(value))`.)
* **the literal step is not a legal program**: the owner's text does not parse, or the substituted
  program is refused by the grammar / limits (a symbol in a position only an identifier may occupy,
  a type refusal) → the DSL's **own closed-list refusal code** and detail (e.g.
  `CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE`), never a silent drop and never a different program.

A symbol the program does not read is **not** a refusal: a name the declared field table carries
(R20: a field is never shadowed by a declared symbol) or a name no expression references is an inert
declaration, so the slot's text is the owner's own and the study records it as the duplicate it is
(C6-R4: the slots are counted over declared slots while the evaluations actually run are deduplicated
by canonical hash).

**The record.** `NeighborhoodSlot` gains `refused_code` and `refused_detail`; `NeighborhoodOutcome`
publishes the reconciliation — `variant_slots == evaluations_run + deduplicated_slots +
refused_slots`, where `deduplicated_slots` are the slots whose hash repeats an earlier slot of the
same study (C6-R4's counting) and `refused_slots` are the slots carrying a reason code — so every
declared slot carries **either its walk (its own, a `duplicate_of` link to one, or a
differently-written walk of the same canonical text reused under the requester's own declaration,
§16.2) or an explicit refusal reason**, and `neighborhood_variant_slots >
neighborhood_evaluations` is explained by the study's own record. A study **refused before it ran**
(§16.2) keeps its contract: `median_net_mean` is `None` exactly there, and the study-level code
names the refusal. The campaign record's `neighborhood_study` block is unchanged in shape
(`neighborhood_variant_slots`, `neighborhood_evaluations`, `rejected`): no new record key is
invented, so the certified bytes stay where they are.

**Scope.** Every certified path declares no parameter (`campaigns/proposer.py`'s scripted families:
`declared_parameters=()`), so no certified campaign contains a parameter step: the certified pins
(`41beacce…`, `ebdfb193…`) and the hand fixture's own declared readings (7 declared slots → 6
distinct evaluations, checked by its oracle) re-verify byte for byte. PD52's slot **order** and
**count** are unchanged (window steps, then one below/above pair per declared parameter, then the
universe variant), so a parameterized candidate's `variant_slots` is the same number it always was —
its slots now walk. Named tests: the parameterized study's slots compile, walk and enter the median
(`test_c6_parameter_step.py`), the stepped literal is the declared value ± the step exactly (an
integer and a decimal case, against the compiler's own rendering of the hand-written literal), the
refusal shapes with their codes and the still-running study, the reconciliation, the no-parameter
regression and the certified-digest re-verification.

## 17. The real panel's bars read the venue's daily archives where the monthly archives are short (the P1-REAL-0008 blocker)

**What this section is.** The controller's package brief of 2026-10-16, part 1: the search's measured
blocker. Every evaluated candidate of P1-REAL-0006/0007/0008 (6 of 6) was refused by the declared
feasibility screen `unresolved_terminal_positions` ([G p.29], `screen.feasibility_screen`), and the
cause is a **tape defect on disk that the PB1 refresh already fixed**: the venue's `um_klines`
monthly archives for 2022-02 and 2022-04 are short of days the venue itself publishes as daily
files, while the panel's bar builder read the monthly archives only. This section records the ruling,
the union construction, the identity move it forces, and the scope proof. It cites [G p.7] (missing
is never zero; a correction is a new version, never a silent rebind), [G p.21] ("Begin discovery only
when its audited universe exists") and D155 §(5)/D158 — **the staging ruling this deliberately
supersedes for the real path, and only for it**.

### 17.1 The verified blocker (measured, read-only, on this checkout)

| fact | value |
|---|---|
| live manifest the site read (`data/reports/pb5/inputs/klines_manifest.json`) | sha256 `4bc5cee3136b917129a328802715c7739376eb0a08c1d907cb63486c9b78464c`, 32,813 entries (24,411 monthly `um_klines` + 8,216 daily + 186 `spot_klines`) |
| merged manifest the PB1 backfill produced (`data/reports/pb1/census/staged/pb5_inputs_klines_manifest_with_backfill.json`) | sha256 `b466046c4a660414c818aae4830e08e6517025d83c0241578f64b76fd6972a5d`, 38,641 entries (24,411 monthly + **14,044 daily** + 186 `spot_klines`) |
| backfill pass manifest (`data/reports/pb1/backfill/archive_manifest.json`) | sha256 `3ab4ac64f4e444d8befa9813e18b0797f3c50efa99b5a319c7dc948ee53871ec`, 5,828 daily entries over **87 distinct days** (5,505 downloaded + 323 already present, its own `measurement`), every entry checksum-verified |
| 2022-02 monthly coverage | **50 of the 153** monthly `2022-02` entries end `2022-02-25T23:59:59.999Z` (101 end 02-28; 2 end earlier still); the venue's daily `2022-02-26` files (49 symbols) are in the merged manifest and absent from the live one |
| 2022-04 monthly coverage | **51 of the 160** monthly `2022-04` entries start `2022-04-03T00:00:00.000Z` (103 start 04-01; 2 start 04-01T03:00); the daily `2022-04-01` files (50 symbols) are in the merged manifest and absent from the live one |
| eligible-but-unpriced instrument-days in the 0008 world (its own `world/bars_daily.csv` against the PB2 log's eligible sets, restricted to the panel's 1,371 decision days) | **38**, on exactly two decision days: 2022-02-26 (18 names) and 2022-04-01 (20 names) |
| every one of those names | has a checksum-verified daily archive in the merged manifest and its bytes under `data/raw/binance/<snapshot_id>/` |

The refusal is the screen's own: a position `held_before` on a day the world prices no bar — a
held instrument with **no `bars_daily` row at all** (`world.daily_bar(...) is None`, `screen.py`)
— is `unresolved_terminal_positions`, and the delivered world made that true for 38 instrument-days
that the venue's own tape prices. The live manifest's own daily entries (8,216) do not cover those
days: the backfill's 5,828 entries are precisely the hole-filling days, and D155 §(5) kept them
staged because the reader then ignored daily entries anyway. **The reader change is this package.**

### 17.2 The union construction (the monthly archive wins; a daily entry fills only what the monthly coverage lacks)

**The rule.** The real panel's bars are built from the **merged manifest's `um_klines` entries of
both kinds**: `read_klines_manifest(..., include_daily=True)` projects the monthly and the daily
entries, each carrying its own `period_kind`, and `site.build_bar_tables` merges their **hourly
rows per instrument by the row's own `open_time`**, with the monthly rows taking precedence:

* the union is a **row-level set union keyed by `open_time_ms`**, not a file-level preference: a
  monthly archive that carries an hour the daily file also carries wins that hour, and a daily file
  fills exactly the hours the monthly coverage lacks (the requirement's precedence, and the only
  reading that uses the venue's own truth without inventing a merge);
* it is **deterministic and independent of file order**: the selected entries are sorted by
  `(period_kind rank, period, snapshot_id)` before any read and the merge is `setdefault` on that
  sorted sequence, so the monthly rows are laid down first and a re-ordered manifest produces the
  same rows, the same bars and the same tables;
* the derived bar, its usability and its reason codes are `universe_audit.daily_bars_for_rows`'s own
  PD2/PD23 rules, unchanged: a day is usable iff it carries 24/24 hours and a positive close, a
  zero-quote-volume day is `no_trade`, an incomplete day is `outage` ([G p.7]: never a zero);
* a missing day stays missing. The union **never fabricates** a bar: a day no entry covers produces
  no row (the span-day refusal of §8 is unchanged), and the non-positive-close/`schema_error`
  handling is untouched.

**Sources.** The site's `PanelSources.klines_manifest` now points at the **merged** staged artifact
(`phase1/cli.py::DEFAULT_KLINES_MANIFEST`; a path, never a pin inside the module), and the panel
reads it through the C5 fit's own reader with daily entries included. The **raw archives** are the
same raw zone (the backfill wrote the venue's daily zips into it; each is re-hashed against its
manifest `sha256` before it is parsed, exactly as the monthly ones are).

**The certified/null worlds are not touched, and it is provable rather than asserted.** The
synthetic worlds (C5/C6, the fixture worlds, the dry run) never read a PB1 manifest: the site's
synthetic input set is generated per test (`synthetic_sources`), C5's `read_panel_bars` sees only
what `read_klines_manifest`'s **default** returns — monthly entries, byte-identical selection — and
this package changes no other module. The proof is the pinned digests re-verifying (`41beacce…`,
`ebdfb193…`), the whole C5 fit suite, and the P2 site suite.

### 17.3 The identity move (a deliberate data-version event; the frozen benchmark is not re-pinned)

The campaign receipt's `snapshot_ids` pin `{digest}:klines_manifest`
(`phase1.campaign.campaign_identity` → `campaign_receipt`), so the receipt now states the merged
manifest's digest; `release_ids` pin the five tables' digests and `decision_table.world_hash` moves
with the rebuilt `bars_daily`. Three consequences are the declared behaviour of machinery already in
place, not new policy, and are recorded here so the next reader does not mistake them for drift:

* the **panel cache** goes cold once (its key is version + world digest, `search/eval/panelcache.py`);
  the next campaign rebuilds the panel and then serves it warm, and the record's `cache` block
  publishes the miss reason;
* the **reuse guard re-opens every previously evaluated specification** under the changed inputs
  (D153 §(2): "a data-version change re-opens every specification (fresh evaluation,
  `inputs_changed`)"), because the identity comparison is exactly the receipt cells above;
* **prior campaign records stand as recorded**: they pin their own receipts on the tape they read
  ([G p.7]: a correction produces a new version; the old record is history, not an error).

**No new threshold and no new pin is invented.** The merged manifest's digest above is *evidence of
this measurement*, not a constant the code enforces: the site reads the path it is given and records
its digest, exactly as it did for the live file.

**The frozen benchmark (D148/C6-R8, `reports/pb5/baselines.json`) is NOT recomputed and NOT
re-pinned.** The decision function's venue comparison is taken **over the campaign's own return-day
grid**, index for index: `execute_campaign`'s primary test subtracts
`request.baseline_returns[index]` from the candidate's own net return at the same index
(`campaigns/pipeline.py`, the `differential` comprehension in the primary-test stage), and the
declared series is asserted to be exactly as long as the return days and is **never trimmed,
repeated or filled** (`campaigns/baseline.py::venue_series`). The campaign runs on the **covered
intersection** of the site's decision grid and the artefact's own calendar (§13.3), so:

* the artefact's grid is unchanged by this package — **measured on the artefact itself**: its
  `venue_benchmark` calendar is 2,375 days from **2020-04-01**, its only decision day outside the
  site's 1,371 is **2020-03-31**, and the two defect days (**2022-02-26, 2022-04-01**) are
  artefact days, so no day is added or dropped by the tape fix and the covered intersection stays
  1,370 days;
* the two days' **baseline values are the artefact's own published values**, untouched;
* what changes is the **candidate's** return on those two days: its books are now priced by the
  venue's tape instead of being carried without a bar, so its differential is a real measurement on
  days where it was previously a carried-book reading. That is the intended effect of the fix and
  the reason the world digest moves;
* had the fix moved the **grid** (added a day the artefact does not cover), the correct action would
  have been to escalate rather than invent a fill; it does not, and the test below pins the covered
  intersection's length and the dropped day after the fix (the same reading `test_p2_benchmark.py`
  pins for the artefact).

### 17.4 Scope

In scope: `nulls/real_fit.py::read_klines_manifest` (+ `KlinesEntry.period_kind`),
`phase1/site.py::build_real_bars`'s section (`build_bar_tables`, and the selection at its call
site), `phase1/cli.py::DEFAULT_KLINES_MANIFEST`. Nothing else. Out of scope: the membership log
(the eligibility sets are a separate, pinned source; they are **not** rebuilt — the panel's grid is
the fit's own reading, validated row-by-row in `build_panel_tables`), the funding/mark readers, the
benchmark artefact, the certified/null worlds, and the evaluation function.

Tests that move (restated, never weakened): none of the existing site tests change meaning — the
synthetic fixture carries no daily entries, so its tables (rows, counts and digest-shape
assertions) are identical. Added: the union's precedence and order-independence, the
`include_daily` projection, and the real-tape coverage test (§17.5).

### 17.5 Named tests

* `test_p2_site.py::test_the_union_reads_a_day_the_monthly_archive_lacks` — a synthetic input set
  whose monthly kline archive ends the day before the last decision day and which carries the
  venue's daily entry for it: the union prices the day (24/24, usable) where the monthly-only read
  carries **no row at all** (the screen's own `None`), with the eligibility rows identical between
  the two builds;
* `test_p2_site.py::test_the_union_prefers_the_monthly_archive_hour_for_hour` — a daily entry whose
  closes are shifted by 1/4 for every hour while the monthly archive keeps hours 00..12: the fill
  bar (01:00, present in both) is exactly the monthly build's, the 23:00 bar (only the daily
  carries it) is the shifted value, and the control build's day stays incomplete;
* `test_p2_site.py::test_the_union_is_independent_of_manifest_order` — two daily entries for one
  day and the manifest reversed: identical `bars_daily`, `bars_hourly` and `world_hash`;
* `test_p2_site.py::test_the_klines_projection_carries_the_period_kind_and_is_monthly_by_default` —
  `read_klines_manifest`'s default returns exactly the monthly entries (C5's own contract), and
  `include_daily=True` adds the daily ones with their `period_kind`;
* `tests/unit/test_p2_real_tape.py` (outside the P2 package, which is scanned for `data/` names) —
  the real-tape verification, **presence-conditional** (it skips when this checkout does not carry
  the gitignored artifacts, the `test_french_hand_rows.py` pattern; `AIQUANT_REPO_ROOT` names the
  checkout that does when the tests run from a worktree's own):
  `::test_the_merged_manifest_is_the_staged_backfill_and_the_pb5_inputs_manifest_is_untouched`
  (the digests `b466046c…` / `4bc5cee3…` / `e3fbe2a2…` and the daily entries' coverage of the
  unpriced names), `::test_the_two_days_eligible_sets_are_the_logs_own_and_unchanged` (the pinned
  50-name lists), `::test_the_monthly_only_read_leaves_the_38_instrument_days_unpriced` (the
  pre-fix world's own shape), `::test_the_union_prices_every_one_of_the_38_instrument_days` (all
  38 instrument-days become usable 24/24 bars, with the span's own day indexes);
* `test_p2_cli.py::test_the_default_klines_manifest_is_the_merged_backfill_artifact` — the CLI's
  default path names the staged merged artifact (the switch the real campaign reads).

### 17.6 The measured outcome (the rebuilt world)

The rebuilt panel, measured read-only on this checkout against the P1-REAL-0008 world (the merged
manifest, the same PB2 log, the same raw root; the build writes nothing):

| fact | P1-REAL-0008 world | rebuilt (§17.2) |
|---|---|---|
| `world_hash` | `8071f31b5e127fa4cace82daf631f8cdc9d0b4223b1d7af53cab114fb22b7519` | **`75e2ac1f9f3651cab28a68251255fdc5be400bf1b4360e103781e7935cb1de16`** |
| source `klines_manifest` digest | `4bc5cee3…` | **`b466046c…`** |
| `bars_daily` / `bars_hourly` rows | 172,401 / 341,417 | 172,714 / 342,043 |
| `funding` / `hourly_mark_bars` / `universe_member` rows | 515,990 / 515,990 / 129,174 | identical |
| usable / stale / incomplete day-bars | 168,946 / 3,237 / 218 | 169,199 / 3,297 / 218 |
| bars files read / hourly rows read | 12,040 / 8,701,931 | 15,139 / 8,776,307 |
| 2022-02-26: eligible priced & usable | 50 eligible, 32 priced | **50 eligible, 50 priced and usable** |
| 2022-04-01: eligible priced & usable | 50 eligible, 30 priced | **50 eligible, 50 priced and usable** |

A row-level diff against the 0008 world's own `bars_daily.csv`: **313 rows added, 0 changed, 0
removed** — the union only adds instrument-days (the two defect days' 47 + 48 and their neighbours
2022-02-27/28 and 2022-04-02, plus scattered days where a monthly archive was short; the added rows
include ranked-but-not-eligible instruments, which is why they exceed the 38 eligible ones). The
funding, mark and ledger tables are untouched, and the build's wall clock was 161 s (the reader now
verifies and parses 3,099 more archives).

## 18. The refusal evidence: a per-proposal compile list and a per-candidate feasibility list

**What this section is.** The controller's package brief of 2026-10-16, part 2 (extended the same
day). P1-REAL-0008's record says `compile_refused:DslRefusalError: 4` and
`feasibility_screen:unresolved_terminal_positions: 4` and **nothing else**: the exits name the
class, and the four compile refusals carry no DSL code and no detail, while the screen's own
`FeasibilityOutcome.detail` ("<instruments> are held on a day the world does not price") never
reaches the record. [G p.28] says the campaign records "rejected, duplicate and failed proposals as
well as valid runs"; the P1-REAL-0003 fix already established the shape for evaluation failures
(`evaluation_failures`, §13.13: name the instrument and the day). This section extends the same
evidence to the two stages that still published only counts.

### 18.1 The shape (one style, two lists)

Two list keys, beside `pipeline_exits` and shaped exactly like `evaluation_failures` — one row per
refused proposal, sorted by `attempt_id`, each row carrying the attempt's identity and its own
published reason:

```
"compile_refusals": [
  {"attempt_id": "...", "family": "...", "code": "<the DSL's own closed-list refusal code>",
   "detail": "<the refusal's own message>"}],
"feasibility_refusals": [
  {"attempt_id": "...", "family": "...", "code": "<the screen's code, [G p.29]>",
   "detail": "<the screen's own detail, naming the instruments and the day>"}]
```

* **`compile_refusals`** — every candidate whose program the grammar refused. `code` is the DSL's
  **own typed refusal code** where the compiler exposes one
  (`screen.dsl_refusal_code`: a `DslRefusalError`'s frozen `RefusalCode`, else the exception's own
  class name), and `detail` is `dsl_refusal_detail` (the refusal's message; for a non-DSL error,
  its `str`). The pipeline records both on the candidate (`CandidateOutcome.refused_dsl_code` /
  `.refused_detail`), **beside** the unchanged `refused_code` (the exception's class name) — which
  is exactly why `pipeline_exits`' key stays `compile_refused:DslRefusalError`: the exit map's
  vocabulary is the class it always published, and the new list carries the DSL's own code and the
  detail. Nothing is renamed and no exit key moves.
* **`feasibility_refusals`** — every candidate a failed `FeasibilityOutcome` refused: the
  **pre-evaluation** first pass (the C6-R10 field check, `reliance_on_an_unavailable_input`) and the
  **post-evaluation** [G p.29] screen over a completed walk (the 0008 case). `code` is the screen's
  own code and `detail` its own detail string; the exits map already distinguishes the two stages,
  so no stage field is duplicated per row.
* **presence is the evidence.** Each key is written **only when at least one row exists**: a
  campaign that refused nothing produces exactly the record it produced before this package. (This
  is stricter than `evaluation_failures`, which is always present; the brief's byte-identity
  requirement and the D158 precedent — "the record gains … only when a refusal fired" — fix the
  choice.) Neither key is written by `campaigns/runner.py`, so the C6 fixture and phase records
  (`41beacce…`, `ebdfb193…`) cannot move.

### 18.2 The screen's detail gains the day

`unresolved_terminal_positions`'s detail is extended from "«instruments» are held on a day the world
does not price" to a deterministic list naming **each instrument with the day it was held unpriced**
(`build_bar_tables`-independent: the screen's own day records and the world's own day grid), keeping
the instrument list first so the existing reading is a prefix rather than a replacement — the 0003
lesson at the screen: an instrument name alone does not tell an operator *when*. No other screen's
detail, code or order changes, and `FEASIBILITY_REJECTIONS` is untouched.

### 18.3 Scope

In scope: `campaigns/pipeline.py` (the compile branch's two new fields on `CandidateOutcome`),
`phase1/campaign.py` (the two new evidence functions and the conditional record keys, plus
`P2CampaignResult.as_mapping()`), `campaigns/screen.py` (one detail string). Out of scope: the exit
map's keys and counts, the registry rows, the attempt states (`_reached_the_evaluator`), the
neighborhood studies (§16.7's slot refusals are a different, already-published list), and every
certified path.

Named tests: `test_p2_campaign.py::test_a_compile_refusal_names_the_dsl_code_and_the_detail` (a
fixture-scale campaign whose program carries a line the grammar has no production for: the exits key
stays `compile_refused:DslRefusalError`, the list carries `UNRESTRICTED_CODE_EXECUTION` and the
refusal's own message),
`test_p2_campaign.py::test_a_feasibility_refusal_names_the_screens_code_and_detail` (a program that
compiles and reads `past_funding_sum`: the exits stage is `pre_evaluation_refused`, the list carries
the screen's code and its detail naming the field),
`test_p2_campaign.py::test_the_record_and_its_exit_breakdown_are_persisted` (the fixture campaign's
refused candidates are all in the list, the compile key is absent) and
`::test_a_campaign_the_critic_stops_before_the_pipeline_names_the_gate` (nothing refused ⇒ **both**
keys absent — the byte-identity rule),
`test_p2_real_data_edges.py::test_the_screen_still_refuses_a_held_name_the_world_does_not_price`
(the screen's detail names the held instrument **and the day**),
`tests/unit/campaigns/test_c6_rounds.py::test_the_certified_fixture_compiles_every_proposal_and_carries_no_refusal_key`
(no certified proposal fails to compile; the frozen runner's record carries neither key, which is why
the pinned digests `41beacce…`/`ebdfb193…` re-verify above them).

## 19. The complete tape's read path and moments: the day-indexed readers, the uncentred moments, and the batch progress line

### 19.1 The measured finding (P1-REAL-0009, the campaign's own world tables, read-only)

P1-REAL-0009 — the first campaign on the complete tape (D160's union) — was stopped by the
controller **three hours in with round 1 incomplete**. The evidence it left: one evaluation ran
22 minutes in a worker; the parent then spent ~105 minutes at 99 % CPU on one serial walk (a
one-item batch runs in the parent by design: `worker_cap_is_one`), and `sample` on that parent put
**2,271 of 2,298 samples (98.8 %) in `_PyLong_GCD`** — `fractions.Fraction`'s normalisation taking
the gcd of two enormous integers.

Reproduced here, on the campaign's own world (`data/reports/phase1/P1-REAL-0009/world/`, read-only)
with the broadest book the tape admits (`mask: eligible`, `score: rank(close)`, 1,371 decision days,
50 eligible names on 1,082 of them, 20 walked positions a day), measured stage by stage:

* **the walk is not where the gcds are** — it is where the *scans* are. A `cProfile` of 500 days
  (322.6 s) puts **73 % of the time in four full-table scans** that every day of every walk pays for
  (`world.py:391/396/386`, the `hourly_day`/`funding_day`/`daily_day` generators): 1,374,023,000
  `str.startswith` calls (71.1 s of pure `str.startswith`), `funding_day` 145.4 s cumulative over
  674,320 calls, `hourly_day` 51.8 s, `daily_day` 31.1 s, `marks_day` likewise. `math.gcd` is 5.6 s
  (1.7 %) of the same profile. A 120-second `faulthandler` sample of the pre-fix walk names the same
  line: `world.py:386 <genexpr>` in `daily_day`, called from `account.py:275` in `_walk`.
* **the gcds are in the moments, and they are superlinear.** The walk's own per-day quantities stay
  bounded (equity 22-26 digits, held quantities 8-9, the first price denominators saturate), but the
  **summary**'s centred sums do not: on the same 1,371-day book the net returns' mean carries
  **28,105 digits** (its denominator is the LCM of the series' own prime-rich close ratios), each
  centred square `(x - m)²` therefore carries **56,209 digits**, and adding 1,371 such terms costs a
  gcd between two enormous, increasingly coprime integers. Measured: `Σx` 0.09 s,
  `Σ(x - m)²` **31.58 s**, `Σ(x_t - m)(x_{t-1} - m)` **46.33 s** (both ~56,21x digits), `summarise`
  **110.26 s**. The cost grows with the *square* of the accumulated digit count and the digits grow
  with the book's distinct denominators-per-day — which is why the tape fix (D160), by letting broad
  books past the feasibility screen, turned a 186 s/evaluation machinery into a multi-hour wall. An
  independent sample of the pre-fix evaluation reproduces the controller's exact signature: 1,271 of
  1,511 samples inside `builtin_sum → slot_nb_add → math_gcd → _PyLong_GCD`.

**The attribution, corrected.** The reading "the account walk's rational denominators" is half right:
the giant-integer gcd chain is real, and it is in `summarise`'s centred moments (and in the day-total
sums, which accumulate the same denominators); the *walk itself* is dominated by O(rows-of-the-world)
table scans per day, not by gcds. Both are fixed here, and both fixes are provably value-preserving.

### 19.2 What changed

**(a) The world's day readers are day-indexed** (`search/eval/world.py`). `_validate` — which already
builds the per-instrument day lists — now also builds per-day slices for the four day readers
(`daily_day`, `hourly_day`, `funding_day`, `marks_day`) and for the membership ledger's own
per-decision read (`membership_at`, which the panel builder and the declared baseline resolver call
once per decision), the date-to-index map (`day_index_of`, which `tape_has_ended` and the IC label
reads call once per row and which used to copy the whole `day_dates` dict per call), and the declared
instrument set (`instrument_ids`). Each reader still gates the day through `require_in_region`
**first**; the rows it returns are the same objects in the same declared order, so every caller's
tuple is unchanged.

**(b) The centred moments are computed from uncentred sums** (`search/eval/packet.py`). The two
centred statistics are the exact identities

* `Σ(x - m)² = Σx² - (Σx)²/n`, and
* `Σ_{t≥1}(x_t - m)(x_{t-1} - m) = Σ x_t x_{t-1} - m(Σ_{t≥1} x_t + Σ_{t≥1} x_{t-1}) + (n - 1)m²`
  with `m = (Σx)/n`,

so every summand is a product or a partial sum of the series' **own** terms and no term carries the
mean's denominator. `_uncentred_sums`, `_centred_sum_of_squares` and `_centred_lag_sum` implement
them; `_daily_statistics` and `_lag1_autocorrelation_or_none` read them. The final combination's
reductions are a constant number of large-integer operations, not one per term.

**(c) The per-day work is hoisted where it was a pure function of the world**
(`search/eval/account.py`, `search/eval/ic.py`): the declared contract-terms mapping is built once
per walk instead of once per day (`{name: world.terms(name) for name in world.instrument_ids()}` was
a set union over every daily and membership row plus a sort, 1,371 times per walk), and the IC label
reads use the world's own day index instead of scanning a fresh copy of the grid.

### 19.3 The equivalence argument (why nothing evaluated changes)

* **The moments are the same rationals, exactly.** Both identities hold in the rationals with no
  rounding anywhere: the series, the sums and the mean are exact `Fraction`s, so the computed
  variance, standard deviation, Sharpe and lag-1 autocorrelation are the *identical* rationals the
  centred formulation produced. The published renderings (`sqrt_decimal_text`, `significant_decimal`,
  `exact_text`/`fraction_sha256`) are functions of those rationals and therefore byte-identical.
* **The reads are the same rows.** The day slices are built from the same sequences in the same
  order, and the region gate still runs before a row is served, so a reader returns the identical
  tuple (pinned by `test_c3_world_day_reads.py`); the hoisted terms map and the day index are pure
  functions of the immutable world.
* **The certified paths are untouched**: the day readers' *values*, the moments' *values* and the
  order of every declared read are unchanged, so the pinned digests (`41beacce…`, `ebdfb193…`) and
  every certified record re-verify bit-for-bit.

### 19.4 The batch progress line (evidence, never an artefact)

The three-hour stall was invisible in the log: nothing was printed between the round's reviews and
its summary. `CampaignRequest.progress` (a `Callable[[str], None] | None`, threaded from
`run_campaign(progress=...)` and wired by `phase1.campaign.run_p2_campaign` to the same `cost_log`
sink the CLI already passes) now emits **one line per evaluation batch**:

```
progress: stage=evaluation batch=3 mode=serial workers=1 seconds=412.318 reason=worker_cap_is_one
progress: stage=cost_scenario batch=2 mode=fork_pool workers=2 seconds=95.204
progress: stage=neighborhood_slot batch=1 mode=serial workers=1 seconds=38.771
```

`stage` is `evaluation` (the 1x walks), `cost_scenario` (PD42's 2x/3x walks) or
`neighborhood_slot` (PD52's slots); the mode and worker count are the ones the batch **actually** ran
with (never the requested parallelism); `seconds` is the batch's measured wall time through the
campaign's declared clock, or `unmeasured` when no clock is declared (missing is never zero); an
empty batch prints nothing (a stage that evaluated nothing did no work). The line is operator
evidence only: it is not written into the record, not part of any result and never an input to a
decision — pinned by running the same campaign with and without a sink and comparing the record's own
SHA-256.

### 19.5 The measured before/after (the campaign's own world tables, read-only)

The broad book above, on **1,371 decision days of P1-REAL-0009's own world** (world digest
`75e2ac1f…`), one complete evaluation each time — the walk, the summary, the packet materialized at
`screened` and the IC series — run sequentially on an otherwise idle machine, same script, same
loaded panel:

| | before | after |
|---|---|---|
| **one full evaluation (1,371 days)** | **636.462 s** (10 m 36 s) | **28.905 s** |
| `result_hash` | `sha256:eefebc13…` | `sha256:eefebc13…` (**identical**) |
| `packet_hash` | `sha256:a872914d…` | `sha256:a872914d…` (**identical**) |

**22.0× faster, and not one compared byte moved.** The comparison covers the result hash (which
carries the three return series, both equity paths, the summary, the IC observations and every day
record's full text), the packet hash, the five series value by value (1,371 values each, compared as
digests of their exact numerators and denominators — never as floats), all eleven packet quantities
(cumulative equity and return, maximum drawdown depth and duration, worst day, worst week, the
long-only and short-only totals, costs, funding, turnover), the summary moments and the day-record
text. The wide book (`mask: close >= 0`, 209 instruments in the cross-section — the heaviest shape the
DSL admits) moves the same way: the 1,371-day walk **424.8 s → 24.9 s**, `result_hash` unchanged
(`sha256:667f02a8…`).

Stage by stage on the same world's full-book plateau (500 days from decision 250, the window where
all 50 eligible names are held and traded):

| stage | before | after |
|---|---|---|
| world + panel (once per campaign, cached) | 18.90 s | 18.76 s |
| scores + legs (the DSL's cross-section and the caps pipeline) | 10.63 s | 10.76 s |
| `run_account` (both walks) | 105.50 s | **3.78 s** |
| `summarise` | 6.75 s | **0.33 s** |
| `ic_series` | 7.64 s | **0.22 s** |
| `materialize_packet` (screened) | 13.54 s | **0.78 s** |

and the same run under `cProfile`, which is what the gcd share is read from:

| profile of the 1,371-day run | before | after |
|---|---|---|
| `summarise` wall | 110.00 s | **2.22 s** |
| — of it `math.gcd` | 92.68 s (**84 %**) | 0.86 s (39 %) |
| `materialize_packet` wall | 221.38 s | **6.16 s** |
| — of it `math.gcd` | 185.01 s (**84 %**) | 1.61 s (26 %) |
| the walk, 500 days | 322.6 s | 64.9 s |
| — of it the four table scans | ≈236 s (73 %) | not in the top twelve |
| — of it `math.gcd` | 5.6 s (1.7 %) | — |

The pre-fix formulation is still visible as the control in the same profile: the centred
`Σ(x - m)²` costs 31.54 s and `Σ(x_t - m)(x_{t-1} - m)` 46.43 s on this series (28,105-digit mean,
56,209-digit terms), i.e. the whole of the 110 s `summarise` before the fix.

**What remains the bottleneck.** The cross-sectional **scoring and portfolio stage**: the compiled
`score`/`mask` expressions evaluated over the whole panel (13.9 M `Fraction.__eq__`, 12.8 M
comparisons, 8.4 M column reads in the 500-day profile) plus the caps pipeline per decision. It is
now the largest single component of an evaluation (10.8 s of the 15.9 s the 500-day window takes) and
it is exact-rational by design — a separate, well-defined optimisation, not a defect.

### 19.6 Scope

In scope: `search/eval/world.py` (the day slices, the day index, the instrument set),
`search/eval/account.py` (the hoisted terms map), `search/eval/packet.py` (the moment identities),
`search/eval/ic.py` (the day index), `campaigns/pipeline.py` (the progress sink and its three emit
sites), `campaigns/runner.py` and `phase1/campaign.py` (the parameter's wiring). Out of scope: every
evaluated value, every record byte, the region gate, the feasibility screen, the registry rows, the
budget and every certified path. The same centred-sum pattern exists in `search/stats/numeric.py`
(`lag1_autocorrelation`, `_squared_deviations`, `skewness_g3`, `kurtosis_g4`) on the survivor's
statistics path, where it costs tens of seconds **once per campaign** rather than per candidate; it is
recorded here as a measured follow-up, deliberately not bundled with this change.

### 19.7 Named tests

`test_c3_moment_cost.py::test_the_published_moments_are_the_naive_centred_values` (a C3 fixture walk's
published mean, standard-deviation text and autocorrelation equal the centred formulation computed
directly on the walk's own returns),
`::test_the_moment_sums_are_exactly_the_centred_forms_on_an_adversarial_series` (a 60-term series of
distinct prime denominators whose mean carries > 300 digits: the uncentred route is the same rational,
bit for bit, through both the helpers and the public `autocorrelation_lag1`),
`::test_a_summarised_run_keeps_the_moments_and_the_variance_identity` (the same equality through
`summarise` on a run built from its own equity path),
`::test_the_moments_do_not_run_a_chain_of_enormous_gcds` (the timing-independent cost assertion: the
count of gcds whose **two** operands exceed 100 digits is constant in the series length on the
uncentred route — measured 14 at 20 terms and 14 at 60 — while the centred control grows with it —
112 and 352 — and the reverted formulation fed through the same entry points fails the equality),
`test_c3_world_day_reads.py` (every reader - the membership ledger's per-decision read included -
equals the scan it replaced, day by day and row by row; the empty day; the region gate still refusing
first; the day index and the instrument set),
`test_p2_progress.py::test_every_stage_reports_one_progress_line_per_batch` (a fixture-scale campaign
that reaches all three stages: one line each, with the real mode, the declared clock's seconds and the
batch sizes the work implies),
`::test_the_progress_sink_does_not_move_a_single_record_byte` (the same campaign with and without the
sink: identical `record_sha256`, identical counts and identical `evaluation_seconds`) and
`::test_a_campaign_with_no_clock_says_unmeasured_and_never_a_zero` (the honest missing value, the empty
batch and the absent reason).

## 20. The primary test's exact-rational statistics: the exact-only branch rule, the equivalence, and the benchmark

### 20.1 The measured finding (P1-REAL-0009, the campaign's own world tables, read-only)

The 0009 re-run -- the first campaign to reach the deep stages on the complete tape -- got through the
feasibility screen, the cost scenarios and four neighborhood studies, and then **stalled in the
primary test**. The parent process (a one-item batch runs in the parent by design,
`worker_cap_is_one`) sat at ~100 % CPU; `sample` on it put **2,248 of 2,278 samples (98.7 %) inside
`_PyLong_GCD`**, reached through `slot_nb_add -> builtin_sum` -- `fractions.Fraction`'s normalisation
of two enormous integers, inside a `sum`. The controller stopped the campaign (no registry rows; the
id clean).

Reproduced here on the same read-only world tables, with the broad book's own **1,371 exact daily
net returns** (the D162 fixer's cached full-span walk: 1,364 distinct denominators of 22-24 digits, so
the series' mean carries **28,105 digits** and each centred square **56,211**), profiled at the
campaign's own scale:

| the primary test's exact paths, 1,371 exact returns | before | after |
|---|---|---|
| `lag1_autocorrelation` (the dependence row) | **76.00 s** | **0.75 s** |
| `sample_std` (the t > 2 context row) | **30.79 s** | **0.37 s** |
| `pearson_correlation` (one pair of the cross table) | **107.78 s** | **1.03 s** |
| `has_zero_variance` (the t-statistic's guard) | 0.26 s | 0.26 s (unchanged) |
| one bootstrap resample's `mean_statistic` | **6.87 s** | **0.538 ms** |

The `cProfile` of the pre-change resampling names the wall exactly: **13,291 of the 13,738 profiled
seconds (96.8 %) inside `math.gcd`** for two resamples -- each call a reduction between two
~56,000-digit operands with a growing, increasingly coprime denominator, entered from
`Fraction._add` through `builtin_sum`. The frozen spec's `bootstrap.finalist_repetitions = 10000`
([G p.20]: "Use 1,000 repetitions for a cheap diagnostic and 10,000 for a finalist test") means the
stalled stage was not one centred sum but **10,000 such sums per candidate** -- ~19 hours per
candidate at the measured per-resample cost, with the dependence rows (76 s each) and the cross table
(108 s per pair) on top.

### 20.2 What changed

**(a) The centred moments take an exact-only branch** (`search/stats/numeric.py`). Where the tower is
exact -- every value an `int`/`Fraction`, i.e. `_exact(values)` -- the module now computes the centred
moments from the series' **own uncentred sums**:

* `Σ(x - m)² = Σx² - (Σx)²/n`,
* `Σ_t (x_t - m)(x_{t+1} - m) = Σ_t x_t x_{t+1} - m·(Σ_t x_t + Σ_t x_{t+1}) + (n - 1)·m²`,
* `Σ(x - m)³ = Σx³ - 3m·Σx² + 2n·m³` and `Σ(x - m)⁴ = Σx⁴ - 4m·Σx³ + 6m²·Σx² - 3n·m⁴` (both using
  `Σx = n·m`), and `Σ(x - mx)(y - my) = Σxy - (Σx)(Σy)/n`,

so no summand carries the mean's denominator: the summands are the series' own powers and products,
whose denominators are the terms' own, and each identity is applied once at the end. A sequence with
**any float** keeps the centred formulation verbatim (the module's existing tower rule: the first
float selects the float path for the whole sequence) -- no value crosses towers and no float result
moves. `lag1_autocorrelation`, `population_std`, `sample_std`, `skewness_g3`, `kurtosis_g4` and
`pearson_correlation` are the six entry points. `has_zero_variance`'s exact branch is already the
first value's own centred form (it does not carry the mean's denominator; measured 0.26 s) and is
untouched.

**(b) The hypothesis test's resample arithmetic is integer** (`search/stats/bootstrap.py`). The
default `mean_statistic` over an exact family is now computed by `_exact_mean_counts`: every value is
written over the series' **shared** denominator `D` (the LCM of its own denominators, `x_i = s_i/D`),
each block's scaled sum is computed once, and each draw's sum is the sum of its blocks' sums (the
draws' blocks overlap, so this turns one addition per *term* into one per *block*). The centering and
the comparison are carried out in the same integers: with `S = Σ s_i` and `A = Σ_{drawn} s_i`, the
resampled statistic is `(A - S)/(n·D)` and the observed statistic is `S/(n·D)` -- one positive
denominator, so `resampled >= observed` is exactly the integer comparison `A - S >= S`. Nothing is
materialised per draw and **no reduction runs inside the draw loop**. The generic `Fraction` route is
unchanged and remains the route for a float family, for any other statistic, and for
`confidence_interval` (which materialises its resampled statistics for the percentile sort and has no
caller in the campaign path).

### 20.3 The equivalence argument (why no evaluated number moves)

* **The identities are exact in the rationals.** Every operation on an exact sequence is exact
  `Fraction` arithmetic (`+`, `-`, `*`, `/` by an `int`), so the identity's result is the *identical*
  rational the centred formulation produced, and `Fraction` normalises both to the same
  numerator/denominator pair. The exact branch never enters the float tower, and the float branch is
  the pre-change code, verbatim.
* **The resamples are the same draws, in the same order.** `_exact_mean_counts` consumes
  `_start_sequences` -- the one `random.Random(seed)` in the ratified R11 order -- exactly once per
  resample, in the same loop position and with the same validation order as `_resample_statistics`.
  The exhaustive plan's `itertools.product` order is likewise untouched.
* **The comparison is the same comparison.** Both statistics are written over the same positive
  denominator `n·D`, so `a/d >= b/d` iff `a >= b`: the count -- and therefore
  `p = (1 + count)/(drawn + 1)` -- is the identical integer. The observed statistic,
  `mean_statistic` of the *un-centered* series, is still computed through the public helper, and
  `mean_statistic` is defined for every non-empty resample, so the degenerate count is the same zero
  on both routes. Every field of `PValueResult` (candidate, p-value, count, repetitions, degenerates,
  seed, block length, observed statistic, Monte-Carlo error, notes) is therefore unchanged, and with
  it `PrimaryTestReport`'s outcomes, dependence rows, cross table and t-statistics.
* **The certified paths do not touch these functions.** The evaluation walk's moments live in
  `search/eval/packet.py` (D162's own uncentred route, untouched here); `search/stats/numeric.py` is
  the survivor/primary statistics path. The pinned digests `41beacce…` (the certified fixture record)
  and `ebdfb193…` (the phase records) re-verify, and the primary test's own report is compared
  byte-for-byte before/after on the campaign's series (20.4).

### 20.4 The measured before/after

The campaign's own broad book, the primary test run through its real entry point (`primary_test`,
the frozen C4 parameters, seed 20261017, block length 7) on **two** candidates -- the walk's net and
gross paths less its own no-cost path, 1,371 exact daily excess returns each:

| | before | after |
|---|---|---|
| one resample's `mean_statistic`, per candidate, on the differentials | 15.4 s | **0.808 ms** |
| one resample's `mean_statistic`, per candidate, on the walk's net returns | 6.87 s | **0.538 ms** |
| `lag1_autocorrelation`, per candidate, on the walk's net returns | **76.00 s** | **0.75 s** |
| `sample_std`, per candidate, on the same series | **30.79 s** | **0.37 s** |
| `pearson_correlation`, per pair, on the same series | **107.78 s** | **1.03 s** |
| `has_zero_variance`, per candidate, on the same series | 0.26 s | 0.26 s (unchanged) |
| the whole primary test, 2 candidates, 40 repetitions | **1,885.3 s** | **9.9 s** |
| the whole primary test, 2 candidates, 1,000 repetitions | ~8.7 h (extrapolated) | **11.5 s** |
| the whole primary test, 2 candidates, 10,000 repetitions | ~86 h (extrapolated) | **25.9 s** |
| one full 1,371-day evaluation (the D162 harness) | 636.462 s | **29.647 s** |

The 1,000- and 10,000-repetition "before" figures are the measured per-resample cost applied to the
declared repetition counts plus the measured fixed part of the 40-repetition run (the dependence
rows, the cross table and the t-statistics are repetition-independent); the pre-change run at 40
repetitions took 31 min 25 s, and `bootstrap.finalist_repetitions` is 10,000. The whole evaluation
misses no byte either: its `result_hash` (`sha256:eefebc13…`) and `packet_hash`
(`sha256:a872914d…`) are D162's own, re-derived here in 29.647 s (`search/eval` does not import
`search/stats`; the walk's moments are packet.py's own route).

... and the primary test's **report is byte-identical** before and after on the same series, seed,
block length and repetition count: every p-value, threshold, adjusted p-value and decision, the
two dependence rows (41,679- and 41,657-digit means, 83,363- and 83,327-digit autocorrelations), the
cross-strategy correlation (`0.9658961078526022`) and both t-statistics. The tag-free report's
SHA-256 is `2a2deebc…` on the pre-change run, on the post-change run and on a repeat of it --
three runs, one digest. The counts are intermediate (4 and 16 of the 40 resamples, i.e.
p = 5/41 and 17/41), not a degenerate all-or-nothing case, and the two routes also return identical
`PValueResult` objects on the same differentials at other seeds and block lengths (7 and 30 days,
seeds 1 and 12,345).

### 20.5 Scope

In scope: `search/stats/numeric.py` (the six entry points' exact branches and the uncentred helpers
behind them) and `search/stats/bootstrap.py` (`_exact_scaled_terms`, `_block_sums`,
`_exact_mean_counts`, and the two hypothesis-test call sites). Out of scope: every evaluated value,
every record byte, the registry, the budget, the region gate, both modules' float towers,
`confidence_interval`'s generic route, `search/eval/packet.py`'s own moment route (D162) and every
certified path. Neither route is memory-bound here: peak resident was ~0.96 GB on the exact route
and ~1.0 GB on the generic route, each measured on the same two-candidate family (the huge-integer
allocations dominate on both sides; the exact route's working set is the shared-denominator terms
and their block sums -- ~35 MB per 1,371-term column on this family -- while the generic route
allocates a fresh ~23 KB :class:`Fraction` per resample and the intermediates of 1,371 enormous
reductions per draw).

### 20.6 Named tests

`test_c4_exact_cost.py::test_the_exact_statistics_are_the_naive_centred_values` (a 60-term series of
distinct prime denominators whose mean carries > 300 digits: every rewritten statistic equals the
centred formulation's own rationals, the float-returning ones included; the constant and tiny
series' special cases survive),
`::test_a_float_series_keeps_the_centred_formulation` (the float tower's arithmetic untouched, and a
float family declines the exact bootstrap route),
`::test_the_exact_bootstrap_route_counts_the_same_resamples` (the public hypothesis test on an
adversarial family -- three seeds, four block lengths, plus the exactly enumerable `ExhaustivePlan`
case -- against the :class:`Fraction` route forced through a monkeypatched `_exact_mean_counts`:
identical counts, p-values, degenerates, repetitions and observed statistics),
`::test_the_autocorrelation_does_not_run_a_chain_of_enormous_gcds` (the timing-independent guard: the
count of gcds whose **two** operands exceed 100 digits is constant in the series length on the
uncentred route -- measured 12 at 20 terms and 12 at 60 -- while the centred control grows with it --
112 and 352) and
`::test_the_bootstrap_does_not_run_a_chain_of_enormous_gcds` (the same guard on the resample
arithmetic: **0** enormous-enormous gcds on 6 and on 24 draws on the exact route, against 552 and
2,208 on the Fraction control).

## 21. The primary test's per-candidate evidence: the numbers behind the stage's counts

**What this section is.** The controller's commission of 2026-10-17, after P1-REAL-0009 (D166)
became the first campaign to run the frozen decision function end to end. The record states the
primary test's outcome as **counts** and publishes no value behind them; this section adds one list
key to the Phase-1 campaign record so a reader can see *how close* the null was for every candidate
that reached the test. It follows the D160/§18 refusal-evidence pattern exactly (a list key written
only when its evidence exists, never by the frozen runner), cites [G p.23] ("report all gate
outcomes instead of switching among tests until one passes") and [G p.36] ("every reported return
must connect to a known data version, a permitted decision, an actual simulated holding and a
recorded selection history"), and moves no certified byte.

### 21.1 The gap (reproduced on P1-REAL-0009, read-only)

P1-REAL-0009's record (`data/reports/phase1/P1-REAL-0009/record.json`, SHA-256 `d27c951f…`) is the
first campaign to reach the primary test: its stage row is

```
{"stage": 5, "name": "primary_test", "order": 4, "reaching": 3, "family_size_m": 3,
 "one_sided_alpha": "1/20", "not_rejected": 3, "frozen_for_validation": 0, "null_reasons": {}}
```

and `candidate_level_pass_rates` reports `{"gate": "primary_test", "passed": 0, "reached": 3,
"rate": "0/3"}`. The counts are correct and complete **as counts**; the values that produced them
are not in the record. The pipeline computes each candidate's one-sided p-value and Holm-adjusted
p-value in `search/stats/primary.py` (`PrimaryTestReport.outcomes`, one `HolmOutcome` per member),
the execution holds them, and `execute_campaign` uses them to freeze the survivors -- then
`candidate.with_values(adjusted_p=...)` keeps the adjusted p on the in-memory candidate and the
record writer never reads it. The registry does not carry them either, measured read-only on this
checkout: `SELECT COUNT(*) FROM trial_results WHERE campaign_id='P1-REAL-0009'` is **0** (the table
holds 0 rows in total), `trial_specification` is 0 for the campaign, and the attempt ledger holds
the campaign's 23 `trial_attempt` rows. (The brief names a `trial_data_hypothesis` table; this
schema has none -- its closest siblings are `trial_data_timing` (0 rows) and `result_array`, which
stores return arrays, not test statistics. The gap is the same either way: no persisted object
carries a primary-test p-value.)

So a reviewer can read that three candidates reached the [G p.23] family-wise test and none
survived, and cannot read *how close* any came: whether an adjusted p was 3/41 or 39/41 -- the
difference between "the family was nowhere near rejection" and "the decision hinged on the
resampling count". That is exactly the evidence [G p.23]'s "report all gate outcomes" and [G p.36]'s
"a permitted decision ... and a recorded selection history" require the artifact to carry, and the
stage's own `null_reasons` already name the missing quantities (`candidate_p`,
`holm_adjusted_p`, `not_rejected`) for the empty case -- as keys with no home when the stage is
not empty.

### 21.2 The shape (one list, the §18.1 pattern)

One list key beside `compile_refusals`/`feasibility_refusals`, written **only when at least one
candidate reached the primary test**, one row per tested candidate, sorted by `attempt_id`:

```
"primary_test_evidence": [
  {"attempt_id": "...", "family": "...", "canonical_hash": "sha256:...",
   "p_value": "<the raw one-sided p, exact n/d>",
   "holm_adjusted_p": "<the Holm-adjusted p, exact n/d>",
   "decision": "not_rejected" | "frozen_for_validation",
   "family_size_m": 3}]
```

* **The values are the decision function's own objects.** `p_value` is `HolmOutcome.p_value` and
  `holm_adjusted_p` is `HolmOutcome.adjusted` -- read from the `PrimaryTestReport`, never
  re-derived from the returns. The exact rationals are rendered by
  `aiquant.runs.numbers.fraction_text` (the record's own `"1/20"` form: `"n/d"`, an integer as
  `"n"`), because the record's encoder is `canonical_json` (plain `json.dumps`, no `Fraction`
  default) and because the same form already carries `one_sided_alpha` in the stage row. The two
  p-values are exact in every real campaign (the exact-rational walk feeds exact differentials;
  the bootstrap's p is `Fraction(1 + count, drawn + 1)`), and no float ever crosses into the
  record.
* **The decision is the test's verdict.** The row mirrors the pipeline's own freeze rule exactly
  (`HolmOutcome.decision == "rejected"` **and** `adjusted <= report.alpha`), rendered in the
  stage's vocabulary: `frozen_for_validation` for a rejection, `not_rejected` otherwise. The
  shortlist cap is stage 7's separate decision -- it can hold a frozen candidate (the existing stage
  counts reconcile `not_rejected + frozen_for_validation + held == reaching`) -- so the row is the
  **primary test's** outcome, not the cap's.
* **`family_size_m`** is the report's `family_size` (the `m` the Holm correction was computed over,
  recorded before correction): repeated per row so a single row is self-contained evidence, and
  equal to the stage's own `family_size_m` (asserted by test).
* **Every round that reached the test.** The stage counts are the rounds' sums, and P1-REAL-0009
  itself ran three rounds (the test in the first). `CampaignExecution.primary` is the aggregate's
  single-round view (the C6 phases' shape), so the evidence is carried per pipeline call
  (`CampaignExecution.primary_reports`: the report **and the call's own candidates**, in round
  order) and each report is joined to its own call's candidates. A specification a later round
  evaluates again contributes a second row with its own `attempt_id`; a join by hash over the
  aggregate candidate tuple would silently overwrite one attempt with another.
* **Presence is the evidence.** A campaign whose candidates never reached the test has no report,
  so the builder returns no rows and no key is written: its record keeps exactly the key set it had
  before this package (the D160 §18.1 rule). The key is never an empty list standing in for "no
  test".

### 21.3 Why the certified bytes cannot move

The key is written **by the Phase-1 entry** (`aiquant.phase1.campaign.run_p2_campaign`), from the
execution the frozen runner returned, exactly as that entry already writes `runtime_cost` and the
two refusal lists. `aiquant.campaigns.runner.run_campaign` writes nothing: its record key set is
unchanged, so the C6 certified fixture campaign record (`41beacce…`) and the certification phase
records (`ebdfb193…`) stay byte-identical, and the pins in
`tests/unit/campaigns/test_c6_rounds.py` re-verify them.

This is the load-bearing part of the design: the certified fixture campaign **does reach the
primary test** (its planted-edge candidates' kept/frozen count is positive, so
`counts.primary_reaching > 0`). A conditional on "the stage has reaching candidates" written inside
the runner would therefore have moved the pinned record. The gate is the **caller's supply** --
only the Phase-1 entry has the declared decision values to write, and it is the only writer -- so
the certified record gains nothing whether or not its own campaign reaches the test. The named test
proves the mechanism (the fixture's `counts.primary_reaching > 0` and `primary_test_evidence`
absent) above the byte pins.

### 21.4 Scope

In scope: `phase1/campaign.py` -- the pure `primary_test_evidence(execution)` builder (beside
`compile_refusals`/`feasibility_refusals`), the conditional record key in `run_p2_campaign`, and
the mirror in `P2CampaignResult.as_mapping()` (so the CLI's accounting line carries what the record
carries); `campaigns/pipeline.py` -- the `CampaignExecution.primary_reports` field (the report and
the candidates it tested, per call) populated at the pipeline's return, `primary` unchanged;
`campaigns/rounds.py` -- the aggregate concatenates the rounds' pairs in round order. Out of scope:
`campaigns/runner.py` (writes nothing, by design), `campaigns/record.py` (the stage rows and their
counts are unchanged), the decision function (`search/stats/primary.py` is untouched), the registry
(this evidence lives in the campaign artifact; materializing it as registry result rows is a
separate change, not smuggled in here), and every certified path.

### 21.5 Named tests

`test_p2_campaign.py::test_the_primary_test_evidence_records_the_decision_functions_own_numbers`
(a Phase-1 campaign over the synthetic real-shaped panel -- its candidates reach the primary test:
every row is cross-checked against `execution.primary`'s own `HolmOutcome`s for the raw p, the
adjusted p, the decision and `m`; the strings parse back to the same `Fraction`s and equal
`fraction_text` of the objects; rows are sorted by attempt id; the stage's `reaching`,
`family_size_m` and `not_rejected` reconcile; the written artifact carries the list),
`::test_a_campaign_with_no_reaching_candidates_writes_no_primary_test_evidence` (the fixture-scale
zero-edge campaign: `primary_reaching == 0`, no key in the record or the accounting block),
`::test_a_multi_round_campaign_records_each_rounds_primary_evidence` (the real multi-round shape:
`execution.primary` is the empty single-round view, the per-call reports carry the evidence, and
the rows reconcile with the summed stage count),
`tests/unit/campaigns/test_c6_rounds.py::test_the_certified_fixture_reaches_the_primary_test_and_gains_no_evidence_key`
(the runner path's fixture reaches the test yet carries no key), and the two re-verified pins
`::test_the_certified_fixture_record_hashes_to_the_pre_loop_value` and
`::test_the_certified_phase_records_hash_to_the_pre_loop_value`.

## 22. The per-round registry writes: a refused campaign keeps every completed round's accounting

**The measured defect (P1-REAL-0014).** The campaign's round 1 completed its work — the controller
measured four candidate evaluations, six cost-scenario evaluations and nine neighborhood-slot
walks, about ten minutes of compute — and round 2 then refused the proposer's response
(`RESPONSE_MALFORMED: hypotheses[3] declares no variants`; the campaign CLI exited `EXIT_REFUSED`
= 3). The registry held **zero** `trial_attempt` rows for the campaign
(`SELECT COUNT(*) FROM trial_attempt WHERE campaign_id='P1-REAL-0014'` = 0, verified by the
controller), no campaign record was written, and the completed round's evaluated specifications
were invisible to the cross-campaign reuse guard (§15) — a future campaign re-drawing them would
re-walk them.

**The cause.** `run_p2_campaign` called `record_campaign_trials` **once, after** the whole
multi-round `run_campaign` loop. Any raise in a later round discarded every earlier round's
attempts and their return arrays, because they had never been written.

**The authority.** [G p.26]: *"Exact duplicates can reuse a cached evaluation, but every attempt
remains in the log."* The same page makes the registry the research memory and requires failed or
incomplete contributions to remain in attempted-search accounting. A completed round's evaluations
are attempts that ran and consumed the ledger's authorization; a later proposer response that does
not parse is a fact about round 2, not a reason to un-attempt round 1. The record file and the
receipt are **campaign artefacts** written only for a campaign that returned, so a refused campaign
legitimately has neither — but the log itself is append-only and must show what ran.

**The split.**

* the **campaign row** is registered once before the run (`register_campaign`, unchanged: the CLI
  and every recorded test call it before `run_p2_campaign`), so a refusal leaves it in place;
* `run_campaign` gains one optional argument, `round_recorder: Callable[[CampaignExecution], None]
  | None = None`, invoked **once per round, immediately after that round's `CampaignRound` is
  appended and before the next round's proposer call**. It is opaque to the runner: it writes no
  record field and no count, and the default `None` leaves every certified caller byte-identical;
* `CampaignExecution` gains `round_executions`, filled by `rounds.campaign_execution` with the
  per-round executions in round order **only when more than one round ran** — so a one-round
  aggregate remains that round's own object field for field (the `primary_reports` precedent,
  §21). It exists so the caller can reconcile what the runner ran with what it recorded;
* `run_p2_campaign` builds the recorder when a registry is open and requires `arrays_root` **before
  the first round** (the C6-R11 check moved one spend earlier), then hands each completed round to
  the unchanged `record_campaign_trials`. The success path makes **no second, aggregate write** —
  the aggregate's counting sources are exactly the per-round writes — so no attempt can be written
  twice; the returned `TrialRecording` sums the per-round `attempt_rows`/`array_pointers` and reads
  the [G p.26] counts once from the registry after the last round (the same read the single-shot
  path made after its one write). `require_registry_counts` (PD36) is unchanged, and an internal
  check refuses (`CAMPAIGN_COUNT_MISMATCH`) if the number of per-round recordings differs from the
  rounds the aggregate reports.

**What a refused campaign now leaves behind.** The campaign row (its `recorded` event); every
**completed** round's attempt rows with their full lifecycle events (`proposed -> … -> screened` /
`rejected` / `frozen_for_validation`, `running` for every completed or failed walk); both return
arrays per evaluated attempt, as written files under the same
`<arrays_root>/<campaign>/<attempt>_<column>.parquet` locations with the same bytes as the success
path, and their pointer/checksum rows; and the unchanged budget authority's
`evaluation_authorized` governance events for the work it authorized. (The Phase-1 recording writes
no `trial_specification` rows, before or after this change.) The record (`record.json`) and the
receipt are **not** written — the entry writes the record only after the loop returns, and the CLI
writes the receipt only after the entry returns; a refusal reaches neither — and the typed refusal
propagates unchanged (the production `ProposerError`, exit 3). The refusing round itself leaves no
attempt rows: its proposer refused before any execution existed, so there was nothing to record for
it; a round that raised inside the pipeline likewise produces no execution (its already-made
authorizations remain as governance events).

**One consequence for §15 (recorded, not changed).** `RegistryPriorEvaluations` reads the registry
live, so a later round of a reuse-enabled campaign now sees its own earlier rounds' rows. The guard
seeds only a prior attempt whose campaign **receipt** states this campaign's own input identity, and
`run_p2_campaign` does not write the receipt (the CLI writes it after the entry returns), so inside a
normal recorded campaign the resolution is exactly what it was: the current campaign's rows carry no
proof of identity and are skipped, and a genuinely prior campaign's rows resolve as before. The one
boundary is a campaign id whose receipt already exists from an earlier run: that run's receipt can
prove identity for the current run's own round-1 rows, which are exact duplicates at the same inputs
and may be reused under the option's own semantics — the option buys no evidence twice, and the
record names the attempt and campaign the evaluation lives in. None of this runs unless
`reuse_prior_evaluations` is declared (it is off on every certified path).

**The successful path's identity.** The recording-owned rows are unchanged: the same attempt rows
(and the same — empty, in the Phase-1 recording — specification rows), the same array
pointers/checksums/row counts and the same relative paths, the same event payloads and the same
published counts. For a **single-round** campaign (the certified
shape) even the **global insertion order of the append-only event log is identical** — the callback
fires after the round's authorizations and before the record write, which is exactly where today's
single write sat — and the before/after proof compares two recorded campaigns over one declared
site: every attempt row, specification row, array pointer (relative path, digest, byte count, row
count), every event row in insertion order, the four published counts, `budget_authorized` and the
`TrialRecording` mapping are identical between the pre-fix and post-fix trees. For a **multi-round**
campaign the rows are identical row-for-row and field-for-field and each entity's lifecycle is
identical, but the event log's **global insertion order necessarily differs**: round 1's events are
committed before round 2 runs (the whole point of the fix), where the old single-shot write appended
all attempt events after every authorization of the run. The declared order that carries meaning —
the rounds in round order, and within a round the candidates in declared order followed by that
round's neighborhood slots — is preserved, and the named identity test compares the attempt rows by
attempt id and the events per entity for that shape (and the single-round test compares the whole
log by insertion order).

**Scope.** In scope: `campaigns/runner.py` (the optional `round_recorder`, default `None`),
`campaigns/pipeline.py` (the `CampaignExecution.round_executions` field, default empty),
`campaigns/rounds.py` (the aggregate fills it for several rounds), and `phase1/campaign.py` (the
early `arrays_root` check, the per-round recorder, the summed recording and the round-count check).
Out of scope: the proposer/critic, the pipeline's stages and decision function, the registry schema
and the budget authority, and every certified caller — `run_campaign(rounds=1)` is the same path
with an unused callback, so the C6 fixture record (`41beacce…`) and the certification phase records
(`ebdfb193…`) re-verify byte-identically (the pins in `tests/unit/campaigns/test_c6_rounds.py`).

**Named tests.** `tests/unit/phase1/test_p2_per_round_registry.py`:
`::test_a_refused_second_round_keeps_the_first_rounds_rows_and_arrays` (the measured refusal shape:
round 1's exact attempt rows — hashes, outcomes, return vectors, trial ids, the seven neighborhood
walks — its lifecycle events, both arrays per evaluated attempt verified against their digests, and
the published counts survive a round-2 `RESPONSE_MALFORMED`);
`::test_a_successful_two_round_campaign_records_the_single_shot_registry` (a two-round campaign
whose rows span both rounds, compared with today's single-shot write of the same aggregate: attempts,
specifications, array pointers and relative paths, attempt events, counts, and the summed
`TrialRecording`); `::test_a_single_round_campaigns_registry_is_byte_identical_to_the_single_shot_write`
(the certified shape: the whole event log in insertion order and every row identical);
`::test_the_reuse_guard_resolves_a_refused_campaigns_round_one_evaluation` (the guard reuses all
nine evaluated specifications of the refused campaign's round 1 and walks nothing).

## 23. The funding panel: the two columns, the vocabulary and the certification event

The search's binding structural gap (D171's measured null) was the decision panel: it carried only
`close`/`eligible`/`quote_volume` while [G p.27]'s funding family (`past_funding_sum`, and
`volatility` over `ret_1d`) is a declared part of the grammar and of the [G p.28] start list. The
change is designed and measured in **`specs/funding_panel_design.md`**: it builds `funding_rate`
(the completed prior day's exact settlement sum, PD19) and `ret_1d` (`derive_returns(close)`),
publishes them with the windowed fields, and bumps `PANEL_CACHE_VERSION` to **`p2panel:v2`** (the
builder's conventions changed; every world's key moves and a v1 document is never served).

**Certification event (escalated, not forced).** The C6 certified fixture campaign's scripted
`past_funding_interaction` variants read exactly `rank(past_funding_sum(days=...))`; they used to
be refused by the pipeline's availability screen and now evaluate. The certified fixture record
therefore moves — measured: the fixture campaign's record digest `41beacce…` becomes
`82872d58…`, evaluated 9 -> 12, unique evaluations 14 -> 19, feasibility rejections 6 -> 4, frozen
families 2 -> 3 — and the phase-record pin `ebdfb193…` becomes `183979ba…`. Per the brief, the pins are **not**
edited here; the controller must re-issue the certification (and, if it is regenerated, the Gate C
record assembled from the phase evidence). The funding *panel's* own identity is not recorded in
those records, so the movement is the family becoming evaluable in the fixture's own scripted
draw, which is the intended effect of the change.

## 24. PD52's slot cap is enforced at admission, per candidate

**The finding (P1-REAL-0035, measured 2026-10-18).** A campaign ran ~75 minutes through 13
evaluations, the cost screens and every neighborhood batch, then refused **at the end**:

    CAMPAIGN_COUNT_MISMATCH: the neighborhood declares 9 slots, above PD52's cap 8

One candidate's declared variant constructed 9 PD52 slots (2 interior declared windows x 2 + 2
declared parameters x 2 + 1 universe variant). The cap check sat **inside the survivor loop**, after
every candidate had been evaluated and other survivors' slots had run, so a single over-cap
declaration discarded the entire campaign: zero registry rows, no record, ~$0.2 and the whole run
lost. `screen.neighborhood_slots` documented the `<= 8` cap but never enforced it; the only
enforcement was the late post-hoc check. [G p.29] settles the timing: "Choose neighborhoods before
evaluating them" — the declared construction is a property of the proposal, available as soon as
the variant compiles.

**The rule.** The declared construction is checked **at admission, per candidate**, with the same
`neighborhood_slots` call the study uses. A candidate whose declared windows and parameters
construct more than `neighborhood.variants_per_candidate_max` (8) slots is **refused alone**: the
campaign continues with the remaining candidates. The refusal is **pre-evaluation**, exactly like
the C6-R10 field check and the screen's first pass: `compiled=True`, the candidate's canonical hash,
a failed `FeasibilityOutcome` carrying the code and detail, no `_authorize` call, no walk. The
registry therefore records `proposed -> invalid` with its canonical hash and never a `running`
transition, and no evaluation authorization is consumed.

**The exit vocabulary.** The refusal is published as `admission:neighborhood_size_exceeded` —
`NEIGHBORHOOD_SIZE_EXCEEDED = "neighborhood_size_exceeded"` in `campaigns/pipeline.py` — and
`EXIT_STAGES` (`phase1/campaign.py`) carries `admission` between `compile_refused` and `duplicate`.
`pipeline_exits` branches on the code: the admission refusal gets its own stage because it is
neither a compile refusal nor a screen result. The refusal's detail is deterministic and exact, with
no timestamp and no run identity:

    the variant declares windows [2, 3] and parameters [('floor', Fraction(20000000, 1)),
    ('cap', Fraction(100000000, 1))], whose PD52 neighborhood constructs 9 slots, above the cap 8

The candidate's evidence row travels in the existing pre-evaluation list
(`record["feasibility_refusals"]`, written only when a refusal fired), so a campaign that refused
nothing keeps the certified record's key set byte for byte. The Phase-1 record's aggregated
`pipeline_exits` block is free-form and sums the new key unchanged.

**The backstop.** The survivor loop keeps the late check as defence in depth. It is now unreachable
for an admitted candidate (admission certified `<= 8`); if a code path ever slips through, the
campaign still refuses (`CAMPAIGN_COUNT_MISMATCH`) rather than run a study above PD52's cap. The
named test bypasses the admission guard and pins that the late check still fires with the exact
message.

**Scope and byte identity.** In scope: `campaigns/pipeline.py` (the admission helper, the shared
`_declared_neighborhood_slots` construction and the backstop), `phase1/campaign.py` (the exit
stage, the `pipeline_exits` branch and the evidence-list docstring) and one closed-set test that
enumerated the exit stages (`tests/unit/phase1/test_p2_campaign.py`, which gains `admission` in its
allowed set). Out of scope: the proposer prompt, `src/aiquant/search`, the decision function and the
survivor loop's outcomes. A campaign with no over-cap candidate takes the same path with one extra
pure construction per compiled candidate, so every certified pin is unchanged:
`tests/unit/campaigns/test_c6_rounds.py` and `tests/unit/phase1/test_phase1_record.py` re-verify
byte for byte.

**Named tests.** `tests/unit/campaigns/test_c6_neighborhood_cap.py`:
`::test_an_over_cap_candidate_is_refused_at_admission_and_the_campaign_continues` (the 9-slot
candidate refused with the exact detail and no authorization; the normal candidate evaluated and
studied; the record produced; every proposal classified once);
`::test_the_eight_slot_boundary_is_admitted_and_studied` (the cap is `>` 8, never `>=`);
`::test_the_late_backstop_still_refuses_a_campaign_when_admission_is_bypassed` (the defence in
depth, with the same `neighborhood_slots` reconstruction);
`::test_the_registry_reconciles_and_the_refused_candidate_never_ran` (one attempt row per candidate
plus the slots that ran, `proposed -> invalid` for the refused one, the registry's counts equal to
the pipeline's).

## 25. The shared-panel, day-chunked evaluator (WP `shared-eval`; the full design is `specs/shared_eval_design.md`)

**The measured problem.** The fork pool inherited the Python decision panel (1,461 rows × 209
instruments × 5 columns of `Fraction`/`bool`/`Missing`) and the loaded world. CPython's reference
counting dirties a page on every read, so copy-on-write does not hold: four workers pushed ~20 GB
into swap on a 16 GB host (D208), while two workers kept pageouts near zero (D209). The host has 12
cores; one evaluation is a sequential day-by-day exact walk of ~50–90 s. [G p.32]: "Measure memory
on a representative slice and **cap concurrent workers**"; [G p.25]: "Publish runtime and cost
alongside error/power estimates".

**The memory model.** The parent builds the panel exactly as before (`PanelCache.load_or_build` →
`build_decision_panel`), then `SharedPanel.from_build` publishes every cell to one
`multiprocessing.shared_memory` block as raw exact buffers: a rational cell is an `int64`
numerator/denominator pair, a Boolean one byte, and a missing cell a presence bit plus a [G p.7]
reason byte. `scan_int64_fit` refuses the whole panel (never approximates) if any numerator or
denominator does not fit signed 64-bit; on the real tape every column fits (the largest numerator
is `quote_volume`'s 27,845,696,641,988,071; the largest denominator `funding_rate`'s 100,000,000).
Spawned workers attach the block read-only and materialise exact values on demand; no Python-object
panel or world heap is inherited, so private worker memory is the interpreter plus one chunk's
working arrays. The account walk, the IC series, the summary/packet and every ledger, budget and
registry write stay in the parent.

**The chunking rule.** One evaluation's compiled expressions are evaluated over contiguous panel-row
chunks (`count = min(workers, rows)`; sizes differ by at most one). Each chunk reads
`max_lookback_days + 1` rows before its start — the extra row is the derived-return guard, so every
`ret_1d` the engine can read at a chunk's first desired row is derived from a real previous close —
and returns only its own rows. The engine is per-cell pure given those rows, so the concatenation
in chunk order is element-for-element the serial `score_rows` array; legs, the account walk, the
summary and every hash are then computed exactly as before. The two parallel paths are named in the
record: `workers_strategy = shared_panel_day_chunks` (the campaign path when `--workers > 1`;
`--workers 1` publishes nothing and stays the serial reference) and `fork_pool` (the C6 phase
driver and every caller without a shared panel). `MAX_WORKERS` is the user directive's 12 cores.

**The spawn requirement.** The chunk pool is `multiprocessing.get_context("spawn")`; workers
receive only a picklable `SharedPanelRef` and the compiled expressions, so no forked heap is
touched and the Windows path is not blocked. A worker exception propagates through `pool.map` and
the existing `_FailedEvaluation` capture records the same class and message the serial path would.

**The evidence.** The gates are measured by `scripts/shared_eval_gates.py` and pinned by
`tests/unit/test_shared_eval_gates.py` (presence-conditional on the gitignored tape) and
`tests/unit/search/test_panel_sharing.py` (the fixture world): recorded candidates from three
families re-evaluate to their recorded daily decimals and recorded Parquet digests; the serial and
chunked `result_hash` values are identical; 1/2/4/8 chunks agree; the fixture-world walk is
byte-identical; and the memory/timing table is the harness's own measured output. The arithmetic,
the frozen spec, the DSL and every canonical/result hash are unchanged.
