# WP8 design: universe, liquid diagnostic screen, security-type classification, calibration spec v1
> Status note (2026-10-11): the frozen equity spec is now `FROZEN_v2` (D79/D81; `specs/calibration_spec.yaml` v2, the loader refuses any other status). References to `FROZEN_v1` below describe the v1 era and are kept as history.


Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective: N/A (no UI); Backend and Security perspectives apply.
Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, pages 5, 7, 8, 9, 10, 11, 12 read in full. Plan = `docs/plan_phase0a.md` WP8. Conventions = `specs/wp8_conventions.md` (APPROVED v1, D59). Decisions D9, D31-D33, D37, D38, D41-D59 (`docs/decision_log.md`), exceptions E1-E3, `specs/wp4_design.md` (3.3, 3.5, 4.5, 4.8), `specs/wp9_conventions.md`, `specs/wp10_conventions.md`, `specs/wp3_conventions.md` (C05, C10, C17).
Traceability rows served: H03, H04, H05, H06, H07, H08, H09, H11, H12, H13, H14, H15, H18, H19, H20, H21, H35 (and the P-W1..P-W7 register).
No research threshold is introduced. Every numeric value of the code and of `specs/calibration_spec.yaml` cites a [G] page or a decision ID.

## 1. Scope

In scope:

1. `equity/universe.py`: base universe `U` per month-end decision date (D54, D59 U9: type, identifier and listing conditions DEFINE `U` and are published separately), the WP8 screens in the P-W4 order (price on the rebuilt raw close, window coverage, trailing median), all failing reasons listed with a primary reason, exact `fraction_excluded`, incidence counts, bank/insurer accounting flags, the 100/20 preview. Pure functions on typed inputs, exact `Fraction` arithmetic for every eligibility decision (D53 principle).
2. `adapters/sec_submissions.py` + `equity/security_types.py` (D57): SEC submissions JSON per CIK (plus the older-filings shards), through the existing `HttpClient`, the SEC fair-access rate (`sec_policy`), the identifying-User-Agent guard and immutable raw snapshots with registry rows; classification as of a decision date.
3. `audit/universe_counts.py`: the real-data run (counts only, no returns, no performance): `reports/wp8/universe_counts.{json,md}` and gitignored detail under `data/reports/wp8/`.
4. `audit/dividend_basis.py` (WP9 review S5): is `Dividend` on the same split basis as `Close`?
5. `equity/calibration.py` + `specs/calibration_spec.yaml` v1 with a canonical SHA-256 (plan: "The spec hash is stored in every run").
6. Tests: `tests/integration/test_wp8_fixtures.py` (manifest guard, every fixture value on exact fractions, mutation references shown to differ), `tests/unit/equity/test_universe*.py`, `test_security_types.py`, `test_calibration.py`, `tests/unit/audit/test_universe_counts.py`, `test_dividend_basis.py`, `tests/unit/adapters/test_sec_submissions.py`.

Out of scope (W16 of the conventions): signals and history rules (WP9/WP10), weights, execution and costs, value weights (E3), accounting recipes beyond the bank/insurer flag, the action on carried positions when a rebalance is unavailable (wp9 U1), the per-factor eligible counts of D59 U10 (they need WP9/WP10 signals; this run publishes the post-WP8-screen count and a labelled preview of the 100/20 rule on it).

## 2. Module map and dependency direction

| Module | Contents | Depends on |
|---|---|---|
| `equity/universe.py` | `SessionQuote`, `PriceEvidence`, `PriceScreen`, `DollarVolumeScreen`, `SecurityMonthInput`, `SecurityRecord`, `MonthUniverse`; `price_screen`, `dollar_volume_screen`, `build_month`, `window_from_rows`, `decision_window`, `rebalance_preview`; code constants | `aiquant.calendar.nyse`, `aiquant.equity.liquidity` (`TRAILING_SESSIONS`), `aiquant.equity.corporate_actions` (`CENT_HALF_WIDTH_USD`, `PRICE_SCREEN_MINIMUM_USD`, status names), `aiquant.factors.portfolios` (`leg_size`, `MIN_*`; read only), `aiquant.storage.reasons` |
| `equity/security_types.py` | `SecProfile`, `AnnualFilings`, `SecurityTypeDecision`, `classify_security_type`, `parse_company_profile`, code constants | `adapters.sec_parse` (filing records), `aiquant.storage.reasons` |
| `adapters/sec_submissions.py` | `SubmissionsFetchPlan`, `fetch_submissions`, `load_profiles`, index file contract, CLI | `adapters.sec_edgar` (`open_sec_session`, `submissions_url`, `shard_url`, `require_identifying_user_agent`; imported, not edited), `adapters.sec_parse`, `aiquant.storage.snapshot`, `aiquant.registry` |
| `equity/calibration.py` | `load_calibration_spec`, `CalibrationSpec`, `canonical_json`, `spec_hash`, leaf walker | `yaml`, `hashlib` |
| `audit/dividend_basis.py` | per-event implied dividend interval vs `Dividend` on the Close basis and on the raw basis | `equity.corporate_actions` |
| `audit/universe_counts.py` | loads the normalized releases (latest WP4 release), runs the months, writes the reports | all of the above |

Nothing imports `src/aiquant/pit/`, `src/aiquant/factors/` (except the three read-only constants), or `adapters/sec_edgar.py` internals beyond its public session functions.

## 3. Data contracts

### 3.1 Universe inputs (per security and decision date `d`)

* `SessionQuote(close_usd: Fraction | None, volume_shares: int | None, missing_reason: str | None, missing_detail: str | None)`: a row of the daily file. `close_usd is None` means a missing quote (zero-OHLC row, W10) with a [G p.7] reason code; a usable quote has a `Fraction` close (`Fraction(Decimal(repr(float)))`, the vendor's decimal string, D53) and an integer volume (0 allowed: genuine 0 dollar volume).
* `window`: exactly 60 entries (`TRAILING_SESSIONS`), session order, last entry = session `d`; `None` = no row at all for that session. The window is the only market data a month function can see: rows dated after `d` or before the window cannot be passed in (structural no-look-ahead). `window_from_rows(rows_by_session, sessions)` builds it by key lookup and ignores everything else.
* `first_row_session: date | None`: the first row of the security; a value after `d`, or `None`, both mean "no row on or before `d`" (the function never uses the later date).
* `history_start_session: date | None` (month parameter): the first session of the export; absent sessions before it are left-censored: reason `unknown`, detail `before_export_start` (not `pre_listing`: the file cannot show that the name was unlisted; spec note A4).
* `PriceEvidence(close_usd, cumulative_factor, raw_close_status, missing_reason, missing_detail)`: built from `corporate_actions.reconstruct_raw_close` (the single implementation of D41/D45: factors of accepted splits strictly after `d`, undated post-export factor, unsupported events before `d` do not matter, rows before an unsupported event or any row of a not-assessable security are unsupported). The universe code recomputes raw close and band EXACTLY from `close_usd` and the integer factor; it never reads the float `raw_close` column.
* `type_exclusion: str | None` (B1 code or `None` = ordinary common), `identifier_exclusion: str | None` (B2, the WP4 `ExclusionReason` value; `exclusion_reason`, the primary), `financial_class: 'bank' | 'insurer' | None`.

### 3.2 Universe outputs

`SecurityRecord`: `security_id`, `in_universe`, `base_exclusion_reason` (first failing of B1, B2, B3), `all_failing_base_conditions` (in that order), `base_exclusion_data_reason` (`{reason_code, detail}` for B3), `price` (`PriceScreen`), `dollar_volume` (`DollarVolumeScreen`), `failing_reasons` (screens in the order price, coverage, median), `primary_reason`, `eligible`, `accounting_recipes` (`{status, reason}`), `flags`.
`PriceScreen`: `raw_close_status`, `cumulative_factor`, `raw_close`, `band`, `band_low`, `band_high` (exact `Fraction` or `None`), `status` in {`pass`, `fail`, `straddles`, `missing`}, `exclusion_code`, `missing` reason.
`DollarVolumeScreen`: `n_usable`, `n_missing`, `dollar_volume_by_session` (`Fraction | None` per session), `status` {`available`, `unavailable`}, `x30`, `x31`, `median`, `passes`, `missing_sessions [{session, reason_code, detail}]`, `exclusion_code`.
`MonthUniverse`: `decision_date`, `window_first_session`, `U`, `N`, `excluded_count`, `fraction_excluded` (`Fraction`, `None` when `U == 0`: undefined is never 0), `primary_reason_breakdown` (sums to `U - N`), `incidence_by_reason`, `base_exclusions_by_reason`, `base_exclusion_ids`, `outside_u` (`[{id, data_reason}]`), `financial_flags_in_U`, `financial_flags_in_N`, `eligible_ids`, `excluded` (`[{id, primary_reason, failing_reasons}]`), `records`. All lists sorted by security id (code-point order), so the result is independent of input order.

### 3.3 Reason-code vocabulary (P-W2, `specs/wp8_conventions.md`)

Type: `security_type_etf` (also the code of an id WITHOUT a CIK, detail `no_cik_etf_or_trust`: the plan name `security_type_etf_or_trust_no_cik` is not used, the P-W2 vocabulary is), `security_type_preferred` (never produced by the SEC classifier, spec note A6), `security_type_fund`, `security_type_unresolved`. ADDED by this work package (not in P-W2; D57 requires the exclusion and gives no code; to be recorded): `security_type_reit` (SIC 6798) and `security_type_foreign` (20-F/40-F filer, or incorporation outside a US state), each with a `detail` string. Identifier: the WP4 names verbatim. Base: `no_quote_on_formation_session` with the data-level reason (`pre_listing`, `terminated`, `no_trade`, `unknown`). Screens: `price_below_min`, `price_unsupported_raw_close`, `price_band_straddles_5usd` (D58: now an EXCLUSION code, not only a flag), `price_split_date_uncertain` (D65, U8: added at the price stage of the P-W4 order, section 11), `dollar_volume_window_incomplete`, `dollar_volume_below_min`. Accounting flags `financial_statement_meaning_bank|insurer`.

### 3.4 SEC submissions (D57)

Raw: one `sec` snapshot per fetched JSON (`CIK##########.json` and every shard `CIK##########-submissions-###.json` listed in `filings.files`), `schema_version = sec-submissions-json-v1`, URL without query, registry row through `SnapshotStore.ingest_file`. Index (`data/work/wp8/sec_submissions_index.json`, gitignored): per CIK `{status: ok|http_404|error:<ExceptionName>, snapshot_id, sha256, shard_snapshot_ids, fetched_at_utc}`, the policy snapshot id and request count; no User-Agent, no secret. A rerun skips CIKs already `ok` (resume) and never refetches.
`SecProfile`: `cik`, `sic: str | None`, `state_of_incorporation: str | None`, `entity_name`, `annual_filings: tuple[(filing_date, form_family)]` sorted, where `form_family` is `10-K` for forms {`10-K`, `10-K405`, `10-KT`} and `foreign` for {`20-F`, `40-F`}. Other forms (10-K/A, 10-Q, 8-K, ...) are ignored: an amendment alone is no evidence of a filed annual report. SIC and `stateOfIncorporation` are the CURRENT SEC values (not point in time): disclosed limitation. The annual-form test uses the dated filing history.

### 3.5 Classification rule of `classify_security_type(cik, profile, d)` (first match wins; the code is the B1 reason)

1. `cik is None` -> `security_type_etf` (detail `no_cik_etf_or_trust`, D57: SPY, QQQ and trusts have no CIK).
2. `profile is None` (fetch failed, 404, unparsable) -> `security_type_unresolved` (detail `sec_record_unavailable`).
3. SIC in {6722, 6726} -> `security_type_fund`; SIC 6798 -> `security_type_reit`.
4. Annual filings strictly BEFORE `d` (D9 NEXT_SESSION_CLOSE: a filing of local day D is usable at the close of the first session strictly after D, so `filing_date < d` for a session `d`): none -> `security_type_unresolved` (detail `no_annual_report_filed_before_decision_date`); the latest annual filing by date is `foreign` -> `security_type_foreign` (detail `files_20f_40f`); latest is `10-K` but another annual family on the same date -> `security_type_unresolved` (detail `annual_form_conflict`).
5. (CHANGED by D62, section 11.) `state_of_incorporation` non-blank: in the 50 state codes, DC or a US territory code (`PR`, `GU`, `VI`, `AS`, `MP`) -> keep (basis `state_of_incorporation`); any other value -> `security_type_foreign` (detail `incorporated_outside_us_state`). Blank: the business-address fallback of section 11 (basis `business_address_fallback`). Before D62, DC and the territories were `security_type_unresolved` (detail `us_district_or_territory_incorporation`, note A1).
6. Otherwise ordinary common (no exclusion).

An SIC that is missing or non-numeric gives `security_type_unresolved` (detail `sic_missing`) AFTER the filing tests (so a clear foreign filer keeps its code).

### 3.6 Calibration spec

`specs/calibration_spec.yaml`: tree of sections; every parameter is a mapping `{value, source, [note]}` where `value` is an int, bool, string or a quoted decimal string (YAML floats are rejected: exactness), `source` a non-empty string naming a `[G p.N]` page or a decision ID (`D..`), or `unresolved: true` entries without a value. `load_calibration_spec` validates the shape, rejects any numeric leaf outside a `{value, source}` pair, and `spec_hash` is the SHA-256 of the canonical JSON (sorted keys, no whitespace, `ensure_ascii`, ints as ints) of the validated tree: independent of YAML key order, comments and quoting style.

## 4. Behaviour

### 4.1 Price screen (`price_screen`)

Exact, from `PriceEvidence`: unsupported status (unsupported pattern or not assessable) -> `status missing`, code `price_unsupported_raw_close`, data-level reason `unknown` (detail from the evidence). Otherwise `raw = close x F`, `band = 1/200 x F`, `low = raw - band`, `high = raw + band`; `pass` iff `low >= 5`; `fail` iff `high < 5`; else `straddles` (code `price_band_straddles_5usd`, D58). A missing quote cannot reach this function (B3).

### 4.2 Dollar-volume screen (`dollar_volume_screen`)

Per window session: usable quote -> `close x volume` exact (a usable quote with volume 0 is a genuine 0); missing quote -> reason from the row; absent row -> `pre_listing`/`before_first_row` if no row exists before that session in the supplied history (`first_row_session is None or >= session`), `unknown`/`before_export_start` if the session precedes `history_start_session`, else `unknown`/`row_absent_interior` (P-W7). `n_usable < 60` -> `unavailable`, no median, code `dollar_volume_window_incomplete` (D48). Else the median of the 60 values is `(x(30) + x(31)) / 2` of the ascending order (exact; integer arithmetic over the common denominator), pass iff `median >= 1,000,000` (H04, equality passes), code `dollar_volume_below_min`. The cross-check against `liquidity.trailing_median_dollar_volume` (`n_usable`, `n_missing`, float median within 1e-9 relative) runs in the real-data audit.

### 4.3 Month assembly (`build_month`)

B1, B2, B3 are evaluated for every security in this order, all failures listed; a member of `U` has none. B3: no row on `d` -> `no_trade`-style data reasons are the row's; no row at all: `pre_listing` if `first_row_session` is `None` or after `d`, else `terminated` (unverified). Members then get the screens price, coverage, median (median not evaluated when coverage fails: not evaluable is not failed), all failures listed, first = primary. `fraction_excluded = Fraction(U - N, U)`. The breakdown by primary reason sums to `U - N` (asserted); incidence counts every failing reason of every member.

### 4.4 Real-data run (`audit/universe_counts.py`)

Inputs: the newest WP4 release of `simfin_company`, `simfin_equity_bar`, `simfin_identifier_map`, `simfin_industry`, `simfin_statement_version` (the ids come from the release manifests and are recorded), the SEC index, the spec hash. Steps: month-end sessions of the price window (`nyse.month_end_sessions`, 2020-11-30 to 2025-09-30: 59 months); split detection and raw-close reconstruction by `corporate_actions` (deterministic); per month the 60-session window per security; type decisions by `classify_security_type(d)`; identifier decisions from the map (primary `exclusion_reason`); bank/insurer flags from the SimFin industry ids {104002 Banks; 104004, 104005, 104006, 104013 Insurance} OR statement-family rows (`income-banks`, `balance-banks`, `income-insurance`, `balance-insurance`) whose `publish_available_at` is on or before the close of `d` (D59 U7); `build_month`; JSON + Markdown with no wall-clock time and sorted keys, so two runs have identical hashes. Output adds per month the count of `U` members whose decision session lies in the date-uncertainty window of an accepted split (flag only; treatment is the UNRESOLVED U8, nothing is decided) and `window_starts_before_export`.

## 5. Invariants

I1. Nothing dated after `d` is read by a month function (structural: the window is the only market input; test: prefix-vs-full equality, property test with `derandomize=True`).
I2. Eligibility is decided on exact numbers (Fractions / integers); float values never decide a threshold.
I3. A missing value is never 0: a zero-OHLC row, an absent row and a missing raw close all carry a reason code; a usable zero-volume quote is the only genuine zero.
I4. `sum(primary_reason_breakdown) == U - N`; `eligible_ids` and every `excluded` id are in `U`; ids outside `U` appear only in `base_exclusions` / `outside_u`.
I5. The result of `build_month` does not depend on the order of the input securities.
I6. The SEC User-Agent never appears in a URL, log line, exception message, manifest, registry row, index, report or test file; `SIMFIN_API_KEY` is never read by WP8 code.
I7. A raw SEC snapshot is never rewritten; a changed response is a new snapshot id; a failed fetch is recorded in the index, not dropped.
I8. The calibration spec hash changes if and only if a value, a source or a key changes (not with comments, key order or quoting).

## 6. Failure modes (raised or recorded, nothing swallowed)

| Case | Behaviour |
|---|---|
| window not exactly 60 sessions, not ascending, last != `d`, duplicate security id, unknown type/identifier/financial code, negative volume, non-Fraction close | `ValueError` / `UniverseInputError` naming the field |
| decision date not a session | `NotASessionError` from `nyse` |
| SEC: User-Agent missing / not identifying | refuse to start (`require_identifying_user_agent`); env var `SEC_USER_AGENT` only |
| SEC: guidance page does not state the limit | `ParseError`, no data request |
| SEC: HTTP 404 for a CIK | recorded `http_404` in the index; the id is classified `security_type_unresolved` |
| SEC: other HTTP/transport failure after the client's bounded retries | recorded `error:<ClassName>`; run continues; non-zero exit at the end |
| SEC: response is not a JSON object / wrong CIK / bad layout | raw bytes kept as a snapshot, index status `error:ParseError`, id unresolved |
| raw reconstruction status unknown to the code | `UniverseInputError` (never guessed) |
| float median disagrees with the exact one beyond 1e-9 relative, or `n_usable` differs from `liquidity` | the real-data run aborts (`InvariantViolation`) |
| calibration spec: float leaf, numeric leaf without `source`, duplicate key, unknown top-level section | `CalibrationSpecError` |

## 7. Acceptance tests of the plan and how each is satisfied

| Plan WP8 test | Satisfied by |
|---|---|
| Each exclusion rule | `test_wp8_fixtures.py` fixtures 01 (types, identifiers, quote), 02 (price: 21 cases), 03 (19 dollar-volume cases), 05 (137 securities x 2 months); unit tests for each rejection path of `security_types`, `universe` |
| Back-adjusted levels never determine eligibility [G p.8] | fixture 02 P11, P12, P13, P14, P16-P20 (mutation references shown to differ); unit test: adjusted close below 5 with a later split is eligible |
| Deterministic tie-breaking | all outputs sorted by id; order-invariance property test (`derandomize=True`); (rank tie-break itself is WP9 D33) |
| The minimum-count rule triggers "unavailable" | `rebalance_preview` on fixture 05 (N = 100 / 99) and 06 (SC1-SC3) |
| Survivor / later-listed names not substituted | fixture 06 (no back-fill; terminated-later name eligible); prefix-vs-full property test |
| The spec hash is stored in every run | `universe_counts.json` carries `calibration_spec_sha256`; `test_calibration.py` pins stability |
| Every numeric leaf of the spec has a source | `test_calibration.py::test_every_numeric_leaf_has_a_source` (walks the real file) |
| Offline adapter | `test_sec_submissions.py` with `httpx.MockTransport` (no network), UA never echoed |
| Mutation references must fail | the integration test applies each named mutation helper and asserts the produced value equals the fixture mutation value AND differs from the correct outcome |

## 8. Security checklist (adapted: no auth surface of our own; the vendor identity is the asset)

| Category | Check | Action |
|---|---|---|
| Secrets | `SEC_USER_AGENT` only from the environment (the Makefile recipe extracts it from the gitignored `.env`, never `source`); never logged/stored; no UA in URLs, manifests, index, reports, tests (tests use the marker `UA_MARKER`-style fictional value and assert it is absent from every artifact) | `acquire-sec-submissions` recipe mirrors `acquire-sec` |
| Input | CIKs validated by `canonical_cik`; shard names validated by `SHARD_NAME_RE`; hosts allow-listed (`data.sec.gov`) per request and redirect | existing `HttpClient` |
| Rate | request rate from the guidance page maximum with the engineering default (4/s); never above | `open_sec_session` |
| Integrity | raw bytes immutable; snapshot ids content addressed; registry rows through `SnapshotStore` | WP1 |
| Output | reports hold counts and codes only: no security-level SEC text, no personal data | `universe_counts` |
| Licence | SEC public data; raw not committed (`data/` is gitignored) | register |

## 9. Spec notes and ambiguities (nothing silently chosen; for the decision log)

* A1. US-state test: `stateOfIncorporation` in the 50 state codes keeps; non-US values are `security_type_foreign`. D57 says "incorporated in a US state". SUPERSEDED by D62: `DC` and the territories now count as US (they were `security_type_unresolved`), and a record without a state of incorporation is classified by its business address (section 11).
* A2. `security_type_reit` and `security_type_foreign` are new codes beyond P-W2; the plan name `security_type_etf_or_trust_no_cik` is replaced by `security_type_etf` + detail. 10-K family = {10-K, 10-K405, 10-KT}; foreign family = {20-F, 40-F}; the latest annual filing strictly before `d` decides; same-day conflict is unresolved.
* A3. Filing availability uses `filing_date < d` (D9); acceptance timestamps are not used.
* A4. Sessions before the first date of the export are left-censored: data-level reason `unknown`, detail `before_export_start`. The first months of the run therefore have `N = 0` for a data reason, not a market reason (flagged `window_starts_before_export`).
* A5. The WP4 identifier map is built over the whole export (alias and overlap evidence use later dates). Its decisions are an input, so month functions do not read later market data, but the identifier exclusions themselves are not point in time (disclosed limitation, same family as SIC/state).
* A6. A preferred share cannot be identified from SEC company records; `security_type_preferred` is unreachable in production (a same-CIK preferred is caught by the identifier map as `multi_class_unresolved`).
* A7. Bank/insurer flag = SimFin industry (current label) OR statement family with `publish_available_at <= close(d)` (D59 U7).
* A8. The per-factor eligible counts (D59 U10) are not computed here; the 100/20 value published is a labelled preview on the post-screen N.
* A9. The dividend-basis audit and the identifier look-ahead are reported with numbers in the work-package report; U8 (date-uncertain splits) was counted here and is DECIDED by D65 (section 11).

## 10. Implementation notes (added after the build; nothing above was changed)

* `SessionQuote.close_usd` may be `0.00`: 1,216 export rows have `quote_status ok` (Open or High positive) and a Close that rounds to 0.00 (sub-cent prices). They are usable quotes (WP4 definition); the raw close is 0, so the price screen fails them (`price_below_min`) and their dollar volume is a genuine 0. Only a negative close is rejected.
* The bank/insurer statement-family evidence uses the `publish_date` column of `simfin_statement_version` (the v1 release has no `publish_available_at` column): a family row counts at `d` iff its Publish Date is strictly before `d` (D9 filing-date rule).
* `price_screen` reports the canonical missing detail `unsupported_split_pattern` / `splits_not_assessable` (the fixture strings); the finer detail of `reconstruct_raw_close` stays in `PriceEvidence`.
* `MonthUniverse.base_exclusions_by_reason` includes the listing condition (`no_quote_on_formation_session`) like fixture 01; fixture 05 publishes it separately as `outside_U_no_quote_on_formation_session` and the test compares it that way.
* Fixture 01/05 identifier decisions are produced by the production `build_identifier_map` from the fixture pair evidence (the four-way relation of wp4 4.5 is derived from the evidence in `tests/unit/equity/wp8_world.py`; the fixtures' price-row counts are labels, not real series).
* The dividend-basis audit is `python -m aiquant.audit.dividend_basis`; its output is `reports/wp8/dividend_basis_audit.json`.

## 11. Decisions D62-D66 applied (calibration spec v1 frozen)

Added after the user decisions D62-D66; sections 1-10 above are unchanged except for the pointers that say so. Source: `docs/decision_log.md` D62-D66.

### 11.1 D62: security-type fallback and DC / territories

* DC and the US territories `DC`, `PR`, `GU`, `VI`, `AS`, `MP` count as US for the incorporation test (`US_JURISDICTION_CODES` = 50 states + 6 = 56 codes). The code `us_district_or_territory_incorporation` no longer exists.
* Fallback, step 5 of 3.5, only when the SEC record has NO state of incorporation (blank after trimming). It is reached only after the annual-form test: the issuer must have a 10-K-family annual report whose filing date is strictly before `d` (as for every other id) and its latest annual form before `d` must not be 20-F/40-F (20-F precedence: such an issuer is `security_type_foreign`, detail `files_20f_40f`, before the address is read; a same-day conflict stays `security_type_unresolved`).
* The address is `addresses.business.stateOrCountry` of the SAME stored submissions JSON (`SecProfile.business_state_or_country`, parsed by `adapters.sec_submissions.parse_company_profile`; the mailing address is never used). No new network fetch. A missing `addresses` or `business` block, or a null / blank `stateOrCountry`, is "no address"; a block of the wrong type is a `ParseError` (layout deviation).
* Outcome: address code in the 56 US codes -> ordinary common (the SIC test still applies: a missing SIC gives `security_type_unresolved`, detail `sic_missing`; funds and REITs were already excluded by SIC before this step); any other non-blank code (EDGAR country / province codes such as `D0` Bermuda, `E9` Cayman Islands, `A1` Alberta) -> `security_type_foreign`, detail `business_address_outside_us`; no address -> `security_type_unresolved`, detail `state_of_incorporation_and_business_address_missing`.
* Basis: `SecurityTypeDecision.basis` is `state_of_incorporation` or `business_address_fallback` for every decision that reached the state / address test, else `None` (decided earlier by CIK, SIC, filing history or form conflict). It is carried on `SecurityMonthInput.type_basis` and `SecurityRecord.type_basis`; the report counts members of `U` by basis per month (`security_type_basis_in_U`), the outcomes of all ids by basis (`security_type_basis_outcomes_all_ids`), and the detail parquet has a `type_basis` column.
* Disclosed limitation (as D57): the business address is the CURRENT SEC value, not point in time.

### 11.2 D63: unavailable rebalance (recorded in the spec, not built here)

Academic path: the factor return of that month is MISSING (never zero, never carried) and comparisons skip it. Account path: positions are closed at the next session open with costs and held as cash; this is reported as a separate "flat (unavailable)" period outside the labelled portfolio (D52). WP9 owns the implementation; `calibration_spec.yaml` `missing_data.unavailable_rebalance_*` holds the rule.

### 11.3 D64: stale flag and the dollar-volume screen

* `aiquant.equity.close_observations` (`close_observations_from_bars`, `close_observations_from_rows`; `factors/` is not touched) converts normalized `simfin_equity_bar` rows to the WP10 `CloseObservation` inputs: exact closes (`exact_close_observation`, i.e. `exact_from_vendor_float`, D53), the vendor `Dividend` unchanged (WP8 dividend-basis verdict `same_basis_verified`), a zero-OHLC row (`quote_status missing`) is a missing close with the WP4 reason (`no_trade` / `unknown`), an absent session carries `pre_listing` (before the first row), `unknown` before the export start (D65) or `unknown` otherwise ([G p.7]).
* A usable bar with reported `Volume == 0` is `stale` (reason `no_trade`); a null volume gives no flag; staleness is never inferred from equal prices (P-L4). P-L3 then invalidates that return slot and the next (verified end to end against `compute_lowvol` in `tests/unit/equity/test_close_observations.py`).
* WP8 dollar volume: a usable zero-volume session keeps a genuine 0 dollar volume (`close x 0`), counts as 0 in the median and is not a missing session (`dollar_volume_screen`; tests in `test_universe.py`).

### 11.4 D65: readings recorded with the freeze

* U8: a decision session inside the date-uncertainty window of an accepted split (`split_date_uncertain` of `reconstruct_raw_close`; the applied factor is an upper bound) is EXCLUDED with `price_split_date_uncertain` (the raw close cannot be shown to be at least $5; D58 logic). The code is the price-stage code of the P-W4 attribution order (type -> identifier -> listing -> price -> coverage -> median): it replaces the pass / fail / straddles code of that security-month (the later screens are still listed in `failing_reasons`); the name stays in `U`. `PriceScreen.status` is `uncertain`; raw close and band are still reported (upper-bound factor). Unsupported raw closes keep `price_unsupported_raw_close` (the uncertainty flag exists only for `ok` raw closes).
* Vocabulary: `security_type_reit` (SIC 6798) and `security_type_foreign` (20-F/40-F filer, or incorporation / business address outside the US); `security_type_etf` with detail `no_cik_etf_or_trust`.
* Form families: 10-K family = {10-K, 10-K405, 10-KT}, foreign family = {20-F, 40-F}; the latest annual form before `d` decides; a same-day conflict is `security_type_unresolved` (detail `annual_form_conflict`).
* Sessions before the export start have reason `unknown`, detail `before_export_start` (not `pre_listing`).
* A usable `Close` of 0.00 is a quote (raw close 0): it fails the $5 screen (`price_below_min`) and has a genuine 0 dollar volume.
* NYSE special closures are resolved for production: the project calendar has 2001-09-11, 2012-10-29, 2012-10-30, 2018-12-05 and 2025-01-09 as non-sessions (removed from `unresolved`; U13(a) closed).
* Disclosed current-value limitations: SEC SIC, state of incorporation and business address; the SimFin industry label; the whole-export identifier map.
* U-L2 (proceeds of resolved terminal events) stays UNRESOLVED and raises (unreachable on FREE data); it is listed in the spec `unresolved` section.

### 11.5 D66: freeze

`specs/calibration_spec.yaml` `metadata.status` is `FROZEN_v1` (source D66). The `unresolved` section now holds only E2 (reverse-split recovery), E3 (historical market equity), the per-factor eligible counts (WP9/WP10) and U-L2; the items settled by D63-D65 (carried positions, split-date window, stale-flag derivation, special closures) were removed. `aiquant.equity.calibration.load_frozen_calibration_spec` / `require_frozen` raise `CalibrationSpecNotFrozenError` for any other status; `audit.universe_counts.main` loads the spec through it BEFORE touching any data, so a real-data run cannot start on a draft. The canonical SHA-256 is stored in `reports/wp8/universe_counts.json` (`inputs.calibration_spec_sha256`) and pinned in `tests/unit/equity/test_calibration.py` (any change needs a new spec version and a written reason, D66).
