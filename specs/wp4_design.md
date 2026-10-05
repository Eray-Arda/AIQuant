# WP4 design: SimFin acquisition (FREE tier) and first audit

Status: builder deliverable, written before code (fullstack-guardian step 3), then amended with the findings of the live run (section 12). Frontend perspective: N/A (no UI). Backend and Security perspectives apply; the security checklist is section 9.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (pages 4 to 9 and 11 read for this work package). Plan = `docs/plan_phase0a.md` (section 1, WP4, section 6). Register = `docs/data_license_register.md` (SimFin row). Decisions used: D1 (FREE FIRST), D9 (filing-date availability = close of the first NYSE session strictly after the local filing day), D14 (explicit `row_count` for CSV/multi-block files), D15 (secret-bearing URLs are rejected by storage), D16 (adapter commit format), D23 to D27 (HTTP hardening, provenance scoping). Storage API: `specs/wp1_design.md` (`SnapshotStore.ingest_file`). Shared HTTP layer: `specs/wp5_design.md` section 4.1. Statement-version model: `specs/wp7_conventions.md` (`aiquant.pit`).

No research threshold is introduced. Every number in code is an engineering constant (listed in section 10) or a description of the export measured in the live run. Where [G] is silent the document says "not specified in [G]" and the choice is listed in section 11.

## 0. What the export looks like (investigation, 2026-10-04, before any code)

Everything below was measured on the real FREE-tier export. None of it was assumed. Raw values are NOT reproduced here (licence); only structure, counts and dates.

### 0.1 How the `simfin` 1.0.2 package talks to the server (read from `.venv/.../simfin/download.py`, `load.py`, `paths.py`)

| Item | Value |
|---|---|
| Bulk endpoint | `https://prod.simfin.com/api/bulk-download/s3?dataset=<name>[&variant=<name>][&market=<name>]` (query order dataset, variant, market) |
| Authentication | HTTP header `Authorization: api-key <key>`. The package never puts the key in a URL. |
| Response | `302` with an empty body; `Location` is a pre-signed S3 URL on `simfin-bulk-prod.s3-eu-west-1.amazonaws.com`, whose path starts with the account tier (`free/us-income-annual.zip`). The pre-signed query string is a credential-like value: it is never stored or logged (`safe_url` drops it). The key is NOT sent to the S3 host. |
| Archive | One ZIP per dataset, exactly one CSV member (for example `us-income-annual.zip` holds `us-income-annual.csv`), deflate, no extraction by the adapter. |
| CSV layout | UTF-8 without BOM, delimiter `;`, CRLF line endings, empty field = no value, ISO `YYYY-MM-DD` dates, `.` decimal point. The companies file has quoted multi-line text (Business Summary): the 6,593 data records span 6,597 physical lines, so physical-line counting is wrong and the adapter counts records with a quote-aware CSV reader. |
| Listing endpoint of the package | `https://simfin.com/api/bulk_info/datasets.php` answers `301` to `www.simfin.com` and there `404` (the package's dataset listing is dead). Dataset and variant names therefore come from `simfin.load` (`income`, `balance`, `income-banks`, `balance-banks`, `income-insurance`, `balance-insurance`, `companies`, `industries`, `shareprices`; variants `annual`, `quarterly`, `ttm`, `daily`, `latest`; market `us`) and from probing, not from a server list. |

### 0.2 Tables acquired (all verified to return 302 to `free/...`, then 200)

`companies` (`us`), `industries`, `shareprices` variant `daily` (`us`), `income` / `balance` variant `annual` (`us`), plus the financial-sector statements `income-banks`, `balance-banks`, `income-insurance`, `balance-insurance` variant `annual` (`us`). The four financial-sector tables are annual statements of the same kind: the general `income` and `balance` tables exclude banks and insurers (`simfin.load.load_income` docstring), so without them [G p.5] step 3 ("financial-sector statements") cannot be tested and [G p.9] ("Financial firms may remain in price-only diagnostics") cannot be audited. No quarterly, TTM, derived or other-market table is acquired ([G p.5] "Add quarterly data only after annual-factor validation works").

### 0.3 Facts that shape the design (each is re-measured by the audit and reported as an aggregate)

1. **Window.** Prices 2020-11-05 to 2025-10-09, about 5 years and about 12 months old at the acquisition date (2026-10-04). Statements: `Report Date` 2020-11-30 to 2025-09-30, `Publish Date` up to 2026-04-28, `Restated Date` up to 2026-09-29. [G p.4]: "FREE ... five years of history".
2. **Prices are rounded to cents and carry no corporate-action columns.** Columns: `Ticker;SimFinId;Date;Open;High;Low;Close;Adj. Close;Volume;Dividend;Shares Outstanding`. No split event or factor column. `Close`, `Open`, `High`, `Low` and `Volume` are split-adjusted to the download date (names.py; confirmed on externally reported split dates: no price discontinuity). `Adj. Close` is additionally dividend-adjusted and is anchored to the DOWNLOAD date, not to the last row of the file: its ratio to `Close` is not 1 on the last row (dividends after the file end are applied but are not in the file). `Dividend` is split-adjusted and rounded to cents after adjustment, so small adjusted dividends become `0.0` (zero here is a rounding artefact, not "no dividend").
3. **Zero is used for "no quote".** Rows with `Open=High=Low=Close=0` exist (about 0.9 percent of the price rows). They are missing observations, never prices ([G p.7] "Do not encode missing values as zero").
4. **Ticker is a current label, SimFinId is not an issuer id.** One ticker per SimFinId, and a renamed company appears under two SimFinIds with the same CIK and byte-identical overlapping price history. Different share classes also appear as separate SimFinIds with the same CIK and different prices. Several share classes of one issuer can be absent (the export has GOOG but neither GOOGL nor BRK-B).
5. **Statements hold one row per company and fiscal year: the latest vendor values.** There is no version history, no accession and no form. `Restated Date != Publish Date` on about 91 percent of the rows; the lag is about one year on balance sheets and about two years on income statements, i.e. the date of the latest annual filing that carries the period as a comparative, not an isolated restatement event. Statement share counts are on the latest split basis (a company's pre-split share count appears multiplied by the later split ratio), which directly shows the values are not the original filing's.
6. **Annual tables use inconsistent fiscal-period labels**: income tables say `FY`, balance tables say `Q4` for what are annual rows.
7. **Statement values are integers in full currency units** (no decimals, at most 14 digits), expenses are negative, currency is `USD` on every row of every table. There is no unit or scale column.
8. **Fiscal data anomalies**: rows with `Publish Date` before `Report Date` and rows with `Restated Date` before `Publish Date` exist.
9. **Entitlements.** The probe of candidate premium variant names returned HTTP 500 with the message "Premium dataset selected, please upgrade to at least a BASIC subscription" (names `annual-full`, `annual-asreported`, `quarterly-full`, `ttm-full`, datasets `derived`, `derived-shareprices`); an unknown name returns HTTP 500 "Dataset not found". Whether any of these names is the vendor's "as-reported" dataset is not documented in the package; the response only proves they are premium. Consistent with [G p.4] ("BASIC ... premium as-reported downloads"): original vintages are not obtainable on FREE.

## 1. Scope

In scope ([G p.5] runbook steps 1 to 4 and "first acquisition audit"; plan WP4):

1. `adapters/http.py` (WP5 file, additive change only): optional request `headers` that are sent only to the host of the requested URL (never to a redirect target on another host), and `HttpClient.probe` (one request, no redirect following, no retry, 512-byte excerpt) for the entitlement screen.
2. `adapters/simfin.py`: dataset specs, API-key handling, entitlement probe, archive parse/measure, `acquire_simfin`, CLI (`python -m aiquant.adapters.simfin`, Makefile `acquire-simfin`).
3. `adapters/simfin_normalize.py` (new sibling file, same ownership area): lossless typed loading of each table, bar quality flags, statements to the WP7 `statement_version` shape, vintage and clocks, rejects.
4. `equity/identifiers.py`: time-bounded `identifier_map`, alias and share-class classification, exclusion reason codes.
5. `equity/corporate_actions.py`: split-evidence assessment, `Adj. Close` reconstruction, split-probe continuity.
6. `audit/invariants.py`, `audit/coverage.py`, `audit/survivorship.py`, `audit/acquisition_audit.py`: domain invariants [G p.7], per-table coverage rows [G p.5], survivor/disappear report, the four explicit audit items, audit-company selection, report writer, CLI (Makefile `audit`).
7. Offline tests, synthetic fixtures under `tests/fixtures/synthetic/wp4/`.

Out of scope: any use of the data for factors (WP8 to WP11), SEC verification (WP6; this WP lists what WP6 should verify), quarterly data, other markets, paid tiers, French/OSAP/JKP (WP5), the `docs/` register and decision-log edits (proposals are in section 11 and in the hand-off).

## 2. Module map and dependency direction

| Module | Contents |
|---|---|
| `adapters/http.py` | + `get(..., headers=)`, `ProbeResult`, `HttpClient.probe`. |
| `adapters/simfin.py` | `ApiKey`, `redact`, `SimfinTable`, `SIMFIN_TABLES`, `table_url`, `ENTITLEMENT_PROBES`, `ProbeOutcome`, `probe_entitlement`, `ArchiveMeasure`, `measure_archive`, `SimfinAcquisition`, `acquire_simfin`, `write_manifest_and_entitlement`, `main`. |
| `adapters/simfin_normalize.py` | `SCHEMAS`, `read_table`, `normalize_bars`, `statements_to_long`, `classify_vintage`, `to_statement_versions`, `check_units`, `extract_member`. |
| `equity/identifiers.py` | `ExclusionReason`, `build_identifier_map`, alias and class evidence. |
| `equity/corporate_actions.py` | `SplitEvidence`, `assess_split_unadjustment`, `reconstruct_adj_close`, `compare_adj_close`, `split_probe_continuity`, `usable_quotes`. |
| `audit/invariants.py` | `InvariantResult`, OHLC, volume, unique key, monotonic interval, non-overlap, availability-order checks. |
| `audit/coverage.py` | `TableCoverage` rows and missingness by year. |
| `audit/survivorship.py` | survivors versus disappeared names, unresolved terminal observation. |
| `audit/selection.py` | `select_audit_companies`, `Selection`, `SelectedCompany`, `CATEGORY_QUOTAS` (new file, split out of the pipeline so the rules are testable on handcrafted features). |
| `audit/acquisition_audit.py` | pipeline, four audit items, release publication, reports, CLI. |

Derived-table column contracts are code constants (`STATEMENT_VERSION_COLUMNS`, `STATEMENT_MISSING_COLUMNS`, `IDENTIFIER_MAP_COLUMNS`) used by the release schema check.

Direction: `audit.*` and `equity.*` import `adapters.simfin_normalize` and `storage`; `adapters.simfin*` import `adapters.http`, `adapters.errors`, `adapters.provenance`, `storage.snapshot`, `pit` (clock derivation and model). Nothing imports `audit`. `pit` and `storage` are not modified.

## 3. Data contracts

### 3.1 Raw snapshot per archive (`SnapshotStore.ingest_file`, `specs/wp1_design.md` 3.1)

`source` = `simfin`; `path_or_bytes` = the downloaded ZIP bytes unchanged; `original_filename` = the vendor name (`us-income-annual.zip`); `url` = `https://prod.simfin.com/api/bulk-download/s3?dataset=...&variant=...&market=...` (no key, no signature; passes `validate_source_url`); `fetched_at_utc` = the response time; `schema_version` = `simfin-bulk-csv-semicolon-v1`; `license_note` = the register text for SimFin (FREE tier, deletion at the end of subscription validity, no redistribution, to be verified); `adapter_commit` = `adapter_commit(repo_root)` (scoped dirtiness, D27; `--allow-dirty` records `<sha>-dirty`); `row_count` = the number of CSV data records counted after parse (explicit, D14); `coverage_note` = measured after parse: first and last date of each date column, distinct SimFinId count, column count, header check, plus `transfer_note()` (final URL without query, ETag, Last-Modified). A parse failure still ingests the raw bytes with `PARSE FAILED: <reason>; coverage not measured` and then raises `ParseError` (failed results are kept, [G p.12]).

### 3.2 Table schemas (`SCHEMAS`, schema contract per table)

Exact header (names and order) per table, measured on 2026-10-04. A header that differs in any way raises `ParseError` at normalization (a new vendor column is reviewed, never silently dropped: [G p.5] "Normalize without losing source columns"). Key columns and types:

| Table | Key | Date columns | Notes |
|---|---|---|---|
| companies | `SimFinId` (unique) | none | `Ticker` (null for 39 records), `CIK`, `ISIN`, `IndustryId`, `Market`, `Main Currency`; `Business Summary` multi-line |
| industries | `IndustryId` | none | `Industry`, `Sector` |
| shareprices daily | `(SimFinId, Date)` | `Date` | `Open;High;Low;Close;Adj. Close` Float64 (2 decimals), `Volume` Int64, `Dividend` Float64, `Shares Outstanding` Int64 |
| 6 statement tables | `(SimFinId, Report Date)` also `(SimFinId, Fiscal Year)` | `Report Date`, `Publish Date`, `Restated Date` | `Currency`, `Fiscal Year`, `Fiscal Period` (`FY` income, `Q4` balance, anything else is a schema error: it would be a quarterly row), `Shares (Basic)`, `Shares (Diluted)` weighted averages, then the statement lines, all Int64 |

### 3.3 Normalized tables (Parquet, WP1 releases)

All source columns are kept with their vendor names (a lossless typed copy of the CSV) next to derived columns. Derived columns never overwrite a source column.

* `simfin_company`, `simfin_industry`: source columns plus `security_id`.
* `simfin_equity_bar` [G p.7 `equity_bar`: "Raw OHLC, split/total-return fields as supplied, volume, shares provenance, quality flags"]: source columns verbatim plus `security_id` (`simfin:<SimFinId>`), `quote_status` (`ok`, `missing`), `missing_reason` (null when `ok`), `missing_detail`, `flag_zero_volume`, `flag_partial_zero_price`, `flag_adj_close_zero_with_close`, `flag_dividend_rounded_to_zero`, `price_basis` (constant `split_adjusted_not_raw_as_of_download`), `adj_close_basis` (constant `split_and_dividend_adjusted_anchored_at_download_date`), `shares_basis` (constant `vendor_daily_shares_outstanding_unverified_asof_date_absent`). Consumers read prices through `usable_quotes` (prices null where `quote_status = missing`). Missing quote rules: all four of Open/High/Low/Close equal 0 means missing; reason `no_trade` when `Volume = 0`, `unknown` (detail `zero_ohlc_with_positive_volume`) otherwise. `no_trade` rests only on the zero encoding plus zero volume, which is the vendor's own convention as far as the export shows; it is recorded as such in `missing_detail` (`zero_ohlc_zero_volume`).
* `simfin_statement_version`: the WP7 shape in long form, one row per non-null statement cell: `row_id`, `entity` (`simfin:<SimFinId>`, the company, not a share class), `concept` (`simfin:<family>:<source column>`, family one of `income`, `balance`, `income-banks`, `balance-banks`, `income-insurance`, `balance-insurance`, so statements with different meaning are never conflated), `period` (`FY:<period_end>`, P1), `version` (always 1: the export carries one vintage and none is invented), `value` (exact decimal string / Decimal), `units` (`USD`; share counts `shares`), `value_basis` (`weighted_average` for `Shares (Basic|Diluted)`, else `reported_statement_line`), `form` (null) with `form_missing_reason` `unknown`, `accession` (null) with `accession_missing_reason` `unknown` (P10), `fiscal_period_type` (`FY`), `period_start`, `period_end`, `period_start_basis` (`nominal_12_months_not_from_vendor`: the day after the same calendar date one year before `period_end`; the vendor gives no start; the join uses `period_end` only), `vintage_status`, `vendor_vintage_evidence`, `event_time`, `published_at`, `published_at_precision` (`date`), `available_at`, `ingested_at` (the snapshot `fetched_at`), plus the vendor columns `simfin_id`, `ticker`, `currency`, `fiscal_year`, `fiscal_period_vendor`, `report_date`, `publish_date`, `restated_date`, `source_column`, `source_snapshot_id`, `restated_available_at`.
* `simfin_statement_missing`: one row per blank cell (`reason` `unknown`, `detail` `vendor_blank`: the export does not say whether a line is not applicable or not reported) and one row per rejected statement row (reason `schema_error`, detail from section 4.3). Missing is never a zero value.
* `simfin_identifier_map` (section 3.5).

### 3.4 `statement_version` mapping rules ([G p.5, p.6, p.7]; WP7 W01, P1 to P4, P10)

1. **Units.** Rows are accepted only if `Currency` is `USD` on every row of the table; any other value or more than one value raises `UnitsError` ("Reject mixed units such as USD versus thousands of USD until an explicit conversion is applied", [G p.5]). No conversion exists, so none is applied. The export has no scale column; the only scale evidence is the currency column plus the balance-sheet identity statistics reported by the audit (they are evidence, not a gate).
2. **Clocks.** `event_time` = `event_time_from_period_end(Report Date)`; `published_at` and `available_at` = `derive_clocks_from_filing_date(Publish Date)` (D9, precision `date`). SimFin's `Publish Date` is the date of the 10-K filing and not of an earlier 8-K ([S2] via `names.py`), so `available_at` can be later than first public disclosure (conservative). `ingested_at` is provenance only.
3. **Vintage.** `Restated Date != Publish Date` gives `restated_unknown_vintage` (value of a later vendor vintage than `Publish Date`, original vintage unknown; exploratory panel only, flagged `exclude_from_PIT_claim` by the join). `Restated Date == Publish Date` ALSO gives `restated_unknown_vintage`, with `vendor_vintage_evidence = never_restated_per_vendor`: the vendor says the row was never restated, but the row has no accession and no form, so it does not meet the WP7 P3 definition of a verified vintage ("traces to its own accession and acceptance time") and the export cannot prove that later split or share-basis adjustments were not applied to it. Promoting such rows to `original` needs a WP6 sample check; that is a user decision (section 11, item 1). `Restated Date < Publish Date` gives `restated_unknown_vintage` with evidence `restated_date_before_publish_date` (an inconsistent vendor pair, counted by the audit).
4. **Restated values and availability.** For restated rows the value in hand was published at `Restated Date`, later than `available_at`. Using `Publish Date` for `available_at` (as D9 and the task require) therefore lets a later vintage be visible earlier; that is exactly the leak [G p.6] warns about, which is why these rows never enter the PIT panel. `restated_available_at` (the D9 availability of `Restated Date`) is kept so a later work package can choose the stricter availability for the exploratory panel.
5. **Rejects.** A row whose derived clocks violate D10 (`available_at < event_time`: the close of the first session after `Publish Date` falls before 00:00Z of the day after `Report Date`; or `available_at < published_at`) or whose clocks cannot be derived (calendar bounds) is not a `statement_version`. A `Publish Date` a day or two before `Report Date` can still pass D10 (the next-session rule pushes `available_at` past the period end); the audit counts every `Publish Date < Report Date` row separately in the coverage notes: it goes to `simfin_statement_missing` with reason `schema_error`, detail `publish_date_before_period_end` or `availability_not_derivable`. A row with a null `Publish Date` or `Report Date` is also rejected (`no_usable_availability_timestamp`, counted in the audit).
6. **Loadability.** Every produced row can be built as `aiquant.pit.StatementVersion` (`to_statement_versions`) and passes `validate_dataset`; a test proves it on the synthetic data and the live audit runs it on the real data.

### 3.5 `identifier_map` ([G p.5] "Build identifiers from the export and supported historical evidence ... Keep CIK and ticker mappings time-bounded"; [G p.7] `security(security_id, valid_from)`)

One row per SimFinId: `security_id`, `simfin_id`, `ticker`, `cik`, `isin`, `company_name`, `valid_from` (first date the id is observed in prices or statements), `valid_to` (last observed date), `valid_to_status` (`open_at_export_end` when the id is still observed on the last date of the price file, else `ended_before_export_end`), `validity_basis` (always `observed_in_export_left_censored_at_<first date of file>`: the export gives no listing or delisting dates), `ticker_basis` (`vendor_current_label_back_applied`: the export has one ticker per id), `share_class` (null with reason `unknown`: the export has no share-class field), `alias_group`, `status` (`included` or `excluded`), `exclusion_reason`. Exclusion reasons (own enum, `ExclusionReason`): `no_ticker`, `no_price_history`, `alias_of_other_simfin_id` (same CIK and identical close on every overlapping date; the lower-numbered id is kept as primary only when its history is not shorter, otherwise the other, deterministic rule in 4.5), `multi_class_unresolved` (same CIK, distinct price series, share class not derivable from the export), `shared_isin`. A security is `included` only with none of these. Company id is never equated with a share class: the same CIK with distinct series is `multi_class_unresolved`, not merged.

## 4. Behaviour

### 4.1 Acquisition (`acquire_simfin`)

For each table in `SIMFIN_TABLES` in fixed order: GET the bulk URL with the key in the `Authorization` header (allow-list `prod.simfin.com`, `simfin-bulk-prod.s3-eu-west-1.amazonaws.com`; the header is sent only to the first host); parse the archive in memory (`measure_archive`: one member with the expected name, size cap, quote-aware record count, header check, constant field width, date-column ranges, distinct ids, currency set) and ingest the ZIP unchanged. After all tables, `write_manifest_and_entitlement` writes `reports/wp4/source_manifest.json` (logical table to snapshot id, sha256, byte size, rows, URL, fetched_at) and `reports/wp4/entitlement_audit.json`.

### 4.2 Entitlement audit (`probe_entitlement`)

Records, from observation: account tier (`FREE`, evidence: S3 object path prefix `free/` and the BASIC upgrade message), acquisition date, endpoint and auth method (header scheme only, never the value), per-table requested versus returned (requested: everything the bulk endpoint offers, because it has no start/end parameter; returned: measured first and last dates), currency, variants actually obtained, probe outcomes for premium candidate names (HTTP status, redirect path or redacted message excerpt), the dead listing endpoint, history window in years (measured), permitted use and retention (from the register, "to be verified"). The probes are single requests that are never followed to S3.

### 4.3 Normalization

`read_table` loads a table with the exact schema (Polars, all text first, then typed casts that raise on a malformed value); `extract_member` writes the CSV member of a snapshot ZIP to `data/work/simfin/<snapshot_id>/` (a disposable derived copy; the ZIP is the evidence and is re-verified by hash first). Statements become long rows with `statements_to_long`; clocks are derived once per distinct date. Everything is sorted by its key before it is written so the output bytes are a pure function of the input snapshots.

### 4.4 Audit (one pipeline, `python -m aiquant.audit.acquisition_audit --manifest reports/wp4/source_manifest.json`)

1. Resolve the manifest through `resolve_run` (exact snapshot ids, no "latest") and `verify_snapshot` each.
2. Normalize all tables, run the domain invariants ([G p.7]): `high >= max(open, close)`, `low <= min(open, close)`, `volume >= 0`, unique `(security, date)` (and `(SimFinId, Date)`), unique statement keys, monotonic effective intervals (`valid_from <= valid_to`, ordered per mapping key), non-overlapping security mappings (per ticker and per CIK-alias group), `available_at >= published_at` and `>= event_time`, plus the vendor-specific price rules (no zero-OHLC treated as a price). Each result carries counts and a bounded sample of KEYS (never values).
3. Coverage rows, one per table ([G p.5]): earliest and latest usable date, distinct instruments, missingness by year, duplicate keys, restated rows, rows without a usable availability timestamp. "Usable date": for prices the date of a row with `quote_status = ok`; for statements the date part of `available_at`.
4. Survivorship report: names observed on the last file date versus names whose last price is earlier; per end year; disappeared names with a same-CIK successor (rename, not a termination) versus without; every disappeared name has an UNRESOLVED terminal observation (no delisting event, proceeds or last-trade evidence in the export), counted as unresolved risk, never as a return of zero or minus 100 percent. Post-end absences carry reason `terminated` (unverified termination, detail recorded).
5. The four explicit items (4.6).
6. Audit-company selection (4.7), `identifier_map`, release publication (normalized tables through `publish_release`, schema and duplicate checks from the invariant results, the coverage report path as evidence).
7. Reports: detailed per-row outputs in `data/reports/wp4/` (gitignored); aggregates only in `reports/wp4/acquisition_audit.md` and `.json`. The JSON is canonical (sorted keys), contains no timestamp of the audit run and no wall-clock value, and its SHA-256 is printed and stored in `data/reports/wp4/report_sha256.txt`.

### 4.5 Alias and share-class rule (identifiers)

Group SimFinIds by CIK (null CIK never groups). For every pair in a group with at least one common price date: `alias` iff the `Close` of both is equal on every common date (no tolerance: equal to the cent on every common date); otherwise distinct securities. Pairs without common dates: distinct (not provable as alias; if one ended before the other started the successor relation is recorded as `successor_candidate` in the evidence table, not merged). Within an alias set the primary is the id with the greatest number of price rows, ties by the lowest SimFinId; the others are excluded `alias_of_other_simfin_id`. Distinct securities inside one CIK group are `multi_class_unresolved` (all members excluded: [G p.8] "Exclude ... unresolved multiple-share-class mappings"). Shared ISIN across different ids excludes both with `shared_isin` unless already excluded as aliases.

### 4.6 The four audit items (plan WP4)

1. **Raw versus split-adjusted prices.** `assess_split_unadjustment` checks the export columns for any split event or factor (none) and states the further reason exact un-adjustment is impossible even if a factor were obtained elsewhere: adjusted prices are rounded to cents, so the raw close is recoverable only to within half a cent times the cumulative split factor. Verdict: NOT POSSIBLE from the export; the dollar-price screen of [G p.8] is a documented exception (WP8, sign-off item (f)). A probe on externally reported split dates (not export evidence; listed separately from the audit companies, labelled unverified, to be checked against SEC filings in WP6) shows whether the adjusted `Close` is continuous across the date.
2. **`Adj. Close` methodology.** `reconstruct_adj_close` rebuilds the dividend-adjusted series with the standard ex-date factor `1 - Dividend_t / Close_{t-1}` (rows at the dividend date, both on the split-adjusted basis) accumulated backwards, and `compare_adj_close` compares it with the vendor's `Adj. Close` after anchoring: the vendor series is anchored at the download date, so a single scale (the median vendor/reconstruction ratio over the audit name's usable rows) is fitted per name; the scale and the maximum absolute and relative deviation are reported, with the number of dividend events and the number of dividends rounded to zero, and the largest day-to-day step of the vendor/reconstruction ratio with its date (a step marks an adjustment the Close + Dividend rule does not reproduce, such as a spin-off listed in `Dividend`) and the largest `Dividend / previous Close`. No pass or fail threshold exists in [G]; the numbers are reported as evidence, and the half-cent rounding granularity is stated as a fact.
3. **Shares basis.** Measured: the daily `Shares Outstanding` column exists, is dated by the price date but carries no as-of date of the count, is null on a measured share of rows, and shows a measured number of large step changes with continuous price. Statement `Shares (Basic|Diluted)` are weighted averages ([G p.8]), restated to the latest split basis. Audit-name comparison of the two is reported. Verdict: a dated daily shares field exists but is of unverified basis and point-in-time status, so market equity from SimFin is UNRESOLVED/LIMITED until a bounded SEC check (WP6) validates it on the audit names; nothing is approximated.
4. **Vintage.** FREE holds a single latest-vendor vintage per company and fiscal year: counts of restated rows (guide definition), the lag pattern evidence (mechanical comparative-filing updates versus off-cycle candidates), the absence of accession and form, the share-basis evidence, and the premium-probe outcomes. Verdict: ONLY latest restatements; original vintages are absent; fundamental-panel evidence LIMITED ([G p.11] two-result rule).

### 4.7 Audit-company selection (deterministic, from the export)

Ten companies chosen by explicit rules over the normalized tables; the rules, not preference, decide. Common precondition ("clean history"): primary non-excluded security, `Ticker` present, price history covering the whole file window (first date = file first date and last date = file last date), zero missing quotes, zero absent sessions inside its span, and the number of annual statement rows equal to the maximum observed per table for its family. Order inside each category: ascending SimFinId.

| Category | Count | Rule |
|---|---|---|
| ordinary operations | 3 | sector not `Financial Services`, general `income` and `balance` rows, no CIK sibling |
| financial sector | 2 | one with `income-banks` rows (bank), one with `income-insurance` rows (insurer) |
| multiple share classes | 1 company (2 or more securities listed) | lowest CIK with two or more SimFinIds, distinct price series (not aliases), each with full-window prices |
| split | 0 to N | an export-evidenced split cannot exist (no split columns): recorded as a GAP, not substituted |
| restatement | 2 | the guide definition (`Restated Date != Publish Date`) holds on every annual row of the company; the first is the lowest SimFinId that also has OFF-CYCLE evidence (restated date strictly before the publish date of its next annual period), the second the lowest SimFinId with the mechanical pattern only; if no off-cycle company exists that fact is recorded |
| terminated listing | 2 | price series ends before the file end; the first has no same-CIK successor and the longest history (ties: lowest SimFinId); the second has a same-CIK successor (rename case, to document that disappearance is not always termination); evidence of termination is NOT in the export and is stated |

If a category finds fewer companies than its count, the shortfall is recorded as a gap; no category borrows from another.

## 5. Invariants

I1. The key never appears in a URL, header log line, exception message, manifest, registry row, coverage note, report or test output.
I2. Raw archives are written only through `SnapshotStore.ingest_file`; ZIP members are read in memory by the adapter; the extracted CSV copy lives under `data/work/` and is disposable.
I3. A value that is missing in the export, or is the vendor's zero encoding of "no quote", is null with a reason code in every normalized table; missing is never zero.
I4. Units: a table with any currency other than `USD`, or more than one currency, is rejected until an explicit conversion exists.
I5. `statement_version` rows built here satisfy the WP7 schema (`validate_dataset`); `restated_unknown_vintage` rows never carry a verified status.
I6. Audit outputs are a pure function of the input snapshot hashes: no wall clock, no randomness, sorted iteration; two runs give byte-identical committed reports.
I7. Committed reports contain only aggregates, counts, dates, identifiers (tickers, SimFinIds, company names of the audit companies), hashes and findings: no price, volume, share count or statement value.
I8. Tickers are labels, not keys: nothing joins on ticker.

## 6. Failure modes (all raise or are recorded; nothing is swallowed)

| Situation | Behaviour |
|---|---|
| `SIMFIN_API_KEY` unset or blank | `AdapterError` ("environment variable SIMFIN_API_KEY is not set"), no request is made |
| HTTP 401/403/4xx | `HttpStatusError` (message has the safe URL only); the acquisition stops and records the failure; already ingested snapshots stay |
| HTTP 500 premium message / unknown dataset | in the probe: recorded as an outcome; in a download: `RetryExhaustedError` after the bounded retries, nothing ingested |
| redirect to a host outside the allow-list, http downgrade, userinfo, other port | `RedirectRefusedError` |
| archive not a ZIP, several members, wrong member name, oversize, bad CSV (field width, header, encoding) | raw bytes kept with `PARSE FAILED` note, `ParseError` |
| header differs from the contract | `ParseError` at normalization |
| currency other than USD, or mixed | `UnitsError` |
| statement `Fiscal Period` not `FY` (income) or `Q4` (balance) | `ParseError` (a quarterly row inside an annual table) |
| rejected statement rows | not a statement_version: `simfin_statement_missing` with `schema_error`, counted in the audit |
| duplicate `(SimFinId, Date)` or statement key | invariant fails; the release gate (`publish_release`) refuses |
| snapshot hash mismatch at audit start | `ChecksumMismatchError` from WP1; the audit does not run |
| manifest names an unregistered snapshot | `UnresolvedTableError` |

## 7. Acceptance tests (plan WP4 "Tests") and how each is satisfied

All offline: synthetic CSVs with the exact SimFin layout and fictional values, HTTP through `httpx.MockTransport`, `tmp_path` registries. No test touches `data/`.

| Plan requirement | Satisfied by | Test |
|---|---|---|
| Schema contract per table | `SCHEMAS`, `read_table` | `tests/unit/adapters/test_simfin_normalize.py::test_schema_*` (each table; changed header, extra column, bad type, quarterly row) |
| Domain invariants [G p.7] | `audit/invariants.py` | `tests/unit/audit/test_invariants.py` (each rule positive and negative) |
| Unit mismatch rejection | `check_units` | `test_simfin_normalize.py::test_unit_mismatch_*` |
| Adapter offline on recorded responses; CI needs no key | `acquire_simfin` with `MockTransport` | `tests/unit/adapters/test_simfin_acquire.py` |
| Key never in URLs, logs, exceptions, manifests | header-only transport, `ApiKey`, `redact` | `test_simfin_acquire.py::test_key_*` (URL, caplog at DEBUG, exception messages, manifest, registry file bytes, raw tree, reports, entitlement JSON) |
| Key sent only to the SimFin host | `HttpClient.get(headers=)` | `tests/unit/adapters/test_simfin_http.py` |
| Audit reproducible from the snapshot hash | pipeline determinism | `tests/unit/audit/test_acquisition_audit.py::test_report_hash_identical_across_runs` |
| statement_version loadable into `aiquant.pit` | `to_statement_versions` | `test_simfin_normalize.py::test_loadable_into_pit_join` (as-of join in both panels) |
| No raw values in committed reports | report builder | `test_acquisition_audit.py::test_report_has_no_raw_values` |
| Missing is not zero | quote rules | `test_simfin_normalize.py::test_zero_ohlc_is_missing_not_price` |
| Audit-company gap recorded | selection | `test_acquisition_audit.py::test_split_gap_recorded` |
| Alias vs multi-class | identifiers | `tests/unit/audit/test_identifiers.py` |
| Adj. Close reconstruction, split evidence | corporate_actions | `tests/unit/audit/test_corporate_actions.py` |
| Audit-company rules, shortfall gaps | `audit/selection.py` | `tests/unit/audit/test_selection.py` (every category and precondition, determinism, no borrowing) |
| Release gate and idempotence | `_publish`, versioned by report hash | `test_acquisition_audit.py::test_publishing_releases_is_gated_and_idempotent`, `test_failed_invariant_blocks_the_bar_release` |
| Tampered archive, incomplete manifest, mixed units, duplicate price rows, OHLC violation stop or surface in the audit | `_load`, invariants | `test_acquisition_audit.py` (one test each) |
| Live acquisition and audit | `make acquire-simfin`, `make audit` run once | reported in the hand-off, not a test (network) |

## 8. Operating notes

* `make acquire-simfin` needs `SIMFIN_API_KEY` in the environment (load it in the same shell command; the program reads only the environment) and an identifying User-Agent (`AIQUANT_USER_AGENT`). The raw archives go to `data/raw`, the registry to `data/registry.sqlite`, both gitignored.
* Uncommitted code under `src/aiquant/adapters`, `storage`, `registry` makes `adapter_commit` refuse unless `--allow-dirty` is passed (then `<sha>-dirty`); the live run during the builder phase uses it explicitly and the hand-off says so.
* SimFin retention ([G p.4]): the raw archives must be deleted when the subscription validity ends; reports hold no raw values for that reason.

## 9. Security checklist (fullstack-guardian `security-checklist`, adapted: no UI, no authN/authZ surface of our own; the vendor credential is the asset)

| Item | Treatment |
|---|---|
| Secrets | Read from the environment inside the process, wrapped in `ApiKey` (repr redacted), used only for one header. Never a CLI argument (would appear in `ps`), never a URL, never logged, never in exceptions, manifests, registry, reports or tests. The test key is a synthetic constant. |
| Header scope | Sent only to the host of the requested URL; dropped on the S3 redirect (pre-signed URL carries its own credential). |
| Response handling | Bodies of non-2xx responses are not read except the 512-byte probe excerpt, which is redacted against the key before it is stored. |
| Input validation | URLs are built only from the spec table (no user-supplied dataset names); redirect targets must be https, default port, allow-listed host; ZIP member name, count, declared and actual size are checked; CSV width, header and encoding are checked; `SecretInUrlError` from WP1 is never worked around. |
| Output encoding | Reports are canonical JSON and Markdown built from numbers and identifiers; company names are escaped for Markdown table cells. |
| Parameterized queries | Registry access only through WP1's parameterized API; DuckDB/Polars see only local files. |
| Error handling | Every failure raises a typed error with the safe URL only; failures during acquisition are recorded in the entitlement audit, not swallowed. |
| Logging | The WP5 HTTP policy: only `safe_url` and numbers; httpx/httpcore pinned to WARNING. |
| Licence | No raw data in git; `data/` ignored; reports aggregates only; deletion obligation recorded. |

## 10. Engineering constants (not research thresholds; for the decision log)

* HTTP: the WP5 defaults (`timeout_s=60`, `max_attempts=5`, backoff 1 s x2 capped 30 s, `max_redirects=5`, response cap 256 MiB (largest observed archive 99,982,547 bytes), deadline 600 s) except `min_interval_s=1.0` which is an engineering courtesy default: the vendor's rate limit is not specified in [G] and was not found in the package source; to be verified.
* ZIP member cap 1 GiB (largest observed member 435,531,260 bytes) against decompression bombs; probe body excerpt 512 bytes; bounded sample of violating keys in invariant results: 20.
* Parquet row-group size is the library default.

## 11. Decisions and spec ambiguities for the user / decision log

1. `Restated Date == Publish Date` rows are kept `restated_unknown_vintage` (not `original`) because no accession exists; promotion to `original` after a WP6 sample is a user decision. WP7 P3 defines verified by accession.
2. Four financial-sector annual statement tables are acquired in addition to the general income and balance tables (needed for the financial-sector audit company and the [G p.9] exclusion audit).
3. `period_start` is nominal (12 months before `period_end`) because the export has none; flagged by `period_start_basis`.
4. Zero-OHLC rows: missing, reason `no_trade` if volume is zero, `unknown` otherwise. The mapping of the vendor's zero encoding to a [G p.7] reason code is not specified in [G].
5. Aliases (same CIK, identical closes on every common date) are excluded as `alias_of_other_simfin_id`; multi-class pairs are excluded as `multi_class_unresolved` per [G p.8]; WP8 may reinstate a class only with evidence of the class of each series.
6. A "split" audit company cannot be selected from the export (no split data): GAP; externally reported split dates are used only as continuity probes and are labelled unverified.
7. `Fiscal Period` labels differ (`FY` income, `Q4` balance) for the same annual concept; both are mapped to period type `FY`.
8. The statement window ends at Report Date 2025-09-30 while the price window starts 2020-11-05: the investment factor needs `Assets_{y-2}`, so the earliest possible June formation with both periods is June 2022 (FY2020 and FY2021 present); noted for WP8/WP11.

## 12. Live-run findings (acquisition 2026-10-04, FREE tier)

`reports/wp4/acquisition_audit.md` and `.json` hold every number (the single source); the points below are the ones that changed or confirmed a design decision.

* Tier observed FREE (download path prefix `free/`); premium names answer HTTP 500 "Premium dataset selected, please upgrade to at least a BASIC subscription"; the package's dataset-listing endpoint is dead (301 then 404). Original (as-reported) vintages are not obtainable on FREE.
* Window: prices 2020-11-05..2025-10-09 (4.93 years, ending 360 days before the download); statements `Report Date` 2020-11-30..2025-09-30.
* 54,689 of 6,217,940 price rows (0.88 percent) are all-zero OHLC: missing observations, not prices. Prices and dividends are in cents; 167 of 37,345 dividend rows are exactly 0.0 (split-adjusted dividends rounded to zero).
* No split event/factor: exact raw-close reconstruction is not possible. `Adj. Close` is anchored at the download date (8 of 11 audit names have a last-row ratio to `Close` other than 1); it matches the Close + Dividend reconstruction after one fitted scale to within cent rounding except where the Dividend column holds a large special distribution (MMM, 2024-04-01, a spin-off-sized distribution: a 0.94 percent step).
* `Shares Outstanding` exists daily (7.05 percent null; 63,295 changes of which 1,710 are factor-of-two jumps with a continuous price); no as-of date. Statement shares are weighted averages on the latest split basis (externally reported split probes: daily/statement shares ratio about 1.0 for statements published before the split).
* Statements: one latest-vendor row per company and fiscal year; 94.8 percent of rows have `Restated Date != Publish Date` with the one-year (balance) and two-year (income) lag of a later annual filing: a mechanical date. 72 income and 67 balance rows have `Publish Date` before the period end and are rejected from `statement_version`. Income tables label annual rows `FY`, balance tables `Q4`.
* Row-level scale: 6 balance rows break the balance identity by more than the total itself (3 SimFinIds), although currency is USD everywhere; they are listed in the gitignored detail output.
* Identifiers: 24 renamed companies appear under two SimFinIds with identical closes (alias, one primary kept), 26 same-CIK pairs are distinct securities (share classes, excluded as unresolved), 2 ids are excluded for overlapping same-CIK intervals with no common date. The statements of a multi-class company are attached to one class id only.
* Survivorship: 4,621 survivors, 1,261 disappeared names (11 continue as an alias); 1,250 unresolved terminal observations. No delisting evidence exists in the export.
* All 627,715 `statement_version` rows load into `aiquant.pit` and pass `validate_dataset`; no row is a verified vintage, so the PIT panel is empty by construction (exploratory panel only).
