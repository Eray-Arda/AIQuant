/**
 * The C1 trial registry, opened STRICTLY read-only (the Trials panel's data layer).
 *
 * ## Why the registry is never opened in place
 *
 * The C1 registry is a WAL-mode SQLite database (`Registry.__init__` sets
 * `PRAGMA journal_mode = WAL`). SQLite cannot read a WAL database without the `-shm` shared-memory
 * file, and if `-shm` is absent it **creates** it — a filesystem write next to the live registry,
 * caused by nothing but a read. That would break the console's guarantee that it writes nothing
 * outside its own temporary directory.
 *
 * So the console does this instead:
 *
 *  1. copy `registry.sqlite` (plus its `-wal` sidecar, so no committed frame is missed) into the
 *     console's own temporary directory;
 *  2. open the **copy** with `file:...?mode=ro` and `readOnly: true`;
 *  3. read the copy, and let SQLite create whatever sidecars it likes *in the temp directory*,
 *     where they are the console's own business.
 *
 * The live registry is therefore only ever opened for **reading bytes**. The snapshot's SHA-256 is
 * reported with every response, so the viewer knows exactly which bytes the numbers came from.
 *
 * `mode=ro` is kept even on the copy: it is the last line of defence, and it makes the
 * "no write path exists" property true of the connection itself, not merely of the file it points
 * at. A write against it fails with `attempt to write a readonly database`.
 *
 * ## What is read, and how each thing is derived
 *
 *  - **The candidate** is a `trial_attempt` row: the attempt id, its campaign, its canonical hash,
 *    its `outcome` (one of the 12 lifecycle states), the `return_vector` flag, the retry and
 *    evaluation-reuse links, and its timestamps.
 *  - **The DSL source** has no column of its own: it is the `canonical_dsl` key inside
 *    `trial_specification.row_json`. It is a STRING and is only ever rendered — never compiled,
 *    never evaluated, never executed.
 *  - **The family** is the `family` key inside `hypothesis.row_json`.
 *  - **The state history** is the `event` table: `to_state` of the highest `event_id` for that
 *    entity is the current state, exactly as `Registry.current_state` derives it. The attempt's
 *    `outcome` column is reported BESIDE the derived state, and a disagreement between them is
 *    surfaced rather than silently resolved — the two are written by different code paths.
 *  - **Parentage** is `hypothesis.row_json.parent_ids` (JSON), `trial_attempt.retry_of` and
 *    `trial_attempt.reuses_evaluation_of` (columns). There is no lineage table.
 *
 * Nothing here recomputes a statistic: the module selects columns and JSON keys and renames them
 * for the UI. The lifecycle vocabulary (`STATES`, `CHAIN_STAGES`, `FIRST_POSITION`) is transcribed
 * from `src/aiquant/registry/sqlite_events.py` so the panel can draw a stepper without inventing
 * an ordering of its own.
 */
import { createHash } from "node:crypto";
import { closeSync, copyFileSync, mkdirSync, openSync, readSync, realpathSync, rmSync, statSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";

/** The 12 lifecycle states, in first-appearance order (`TRIAL_STATES`). */
export const STATES = [
  "proposed",
  "invalid",
  "duplicate",
  "queued",
  "running",
  "failed",
  "completed",
  "screened",
  "rejected",
  "frozen_for_validation",
  "frozen_for_holdout",
  "final_decision",
];

/** The initial state (`TRIAL_INITIAL_STATE`). */
export const INITIAL_STATE = "proposed";

/** Terminal states: no outgoing edge (`TRIAL_TRANSITIONS`). */
export const TERMINAL_STATES = ["invalid", "duplicate", "failed", "rejected", "final_decision"];

/** The allowed transitions, as the registry's own seed table states them. */
export const TRANSITIONS = [
  ["proposed", "invalid"],
  ["proposed", "duplicate"],
  ["proposed", "queued"],
  ["queued", "running"],
  ["running", "failed"],
  ["running", "completed"],
  ["completed", "screened"],
  ["completed", "rejected"],
  ["screened", "frozen_for_validation"],
  ["frozen_for_validation", "rejected"],
  ["frozen_for_validation", "frozen_for_holdout"],
  ["frozen_for_holdout", "final_decision"],
];

/**
 * The eight display stages, transcribed from `TRIAL_CHAIN_STAGES`. `rejected` appears in two
 * groups but is ONE state; `FIRST_POSITION` below is what puts it on the chain.
 */
export const CHAIN_STAGES = [
  ["proposed"],
  ["invalid", "duplicate", "queued"],
  ["running"],
  ["failed", "completed"],
  ["screened", "rejected"],
  ["frozen_for_validation"],
  ["rejected", "frozen_for_holdout"],
  ["final_decision"],
];

/** Each state's position on the chain (`TRIAL_FIRST_POSITION`). */
export const FIRST_POSITION = {
  proposed: 0,
  invalid: 1,
  duplicate: 1,
  queued: 1,
  running: 2,
  failed: 3,
  completed: 3,
  screened: 4,
  rejected: 4,
  frozen_for_validation: 5,
  frozen_for_holdout: 6,
  final_decision: 7,
};

/** The states that mean "promoted" in the Phase-1 sense (the Findings panel's source). */
export const PROMOTED_STATES = ["frozen_for_validation", "frozen_for_holdout", "final_decision"];

/** The promoted states, and how many candidates one response may carry. */
export const DEFAULT_CANDIDATE_LIMIT = 200;
export const MAX_CANDIDATE_LIMIT = 2000;

/** Tables this module reads. A missing one is reported, never papered over. */
export const EXPECTED_TABLES = [
  "event",
  "hypothesis",
  "trial_attempt",
  "trial_specification",
  "trial_results",
  "search_provenance",
  "holdout_access_receipt",
  "campaign_receipt",
  "trial_transition_allowed",
];

export const SCHEMA_VERSION = 3;

/**
 * Copy the registry into the console's own temporary directory and return the copy's provenance.
 *
 * The copy goes through the kernel (`copyFileSync`) rather than through a JavaScript buffer: the
 * live registry is 160 MB, and reading it into memory only to write it straight back out would cost
 * a third of a gigabyte for no benefit. The digest is then taken of the SNAPSHOT — the bytes the
 * console actually queries — by streaming it, so the reported SHA-256 describes exactly what the
 * numbers came from and nothing large is ever resident.
 *
 * The copy is named after the source's identity (size + mtime), so a re-read of an unchanged
 * registry reuses the same file instead of accumulating snapshots.
 *
 * @param {string} sourcePath        the live `data/registry.sqlite`
 * @param {string} tempDir           the console's private temp directory
 * @returns {{ok: true, snapshotPath: string, source: object} | {ok: false, reason: string, error?: string}}
 */
export function snapshotRegistry(sourcePath, tempDir) {
  let main;
  try {
    main = statSync(sourcePath);
  } catch (error) {
    return { ok: false, reason: "absent", error: messageOf(error) };
  }
  if (!main.isFile()) return { ok: false, reason: "absent", error: "not a regular file" };
  if (main.size < 100) {
    // A SQLite database has a 100-byte header. Anything smaller is not one, and reporting an
    // empty registry instead would be a lie dressed up as an empty state.
    return { ok: false, reason: "not_a_database", error: `only ${main.size} bytes` };
  }
  // The magic string every SQLite file starts with. Checked on the SOURCE, so a JSON file renamed
  // to .sqlite is refused rather than handed to the driver.
  let header;
  try {
    header = Buffer.alloc(16);
    const fd = openSync(sourcePath, "r");
    try {
      readSync(fd, header, 0, 16, 0);
    } finally {
      closeSync(fd);
    }
  } catch (error) {
    return { ok: false, reason: "unreadable", error: messageOf(error) };
  }
  if (header.toString("latin1", 0, 15) !== "SQLite format 3") {
    return { ok: false, reason: "not_a_database", error: "the file does not begin with the SQLite header" };
  }

  const walPath = `${sourcePath}-wal`;
  let walSize = 0;
  try {
    walSize = statSync(walPath).size;
  } catch {
    walSize = 0;
  }

  const snapshotPath = `${tempDir}/registry-${main.size}-${Math.trunc(main.mtimeMs)}-${walSize}.sqlite`;

  try {
    mkdirSync(tempDir, { recursive: true });
    copyFileSync(sourcePath, snapshotPath);
    // The write-ahead log holds committed frames the main file does not. Copying it keeps the
    // snapshot as fresh as the source; a torn tail is detected by SQLite's own frame checksums and
    // stops at the last sound commit.
    if (walSize > 0) copyFileSync(walPath, `${snapshotPath}-wal`);
  } catch (error) {
    return { ok: false, reason: "snapshot_failed", error: messageOf(error) };
  }

  return {
    ok: true,
    snapshotPath,
    source: {
      path: sourcePath,
      sha256: sha256OfFile(snapshotPath),
      bytes: main.size,
      mtime_utc: new Date(main.mtimeMs).toISOString(),
      wal_copied: walSize > 0,
    },
  };
}

/** Stream a file's SHA-256, so a 160 MB registry never has to be resident. */
function sha256OfFile(path) {
  const hash = createHash("sha256");
  const chunk = Buffer.alloc(1 << 20);
  const fd = openSync(path, "r");
  try {
    for (;;) {
      const read = readSync(fd, chunk, 0, chunk.length, null);
      if (read <= 0) break;
      hash.update(chunk.subarray(0, read));
    }
  } finally {
    closeSync(fd);
  }
  return hash.digest("hex");
}

/** Open a snapshot with the strictest read-only posture `node:sqlite` offers. */
export function openReadOnly(snapshotPath) {
  const connection = new DatabaseSync(`file:${snapshotPath}?mode=ro`, { readOnly: true });
  // Belt and braces: even if the URI were ignored, the connection itself refuses writes.
  connection.exec("PRAGMA query_only = ON");
  return connection;
}

/** Delete a snapshot and its sidecars. Only ever called on the console's own temp directory. */
export function discardSnapshot(snapshotPath) {
  for (const suffix of ["", "-wal", "-shm"]) {
    try {
      rmSync(`${snapshotPath}${suffix}`, { force: true });
    } catch {
      // A snapshot we cannot remove is not worth failing a request over; it lives in temp.
    }
  }
}

/**
 * Read the registry through a snapshot and assemble the Trials panel's payload.
 *
 * Never throws: absence, an unreadable file and a schema mismatch each produce an honest state.
 * A partial failure (one missing table) degrades that table's rows to null rather than the whole
 * panel, and the reason is reported in `warnings`.
 *
 * The optional `campaignId` restricts the candidate rows to one campaign (`?campaign=<id>`). It is
 * a bound SQL parameter, never interpolated, and the payload reports what it matched in
 * `campaign_filter`; without it the payload's `campaign_filter` is null and the reader behaves
 * exactly as before.
 *
 * @param {string} sourcePath  the live `data/registry.sqlite`
 * @param {string} tempDir     the console's private temp directory
 * @param {{limit?: number, campaignId?: string|null}} [options]
 */
export function readTrials(sourcePath, tempDir, { limit = DEFAULT_CANDIDATE_LIMIT, campaignId = null } = {}) {
  const rowLimit = Math.max(1, Math.min(Number.isInteger(limit) ? limit : DEFAULT_CANDIDATE_LIMIT, MAX_CANDIDATE_LIMIT));
  const filterCampaign = typeof campaignId === "string" && campaignId.length > 0 ? campaignId : null;
  const snapshot = snapshotRegistry(sourcePath, tempDir);
  if (!snapshot.ok) return { available: false, reason: snapshot.reason, error: snapshot.error ?? null };

  let connection;
  try {
    connection = openReadOnly(snapshot.snapshotPath);
  } catch (error) {
    discardSnapshot(snapshot.snapshotPath);
    return { available: false, reason: "not_a_database", error: messageOf(error) };
  }

  const warnings = [];
  try {
    const userVersion = scalar(connection, "PRAGMA user_version");
    const tables = connection
      .prepare("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
      .all()
      .map((row) => String(row.name));
    const missing = EXPECTED_TABLES.filter((table) => !tables.includes(table));
    if (missing.length > 0) {
      warnings.push(`the registry has no ${missing.join(", ")}; the columns that depend on it are shown as not stated`);
    }
    if (Number(userVersion) !== SCHEMA_VERSION) {
      warnings.push(
        `PRAGMA user_version is ${JSON.stringify(userVersion)}, not the expected ${SCHEMA_VERSION}; the panel reads the tables it finds and states this`,
      );
    }

    // The optional campaign filter is a BOUND parameter (never interpolated). Without one the
    // query is byte-for-byte the pre-D180 one, so every existing caller reads the same rows.
    const attemptWhere = filterCampaign === null ? "" : " WHERE campaign_id = ?";
    const attemptParams = filterCampaign === null ? [rowLimit] : [filterCampaign, rowLimit];
    const attempts = safeAll(
      connection,
      `SELECT attempt_id, trial_id, hypothesis_id, campaign_id, canonical_hash,
              canonical_hash_reason_code, outcome, return_vector, evaluation_reused,
              reuses_evaluation_of, retry_of, predecessor_state, inputs_changed,
              predecessor_canonical_hash, created_at_utc, code_commit
         FROM trial_attempt${attemptWhere}
        ORDER BY created_at_utc DESC, attempt_id ASC
        LIMIT ?`,
      warnings,
      "trial_attempt",
      attemptParams,
    );
    const totalAttempts = countOf(connection, "trial_attempt");
    // What the filter matched in the whole table (not just this page): a genuine zero when the
    // campaign has no attempt row is a statement about that campaign, not a missing value.
    const matchedAttempts =
      filterCampaign === null ? null : countWhere(connection, "trial_attempt", filterCampaign);

    // Every related row is restricted to the attempts actually being shown, so a registry with
    // a million rows costs the same as one with ten. `ids` come from the query above, and the
    // values are bound (never interpolated), so this is a parameterised read like any other.
    const selected = attempts.map((row) => String(row.attempt_id));
    const related = relatedClause(
      selected,
      attempts.map((row) => row.trial_id).filter((id) => id !== null && id !== undefined).map(String),
    );
    const hypotheses = safeAll(
      connection,
      `SELECT attempt_id, hypothesis_id, campaign_id, row_json, null_reasons_json, created_at_utc
         FROM hypothesis${related.attempt_where}`,
      warnings,
      "hypothesis",
      related.params,
    );
    const specifications = safeAll(
      connection,
      `SELECT attempt_id, campaign_id, row_json, null_reasons_json, created_at_utc
         FROM trial_specification${related.attempt_where}`,
      warnings,
      "trial_specification",
      related.params,
    );
    const results = safeAll(
      connection,
      `SELECT attempt_id, trial_id, row_json, created_at_utc
         FROM trial_results${related.attempt_where}`,
      warnings,
      "trial_results",
      related.params,
    );
    const provenance = safeAll(
      connection,
      `SELECT attempt_id, campaign_id, proposer_policy_version, seed, row_json, created_at_utc
         FROM search_provenance${related.attempt_where}`,
      warnings,
      "search_provenance",
      related.params,
    );
    // The event log is restricted to the shown entities for the same reason.
    const events = safeAll(
      connection,
      `SELECT event_id, entity_type, entity_id, from_state, to_state, payload_json, created_at_utc
         FROM event
        WHERE entity_type IN ('trial', 'attempt')${related.event_clause}
        ORDER BY event_id ASC`,
      warnings,
      "event",
      related.event_params,
    );
    const campaignEvents = safeAll(
      connection,
      `SELECT event_id, entity_type, entity_id, from_state, to_state, created_at_utc
         FROM event
        WHERE entity_type = 'campaign'
        ORDER BY event_id ASC`,
      warnings,
      "event",
    );
    const holdoutReceipts = safeAll(
      connection,
      `SELECT access_id, access_index, holdout_id, freeze_id, artefact_path, artefact_sha256,
              artefact_bytes, requested_at, written_at, recorded_at_utc, code_commit
         FROM holdout_access_receipt
        ORDER BY access_index ASC`,
      warnings,
      "holdout_access_receipt",
    );
    const campaignReceipts = safeAll(
      connection,
      `SELECT campaign_id, spec_sha256, code_commit, manifest_sha256, created_at_utc
         FROM campaign_receipt
        ORDER BY created_at_utc ASC`,
      warnings,
      "campaign_receipt",
    );

    const byAttempt = index(specifications, "attempt_id");
    const hypothesisByAttempt = index(hypotheses, "attempt_id");
    const resultsByAttempt = index(results, "attempt_id");
    const provenanceByAttempt = index(provenance, "attempt_id");
    const stateByEntity = latestStates(events);

    const candidates = attempts.map((attempt) =>
      candidate(attempt, {
        specification: byAttempt.get(String(attempt.attempt_id)) ?? null,
        hypothesis: hypothesisByAttempt.get(String(attempt.attempt_id)) ?? null,
        results: resultsByAttempt.get(String(attempt.attempt_id)) ?? null,
        provenance: provenanceByAttempt.get(String(attempt.attempt_id)) ?? null,
        derivedState: stateByEntity.get(`attempt:${attempt.attempt_id}`) ?? stateByEntity.get(`trial:${attempt.trial_id}`) ?? null,
      }),
    );

    const tallies = {};
    for (const state of STATES) tallies[state] = 0;
    for (const row of candidates) {
      if (row.state !== null && row.state in tallies) tallies[row.state] += 1;
    }

    return {
      available: true,
      source: snapshot.source,
      // The filter that was applied, in the query's own words. Null when none was requested, so
      // an existing consumer sees the same payload (plus a null key).
      campaign_filter:
        filterCampaign === null ? null : { campaign_id: filterCampaign, matched: matchedAttempts },
      schema: {
        user_version: userVersion,
        expected_user_version: SCHEMA_VERSION,
        tables: tables.length,
        missing_tables: missing,
      },
      // Formatting of the rows above, and labelled as such: a tally of what is rendered.
      tallies: {
        label: "tally of the rows rendered below",
        by_state: tallies,
        candidates: candidates.length,
        total_attempts_in_registry: totalAttempts,
        // An honest bound: when the registry (or, under a filter, the campaign) holds more
        // attempts than one response may carry, say so rather than letting a reader take the
        // page for the whole record.
        truncated:
          (filterCampaign === null ? totalAttempts : matchedAttempts) !== null &&
          (filterCampaign === null ? totalAttempts : matchedAttempts) > candidates.length,
        limit: rowLimit,
      },
      candidates,
      // Counts the C1 module itself defines, re-derived only where a row states them.
      lifecycle: { states: STATES, initial: INITIAL_STATE, terminal: TERMINAL_STATES, transitions: TRANSITIONS, chain_stages: CHAIN_STAGES, first_position: FIRST_POSITION },
      holdout_receipts: holdoutReceipts,
      campaign_receipts: campaignReceipts,
      campaign_events: campaignEvents,
      warnings,
    };
  } catch (error) {
    return { available: false, reason: "unreadable", error: messageOf(error) };
  } finally {
    try {
      connection.close();
    } catch {
      // Closing a read-only connection cannot fail in a way the viewer needs to know about.
    }
    discardSnapshot(snapshot.snapshotPath);
  }
}

/** One candidate, flattened for rendering. Every field is a column or a JSON key, renamed only. */
function candidate(attempt, { specification, hypothesis, results, provenance, derivedState }) {
  const specRow = parseJson(specification?.row_json ?? null);
  const hypothesisRow = parseJson(hypothesis?.row_json ?? null);
  const resultsRow = parseJson(results?.row_json ?? null);
  const provenanceRow = parseJson(provenance?.row_json ?? null);
  const outcome = String(attempt.outcome);

  return {
    attempt_id: String(attempt.attempt_id),
    trial_id: attempt.trial_id === null ? null : String(attempt.trial_id),
    hypothesis_id: String(attempt.hypothesis_id),
    campaign_id: String(attempt.campaign_id),
    canonical_hash: attempt.canonical_hash === null ? null : String(attempt.canonical_hash),
    canonical_hash_reason_code:
      attempt.canonical_hash_reason_code === null ? null : String(attempt.canonical_hash_reason_code),
    // The state, from the two places the registry states it.
    state: outcome,
    state_source: "trial_attempt.outcome",
    derived_state: derivedState?.state ?? null,
    derived_state_source: derivedState === null ? null : "the last event's to_state (Registry.current_state)",
    state_transitions: derivedState?.transitions ?? [],
    chain_position: FIRST_POSITION[outcome] ?? null,
    created_at_utc: String(attempt.created_at_utc),
    code_commit: String(attempt.code_commit),
    // Flags, as 0/1 columns.
    return_vector: Number(attempt.return_vector) === 1,
    evaluation_reused: Number(attempt.evaluation_reused) === 1,
    // Parentage and selection history: three links, from three places.
    parent_ids: hypothesisRow?.parent_ids ?? null,
    reuses_evaluation_of: attempt.reuses_evaluation_of === null ? null : String(attempt.reuses_evaluation_of),
    retry_of: attempt.retry_of === null ? null : String(attempt.retry_of),
    predecessor_state: attempt.predecessor_state === null ? null : String(attempt.predecessor_state),
    inputs_changed: attempt.inputs_changed === null ? null : Number(attempt.inputs_changed) === 1,
    predecessor_canonical_hash:
      attempt.predecessor_canonical_hash === null ? null : String(attempt.predecessor_canonical_hash),
    // The hypothesis row.
    family: hypothesisRow?.family ?? null,
    mechanism: hypothesisRow?.mechanism ?? null,
    expected_sign: hypothesisRow?.expected_sign ?? null,
    falsification_condition: hypothesisRow?.falsification_condition ?? null,
    null_reasons: parseJson(hypothesis?.null_reasons_json ?? null),
    // The specification row. `canonical_dsl` is TEXT and is rendered, never evaluated.
    canonical_dsl: specRow?.canonical_dsl ?? null,
    original_proposal: specRow?.original_proposal ?? null,
    parameters: specRow?.parameters ?? null,
    portfolio_rule: specRow?.portfolio_rule ?? null,
    compiler_version: specRow?.compiler_version ?? null,
    spec_code_commit: specRow?.code_commit ?? null,
    // The results row: verdicts and reasons only. The return series live in Parquet, not here.
    gate_values: resultsRow?.gate_values ?? null,
    rejection_reasons: resultsRow?.rejection_reasons ?? null,
    costs: resultsRow?.costs ?? null,
    // The provenance row: the recorded cost and latency of the attempt.
    proposer_policy_version:
      provenance?.proposer_policy_version === null || provenance?.proposer_policy_version === undefined
        ? (provenanceRow?.proposer_policy_version ?? null)
        : String(provenance.proposer_policy_version),
    // The seed is a real column on `search_provenance` as well as a key in its row_json; a scripted
    // proposer records a reason instead of inventing one.
    proposer_seed:
      provenance?.seed === null || provenance?.seed === undefined
        ? (provenanceRow?.seed ?? null)
        : Number(provenance.seed),
    seed_reason: parseJson(provenance?.null_reasons_json ?? null)?.seed ?? null,
    model_version: provenanceRow?.model_version ?? null,
    prompt_hash: provenanceRow?.prompt_hash ?? null,
    elapsed_time_seconds: provenanceRow?.elapsed_time_seconds ?? null,
    cost: provenanceRow?.cost ?? null,
  };
}

/** `{state, transitions}` per `entity_type:entity_id`, from the event log. */
function latestStates(events) {
  const per = new Map();
  for (const event of events) {
    const key = `${event.entity_type}:${event.entity_id}`;
    const entry = per.get(key) ?? { state: null, transitions: [] };
    entry.transitions.push({
      event_id: Number(event.event_id),
      from_state: event.from_state === null ? null : String(event.from_state),
      to_state: String(event.to_state),
      created_at_utc: String(event.created_at_utc),
    });
    entry.state = String(event.to_state); // events arrive in event_id order, so the last wins
    per.set(key, entry);
  }
  return per;
}

function index(rows, key) {
  const map = new Map();
  for (const row of rows) {
    if (row[key] === null || row[key] === undefined) continue;
    map.set(String(row[key]), row);
  }
  return map;
}

/**
 * The `IN (...)` fragments that restrict the related tables to the attempts being shown.
 *
 * `selected`/`trialIds` come from the rows this module just read, and every value is **bound**, not
 * interpolated. An empty selection short-circuits to a always-false predicate so the query stays
 * valid and returns nothing — a registry with zero attempts must not become a full table scan.
 */
function relatedClause(selected, trialIds) {
  if (selected.length === 0) {
    return { attempt_where: " WHERE 0", params: [], event_clause: " AND 0", event_params: [] };
  }
  const attemptPlaceholders = selected.map(() => "?").join(",");
  const eventIds = [...new Set([...selected, ...trialIds])];
  const eventPlaceholders = eventIds.map(() => "?").join(",");
  return {
    attempt_where: ` WHERE attempt_id IN (${attemptPlaceholders})`,
    params: [...selected],
    event_clause: ` AND entity_id IN (${eventPlaceholders})`,
    event_params: [...eventIds],
  };
}

/**
 * `SELECT count(*)` for a table.
 *
 * `table` is always one of the module's own literal table names, never a request value, so the
 * interpolation here cannot carry anything a caller supplied.
 */
function countOf(connection, table) {
  try {
    const row = connection.prepare(`SELECT count(*) AS n FROM ${table}`).get();
    return row === undefined ? null : Number(Object.values(row)[0]);
  } catch {
    return null;
  }
}

/**
 * `SELECT count(*) ... WHERE campaign_id = ?`.
 *
 * `table` is one of the module's own literal names, and the campaign id is BOUND, so nothing a
 * request supplied is ever interpolated. An unreadable table yields null (the honest "not known",
 * never a zero).
 */
function countWhere(connection, table, campaignId) {
  try {
    const row = connection
      .prepare(`SELECT count(*) AS n FROM ${table} WHERE campaign_id = ?`)
      .get(campaignId);
    return row === undefined ? null : Number(Object.values(row)[0]);
  } catch {
    return null;
  }
}

function parseJson(text) {
  if (text === null || text === undefined) return null;
  try {
    return JSON.parse(String(text));
  } catch {
    return null;
  }
}

function scalar(connection, sql) {
  try {
    const row = connection.prepare(sql).get();
    return row === undefined ? null : Object.values(row)[0];
  } catch {
    return null;
  }
}

function safeAll(connection, sql, warnings, table, params = []) {
  try {
    return connection.prepare(sql).all(...params);
  } catch (error) {
    warnings.push(`${table}: ${messageOf(error)}`);
    return [];
  }
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error);
}
