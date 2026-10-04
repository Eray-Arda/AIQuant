# WP1 design: storage contract and registry

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective: N/A (no UI). Backend and Security perspectives apply.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, [O] not used. Plan = `docs/plan_phase0a.md` (WP1, sections 1, 4, 6). Charter = `docs/charter.md`. Traceability rows served: T07, T24, T25 (source_snapshot contract only), T27, T29, T72, T16 (source_manifest).

Where [G] does not specify something, this document says "not specified in [G]" and lists the choice under section 9 (decisions to be logged). No number below is a research threshold; the only numeric constants are engineering constants (hash prefix length, schema version) and are listed in section 9.

## 1. Scope

In scope (plan WP1, [G p.5, 7, 26]):

1. Raw zone `raw/<source>/<snapshot_id>/<original_filename>` with SHA-256, byte size, row count, an immutable file, a `manifest.json`, and a `source_snapshot` registry row [G p.5, 7].
2. Normalized release `normalized/<table>/<version>/`, publishable only after schema check, duplicate-key reconciliation and a coverage report [G p.7]. Corrections are new versions.
3. Catalog: logical table name to exact snapshot or release ID per run (`RunManifest`), DuckDB views over a release's Parquet files, and a derived-cache key whose mismatch fails visibly [G p.7].
4. SQLite append-only registry with the trial state machine [G p.26].
5. The shared reason-code vocabulary for missing values [G p.7] (module chosen here, as traceability T27 asks).

Out of scope: adapters (WP4/5/6), calendars and clocks (WP2), table schemas of `security`, `equity_bar`, `statement_version`, `universe_member`, `ledger` (their own WPs), the trial tables of Phase 1 beyond the transition table, holdout storage boundary (Phase 1; [G p.7]), any network access, any data under `data/` committed to git.

## 2. Module map

| Module | Contents |
|---|---|
| `src/aiquant/utc.py` | `to_utc_iso_z(dt)`: rejects naive and non-UTC datetimes, formats `YYYY-MM-DDTHH:MM:SS.ffffffZ`. |
| `src/aiquant/storage/errors.py` | `StorageError` and subclasses (section 6). |
| `src/aiquant/storage/reasons.py` | `MissingReason` StrEnum with the seven [G p.7] codes. |
| `src/aiquant/registry/sqlite_events.py` | `Registry` (SQLite), record types `SourceSnapshot`, `ReleaseRecord`, `ReleaseFile`, `RegistryEvent`, the data-driven `TRIAL_TRANSITIONS`, `validate_transition`, `InvalidTransitionError`. No dependency on `aiquant.storage`. |
| `src/aiquant/storage/snapshot.py` | `SnapshotStore` (`ingest_file`, `verify_snapshot`, `get_snapshot`, `snapshot_path`), `write_once`. Re-exports `SourceSnapshot`, `ImmutableSnapshotError`, `ChecksumMismatchError`. |
| `src/aiquant/storage/release.py` | `CheckResult`, `publish_release`, `ReleaseRecord` re-export. |
| `src/aiquant/storage/catalog.py` | `ResolvedTable`, `RunManifest`, `resolve_run`, `latest_release_id`, `create_release_view`, `create_views`, `cache_key`, `DerivedCache`. |

Dependency direction: `storage.*` imports `registry.sqlite_events`; never the reverse. Only stdlib, polars-free, `duckdb`, `pyarrow` (locked deps). `polars` is not needed by WP1.

## 3. Data contracts

### 3.1 `source_snapshot` [G p.7 table: "Provider, URL, fetched_at, checksum, schema_version, license note, coverage and adapter commit"; G p.5: "SHA-256, byte size, row count, schema and adapter version"]

Exactly these fields, in this order, in the registry row, the dataclass, and `manifest.json` (keys sorted in the file):

| Field | Type | Notes |
|---|---|---|
| `snapshot_id` | str | `f"{source}-{sha256[:16]}"`, section 4.1. Primary key. |
| `provider` | str | The `source` argument (`simfin`, `french`, ...). The [G p.7] table says "Provider"; the plan says "provider". `[a-z0-9_]+`. |
| `url` | str | Non-empty. Source URL as supplied by the adapter. |
| `fetched_at` | str | UTC ISO-8601 with `Z`, microsecond precision, e.g. `2026-10-04T12:00:00.000000Z`. Input must be a timezone-aware datetime with zero UTC offset. |
| `sha256` | str | 64 lowercase hex. Authenticates the downloaded bytes against the source, not their economic correctness [G p.7]. |
| `byte_size` | int | >= 0. |
| `row_count` | int or null | Null means "not supplied and not computable". Never 0 as a stand-in [G p.7]. |
| `schema_version` | str | Non-empty. |
| `license_note` | str | Non-empty. |
| `coverage` | str | Non-empty free text (the ingest parameter is `coverage_note`). Coverage is a measured output [G p.13]; an adapter that has not measured it must say so in words (for example "not yet measured"), it may not leave it blank. |
| `adapter_commit` | str | Non-empty (git commit of the adapter code). |

Reason for a null `row_count`: the exact-fields rule leaves no manifest column for it, and the reason-code vocabulary of [G p.7] (pre_listing, ..., unknown) describes missing data values, not missing metadata. The reason is recorded in the `ingested` event payload as `row_count_basis` (`caller_supplied`, `computed:csv_records_excluding_header`, `computed:parquet_metadata`, or `unavailable:<reason>`). Listed in section 9 as a tension for the orchestrator.

Not in the record: original filename. It is recoverable from the directory (exactly one data file plus `manifest.json`) and is also stored in the `ingested` event payload.

### 3.2 `release` [G p.7: "published only after schema checks, duplicate reconciliation and a coverage report"; "Corrections produce a new version"]

Registry table `release` (not specified field-by-field in [G]; engineering choice):

`release_id` (`<table>@<version>`, PK), `table_name`, `version`, `published_at_utc`, `schema_check_json`, `duplicate_reconciliation_json`, `coverage_report_path`, `coverage_report_sha256`, `files_json` (relative path, sha256, byte size, row count of each Parquet file), `code_commit`; `UNIQUE(table_name, version)`.
Table `release_input(release_id, snapshot_id)` with foreign keys to `release` and `source_snapshot` carries the input snapshot IDs, so `PRAGMA foreign_keys=ON` has an effect and "which releases consumed snapshot X" is a plain query.
On disk: `normalized/<table>/<version>/` holds the Parquet files (0o444) and `release.json` (0o444, same content as the registry record).

### 3.3 `event` [G p.26: state transitions are append-only]

`event(event_id INTEGER PRIMARY KEY AUTOINCREMENT, entity_type, entity_id, from_state, to_state, payload_json, created_at_utc, code_commit)`. `from_state` is NULL for the first event of an entity. `payload_json` is canonical JSON (sorted keys, no NaN). `created_at_utc` is UTC `Z` from an injectable clock (default: wall clock; tests inject a fixed clock).

### 3.4 Trial state machine [G p.26 "Use proposed -> invalid/duplicate/queued -> running -> failed/completed -> screened/rejected -> frozen_for_validation -> rejected/frozen_for_holdout -> final_decision."]

Data-driven table `TRIAL_TRANSITIONS: Mapping[str, frozenset[str]]`. Initial state `proposed` (first event: `None -> proposed`).

| From | Allowed next |
|---|---|
| proposed | invalid, duplicate, queued |
| queued | running |
| running | failed, completed |
| completed | screened, rejected |
| screened | frozen_for_validation |
| frozen_for_validation | rejected, frozen_for_holdout |
| frozen_for_holdout | final_decision |
| invalid, duplicate, failed, rejected, final_decision | (terminal) |

Interpretation of the chain (not stated edge by edge in [G]): each arrow separates stages, and a slash lists the alternative states reachable at the stage. Alternatives that are dead ends (invalid, duplicate, failed, rejected) are terminal, because [G p.26] says "Do not overwrite a failed run with a successful retry. A retry links to its predecessor", i.e. a retry is a new record, not a transition out of `failed`. Read literally, "invalid/duplicate/queued -> running" would let an invalid trial run; that is not adopted. `duplicate` reusing a cached evaluation ([G p.26]) is also modelled as terminal. Both points are logged in section 9 and are one-line table edits if the user decides otherwise.

The registry enforces that an appended trial event's `from_state` equals the entity's latest recorded `to_state` (inside one `BEGIN IMMEDIATE` transaction) and that the pair is in the table; otherwise `InvalidTransitionError`. Other `entity_type` values (`source_snapshot`, `release`) are recorded without a transition table.

## 4. Behaviour

### 4.1 Snapshot identity [G p.5 "A refreshed vendor file is a new snapshot; never overwrite the evidence behind an old experiment"]

`snapshot_id = f"{source}-{sha256_hex[:16]}"`. Deterministic from (source, bytes); identical bytes for the same source give the same ID (idempotent); a refreshed file with different bytes gives a different ID and a different directory. 16 hex chars is 64 bits; the full SHA-256 is stored and compared, so an ID collision between different bytes raises `ImmutableSnapshotError` instead of aliasing evidence. The same bytes under a different `source` give a different snapshot (the source is part of the identity).

### 4.2 `ingest_file`

1. Validate: `source` matches `[a-z0-9_]+` (no `-`, so the ID parses unambiguously and cannot traverse paths); `original_filename` is a bare file name (no separators, not `.`/`..`, not `manifest.json`, no NUL, at most 255 characters); required strings non-empty; `fetched_at_utc` aware with zero offset (else `ValueError`); `row_count`, if given, an int >= 0 (bool rejected).
2. Stream the input once into a temp file inside `raw/<source>/` (same filesystem), computing SHA-256 and size in the same pass (no hash/copy gap).
3. If the registry already has this `snapshot_id`: compare full hashes (collision check), verify the stored file still hashes correctly (`ChecksumMismatchError` / `SnapshotIntegrityError` otherwise), discard the temp file, return the stored record. No file or row is rewritten, no event is appended.
4. Otherwise compute `row_count` (caller value wins; else CSV records excluding header, else Parquet metadata, else null with reason).
5. Install the data file with `os.link(tmp, dest)` then unlink tmp: atomic and never clobbers. If `dest` already exists (crash residue) with equal content it is kept; with different content: `ImmutableSnapshotError`. Set mode 0o444.
6. Write `manifest.json` atomically (temp + link), mode 0o444. If a manifest already exists (crash residue) it must agree on snapshot_id, provider, sha256 and byte_size, and then it is the record to register; disagreement is `SnapshotIntegrityError`.
7. In one registry transaction insert the `source_snapshot` row and an `ingested` event (`code_commit = adapter_commit`).

Crash points: after 5 or 6 and before 7 leaves an unregistered directory; the next ingest of the same bytes completes it (step 6 adopts the surviving manifest). A different file name in an existing snapshot directory is `SnapshotIntegrityError`. Concurrent writers: not supported in 0A (single researcher); the hard link and the registry PK still make a lost race fail rather than overwrite.

Requirement: the raw zone filesystem supports hard links (any ordinary Linux/macOS/NTFS volume). Running as root does not honour 0o444, so tests rely on the code's own `ImmutableSnapshotError` check, not on OS permissions. Directory permissions are not changed (so the zone can be archived and removed by the user).

`write_once(path, data)` is the public primitive for "write to a path, never overwrite with different content": identical content is a no-op, different content raises `ImmutableSnapshotError`. Ingest uses the same install routine.

### 4.3 `verify_snapshot(snapshot_id)`

Reads the registry row (`SnapshotNotFoundError` if none), locates the single data file, recomputes SHA-256 and size, compares with the registry, and compares `manifest.json` with the registry record. Mismatch: `ChecksumMismatchError` (hash or size) or `SnapshotIntegrityError` (missing file, extra file, manifest disagreement). Returns the `SourceSnapshot` on success.

### 4.4 `publish_release` [G p.7]

Inputs: table, version, Parquet files, input snapshot IDs, `schema_check: CheckResult | None`, `duplicate_reconciliation: CheckResult | None`, `coverage_report_path: Path | None`, code commit.
Gate (all problems listed in one `ReleaseBlockedError` message): schema check missing or `passed=False`; duplicate reconciliation missing or `passed=False`; coverage report path missing, not a file, or empty; no Parquet files or an unreadable Parquet file; no input snapshot IDs or one not in the registry. Order of work: gate, then "version already exists" (registry or directory) raises `ReleaseVersionExistsError`, then stage files into a temp directory under `normalized/<table>/`, write `release.json`, chmod 0o444, then in one registry transaction insert the rows, `os.rename` the staging directory to `normalized/<table>/<version>/`, and commit. A failing rename rolls the transaction back; a failing commit after the rename renames the directory back. A crash between rename and commit leaves an orphan directory, and the next publish of that version fails with `ReleaseVersionExistsError` (visible, needs a human) rather than overwriting.
The coverage report is not copied; its path and SHA-256 at publication time are recorded so the evidence is tied to the release. "Passing" applies to the schema and duplicate checks. A coverage report has no pass/fail in [G p.7] (the report must exist), so none is invented.

### 4.5 Catalog

`resolve_run(registry, requests)`: `requests` maps logical name (`[a-z][a-z0-9_]*`) to an exact reference: a `snapshot_id` or a `release_id` (`table@version`, recognised by the `@`). Anything else, or an unknown ID, raises `UnresolvedTableError`. The result `RunManifest` holds sorted `ResolvedTable(logical_name, kind, resolved_id)` and exposes canonical JSON and `data_version` (SHA-256 of that JSON), usable as `cache_key`'s `data_version`. "Latest" is never a manifest value; `latest_release_id(registry, table)` returns the most recently published release so a caller can pin it explicitly, and the pin is what the manifest records.
`create_release_view(con, registry, release_id, *, normalized_root=..., view_name=None, verify=True)`: re-hashes the release files against the registry when `verify` (default True; `ChecksumMismatchError` on drift), then `con.read_parquet([...]).create_view(name, replace=True)`. No SQL string is built from paths; the view name is validated against `[a-z][a-z0-9_]*`.
`cache_key(data_version, operator_version, universe_version, split_version, spec_hash)`: SHA-256 hex of canonical JSON `{"namespace": "aiquant.cache_key.v1", ...}` with sorted keys. All five must be non-empty strings. Changing any one changes the key.
`DerivedCache(root)`: `put(name, key, payload)` writes `payload.bin` then `entry.json` (`key`, payload `sha256`, `byte_size`) atomically; `get(name, key)` returns the payload, `None` on a miss, and raises `StaleCacheError` (never data) when the stored key differs from the requested key; a payload that no longer matches its stored hash raises `ChecksumMismatchError`; `invalidate(name)` deletes the entry. A cache is derived and disposable, so `put` replaces; raw snapshots and releases are the immutable evidence.

### 4.6 Registry hardening

`PRAGMA foreign_keys=ON`, `PRAGMA recursive_triggers=ON`, `PRAGMA synchronous=FULL`, `PRAGMA user_version=1` (a different non-zero version on open is an error). `journal_mode=WAL` is optional (`wal=True` default): WAL lets a reader (a report job) read while the writer appends, at the cost of `-wal`/`-shm` side files and no network-filesystem support; `wal=False` gives the default rollback journal. Every table has `BEFORE UPDATE` and `BEFORE DELETE` triggers that `RAISE(ABORT, 'append-only')`. Added beyond the plan: a `BEFORE INSERT ... WHEN EXISTS(same key)` guard on every table, because `INSERT OR REPLACE` silently deletes and re-inserts a conflicting row without firing delete triggers (verified on SQLite 3.45.1; `recursive_triggers=ON` plus the guard closes it for every connection, not only ours). `DROP TABLE` or deleting the file cannot be prevented by triggers; that is outside the 0A threat model (honest single researcher, accidental overwrite) and is stated, not hidden. All statements are parameterized; DDL is static constant text. No SQL is assembled from caller input.

## 5. Invariants

I1. A snapshot file's bytes never change after ingest (no overwrite path exists; `write_once` raises on different content).
I2. `snapshot_id` is a pure function of (source, sha256).
I3. Registry rows and events are never updated or deleted (triggers; replace blocked).
I4. `fetched_at` and every stored timestamp is UTC with `Z`.
I5. Missing is not zero: `row_count` is NULL when unknown; the reason is recorded.
I6. A release exists only if schema check, duplicate reconciliation and coverage evidence were supplied and passing, and every input snapshot is registered.
I7. A published `(table, version)` is never replaced.
I8. A cache lookup returns data only when the requested key equals the stored key.
I9. A trial's recorded state sequence is always a path through `TRIAL_TRANSITIONS`.

## 6. Failure modes (all raise; nothing is swallowed)

| Situation | Error |
|---|---|
| naive or non-UTC `fetched_at` | `ValueError` |
| invalid source, filename, empty required string, negative `row_count` | `ValueError` |
| write to existing snapshot path with different bytes; ID collision | `ImmutableSnapshotError` |
| file hash or size differs from registry | `ChecksumMismatchError` |
| unknown snapshot ID | `SnapshotNotFoundError` |
| missing/extra file in snapshot directory, manifest disagrees with registry | `SnapshotIntegrityError` |
| release gate not met | `ReleaseBlockedError` (message names each missing or failing item) |
| release version already published | `ReleaseVersionExistsError` |
| logical name cannot be resolved | `UnresolvedTableError` |
| cache key mismatch | `StaleCacheError` |
| UPDATE/DELETE/duplicate INSERT/REPLACE on registry | `sqlite3.IntegrityError('append-only')` |
| invalid trial transition or from_state not equal to current state | `InvalidTransitionError` |
| unreadable Parquet when computing row count at ingest | `row_count = None`, reason in event; not an error |
| registry file written by a different schema version | `RuntimeError` |
| non-JSON-serializable event payload | `TypeError`; NaN/Infinity: `ValueError` |

Security checklist (fullstack-guardian): no authN/authZ surface (library, local files); input validation per 4.2/4.4; path traversal blocked by regexes on source, filename, table, version, snapshot_id; parameterized SQL only; no secrets are read, logged or stored (`url` is stored as given: adapters must not put API keys in URLs, to be enforced in WP4/5/6); errors carry paths and hashes, never file contents.

## 7. Acceptance tests (plan WP1 "Tests") to code

| Plan test | Satisfied by | Test (own minimal set; tester agent writes the full harness) |
|---|---|---|
| Overwrite attempts raise | `write_once`, `_install_file`, collision check raise `ImmutableSnapshotError` | `tests/unit/storage/test_snapshot.py::test_write_once_*`, `test_snapshot_file_is_read_only` |
| A SHA-256 mismatch is detected | `verify_snapshot`, re-ingest verification | `test_verify_detects_tampering` |
| A refreshed file yields a new snapshot_id | `snapshot_id` from sha256 | `test_changed_bytes_new_snapshot`, `test_identical_bytes_idempotent` |
| The registry rejects UPDATE/DELETE | triggers | `tests/unit/registry/test_sqlite_events.py::test_update_delete_blocked` (all tables), `test_insert_or_replace_blocked` |
| A cache-key change invalidates the cache | `cache_key`, `DerivedCache.get` | `tests/unit/storage/test_catalog.py::test_cache_key_*`, `test_stale_cache_raises` |
| A release is blocked when the coverage report is missing | `publish_release` gate | `tests/unit/storage/test_release.py::test_blocked_without_coverage_report` |
| State transitions validated [G p.26] | `TRIAL_TRANSITIONS`, `Registry.append_event` | `test_registry` transition tests |
| Naive datetime rejected | `to_utc_iso_z` | `test_naive_fetched_at_rejected` |
| Manifest exact fields | `SourceSnapshot` field order | `test_manifest_fields_exact` |

All own tests use `tmp_path`; none touches `data/`.

## 8. Quality gates

`uv run ruff check`, `uv run ruff format --check`, `uv run mypy --strict src`, `uv run pytest -q`, all via `make check`. Branch coverage target >= 95% on `storage/` is a plan engineering target (traceability H32); the tester agent measures it, this WP's own tests do not claim it.

## 9. Decisions not specified by the plan or [G] (for the decision log)

1. `snapshot_id = f"{source}-{sha256[:16]}"` with the full hash stored and compared; source charset `[a-z0-9_]+`.
2. Record field is named `provider` (the [G p.7] table term); the ingest parameter is `source` (the plan's directory term). They hold the same value.
3. `row_count` reason lives in the `ingested` event payload, because the manifest field list is fixed. Tension: [G p.7] says missing values carry a reason; the fixed field list has no slot. Proposal for the orchestrator: add a `row_count_basis` field to the record in a later change, or accept the event payload as the home.
4. Automatic row counting only for `.csv` (records excluding a header, via `csv`, UTF-8 with optional BOM, empty lines ignored) and `.parquet` (footer metadata). Zip/other: null with reason. A caller-supplied count always wins. The CSV count is not meaningful for non-rectangular files (for example French CSVs with preamble and several blocks); adapters must pass `row_count` explicitly for them.
5. `fetched_at` is rejected unless its UTC offset is exactly zero (no silent conversion of other zones); canonical string has fixed microsecond width so lexical order equals time order.
6. Re-ingesting identical bytes returns the stored record unchanged (stored `url`, `fetched_at`, ...), appends no event, but re-verifies the stored file.
7. `coverage`, `license_note`, `schema_version`, `url`, `adapter_commit` are required non-empty; "unknown/not measured" must be written, never omitted.
8. Hard-link based atomic no-clobber install; 0o444 on files only, not directories.
9. Extra table `release_input` (junction with foreign keys) and `BEFORE INSERT` guard triggers; `recursive_triggers=ON`; WAL default on.
10. Trial state machine interpretation (section 3.4): dead-end alternatives are terminal; `duplicate` terminal. Potential spec ambiguity for the user.
11. Release gate details: coverage report needs only to exist and be non-empty (no pass/fail is defined in [G]); its SHA-256 is recorded; at least one registered input snapshot and at least one readable Parquet file are required; no `supersedes` link is recorded (a correction is simply a new version).
12. `release_id = f"{table}@{version}"`; table `[a-z][a-z0-9_]*` (valid unquoted DuckDB identifier), version `[A-Za-z0-9][A-Za-z0-9._-]*`, at most 64 characters each.
13. `RunManifest` accepts only exact IDs; no implicit "latest". `data_version` is the SHA-256 of the manifest's canonical JSON.
14. `cache_key` canonical-JSON/SHA-256 with a namespace string for key-format versioning; `DerivedCache` is bytes-based and replaceable.
15. View creation verifies file hashes by default (cost: one read of each Parquet file).
16. Event timestamps come from an injectable clock (default wall clock); this is the only wall-clock read in WP1.
17. `pyproject.toml` gains a `[[tool.mypy.overrides]]` with `ignore_missing_imports` for `pyarrow` (it ships no stubs or `py.typed`), the only way `mypy --strict src` stays clean while using the locked pyarrow dependency.
18. `MissingReason` lives in `aiquant.storage.reasons` (traceability T27 left the module to this document).
