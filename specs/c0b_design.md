# C0b design — the measured partition lock, MERNE, the certification seed manifest and the spec freeze

Work package: **C0b** (`docs/plan_phase0c.md` §6 C0, second part; §9 step 5; D89–D94 froze the
plan). C0b is the part of C0 that C0a could not do: fill the **measured** blocks with numbers
measured from committed artefacts — the partition lock from PB1's source-by-instrument matrix and
MERNE from the frozen PB5 baseline report — draw the frozen certification seed manifest, and flip
`specs/search_spec.yaml` to `FROZEN_v1` through a byte-preserving leaf writer.

Authority: `docs/plan_phase0c.md` (PD30, PD39, PD46; C0 bullet (a) and its C0a/C0b split; §9 step
5); `docs/search_protocol.md` §(a), §(g), §11; `docs/charter_phase0c.md` §9; `specs/c0_design.md`
(C0a's design, the read-and-refuse patterns C0b continues); `specs/c6_design.md` C6-A3, C6-R12,
C6-R13 (`MANIFEST_NOT_FROZEN`, `SEED_MANIFEST_MISMATCH`, `DRAW_PROCEDURE_MISSING`). [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (v1.0, 4 Oct 2026, 39 pp.);
page numbers are PDF pages. [G] overrides everything else.

**Two phases.** Phase 1 (this landing) builds and proves everything that does not need the frozen
PB5 baselines: the partition lock measured from the committed PB1 matrix, the MERNE machinery
(with its report/freeze readers proven on synthetic reports shaped like the writers' output), the
seed-manifest drawer, the spec-filling tool, and the C0b orchestration/CLI — **without ever
writing the real `specs/search_spec.yaml`**. Phase 2 (after `reports/pb5/baselines.json` +
`baseline_freeze.json` exist) computes the real discovery-region drag and MERNE, writes the
`reports/gate_c/c0b/` artifacts, flips the spec, and reports every digest.

## 1. [G] pages read (and what each supplies here)

| Page | Provision used |
|---|---|
| **21** | "Lock the market-data cutoff and determine the first date meeting the coverage rules. Reserve a final 12-18 months or more as historical holdout if the available sample permits." The illustrative partition ("discovery through 31 December 2023, validation from 1 January 2024 through 31 March 2025, and holdout from 1 April 2025 through 30 September 2026"); "Begin discovery only when its audited universe exists; no symbol gets a fabricated pre-listing history"; "These dates are an example, not a claim that all required data have been acquired." Information-access rules and the prospective-region statement (protocol context only). |
| **25** | MERNE's charter: "Choose a minimum economically relevant net effect and document the sample size supporting its recovery"; "Suggested target: at least 80% recovery at the preregistered relevant effect, with a confidence interval"; "Separate calibration seeds from certification seeds … evaluate untouched certification seeds"; "Record model randomness, data-generator parameters and prompts as part of each campaign". |
| **35** | The starter manifest (`search`/`certification` blocks, already transcribed by C0a); "Dataset dates, exact fee schedules and an eligible sample cannot be resolved from a manifest alone. Fill those fields from the acquisition audit before preregistration." — the sentence C0b discharges for dataset dates and MERNE. |

The [G pp.21, 25] pages were read directly from the PDF before coding (phase-1 record in §10).

## 2. Decisions (each a recorded reading; nothing is guessed)

| # | Decision | Basis |
|---|---|---|
| C0b-1 | **Which partition leaves C0b fills.** The task names "`partition.*` (currently the PD30 illustrative dates with C0b notes)"; the PD30 illustrative dates (`discovery_end`, `validation_start`, `validation_end`, `holdout_start`, `holdout_end`, plus the planning-target rows) are **frozen PD30 values** that the lock is measured *against*, and the "C0b notes" live in the three `C0B-MEASURED` leaves. Reading: C0b fills `partition.market_data_cutoff`, `partition.first_discovery_date`, `partition.coverage_digest` — exactly the three leaves `aiquant.campaigns.runner._PARTITION_LOCK_PATHS` refuses on — and changes no illustrative date. | PD30; task; `runner.require_locked_partition` |
| C0b-2 | **PB1 coverage rules** (PD30 says "the last/first date meeting the coverage rules" and [G p.21] names the panel but not the rules — a genuine spec gap). Reading: the lock is measured on the **three required daily-bar feeds** PB2/PB5 consume (`um_klines` bars, `um_mark_price_klines` marks, `um_funding_rate` funding; `spot_klines` is the [G p.13] carry-leg slice, not a panel feed). The matrix's own granularity is the month: a feed **covers** a month **m** iff some monthly row has `m` in `[first_period, last_period]` and `m` not in `missing_periods`; **m** is a **panel month** iff every required feed covers it *and* at least one instrument is covered by all three feeds in it (a jointly covered instrument — the minimum for the PB5 books, which need bars, a settlement mark and realized funding for one name). A date meets the coverage rules iff its month is a panel month. `first_discovery_date` = the first day of the earliest panel month; `market_data_cutoff` = the last day of the latest panel month. Non-monthly rows (the incomplete-month daily slice) never extend the cutoff: an unclosed month is not a covered month, and the daily slice is recorded as a coverage fact. | PD30; [G p.21]; the committed matrix's own schema (PD1: schema detected per file, never assumed); PB2 §2.7 PD26 feeds |
| C0b-3 | **What "cannot support the partition" refuses.** The lock is refused, typed, when: the matrix is absent/unreadable/not `pb1_source_by_instrument_v1`; a required feed carries no monthly row; no panel month exists; the frozen request's dates are unordered/empty; the first panel date falls after the frozen `discovery_end` (no discovery region); a calendar month inside the frozen partition is not a panel month (a hole in the partition); the measured cutoff is before the frozen `holdout_end` (the panel cannot cover the frozen holdout — PD30's "re-locks before any search and records the deviation" is then the controller's action, never a silent holdout shrink); or the discovery region cannot hold the frozen walk_forward rule's ≥ `min_non_overlapping_test_blocks` non-overlapping `test_block_months`-month blocks (PD32: "the discovery region must support ≥4 blocks or C0 fails the partition check"). Defensive request checks (a frozen-request error, not a panel defect): every region ordered and non-empty; the holdout reserves ≥ 12 calendar months ([G p.21]'s 12–18-month reserve, S5). | PD30, PD32; [G p.21]; plan S5 |
| C0b-4 | **The coverage digest.** `partition.coverage_digest` = the **SHA-256 of the committed `reports/pb1/source_by_instrument.json` bytes** (`a961e63b…`, the digest the matrix's own `.md` companion states). This is "the digest of PB1's source-by-instrument matrix" literally (plan C0 (a); charter §9) and it is the only digest a reader can verify byte-for-byte against the committed artefact. The C0a note's "restricted to the partition evidence" is discharged **beside** it: the lock record additionally carries `evidence_projection_sha256`, the SHA-256 of the canonical JSON of the extracted partition-evidence projection (the panel months' per-feed and joint instrument counts, the required feeds, the matrix file digest) — the *facts the lock rests on*, which is what "the coverage evidence" means for a review. | plan C0 (a); charter §9; spec leaf note |
| C0b-5 | **The daily cost drag (PD46).** Reading: the drag is the **published no-cost arm minus the published 1x net arm** of the frozen xsmom baseline, per day, averaged over the locked discovery-region days: `mean(no_cost_daily_net_return − daily_net_account_return)`. Both series are [G p.16] report fields; the no-cost arm is the ratified E9 reading ("neither trading costs nor funding"), so the difference is the baseline's whole measured cost burden (trading costs **and** funding) at the decision's 1x scenario (PD42). The measurement additionally computes and publishes the decomposition `mean((funding + trading_costs)/denominator)` as evidence beside it. **MERNE = 2 × the drag** (PD46 verbatim). | PD46; [G p.16, p.25]; `docs/status.md` §5 (E9 reading) |
| C0b-6 | **Exact values in the spec.** The drag and MERNE are exact rationals (sums of the published readings over `n` days). No rounding is invented: the leaves carry the reduced **fraction string** (`"1234567/987654321"`; the form C6's fixture override already uses — `Fraction(str(value))` parses it exactly in `phases._merne_value`), and the artifact carries the 30-decimal rendering as a labelled display value. The *inputs* may themselves be the writer's 15-significant-digit renderings (C0b-18): the arithmetic over them stays exact, and the drag's precision provenance records how many contributing items were exact readings and how many were approximations — the leaf's note states it too, so the frozen spec is self-describing. | "No invented numbers"; D53 exact arithmetic; `FROZEN_OVERRIDES` precedent ("1/100"); C0b-18 |
| C0b-7 | **The per-day calendar of the frozen report.** The persisted `baselines.json` carries per-baseline daily series **without** a per-day date array (the writer's `BaselineSource.as_mapping`); the date-bearing fields are the per-baseline `eligible_count` mapping (`day → count`, populated on the real path) and the header (`sample_dates`, `decision_days`, `decision_span`). Reading: the readers resolve the calendar in this order — (1) the xsmom `eligible_count` keys when their count equals the series length and they are strictly increasing; (2) the header's contiguous span (`sample_dates` + `decision_days`, verifiable: `decision_days == (last − first).days + 1`); (3) otherwise **refuse** (`CALENDAR_UNVERIFIABLE`) — a drag that cannot be restricted to the discovery region is never computed over the full sample. When both routes are available they must agree (else refuse). | PD46 ("never a full-sample figure, which would leak validation/holdout cost information"); the writers' schema |
| C0b-8 | **What the MERNE input is.** The measurement requires **both** `reports/pb5/baselines.json` and `reports/pb5/baseline_freeze.json` (absent → typed refusal naming the path: [G p.16] freezes the baselines "before any agent search"), and cross-checks that the report's header identity equals the freeze's on **all five** `FREEZE_IDENTITY_KEYS` (`spec_path`, `spec_status`, `spec_file_sha256`, `spec_canonical_json_sha256`, **`code_commit`**) — a forged or mixed pair (a report from one commit with another commit's freeze) refuses; nothing downstream enforces that otherwise (the writer reads the commit at report time with `allow_dirty=True` and at freeze time with `allow_dirty=False` and never cross-compares). The freeze's `code_commit` must additionally match `^[0-9a-f]{40}$`: a `-dirty` or abbreviated freeze can never be accepted. Refusals: absent/unsupported report or freeze, xsmom absent, calendar unverifiable, discovery region not represented, drag ≤ 0 (a zero drag makes MERNE meaningless — refuse, never invent). | PD46; [G p.16]; adversarial review (BLOCKING, 2026-10-12) |
| C0b-9 | **The discovery-region restriction is structural.** `compute_merne` always takes the locked window (first discovery date, discovery end) and has **no** parameter or mode that computes over the full sample; the region is applied as a day filter before any statistic. The tests prove a full-sample input is refused through the missing-calendar and empty-region paths. | PD46; task ("a full-sample drag input must be REFUSED, not silently used — prove it") |
| C0b-10 | **The certification seed-manifest drawer forks nothing.** C0b calls C6's own `seeds.seed_blocks_from_spec` (designs and counts from the frozen leaves), `seeds.draw_manifest` (the spec's `seeds.certification_draw_procedure` read-and-refuse, `DRAW_PROCEDURE_MISSING`), `SeedManifest.sha256()` and `seeds.FrozenManifestIdentity`. C0b adds only: the two declared identity inputs (`manifest_id`, `frozen_at` — CLI-required, no defaults), the canonical **draw-procedure text** composed from C6's own constants, and the three spec leaves. The identity is hashed over the manifest's canonical JSON (`sort_keys`, `(",", ":")`, `ensure_ascii False`) exactly as `SeedManifest` defines it. | C6-A3, C6-R12/R13; PD39; task ("reusing C6's manifest code — do not fork it") |
| C0b-11 | **The chicken-and-egg of the draw procedure.** `draw_manifest` reads the procedure from the spec, so the freezer fills the procedure leaf **first** into a provisional text, parses it, draws — and then applies the full fill set (procedure + pins + measured values + status) to the **original** text in one deterministic pass. Stage 2 does not touch any leaf the draw depends on, so the drawn manifest equals the one a run re-derives from the frozen spec; the freezer recomputes the identity from the final text and asserts the pins match (a third-pass self-check, printed). | C6-A3; determinism |
| C0b-12 | **The enumerated fill set.** Exactly these leaves (tests pin the set): `metadata.status` → `FROZEN_v1`; `metadata.c0a_draft_scope` → the C0b completion value; `partition.market_data_cutoff`, `partition.first_discovery_date`, `partition.coverage_digest`; `merne.measured_daily_cost_drag`, `merne.merne_value`; `unresolved.c0b_measured_blocks` → the completion record (its C0a note claims the spec "stays DRAFT_v1 … until C0b completes", which the flip makes false; the path is kept, no rename); and four **new** leaves inserted at the end of the `seeds` section, after the C0B-FROZEN reservation comment: `seeds.certification_draw_procedure`, `seeds.certification_manifest_id`, `seeds.certification_manifest_frozen_at`, `seeds.certification_manifest_sha256`. Every other byte of the file (comments included) is preserved: the writer replaces leaf **bodies** (the lines after a leaf's key line) and inserts whole blocks, never re-serialises the YAML. | task; C6-R13; spec `metadata.c0a_draft_scope` note |
| C0b-13 | **Leaves that keep their C0a text.** The `C0B-MEASURED` marker must not survive on a filled leaf; the filled notes say "measured in C0b" and name the artifact. `generator.fitted_vector` stays `unresolved` (C5's, not C0b's — C0a ambiguity 3). The frozen partition dates' C0a notes are untouched (byte preservation; their "user review pending" text remains the controller's label). | C0a-5/6; plan §9 step 5 |
| C0b-14 | **Phase 1 writes nothing real.** No phase-1 code path writes `specs/search_spec.yaml`, `reports/gate_c/c0b/` or any `data/` file; the write/freeze modes refuse while an input is missing (phase 1: the PB5 report). Every phase-1 exercise runs on `tmp_path` copies with synthetic inputs. | task |
| C0b-15 | **Determinism everywhere.** No module reads a clock: the seed manifest's freeze instant, the fill notes' date text and the artifact content are declared inputs; the partition lock and MERNE are pure functions of the committed/synthetic inputs; two runs produce byte-identical outputs (`make c0b` twice, and the write/freeze paths in tests). | plan §1 rule 9; [G p.3] |
| C0b-16 | **The spec hash does not depend on the checkout path.** The filled leaves' notes carry the evidence *digests* and the `reports/gate_c/c0b/` artifact reference, never the absolute paths of the inputs (the paths are recorded in the artifact's own `manifest.json`). The notes also stay single-line and free of the `C0B-MEASURED` marker. Two runs from different directories therefore produce the same frozen text and the same canonical hash. | "a change needs a new version and a written reason" [G p.9]; determinism; C0b-15 |
| C0b-17 | **The freeze is a one-way transition.** `plan_freeze` refuses a spec already at `FROZEN_v1` (`SPEC_ALREADY_FROZEN`): after the flip, the artifact can be re-written (`--phase write`, byte-identical), but a spec change needs a new version, never a second run of the flip. | `metadata.changes_need_new_version`; [G p.9] |
| C0b-18 | **The published number shapes (the measured input contract).** A real completed 200-day PB5 probe measured that the per-day series' exact texts exceed 200 characters from ~day 71 onward (the last value ~4,777 chars and growing with the span), so the writer publishes any exact number in one of two documented shapes — the PB5 report uses `aiquant.runs.numbers.exact_number_json` with a character limit, plain exact strings when the text fits and, for a longer one, the encoded mapping. The MERNE reader **accepts both per item**: (a) a plain exact string, parsed exactly; (b) a mapping whose keys are drawn from `{fraction, fraction_sha256, fraction_chars, decimal, decimal_is_exact}` and which must carry `decimal` (a string) and `decimal_is_exact` (a bool) plus **exactly one** of `fraction` (the exact text, used in preference to the decimal; `fraction_chars` is only allowed beside `fraction_sha256`) or `fraction_sha256` (a lowercase 64-hex digest, optionally with a positive-int `fraction_chars`). For an encoded item the value used is `Fraction(decimal)`; a `decimal_is_exact: true` item's decimal **is** the exact value at that precision (never re-derived) and its `fraction_sha256` must equal `runs.numbers.fraction_sha256(Fraction(decimal))` — re-derived and matched, else `NUMBER_DIGEST_MISMATCH`; a `decimal_is_exact: false` item's decimal is the writer's 15-significant-digit rendering, used as published. Any other shape (unknown keys, a missing `decimal`, a bare digest, a non-bool flag, both `fraction` and `fraction_sha256`, a malformed digest, a lone `fraction_chars`, a list/int/null/bool/float item, a `fraction` that contradicts an exact decimal) **refuses typed** (`NUMBER_SHAPE_UNSUPPORTED`) naming the series and the item index — an item is never silently skipped, no series is truncated, and no full-sample or raw-value figure is ever substituted. Three further boundaries (review round, 2026-10-12): (i) `cost_scenarios.x1` whose length differs from `daily_net_account_returns` **is a disagreement** (`X1_ARM_MISMATCH`, item for item) — never silently `None` and never an untyped `IndexError`, and `SeriesPrecision.select` refuses an out-of-range index typed as a second line of defence; a present `cost_scenarios` that is not a mapping refuses (`REPORT_SCHEMA_UNSUPPORTED`); (ii) the writer publishes a **scalar** (`denominator_usd`, `starting_equity_usd`, `equity_usd`) through `baselines.exact.exact_text` → `runs.numbers.exact_text`, which above the limit is the **opaque** single-key form `{"fraction_sha256": …}` (deliberately no `fraction_chars`, no decimal — the writer documents the cost): the reader accepts an opaque `denominator_usd` **only when a readable published field of the same value verifies the digest** — the xsmom source's `starting_equity_usd` *is* its denominator, so the digest is re-derived from that field with `runs.numbers.fraction_sha256` (and `fraction_chars`, when present, matched against `exact_fraction_chars`) and the item is recorded as `opaque_digest_verified` (an exact item); a digest no readable field verifies, or a companion that is itself opaque, refuses (`NUMBER_SHAPE_UNSUPPORTED`) — for the frozen xsmom baseline the denominator is the 100000 starting equity, so this is the plain-string path in practice; (iii) a reading beyond CPython's int-to-str digit guard (4300) cannot be parsed and refuses typed (documented bound: the published 15-significant-digit decimals and the exact terminating readings stay far below it, and a value the guard would block is only ever published in the digest form, which the reader takes without converting it to text — no `sys.set_int_max_str_digits` call exists in this package). The reader records per series how many items were exact (plain text, `fraction`-carrying, or digest-verified exact decimal) and how many were rounded decimals (:class:`SeriesPrecision`), sliced to the locked discovery window for the drag's inputs, and publishes that provenance in `reports/gate_c/c0b/merne.json` (`drag.precision`) and in the frozen leaf's note. The PB5 report's per-day `equity_usd` may take the same encoded form; C0b does not read it. | the controller's measured PB5 finding and ruling (2026-10-12); `aiquant/runs/numbers.py::exact_number_json`; PD46 discipline unchanged |
| C0b-19 | **The flip's ordering, staleness and post-flip consistency** (adversarial review, 2026-10-12). Three named rules, all consumer-side. (1) **Staleness:** `plan_freeze` refuses when the text on disk is not the measured one — the canonical hash must equal `measurement.spec_sha256` (`SPEC_DRIFT`) *and* the raw file bytes must equal `measurement.spec_file_sha256` (`SPEC_DRIFT` again; a comment-only edit is invisible to the canonical hash, and the flip records the before-hash of the text it actually flips). The measurement records both hashes. (2) **Stage, validate, commit:** `apply_freeze` writes the filled text to `<spec>.c0b-pending`, re-loads it through the real loader (**`FROZEN_v1`**), verifies its canonical hash against the plan (`STAGED_SPEC_INVALID`) and re-derives C6's identity round trip — only then does `os.replace` commit it; any failure removes the staging file, so a failed flip never leaves a `.c0b-pending` beside the spec or a half-flipped spec in place. (3) **Flip first, then publish:** the `freeze` stage commits the flip before writing any artifact, so a failed write leaves a frozen spec recoverable by `--phase write` and never artifacts asserting a freeze that did not happen; `write_artifacts` writes each file through `<file>.pending` + `os.replace` (a reader never sees a half-written artifact) and refuses with `FROZEN_LEAVES_CONTRADICTION` when the spec is `FROZEN_v1` and this measurement's leaf values disagree with the frozen ones (a re-run against a regenerated report can never publish evidence against the frozen record); the manifest records the plan's own `sha256_before` (the raw bytes that were flipped) and `sha256_before_canonical`/`sha256_after`, never a hash of a text that was never flipped. | the review's p5/p7 probes; design §6; [G p.9] (`changes_need_new_version`), [G p.16] |

## 3. Data contracts

Module layout (new files under `src/aiquant/search/`):

| Module | Owns |
|---|---|
| `partition.py` | the matrix reader, the month-coverage measurement, `PartitionRequest` (from the frozen spec), `PartitionLock` (+ its evidence projection), the typed refusals |
| `merne.py` | the PB5 report/freeze readers, the xsmom series + calendar resolution, the discovery-region drag, `MerneMeasurement`, the typed refusals |
| `certification_manifest.py` | the declared draw-procedure text, the drawer over C6's `seeds`, the identity → spec-leaf values, the round-trip check against C6's `frozen_manifest_identity`/`require_manifest_identity` |
| `spec_fill.py` | the byte-preserving leaf writer: the line scanner (`leaf_paths`, `leaf_bodies`, `leaf_spans`), `LeafFill`, `apply_fills` (replace a leaf body / insert reserved leaves); the enumerated fill set builder lives in `c0b.py` |
| `c0b.py` | the orchestration: `measure` (lock + MERNE + drawn manifest through the C0b-11 provisional route, collecting typed refusals), the enumerated `spec_fills`, the artifact renderers/writers, `plan_freeze`/`apply_freeze`/`validate_frozen_spec` |
| `c0b_cli.py` | `make c0b` entry: `--phase measure|write|freeze`, paths, `--manifest-id`, `--manifest-frozen-at` |

* **`PartitionRequest`** — `{discovery_end, validation_start, validation_end, holdout_start,
  holdout_end: date, min_blocks: int, block_months: int}`, built from the spec's frozen leaves
  (`partition.*`, `walk_forward.min_non_overlapping_test_blocks`, `walk_forward.test_block_months`)
  by `partition_request_from_spec`, which raises `PARTITION_SPEC_UNRESOLVED` (naming the leaf) when a
  leaf is missing or unresolved.
* **`MonthCoverage`** — `{month: "YYYY-MM", instruments_by_feed: Mapping[str, int], jointly_covered:
  int}`; **`PartitionLock`** — `{first_discovery_date, market_data_cutoff: date, regions:
  tuple[RegionCoverage, ...], matrix_path: str, matrix_sha256: str,
  evidence_projection_sha256: str, panel_months: int, discovery_blocks: int,
  unclosed_month_slice: Mapping | None, months: tuple[MonthCoverage, ...]}` with `as_mapping()` (the
  artifact body) and `fills()` → the three leaf values (dates as ISO strings, digest as hex).
* **`SeriesPrecision`** — `{series: str, kinds: tuple[str, ...] (one `ITEM_KINDS` entry per item,
  in series order), per_day: bool = True}` with `items`, `exact_items`, `decimal_rounded_items`,
  `count(kind)`, `select(indices)` (a scalar is returned unchanged) and `as_mapping()` — the drag's
  precision provenance (C0b-18).
* **`XsmomDailySeries`** — `{days: tuple[date, ...], net_returns, no_cost_returns: tuple[Fraction,
  ...], funding_usd, trading_costs_usd: tuple[Fraction, ...], denominator_usd: Fraction,
  calendar_source: str, x1_matches_net: bool | None, precisions: tuple[SeriesPrecision, ...]}`
  (one per parsed series incl. `denominator_usd` and, when present, `cost_scenarios.x1`) with
  `precision(series)`; **`DiscoveryCostDrag`** — `{days_covered: int, region_days: int, first_day,
  last_day: date, drag_daily: Fraction, funding_daily: Fraction, trading_cost_daily: Fraction,
  precisions: tuple[SeriesPrecision, ...] (sliced to the window), drag_inputs_exact: bool}` with
  `decimal_rounded_items`, `precision_summary()`;
  **`MerneMeasurement`** — `{drag: DiscoveryCostDrag, merne_value: Fraction, report_path,
  report_sha256, freeze_path, freeze_sha256, discovery_first_day, discovery_last_day: date,
  calendar_source: str}` with `fills()` → the two leaf values as reduced fraction strings and
  `as_mapping()` for the artifact (whose `drag.precision` block carries the per-series provenance).
* **`LeafFill`** — `{path: str, value: str, source: str, note: str | None, insert_after: str |
  None}`; values are **strings only** (every C0b fill is a quoted string; the renderer refuses a
  non-string so no YAML float can ever be written), rendered `key:\n  value: "<json string>"\n
  source: "<json string>"\n note: "<json string>"`.
* **`C0bMeasurement`** — `{spec_path: str, spec_status: str | None, spec_sha256: str | None
  (canonical), spec_file_sha256: str | None (the raw bytes read, the staleness check's second
  key), lock: PartitionLock | None, merne: MerneMeasurement | None, manifest:
  DrawnCertificationManifest | None, refusals: tuple[tuple[str, str], ...] (code, message),
  manifest_identity_declared: bool}`; `complete` iff all three blocks are present.
* **The artifact writers** — `artifact_mappings(measurement, *, spec_sha256_before=None,
  spec_sha256_after=None)` and `write_artifacts(measurement, *, out_dir, spec_sha256_before=None,
  spec_sha256_after=None)`; `frozen_leaf_contradictions(measurement)`; `plan_freeze` →
  `apply_freeze` (stage/validate/commit) → `validate_frozen_spec` (design C0b-19).

Units are in the names (`days_covered`, `drag_daily`, `matrix_sha256`, `frozen_at_utc`); every
measured ratio is a `Fraction`; every date a `datetime.date`; missing is `None` + a reason, never 0.

## 4. Invariants

1. The lock's three regions are the frozen request's, and `first_discovery_date <=
   market_data_cutoff`; the frozen partition lies inside `[first_discovery_date,
   market_data_cutoff]` (enforced by the refusals: no hole, cutoff ≥ holdout end, discovery
   non-empty).
2. The evidence digest is the matrix file's SHA-256; the projection digest is a pure function of
   the measured facts (two measurements of the same file are byte-identical).
3. The MERNE drag is computed **only** over days inside the locked discovery window; the day
   count, first/last covered day and the region size are published.
4. MERNE = 2 × drag exactly (`Fraction` arithmetic; no float anywhere on a decision path).
5. The drawn manifest equals the one C6 re-derives from the frozen spec: `require_manifest_identity`
   passes against the pins; the drawn id/frozen_at/sha256 are the leaves' values verbatim.
6. `apply_fills` changes no byte outside the enumerated leaves' bodies and the inserted blocks;
   every other leaf node is canonically identical; two applications are byte-identical; the result
   re-parses through the real loader with status `FROZEN_v1` and `--require-frozen`s cleanly.
7. No phase-1 code path writes the real spec or any real data file.
8. Every published item of a series the drag reads is **validated and counted**: the item count
   equals the series length (never truncated, never skipped), each item is one of the two documented
   shapes, and an encoded `decimal_is_exact: true` item's digest is re-derived and matched. The
   drag's precision provenance (exact vs rounded items per series, sliced to the locked window) is
   published in the artifact and stated in the frozen leaf's note.

## 5. Failure modes (typed refusals)

`PartitionLockRefusal`: `MATRIX_MISSING`, `MATRIX_SCHEMA_UNSUPPORTED`, `REQUIRED_FEED_MISSING`,
`NO_PANEL_MONTH`, `PARTITION_REQUEST_INVALID` (regions unordered/empty, holdout reserve < 12
months), `DISCOVERY_REGION_EMPTY`, `PANEL_GAP_IN_PARTITION`, `CUTOFF_BEFORE_PARTITION_END`,
`DISCOVERY_BLOCKS_INSUFFICIENT`, `PARTITION_SPEC_UNRESOLVED`.

`MerneRefusal`: `REPORT_MISSING`, `REPORT_SCHEMA_UNSUPPORTED` (the series/field structure: a
missing or empty series, unequal lengths, a non-positive or unparseable denominator, an item text
that is not a number), `FREEZE_MISSING`, `FREEZE_SCHEMA_UNSUPPORTED`, `FREEZE_REPORT_MISMATCH`,
`XSMOM_ABSENT`, `CALENDAR_UNVERIFIABLE`, `DISCOVERY_REGION_NOT_REPRESENTED`, `X1_ARM_MISMATCH`,
`NUMBER_SHAPE_UNSUPPORTED` (an item that is neither documented shape; C0b-18),
`NUMBER_DIGEST_MISMATCH` (an exact-decimal item whose re-derived digest disagrees), `NON_POSITIVE_DRAG`.

`C0bRefusal`: `SPEC_MISSING`, `SPEC_ALREADY_FROZEN`, `SPEC_DRIFT` (the stale-text refusal of
C0b-19: the canonical hash or the raw bytes differ from the measurement's),
`STAGED_SPEC_INVALID` (the staged flip did not reproduce the planned canonical hash),
`FROZEN_LEAVES_CONTRADICTION` (an artifact write whose measurement disagrees with the frozen
spec's enumerated leaves), `MANIFEST_IDENTITY_NOT_DECLARED`, `MEASUREMENT_INCOMPLETE`, plus the
spec-fill errors `SpecFillError` (path not found / not a leaf / unknown anchor / a fill that
replaces and inserts at once / duplicate path / unsupported line / odd or skipped indentation /
non-string or multi-line value / a fill whose target is a section). C6's `CampaignRefusal`s
(`DRAW_PROCEDURE_MISSING`, `SEED_REUSED_ACROSS_BLOCKS`, `MANIFEST_NOT_FROZEN`,
`SEED_MANIFEST_MISMATCH`) pass through unchanged (the C0b refusal tuple records their codes
verbatim). The `c0b_cli` boundary additionally catches bare `ValueError` (a malformed input no
reader typed yet) and `SealedAccessError` — the command refuses with the message, never a
traceback. `PartitionLockRefusal._require_month`'s failure is `PARTITION_REQUEST_INVALID` (a month
argument is request-shaped input; the matrix reader validates periods with its own regex, so no
matrix is in play there).

Every refusal message names the input path or the measured fact it refuses on; nothing is
retried, no test is loosened, a refusal is data (printed by `c0b_cli`), never an exception leak.

## 6. The spec flip (order and mechanics)

1. `measure` — read the spec (either status), build the request, measure the lock from the matrix
   (refusals collected), read the PB5 report + freeze and measure MERNE (refusals collected),
   attempt the manifest draw when the identity inputs are declared (through the C0b-11 provisional
   copy, so the DRAFT spec's missing draw-procedure leaf does not block the phase-2 dry run).
2. `write` — refuse unless the measurement is complete; render and write
   `reports/gate_c/c0b/partition_lock.json|.md`, `merne.json|.md`, `manifest.json` (the dependency
   manifest: spec path/status/sha256 before and after, matrix path/sha256, report + freeze
   path/sha256, the drawn manifest's canonical JSON + sha256, the declared identity, the exact
   command). Byte-identical on re-run.
3. `freeze` — plan → **flip → validate → commit** → write: the enumerated fills (C0b-12) are
   staged (`<spec>.c0b-pending`), re-loaded as `FROZEN_v1`, hash-checked against the plan and
   identity-round-tripped, and only then `os.replace`d into place; the artifacts are written
   **after** the flip with the plan's own before/after hashes (C0b-19), and a failed write leaves
   the frozen spec recoverable by `--phase write`; the command prints before/after canonical
   hashes and the fill list and re-loads the written file through the loader's own gate.
4. `make c0b` runs `--phase measure` by default (read-only, exit 2 while a block is unavailable:
   phase 1's honest output); `C0B_ARGS="--phase freeze --manifest-id … --manifest-frozen-at …"`
   performs the phase-2 freeze.

## 7. Acceptance map

| Plan / task acceptance | Where satisfied |
|---|---|
| Plan §6 C0 (a): the partition lock and its coverage evidence (PD30; digest of the PB1 matrix) | `partition.py` + `tests/unit/search/test_c0b_partition.py` (real-matrix measurement test; every refusal); the phase-2 artifact |
| Plan S5: lock the cutoff, the first coverage-rule date, the 12–18-month reserve, planning targets only | `partition_request_from_spec` (reserve check), `measure_partition_lock`; tests |
| Plan §6 C0 / §9 step 5: MERNE from the PB5 report, restricted to the discovery region | `merne.py` + `tests/unit/search/test_c0b_merne.py` (synthetic reports in `tmp_path`; the full-sample refusal proven) |
| The measured input contract (plain and encoded number shapes; the precision provenance) | `tests/unit/search/test_c0b_merne.py`: the mixed-shape test (early plain, later encoded — the measured ~day-71 shape; the drag equals the all-plain value and every item is counted), the rounded-item test (the published 15-digit reading enters the mean, `drag_inputs_exact` false, the counts recorded), the digest-verification and tampered-digest tests, the fraction-carrying-item test, the encoded-x1 test, the 16-case unsupported-shape parametrization and the index-naming no-skip test; `test_c0b_manifest_and_freeze.py::test_the_merne_note_carries_the_precision_provenance` |
| The C6 refusal codes C0b discharges (`PARTITION_NOT_LOCKED`, `MERNE_NOT_FROZEN`, `DRAW_PROCEDURE_MISSING`, `MANIFEST_NOT_FROZEN`) | the phase-2 flip + the round-trip test: C6's own `runner.require_locked_partition`, `phases._merne_value`, `seeds.frozen_manifest_identity`, `seeds.require_manifest_identity` are invoked on the filled spec copy and pass |
| byte preservation ("every leaf outside the enumerated set is byte-identical"; two runs byte-identical) | `spec_fill.py` + `tests/unit/search/test_c0b_spec_fill.py` (raw text outside the edited spans; canonical node equality for every other leaf; double-application equality; `--require-frozen` acceptance) |
| Phase 1 exercises the fill tool on a copy with synthetic values; never the real spec | every phase-1 test uses `tmp_path` (the real matrix is only read); `freeze`/`write` refuse without the PB5 report; the real spec's status stays `DRAFT_v1` (asserted) |
| Determinism | `test_the_real_matrix_measurement_is_deterministic` (partition), `test_the_measurement_is_deterministic` + `test_the_real_measurement_is_deterministic` (MERNE/orchestration), `test_two_applications_are_byte_identical` (fill), `test_the_artifacts_are_written_deterministically` (write), `test_the_flip_is_deterministic_on_copies` (freeze) |
| The canonical hash changes only through the enumerated leaves | `test_the_canonical_tree_changes_only_on_the_enumerated_leaves` (every other leaf node identical; the new paths are exactly the four `seeds` leaves) |
| The forged report/freeze pair refuses (BLOCKING) | `test_a_forged_report_freeze_pair_refuses` (both commits in the mismatch list), `test_a_freeze_without_a_clean_full_commit_refuses` (dirty/short/uppercase/empty) |
| The discovery-region END wiring is pinned (MAJOR) | `test_the_discovery_region_end_is_the_frozen_partition_not_the_cutoff` (the artifact's `discovery_region.last_day` = the frozen end, `region_days` = 1461, the covered last day = the series' own; the reviewer's `mutate_last` plugin now fails the suite) |
| A length-mismatched 1x arm refuses typed (MAJOR) | `test_a_length_mismatched_x1_arm_refuses_typed` (short and long), `test_a_non_mapping_cost_scenarios_refuses`; `SeriesPrecision.select` refuses an out-of-range index typed |
| The scalar (opaque) shape rule | `test_the_opaque_denominator_digest_is_accepted_only_when_verified`, `test_an_opaque_denominator_that_no_readable_field_verifies_refuses`, `test_an_opaque_denominator_with_an_unreadable_companion_refuses`, `test_an_unsupported_opaque_denominator_refuses` |
| No untyped leak from a malformed matrix or spec | `test_a_non_int_matrix_files_field_refuses`, `test_a_non_int_walk_forward_leaf_refuses`, `test_the_cli_boundary_refuses_an_untyped_value_error` |
| The flip refuses a stale text and stages safely | `test_a_concurrently_edited_spec_refuses_the_flip` (byte and canonical drifts), `test_a_failed_stage_leaves_no_pending_file_and_no_flip` |
| The freeze ordering and the post-flip consistency | `test_the_artifact_manifest_names_the_text_that_was_flipped`, `test_the_flip_commits_before_the_artifacts_are_written`, `test_a_post_flip_rewrite_that_contradicts_the_frozen_leaves_refuses`, `test_a_post_flip_write_of_the_same_measurement_passes` |
| `uv run ruff check . && uv run ruff format --check .`, `mypy --strict src`, targeted pytest | the phase-1 verification record (final report) |

## 8. Out of scope (unchanged)

Gate B, the C6 certification runs, the sealed holdout, the PB6 record, the generator vector (C5),
and any change to `tests/fixtures/hand/**` (fixture-author territory; the phase-2 flip's
fixture-touch list is reported, never edited here).

## 9. The phase-2 flip's touch list (pre-identified; NOT edited in phase 1)

Executed in phase 2 on 2026-10-15; the record, the extra files the flip invalidated beyond this
list and the escalations are in §10c.

Every entry below is a consequence of the state change DRAFT_v1 → FROZEN_v1 with the measured
values; each is updated to assert the **new** truth with the same strength (never weakened, never
skipped), and the list was checked against the files that read the real spec or name its status.

| File | Why | Action for phase 2 |
|---|---|---|
| `tests/unit/search/test_search_spec.py` | `test_the_real_spec_is_draft_and_refused_for_campaign_use` asserts DRAFT and the refusal; `draft_spec()` rewrites `value: "DRAFT_v1"` (the replace target stops matching); `test_cli_prints_the_hash_and_status_for_the_draft` asserts the DRAFT status line; `test_cli_require_frozen_refuses_the_draft` asserts the real spec is refused; `test_cli_require_frozen_allows_a_frozen_copy` rewrites the DRAFT value; `test_the_c0b_measured_blocks_carry_no_value` asserts the six unresolved marked leaves; `test_every_unresolved_item_is_one_of_the_named_placeholders` asserts the seven unresolved paths | the frozen-state assertions: the real status is `FROZEN_v1`, `load_frozen_search_spec` accepts it, the CLI's `--require-frozen` passes on the real spec and refuses a DRAFT **copy**, the measured values are asserted literally, the unresolved set shrinks to `generator.fitted_vector` |
| `tests/unit/test_traceability_phase0c.py` | `test_the_two_c0b_blocks_are_marked_measured_and_carry_no_value` asserts H123/H124 carry `C0B-MEASURED (no value)` and their leaves stay unresolved | the rows' measured values + status are asserted instead |
| `tests/unit/test_phase0c_documents.py` | `test_the_draft_status_refuses_campaign_use` asserts "DRAFT" in the charter and the protocol; `test_the_spec_is_draft_with_the_two_measured_blocks_unfilled` asserts the DRAFT spec text | the post-flip document state (the documents' status text is updated with it) |
| `docs/traceability.md` H123/H124, T140 | the register rows' values/status | filled by the same landing |
| `docs/search_protocol.md` (status block, §(a), §(g), §11) and `docs/charter_phase0c.md` (status block, §9) | the C0a documents state the DRAFT/C0B-MEASURED placeholders | updated to the measured/`FROZEN_v1` state (the measured numbers cited, the placeholders closed), in the same commit as the flip |
| `tests/unit/campaigns/support.py` (`FROZEN_OVERRIDES`) | overrides the C0B-MEASURED leaves; still valid (`_set_value` replaces resolved leaves too) but the module docstring says "the real spec is DRAFT" | docstring refresh only; the overrides keep working (phase-2 verification re-runs the C6 suite) |
| **Hand fixtures (fixture-author territory — never edited by C0b)**: `tests/fixtures/hand/c1/00_inputs.yaml` line 23 and `tests/fixtures/hand/c6/SCHEMA.md` line 15 name `specs/search_spec.yaml (DRAFT_v1)` as a provenance note | the note becomes stale after the flip; **no test asserts the string** (checked) | listed for the controller: a cosmetic fixture-note update for the fixture-author, no functional dependency |
| **C0b's own suite pins the pre-flip state** (review round, 2026-10-12): `tests/unit/search/test_c0b_spec_fill.py` (`test_the_real_spec_still_loads_unchanged`, the loader-agreement checks), `tests/unit/search/test_c0b_manifest_and_freeze.py` (`test_the_real_measurement_collects_the_phase1_refusals`, `test_the_real_measurement_draws_the_manifest_through_the_provisional_route`, `test_the_enumerated_fill_set_is_exactly_the_designs_set`'s DRAFT assertions) | they assert `DRAFT_v1` / the unresolved leaves / the phase-1 refusals of the real spec | at phase 2 the pre-flip assertions move to a **DRAFT copy** fixture in `tmp_path` (the flip's own tests already run on copies); the real-spec assertions become the frozen-state ones (measured values, `FROZEN_v1`, `--require-frozen` accepted) |
| **P1's `tests/unit/search/test_p1_dry_run_cli.py`** (the Phase-1 dry-run CLI, in flight at review time; lines ~136–150 assert the real spec is refused as DRAFT) | the same state pin, in another work package's suite | listed for the controller: P1's suite re-run on the merged tree at phase 2, its DRAFT-refusal assertion flipped to the frozen state (or moved to a DRAFT copy) |

## 10. Phase-1 measurement record (real matrix; not yet bound into the spec)

Measured 2026-10-12 by `uv run python -m aiquant.search.c0b_cli --phase measure --json` from the
committed `reports/pb1/source_by_instrument.json`
(sha256 `a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165`; evidence-projection
digest `f0fdd88519801f3b051c73f22c7c13477461145a2c54fe6201c4fb4ae66e1d45`) with this module:

* required feeds' monthly coverage: `um_klines`, `um_mark_price_klines`, `um_funding_rate` each
  cover **2020-01 … 2026-09** (81 months, no missing month inside the span);
* panel months (all three feeds + ≥ 1 jointly covered instrument): 81, contiguous,
  `first_discovery_date = 2020-01-01`, `market_data_cutoff = 2026-09-30` (the PD30 target);
* region facts (panel months / days / jointly covered min–median–max): discovery
  48 / 1461 / 11–144–292; validation 15 / 456 / 267–325–455; holdout 18 / 548 / 476–1183/2–779;
* discovery region 2020-01-01..2023-12-31 = 48 months → 8 six-month blocks (≥ 4, PD32 holds);
* the unclosed trailing slice (2026-10-01..2026-10-09, 913 `um_klines` daily rows) does not
  extend the cutoff;
* the measured lock therefore supports the frozen partition (holdout 2025-04-01..2026-09-30 fully
  inside the panel).

The three leaf values this produces (`partition.first_discovery_date = 2020-01-01`,
`partition.market_data_cutoff = 2026-09-30`, `partition.coverage_digest = a961e63b…`) are **not
written** to the spec in phase 1 (C0b-14); the phase-2 `freeze` writes them together with the
MERNE values, the four `seeds` leaves and the status flip, and the `reports/gate_c/c0b/` artifacts
carry this record.

## 10b. The phase-1 landing record (commands and their real output)

Base: the C0b work branch is `claude/phase0b`'s tip `98eb5ee` **plus the queued C6 review-fix
commit `c2653f5`** (`docs/status.md` §2/§7: "fixes verified, merge queued"). C0b's design cites
C6-R12/R13 (``MANIFEST_NOT_FROZEN``, the three identity leaves) and the C6-A3 draw procedure as
C0b's contract, and those exist only at `c2653f5`; the merge was clean, and the phase-1 commit
sits on top of it. The PB5 pair window was still running throughout (C0b touches neither the pair's
worktree nor its inputs).

| Command | Result |
|---|---|
| `uv run python -m aiquant.search.c0b_cli --phase measure` (and `make c0b`) | printed the measured lock (`2020-01-01 .. 2026-09-30`, 81 panel months, 8 discovery blocks, matrix digest `a961e63b…`) and the two refusals (`REPORT_MISSING: reports/pb5/baselines.json`, manifest identity not declared); exit 2 — the honest phase-1 state; nothing written |
| `make c0b C0B_ARGS="--phase write"` | `REFUSED: the phase needs a complete measurement`; exit 2; no artifact written |
| `make search-spec` (twice) | `sha256: 91772d82be1d97723735bd802393fbbbfa3bbe1ea45fcc111c6a39a4a8047a97` both times; the real spec is untouched (`git status` clean under `specs/` except this document) |
| `uv run ruff check .`, `uv run ruff format --check .` | clean |
| `uv run mypy --strict src` | `Success: no issues found in 227 source files` |
| `uv run pytest tests/unit/search/ -q` | 313 passed at the phase-1 landing (21 C0b partition + 27 C0b MERNE + 28 C0b spec-fill + 22 C0b manifest/freeze = 98 C0b tests, plus the pre-existing search suites) |
| The encoded-number follow-up (C0b-18, the controller's measured PB5 finding) | `merne.py` gained the two-shape item reader, the per-series `SeriesPrecision`, the digest re-derivation and the artifact/leaf provenance; `tests/unit/search` → **339 passed** (53 C0b MERNE + 23 C0b manifest/freeze); `make oracles`, ruff/format/mypy clean (see the follow-up commit's report) |
| The adversarial-review fix round (2026-10-12: 1 BLOCKING, 2 MAJOR, minors; C0b-19 and the C0b-8/C0b-18 amendments) | the merged tree (`claude/phase0b`'s writer revision `cc3332e` merged in): the five-key/40-hex identity check, the length-mismatch `X1_ARM_MISMATCH`, the opaque-scalar rule, the typed `files`/block-rule refusals, the CLI boundary catch, the staleness check, the stage/validate/commit flip, the flip-first ordering, the per-file atomic writes and the `FROZEN_LEAVES_CONTRADICTION` post-flip check. `uv run pytest tests/unit/search -q` → **364 passed** (67 C0b MERNE, 30 C0b manifest/freeze, 23 C0b partition, 28 C0b spec-fill + the pre-existing search suites); `uv run pytest tests/ -q` on the committed tree → **7625 passed, 8 skipped, 0 failed**; `make oracles` exit 0; ruff/format clean (544 files), mypy strict clean (228 files). Mutations: `mutate_first` → 19 failures, `mutate_last` → 1 failure (the new region test). The reviewer's probes: p2 forgeries A/B refused typed, p5 staleness refused `SPEC_DRIFT`, p6's short-x1 pair refused `X1_ARM_MISMATCH` with exit 2, p7's post-flip re-write exit 2 with the frozen value intact; p4's "insert path not preserved" line is the probe's own stale-span bookkeeping (its `outside_before` still holds the earlier replacement's body lines), which `test_every_other_leaf_is_byte_identical_and_the_result_loads_frozen` checks correctly on the real text |
| `uv run pytest tests/ -q` on the committed tree | **7552 passed, 8 skipped, 0 failed** (9m19s; the 8 skips are the pre-existing French-snapshot skips). One PB5 freeze test refuses on a **dirty tree** (`src/`/`Makefile` uncommitted — the repo's own "commit it or pass `--allow-dirty`" discipline) and passes on the commit. |

## 10c. The phase-2 freeze landing record (commands and their real output)

Base: `claude/phase0b`'s tip `ff1e7a9` (fast-forward; the frozen PB5 pair and the merged review
fixes). The frozen inputs (checked before the freeze): `reports/pb5/baselines.json`
**49,395,798 B** (`2b12b896…dc9df5`), `reports/pb5/baseline_freeze.json` **3,036,251 B**
(`47742c94…406cee7`), `reports/pb5/baselines.md` (`e50560b5…dac3ab1`); the freeze's own
`code_commit` is `76fcb878…`, its spec `FROZEN_v2` canonical hash `d58e3475…`, 2,376 decision days
2020-03-31..2026-10-01.

| Command | Result |
|---|---|
| `uv run pytest tests/ -q` **before** the flip (the phase-2 baseline) | **50 failed, 523 passed** — the whole inventory of state pins the flip invalidates (search_spec 12, C0b manifest/freeze 18, C0b spec-fill 6, C4 1, P1 1, C6 7, traceability 1, phase0c documents 2, plus the 2 PB6 Gate B rows that the frozen baselines invalidate, which are the PB6 owner's). Recorded to `/tmp/c0b_p2_failures.txt` |
| `make c0b C0B_ARGS="--phase measure"` (peak RSS 277 MB, 0.51 s) | exit 0, complete: lock `2020-01-01 .. 2026-09-30` (81 panel months, 8 discovery blocks), MERNE over the discovery region (1371 covered decision days of 1461 calendar days), manifest drawn — no refusals |
| `make c0b C0B_ARGS="--phase freeze --manifest-id SEED-0C-CERT-0001 --manifest-frozen-at 2026-10-15T12:20:00Z"` (0.62 s) | exit 0: the twelve enumerated fills landed, the staged text was validated and committed (`os.replace`), the artifacts were written and the post-flip leaf check passed |
| `make search-spec` (twice) + `--require-frozen` | `sha256: 93b9348c33d730a332240d8e01bc9d8bbae20069cfba46c3cc028660b939272a` both times; `206 parameters (unresolved: 1)`; `campaign use: ALLOWED (FROZEN_v1)`; the raw before-hash was `da2ec30e…88f572f` (the draft snapshot below) |
| Artifact digests (sha256) | `partition_lock.json` `c54f0df2…da8e1e3`, `partition_lock.md` `50b410ab…28dee429`, `merne.json` `162dc9e2…4e69ea08`, `merne.md` `8dfcc995…15a0d037`, `manifest.json` `af4c7e83…106bdb8e1` — all under `reports/gate_c/c0b/` |
| Measured values (exact, from the frozen leaves) | `merne.measured_daily_cost_drag = 28588998051557201893224980295145112346904678601676784471707180660864753338501871551742112611525822527/75951715099784972047723289047360730105939598018206024188724243429635333117610791395840000000000000000000` (≈ 0.000376410170777541); `merne.merne_value` = the same numerator over `37975857549892486023861644523680365052969799009103012094362121714817666558805395697920000000000000000000` (≈ 0.000752820341555082); the precision provenance is `drag_inputs_exact: false`, 4969 rounded items of 6866 (`daily_net_account_returns` 1371 = 128 plain + 1243 rounded); the certification manifest is `SEED-0C-CERT-0001` @ `2026-10-15T12:20:00Z`, canonical sha256 `8027ad779d548eb89e046171ae9d4e1290babec2b675064c9b1fd92161747b4d` |
| The flip's input of record | the pre-flip `specs/search_spec.yaml` was captured from the committed tree **before** the flip as `tests/unit/search/c0b_spec_draft_v1.yaml` (raw `da2ec30e…88f572f` = the manifest's `sha256_before`; canonical `91772d82…a8047a97` = `sha256_before_canonical`), so the flip's own tests run on the exact bytes it consumed and the committed result is replayable |
| `uv run pytest tests/unit/search -q` after the touch-list updates | **468 passed** (the P1 dry-run suite included); the C0b suite's new replay tests byte-compare the rebuilt spec and all five artifacts with the committed ones |
| `uv run pytest tests/unit/campaigns -q` after the C6 suite updates | 90 passed (the 7 refusals re-pointed at the recorded DRAFT / unpinned-fixture specimens; see below) |
| `uv run pytest tests/ -q` (full, after the touch list) | **7,825 passed, 9 skipped, 2 failed** (9m13s) — the 2 failures are the PB6 Gate B rows that the frozen PB5 baselines invalidate (`test_gate_b.py::test_make_gate_b_refuses_today_naming_the_missing_baselines`, `::test_no_record_is_committed_while_the_frozen_baselines_are_absent`, both written to take the `present` branch once the pins land and to assert the Gate B record the PB6 build in flight produces); the 8 French-snapshot skips pre-date C0b and the ninth is PB6's own record-not-yet-generated skip |
| `make c0b C0B_ARGS="--phase measure"` **after** the freeze (the honest post-freeze state) | `status: FROZEN_v1`, frozen file `sha256 6001691da2080174e6d5a9e635293ea953dade65d824f926ee8d36af65124365`, the lock and MERNE measured from the frozen inputs, the single remaining refusal `no --manifest-id/--manifest-frozen-at declared … (C6-R13)`, exit 2, nothing written |

### The touch list as executed (differences from section 9)

Section 9's rows were all executed as written. The extra files the flip invalidated beyond that
pre-identified list, each updated to assert the **new** truth:

* `tests/unit/campaigns/test_c6_runner.py`
  (`test_a_draft_spec_is_refused_and_the_real_spec_is_still_a_draft`,
  `test_an_unlocked_partition_is_refused`), `tests/unit/campaigns/test_c6_seeds_bound.py`
  (`test_the_draw_procedure_is_read_from_the_spec_and_refused_when_absent`,
  `test_an_unpinned_spec_refuses_the_manifest_identity`) and `tests/unit/campaigns/test_c6_cli.py`
  (the real-spec refusal; the missing-procedure refusal): the DRAFT specimens come from the
  recorded pre-flip snapshot (`support.draft_spec()` / `support.draft_spec_file`), and the
  "frozen without one leaf" specimen from `support.fixture_spec_file_without` (the pinned fixture
  with that leaf deleted, re-validated by the loader). C6's own readers are re-asserted on the
  frozen real spec where the tests used it as the DRAFT.
* `tests/unit/campaigns/support.py`'s `frozen_fixture_spec_text(pin_manifest=False)` now
  **removes** C0b's three identity leaves from the tree: since the flip the real tree already
  carries them, so declining to add the fixture's own was no longer "unpinned" (a support defect
  the flip exposed, found by the failing
  `test_a_frozen_spec_without_the_pinned_manifest_identity_refuses`).
* `tests/unit/search/test_p1_dry_run_cli.py` (section 9's last row, listed for the controller): the
  DRAFT refusal now runs on the recorded snapshot and the real spec's acceptance is asserted.
* The C6 CLI refusal tests pass `--out-dir` under `tmp_path`. With the real spec frozen, the
  non-fixture-scale CLI no longer refuses at the status gate, and its default output root is the
  repo's own `data/reports/campaigns`: two of these tests **actually entered the real mode** during
  the pre-fix full-suite run and wrote 2,000 world files (13 MB) under `data/` in the C0b worktree.
  The residue was deleted and the tests were re-pointed (declared `--out-dir`, DRAFT specimens,
  `reports/gate_c` listing compared before/after); the CLI itself is unchanged. **Escalated**: any
  other suite that drives the campaign CLI against the real spec now needs the same treatment.

### Escalations carried to the controller (never acted on unilaterally)

1. The frozen spec's **header comment block** still describes the C0a reservation ("the two measured
   blocks reserved for C0b carry `unresolved: true` and the marker `C0B-MEASURED`"), which the fill
   made false. The flip is byte-preserving (C0b-12) and a frozen spec changes only by a new version
   with a written reason [G p.9], so the comment is left exactly as written. A comment-only refresh
   would not move the canonical hash but would change the frozen file's bytes and break the
   byte-for-byte replay assertion — a controller decision, not a builder edit.
2. The charter (§5) says the `DRAFT_v1` → `FROZEN_v1` transition happens "with MERNE evidence (C0b)
   and the generator parameters (C5) filled". The phase-2 freeze carried the C0b evidence but not
   C5's generator vector (`generator.fitted_vector` is still `unresolved`). The charter now records
   the landed state and the remaining C5 gate explicitly; whether the freeze itself should have
   waited for C5 is a controller reading (`specs/c0_design.md` ambiguity 3 assigns the vector to
   C5, and the plan's C0 instruction to C0b was to complete the lock, MERNE and the manifest and
   flip the status).
3. The filled notes read `... (C0b).` inside a parenthetical in the generated artifacts — cosmetic
   phrasing; no test asserts it, and regenerating the notes would mean a second freeze.
4. Fixture-note strings for the fixture-author (never edited here):
   `tests/fixtures/hand/c1/00_inputs.yaml` line 23 and `tests/fixtures/hand/c6/SCHEMA.md` line 15
   still name `specs/search_spec.yaml (DRAFT_v1)`; no test asserts either string.
5. Two other work packages' design documents point at pre-flip test names that the phase-2
   rewrites replaced (`specs/c0_design.md` §6/§7 reference `test_search_spec.py::
   test_the_real_spec_is_draft_and_refused_for_campaign_use` and `test_the_c0b_measured_blocks_carry_no_value`;
   `specs/wp13_design.md` line 240 references the latter). The replacements are
   `test_the_real_spec_is_frozen_and_accepted_for_campaign_use` and
   `test_the_c0b_measured_blocks_carry_the_measured_values`; their documents are their owners' to
   refresh, no test asserts the strings, and the phase-2 record (this section) carries the mapping.

## 11. Phase-1 status: what is proven and what awaits the freeze

Proven in phase 1: the partition lock (measured above; all refusals; determinism); the MERNE
machinery against synthetic reports shaped exactly like `write_report`'s output (calendar
resolution, discovery restriction, the full-sample refusal, every refusal, exactness); the drawer
round-trip through C6's own readers; the fill tool's byte preservation and `--require-frozen`
acceptance on copies; the orchestration's phase-1 refusal behaviour (MERNE and manifest blocks
unavailable, `make c0b` exits 2 with the refusals named). All of it was executed in phase 2:
every phase-1 assertion above either stayed true of the frozen tree or moved to the recorded
pre-flip snapshot, and the freeze itself is replayable from that snapshot (section 10c).

## 12. What C0b leaves to C5 and C6

`generator.fitted_vector` remains the spec's only `unresolved` leaf (C5). The C6 campaign path's
status/lock/manifest gates now pass on the real spec, so any suite or operator that drives it
against the repository default must declare its own output root: the real mode writes under
`data/reports/campaigns` (worlds) and `reports/gate_c` (the record), which no test may do.
