# ICP data audit design (D196): the `binance_usdm:ICPUSDT` 2022-09-22..26 price hole

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective:
N/A (no UI, no endpoint). Backend and data-integrity perspectives apply.

Sources:
- [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`;
- `docs/decision_log.md` D196 (the audit ruling), D175 (the funding-feed gap deferral), D155 (the
  staged backfill ruling), D87/PD25 (settled artifacts are not perpetual instruments);
- `specs/pb1_design.md`, `specs/pb1_refresh_design.md` (the PB1 manifest and backfill contracts),
  `specs/p2_design.md` sections 3, 13.11 and 17 (the panel's bars and the terminal-position walk).

**No research threshold is introduced by this work package.** The audit introduces no
calibration value and changes no data: its constants are file paths, digests and reason codes
already declared by the cited specs.

## 1. Scope and ruling

D196 measured the chain's largest non-signal loss: every recent Phase-1 campaign loses candidates
at the feasibility screen with `unresolved_terminal_positions` for `binance_usdm:ICPUSDT` held on
2022-09-22..2022-09-26 (six refusals in P1-REAL-0030 alone, e.g. A0004/A0005/A0006/A0007/A0011/
A0014). The ruling: audit the raw venue archives **read-only**; repair only if the venue rows exist
and the ingestion or manifest dropped them; otherwise document a genuine venue/data gap with its
evidence and keep the refusal honest.

This work package:

1. maps the data path the world reads for `binance_usdm:ICPUSDT` over 2022-09-20..28;
2. inspects the raw bytes of every locally held object and the venue catalogue the PB1 census
   captured on 2026-10-16 (no network acquisition);
3. determines whether the absence is an ingestion defect or a venue gap;
4. records the finding in this document and pins it with a presence-conditional real-tape test;
5. makes **no** data-version change (the finding is a genuine gap: the venue's `ICPUSDT` trade
   archive itself has no rows for the five days).

Out of scope: network acquisition, any edit of `data/`, any change to `src/aiquant/search`, the
evaluator, the runner, the screen, the PB2 membership log, the manifests, or any certified pin.
This package proposes no exclusion rule; section 10 escalates the options to the controller.
D175's funding-feed leading gaps (ICPUSDT 480 instrument-days among them) are a separate
pre-listing coverage decision and are not addressed or changed by this audit.

## 2. [G] basis

| [G] | Text | What it fixes here |
|---|---|---|
| p.5 | "If a case cannot be found in the export, record that coverage gap rather than substituting a current survivor." and "A refreshed vendor file is a new snapshot; never overwrite the evidence behind an old experiment." | A missing venue object is recorded as an absence, never synthesized; any repair would be a new snapshot, never an edit of the old bytes. |
| p.7 | "Do not encode missing values as zero. Keep a reason code: pre-listing, no trade, outage, late publication, schema error, terminated market or unknown." | The five days carry the census's own `outage` code; they are never zero-filled. |
| p.13 | "Download completed monthly hourly klines, use daily files for the incomplete archive month, and reconcile overlaps. ... Deliver a source-by-instrument matrix: first/last bar, funding coverage, mark coverage, metadata evidence, observed gaps, archive/API conflicts and outstanding ambiguities. Coverage is a measured output. The guide does not assume that every advertised file exists for every contract and every year." | The daily family is the declared completion mechanism; where the venue advertises no daily object, the monthly archive's own first/last bar is the measured coverage and the absence is recorded. |
| p.14 | "A missing bar may mean no trades, a broken archive, a venue outage or an inactive instrument. Classify from source evidence. A stale valuation can be carried with a flag, but do not create executable prices or nonzero capacity by forward-filling. Freeze new orders during unresolved outages; retain and stress existing exposure." and "For an unexplained terminal gap, keep the exposure in the risk report, investigate settlement/recovery, and show a conservative alternative loss path. Material unresolved exposures make the affected candidate inconclusive." | The classification is made from the venue's own other feeds and its directory split, not from an announcement or a guess. A stale valuation (the 6.44 stub) may only be carried **with a flag**; it is not a trade price and cannot be forward-filled into executable bars. The conservative reading is the existing refusal. |
| p.16 | The baseline report records missing-data decisions and the eligible count for the rule. | The hole and its treatment belong in the record, not only in an operator's head. |
| p.19 | Stress fixtures include "an untradeable held asset"; "They test whether loss and failed execution flow into equity rather than disappearing from the record." | A held instrument the venue stops pricing is a declared scenario; refusing the candidate is one honest treatment, and a declared exclusion/stress path is a controller decision. |
| p.26 | The attempt states and the registry receipt preserve failed results. | The six refusals stay in P1-REAL-0030's record with their own detail. |

## 3. The data path the world reads

The real site (`aiquant.phase1.site`) builds the five M2 tables from:

- `membership_log`: `data/reports/pb2/membership_log.jsonl.gz`, sha256
  `e3fbe2a26791efd21127338db66696cb16ac24251b341b983e45524bd52d034a` (the PB2 gate's own ledger;
  not rebuilt here);
- `klines_manifest`: `data/reports/pb1/census/staged/pb5_inputs_klines_manifest_with_backfill.json`,
  sha256 `b466046c4a660414c818aae4830e08e6517025d83c0241578f64b76fd6972a5d`, the merged monthly +
  daily PB1 artifact (`specs/p2_design.md` section 17; the CLI default);
- `funding_manifest`: `data/reports/pb1/funding/archive_manifest.json`;
- `mark_manifest`: `data/reports/pb1/mark/archive_manifest.json`;
- `raw_root`: `data/raw` (provider `binance`).

For `binance_usdm:ICPUSDT` over 2022-09-20..2022-09-28 the manifest names:

| Object | Snapshot id | Raw bytes (sha256, size) | Rows | Coverage |
|---|---|---|---|---|
| `um_klines` monthly `ICPUSDT-1h-2022-09.zip` | `binance-9d2b210a8935d7e0` | `9d2b210a8935d7e09401c0d7dcf980bd873d95be7c51fc75524f509db9ff10d7`, 4,045 B | 94 | 2022-09-27T02:00 .. 2022-09-30T23:59:59.999Z |
| `um_klines` daily `ICPUSDT-1h-2022-09-20.zip` | `binance-59b27d453faf43f1` | `59b27d453faf43f1e312a96da629c54aec9fd4f0027872885a724cd4f15d58c1`, 466 B | 24 | 2022-09-20T00:00 .. 2022-09-20T23:59:59.999Z |
| `um_klines` daily `ICPUSDT-1h-2022-09-21.zip` | `binance-6045d64a56e2402e` | `6045d64a56e2402ead62649e6c94b79ccb51efcd0ceef7cf35563c1a24031e0d`, 463 B | 24 | 2022-09-21T00:00 .. 2022-09-21T23:59:59.999Z |
| `um_mark_price_klines` monthly `ICPUSDT-1h-2022-09.zip` | `binance-973dbf8191e31db7` | `973dbf8191e31db72382bb181176b8b41416bc67ef0990eccf642dd414a86698`, 19,984 B | 720 | 2022-09-01T00:00 .. 2022-09-30T23:59:59.999Z |
| `um_funding_rate` monthly `ICPUSDT-fundingRate-2022-09.zip` | `binance-f3a552a01cd182d5` | `f3a552a01cd182d52ae924128fc09051f0cdba20bb41b788cd13f019d693aa8f`, 710 B | 90 | 2022-09-01T00:00 .. 2022-09-30T16:00 settlements |

Every listed object exists locally and its bytes re-hash to the manifest's `sha256`. The manifest
names **no** `um_klines` daily entry for 2022-09-22..26; the backfill's work list
(`data/reports/pb1/census/backfill_targets.json`) names the 21 advertised days 2022-09-01..21 only.

## 4. Evidence: per feed, per day

The venue catalogue captured by the census on 2026-10-16
(`data/reports/pb1/census/catalogue_2026-10-16.jsonl.gz`) advertises, for
`data/futures/um/daily/klines/ICPUSDT/1h/`:

- objects for every day 2022-09-01..21 and 2022-09-27..30 (21 and 4 objects);
- **no object** for 2022-09-22, 23, 24, 25 or 26 (measured absent, not a download failure).

Raw-byte inspection (`zipfile` member read, the project's own `parse_kline_csv` accepts every
file):

| Day | `um_klines` ICPUSDT monthly | daily file (local) | mark rows | funding settlements | `ICPUSDT_SETTLED` monthly rows |
|---|---|---|---|---|---|
| 2022-09-20 | absent | 24 rows | 24 | 3 | 24 (vol 0, close 6.44) |
| 2022-09-21 | absent | 24 rows | 24 | 3 | 24 (vol 0, close 6.44) |
| 2022-09-22 | absent | **absent** | 24 | 3 | 24 (vol 0, close 6.44) |
| 2022-09-23 | absent | **absent** | 24 | 3 | 24 (vol 0, close 6.44) |
| 2022-09-24 | absent | **absent** | 24 | 3 | 24 (vol 0, close 6.44) |
| 2022-09-25 | absent | **absent** | 24 | 3 | 24 (vol 0, close 6.44) |
| 2022-09-26 | absent | **absent** | 24 | 3 | 8 (vol 0, close 6.44) |
| 2022-09-27 | 22 rows, 02:00..23:00 | absent | 24 | 3 | absent |
| 2022-09-28 | 24 rows, 00:00..23:00 | absent | 24 | 3 | absent |

The mark-price rows carry real, varying values on the five days (e.g. 2022-09-23T06:00 open
6.33962595 close 6.24578486), while the kline rows that exist are all zero-volume constant-price
stubs. The funding settlements on the five days are three per day at the archived rate 0.0001
(interval 8 h); the archive carries the whole month.

Timestamps: every daily kline file covers its day's `00:00` through `23:59:59.999Z`; the monthly
object's 2022-09-27 rows run `02:00` through `23:00` (22 rows, each `close_time = open_time + 1 h -
1 ms`); the `ICPUSDT_SETTLED` rows on 2022-09-22..25 run `00:00`..`23:00` (24 rows each) and
2022-09-26 stops at `07:00` (`close_time` `07:59:59.999Z`, 8 rows). The mark and funding rows are
all 24 and 3 per day respectively, including the five days.

### 4.1 The instrument's own tape history (source evidence, [G p.14])

Read from the venue's monthly objects:

- the last hour with nonzero volume in `ICPUSDT-1h-2022-06.zip` is 2022-06-10T09:00Z (row
  `1654851600000`, volume 1156.36, close 6.44);
- from 2022-06-10T10:00Z (row `1654855200000`) the venue published constant-price 6.44,
  zero-volume stub hours in both directory families; the settled artifact's 2022-09 monthly object
  carries 608 such rows through 2022-09-26T07:00Z (the last row; `close_time` 07:59:59.999Z);
- the current `ICPUSDT` directory's 2022-09 monthly object starts at 2022-09-27T02:00Z with real
  volume (first row: open 6.610000, close 6.353000, volume 560265, quote volume 3569399.399000);
- the 2022-09 monthly object's catalogue `LastModified` is 2022-10-26T14:11:42Z, the same timestamp
  as the `ICPUSDT_SETTLED` 2022-09 monthly object, and the current monthly file contains only the
  new tape from 2022-09-27T02:00Z: the current symbol's monthly file was (re)written on that date
  with the new tape only, while the settled history lives in the `ICPUSDT_SETTLED` directory.

So the five days are the **tail of a zero-volume halt/stub period of a contract that settled and
relaunched**, not a run of missing trades inside a live tape.

## 5. Finding: a genuine venue/data gap, not an ingestion defect

The defect hypotheses and their measurements:

| Hypothesis | Measurement | Verdict |
|---|---|---|
| A parser key or symbol filter dropped rows | The monthly object parses to exactly its manifest row count (94) under the project's detector; its first row is 2022-09-27T02:00. No row for 22-26 exists in the bytes to drop. | rejected |
| A date-boundary or overlap-merge bug dropped the daily files | The merged manifest names the 21 advertised daily days 01..21; the backfill target list excludes 22..26 because the venue's daily tree advertises no object for them. The catalogue (2026-10-16) confirms the absence. | rejected |
| A manifest merge dropped entries that were downloaded | The raw zone index (81,787 directories) and the registry contain no `ICPUSDT` daily object for 22..26; there is nothing downloaded to merge. The registry's 26 `ICPUSDT` 2022-09 rows are 21 daily klines, the current monthly kline, the settled artifact's monthly kline, the funding archive and the two mark archives. | rejected |
| The venue published the objects, but the census missed them | The census's own M<->V pass compared 80,824 object sizes and `LastModified` values, and re-listed the daily mark family; it recorded these five days as `not advertised anywhere` with reason `outage` (`census.json.unfixable_days`). | rejected |
| The venue's `ICPUSDT` trade archive genuinely has no rows for the five days | Monthly starts 2022-09-27T02:00; daily tree advertises no 22..26 objects; the only rows covering the days are the `ICPUSDT_SETTLED` artifact's zero-volume stubs and the mark-price feed. | **accepted** |

The census already assigns the [G p.7] reason code: all five days are
`class: interior_hole`, `reason_code: outage`, `symbol: ICPUSDT` in `census.json.unfixable_days`
(5 of the corpus's 7 `outage` days; the other 1,546 unfixable days are `terminated`/`pre_listing`
cases). The 165 hours the backfill left missing corpus-wide include these 120 hours plus the 2
hours of 2022-09-27T00:00..01:59.

The object's provenance closes the "the manifest is stale" reading: the original PB1 klines pass
manifest (2026-10-11, preserved at `data/reports/pb1/census/previous/klines.archive_manifest.json`)
already carries the same `9d2b210a...` sha256, 4,045-byte, 94-row entry, and the census's M<->V
comparison found the venue's current object size equal to the manifest's with **0 objects changed
after fetch**. The bytes the world reads are the venue's current bytes, not a stale local copy.

## 6. Why the `ICPUSDT_SETTLED` rows and the mark feed are not a repair

- **Different instrument directory, excluded by PB2.** `binance_usdm:ICPUSDT_SETTLED` is a
  settled artifact (`specs/pb1_refresh_design.md` section 3.2, class
  `delivery_or_settled_artifact`; D87/PD25). The PB2 membership log carries it with
  `eligible: false`, `primary_reason: archive_settled_artifact`; the world's tables carry no
  `ICPUSDT_SETTLED` row. Filling `ICPUSDT` from it would silently change the instrument identity
  the gate published.
- **The rows are zero-volume stubs, not trades.** All 96 hourly rows on 2022-09-22..25 and the 8
  rows on 2022-09-26 (104 rows; the artifact itself stops at 09-26T07:00Z) are
  `volume = 0.00`, `quote_volume = 0.0000`, `close = 6.44`, the same
  constant the venue published from 2022-06-10T10:00Z. [G p.14] permits a stale valuation only
  **with a flag**; it forbids forward-filling executable prices. PD23's model would call a
  complete 24/24 zero-volume day `no_trade` (usable), but the artifact is not the current
  instrument's feed and 2022-09-26 would still be an 8-hour incomplete day.
- **The mark feed is not the trade feed.** `um_mark_price_klines` covers all five days with real,
  varying values, but the M2 contract's `bars_daily`/`bars_hourly` are built from `um_klines`;
  mark prices are used only for the funding settlement read (`specs/p2_design.md` section 3).
  Substituting mark closes for trade closes is an evaluator/world methodology change, out of
  scope here and never made silently.

Repairing by merging the `ICPUSDT_SETTLED` stubs would therefore be a deliberate data-version
change with a changed instrument identity and a stale-price valuation, not a restoration of
missing ICPUSDT bytes. D196 authorizes a repair only where the venue rows exist and the ingestion
dropped them; this is not that case.

## 7. Data-version statement

No data-version change is made. The world P1-REAL-0030 read is unchanged:

| Quantity | Value |
|---|---|
| world hash (`TableSet.world_hash()`) | `75e2ac1f9f3651cab28a68251255fdc5be400bf1b4360e103781e7935cb1de16` |
| `bars_daily` table sha256 | `154a3f8415f5320cbc3669846ce7e262dde2a3e6a0e24df46ea7811f879d3758` |
| klines manifest sha256 | `b466046c4a660414c818aae4830e08e6517025d83c0241578f64b76fd6972a5d` |
| bars coverage | usable 169,199; stale `no_trade` 3,297; incomplete `outage` 218; nonpositive 0 |
| ICPUSDT bars coverage | 960 daily rows: 855 usable, 103 `no_trade`, 2 `outage` (2021-05-11, 2022-09-27); 5 days absent (this hole) |

Old and new world digests are identical (no repair). Every earlier campaign record keeps its own
tape pins: P1-REAL-0030's `accounting.json` still names `b466046c...` and
`75e2ac1f...`; no manifest, raw object, registry row, `reports/gate_c` pin or hand fixture is
touched. Had a repair been made, it would have been add-only for the five days and would have
published old/new hashes; section 5 and 6 explain why no add-only repair exists.

## 8. Invariants and failure modes

Invariants:

1. Missing is never zero: the five days remain absent from `bars_daily`; the census's `outage`
   code is the record.
2. Raw bytes are immutable: the audit reads and hashes; it writes nothing under `data/`.
3. No fabricated row: no trade bar is manufactured from mark prices, from the settled artifact, or
   from a stale close.
4. The world the campaigns read is unchanged: the klines manifest, the raw zone and the PB2 log
   keep their digests; the reused world digest `75e2ac1f...` still binds.
5. Certified pins are untouched: `reports/gate_c`, `reports/pb5/baseline_freeze.json`,
   `reports/pb1/source_by_instrument.json` and `tests/fixtures/hand/` are not edited.

Failure modes for the test:

| Situation | Behaviour |
|---|---|
| The checkout does not carry the gitignored `data/` tree | The real-tape tests skip with a named environment message (`AIQUANT_REPO_ROOT` can point a worktree at the checkout that has the tape); no assertion is weakened. |
| A raw object's bytes no longer re-hash to the manifest | The existing `ArchiveReader` digest check refuses; the new tests also assert the pinned sha256s. |
| The venue catalogue artifact is absent | Skip the catalogue assertion only; the raw-bytes assertions still run. |
| A future ingestion adds a genuine ICPUSDT row for the five days | The new bar-shape test fails on the changed world, forcing a deliberate data-version review rather than a silent move. |

## 9. Acceptance: D196 clause -> evidence and test

| D196 requirement | Satisfied by | Test |
|---|---|---|
| Map the raw objects the world should read and whether they exist locally | section 3 table; raw-object sha256s re-measured | `test_the_icpusdt_monthly_archive_starts_after_the_hole` |
| Inspect the venue rows per feed per day | sections 4 and 4.1; the raw zip members read directly | `test_the_venue_catalogue_advertises_no_icpusdt_daily_object_in_the_hole`, `test_the_settled_artifact_rows_are_zero_volume_stubs` |
| Identify an ingestion defect or a genuine gap | section 5; four hypotheses rejected with measurements | `test_the_merged_manifest_names_no_daily_entry_for_the_hole` |
| A repair is add-only and publishes hashes, or the gap is documented | section 7: no repair; the world digest is unchanged | `test_the_built_bars_leave_the_hole_unpriced` |
| The honest handling is recommended | section 10 | the design document; the existing fixture-scale refusal test is unchanged |
| A test pins the absence with its evidence | the tests below | `tests/unit/test_icpusdt_2022_09_gap.py` |
| No network, no data edit, no evaluator change, no certified pin moved | the audit is read-only; only this spec and the test module are added | `git diff --stat` (reported) |

## 10. Recommendation and escalations

**Recommendation: keep the feasibility refusal.** The venue's `ICPUSDT` trade archive has no rows
for 2022-09-22..26; the only rows that cover them are a settled artifact's zero-volume stubs and
the mark feed. [G p.14]'s conservative reading is exactly the current behaviour: an unresolved
outage makes the affected candidate inconclusive rather than inventing an executable price. The
refusal's detail already names the instrument and each unpriceable day (the screen's measured
detail, `unresolved_terminal_positions`), so the loss is inspectable.

**Escalation 1 (controller decision, not taken here): a declared exclusion / termination.** The
venue evidence shows the last hour with nonzero volume was 2022-06-10T09:00Z and the relaunch
tape starts 2022-09-27T02:00Z. A declared treatment could end the instrument's tape at the last
genuine trade (the class-10 `terminated` reading would then close a held position at its last
observed close and make the terminal inert) and treat the relaunch as a new listing (or the same
instrument's new tape). This is honest and would remove this refusal cause, though the candidates
would also be re-evaluated on changed eligibility sets. It is a data-version event that changes the
PB2 membership/eligibility sets (the 103 `no_trade` stub days are currently counted as usable),
the world digest, and the reuse guard; the PB2 outputs are Gate-B pinned (D116), so it travels
with a re-certification. It must not be bundled into this audit. Note the gate already reacts to
the halt: the PB2 log marks `ICPUSDT` ineligible from 2022-06-15 (`outside_top_50`, later
`below_median_daily_quote_volume`), yet the candidates can still hold it because the panel is
built over the **ranked** union, not the eligible set (E-P2-5). A declared exclusion must
therefore act on rankability/holdability or on the tape, not only on the eligibility flag.

**Escalation 2 (controller decision, not taken here): mark-price valuation of a halted held
instrument.** [G p.17] marks P&L between marks and the venue's mark feed does price the five days,
but the M2 world uses trade bars for valuation and mark prices only for funding. Carrying a stale
valuation "with a flag" [G p.14] or valuing at the mark is a deliberate evaluator/world
methodology change; it is out of scope for a read-only data audit and for this builder (no
`src/aiquant/search` or evaluator edits).

**No escalation on the data itself:** there is nothing to re-download for the current `ICPUSDT`
symbol; the venue advertises no object for the five days. The `ICPUSDT_SETTLED` objects are a
different directory and a different PB2 category.

## 11. Files

- This design document: `specs/icp_data_audit_design.md`.
- The evidence test: `tests/unit/test_icpusdt_2022_09_gap.py` (presence-conditional, read-only,
  no network, no hand fixture touched).
- No source, manifest, registry or data change.
