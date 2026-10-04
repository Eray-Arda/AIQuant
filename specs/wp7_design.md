# WP7 design: point-in-time statement-version join (Gate A2)

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective: N/A (no UI, no network, no endpoints). Backend and Security perspectives apply.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, pages 6, 7, 11, 27, 35 read (printed page = PDF index). Plan = `docs/plan_phase0a.md` (section 1, WP7, section 6). Conventions = `specs/wp7_conventions.md` (APPROVED v1; W01-W11, P1-P11; user sign-off D28-D30). Oracle = `tests/fixtures/hand/wp7/` (never edited by this WP). Decisions used: D9, D10, D12, D13, D28, D29, D30.

Where [G] and the conventions are silent this file says so, and the choice is listed in section 9. Nothing here sets a default for the operational delay (H19 UNRESOLVED) or for the decision schedule.

## 1. Scope

In scope (`src/aiquant/pit/`):

1. A typed, validated `StatementVersion` record (W01, P1-P3, P10) and dataset validation (unique key, unique `row_id`).
2. Availability derivation helpers (W02, P2): filing date only (D9, `NEXT_SESSION_CLOSE`), acceptance timestamp plus an explicit delay and an explicit decision schedule (D12, no defaults), and the reconstruction stand-in.
3. `as_of_join` (W03-W07, P4-P6, P9, P11): three steps in the order of [G p.6]; PIT panel and exploratory panel (`exclude_from_PIT_claim`); decision-time missing results (reason `unknown` plus a detail code); rejections `AMBIGUOUS_VERSION_ORDER`, `VERSION_ORDER_INCONSISTENT`, `SNAPSHOT_CONTENT_MISMATCH`.
4. `hindsight_audit` (W06 layer 2): the only place that may read rows with `available_at > d`; reporting only.
5. Period selection (W08, P7, D29): `PeriodRule`, `june_formation_rule` (`NOT_A_JUNE_DECISION`, `UNSUPPORTED_OFFSET`), the 18-month staleness predicate, no fallback to an earlier fiscal year.
6. A snapshot-content registry (P11, W10 invariant 2): one snapshot id resolves to one immutable row set.

Out of scope (W11): quarterly periods, mixed units, mergers, comparable durations, the same-period screen across concepts, the real decision schedule, the operational delay value, the whole-pipeline prefix test of [G p.27] (WP9-WP11), obtaining original vintages (WP6 / data purchase), DuckDB/Parquet persistence of `statement_version` (WP4/WP1 release).

## 2. Module map

| Module | Contents |
|---|---|
| `pit/model.py` | Enums `VintageStatus`, `PublishedAtPrecision`, `Panel`, `JoinStatus`, `MissingDetail`, `Route`, `RejectionCode`, `HindsightCause`; `FiscalPeriod`, `StatementVersion`; `validate_dataset`; errors `StatementVersionSchemaError`, `JoinRejectedError`. |
| `pit/availability.py` | `published_at_from_filing_date`, `event_time_from_period_end`, `derive_clocks_from_filing_date`, `derive_clocks_from_acceptance_timestamp`, `derive_clocks_reconstructed`, dataclass `DerivedClocks`. |
| `pit/periods.py` | `PeriodRule`, `shift_months`, `local_date_new_york`, `staleness_cutoff`, `is_stale`, `june_formation_rule`. |
| `pit/snapshots.py` | `content_digest`, `SnapshotContentRegistry`, `snapshot_id_from_manifest`, errors. |
| `pit/statement_versions.py` | `Query`, `JoinResult`, `HindsightAudit`, `as_of_join`, `as_of_join_one`, `june_formation_join`, `hindsight_audit`. Re-exports the public API. |
| `pit/__init__.py` | Docstring and re-exports. |

Dependency direction: `pit` imports `aiquant.clocks`, `aiquant.calendar.nyse` (through `clocks`), `aiquant.storage.reasons` and `aiquant.storage.catalog` (only `RunManifest`, for `snapshot_id_from_manifest`). No other package imports `pit`. No global mutable state: the registry is an explicit object passed in.

## 3. Data contracts

### 3.1 `StatementVersion` (frozen dataclass; W01)

| Field | Type | Rule |
|---|---|---|
| `row_id` | `str` | non-empty; unique inside a dataset; not part of the key (fixture-local handle; production code supplies its own stable handle) |
| `entity`, `concept`, `units` | `str` | non-empty |
| `period` | `str` | P1: exactly `"<fiscal_period.type>:<period_end ISO>"` |
| `version` | `int` | `>= 1`, not a `bool` (P1) |
| `value` | `Decimal` | finite; a binary `float` is rejected, never converted (W01, [G p.7] "decimals or checked precision") |
| `form`, `accession` | `str \| None` | `None` only together with a `MissingReason` in `form_missing_reason` / `accession_missing_reason` (P10); a present value must not carry a reason |
| `fiscal_period` | `FiscalPeriod(type, period_start, period_end)` | `type` non-empty without `:`; `period_start <= period_end`; plain `date` |
| `vintage_status` | `VintageStatus` | `original`, `amendment`, `restated_unknown_vintage` (P3); `is_verified` is true for the first two |
| `event_time`, `published_at`, `available_at`, `ingested_at` | tz-aware UTC `datetime` | validated through `aiquant.clocks.ObservationClocks` (I1, I2, D10): `available_at >= published_at`, `available_at >= event_time`; `published_at >= event_time` is not required |
| `published_at_precision` | `PublishedAtPrecision` | `instant`, `date`, `reconstructed` (P2) |

Row-level failures raise `StatementVersionSchemaError` (a `ValueError`) at construction: a bad row makes the dataset invalid, it is never a decision outcome (W01). Dataset-level: `validate_dataset(rows)` rejects duplicate keys `(entity, period, concept, version)` and duplicate `row_id`s; it is called at load/registration, never inside the decision-time join (it would read rows that are not yet available).

### 3.2 Query and result

`Query(entity, concept)`. `JoinResult` (frozen) is one record per `(query, d, panel, period_rule)` (W07):

* common: `snapshot_id: str | None`, `decision_utc`, `entity`, `concept`, `panel`, `period_rule`, `status` (`selected` / `missing` / `rejected`), `step1_row_ids: frozenset[str]`, `step2: tuple[(period, version | None), ...] | None` sorted by period (`None` only for `rejected`; a `None` version marks a non-chosen period whose group is defective, see 5.3).
* `selected`: `period`, `version`, `value: Decimal`, `row_id`, `exclude_from_pit_claim: bool | None` (exploratory panel: `True` iff the selected row is `restated_unknown_vintage`; `None` = not applicable on the PIT panel).
* `missing`: `reason_code` (always `MissingReason.UNKNOWN` at decision time, P6 layer 1), `detail: MissingDetail`, `route: Route | None` (`exploratory_panel_only` with `UNVERIFIED_VINTAGE_ONLY`); `value` is `None` (never zero).
* `rejected`: `error_code: RejectionCode`, `message` (names entity, concept, period and the colliding versions, or the snapshot id), `error_period`, `error_versions`.

`__post_init__` enforces the field combinations per status, so an impossible record cannot exist.

`JoinRejectedError(ValueError)` carries a code; `JoinResult.raise_if_rejected()` converts a `rejected` record into it for callers that want P9 "raises" semantics. The join itself returns the record (W07 lists `rejected` as a status; the fixtures compare it). It never returns a missing value or an older version in place of a rejection.

### 3.3 `HindsightAudit` (layer 2, W06)

`HindsightAudit(reason_code: MissingReason, cause: HindsightCause)`. `late_publication` / `LATE_PUBLICATION_AFTER_DECISION` iff the full dataset has a verified FY row for the same `(entity, concept)` ending in the required calendar year with `available_at > d`; otherwise `unknown` / `NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET`; if the `(entity, concept)` has no row at all, `unknown` / `NO_ROW_IN_DATASET`. Defined only for `missing` PIT-panel results.

## 4. Behaviour

### 4.1 Availability (W02, P2, D9, D12)

* `derive_clocks_from_filing_date(filing_date_local)`: `available_at = available_from_filing_date(date, "America/New_York", availability_instant=NEXT_SESSION_CLOSE)`; `published_at` = New York midnight starting that date, in UTC, precision `date` (P2).
* `derive_clocks_from_acceptance_timestamp(accepted_at_utc, *, operational_delay, decision_schedule)`: `available_from_acceptance_timestamp`; `published_at = accepted_at_utc`, precision `instant`. `operational_delay` and `decision_schedule` are keyword-only and required: there is no default (H19).
* `derive_clocks_reconstructed(lag_date_local)`: the lag date plays the role of the filing date for the D9 rule; `published_at = available_at`, precision `reconstructed` (P2). The lag itself is a caller input, never a default ([G p.6] "disclosed conservative lag").
* `event_time_from_period_end(period_end)`: 00:00:00Z of the next calendar day (P2).

### 4.2 The join (W03; [G p.6])

`as_of_join(rows, decision_utc, snapshot_id, *, queries, panel, period_rule, registry=None)` returns one `JoinResult` per query; `as_of_join_one` is the single-query form; `june_formation_join(..., offset)` derives the rule from `d` and returns `rejected` records (`NOT_A_JUNE_DECISION`, `UNSUPPORTED_OFFSET`) when the rule is undefined.

Order of operations, structurally enforced (filter first, then select):

1. `visible = [r for r in rows if r.available_at <= d]` is the first and only pass over the unfiltered rows, and it reads `available_at` only. Everything after receives `visible`; no later function is given the unfiltered sequence. Equality counts as available (wp2 4.5). For the PIT panel the candidate set is `visible` restricted to verified vintages; unverified visible rows are kept aside only for the `UNVERIFIED_VINTAGE_ONLY` detail (W08.3.1), which is still computed from rows with `available_at <= d`.
2. Group the candidates by `(entity, concept, period)`. Resolve each group to its most recent version (P5): version-ordinal consistency first (`VERSION_ORDER_INCONSISTENT`), then the greatest `published_at`; a tie with the top row (same instant, or same New York local date where either row has precision `date`) is `AMBIGUOUS_VERSION_ORDER`; equal values do not rescue a tie. A group is either a row or a defect. Nothing is chosen across periods in this step.
3. From the step-2 groups of one `(entity, concept)`: FY groups whose `period_end` falls in `period_rule.calendar_year`; if several, the latest `period_end`. A defect in that chosen group rejects the query (P5.5); a defect in any other group is ignored. A stale chosen group (`period_end < cutoff`, P7) gives `STALE_OVER_MAX_AGE`. If there is no candidate, the missing detail is the first applying of `UNVERIFIED_VINTAGE_ONLY` (PIT only), `NO_VISIBLE_ROWS`, `STALE_OVER_MAX_AGE` (latest FY period over the age limit), `NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR` (W08.3). There is no fallback to an earlier fiscal year (D29).

Concepts never interact (grouping key includes the concept).

### 4.3 Snapshots (P11, W10 invariant 2)

`SnapshotContentRegistry.register(snapshot_id, rows)` stores SHA-256 over a canonical JSON of the dataset (rows sorted by key, every field, `Decimal` as text, instants as ISO `Z` text). Registering the same id with different content raises `SnapshotContentMismatchError(code=SNAPSHOT_CONTENT_MISMATCH)`; the same id with the same content is idempotent. When `registry` is passed to the join, the rows are verified first; a mismatch yields `rejected` / `SNAPSHOT_CONTENT_MISMATCH` for every query (message contains the snapshot id), an unregistered id raises `UnknownSnapshotError`. Appending rows therefore requires a new snapshot id, and the old id keeps resolving to the old rows. `snapshot_id_from_manifest(manifest, logical_name)` reads the exact id from a WP1 `RunManifest`. The digest covers all rows, including future ones: that is the point of a snapshot id and is why this check is outside invariant 1.

## 5. Invariants

| ID | Invariant | Where enforced |
|---|---|---|
| I-A | The decision-time path never reads any field except `available_at` of a row with `available_at > d` | single filter pass; spy test (accessed attribute set of future rows) |
| I-B | `ingested_at` is never read by the join | not referenced in `statement_versions.py`; P2 perturbation test |
| I-C | Missing is never zero: `value is None` for `missing` and `rejected`; `reason_code` is a `MissingReason` | `JoinResult.__post_init__` |
| I-D | Rows with `restated_unknown_vintage` never appear in a PIT result (not as value, not in `step1_row_ids`, not blocking an older verified row) | step 1 filter; fixture 01 D/E/F |
| I-E | Layer-1 results at every decision `<= d` are identical for datasets that differ only in rows published after `d` | prefix-vs-full tests, hypothesis property |
| I-F | A snapshot id resolves to exactly one row set | registry |

### 5.3 Defective non-chosen groups

A group that cannot be resolved (tie or inconsistency) but is not the chosen period shows up in `step2` with version `None`. [W07] defines `step2` as `period -> version`; `None` is the only honest value for an undecidable group and it does not touch the selection.

## 6. Failure modes

| Failure | Handling |
|---|---|
| naive / non-UTC clock, `available_at < published_at` or `< event_time`, float value, NaN, bad vintage/precision, period key disagreeing with `fiscal_period`, `form`/`accession` null without reason | `StatementVersionSchemaError` at construction |
| duplicate key / duplicate `row_id` in a dataset | `StatementVersionSchemaError` from `validate_dataset`; inside the join, two eligible rows with the same `(group, version)` raise the same error (data defect that load-time validation should have caught) |
| tie / inconsistent ordinals in the chosen group | `rejected` record (`AMBIGUOUS_VERSION_ORDER`, `VERSION_ORDER_INCONSISTENT`), message names entity, concept, period, versions |
| June rule outside June / offset not 1 or 2 | `PeriodRuleError(code)`; `june_formation_join` returns `rejected` records |
| snapshot id with different content | `rejected` / `SNAPSHOT_CONTENT_MISMATCH` |
| unregistered snapshot id with a registry | `UnknownSnapshotError` |
| naive decision instant | `ValueError` |
| required value absent | `missing`, reason `unknown`, detail from the cascade; never `0` |
| dataset of only unverified rows | only `missing` PIT results (a data limitation, W04; reported at Gate A, not an error) |

## 7. Security checklist (backend/data perspective)

* Auth/authz, rate limiting, CORS, XSS, SQL: N/A (pure library, no I/O, no SQL, no network).
* Input validation: all inputs are typed and validated at construction; no coercion of floats, naive datetimes or unknown enums; YAML loading in tests uses `yaml.safe_load` only.
* No secrets, no `data/` access, no logging of values. Error messages contain ids, periods and versions, not secrets.
* Determinism: no randomness, no clock reads, no retries, no sleeps; ordering of every output is defined (sorted periods, query order); the only hash is SHA-256 over canonical JSON (order independent).
* Immutability: records are frozen; a snapshot id is bound to a digest and re-binding fails.

## 8. How each acceptance test of plan WP7 is satisfied

| Plan WP7 test | Satisfied by |
|---|---|
| Worked example [G p.6]: June gets 100, September 80; June query with only the revised value must not return 80 | `tests/pit/test_wp7_fixtures.py` fixture 01 (cases A, B, C: 100 at the June close, 80 at the September close; case D: PIT missing `UNVERIFIED_VINTAGE_ONLY`, exploratory 80 flagged; E mixed vintages; F lag reconstruction) |
| Invariant 1: changing data first published after d leaves decisions through d unchanged | fixture 02 (base, P1, P2), plus prefix-vs-full for every fixture and decision, plus the hypothesis property (`derandomize=True`) |
| Invariant 2: appending later versions does not alter an earlier replay unless the snapshot id changes | fixture 03 (R1-R5, integration negative case via `SnapshotContentRegistry`) |
| Regression fixtures archived | the nine fixture files are loaded and compared exactly; `MANIFEST.sha256` verified first |
| Prefix-vs-full equality | `test_prefix_equals_full` for every decision of every fixture (the join level; the whole-pipeline version is WP9-WP11) |
| No latest-period-globally selection | fixture 04 incl. the three known wrong strategies re-implemented as mutation checks that must differ from the join |
| Off-calendar fiscal year, staleness, delayed filing, June rule errors | fixtures 05, 06 incl. the staleness predicate and June rule unit cases |
| Ties / ordinal contradictions | fixture 07 (A-E) |
| Calendar facts (holiday, weekend, early close, DST) in availability | fixtures 08, 09 against `derive_clocks_*` |
| Coverage | `uv run pytest -q tests/pit --cov=aiquant.pit --cov-branch` (target >= 95% branch, plan section 6) plus negative unit tests for every rejection and validation path |

## 9. Design choices not fixed by the conventions (for review)

1. Rejections are returned as `rejected` `JoinResult` records (W07) and can be turned into `JoinRejectedError` with `raise_if_rejected()` (P9 wording "raises"); schema errors always raise.
2. `step2` uses `None` for a defective group that is not the chosen period (5.3). Absent (`None` for the whole field) for `rejected`.
3. `exclude_from_pit_claim` is `None` on the PIT panel (not applicable), a bool on the exploratory panel.
4. `june_formation_rule` checks the offset before the month, so offset 3 in July is `UNSUPPORTED_OFFSET`. The conventions do not order the two checks.
5. The same-local-date tie rule is evaluated against the top (most recent) row only; older ties are harmless (W05.4). A date-only row on the same New York day as the top row ties with it whichever row is the date-only one.
6. Two eligible rows with the same `(entity, period, concept, version)` raise a schema error rather than being rejected: the key is unique by W01 so this is not a decision outcome.
7. Fiscal period types other than `FY` are accepted by the record (only `type` shape-checked) and ignored by step 3 (W11 U1). `PeriodRule.annual` must be `True`.
8. `as_of_join` takes a list of queries (one pass over the rows per decision); `as_of_join_one` is the single-query convenience.
9. The snapshot registry is in memory and explicit (no global); persistence of the digest into the WP1 registry is a later integration step. The digest includes `ingested_at`, `row_id` and the textual form of `value` (100 and 100.0 are different content: conservative).
10. Hindsight audit raises `ValueError` for non-missing or exploratory-panel results (W06 defines it for missing PIT results only).
11. The illustrative `month_end_close` decision schedule lives only in the tests and is labelled illustrative; `src/` contains no schedule and no delay value.
12. `period` / `event_time` stand-ins (P1, P2) are helper functions and are validated only where W01 requires it (period vs fiscal_period); `published_at` for date-only rows is not forced to New York midnight at the record level (W01 does not require it).
13. `value` is `Decimal` only. Fraction is not accepted by the record; the tests compare with `Decimal` and use `Fraction` only to check the derived investment ratios of fixture 04.
