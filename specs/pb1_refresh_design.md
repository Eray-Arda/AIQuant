# PB1 refresh / backfill design: the klines acquisition manifest re-issued

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective:
N/A (no UI, no endpoint). Backend and Security perspectives apply.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`; the original
work package is `specs/pb1_design.md` (PB1, [G p.13]) and this is its data-channel follow-on, the
"owed refresh/backfill" of `docs/decision_log.md` D152 and `docs/status.md`. Binding rules reused:
D24/D25/D27 (adapter discipline), D86 (bar/close-time conventions), D88/PD1 (per-file schema
detection, no assumed shape), D95 (Binance Vision CC BY-NC-SA 4.0, identifying User-Agent).

**No research threshold is introduced by this work package.** Every constant below is either a
venue-published fact, a [G] statement, a measurement, or an engineering default carried in the
D24 style and listed in section 10.

## 1. Scope

The controller authorized a deliberate data-version change: the substantive Phase-1 search runs on
the refreshed tape, and the whole acquisition corpus is under 1 GB, so a refresh is cheap
(controller brief, 2026-10-16). This work package:

1. **Census (read-only)** — re-measure the controller's census of `data/reports/pb1/klines.log`
   era evidence: for every acquisition family, per instrument-month, manifest claim vs raw zone vs
   the Binance Vision catalogue. Classes: (a) months short because the instrument's life started or
   ended inside them, (b) months short while the instrument was demonstrably live, (c) raw
   archives present but unnamed by any manifest, (d) venue objects the manifest does not name.
2. **Backfill** — fetch only the archives that are genuinely missing, with the existing PB1
   downloader machinery extended by one flag (`--targets`, section 5) that expresses "backfill
   these measured targets" as distinct from "acquire this selection".
3. **Re-issue** — rebuild every manifest the campaign receipts name
   (`campaign_receipt.snapshot_ids_json`), with its content hash, from the new evidence.
4. **Validate** — re-run the census, publish before/after coverage, the new hashes and the new
   totals; rebuild the panel-derived layer and report its runtime; run no campaign.

Out of scope, deliberately (section 4, D2/D3/D4):

- Any change to a *reader*: `aiquant.nulls.real_fit.read_klines_manifest` and
  `aiquant.phase1.site.read_archive_manifest` select `period_kind == "month"` entries by design
  (`specs/p2_design.md` section 3.1 names the M2 bars' source as "the raw `um_klines` monthly
  archives"). This WP does not alter that selection.
- Re-deriving the PB2 universe audit (`reports/pb2/universe.{json,md}` are Gate-B-pinned committed
  artifacts, D116). The membership log's re-derivation is measured and reported as a decision, not
  executed.
- The registry database (`data/registry.sqlite`), which is append-only and the controller's.

## 2. [G] basis for the refresh being a versioned event, not an edit

| [G] | Text | What it fixes here |
|---|---|---|
| p.5 | "Keep original archives in a restricted raw zone. Record SHA-256, byte size, row count, schema and adapter version. A refreshed vendor file is a new snapshot; never overwrite the evidence behind an old experiment." | A re-downloaded file becomes a NEW snapshot id; the old bytes stay. `--targets` never deletes. |
| p.7 | "Corrections produce a new version." plus the `source_snapshot` payload and "Do not encode missing values as zero. Keep a reason code: pre-listing, no trade, outage, late publication, schema error, terminated market or unknown." | The re-issued manifest is a new file version with its own hash; an unfilled hole is recorded as a measured absence, never as a zero bar. |
| p.12 | "Preserve the original failed results, subsequent repairs and changed data versions in the registry." | The previous manifests are preserved beside the new ones; failed results (the one refused kline file, the 34 refused spot files) stay named. |
| p.13 | "Download completed monthly hourly klines, use daily files for the incomplete archive month, and reconcile overlaps. ... Save archive checksums and replacement versions: Binance documents both checksums and later file corrections." | The daily family is the declared completion mechanism for a month the monthly archive does not complete; the checksum/version rule is why a re-issue is the correct remedy and an in-place edit is not. |
| p.13 | "Deliver a source-by-instrument matrix: first/last bar, funding coverage, mark coverage, metadata evidence, observed gaps, archive/API conflicts and outstanding ambiguities. Coverage is a measured output. The guide does not assume that every advertised file exists for every contract and every year." | Coverage is measured against the venue's catalogue, not assumed; a month the venue does not advertise is recorded as an absence. |
| p.14 | "The first archived bar is evidence of observed history, not necessarily the exact listing time. Last-bar time is not necessarily an announced delisting." and "A missing bar may mean no trades, a broken archive, a venue outage or an inactive instrument. Classify from source evidence." | The lifecycle classes of section 3.3 are assigned from the venue's own evidence (its other feeds, its daily tree), never from an announcement or a guess. |
| p.32 | "Measure memory on a representative slice and cap concurrent workers"; "Cache shared primitives by versioned keys." | Bounded concurrency and the measured sizes/bytes in section 9. |

## 3. Census: what the three views actually say (measured 2026-10-16, read-only)

Views: **M** = the manifest entry (`data/reports/pb1/<pass>/archive_manifest.json`), **R** = the raw
zone (`data/raw/binance/<snapshot_id>/`, re-read and re-hashed), **V** = the Binance Vision
catalogue (`data.binance.vision` S3-style listing, per-symbol prefixes, 2026-10-16).

### 3.1 Structural findings

- **M ↔ R is exact.** All 81,736 manifest entries resolve to a raw directory whose bytes re-hash to
  the entry's `sha256`; every raw zip's byte size equals the manifest's; there is no URL that
  carries two versions. (The raw zone holds 81,787 directories: the 81,736 named entries plus the
  51 of the next bullet.)
- **M ↔ V is exact in size.** All 81,736 entries' `byte_size` equals the venue's current object
  size (80,824 compared object-by-object — size *and* the listing's `LastModified` against the raw
  manifest's own `fetched_at` — and the 947 daily mark files verified by a targeted listing pass);
  **0 objects were changed by the venue after we fetched them**, i.e. no later file correction
  ([G p.13]) is missing for any file we hold.
- **V ↔ M has one gap in the whole klines family**: `BTCUSDT_210326-1h-2021-02.zip` (27,521 B) is
  advertised by the venue and is already in the raw zone as `binance-567d348c8a199dcc`, but its
  parse was **refused** by the [G p.7] row invariant (`high = 35999.4` below `open = 36054.1`), so
  it is named in the manifest's `failures`, not its `entries`. Nothing is missing: the bytes are
  held and the refusal is recorded.
- **Unnamed raw archives (class c): 51 of 81,787.** 34 refused spot klines (named in the spot
  manifest's `failures`), 8 slice `1d` klines, 4 REST snapshots (2 `fundingRate` pages,
  `exchangeInfo` for each market), 5 further slice/spot edges. **No complete klines,
  funding or mark archive sits unnamed.** The controller's census claim ("complete archives sit
  unnamed in `data/raw/binance/`") is not reproducible: the raw zone holds no second version of any
  URL, and the 947 daily `markPriceKlines` files acquired on 2026-10-11/12 (into the side registry
  `data/registry-pb1-backfill.sqlite`) are already named in the regenerated mark manifest
  (`generated_at_utc` 2026-10-12T01:59:02Z, 25,015 month + 947 day entries).
- **Venue symbol inventory drift**: the venue now advertises 1,056 `um_klines` and 988
  `um_funding_rate` symbol directories against the 1,051/983 we hold. The five additions are
  current-month meme contracts (`哈基米USDT`, `币安人生USDT`, `我踏马来了USDT`, `牛来USDT`,
  `龙虾USDT`), listed after 2026-10-11; no completed month exists for them, so no monthly archive is
  missing. They contribute daily files of the incomplete month only.

### 3.2 The "184 short months", re-verified row by row

The number is **correct as a count and wrong as a diagnosis**. Every one of the 184 `um_klines`
monthly entries whose last bar is not the month's last millisecond was re-read from the raw bytes
(independent re-hash, re-parse, contiguity check): 184/184 sha256 match, 184/184 row counts match
the manifest, 184/184 are **contiguous from the month's first hour with no interior hole** (a clean
prefix truncation), 184/184 have no duplicate times. Nothing in the manifest is stale; the venue's
own monthly object for each of them is byte-for-byte the file we hold (section 3.1).

Classes (after the lifecycle pass of section 3.3):

| Class | Count | Evidence |
|---|---|---|
| `delivery_or_settled_artifact` | 66 | dated-delivery directories (`BTCUSDT_240628`, …) and `*SETTLED*` artifacts; PB2 excludes them from the perpetual universe (D87/PD25). The month ends at the delivery instant by construction, and the venue advertises no daily file after it (measured for all 66). |
| `venue_terminal_tape_ends` | 69 | the instrument's last manifested month, where the venue's **daily** tree also stops at the same instant (LENDUSDT 2020-11, the 38 BUSD pairs at 2023-12-19, the 2024-05/2024-07/2024-09 delisting and migration batches, EOSUSDT 2025-05, YFIIUSDT 2022-04, 1000BTTCUSDT 2022-04): the venue's klines tape ends there. |
| `venue_archived_hole_fillable` | 49 | 2022-02, all cut at 2022-02-25T23:59:59.999Z, while the venue's daily tree advertises the missing days (02-26…02-28): **the monthly-file class the backfill fixes.** |

Beyond the month edges the same measurement finds the mirror-image holes: **54 entries start after
their month's first hour in a month that is not the symbol's first** (the 2022-04 batch:
FILUSDT/FLMUSDT/FLOWUSDT/FTMUSDT/… start on 04-03, and the venue advertises 04-01 and 04-02) and
**12 entries carry interior holes** (BNXUSDT 2022-04/06/08, TLMUSDT 2023-03, ICPUSDT 2022-09,
…), found by comparing each entry's `row_count` with its own first→last span. Together with the
2022-02 tails these are the 1,876 uncovered instrument-days (section 4, D1).

The mark family has the analogous picture: 170 short months, of which the large groups are
`2022-07` (78 entries, one day short), `2024-01` (40), `2025-07` (26) — venue-side truncations with
the same signature. The funding, daily and spot families carry no short month at all.

**What the venue cannot supply** (recorded with a [G p.7] reason code, never filled): 1,553
instrument-days for which no daily file exists at all — `terminated` for the delivery artifacts and
the terminal months, `pre_listing` for the days before an instrument's first observed bar,
`outage` for the rest. The mark family's 947 daily entries (acquired 2026-10-11/12 into the side
registry `data/registry-pb1-backfill.sqlite`, named in the regenerated mark manifest) were verified
against the venue in this census too: 947/947 present, 947/947 with the manifest's byte size.

**The YFIIUSDT claim is not backfillable.** The controller's census said its coverage stops ~3
months before "its raw archives end". Measured: the venue's `um_klines` monthly tree for YFIIUSDT
ends at `2022-04` and its **daily** tree ends at `2022-04-12`; the 2022-04 monthly file and the
2022-04 daily files end on the same instant. What continues to 2022-07-12 is the **mark** family
(the venue's own inconsistency, not an archive we can fetch). There is no kline archive for
YFIIUSDT 2022-04-13…2022-07-12 on Binance Vision at any granularity. Section 9 states what this
means for a campaign.

### 3.3 How each class was assigned (source evidence, [G p.14])

1. Re-measure from the bytes (section 3.2) — never from the manifest's own claim.
2. Delivery/settled: the instrument directory's own name (`_YYMMDD` suffix, `*SETTLED*`), i.e. the
   PB2 category, not a lifecycle inference.
3. Live-vs-ended cross-checks, in this order: (i) does the venue advertise the month's daily files
   after the cut-off? (ii) is there a later month in the same feed? (iii) is the same
   symbol-month's mark file complete, and does the funding family carry settlements after the
   cut-off? Each answer is cited in the census JSON per row.
4. Recorded as `venue_archived_hole` only when (i) says yes: the venue has the data and we do not.

## 4. Decisions (the four that shape the work)

- **D1 — The backfill is the daily family, target-driven.** The only genuinely missing archives are
  the venue-advertised daily files that cover days a monthly file does not reach ([G p.13]'s own
  completion mechanism, applied to every measured hole rather than to the current month alone).
  They are fetched as *explicit targets* (section 5), never by re-downloading the corpus: the
  census proves a re-download would return byte-identical files for all 81,736 entries.
- **D2 — No reader changes.** `read_klines_manifest`/`read_archive_manifest` select monthly entries
  by design. The P2 panel's bars therefore do not change from this WP (section 9 states exactly
  what changes and what does not). Anything else is a design change for the controller.
- **D3 — The re-issue preserves the old manifests.** The previous five pass manifests are copied,
  byte-for-byte, to `data/reports/pb1/<pass>/archive_manifest.<previous generated_at>.json` before
  the new one is written ([G p.5, p.12]). Nothing is deleted.
- **D4 — The PB2 audit is measured, not re-run.** Its committed outputs are Gate-B-pinned
  (D116); re-running it into the tree would silently invalidate that pin. The WP measures what a
  re-derivation would change (the affected instruments' observed-day counts) and reports it as a
  controller decision.

## 5. Data contract: the work list and `--targets`

`data/reports/pb1/census/backfill_targets.json` (gitignored, data-side):

```json
{
  "schema": "pb1_backfill_targets_v1",
  "generated_at_utc": "…",
  "source": "data/reports/pb1/census/census.json",
  "note": "Every instrument-day the acquisition does not hold and the venue's own daily tree advertises …",
  "targets": [
    {"feed": "um_klines", "symbol": "LTCUSDT", "kind": "daily", "period": "2022-02-26",
     "reason": "monthly_file_does_not_cover_the_day", "month": "2022-02",
     "class": "venue_archived_hole_fillable"}
  ]
}
```

`reason` is one of `monthly_file_does_not_cover_the_day` (the measured holes of section 3.2) or
`incomplete_archive_month_since_the_original_pass`; the remaining keys are census annotations the
adapter ignores.

``kind`` carries the adapter's own ``PeriodKind`` values (``monthly``/``daily``), not the manifest
entries' ``period_kind`` spelling (``month``/``day``): the work list is the adapter's input and uses
the adapter's vocabulary, so a reader never has to translate between two spellings.

`targets_from_work_list(payload)` (new, `adapters/binance_archive.py`) validates every row and
returns `ArchiveTarget`s built by the module's own `make_target`, so:

- the feed and kind are enum members (no free-form strings),
- the period must match the feed's own file-name shape (`_MONTH_RE`/`_DAY_RE`), and the symbol must
  pass `_check_symbol` (no `/`, `\`, `?`, `#`, NUL, `.`, `..`) — a work list cannot name a path,
- the URL is constructed from `ARCHIVE_BASE_URL` and the feed's tree, so a work list cannot point
  at a foreign host (the D25 allow-list still screens every request),
- a repeated `(feed, symbol, kind, period)` is refused rather than silently deduplicated,
- every refusal is a `ParseError` naming the row.

CLI: `--targets <path>` **unions** the work list with the run's own selection
(`--feed/--symbol/--month/--day`), deduplicating by URL, and prints how many targets came from
each source. Union, not replacement, is what makes a *complete* re-issued manifest possible in one
run: the previously acquired days are re-measured from the raw zone by the existing resume path
(design section 4.4 of `specs/pb1_design.md`) while the new targets are downloaded.

## 6. Data contract: the re-issued manifests

| Artifact | Producer | Re-issued how |
|---|---|---|
| `data/reports/pb1/klines/archive_manifest.json` | the klines pass | unchanged evidence (no new monthly object exists); a fresh run over the same selection must reproduce `entries_sha256` |
| `data/reports/pb1/daily/archive_manifest.json` | the daily pass | **unchanged**: its 8,216 files are the 2026-10-01…09 window as acquired on 2026-10-11, and the days after that go to the backfill pass (section 11.2), so a historical artifact keeps its historical identity |
| `data/reports/pb1/backfill/archive_manifest.json` | the backfill pass: `--download --targets <work list>` (no `--feed/--day` selection) | **new**: the complete daily record of the refresh — the hole-filling days **plus** the incomplete month's days through the venue's publication frontier (2026-10-15) |
| `data/reports/pb1/funding/archive_manifest.json`, `…/mark/archive_manifest.json` | their passes | no new object exists for either family; re-derivation must be byte-identical (asserted, not assumed) |
| `data/reports/pb5/inputs/klines_manifest.json` | `scripts/build_pb5_real_inputs.py` | **staged, not live** (D155, section 12): the script's default run reproduces `4bc5cee3…` byte-for-byte — the identity the chain and the frozen benchmark artefact pin — and the backfill pass merges only under `--include-backfill`, into `b466046c…` (`data/reports/pb1/census/staged/`) |
| `data/reports/pb1/census/*` | this WP | the census and its work list, gitignored data-side evidence |

## 7. Invariants

I1. The census never writes to `data/raw/**` or the registry; it reads and re-hashes.
I2. The backfill never overwrites: a changed vendor file becomes a new snapshot id ([G p.5]).
I3. The backfill downloads only work-list targets and the declared selection; no "download
    everything and hope" pass runs.
I4. A target the venue does not advertise is reported as an absence (`missing_periods`), never as
    a failure and never as a zero row.
I5. Every number in the census is reproducible from the recorded artifacts: the catalogue object
    list, the raw index and the manifests are all kept under `data/reports/pb1/census/`.
I6. The old manifests stay byte-identical beside the new ones (D3).
I7. Missing is never zero: an unfilled day carries its reason (`venue_has_no_daily_file`,
    `delivery_contract`, `venue_terminal`), never a filled bar.
I8. The identifying User-Agent is the one the PB1 acquisition used (`aiquant-phase0b-pb1 (research;
    public archive only)`); no key is read anywhere in this WP; no credential enters a URL, a
    manifest or a log line.
I9. Concurrency and rate stay inside the adapter's existing bounds (`--workers`/`--workers-max`,
    `min_interval_s`); the census used 12 listing clients at 0.25 s.
I10. Determinism: the census and the work list are pure functions of (catalogue, raw index,
    manifests); the re-issued manifest's `entries` section is a pure function of the evidence.

## 8. Failure modes

| Situation | Behaviour |
|---|---|
| Work-list row with an unknown feed/kind, a malformed period, a path-like symbol, or a duplicate key | `ParseError` naming the row; the run does not start |
| `--targets` path missing or not JSON | CLI exit 2 with the path named |
| A target 404s (the venue dropped the file since the census) | recorded as a failure (`HttpStatusError`), the batch continues, exit 1 |
| A target's bytes disagree with the vendor `.CHECKSUM` | `VendorChecksumMismatchError`, bytes preserved, flagged ([G p.5]) |
| The venue advertises no daily file for a hole day | `missing_periods` in the measurement block; the census records the reason |
| The re-run's `entries_sha256` differs for a family with no new evidence | a defect to report, never a tolerance to widen |
| `--refresh` used by mistake | not used: the census already proves byte-identity; the cost is recorded in section 9 |

## 9. Acceptance: how each requirement is satisfied

Offline tests (`tests/unit/adapters/test_binance_archive.py`), `httpx.MockTransport`, `tmp_path`
registry, no network:

| Requirement | Test |
|---|---|
| Work-list rows build the module's own targets (URL, member name, order) | `test_work_list_builds_the_modules_own_targets` |
| Unknown schema / no targets / unknown feed / unknown kind / malformed period / path-like or empty symbol / duplicate key / non-mapping row / a feed with no daily tree — each refused, naming the row | `test_work_list_refusals_name_the_row` (12 parametrized cases) |
| A work list on disk is read; a missing, non-JSON or non-object file refuses | `test_read_work_list_reads_json_and_refuses_a_missing_file` |
| A URL the selection already carries is not acquired twice, and the order is the selection's | `test_union_targets_keeps_the_selection_order_and_drops_repeats` |
| `--targets` unions with the `--day/--month` selection and reports both counts | `test_cli_backfill_unions_the_work_list_with_the_day_selection` |
| `--targets` with no declared window selects nothing else (never "every monthly file") and records no measurement | `test_cli_backfill_without_a_window_selects_nothing_else` |
| A malformed work list exits 2 **before any request is made** | `test_cli_refuses_a_malformed_work_list` |
| Nothing else changes for a run without `--targets` | the existing PB1 suite (untouched, 71 tests, all green) |

Live validation (measured in section 11):

1. census re-run: counts by class before and after;
2. the previously-failing case: YFIIUSDT — reported as **not fixable by acquisition**, with the
   venue-side evidence;
3. no complete instrument-month became incomplete (compare the entry sets by
   `(feed, symbol, period)`; the new set must be a superset with every old sha256 unchanged);
4. new totals: files, bytes, manifest hashes, `entries_sha256` per pass;
5. the panel's own reading of the manifest, proved unchanged rather than re-built (section 11.4);
6. an explicit statement of what a Phase-1 campaign sees differently (and what it does not).

## 10. Engineering constants and decisions not specified in [G] (for the decision log)

1. The census catalogue fetch uses 12 listing clients at `min_interval_s = 0.25` (the adapter's
   own defaults are 8/0.25); per-symbol prefixes are used instead of whole-tree ones because a
   whole-tree listing also returns every other interval (1m…12h), which is tens of millions of
   objects.
2. The hole-day definition: for a short month, the days strictly after the file's last covered
   instant up to the month's last day. Because section 3.2 proves every short file is a contiguous
   prefix from the month's first hour, the uncovered set is exactly that tail; the check is
   re-run, not assumed.
3. The incomplete-month window for the daily pass is extended from 2026-10-09 (the original pass's
   last requested day) to 2026-10-16 (the acquisition date). Days the venue has not published
   (its daily publication lag is ~3 days, measured on the 2022-02 files) appear in
   `missing_periods`, which is a measured output.
4. The identifying User-Agent is the string the PB1 acquisition runs used, recovered from the
   recorded run commands; it is passed through the environment variable the adapter already reads
   (`AIQUANT_USER_AGENT`) so no new string is introduced.
5. `data/reports/pb1/census/` holds the evidence (catalogue object lists, raw index, classification
   JSON, work list). It is gitignored data-side evidence, like every other `data/reports/pb1/**`
   artifact. The committed record of this WP is this design note plus the code change; the
   numbers travel in the hand-off (no market values, only coverage counts, hashes and byte
   sizes).

## 11. Measured results (2026-10-16)

### 11.1 What was acquired

One `--targets` run (`data/reports/pb1/backfill.log`), 5,828 targets, of which 323 were already
ingested by the first attempt and were re-measured from the raw zone (the resume path):

| | |
|---|---|
| downloaded | 5,505 files, 6,682,094 bytes in 216.0 s, 32 workers final, 0 retryable / 0 other errors |
| entries | 5,828 (323 hole-filling day files + 5,505 day files of the incomplete archive month 2026-10-10…15) |
| rows | 139,872 (every file 24/24 hourly rows; no refusal) |
| schema labels | `binance-um-klines-1h-headered-12col-ms-v1` 5,578; `…-headerless-…` 250 — detected per file |
| manifest | `data/reports/pb1/backfill/archive_manifest.json` sha256 `3ab4ac64…`, `entries_sha256` `54323ba2…` |

### 11.2 What the re-issue produced

| Artifact | Before | After |
|---|---|---|
| `data/reports/pb1/klines/archive_manifest.json` | `6ebd7094…` | **unchanged** (no new monthly object exists) |
| `data/reports/pb1/daily/archive_manifest.json` | `42e583e1…` | **unchanged** (the incomplete-month days went to the backfill pass instead, D1) |
| `data/reports/pb1/funding/archive_manifest.json` | `4f7ebe83…` | **unchanged** (22,961/22,961 entries already match the venue) |
| `data/reports/pb1/mark/archive_manifest.json` | `42fd7be6…` | **unchanged** (25,015 monthly + 947 daily, all verified against the venue) |
| `data/reports/pb1/spot/archive_manifest.json` | `ad9792e5…` | **unchanged** |
| `data/reports/pb5/inputs/klines_manifest.json` | `4bc5cee3…`, 32,813 entries | **restored byte-for-byte to `4bc5cee3…`** (D155): the merge with the backfill pass exists but is **staged** — `b466046c…`, 38,641 entries (186 spot + 38,455 `um_klines` = 24,411 monthly + 8,216 daily + 5,828 backfill), 4 sources, 35 failures, written to `data/reports/pb1/census/staged/pb5_inputs_klines_manifest_with_backfill.json` by `--include-backfill` |

Every pre-refresh manifest is preserved byte-for-byte under
`data/reports/pb1/census/previous/` (D3), and the re-issue only *adds* entries: the 24,411 monthly
entries' `(feed, symbol, period) → sha256` map is identical before and after.

### 11.3 No complete instrument-month became incomplete, and the holes closed

`klines_monthly_unchanged = true`; the entry set is identical (24,411 before, 24,411 after, no
missing key); the daily and spot passes are byte-identical. The backfilled files add days only
where none existed: **0 overlapping hours** across the 323 hole-filling days (105 distinct
symbol-months re-read from the raw zone and compared hour by hour against the monthly file they
complete).

Re-measured over the 53 instruments with hole-filling targets (their monthly files plus their
backfilled days, hourly, from the raw bytes): **7,752 hours added; hole hours inside those
instruments' spans 7,917 → 165**. YFIIUSDT is the worked example — 120 hours added (2022-02-26…28
and 2022-04-01…02), its hourly tape over 2020-09-03…2022-04-12 now **continuous** (0 missing
hours; 120 before). The 165 hours that remain are the days the venue advertises no daily file for
at all (BNXUSDT 14, ICPUSDT 122, LITUSDT 17, TLMUSDT 12), each recorded with a reason code in
`census.json`.

### 11.4 The panel's view, proved rather than re-built

`aiquant.nulls.real_fit.read_klines_manifest` over the old and the new merged manifest returns the
**same 24,411 entries in the same order** (the reader selects `um_klines` monthly entries by
design, `specs/p2_design.md` section 3.1). The panel's `bars_daily`/`bars_hourly` are a pure
function of those entries and of the raw bytes, whose sha256s are unchanged, so the tables cannot
differ, and no panel rebuild was run (the rebuild lives inside a campaign, which this WP must not
run). What *does* change is the world digest: `PanelAccounting.manifest_parameters()` folds the
merged manifest's sha256 into `generator_parameters`, so the next campaign's panel-cache key
changes and its panel rebuilds cold (measured 1,438.0 s in D152) although the tables are identical.

### 11.5 The YFIIUSDT case, answered

The claim "coverage stops ~3 months before its raw archives end" is **not backfillable**: the
venue's `um_klines` tree for YFIIUSDT ends at 2022-04 in *both* granularities (the monthly file and
the daily tree both end on 2022-04-12); nothing is missing that an acquisition could fetch. What
the census did find is that the monthly 2022-04 file starts on 04-03 while the venue's daily tree
carries 04-01 and 04-02: the backfill added those two days (YFIIUSDT is one of the 53 symbols with
hole-filling targets), so the instrument's tape now starts 2022-04-01 instead of 2022-04-03 and
gains 2022-02-26…28 through the same mechanism. The terminal-position behaviour the campaign hit
(0004) is unchanged, because it reads the *monthly* entries.

### 11.6 What a Phase-1 campaign sees differently

- **Nothing in its tables, its eligible sets or its bars**: the panel filters daily entries out by
  design and the membership log is derived from the klines *pass* manifest (unchanged), so
  `unresolved_terminal_positions` fires exactly as before for the instrument that tripped it.
- **Its pinned source identity**: **unchanged** (D155). The merged manifest is back to
  `4bc5cee3…` byte-for-byte, so the panel cache key, the world digest, the reuse guard and the
  digests pinned by `reports/pb5/baseline_freeze.json` and `reports/gate_c/c5_fit/fit_report.json`
  all still describe the live file: campaigns 0006/0007 pinned exactly this digest
  (`campaign_receipt.snapshot_ids_json`), so the chain is continuous. The staged merge
  (`b466046c…`) would move all of that at once — a cold panel rebuild plus a re-certification — and
  is therefore deferred to a deliberate integration, not taken here.
- **To make the backfilled observations visible to the search**, one of two decisions is needed,
  both of them the controller's: point the panel's klines reader at daily entries too (a design
  change; `specs/p2_design.md` section 3.1 currently declares the monthly archives as the M2 bars'
  source), or re-run the PB2 audit with the merged manifest as `--klines-manifest` and let the
  membership log carry the filled days (PB2 accepts every `um_klines` entry; its committed outputs
  are Gate-B pinned, so this is a re-certification question).
- **No recorded identity is stale**: with the live manifest restored, the digests pinned by
  `reports/pb5/baseline_freeze.json`, `reports/gate_c/c5_fit/fit_report.json` and the campaign
  receipts all match the file on disk (measured, section 13). The staged merge is the artifact that
  would break them, and it is not live.

## 12. Escalations for the controller, and the ruling on them (D155, 2026-10-16)

**The controller's ruling (2026-10-16, recorded as D155): the backfill stays STAGED, not live.**
Everything acquisition-side stands — the 5,828 backfilled archives in the raw zone, the append-only
registry rows, the new `backfill` pass manifest, the census artifacts and the `--targets` mode of
the adapter. Only the *liveness* of the merged manifest is deferred: the file at
`data/reports/pb5/inputs/klines_manifest.json` is restored byte-for-byte to `4bc5cee3…`, and
`scripts/build_pb5_real_inputs.py` merges the backfill pass only under `--include-backfill`
(default OFF, the pass still refused-absent under the flag). The reason: this file's digest *is* the
evaluation's identity (world digest → cold panel rebuild; reuse-guard spec re-openings) and it is
the digest `reports/pb5/baseline_freeze.json` and `reports/gate_c/c5_fit/fit_report.json` pin, so
moving it must travel with a benchmark re-derivation (C6-R8/D148) and a klines-reader change that
makes daily entries visible — a deliberate integration, never a silent identity move. The staged
merge is kept at `data/reports/pb1/census/staged/pb5_inputs_klines_manifest_with_backfill.json`
(`b466046c…`) for that integration.

The escalations behind it, and their disposition:

1. **The backfilled observations do not reach the search by themselves** (§11.4: the panel's klines
   reader selects monthly entries). *Disposition:* accepted as the reason for the staged ruling —
   the integration decision (reader change + benchmark re-derivation) is the controller's, to be
   taken deliberately.
2. **The frozen-artifact digests** — `reports/pb5/baseline_freeze.json` and
   `reports/gate_c/c5_fit/fit_report.json` pin the merged manifest. *Disposition:* resolved by the
   ruling — the live file was restored, so both pins match the file on disk again (§13) and
   P2 takes the frozen artefact as-is (D148).
3. **The census's "24,597" denominator was inflated.** 24,411 (the klines pass's monthly entries)
   + 186 (the spot pass's entries) = 24,597, `data/reports/pb1/klines` and `…/spot`; the 184 short
   months are exactly the klines entries (§3.2). No material consequence, but the record's
   denominator should not be repeated. *Disposition:* recorded as-is.
4. **The mark manifest's 947 daily entries** were acquired into a side registry
   (`data/registry-pb1-backfill.sqlite`) on 2026-10-11/12 and are named in the regenerated mark
   manifest, but the main registry has no row for them: the raw zone and the registry disagree
   about 947 files (verified against the venue here, and left as the controller's call to
   reconcile). *Disposition:* recorded as-is, not chased.
5. **`reports/pb1/source_by_instrument.json` (committed, its digest `a961e63b…` is cited in the
   frozen documents and pinned by PB6's gate record) is a record of the 2026-10-11 run and was NOT
   re-issued.** Its coverage numbers therefore describe the pre-refresh corpus; the refreshed
   numbers live in `data/reports/pb1/census/census.json`. *Disposition:* recorded as-is, not
   chased.
6. **A pre-existing drift in the membership log's recorded inputs** (not introduced here): the PB2
   report `data/reports/pb2/universe_full_20261011.json` records
   `mark_archive_manifest = f7201ff0…`, but the mark manifest was regenerated on 2026-10-12 (adding
   the 947 daily entries) and now hashes `42fd7be6…`; the klines (`6ebd7094…`) and funding
   (`4f7ebe83…`) pins still match their files. Re-running PB2 today would therefore read a *newer*
   mark manifest than the audit it produced, and PB2 counts mark coverage (PD26), so its
   `mark_or_funding_coverage_missing` decisions could move. This WP changes none of those files; it
   is recorded so the controller can decide whether the audit is re-derived before the substantive
   search. *Disposition:* recorded as-is, not chased.

## 13. Chain continuity after the ruling (read-only check, 2026-10-16)

With the live manifest restored, the campaign path reads exactly what the chain pinned — measured,
not argued:

| Check | Result |
|---|---|
| `sha256_file(data/reports/pb5/inputs/klines_manifest.json)` | `4bc5cee3136b917129a328802715c7739376eb0a08c1d907cb63486c9b78464c`, 24,651,478 bytes |
| byte-identity with the pre-refresh copy (`census/previous/`) | `cmp` clean |
| default re-run of `scripts/build_pb5_real_inputs.py` | reproduces `4bc5cee3…` (32,813 entries, 3 sources) |
| `--include-backfill` re-run (staged) | reproduces `b466046c…` (38,641 entries, 4 sources), deterministic |
| `read_klines_manifest(live)` | 24,411 entries, `0GUSDT 2025-09 … ZSUSDT 2026-09` |
| `P1-REAL-0006` / `P1-REAL-0007` `snapshot_ids_json` pin | `4bc5cee3…` — **matches the live file** |
| `reports/pb5/baseline_freeze.json` `data_snapshots.klines_manifest.sha256` | `4bc5cee3…` — **matches the live file** |

The reader's projection is a pure function of the file's bytes, so with the digest identical the
tuple is identical entry-for-entry and in order: the chain's continuity holds, the reuse guard sees
no input change, and the panel cache key is unmoved.
