# WP5 design: frozen public benchmarks (French, OSAP, JKP) and the shared HTTP client

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective: N/A (no UI). Backend and Security perspectives apply.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`; plan = `docs/plan_phase0a.md` (section 1, WP5); storage API = `specs/wp1_design.md` (`SnapshotStore.ingest_file`). Traceability rows served: T10 (acquire the benchmark files, preserve metadata and sign/weight conventions), T55 (percent to decimal exactly once; long-short factor not RF-subtracted again), T56 (French revisions and FIZ to CIZ; OSAP/JKP boundary), H31 (missing codes), H34 (conversion count).

No research threshold is introduced. The only constants are engineering constants (HTTP timeouts/retries/rate interval defaults, ZIP size guard, the -100 percent arithmetic floor) and are listed in section 10.

## 1. Scope

In scope ([G p.5] step 5 "Download one fixed release of French momentum, five-factor and relevant sorted-portfolio files; OSAP definitions and selected portfolios; and the appropriate US JKP factor portfolios. Preserve downloaded metadata and sign/weight conventions"; [G p.12] "convert percentage returns to decimal exactly once", "A published long-short factor should not have the risk-free rate subtracted a second time", "Freeze the release"):

1. `adapters/http.py`: one shared httpx client (required identifying User-Agent, timeouts, bounded retry with exponential backoff, minimum-interval rate limiter, no query-string/header logging). Reused later by SEC (WP6) and SimFin (WP4) code; their rate limits are theirs to set.
2. `adapters/french.py`: acquire exactly the four French CSV ZIPs and the HTML documentation pages, parse the ZIPs in memory into typed Polars blocks, units guard, factor conventions.
3. `adapters/osap.py`, `adapters/jkp.py`: acquire what is public without credentials; `NotPubliclyAvailableError` for the rest.
4. A benchmark entry point and `make acquire-benchmarks`.
5. Offline tests with synthetic data only.

Out of scope: any use of the benchmark numbers (WP12), SimFin and SEC adapters, OSAP/JKP stock-level characteristics, the daily French files, any real French/OSAP/JKP rows in git (the license register flags quoting terms: committed fixtures are fictional).

New files beyond the four named in the ownership list (all inside `src/aiquant/adapters/`, listed so the orchestrator can review them): `errors.py` (exception types shared by the adapters), `units.py` (the percent/decimal guard used by French and OSAP), `provenance.py` (adapter commit string, UTC clock), `acquire_benchmarks.py` (CLI that wires the three adapters to `SnapshotStore`).

## 2. What was found on the live sources (investigation, 2026-10-04)

### 2.1 French Data Library (https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/)

All four ZIPs return 200 from `.../ftp/`. Each ZIP holds exactly one CSV, CRLF line endings, ASCII. Layout (verified by inspecting the files):

| File (ZIP -> CSV) | Preamble | Blocks (title -> header columns) |
|---|---|---|
| `F-F_Momentum_Factor_CSV.zip` -> `F-F_Momentum_Factor.csv` | 12 text lines (construction note, missing-code line) | untitled monthly (`,Mom`), then `Annual Factors:` + `January-December` annual (`,Mom`) |
| `F-F_Research_Data_Factors_CSV.zip` -> `F-F_Research_Data_Factors.csv` | 3 text lines (CRSP release, T-bill source, annual T-bill note) | untitled monthly (`,Mkt-RF,SMB,HML,RF`), ` Annual Factors: January-December ` annual |
| `F-F_Research_Data_5_Factors_2x3_CSV.zip` -> `F-F_Research_Data_5_Factors_2x3.csv` | 3 text lines (same as 3-factor) | untitled monthly (`,Mkt-RF,SMB,HML,RMW,CMA,RF`), annual block |
| `6_Portfolios_ME_Prior_12_2_CSV.zip` -> `6_Portfolios_ME_Prior_12_2.csv` | 8 text lines (construction note, missing-code line) | 8 titled blocks, 6 portfolio columns each: `Average Value Weighted Returns -- Monthly`, `Average Equal Weighted Returns -- Monthly`, `... -- Annual` (VW, EW), `Number of Firms in Portfolios` (monthly), `Average Firm Size` (monthly), `Equally-Weighted Average of Prior Returns` (monthly), `Value-Weighted Average of Prior Returns` (monthly) |

Every block header is a line starting with a comma; the title is the contiguous non-blank text directly above the header; a block ends at a blank line; the file ends with a blank line and `Copyright 2026 Eugene F. Fama and Kenneth R. French`. Monthly keys are `YYYYMM` (6 digits, left space padded), annual keys `YYYY`. The values are percent (for example `2.89` is 2.89 percent) for returns and prior returns; counts for number of firms; `Average Firm Size` has no unit stated in any downloaded text (left `unspecified`, never converted).

Release identifier: the first preamble line, "This file was created using the 202608 CRSP database." (the 6-portfolio file says "created by using the 202608 CRSP database."). Release id = `202608` in all four files at acquisition. The library page also states that CRSP's legacy format (FIZ) was discontinued after December 2024 and that from the January 2025 release the new Flat File Format 2.0 (CIZ) is used, that FIZ monthly returns were month-to-month holding period returns with dividends reinvested at month end whereas CIZ monthly returns are compounded daily returns with dividends reinvested on ex-dates, and that "We reconstruct the full history of returns each month when we update the portfolios (historical returns can change, for example, if CRSP revises its database)" ([G p.12], [S4]). The library page is therefore saved as a snapshot too.

Layout defect found at acquisition (upstream, present in both the CSV and the TXT file of the 202608 release): in `6_Portfolios_ME_Prior_12_2` the two **Average Equal Weighted Returns** blocks (monthly and annual) name six columns in the header but their data rows carry eight values (1180 monthly rows) or seven values (16 monthly rows, 2025-04 to 2026-08 except 2026-05; and one annual row, 2025). The meaning of the two extra fields is not stated anywhere in the downloaded metadata. The parser does not guess: it accepts ragged rows only for those two block titles, keeps every field (extra fields as `unnamed_7`, `unnamed_8`), records `layout_anomaly` and the field-count histogram on the block, gives a structurally absent trailing field a null with reason `schema_error`, and puts `LAYOUT ANOMALY` into the snapshot coverage note. Those two blocks must not be used for any comparison without review. Ragged rows in any other block raise `ParseError`. The value-weighted blocks (the ones the Mom reconciliation needs) are regular. Cross-check performed: for 2000-01, Mom = 1/2(SMALL HiPRIOR + BIG HiPRIOR) - 1/2(SMALL LoPRIOR + BIG LoPRIOR) from the value-weighted block equals the published Mom to the printed two decimals.

Missing-data codes (H31): the Mom and 6-portfolio file preambles state "Missing data are indicated by -99.99 or -999." The 3-factor and 5-factor file preambles do not repeat it; the library page (`data_library.html`) states it for the research portfolios in general ("Missing data are indicated by -99.99 or -999."). At acquisition no data row in any of the four files contains -99.99, -999, or any value at or below -90 (checked by script). So the codes are confirmed by documentation but unobserved in data. The momentum detail page also mentions "-99.0, CRSP's code for a missing price": that is CRSP's code for underlying stock-level prior returns, not a sentinel in the published files, and is not applied.

Detail pages (found by following the "Details" link next to each CSV link in `data_library.html`, not invented): momentum `Data_Library/det_mom_factor.html`, 5 factors `Data_Library/f-f_5_factors_2x3.html`, 3 factors `Data_Library/f-f_factors.html`, 6 portfolios `Data_Library/det_6_port_form_sz_pr_12_2.html`. These pages carry the factor definitions and sign conventions (Mom = average of the two high prior-return portfolios minus the average of the two low ones; Rm-Rf is the market return minus the one-month T-bill rate; SMB/HML/RMW/CMA are long-short combinations).

License: no usage terms are published on the library page or in the files other than the line "Copyright 2026 Eugene F. Fama and Kenneth R. French". Recorded as such in the register.

### 2.2 OSAP (https://www.openassetpricing.com/data/)

`openassetpricing` 0.0.2 (GPLv2, imports `wrds`) scrapes public Google Drive folder pages for file ids and downloads `https://drive.google.com/uc?id=<file id>`. No credentials are needed for the portfolio and signal-documentation files; only the "CRSP 3" characteristics (Price, Size, STreversal) call `wrds.Connection()` and need a WRDS account. The firm-level characteristics ZIP (1.6 GB, 209 signals) is public but is not needed for 0A. The adapter does not import the GPLv2 package: it uses the shared HTTP client against the same public Drive links, discovered from the data page anchors (so the page itself is the pinned source). The package pin (`openassetpricing==0.0.2`) is recorded in `schema_version` as the cross-check implementation; the data release is "version 2.0.0, October 2025" as stated by the page and [G p.38]. The folder listing and the data page link two different `SignalDoc.csv` copies (181581 and 181712 bytes); the adapter uses the data-page links only.

Files acquired: the data page HTML, `SignalDoc.csv` (definitions: sign, weighting, quantile, filter, rebalance month per signal), `PredictorLSretWide.csv` (monthly long-short returns of the 212 predictors following the original papers), `PredictorPortsFull.csv` (all predictor portfolio sorts, 77 MB). Returns appear to be percent (OSAP's own convention; the page text does not state units, flagged "inferred from magnitude, to be confirmed" in the metadata). `NA` tokens mean no value (null, reason `unknown`). Selected signals recorded for later comparison (names checked against the downloaded files, nothing guessed): momentum `Mom12m`, `Mom6m`; low risk `IdioVol3F`, `RealizedVol`, `BetaFP`, `Beta`; value `BM`, `BMdec`; profitability `OperProf`, `GP`; investment `AssetGrowth`, `Investment`. Code license GPLv2 (OpenSourceAP/CrossSection `LICENSE`); the data page states no data license and asks users to cite the paper.

### 2.3 JKP (https://jkpfactors.com/data)

The data page is a JavaScript form over a public S3 bucket, no login: `https://jkpfactors-data.s3.amazonaws.com/public/%5B<region>%5D_%5B<theme or factor>%5D_%5B<frequency>%5D_%5B<weighting>%5D.zip`, with the available combinations in `public/availability.json`. The footer says "Analysis code is available under the MIT License. Data is licensed under CC BY-NC 4.0." The page says returns are "excess returns in USD" for 153 characteristics in 13 themes. Stock-level data is only via WRDS (subscription): `NotPubliclyAvailableError`. The bkelly-lab/jkp-data README confirms: building the dataset needs WRDS credentials; pre-computed factor portfolios are on jkpfactors.com.

Region key for the US: `usa`. Names found in `availability.json` for `usa` (exact strings, verified): themes `momentum`, `low_risk`, `value`, `profitability`, `investment`; factors `ret_12_1` (momentum), `betabab_1260d`, `ivol_capm_252d`, `rvol_21d` (downloaded; other risk-related names that exist for `usa` and were not downloaded: `beta_60m`, `beta_dimson_21d`, `betadown_252d`, `ivol_capm_21d`, `ivol_ff3_21d`, `ivol_hxz4_21d`, `ni_ivol`, `rmax5_rvol_21d`; membership of each in the `low_risk` theme is not checked here, the theme file is acquired separately), `be_me` (value), `ope_be` (profitability), `at_gr1` (investment). Acquired at the page defaults: monthly, `vw_cap` (Capped Value Weighted). Theme files hold one row per month with the theme return and `n_factors`; factor files carry `direction`, `n_stocks`, `n_stocks_min`. Returns are decimals (for example -0.0096), inferred from magnitude (page text says only "excess returns in USD"): flagged "to be confirmed".

Also saved as metadata snapshots: the data page, `availability.json`, `Documentation.pdf` (S3 `documents/`), `factor_details.xlsx` (from `raw.githubusercontent.com/bkelly-lab/jkp-data/main/src/jkp/data/resources/`; the `github.com/.../raw/...` URL linked by the page is blocked by this environment's egress policy and is not circumvented; the file is the same repository path).

## 3. Module map

| Module | Contents |
|---|---|
| `adapters/errors.py` | `AdapterError`, `ParseError` (schema_error), `DiscoveryError`, `NotPubliclyAvailableError`, `UnitsError`, `ConventionError`. |
| `adapters/http.py` | `HttpClientConfig`, `RateLimiter`, `HttpClient`, `HttpResponse`, `HttpError`, `HttpStatusError`, `RetryExhaustedError`, `safe_url`, `backoff_delays`. |
| `adapters/units.py` | `ValueUnit`, `UnitFrame`, `mark_decimal`, `percent_to_decimal`. |
| `adapters/provenance.py` | `adapter_commit(repo_root)`, `utc_now`. |
| `adapters/french.py` | specs, discovery, `parse_french_csv`, `parse_french_zip`, factor conventions, `acquire_french`. |
| `adapters/osap.py` | discovery, parsers, `acquire_osap`, `fetch_osap_crsp_characteristics` (raises). |
| `adapters/jkp.py` | availability check, parser, `acquire_jkp`, `fetch_jkp_stock_characteristics` (raises). |
| `adapters/acquire_benchmarks.py` | `main()`: builds registry + store, runs the adapters, prints the evidence table. |

Dependency direction: french/osap/jkp -> http, errors, units, provenance, `aiquant.storage.snapshot`, `aiquant.storage.reasons`; none imports the others except osap/jkp -> units. Storage, registry and engine code is untouched.

## 4. Data contracts

### 4.1 HTTP client ([G p.5] "Use an identifying User-Agent, rate-limited requests and retry/backoff")

`HttpClientConfig(user_agent, timeout_s, max_attempts, backoff_base_s, backoff_factor, backoff_max_s, min_interval_s)`:

- `user_agent` is a required positional field with no default; it must be a non-empty `str` without control characters (blocks header injection) and not blank after stripping. Callers pass the identifying string (SEC: from `SEC_USER_AGENT`; the 0A benchmark CLI: required `--user-agent` or env `AIQUANT_USER_AGENT`, never defaulted).
- `max_attempts >= 1` total attempts (1 = no retry). Retry only on: `httpx.TransportError` (connect/read timeouts, connection errors, protocol errors), HTTP 429, and HTTP 5xx. Other 4xx raises `HttpStatusError` at once. After the last attempt: `RetryExhaustedError`. There is no infinite retry path.
- Delay before retry k (k = 1, 2, ...): `min(backoff_max_s, backoff_base_s * backoff_factor ** (k - 1))`, no jitter (jitter would be randomness without a seed; determinism is the project law). A `Retry-After` header with integer seconds on 429/503 raises the delay to that value, still capped at `backoff_max_s`.
- `RateLimiter(min_interval_s)`: before each request attempt, sleeps so that at least `min_interval_s` has elapsed since the previous attempt started. Clock and sleep are injected (`monotonic`, `sleep`), defaults `time.monotonic`, `time.sleep`, so tests are exact and instant.
- Transport injectable (`httpx.MockTransport` in tests). `follow_redirects=True`, `max_redirects=5`.
- Secret hygiene: httpx itself logs `HTTP Request: GET <full url with query>` at INFO (found by the no-secret-logging test), and httpcore logs response headers at DEBUG. `HttpClient` therefore pins the `httpx` and `httpcore` loggers to WARNING (their own level, not inherited) when a client is constructed; this is process-global logger state and is deliberate. The logger `aiquant.adapters.http` receives only `safe_url(url)` (scheme, host, path; no query, fragment or user-info) and numeric facts (status, attempt, delay). Request headers are never logged. Exceptions raised by the client contain `safe_url` and the exception class name only and are raised `from None` so a query string cannot reach a traceback through exception chaining.
- The client sends one header, `User-Agent` (plus httpx's own `Accept`, `Accept-Encoding`, `Connection`); there is no way to pass arbitrary headers in this WP, so no credential header can be attached by accident. WP4/WP6 may extend this under their own review.

`HttpResponse(url, status_code, content, content_type, content_disposition, last_modified, etag)`: an allow-list of response headers (never `Set-Cookie` or `Authorization`).

### 4.2 Units guard ([G p.12], H34)

`UnitFrame(frame, unit, value_columns)` (frozen). `ValueUnit`: `percent`, `decimal`, `count`, `unspecified`. `percent_to_decimal(uf)` divides each value by 100.0 exactly once (plain IEEE true division, value by value in Python: a Polars expression is not used because the engine may rewrite division by a constant as multiplication by the reciprocal, which differs from `x / 100.0` in the last bit; found by the property test) and returns a `UnitFrame` with unit `decimal`; if `uf.unit` is not `percent` it raises `UnitsError` (so converting twice, or converting a count, raises). `mark_decimal(frame, value_columns)` wraps a frame that is already decimal (JKP) so a later `percent_to_decimal` raises. The parsers return French return blocks as `decimal` `UnitFrame`s (the one conversion happens inside the parser).

### 4.3 French parse result

`parse_french_zip(zip_bytes, spec, fallback_missing_codes=None) -> ParsedFrenchFile`:

- `ParsedFrenchFile`: `zip_name`, `csv_name`, `release_id` (str, e.g. `"202608"`), `release_line` (the full text line), `copyright_line`, `preamble` (all text above the first block title, blank lines removed), `missing_codes` (tuple of floats actually applied), `missing_codes_source` (`"file_preamble"` or `"data_library_note"` or `"none"`), `blocks` (tuple of `FrenchBlock`), `row_count` (sum of data rows of all blocks).
- `FrenchBlock`: `index`, `title` (verbatim, stripped; `""` for an untitled block), `frequency` (`monthly`/`annual`), `unit_kind` (`return_percent`, `count`, `unspecified`), `columns` (names as in the header, stripped), `values: UnitFrame`, `missing: pl.DataFrame` (columns `key` str, `column` str, `raw_value` Float64, `reason` str = `unknown`), `header_line`, `first_key`, `last_key`, `row_count`, `gap_count` (monthly: months absent between first and last; reported, never filled).
- Frame schema: monthly `month: Date` (first of month) plus one Float64 column per header column (Int64 for `count`); annual `year: Int32` plus the same value columns. A missing-coded cell is null in the value column and has one row in `missing`; it is never 0.

Block classification by title is an explicit table; an unknown title raises `ParseError` (a new French layout must not be silently scaled by a guessed unit). Titles known: untitled and `Annual Factors:...` (return_percent); `Average Value Weighted Returns -- Monthly|Annual`, `Average Equal Weighted Returns -- Monthly|Annual` (return_percent); `Number of Firms in Portfolios` (count); `Average Firm Size` (unspecified); `Equally-Weighted Average of Prior Returns`, `Value-Weighted Average of Prior Returns` (return_percent, being percent returns of the prior period).

### 4.4 Snapshot contract per file (`SnapshotStore.ingest_file`, `specs/wp1_design.md` 3.1)

`source` = `french` / `osap` / `jkp`; `url` = the exact download URL (no secrets: all URLs are public; OSAP's Drive id is a public file id); `fetched_at_utc` = time of the response; `schema_version` = `french-csv-blocks-v1` (ZIPs), `html-page-v1` (documentation), `osap-<release>-pkg-openassetpricing-0.0.2` etc.; `license_note` from the register text (section 8); `adapter_commit` = `git rev-parse HEAD` plus `-dirty` when `git status --porcelain` is non-empty (a git failure raises, it is not replaced by a placeholder); `coverage_note` as below; `row_count` always passed explicitly (documentation pages: `None`, the reason lands in the event payload as WP1 records it).

Coverage notes (measured after parse): French ZIP: `measured after parse: 1927-01..2026-08 monthly; annual 1927..2025; release 202608 CRSP database; 2 blocks; 1196+99 data rows` (monthly range taken over all monthly blocks); HTML pages: `not applicable: documentation page`; OSAP LS wide: `measured after parse: 1957-..`-style first..last month plus the number of signals; JKP: first..last month of the file.

## 5. Behaviour

French acquisition (`acquire_french(store, client, ...)`): (1) GET `data_library.html`, ingest, extract the missing-code sentence and the FIZ/CIZ sentence into the returned metadata; (2) discover the four Details links from the page (`DiscoveryError` if a link cannot be found next to the CSV link); (3) for each ZIP: GET, parse in memory, ingest the ZIP bytes unchanged under its original filename; (4) for each Details page: GET, ingest. If a parse fails the raw bytes are still ingested (failed results are kept, [G p.12]) with coverage note `PARSE FAILED: <reason>; coverage not measured`, then `ParseError` propagates. A repeated acquisition of identical bytes returns the same snapshot (WP1 idempotence); a changed release is a new snapshot (WP1 4.1).

`parse_french_csv` is a line state machine: collect the non-blank lines above each header (contiguous run = title); data rows are `^\s*\d{4}(\d{2})?\s*,`; a blank line ends a block; the key width must be constant within a block; keys must be strictly increasing; the field count must equal the header's; every value must parse as a float (else `ParseError`); month must be 1..12. Text after the last block must be only the copyright line; any other text raises (unexpected layout). The ZIP is opened with `zipfile.ZipFile(io.BytesIO(...))` and only `read()` is called (never `extract`/`extractall`): the member name is checked (exactly one member, equal to the expected CSV name, no path separators or `..`), and the declared and actual uncompressed size are capped (section 10).

Factor conventions: `FACTOR_CONVENTIONS` maps `Mkt-RF` to `excess_return_over_rf`, `SMB`, `HML`, `RMW`, `CMA`, `Mom` to `long_short_zero_cost`, `RF` to `risk_free_rate`, each with a one-line source reference to the detail page. `excess_return_over_rf(name, ret_decimal, rf_decimal)` raises `ConventionError` for any column the table marks as already excess or long-short ([G p.12]); it is allowed for the long-only 6-portfolio columns.

OSAP/JKP: described in section 2; the shared flow is discover from the page, GET, parse for coverage (first/last month, row count), ingest unchanged. Any HTML body where data was expected (Google Drive interstitial/login/quota page) raises `NotPubliclyAvailableError`. `fetch_osap_crsp_characteristics` and `fetch_jkp_stock_characteristics` raise `NotPubliclyAvailableError` explaining the WRDS requirement.

## 6. Invariants

I1. The adapter never writes a downloaded file anywhere except via `SnapshotStore.ingest_file`; ZIP members are never extracted to disk.
I2. A percentage value is divided by 100 at most once: a `UnitFrame` marked decimal cannot be converted again.
I3. A value coded as missing is null, never 0, and has a `missing` row with a reason code from `MissingReason`.
I4. Sentinels are applied only when confirmed in the file preamble or the library note; any value equal to -99.99 or -999 when unconfirmed, or at or below -100 percent in a return block, or negative in a count block, raises.
I5. `Mkt-RF`, `SMB`, `HML`, `RMW`, `CMA`, `Mom` can never be RF-adjusted through this module.
I6. Block title, preamble, copyright line and release id are preserved verbatim in the parsed result; the raw ZIP is the evidence.
I7. No query string, header, or credential reaches a log line or an exception message.
I8. HTTP retries are bounded by `max_attempts`; the delay schedule is a pure function.

## 7. Failure modes

| Situation | Behaviour |
|---|---|
| User-Agent missing/blank/with control characters | `TypeError`/`ValueError` at config construction |
| 4xx other than 429 | `HttpStatusError` immediately |
| 429/5xx/transport error | retried per schedule; after the last attempt `RetryExhaustedError` |
| ZIP with several members, wrong member name, path-like name, oversize | `ParseError` |
| unknown block title, unknown unit, non-numeric cell, misordered/duplicate key, ragged row, unexpected trailing text, no release line | `ParseError` |
| sentinel value with unconfirmed code, return below -100 percent | `ParseError` |
| second percent-to-decimal conversion | `UnitsError` |
| RF subtraction on a long-short or excess column | `ConventionError` |
| Details link not found in the library page | `DiscoveryError` |
| requested JKP name absent from `availability.json`; Drive/S3 returns HTML | `NotPubliclyAvailableError` |
| WRDS-only data requested | `NotPubliclyAvailableError` |
| git command failure when computing adapter commit | `AdapterError` (no placeholder commit) |

## 8. License-note strings (copied into `license_note`; also written to the register)

French: "Copyright Eugene F. Fama and Kenneth R. French (as printed in the file/page). No usage terms published on the data library page or in the files at 2026-10-04; redistribution/quotation terms unverified; raw data not committed ([G p.4], register)." OSAP: "Open Source Asset Pricing (Chen and Zimmermann), data release 2.0.0 (October 2025) per the data page and [G p.38]; the page states no data license and asks for citation of the paper; code repository is GPLv2; redistribution terms unverified; raw data not committed." JKP: "Jensen, Kelly and Pedersen Global Factor Data; data licensed CC BY-NC 4.0, code MIT (as stated on jkpfactors.com/data footer at 2026-10-04); non-commercial: no redistribution or commercial use assumed; raw data not committed ([G p.38])."

## 9. Acceptance tests (plan WP5 "Tests" and the task list) and how each is satisfied

| Requirement | Satisfied by | Test (all offline, `tests/unit/adapters/`) |
|---|---|---|
| Section boundaries (monthly vs annual blocks, multi-block 6-portfolio file, block titles kept) | `parse_french_csv` state machine | `test_french_parser.py::test_blocks_*`, synthetic 3-factor-like and 6-portfolio-like fixtures |
| Month parsing (first of month date; month 13 rejected) | `_parse_key` | `test_month_*` |
| Missing-code handling (null + reason `unknown`, never 0; unconfirmed codes raise) | codes from preamble/fallback | `test_missing_*` |
| Decimal conversion exactly once (property test, derandomized seed) | `percent_to_decimal`, parser | `test_units.py` (hypothesis `derandomize=True`): single division equals `x/100.0`; second call raises; parsed values are decimal and a further conversion raises |
| Release-id capture | `parse_release_line` | `test_release_id_*` for both phrasings; absent line raises |
| ZIP not extracted | in-memory `ZipFile(BytesIO)` only | `test_zip_not_extracted_to_disk` (cwd and tmp tree unchanged; bad member names rejected; source scan asserts no `extract` call) |
| Snapshot hash frozen | deterministic `ZIP_STORED` synthetic ZIPs | `test_synthetic_zip_hash_frozen`; `test_ingest_idempotent_new_snapshot_on_change` against a `tmp_path` registry |
| Retry/backoff timing with fake transport | `HttpClient`, `backoff_delays` | `test_http.py::test_backoff_schedule`, `test_retries_on_429_and_5xx`, `test_no_retry_on_404`, `test_retry_exhausted`, `test_retry_after_capped` (fake sleep records exact delays) |
| Rate limiter | `RateLimiter` | `test_rate_limiter_*` with injected monotonic/sleep |
| User-Agent required | config validation | `test_user_agent_required` (no default; blank/CRLF rejected; header actually sent) |
| No secret logging | `safe_url`, logging policy | `test_no_query_or_headers_in_logs` (caplog at DEBUG; secret query and header absent; exception messages too) |
| Long-short never RF-subtracted | `excess_return_over_rf` | `test_conventions.py` |
| OSAP/JKP discovery and refusal paths | `osap.py`, `jkp.py` | `test_osap.py`, `test_jkp.py` with `MockTransport` and synthetic payloads; `NotPubliclyAvailableError` tests |
| Live acquisition evidence | `make acquire-benchmarks` run once | reported in the hand-off, not a test (network) |

The plan's "parser round-trip on known rows hand-copied from the file" belongs to the fixture-author (`tests/fixtures/hand/`, owned elsewhere); the parser API above (`parse_french_zip` returning keyed frames) is what that test will call. My synthetic fixtures contain fictional numbers only.

## 10. Engineering constants and decisions not specified in [G] (for the decision log)

1. HTTP defaults (callers may override; SEC/SimFin must set their own, their limits are read from their guidance, not assumed): `timeout_s=60.0`, `max_attempts=5`, `backoff_base_s=1.0`, `backoff_factor=2.0`, `backoff_max_s=30.0`, `min_interval_s=1.0`. Not research thresholds; engineering politeness defaults.
2. No retry jitter (determinism). `Retry-After` honored only as integer seconds and capped.
3. ZIP guard `MAX_UNCOMPRESSED_BYTES = 64 MiB` (real files are at most 0.5 MB); engineering guard against a decompression bomb.
4. `-100` percent floor for return blocks is arithmetic (a simple return cannot be below -100 percent), not a calibrated number.
5. French `Average Firm Size` is `unspecified` because no downloaded text states its unit.
6. Missing-code application for the 3-factor and 5-factor files rests on the library page note, not their own preambles; recorded in `missing_codes_source`. No coded value was observed in any file at acquisition, so there is no effect on current data.
7. The French library page, 3-factor detail page and 6-portfolio detail page are saved in addition to the two pages the task named (momentum, 5 factors), because they document the missing-data convention, the FIZ/CIZ change, RF and the 6-portfolio construction.
8. `row_count` for a French ZIP is the total number of data rows over all blocks (monthly and annual); the per-block counts are in the parsed result and the acquisition report.
9. OSAP: not importing the GPLv2 `openassetpricing` package; the data-page links are the source. The folder-listing `SignalDoc.csv` differs from the data-page one and is not used.
10. JKP: only `vw_cap` monthly is fetched (the page default); `vw` and `ew` variants exist and are a later decision. The factor and theme lists above are those named in the task, with the exact names found in `availability.json`.
11. `acquire` Makefile: a new `acquire-benchmarks` target is added; the `acquire` stub (SimFin) is left as a stub that now points at it.
12. The benchmark CLI User-Agent is supplied by the operator (`--user-agent` / `AIQUANT_USER_AGENT`). The live run in this session used a project identifier without a personal email address.
