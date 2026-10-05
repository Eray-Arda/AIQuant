# WP6 design: bounded SEC EDGAR repair workflow (adapter and filing-audit machinery)

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective: N/A (no UI). Backend and Security perspectives apply.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (pages read for this WP: 5, 6, 7, 37); plan = `docs/plan_phase0a.md` (section 1, WP6, WP7); decision log D2, D9, D12-D16, D23-D30; HTTP layer = `specs/wp5_design.md` section 4.1 and `src/aiquant/adapters/http.py`; storage = `specs/wp1_design.md` (`SnapshotStore.ingest_file`); PIT model = `specs/wp7_conventions.md` and `src/aiquant/pit/` (READ ONLY, reused as is).

## 1. Scope

In scope ([G p.5] "A bounded SEC repair workflow": "For each selected audit item, fetch the company submissions record, identify the accession and filing acceptance time, and inspect the filed statement/XBRL context. Store accession, tag, unit, period start/end, form, value and acceptance timestamp. Select a value from a filing available by the simulated decision, not the latest value for an old fiscal period. ... Use an identifying User-Agent, rate-limited requests and retry/backoff consistent with SEC access guidance. Prefer a narrow verification sample over rebuilding an entire commercial fundamentals database in Phase 0A. Deliverables: ... filing_audit"):

1. Fair-access policy: the SEC guidance page is fetched as a raw snapshot, the stated maximum request rate and the User-Agent text are extracted verbatim, and the rate limiter is set strictly BELOW the stated maximum (never hard-assumed).
2. `adapters/sec_edgar.py` (+ helpers `sec_policy.py`, `sec_parse.py`, `sec_versions.py`): fetch `submissions` and `companyfacts` (and `companyconcept` as an optional smaller alternative) for a CIK; each response is a raw snapshot (source `sec`); parse them; produce WP7 `StatementVersion` rows; `filing_audit`.
3. A CLI and the Makefile target `acquire-sec` for the narrow live smoke check.
4. Offline tests with synthetic JSON in SEC's real schema (fictional CIK and values).

Out of scope: a fundamentals database (one concept, one unit, one fiscal period per audit item), quarterly periods, any XBRL parsing of the filing documents themselves (only the JSON APIs), full-text search, bulk files (`companyfacts.zip`), crawling, any change to `http.py`, `aiquant.pit`, `aiquant.storage`, `aiquant.registry`.

Never in git: the User-Agent (it contains personal data), anything under `data/`. Fixtures use a fictional CIK (`0000999001`) and fictional values.

## 2. What was found on the live sources (investigation, 2026-10-04, read-only, 4 small requests to data.sec.gov and 2 to www.sec.gov)

### 2.1 Fair-access guidance

`https://www.sec.gov/os/accessing-edgar-data` answers `301` to `https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data` (same host; the HTTP client follows it with its per-hop host check). The page's "Fair access" box says, verbatim:

- "Current max request rate: 10 requests/second."
- "To ensure everyone has equitable access to SEC EDGAR content, please use efficient scripting. Download only what you need and please moderate requests to minimize server load."
- "SEC reserves the right to limit request rates to preserve fair access for all users. See our Internet Security Policy for our current rate request limit."
- "The SEC does not allow botnets or automated tools to crawl the site. ..."
- "Please declare your user agent in request headers:" followed by "Sample Declared Bot Request Headers:" `User-Agent:` "Sample Company Name AdminContact@<sample company domain>.com", `Accept-Encoding:` "gzip, deflate", `Host:` "www.sec.gov".
- "We do not offer technical support for developing or debugging scripted processes."

The adapter extracts these two facts (rate, User-Agent text) by parsing the saved page, not by constant: if the rate sentence cannot be found exactly once, `ParseError` and no request to a SEC data host is made. The page has a `last-modified` header (Tue, 29 Sep 2026) which lands in the snapshot coverage note through `transfer_note()`.

### 2.2 Submissions API (`https://data.sec.gov/submissions/CIK##########.json`)

Top level: `cik` (a string, zero padded), `name`, `entityType`, `sic`, `tickers`, `exchanges`, `fiscalYearEnd`, ..., `filings`. `filings.recent` holds parallel arrays (`accessionNumber`, `filingDate`, `reportDate`, `acceptanceDateTime`, `form`, `isXBRL`, ...), up to about 1000 entries (Apple returned 1001), newest first. `filings.files` lists older shard files (`name`, `filingCount`, `filingFrom`, `filingTo`), each served at `https://data.sec.gov/submissions/<name>`. A shard file's top level is the same parallel-array structure directly (no `filings` wrapper; verified on `CIK0000320193-submissions-001.json`, 1259 filings 1994-01-26..2015-09-08).

`acceptanceDateTime` finding (this contradicts the task statement's assumption "ET, convert to UTC"): in this API the value is ALREADY UTC and is written with a trailing `Z` (for example `2025-10-31T10:01:26.000Z`). Evidence from the 1001 Apple recent entries, hour of day as written: during EDT the earliest hour is 10 and the bulk is 20 and 22; during EST the earliest is 11 and the bulk is 21 and 23. EDGAR opens at 6:00 a.m. ET and takes filings until 10:00 p.m. ET, and the 5:30 p.m. ET dissemination cutoff shows as 21:30Z/22:30Z: 06:00 EDT = 10:00Z and 06:00 EST = 11:00Z. Read as ET the same timestamps would put filings before 6:00 a.m. ET; read as UTC they fit the published business hours in both DST regimes. The parser therefore takes an offset-bearing value as it is (`Z` = UTC), and ONLY a timestamp with no zone (the EDGAR header/index style `2023-11-02 18:08:27` or `20231102180827`) is interpreted as America/New_York and converted with DST applied; a local time that does not exist or is ambiguous (spring-forward gap, fall-back repeat) raises `ParseError`.

Placeholder finding: old filings (for example 1994) carry `T05:00:00.000Z`, which is local midnight ET (EST): a date-only value in a timestamp field (and 210 of 1259 shard rows have an empty `reportDate`). EDGAR does not accept filings at 00:00:00 ET, so a timestamp whose New York local time is exactly midnight is treated as "no precise timestamp": `acceptance_at_utc = None`, reason code `unknown`, note `placeholder_midnight_et`. It is never used on the acceptance path (`AcceptanceNotFoundError`); the filing-date path (D9) is the only path for such filings.

`filingDate` is the EDGAR filing date (a filing accepted after 5:30 p.m. ET gets the next business day's date: Apple's FY2023 10-K was accepted `2023-11-02T22:08:27Z` = 18:08 EDT on 2 Nov and has `filingDate` 2023-11-03).

### 2.3 XBRL APIs

`companyfacts` (`https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`, 3.8 MB decoded for Apple): `{cik (int), entityName, facts: {taxonomy: {tag: {label, description, units: {unit: [fact, ...]}}}}}`; a fact is `{start?, end, val, accn, fy, fp, form, filed, frame?}`. Findings that shape the design:

- `fy` and `fp` describe the FILING's fiscal year and period, not the fact's own period (the FY2023 balance sheet value reappears with `fy` 2024, 2025 and `fp` Q1-Q3, FY as a comparative in each later 10-Q and 10-K). The fact's own period is `(start?, end)`. So the fiscal period of a row is keyed by `period_end` (plus `start` for duration concepts), never by `fy`/`fp`.
- Balance-sheet facts have no `start` (an instant); income-statement facts have `start` and `end`.
- The same value is re-reported in many later filings; those are comparatives, not revisions. A restatement shows up as a later filing carrying a different value for the same `(end, start)`.
- `frame` appears on one fact per period only; it is kept as evidence and never used for selection.
- Forms seen: `10-K`, `10-Q`, `10-K/A` and `8-K` (the 8-K facts are earnings-release exhibits).
- `val` is a JSON number: integers (23,597) and floats (1,538 in Apple). A float must be read from its JSON text (`Decimal`), never through binary float.
- No duplicate `(accn, start, end)` with a different `val` exists in Apple's facts (0 conflicts); the parser still raises on one, it does not pick.

`companyconcept` (`https://data.sec.gov/api/xbrl/companyconcept/CIK##########/<taxonomy>/<tag>.json`) returns `{cik, taxonomy, tag, label, description, entityName, units: {unit: [fact, ...]}}`, the same fact objects for one concept. It is offered as a smaller alternative (kilobytes instead of megabytes); the default source is `companyfacts` as the task specifies. Its schema was taken from SEC's published API description, was NOT fetched live in this session, and is covered by a synthetic fixture only; the live smoke check uses `companyfacts`.

### 2.4 Live findings that shaped later rules (Apple Inc., CIK 0000320193, read-only)

- FY2023 `us-gaap:StockholdersEquity` (USD, period end 2023-09-30): one version (10-K `0000320193-23-000106`, accepted `2023-11-02T22:08:27Z`, filing date 2023-11-03, value 62146000000); eight later 10-Q/10-K filings re-report the same value (comparatives).
- A real restatement exists in the same CIK: `us-gaap:Assets` (USD, period end 2009-09-26). The original 10-K `0001193125-09-214859` (accepted 2009-10-27T20:18:29Z) reports 53851000000; a 10-Q `0001193125-10-012085` (accepted 2010-01-25T21:23:57Z) first discloses 47501000000 as the restated comparative, and the 10-K/A `0001193125-10-012091` (accepted 2010-01-25T21:25:58Z) confirms it. The first design kept every amendment form as a version; with the date-only path the 10-Q and the 10-K/A share one filing date and the WP7 join (correctly, P5) rejected the pair as an unorderable tie. Rule 7 of section 4.4 (versions only at value changes) removes the spurious tie. The same-day pair with DIFFERENT values would still be rejected, by design.
- Older filings are in shard files (`CIK0000320193-submissions-001.json`); the 2009 and 2010 accessions needed it.

## 3. Module map (all under `src/aiquant/adapters/`)

| Module | Contents |
|---|---|
| `sec_policy.py` | `FairAccessText`, `parse_fair_access_page` (pure, stdlib `html.parser`), `choose_min_interval_s` (rate strictly below the stated maximum), `ENGINEERING_DEFAULT_REQUESTS_PER_SECOND`, `FAIR_ACCESS_URL`. |
| `sec_parse.py` | typed records `ReportedFact`, `FilingRecord`, `CompanyFactsDocument`, `SubmissionsIndex`; `parse_submissions`, `parse_submissions_shard`, `parse_company_facts`, `parse_company_concept`, `parse_acceptance_datetime`; errors. All JSON numbers become `Decimal` from their text. |
| `sec_versions.py` | availability policy types (`AcceptanceTimestampAvailability`, `FilingDateAvailability`), `FiscalPeriodSpec`, `ConceptRef`, `build_statement_versions` (facts + filings -> WP7 rows + evidence), `month_end_close_schedule` (illustrative example schedule, not used by any availability rule), errors. |
| `sec_edgar.py` | URL builders, `FairAccessPolicy`, `SecSession`, `acquire_fair_access_policy`, `build_sec_client`, `open_sec_session`, `acquire_filing_context`, `FilingContext`, `AuditRequest`, `VersionView`, `FilingAuditRow`, `filing_audit`, `run_filing_audit`, `filing_audit_json`, CLI `main`. |

Dependency direction: `sec_edgar -> sec_versions -> sec_parse`, `sec_edgar -> sec_policy`, all -> `adapters.errors`, `adapters.http`, `adapters.provenance`, `aiquant.pit` (rows, join, availability derivation), `aiquant.storage.snapshot`, `aiquant.storage.reasons`. Nothing imports `sec_*` except the CLI/tests, nothing in `pit`, `storage`, `registry` is changed.

## 4. Data contracts

### 4.1 Requests, URLs, host policy

- `cik` is an `int` or a string of 1..10 ASCII digits; the canonical form is the 10-digit zero-padded string (`0000320193`). The entity id of a `StatementVersion` is `CIK0000320193`.
- URLs are built only from validated parts: `https://data.sec.gov/submissions/CIK{cik10}.json`, `.../submissions/{shard_name}` (shard name must match `^CIK\d{10}-submissions-\d{3}\.json$` and is taken from the submissions JSON only after that check), `.../api/xbrl/companyfacts/CIK{cik10}.json`, `.../api/xbrl/companyconcept/CIK{cik10}/{taxonomy}/{tag}.json`. `taxonomy` matches `^[a-z][a-z0-9-]{0,31}$`, `tag` matches `^[A-Za-z][A-Za-z0-9_]{0,199}$`, `unit` matches `^[A-Za-z0-9_]+(/[A-Za-z0-9_]+)?$` (the unit is never placed in a URL). No query string is ever used.
- Allowed hosts per call: JSON APIs `{"data.sec.gov"}`; guidance page `{"www.sec.gov"}` (the 301 stays on `www.sec.gov`). https only (enforced by `HttpClient`).

### 4.2 Snapshots (`SnapshotStore.ingest_file`, source `sec`)

| Item | `original_filename` | `schema_version` | `row_count` |
|---|---|---|---|
| guidance page | `accessing-edgar-data.html` | `sec-fair-access-page-v1` | `None` (documentation page) |
| submissions | `submissions_CIK{cik10}.json` | `sec-submissions-v1` | number of filings in `recent` |
| submissions shard | `{shard_name}` | `sec-submissions-v1` | number of filings in the shard |
| companyfacts | `companyfacts_CIK{cik10}.json` | `sec-companyfacts-v1` | total number of facts |
| companyconcept | `companyconcept_CIK{cik10}_{taxonomy}_{tag}.json` | `sec-companyconcept-v1` | number of facts |

`url` is the exact request URL (no query, no secrets); `fetched_at_utc` is the injected clock at response time; `adapter_commit` from `provenance.adapter_commit` (an uncommitted adapter tree is refused unless `--allow-dirty`, D27); `license_note`: "SEC EDGAR public data accessed under the SEC fair-access guidance (snapshot <policy id>); redistribution/quotation terms not verified in [G] or by this adapter; raw data not committed ([G p.4], register)". `coverage_note` is measured after parse: counts, first/last filing date, entity name, taxonomies; plus `fair_access: stated max 10 requests/second (guidance snapshot sec-...); configured 4 requests/second (engineering default, min_interval_s=0.25)`; plus `transfer_note()`. The note never contains the User-Agent. The stored bytes are the decoded response body (httpx decodes gzip). If parsing fails the bytes are still ingested with coverage `PARSE FAILED: <reason>; coverage not measured` and `ParseError` propagates (failed results are kept, [G p.12]).

### 4.3 Parsed records (`sec_parse.py`)

`ReportedFact(cik10, taxonomy, tag, unit, period_start: date | None, period_end: date, value: Decimal, accession, fy_of_filing: int | None, fp_of_filing: str | None, form, filed: date, frame: str | None)` (frozen). `fy_of_filing`/`fp_of_filing` are named so they cannot be mistaken for the fact's period.

`FilingRecord(accession, form, filing_date: date, report_date: date | None, acceptance_at_utc: datetime | None, acceptance_missing_reason: MissingReason | None, acceptance_note: str | None)`; `report_date` is `None` for an empty string (older filings); `acceptance_at_utc` is `None` with reason `unknown` for an empty or placeholder-midnight value.

`SubmissionsIndex(cik10, entity_name, filings: Mapping[str, FilingRecord], recent_count, shard_files: tuple[ShardRef, ...], filing_date_min, filing_date_max)`; merging a shard adds filings and raises on a conflicting duplicate accession (identical duplicates are collapsed).

`CompanyFactsDocument(cik10, entity_name, kind, fact_count, taxonomies)` with `.facts(taxonomy, tag, unit) -> tuple[ReportedFact, ...]` (lazily validated per concept). The parse validates: the top-level types, `cik` equals the requested CIK (a response for another entity is a `ParseError`), every fact of the requested concept has the required keys with the right types, dates are real ISO dates, accession matches `^\d{10}-\d{2}-\d{6}$`, `val` is an exact `Decimal` and not a `bool` or string, `end >= start`.

JSON is read with `json.loads(..., parse_float=Decimal, parse_int=int, parse_constant=<raise>)`: exact digits, no float; `NaN`/`Infinity` rejected. `RecursionError`, `UnicodeDecodeError`, `ValueError`, non-object top level and missing keys all map to `ParseError` (reason code `schema_error` for any value affected).

### 4.4 From facts to `StatementVersion` rows (`sec_versions.build_statement_versions`)

Inputs: the facts of one `(taxonomy, tag, unit)` (all periods), the `FilingRecord`s by accession, `FiscalPeriodSpec(period_end, period_start=None)` (annual fiscal period only), the REQUIRED `availability` and `ingested_at_utc`.

Steps, in order:

1. Period match: facts with `end == period_end` (and `start == period_start` if given). Facts that end on that date but have a `start` (a duration concept, possibly several: annual and a quarter) require an explicit `period_start` (`PeriodStartRequiredError` lists the starts found; no inference, so a quarter can never be taken for a fiscal year). No fact: `PeriodNotFoundError`. Instants get `fiscal_period.period_start = period_end` (an instant; documented, P1 only keys on `type` and `period_end`).
2. Group by accession; two identical facts in one accession collapse; different values in one accession and period: `ConflictingFactsError` (never picks).
3. Evidence consistency per accession with a known filing: fact `form` equals submissions `form`, fact `filed` equals `filingDate`, `filed >= New York local date of acceptance` (a filing cannot be dated before it was accepted); otherwise `EvidenceInconsistentError`.
4. Annual verification: at least one fact accession whose filing is a `10-K*` form with `report_date == period_end` (submissions `reportDate`); otherwise `FiscalPeriodNotVerifiedError` (an instant fact alone does not prove a fiscal year end).
5. Admitted forms: only periodic reports (`10-K*`, `10-Q*`, including `/A`) become versions. 8-K and other forms are kept in the evidence marked `excluded_form` (a preliminary 8-K disclosure is not an annual-statement vintage; this is a design choice, section 9 item 4).
6. Order admitted accessions by `(filed, acceptance_at_utc or the minimum instant, accession)` (filing dates are monotone in acceptance time, so this is publication order and is the same order the acceptance-path rows get).
7. Versions: the first admitted accession is version 1; a later accession is a version only if its value differs from the previous kept version's value; otherwise (an unchanged comparative, an equal-valued `/A`) it is `republication_unchanged` evidence with no new information. An equal-valued amendment is not a version because a same-day pair (for example a restating 10-Q and a confirming 10-K/A filed minutes apart, seen on a real restatement during the live check) would be an unorderable tie for a date-only join (WP7 P5) without changing any value. Ordinals are assigned 1, 2, ... in publication order (P1).
8. `vintage_status`: `amendment` if the form ends in `/A` or the version number is above 1 (a later publication that changes the value, for example a 10-Q that first discloses a restated prior year-end); otherwise `original`. If version 1 itself is a `/A` form (the original is not in the data) it is `amendment` and `original_vintage_missing` is reported in the evidence: a decision before that amendment becomes available correctly sees nothing (no leak), and the Gate A record must say the original vintage is missing ([G p.6] path 1 failed for that sample).
9. Clocks, from the chosen availability policy (no default, the call raises `TypeError` without it):
   - `AcceptanceTimestampAvailability()` (D50/D60, no parameters): `published_at` = acceptance instant (precision `instant`); `available_at` = `filing_date_availability(New York calendar date of the acceptance instant)`, the D9 rule (`NEXT_SESSION_CLOSE`) exactly as for a date-only filing, so it equals the D34 floor of the row. A filing without a precise timestamp raises `AcceptanceNotFoundError` (no silent fallback). See the D60 note below.
   - `FilingDateAvailability()`: `derive_clocks_from_filing_date(filed)` (D9, P2: `published_at` = New York midnight of the filing day, precision `date`).
   `event_time` = `event_time_from_period_end(period_end)` (P2). `ingested_at` = the companyfacts snapshot's `fetched_at` (provenance only).
10. `row_id` = `sec:{entity}:{concept}:{unit}:{period}:{accession}`; `concept` = `{taxonomy}:{tag}` (taxonomy-qualified so `us-gaap:Assets` and `ifrs-full:Assets` cannot collide); `value` is the exact `Decimal`; `units` = the SEC unit string; every row passes `validate_dataset`.

Result: `VersionSet(rows, evidence, original_vintage_missing)`; `evidence` lists every reported fact of the period with its role (`version`, `republication_unchanged`, `excluded_form`), its filing record data and the acceptance instant, so "every reported fact" is preserved even where it is not a version.

**D60 (availability of rows with a precise acceptance timestamp).** D50/D60 resolve H19 with the date-only rule: `available_at` of an acceptance-timestamp row is the D9 availability (`NEXT_SESSION_CLOSE`) of the New York calendar date of acceptance, computed with `aiquant.pit.filing_date_availability` (no calendar logic is re-implemented here). The time of day does not matter (a filing accepted at 00:00:00 and one at 23:59:59 New York time share a date and an availability; the next New York midnight, DST included, moves it to the next session). No numeric operational delay exists on any production path, so `AcceptanceTimestampAvailability` has no fields and the CLI options `--operational-delay-hours` and `--decision-schedule` were removed. "The next scheduled decision" ([G p.6]) is applied by the as-of join (`available_at <= decision`). `aiquant.clocks.derive_clocks_from_acceptance_timestamp` / `available_from_acceptance_timestamp` (D12, delay plus first decision strictly after) remain only as the illustrative mechanism of the manifest-locked WP7 fixtures and must not be called to build production rows. The committed `reports/wp4/split_sec_verification*.json` do not depend on availability (they use `acquire_filing_context` only), so they are unaffected.

### 4.5 `filing_audit` ([G p.5] narrow verification sample)

`AuditRequest(cik, concept: ConceptRef(taxonomy, tag, unit), fiscal_period: FiscalPeriodSpec, decision_utc)`. `filing_audit(requests, *, contexts, availability)` is pure and offline: per request it builds the rows, runs `aiquant.pit.as_of_join_one(rows, decision_utc, snapshot_id, entity, concept, panel=Panel.PIT, period_rule=PeriodRule(calendar_year=period_end.year, max_age_months=None))` and returns a `FilingAuditRow`:

- the request;
- `status` (`selected`/`missing`/`rejected` from the join; a missing or rejected join result keeps its detail and, for missing, the layer-2 `hindsight_audit` reason code and cause; `error` for a domain failure of this one item, with the exception class in `detail` and the message, so one unauditable item does not abort the others and failed results stay visible, [G p.12]);
- `pit`: value, version, accession, form, acceptance instant, `published_at`, `available_at` of the row the join selected (or null with the reason);
- `latest`: value, version, accession, form, acceptance instant, `available_at` of the highest version in the data (the value a naive "latest" query would return);
- `pit_is_latest_version`, `pit_value_equals_latest_value` and `latest_available_after_decision` (look-ahead exposure of the naive query);
- `versions`: every version row's evidence and `available_at`;
- `facts`: the full evidence list of section 4.4;
- `snapshot_ids` (submissions, shards, companyfacts) and the guidance snapshot id.

The selection runs through the WP7 join, not through new selection code: the same `available_at <= d` rule, the same version recency rule (P5, ties reject visibly), the same missing reason `unknown`. `filing_audit_json(rows)` renders canonical JSON (sorted keys, `Decimal` as exact text, instants as UTC `Z`).

### 4.6 Acquisition and HTTP

- `acquire_fair_access_policy(store, client, adapter_commit, now)`: GET the guidance URL (allowed host `www.sec.gov`), parse, ingest the snapshot (coverage note carries the verbatim rate sentence and User-Agent lines), return `FairAccessPolicy`. It uses a bootstrap client at 1 request per second (the repo's D24 default `min_interval_s=1.0`).
- `build_sec_client(user_agent, policy, requests_per_second, ...)`: `choose_min_interval_s` requires `0 < requests_per_second` and `floor(requests_per_second) + 1 <= stated maximum` (the starts of requests spaced `1/r` seconds apart put at most `floor(r) + 1` requests into a closed one-second window), else `ValueError`. The default is the ENGINEERING default of 4 requests per second (`min_interval_s = 0.25`), 40 percent of the stated 10. The chosen value is logged (`aiquant.adapters.sec_edgar`, INFO: stated text, chosen rate, interval, policy snapshot id) and recorded in every `sec` snapshot coverage note. Other HTTP settings are the D24 defaults, except `max_attempts`, which stays 5 with 1 s doubling backoff capped at 30 s.
- Retry on 429/5xx/transport errors with the shared backoff, `Retry-After` honoured in integer seconds (shared code). Redirect hops are not counted by the shared rate limiter (`http.py` is outside this WP); the only SEC URL known to redirect is the guidance page, one extra back-to-back request, far below the stated maximum, and the JSON APIs were observed not to redirect.
- The User-Agent is read only from the environment variable `SEC_USER_AGENT` by the CLI (not from a command-line flag, so it is not in process listings or shell history). It is required: unset, blank or control characters is refused before any network access (`HttpClientConfig` validation and an explicit CLI exit 2).

### 4.7 CLI

`python -m aiquant.adapters.sec_edgar --cik 0000320193 --taxonomy us-gaap --tag StockholdersEquity --unit USD --period-end 2023-09-30 [--period-start YYYY-MM-DD] --decision-utc 2023-10-31T20:00:00Z --decision-utc ... --availability {filing-date|acceptance} [--facts-source companyfacts|companyconcept] [--registry data/registry.sqlite] [--raw-root data/raw] [--out audit.json] [--allow-dirty]`. `--availability acceptance` takes no further option: `--operational-delay-hours` and `--decision-schedule` were removed (D60) and are rejected by the argument parser (exit 2, "unrecognized arguments"). Exit codes: 0 success, 1 failure, 2 usage or missing/blank `SEC_USER_AGENT` or refused commit. The User-Agent is never printed, logged, put in an exception, a manifest, a snapshot or a report.

## 5. Behaviour on the worked example ([G p.6])

An annual period ends 31 December; the original filing is accepted 20 February and reports 100; an amendment accepted 15 August reports 80. The synthetic fixture reproduces this in SEC's real schema (fictional issuer): the audit with decision 2024-06-28 close returns 100 (accession of the original) while `latest` is 80 (accession of the 10-K/A), `pit_is_latest_version = false`, `pit_value_equals_latest_value = false`, `latest_available_after_decision = true`; the audit with decision 2024-09-30 close returns 80. A later 10-Q that re-reports 100 and a later 10-K that re-reports 80 appear as `republication_unchanged` evidence and do not create versions.

## 6. Invariants

I1. Every SEC response is stored only through `SnapshotStore.ingest_file`, unchanged; a refreshed response is a new snapshot id.
I2. The User-Agent never appears in a log record, an exception message, a manifest, a registry row or a snapshot (tested with a unique marker, including failure paths).
I3. No request is sent without a User-Agent, to a host outside `data.sec.gov` / `www.sec.gov`, over plain http, or faster than the configured interval; the interval is strictly below the maximum stated on the guidance page that was fetched and parsed in the same session.
I4. Values are exact: `Decimal` from JSON text; no float anywhere in the path.
I5. A decision sees only rows with `available_at <= d` (the WP7 join); the audit never reads a later row for selection. The latest value is reported separately and labelled hindsight.
I6. Availability by acceptance timestamp is the D9 availability of the New York date of acceptance (D60); no numeric operational delay exists on any production path.
I7. Missing is never zero: an absent acceptance timestamp is `None` with reason `unknown`, and a missing PIT value is a `missing` record with the join's detail.
I8. Disagreeing evidence (form, filing date vs acceptance date, conflicting values, a response for another CIK) fails visibly; nothing is guessed.
I9. Retries are bounded; no sleep or retry exists in tests (fake clock only).

## 7. Failure modes

| Situation | Behaviour |
|---|---|
| `SEC_USER_AGENT` unset/blank/with control characters | CLI exit 2 before any network use; `HttpClientConfig` raises `ValueError`/`TypeError` |
| guidance page lacks (or has two different) "Current max request rate" sentences, or lacks the User-Agent block | `ParseError`; no data-host request |
| chosen rate at or above the stated maximum | `ValueError` from `choose_min_interval_s` |
| invalid CIK, taxonomy, tag, unit or shard name | `ValueError` before any request |
| 404/other 4xx; 429/5xx/transport after the last attempt; redirect to a foreign host; oversize; deadline | `HttpStatusError`; `RetryExhaustedError`; `RedirectRefusedError`; `ResponseTooLargeError`; `DeadlineExceededError` (shared client) |
| malformed JSON, wrong top-level type, missing key, bad date/accession/value type, NaN, response for another CIK | `ParseError` (raw bytes still ingested with a failed note) |
| unit not present for the tag; tag not present | `ConceptNotFoundError` |
| no fact for the period; duration without `period_start` | `PeriodNotFoundError`; `PeriodStartRequiredError` |
| no 10-K filing with `reportDate == period_end` among the fact accessions | `FiscalPeriodNotVerifiedError` |
| conflicting values in one accession/period; form or filing-date disagreement with submissions | `ConflictingFactsError`; `EvidenceInconsistentError` |
| any of the domain errors above, met while auditing one request | `filing_audit` returns an `error` row for that request (class name in `detail`); the other requests are still audited; `TypeError`/`ValueError` for programming errors still raise |
| acceptance path and an accession without a precise timestamp (absent from the submissions loaded, empty or placeholder midnight) | `AcceptanceNotFoundError` |
| calendar bounds exceeded when deriving `available_at` | `CalendarBoundsError` (from WP2, propagated) |
| join result `rejected` (tie, ordinal contradiction) | the audit row has status `rejected` with the code and message (fail visibly, the audit does not retry another rule) |

## 8. Security checklist (fullstack-guardian `security-checklist.md`; authN/authZ and output-encoding items for web UIs are N/A)

- Secrets: the User-Agent is the only secret-like value. Source: environment variable only; it is passed to `HttpClientConfig` and from there to the `httpx` default header; none of the adapter log lines include headers (shared client logs `safe_url` only; `httpx`/`httpcore` pinned to WARNING). Exceptions raised by the shared client carry `safe_url` and the class name only (`from None`). The new code never formats `user_agent` into any string. The snapshot URL has no userinfo or query (the `ingest_file` screen also checks).
- Input validation: every externally controlled string that reaches a URL (CIK, taxonomy, tag, shard name from a server response) is matched against an anchored whitelist regex before use; the shard name from the JSON is validated before it becomes a URL (a hostile or corrupted `filings.files` cannot redirect the fetch to another path or host; host is fixed by the allow-list anyway).
- SSRF/redirect: per-call host allow-list, https only, hop checks (shared client). No URL is ever taken from response content except a validated shard file name appended to a fixed prefix.
- Resource limits: shared 256 MiB response cap and 600 s deadline (D24); JSON depth errors (`RecursionError`) are mapped to `ParseError`; a bounded number of requests per audit (policy page, one submissions, at most the shards covering the audited filing dates, one facts/concept per CIK).
- Injection: SQL is only in the shared registry (parameterized). No shell, no `eval`, no dynamic import. The Makefile target passes the User-Agent through the environment of one recipe line, never on a command line.
- Data minimization: only the narrow sample's snapshots and rows; nothing under `data/` is committed (`data/` is gitignored); the report prints accessions, forms, timestamps and values, no personal data.
- Logging/audit: security-relevant events (rate chosen, policy snapshot, refusal) are logged without secrets.

## 9. Choices not fixed by [G] or the plan (to be logged; each is changeable in one place)

1. Chosen request rate: 4 requests per second, an ENGINEERING default (40 percent of the stated 10), validated against the maximum parsed from the guidance page at run time. Not a research threshold.
2. `acceptanceDateTime` offset-bearing values are UTC as written (finding 2.2); only zone-less values are read as New York time. A placeholder midnight is "no precise timestamp".
3. Fiscal-period identity is `period_end` (plus explicit `period_start` for durations), not `fy`/`fp`; instants carry `period_start = period_end`; verification of "annual" is a `10-K*` filing with `reportDate == period_end`.
4. Only `10-K*` and `10-Q*` filings become versions; 8-K and other forms are evidence only. The `10-Q` filings only matter when they change a value or are the sole carriers.
5. Versions are created only at change points (the first admitted filing, and every later filing whose value differs from the previous version). Equal-valued comparatives and equal-valued amendments are `republication_unchanged` evidence. Status `amendment` also covers a later, non-/A filing that changes the value (a restatement, for example a 10-Q that first discloses a restated prior year-end); `original` is only the first publication. Reason: avoids unorderable same-day ties for the date-only join without changing any selectable value.
6. `concept` is `{taxonomy}:{tag}`; `entity` is `CIK{cik10}`; `row_id` format of 4.4 item 10.
7. `ingested_at` of every row = the companyfacts snapshot `fetched_at`.
8. `filing_audit` selects with `Panel.PIT` and `PeriodRule(calendar_year=period_end.year, max_age_months=None)`: the audit tests the join for one explicitly named period, so no staleness rule is applied.
9. The illustrative `month_end_close` schedule exists only as an example for tests and is not part of any availability rule; the project's real decision schedule is a WP8 input and is applied by the as-of join, not by this adapter (D60).
10. `companyconcept` is implemented from the published schema and a synthetic fixture only (not exercised live).

## 10. Acceptance tests and how each is satisfied (all offline: `tests/unit/adapters/test_sec_*.py`, fixtures in `tests/fixtures/synthetic/wp6/`)

| Requirement | Satisfied by | Test |
|---|---|---|
| Rate limiter timing | `build_sec_client` + shared `RateLimiter`, fake clock | `test_sec_edgar.py::test_requests_are_spaced_by_the_configured_interval` (exact sleeps 0.25 s) |
| Chosen rate below the stated maximum; never hard-assumed | `parse_fair_access_page`, `choose_min_interval_s` | `test_sec_policy.py` (stated 10 -> 0.25; a page stating 4 rejects the default; missing sentence raises; two different sentences raise; verbatim text kept; rate logged) |
| Backoff on 429/5xx | shared `HttpClient` | `test_sec_edgar.py::test_backoff_on_429_and_5xx_follows_the_shared_schedule` (recorded delays 7 from Retry-After, then 2; exhaustion 1, 2, 4, 8) |
| Refuses without User-Agent | `HttpClientConfig`, CLI | `test_sec_edgar.py::test_cli_refuses_without_a_user_agent_before_any_network_access`, `test_the_session_refuses_a_blank_or_unsafe_user_agent_before_any_request`, `test_build_sec_client_requires_a_user_agent` |
| User-Agent never in logs/manifests/exceptions | no formatting of the agent; shared client hygiene | `test_user_agent_never_appears_in_logs_exceptions_manifests_or_registry` (unique marker; caplog at DEBUG; 404, 5xx exhaustion, parse failure; manifest.json, registry file bytes and snapshot bytes searched) |
| ET -> UTC across DST | `parse_acceptance_datetime` | `test_sec_parse.py` (EST winter, EDT summer, 2024-03-10 and 2024-11-03 transition days, nonexistent and ambiguous local times, `Z` kept, placeholder midnight) |
| Malformed JSON -> ParseError | all parsers | `test_sec_parse.py` (truncated, wrong type, missing key, NaN, bad date, bad accession, string/bool value, other CIK) |
| Original 10-K and later 10-K/A for the same period | `build_statement_versions` | `test_sec_versions.py` (versions 1 original / 2 amendment, comparatives collapsed, `validate_dataset`) |
| Amendment selection by decision date (June -> original, after amendment -> amended) | WP7 `as_of_join_one` via `filing_audit` | `test_sec_versions.py` and `test_sec_edgar.py` end to end through `MockTransport`, both availability paths |
| Values exact | `parse_float=Decimal` | `test_sec_parse.py` (a 19-digit integer and `0.10` keep every digit and the trailing zero) |
| Required availability policy; no numeric parameter (D60) | signature, no defaults; parameterless policy | `test_sec_versions.py::test_availability_is_required`, `test_acceptance_policy_takes_no_number_and_no_schedule`; `test_sec_edgar.py::test_cli_rejects_the_removed_operational_delay_and_schedule_options`, `test_cli_help_does_not_offer_an_operational_delay` |
| Acceptance availability = D9 of the New York acceptance date (D60), equal to the D34 floor | `_acceptance_clocks` -> `aiquant.pit.filing_date_availability` | `test_sec_versions.py::test_acceptance_availability_is_d9_of_the_new_york_acceptance_date` (23:59:59 vs 00:00:00 across the 2024-03-10 and 2024-11-03 DST changes, Friday before Memorial Day / MLK Day, after the close, Saturday), `test_the_midnight_boundary_moves_availability_by_one_session`, `test_adapter_rows_meet_the_d34_floor_with_equality`, `test_adapter_rows_of_the_fixture_filings_meet_the_floor_with_equality`; `test_sec_edgar.py::test_the_acceptance_path_audit_uses_the_d9_availability_of_the_acceptance_date` |
| Snapshot rules (new snapshot for changed bytes; source `sec`; no UA) | `ingest_file` | `test_sec_edgar.py` |
| One unauditable item does not abort the others | `error` rows | `test_sec_edgar.py::test_an_item_that_cannot_be_audited_is_an_error_row_not_an_abort` |
| Same-day restating 10-Q and equal-value 10-K/A do not tie | change-point versions | `test_sec_versions.py::test_a_same_day_restated_10q_and_equal_value_10ka_do_not_tie_in_the_join` |
| Live smoke check | `make acquire-sec` run once | reported in the hand-off, not a test (network) |
