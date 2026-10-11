# PB1 design: Binance USD-M acquisition adapter

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective:
N/A (no UI). Backend and Security perspectives apply.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`; plan =
`docs/plan_phase0b.md` (PB1, [G p.13]/[G p.33]); binding decisions D82-D88
(`docs/decision_log.md`), D14/D15/D24/D27 (WP1/WP5 conventions reused). Storage API =
`specs/wp1_design.md` (`SnapshotStore.ingest_file`); adapter discipline mirrored from
`specs/wp5_design.md`. Traceability rows served: [G p.13] acquisition sequence and
source-by-instrument matrix, [G p.33] Days 7-8 completion evidence, [G p.32] sizing discipline,
[G p.5, 7] raw zone and the `source_snapshot` contract.

**No research threshold is introduced by this work package.** Every constant below is either a
venue-published fact, a [G] statement, or an engineering default listed in section 10 and carried
in the decision-log style of D24. Nothing here alters a [G] number.

## 1. Scope

In scope ([G p.13] "Download completed monthly hourly klines, use daily files for the incomplete
archive month, and reconcile overlaps. Obtain funding history, mark-price data and contract
specifications for the same instruments... Save archive checksums and replacement versions";
"First validate BTC and ETH over a short interval containing at least one funding settlement and a
day boundary"; "Then enumerate archive symbols, including inactive ones, and produce coverage
summaries before downloading a larger universe"; "Use REST for supported gaps or recent records
with explicit pagination, retry/backoff and rate limits. Record query bounds and last returned
timestamp; deduplicate at the event key"; PB1 also names the BTC/ETH **spot** klines for the
carry legs and the one-shot `exchangeInfo` snapshot):

1. `adapters/binance_archive.py`: the archive adapter — S3-style symbol enumeration (including
   inactive symbols), the byte/size measurement pass (no download), the per-file schema detector,
   download with bounded concurrency, `.CHECKSUM` verify-and-refuse, resumability, ZIP/response
   caps, registry ingestion through the WP1 storage API, the derived UTC daily bars ([G p.13]),
   and the monthly-vs-daily overlap reconciliation (plan ambiguity 7).
2. `adapters/binance_rest.py`: `/fapi/v1/fundingRate` gap-fill (the incomplete month, plus the
   archive/API conflict cross-check) and the one-shot `exchangeInfo` snapshot flagged
   `current_only`.
3. `adapters/kraken.py`: the documented [G p.13] spot fallback client ONLY (downloadable OHLCVT
   history + public REST). No perpetual claims, no acquisition in this work package.
4. One CLI per module.
5. Offline tests with recorded fixtures under `tests/fixtures/synthetic/pb1/`.

Out of scope: universe decisions and symbol-family classification (PB2, PD25/D87 — PB1 acquires
every directory, including the dated-delivery and `*SETTLED*` families, and classifies nothing);
eligibility, gap classification, baselines; any Kraken download; the full-universe download (it
runs after the controller's go-ahead); the boundary probes (PB2/PB3).

## 2. Verified facts (controller probes, 2026-10-11) that this adapter encodes

| Fact | Where it appears in code | Test |
|---|---|---|
| Archive at `https://data.binance.vision` | `ARCHIVE_BASE_URL`, `ARCHIVE_HOSTS` | `test_url_shapes_*` |
| Monthly prefixes `data/futures/um/monthly/{klines,markPriceKlines}/<SYM>/1h/`, `data/futures/um/monthly/fundingRate/<SYM>/` | `Feed.listing_prefix` | `test_url_shapes_*` |
| Daily `data/futures/um/daily/klines/<SYM>/1h/<SYM>-1h-YYYY-MM-DD.zip` | `Feed.daily_listing_prefix` | `test_url_shapes_*` |
| Spot `data/spot/monthly/klines/<SYM>/1h/` | `Feed.SPOT_KLINES` | `test_url_shapes_*` |
| Every zip has a `.CHECKSUM` (`sha256  filename`) | `parse_checksum_line`, `verify_checksum` | `test_checksum_*` |
| S3 listing `https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?prefix=...&delimiter=/`, paginated by `NextMarker` | `parse_s3_listing`, `list_symbols` | `test_s3_listing_*`, `test_next_marker_pagination` |
| Listing WITHOUT delimiter returns `Contents` with `Size` | `list_objects`, `measure_targets` | `test_measure_uses_listing_sizes` |
| Kline CSVs: 12 columns; header presence varies PER FILE (futures 1h headerless <=2021-12, headered >=2022-01; spot headerless in the verified samples) | `detect_csv_schema`, `KLINE_COLUMNS` | `test_detector_*`, `test_transition_slice_*` |
| `markPriceKlines` headered 12-col with zero volume fields (count = 3600, verified) | `MARK_PRICE_COLUMNS`, `Feed.UM_MARK_PRICE_KLINES` | `test_detector_mark_*` |
| `fundingRate` headered `calc_time,funding_interval_hours,last_funding_rate` | `FUNDING_COLUMNS` | `test_detector_funding_*` |
| Timestamp units: futures ms; spot µs from 2025-01; detect per file (13 digits ms, 16 µs, else reject) | `TimestampUnit`, `detect_timestamp_unit`, `to_ms` (conversion exactly once) | `test_detector_ms`, `test_detector_us`, `test_ambiguous_unit_rejected` |
| `close_time` = last millisecond of the bar (1h 00:59:59.999; 1d 23:59:59.999) | `KlineRow.close_time_ms` stored as-is, never rewritten [D86] | `test_close_time_stored_as_is` |
| No daily `fundingRate` prefix; the incomplete month's funding comes from REST | `Feed.supports_daily` (False for funding/mark) | `test_daily_unsupported_feeds_reject` |
| `fapi.binance.com` fundingRate returns `fundingTime`/`fundingRate`/`markPrice`/`rateType` | `FundingRateEvent` | `test_funding_*` |
| `exchangeInfo` is a current-value snapshot | `CURRENT_ONLY_FLAG` in `schema_version` and the coverage note | `test_exchange_info_is_flagged_current_only` |

### 2.1 Discrepancy found while building (reported, not silently resolved)

The plan's facts table (line 26) lists the UM kline CSV as "12 columns
(`open_time,open,high,low,close,close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore`)"
— eleven names against a stated count of twelve. The real files (re-downloaded and inspected
2026-10-11: BTCUSDT 1h 2021-12/2022-01/2024-01, 1d 2024-01, daily 2026-10-03, spot 2024-01) carry
twelve columns in the order
`open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore`
— `volume` is column 6 and `close_time` is column 7. The list in the plan is therefore missing the
`volume` field; the layout itself is the standard twelve-column one and is what the detector
accepts. Because [G p.13]/D88/PD1 forbid assuming a shape, the detector derives everything from
the file: the header line when present, the column count, and the position of `close_time` is
checked against the constant below, which was written down from the downloaded bytes, not from the
plan's parenthetical. Reported to the controller in the hand-off.

### 2.2 Discrepancy found while building: the settlement mark price (REPORTED, PB3 is affected)

`[G p.17]` reads "at a funding event with signed rate f and settlement mark M, the position's cash
flow is −q·M·f", and the frozen **D86** fixes the bar: "the 00:00 funding settlement uses the mark
close of the 23:00–24:00 hourly mark bar", i.e. the close of the mark bar whose `close_time` is
`T − 1 ms`.

The hand reconciliation on the live slice (2026-10-11) shows that this is **not** the value the
venue settles on. Binance publishes the settlement mark price in `GET /fapi/v1/fundingRate`
(`markPrice` at `fundingTime`), and for every one of the 186 settlements of the slice it equals the
`open` of the `markPriceKlines` bar that **starts** at the settlement instant, not the `close` of
the bar that ends there:

| Settlement (UTC) | f (archive = REST) | D86 close of the ending bar | venue / REST `markPrice` |
|---|---|---|---|
| BTCUSDT 2024-01-01T00:00Z | 0.00037409 | 42310.0 | 42313.90000000 |
| BTCUSDT 2024-01-01T08:00Z | 0.00027213 | 42522.57785816 | 42525.11019858 |
| ETHUSDT 2024-01-01T08:00Z | 0.00031096 | 2286.33682895 | 2286.35660167 |

Over the 93 January settlements of each symbol the venue convention reproduces the REST `markPrice`
exactly 75/93 (BTC) and 77/93 (ETH) times, while the frozen D86 bar reproduces it 14/93 and 22/93
times with a worst relative difference of 5.2e-04 (BTC) and 2.8e-04 (ETH). The remaining misses are
settlements whose published `fundingTime` is off the hour by a millisecond
(`...00.001Z`, e.g. 1704412800001), where even the literal `T − 1` lookup of D86 finds no bar at
all.

The adapter therefore ships **both** conventions, each documented, each pinned by a recorded-bytes
regression test, and neither changes any other behaviour:

- `settlement_mark_price(rows, T)` — the frozen D86 reading (close of the bar ending at `T`).
- `settlement_mark_price_venue(rows, T)` — the open of the bar starting at `T`, which is the value
  the venue actually settles on and the one the REST snapshot publishes per settlement.

**This is a controller/PB3 decision, not a PB1 one**: PB1 acquires `markPriceKlines`, the archived
funding rates and the REST cross-check either way. Recorded as a blocking question for PB3.

### 2.3 Findings of the full-universe run (2026-10-11)

Measured, then reported rather than worked around ([D88]: an unknown shape is refused, never
parsed best-effort). All of them are recorded in `reports/pb1/source_by_instrument.md`:

1. **markPriceKlines has a headerless variant too.** D88/the facts table record the feed as
   "headered" (verified on 2024-01 and 1m samples). The full run detected 2,560 headerless files
   against 22,455 headered ones for the same feed (`source_snapshot.schema_version` groups), the
   same early-month split as the kline tree (2,056 headerless / 30,575 headered). The per-file
   detector handled both without an assumption, which is the point of PD1.
2. **The spot archive has two shapes my detector refuses** (34 files of 254, all preserved): the
   earliest months (2017-08 … 2017-12) carry a FLOAT in the twelfth column (`ignore`, `0` from
   2018 on), and twelve later months contain a zero-volume stub bar whose `close_time` is
   mid-hour (ETHUSDT 2023-03 row 564 ends at 13:19:43.061 and the 14:00 bar follows). The
   perpetual feeds are unaffected (0 such refusals in 24,412 kline files).
3. **One defective vendor row in a dated delivery contract**: `BTCUSDT_210326/2021-02` row 0 has
   `high = 35999.4` below `open = 36054.1` and `close = 39550.0`; refused by the [G p.7] invariant.
4. **Measured month gaps** (7 rows) and the cross-feed coverage counts (13 kline-only `*SETTLED*`
   directories, 1 mark-only symbol `GAIBUSDT`) are in the matrix report.

### 2.4 Funding times are not always on the hour

The archived `calc_time` of some settlements carries a millisecond offset (BTCUSDT 2024-01-05
settles at 1704412800001). Any settlement arithmetic that assumes an exact hour boundary must
handle it; the REST response is the authoritative mark for those instants.

## 3. Module map

| Module | Contents |
|---|---|
| `adapters/errors.py` (extended) | `VendorChecksumMismatchError` (the vendor's published `.CHECKSUM` disagrees with the downloaded bytes). |
| `adapters/binance_archive.py` | `Feed`, `PeriodKind`, URL builders, `ArchiveTarget`, `parse_s3_listing`, `list_symbols`, `list_objects`, `measure_targets`, `SchemaDecision`, `detect_csv_schema`, `parse_kline_file`, `parse_funding_file`, `verify_checksum`, `download_and_ingest`, `derive_daily_bars`, `reconcile_hourly_overlap`, `settlement_mark_price`, `build_manifest`, `main`. |
| `adapters/binance_rest.py` | `FundingRateEvent`, `funding_rate_gapfill`, `exchange_info_snapshot`, `parse_funding_payload`, `main`. |
| `adapters/kraken.py` | `parse_ohlc_payload`, `fetch_spot_ohlc`, `parse_ohlcvt_csv`, `build_ohlcvt_url`, `main`. |

Dependency direction: `binance_archive`/`binance_rest`/`kraken` -> `http`, `errors`, `ziputil`
(archive), `provenance`, `aiquant.storage.snapshot`, `aiquant.registry.sqlite_events`,
`aiquant.utc`; the three do not import each other. Storage/registry code is untouched.

## 4. Data contracts

### 4.1 URL shapes

`ARCHIVE_HOSTS = ("data.binance.vision", "s3-ap-northeast-1.amazonaws.com")`; every `HttpClient`
call passes this allow-list, so a redirect or a typo cannot reach a foreign host (D25 discipline).
All URLs are public; no key is read, and no query parameter carries a credential (D15 screen
still applies inside `ingest_file`).

| Feed | listing prefix (`data/futures/um/...`) | monthly file | member | daily |
|---|---|---|---|---|
| `UM_KLINES` | `monthly/klines/<SYM>/1h/` | `<SYM>-1h-<YYYY-MM>.zip` | `<SYM>-1h-<YYYY-MM>.csv` | yes |
| `UM_MARK_PRICE_KLINES` | `monthly/markPriceKlines/<SYM>/1h/` | `<SYM>-1h-<YYYY-MM>.zip` | `<SYM>-1h-<YYYY-MM>.csv` | no |
| `UM_FUNDING_RATE` | `monthly/fundingRate/<SYM>/` | `<SYM>-fundingRate-<YYYY-MM>.zip` | `<SYM>-fundingRate-<YYYY-MM>.csv` | no |
| `SPOT_KLINES` | `spot/monthly/klines/<SYM>/1h/` | `<SYM>-1h-<YYYY-MM>.zip` | `<SYM>-1h-<YYYY-MM>.csv` | yes (spot) |

`checksum_url = url + ".CHECKSUM"`.

### 4.2 Per-file schema detector (D88/PD1, [G p.13] "check source rows against the documented schema")

`detect_csv_schema(feed, text) -> SchemaDecision` is the only entry point; nothing downstream
re-derives a shape. Steps:

1. Split on `\n`, drop a single trailing empty line; an empty body raises `ParseError`.
2. **Header presence**: the first line's first field is all digits => headerless; otherwise it must
   equal the feed's known column list exactly (12 names for the two kline families and mark, 3 for
   funding), else `ParseError`. This is the `[G p.13]`/D88 detection: the same feed has both shapes.
3. **Column count**: every data row must have exactly the feed's expected count (12 / 3). A
   mismatch raises `ParseError` naming the row index (an 8-column mark file, a ragged row).
4. **Timestamp unit** (PD1): from the first data row's time field — 13 digits => `ms`, 16 => `us`,
   anything else raises `ParseError`. Every data row must yield the same unit, else `ParseError`
   ("intra-file inconsistency"). Conversion to canonical milliseconds happens exactly once, in
   `to_ms` (`us` values are divided by 1000 with floor division, exact for Binance values).
5. **Row invariants** (`[G p.7]` "Validate domain invariants: high >= open/close >= low; nonnegative
   volume; unique times"): strictly increasing time field, unique times, non-negative
   volume/count/taker volumes, `high >= max(open, close)`, `low <= min(open, close)`, and the
   interval endpoint `close_time = open_time + interval_ms - 1` ([G p.33] "validate... interval
   endpoints"). Funding rows: `funding_interval_hours > 0` and a finite rate. Any violation raises
   `ParseError` (`schema_error`), never a best-effort parse.
6. The decision is rendered as `schema_version`, e.g.
   `binance-um-klines-1h-headered-12col-ms-v1`, and stored on the `source_snapshot` row so the
   detector's decision travels with the bytes.

`close_time` is stored **as-is** ([D86]): the parser never rewrites, rounds or clamps it.

### 4.3 Snapshot contract per file (`SnapshotStore.ingest_file`)

`source = "binance"` for archive and REST rows, `"kraken"` for Kraken (`[a-z0-9_]{1,64}`).
Per archive file: `url` = the exact zip URL (public), `fetched_at_utc` = the time of the response,
`schema_version` = the detector label, `license_note` = section 8 string, `adapter_commit` from
`provenance.adapter_commit`, `row_count` = the measured number of data rows (basis
`caller_supplied`; D14: a CSV count is only ever a computed one), `coverage_note` =
`measured after parse: <n> rows; schema <label>; first_open_time=<ISO>; last_close_time=<ISO>;
checksum .CHECKSUM sha256 verified; final_url=...; etag=...; last_modified=...`.

A file whose parse fails is **still ingested** (failed results are preserved, [G p.12]) with
`coverage_note = "PARSE FAILED: <reason>; coverage not measured; <transfer_note>"`,
`row_count=None` (the registry then stores an `unavailable:` basis), and an `AcquisitionFailure`.
The same applies to a checksum mismatch, flagged `CHECKSUM MISMATCH`.

### 4.4 Resumability and immutability

Before a download, the adapter looks for a registered snapshot with the same `url`. If one exists
**and its bytes verify** (`SnapshotStore.verify_snapshot`, which recomputes SHA-256 and re-reads the
manifest), the download is skipped; the local file is re-read and re-run through the detector so the
manifest entry carries the same measured decision as a fresh download. New bytes at the same URL
produce a new `snapshot_id` through `ingest_file` (WP1 idempotence) — the old snapshot is never
overwritten. `--refresh` bypasses the skip.

### 4.5 Download concurrency and the registry

Downloads and parsing run on a `ThreadPoolExecutor` bounded by `--workers` (default 8, hard cap 8).
All registry access happens on the **main thread** (the WP1 `Registry` opens its connection with
SQLite's default same-thread check and holds it in `BEGIN IMMEDIATE` transactions, so it must not be
shared across threads). Therefore: the main thread reads the registry to plan the batch, workers
only perform HTTP and CPU work, and the main thread ingests results in deterministic task order.
Writes stay short (one `ingest_file` per file) so the concurrent SEC job's registry writes are not
blocked. Each worker gets its own `HttpClient` (the shared client's `RateLimiter` is not
thread-safe); the aggregate request rate is therefore `workers / min_interval_s`, recorded in the
manifest.

`min_interval_s` default 0.25 s per worker (engineering default, D24 style). The `exchangeInfo`
snapshot publishes the venue's own `rateLimits` block (`REQUEST_WEIGHT` 2400/min), which is stored
as evidence; the REST client's 2 requests/second default is two orders of magnitude below it.

### 4.6 Derived daily bars ([G p.13]; PD2, PD23, D86)

`derive_daily_bars(rows) -> DailyBarSet`: group the hourly rows by the UTC day of `open_time`; a day
finalizes only when its hours are exactly the 24 slots `00:00..23:00` (PD2); incomplete days are
dropped and returned in `dropped_incomplete_days` (never zero-filled, never forward-filled). A
finalized `DailyBar` carries `day_open_ms` (00:00 UTC), `open/high/low/close`, summed
`volume`/`quote_volume`/`count`, `hour_count = 24`, `usable` (PD23: complete set and `close > 0`),
and `close_time_ms` = the **last hourly bar's** `close_time` (D86), so a previous UTC day's derived
bar satisfies `close_time < 00:00` at the next decision.

### 4.7 Overlap reconciliation (plan ambiguity 7)

`reconcile_hourly_overlap(monthly_rows, daily_rows)`: for every `open_time` present in both
sources, compare all fields; a difference raises `ParseError` with the field and both values
("stops the release with `schema_error` until classified"). Rows present in only one source are
reported (the daily archive covers the incomplete month only, so a missing side is expected and is
not an error). Float fields are compared exactly (both sides parse the same decimal literals);
volumes are compared with `math.isclose(rel_tol=1e-9)`, an engineering comparison tolerance whose
observed maximum is printed in the slice evidence (see section 10).

## 5. Behaviour

### 5.1 `--enumerate`

For each selected feed: `list_symbols` walks the S3 listing with `delimiter=/` and follows
`NextMarker` until `IsTruncated` is false. Symbol directories are returned verbatim, including
inactive and non-perpetual families (PB1 does not classify them; PD25 is PB2). An `IsTruncated`
page without a `NextMarker` raises `ParseError` (an incomplete universe must never look complete).

### 5.2 `--measure`

For each selected symbol/feed the listing is walked **without** `delimiter`, so each object reports
`Size`; the adapter records data bytes and `.CHECKSUM` bytes separately and prints the total. This
is the [G p.13]/[G p.32] "coverage summaries before downloading a larger universe" and the byte
measurement the plan requires before the full pull. Nothing is downloaded.

### 5.3 `--download`

Plan the batch (registry lookup, resumability) -> download + checksum + parse in parallel ->
ingest sequentially. Per file: GET the zip, GET `<url>.CHECKSUM`, `verify_checksum` (SHA-256 of the
bytes and the checksum line's filename), read the single member through `ziputil`
(`MAX_UNCOMPRESSED_BYTES = 64 MiB`, D24) with the member name checked, run the detector/parser,
then `ingest_file`. A failure is recorded and does not stop the batch; the CLI exits 1 at the end.

### 5.4 `binance_rest`

`funding_rate_gapfill(store, client, symbol, start_ms, end_ms)`: `GET /fapi/v1/fundingRate` with
`symbol`, `startTime`, `endTime`, `limit=1000`, retried by `HttpClient` on 429/5xx/transport
errors with the bounded schedule and the injected rate limiter. Each page's raw JSON body is
ingested as its own snapshot (evidence of exactly what the vendor returned); events are
deduplicated at `(symbol, fundingTime)` and returned sorted by `fundingTime`. The result records
`query` (start/end ms, pages, page size), `last_returned_funding_time_ms` (the maximum
`fundingTime` seen, or `None`) and `duplicates_dropped`. Pagination advances the cursor to
`last_funding_time + 1` and stops on a short page or when the cursor passes `end_ms`.

`exchange_info_snapshot`: one `GET /fapi/v1/exchangeInfo`, ingested whole, `schema_version`
`binance-um-exchangeinfo-json-current_only-v1`, coverage note beginning `current_only: ...` and
stating [G p.14] that today's exchange-info cannot prove the historical universe.

**Stored URL for REST rows**: the `source_snapshot.url` of a funding page is the exact request URL,
query string included (`...?symbol=...&startTime=...&endTime=...&limit=...`), because [G p.13] asks
for the query bounds to be recorded and the WP5 OSAP adapter stores its query-bearing Drive URL the
same way. Every parameter is screened by the D15 rule inside `ingest_file`, and the coverage note
repeats the bounds in words. No credential is ever placed in one of these URLs.

### 5.5 `kraken`

The [G p.13] spot fallback only. `fetch_spot_ohlc` calls `GET https://api.kraken.com/0/public/OHLC`
(allow-list `("api.kraken.com",)`), validates the payload's `error` array and result shape, and
returns typed rows. `parse_ohlcvt_csv` parses the downloadable history format
(`time,open,high,low,close,vwap,volume,count`) and its docstring records the [G p.13] sentence that
intervals without trades are absent. `build_ohlcvt_url(base_url, pair, interval_min)` requires the
caller to supply the documentation base URL: the exact archive host is **not** in the verified facts
and is deliberately not guessed; the function validates it is https and inside the allow-list.
The module states in prose and in `__all__` that this is a spot-only series and never a substitute
for perpetual funding, margin or short execution.

## 6. Invariants

I1. Every downloaded file reaches the raw zone only through `SnapshotStore.ingest_file`; ZIP members
are never extracted to disk (`ziputil` reads bytes only).
I2. A timestamp unit is detected per file and converted exactly once; no downstream code reads a
raw µs field.
I3. A file that does not match a known variant is rejected `schema_error`; it is never parsed
best-effort and never partially ingested as good data.
I4. `close_time` is stored exactly as the vendor wrote it (never rewritten to an exclusive bound).
I5. A mismatch between the vendor `.CHECKSUM` and the downloaded bytes is never accepted as a good
snapshot; the bytes are preserved and flagged.
I6. A refreshed file at the same URL is a new snapshot id; nothing is overwritten.
I7. Missing is never zero: an incomplete UTC day is dropped and reported, never zero-filled; a
missing row count is null with an `unavailable:` basis, never 0.
I8. Every URL is https, inside `ARCHIVE_HOSTS`, and free of credentials; no key is read anywhere in
this work package.
I9. Concurrency is bounded and measured; registry writes happen only on the main thread.
I10. The manifest's data section is a pure function of the ingested evidence: two runs over the same
registry and filters produce the same `entries` hash.

## 7. Failure modes

| Situation | Behaviour |
|---|---|
| A listing page truncates without `NextMarker` | `ParseError` |
| Listing XML is not the S3 shape (no `ListBucketResult`) | `ParseError` |
| Kline/funding CSV with an unexpected column count or an unknown header line | `ParseError` (`schema_error`) |
| Timestamp length is neither 13 nor 16, or two units in one file | `ParseError` (PD1) |
| Non-numeric cell, non-increasing or duplicate time, negative volume, `high < open`, `close_time != open + interval - 1` | `ParseError` |
| ZIP with several members, wrong/path-like member name, declared or actual member above 64 MiB, bad archive, corrupt or encrypted member, non-UTF-8 text | `ParseError` |
| Response body above `max_response_bytes` (256 MiB, D24) | `ResponseTooLargeError` (not retried) |
| `.CHECKSUM` body malformed (not `sha256  name`) | `ParseError` |
| `.CHECKSUM` disagrees with the bytes, or names another file | `VendorChecksumMismatchError`; bytes ingested with `CHECKSUM MISMATCH`; the batch continues |
| The vendor directory/object does not exist (404) | `HttpStatusError`; recorded as a failure |
| Daily files requested for fundingRate/markPriceKlines through the library | `ValueError` naming the missing prefix (`symbol_prefix`, `data_file_names`) |
| Daily files requested through the CLI for a feed with no daily tree | that feed contributes its monthly files only and is named in `daily_unsupported`, which the CLI prints; nothing is skipped silently |
| SQLite reports the shared registry as locked | the write is retried on a bounded, fixed schedule (`LOCK_ATTEMPTS = 5`); every other `sqlite3.OperationalError` propagates at once, and exhausting the attempts re-raises |
| Monthly and daily rows disagree for one `open_time` | `ParseError` (plan ambiguity 7) |
| REST page with a non-JSON body, a missing `fundingTime`, or an error envelope | `ParseError` |
| REST page loop does not advance the cursor | `ParseError` (a stall must not look like the end of history) |
| Kraken payload `error` array non-empty | `ParseError` carrying Kraken's own error strings |
| OHLCVT base URL absent or not https/allow-listed | `ValueError` (never a guessed URL) |
| Uncommitted adapter/storage/registry code without `--allow-dirty` | `AdapterError` from `provenance` (CLI exits 2) |

## 8. License note (copied into every `source_snapshot` row; PB0 owns the register row)

Binance: "Binance public market-data archive (data.binance.vision) and public USD-M futures REST API
(fapi.binance.com), accessed 2026-10-11; public, no credentials used; terms as published by Binance
at acquisition ([G p.13] direction, [G p.4] rule 11); raw data is never committed ([G p.4])."
Kraken: "Kraken public REST and downloadable historical spot OHLCVT files; public, no credentials;
spot only, not a perpetual substitute ([G p.13]); raw data is never committed."

The plan assigns the `docs/data_license_register.md` rows to PB0 ("before acquisition"). They are
**not present** in the repository at the time of this slice; this is reported in the hand-off.

## 9. Acceptance tests (plan PB1 "Acceptance" and the task list) and how each is satisfied

All offline (`tests/unit/adapters/test_binance_archive.py`, `test_binance_rest.py`,
`test_kraken.py`) against recorded fixtures in `tests/fixtures/synthetic/pb1/`, using
`httpx.MockTransport` and a `tmp_path` registry.

| Requirement | Satisfied by | Test |
|---|---|---|
| Headerless month, headered month, the 2021-12 -> 2022-01 transition slice | `detect_csv_schema` | `test_detector_headerless_month`, `test_detector_headered_month`, `test_transition_slice_2021_12_to_2022_01` |
| 8-vs-12-column mark case; unexpected shape rejected | column-count check | `test_detector_rejects_eight_column_mark`, `test_detector_rejects_unknown_header` |
| ms and µs files | `detect_timestamp_unit`, `to_ms` | `test_detector_ms_month`, `test_detector_us_month`, `test_conversion_happens_once` |
| Ambiguous file (`schema_error`) | unit + shape checks | `test_ambiguous_timestamp_length_rejected`, `test_mixed_units_in_one_file_rejected` |
| Checksum mismatch refuses | `verify_checksum`, `download_and_ingest` | `test_checksum_mismatch_refuses`, `test_malformed_checksum_line_rejected` |
| Refreshed file at the same URL is a NEW snapshot id | WP1 + `download_and_ingest` | `test_refreshed_file_is_a_new_snapshot` |
| Zip-bomb refusal | `ziputil` cap | `test_zip_bomb_refused` |
| S3 listing parser on a recorded XML page; NextMarker pagination | `parse_s3_listing`, `list_symbols` | `test_s3_listing_parser`, `test_s3_listing_pagination_by_next_marker` |
| Size measurement without download | `list_objects`, `measure_targets` | `test_measure_uses_listing_sizes_without_download` |
| `close_time` stored as-is | `KlineRow` | `test_close_time_stored_as_is` |
| Pagination/dedup, last-returned timestamp | `funding_rate_gapfill` | `test_funding_pagination_dedup`, `test_funding_last_returned_timestamp_recorded` |
| exchangeInfo flagged current_only | `exchange_info_snapshot` | `test_exchange_info_is_flagged_current_only` |
| Enumeration includes inactive/non-perpetual directories | `list_symbols` | `test_enumerate_includes_settled_and_dated_directories` |
| Resumability: a verified snapshot is skipped | `download_and_ingest` | `test_existing_verified_snapshot_is_skipped`, `test_unverifiable_snapshot_is_not_skipped` |
| Two-run reproducibility of the manifest data section | `build_manifest`, `entries_sha256` | `test_manifest_entries_hash_is_stable` |
| Derived daily bars: 24/24 only, last-bar `close_time` | `derive_daily_bars` | `test_derive_daily_bars_complete_only`, `test_derived_daily_close_time_is_last_hour` |
| Monthly/daily overlap reconciliation | `reconcile_hourly_overlap` | `test_overlap_reconciles`, `test_overlap_mismatch_raises` |
| Kraken is spot-only and offline-tested | `kraken.py` | `test_kraken_*` |
| Dirty-tree refusal; CLI exit codes | `provenance`, CLI `main` | `test_binance_cli_refuses_dirty_without_allow_dirty`, `test_rest_cli_requires_user_agent` |
| Settlement-mark conventions (venue vs frozen D86) | `settlement_mark_price`, `settlement_mark_price_venue` | `test_settlement_mark_conventions_are_pinned_by_recorded_bytes` |
| Registry lock handling | `retry_on_lock` | `test_registry_lock_is_retried_on_a_fixed_schedule`, `test_registry_lock_retry_is_bounded_and_not_a_blanket_retry` |
| Daily-unsupported feeds are reported, not silent | `MeasurementReport.daily_unsupported` | `test_cli_reports_feeds_without_a_daily_archive` |
| Live slice evidence ([G p.33]) | the real run | reported in the hand-off and section 11, not a test (network) |

Fixtures record only the header line and a few rows of real files (with the exact URL) plus
invented bytes for the rejection cases; the `quant-fixture-author`'s hand fixtures under
`tests/fixtures/hand/pb1/` are untouched by this work package.

## 10. Engineering constants and decisions not specified in [G] (for the decision log)

1. `MAX_WORKERS = 8` (plan: "start <= 8"), default `--workers 8`; `min_interval_s = 0.25` per
   worker (default). Not a research threshold; the measured throughput of the slice is recorded.
2. `math.isclose(rel_tol=1e-9)` for the monthly-vs-daily overlap comparison of summed float volume
   fields (both sides parse the same decimal literals; prices are compared exactly). ~1e7 times
   float64 epsilon; the observed maximum difference is reported with the slice evidence.
3. Archive `max_response_bytes` = the `HttpClientConfig` default 256 MiB (D24); ZIP member cap
   64 MiB (`ziputil.MAX_UNCOMPRESSED_BYTES`, D24).
4. REST `limit = 1000` records per page — the endpoint's maximum, verified 2026-10-11 (`limit=1001`
   answers `{"status":"ERROR","code":"99099990","errorData":"illegal params."}`) — and
   `min_interval_s = 0.5` for `fapi`, i.e. two requests per second, deliberately far below the
   venue's own published `REQUEST_WEIGHT` budget of 2400 per minute, which the `exchangeInfo`
   snapshot stores as evidence. Engineering defaults, not vendor statements.
5. The report directory `reports/pb1` holds the deterministic manifest (`archive_manifest.json`),
   whose `entries` section is the reproducible value printed as `entries_sha256`; the run-specific
   `measurement` section (workers, files, bytes, seconds, throughput) is part of the same file
   because [G p.32]/PB1 ask for the measured throughput "in the manifest", and it is excluded from
   the reproducibility hash by construction.
6. Registry lock handling: `LOCK_ATTEMPTS = 5`, backoff `0.5 s x attempt` (fixed, deterministic
   schedule). Engineering default for a registry shared with other acquisition jobs; only a
   `sqlite3.OperationalError` whose message names a lock is retried, retrying is safe because
   `ingest_file` is write-once, and every retry is logged at WARNING so a lock is never invisible
   in a run's output.
7. Concurrency for the full pull (controller instruction after the slice measurement):
   `MAX_WORKERS_CAP = 32`, `ConcurrencyPolicy(start, maximum, minimum, step=4, window=200)`,
   driven by `--workers` / `--workers-max`. The pool steps up after every clean 200-file window
   and down by one step on any exhausted 429/5xx/transport retry. The slice's 8-worker rate
   (6.5 files/s, 71 kB/s) was latency-bound; the full run used 16→32 and measured 21.9 files/s /
   639 kB/s on the kline pass. The final cap, the transitions and the error counts are recorded
   in every manifest; `MAX_WORKERS = 8` stays the default start for small runs.
8. Progress: the CLI prints a progress line every `--progress-every` files (default 2000) with
   rate, bytes, workers, error counts and ETA, and flushes it immediately; stdout is line-buffered
   so a redirected run is watchable.
9. `--matrix` merges per-run matrix reports into the [G p.13] source-by-instrument deliverable and
   cites the `current_only` snapshots (the `exchangeInfo` metadata evidence) found in the registry.

## 11. Slice evidence ([G p.33] Days 7–8 completion evidence; run 2026-10-11)

Scope: BTCUSDT and ETHUSDT, feeds `um_klines` (1h), `um_klines_1d`, `um_mark_price_klines`,
`um_funding_rate`; periods 2023-12 and 2024-01 plus the daily 1h files of 2024-01-15/16; 24 files,
261,371 bytes of zip data, all into the shared raw zone and registry.

| Check | Result |
|---|---|
| Enumeration ([G p.13] "including inactive ones") | um_klines 1056, um_klines_1d 1056, markPriceKlines 1039, fundingRate 988 symbol directories — exactly the counts the verified facts recorded, including the `*SETTLED*` and dated-delivery families |
| Schema detection (per file, no assumption) | klines 1h and 1d: headered 12 columns, ms; markPriceKlines: headered 12 columns, ms, zero volume fields (`count` = 3600); fundingRate: headered 3 columns, ms |
| `.CHECKSUM` verify | 24/24 matched; one cross-checked independently against an out-of-band `curl` of the same sidecar (`bf673f3d…` for BTCUSDT 1h 2024-01) |
| Errors | zero failures, zero checksum mismatches, zero `schema_error` |
| Derived daily bars vs the archive 1d file | 31/31 bars per symbol, **0 field mismatches**, max relative volume difference 1.27e-16 (BTC) / 1.90e-16 (ETH); every `close_time` identical (23:59:59.999) |
| Monthly-vs-daily hourly overlap (ambiguity 7) | 24 hours compared per day for 2024-01-15 and 2024-01-16, max relative volume difference 0.0, no contradictory row |
| Archive fundingRate vs REST fundingRate | 93/93 settlements equal for BTCUSDT and 93/93 for ETHUSDT |
| Hand-reconciled settlement (short 1 contract, `−q·M·f`) | BTCUSDT 2024-01-01T00:00Z: f = 0.00037409, M = 42313.90000000 → **+15.8292068510** (D86 bar would give 15.8277479000); BTCUSDT 2024-01-01T08:00Z: f = 0.00027213, M = 42525.11019858 → **+11.5723582383**; ETHUSDT 2024-01-01T08:00Z: f = 0.00031096, M = 2286.35660167 → **+0.7109654489** |
| Settlement mark convention | see 2.2 — the venue uses the open of the bar starting at T; the frozen D86 bar differs |
| Throughput (engineering measurement, [G p.32]) | 24 files / 261,371 bytes in 3.673 s with 8 workers = 71,152 B/s (≈17 files/s) on this host; a resume run downloads nothing |
| Two-run reproducibility | re-downloading the whole slice produced the identical `entries_sha256` (`d809c2e4…`); the manifest differs only in its `measurement` block |

Bounded concurrency: the slice is far too small to justify more than the frozen cap of 8 workers;
the full-universe run re-measures and the value goes into the manifest.

## 12. Full-universe run (2026-10-11, controller go-ahead after the slice)

Command shape (each pass runs from the worktree so the recorded adapter commit is clean; the raw
zone and the registry live in the main checkout and are gitignored):

```
uv run python -m aiquant.adapters.binance_archive --download --feed <FEED> \
  --workers 16 --workers-max 32 --progress-every 2000 \
  --raw-root /Users/arda/Documents/GitHub/AIQuant/data/raw \
  --registry /Users/arda/Documents/GitHub/AIQuant/data/registry.sqlite \
  --report-dir /Users/arda/Documents/GitHub/AIQuant/data/reports/pb1/<FEED>
```

Passes, in the ordered the controller fixed (klines first so PB2 unblocks, then mark, then
funding, then the daily archive of the incomplete month, then the BTC/ETH spot carry legs):

| Pass | Files | Bytes | Rows | Seconds | Files/s | Bytes/s | Final workers | Failures |
|---|---|---|---|---|---|---|---|---|
| `um_klines` monthly | 24,412 (24,408 new + 4 resumed) | 711,057,901 | 17,400,079 | 1112.1 | 21.9 | 639,355 | 32 | 1 |
| `um_mark_price_klines` | 25,015 (25,011 + 4) | 385,848,108 | 17,815,808 | 1003.6 | 24.9 | 384,451 | 32 | 0 |
| `um_funding_rate` | 22,961 (22,957 + 4) | 23,255,838 | 2,939,769 | 840.8 | 27.3 | 27,658 | 32 | 0 |
| `um_klines` daily (2026-10-01…10-09) | 8,216 | 9,953,851 | 197,184 | 319.7 | 25.7 | 31,137 | 32 | 0 |
| `spot_klines` (BTCUSDT, ETHUSDT) | 220 (186 ingested + 34 refused) | 9,134,978 | 135,868 | 38.0 | 6.7 | 240,244 | 8 | 34 |
| **total** | **80,824 files attempted / 80,789 ingested** | **1,139,250,676** | **38,488,708** | **3,314 s** | | | | **35** |

The `concurrency 16 → 20 → 24 → 28 → 32` steps are logged with the window index; on the kline pass
the pool reached 32 at file 800 and stayed there, with 0 retryable errors and 1 non-retryable
transport failure that succeeded on its own retry. The measured throughput is 3.4x the slice's
8-worker rate, which is the [G p.32] "cap concurrency from a measured slice" rule applied to the
real numbers.

Registry writes stayed short (one `ingest_file` per file, on the main thread only) and no
`database is locked` retry was ever logged; resumability skipped the 4 slice files that were
already verified in each pass. The consolidated deliverable is
`reports/pb1/source_by_instrument.{json,md}` (the JSON's sha256 is printed by the merge command;
the per-pass manifests and matrices stay in the gitignored `/Users/arda/Documents/GitHub/AIQuant/data/reports/pb1/`).
`exchangeInfo` was ingested as `binance-920ed47417d1094b` (`current_only`, 924 symbols,
703 perpetuals) and is cited in the report's `metadata_evidence` block.
