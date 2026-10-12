/**
 * A synthetic C1 registry for the console's tests.
 *
 * The real registry is a 17-table, 53-trigger, append-only SQLite database written by
 * `src/aiquant/registry/`. Copying a real one into the repository is forbidden (it lives in the
 * gitignored `data/` zone and can be large), so the tests build a SMALL database with the REAL
 * schema — the exact table names, column names and constraints of the tables the console reads.
 *
 * Nothing here is production code: this file exists only to give the tests a registry whose shape
 * is the same as the one the console will meet in the field. Deliberately NOT modelled: the v2
 * acquisition tables (`source_snapshot`, `release`, `release_input`) and the 53 append-only
 * triggers, none of which the console reads.
 */
import { createHash } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";

/** The DDL of the tables the console reads, verbatim from `sqlite_events.py`. */
const DDL = `
CREATE TABLE IF NOT EXISTS hypothesis (
    row_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id        TEXT NOT NULL,
    trial_id          TEXT,
    hypothesis_id     TEXT NOT NULL,
    campaign_id       TEXT NOT NULL,
    row_json          TEXT NOT NULL,
    null_reasons_json TEXT NOT NULL,
    created_at_utc    TEXT NOT NULL,
    code_commit       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trial_specification (
    row_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id        TEXT NOT NULL,
    trial_id          TEXT,
    campaign_id       TEXT NOT NULL,
    canonical_hash    TEXT CHECK (canonical_hash IS NULL OR length(canonical_hash) = 64),
    row_json          TEXT NOT NULL,
    null_reasons_json TEXT NOT NULL,
    created_at_utc    TEXT NOT NULL,
    code_commit       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trial_results (
    row_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id        TEXT NOT NULL,
    trial_id          TEXT NOT NULL,
    campaign_id       TEXT NOT NULL,
    row_json          TEXT NOT NULL,
    null_reasons_json TEXT NOT NULL,
    created_at_utc    TEXT NOT NULL,
    code_commit       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS search_provenance (
    row_id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id              TEXT NOT NULL,
    trial_id                TEXT,
    campaign_id             TEXT NOT NULL,
    proposer_policy_version TEXT,
    seed                    INTEGER,
    row_json                TEXT NOT NULL,
    null_reasons_json       TEXT NOT NULL,
    created_at_utc          TEXT NOT NULL,
    code_commit             TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event (
    event_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type     TEXT NOT NULL,
    entity_id       TEXT NOT NULL,
    from_state      TEXT,
    to_state        TEXT NOT NULL,
    payload_json    TEXT NOT NULL,
    created_at_utc  TEXT NOT NULL,
    code_commit     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trial_attempt (
    attempt_id                TEXT PRIMARY KEY,
    trial_id                  TEXT,
    hypothesis_id             TEXT NOT NULL,
    campaign_id               TEXT NOT NULL,
    canonical_hash  TEXT CHECK (canonical_hash IS NULL OR length(canonical_hash) = 64),
    canonical_hash_reason_code TEXT,
    outcome                   TEXT NOT NULL,
    return_vector             INTEGER NOT NULL CHECK (return_vector IN (0, 1)),
    evaluation_reused         INTEGER NOT NULL CHECK (evaluation_reused IN (0, 1)),
    reuses_evaluation_of      TEXT,
    retry_of                  TEXT,
    predecessor_state         TEXT,
    inputs_changed  INTEGER CHECK (inputs_changed IS NULL OR inputs_changed IN (0, 1)),
    predecessor_canonical_hash TEXT,
    created_at_utc            TEXT NOT NULL,
    code_commit               TEXT NOT NULL,
    CHECK ((canonical_hash IS NULL) = (canonical_hash_reason_code IS NOT NULL)),
    CHECK (return_vector = 0 OR canonical_hash IS NOT NULL),
    CHECK (evaluation_reused = 0 OR outcome = 'duplicate'),
    CHECK (retry_of IS NULL OR predecessor_state = 'failed')
);
CREATE TABLE IF NOT EXISTS holdout_access_receipt (
    access_id       TEXT PRIMARY KEY,
    access_index    INTEGER NOT NULL CHECK (access_index >= 1),
    holdout_id      TEXT NOT NULL,
    freeze_id       TEXT NOT NULL,
    artefact_path   TEXT NOT NULL,
    artefact_sha256 TEXT NOT NULL CHECK (length(artefact_sha256) = 64),
    artefact_bytes  INTEGER NOT NULL CHECK (artefact_bytes >= 0),
    roles_json      TEXT NOT NULL,
    requested_at    TEXT NOT NULL,
    written_at      TEXT NOT NULL,
    manifest_json   TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL CHECK (length(manifest_sha256) = 64),
    recorded_at_utc TEXT NOT NULL,
    code_commit     TEXT NOT NULL,
    UNIQUE (holdout_id, freeze_id, access_index)
);
CREATE TABLE IF NOT EXISTS campaign_receipt (
    campaign_id           TEXT PRIMARY KEY,
    snapshot_ids_json     TEXT NOT NULL,
    release_ids_json      TEXT NOT NULL,
    uv_lock_sha256        TEXT NOT NULL,
    calendar_version      TEXT NOT NULL,
    schema_mappings_sha256 TEXT NOT NULL,
    spec_sha256           TEXT NOT NULL,
    code_commit           TEXT NOT NULL,
    decision_table_json   TEXT NOT NULL,
    manifest_json         TEXT NOT NULL,
    manifest_sha256       TEXT NOT NULL CHECK (length(manifest_sha256) = 64),
    created_at_utc        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trial_transition_allowed (
    from_state TEXT NOT NULL,
    to_state   TEXT NOT NULL,
    PRIMARY KEY (from_state, to_state)
);
`;

const EDGES = [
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

const CODE_COMMIT = "0000000000000000000000000000000000000000";
const TS = "2026-10-12T09:00:00.000000Z";

/** One candidate, as the tests want to describe it. */
export const SAMPLE_CANDIDATES = [
  {
    attempt_id: "att-0001",
    trial_id: "trial-0001",
    hypothesis_id: "hyp-0001",
    campaign_id: "cal-zero-edge-0001",
    family: "cross_sectional_reversal",
    canonical_dsl: [
      "strategy: trend_v1",
      "score: rank(momentum(close, days=1d))",
      "mask: eligible",
      "portfolio: top_bottom_quintile",
      "gross_limit: 0.98",
      "decision: daily_00_UTC",
      "execution: next_hour_with_delay_costs",
    ].join("\n"),
    state: "frozen_for_validation",
    return_vector: 1,
    parent_ids: null,
    gate_values: [
      { gate: "feasibility", verdict: "passed" },
      { gate: "cost", verdict: "passed" },
      { gate: "neighborhood", verdict: "passed" },
      { gate: "primary_test", verdict: "not_rejected" },
    ],
    elapsed_time_seconds: 12.5,
    cost: { currency: "USD", amount: "0.00", reason: "no_llm_in_0c" },
    events: [
      ["proposed", null],
      ["queued", "proposed"],
      ["running", "queued"],
      ["completed", "running"],
      ["screened", "completed"],
      ["frozen_for_validation", "screened"],
    ],
  },
  {
    attempt_id: "att-0002",
    trial_id: "trial-0002",
    hypothesis_id: "hyp-0002",
    campaign_id: "cal-zero-edge-0001",
    family: "funding_carry",
    canonical_dsl: [
      "strategy: carry_v1",
      "score: rank(-1 * momentum(close, days=7d))",
      "mask: AND(eligible, past_funding_sum(days=7d) < cap)",
      "portfolio: top_bottom_quintile",
      "gross_limit: 0.98",
      "decision: daily_00_UTC",
      "execution: next_hour_with_delay_costs",
    ].join("\n"),
    state: "rejected",
    return_vector: 1,
    parent_ids: null,
    gate_values: [{ gate: "feasibility", verdict: "passed" }, { gate: "cost", verdict: "rejected" }],
    rejection_reasons: [{ code: "cost_screen_failed", source: "cost" }],
    elapsed_time_seconds: 8.25,
    cost: null,
    events: [
      ["proposed", null],
      ["queued", "proposed"],
      ["running", "queued"],
      ["completed", "running"],
      ["rejected", "completed"],
    ],
  },
  {
    attempt_id: "att-0003",
    trial_id: null,
    hypothesis_id: "hyp-0003",
    campaign_id: "cal-broken-link-0001",
    family: "past_funding_interaction",
    canonical_dsl: null,
    state: "invalid",
    return_vector: 0,
    canonical_hash: null,
    canonical_hash_reason_code: "compilation_failed",
    parent_ids: null,
    gate_values: null,
    elapsed_time_seconds: null,
    cost: null,
    events: [
      ["proposed", null],
      ["invalid", "proposed"],
    ],
  },
];

/**
 * Build a registry database in a fresh temporary directory.
 *
 * @param {object} [options]
 * @param {Array} [options.candidates] the candidates to insert (defaults to SAMPLE_CANDIDATES)
 * @param {boolean} [options.withHoldoutReceipt] add one holdout_access_receipt row and its event
 * @param {boolean} [options.withUserVersion] set PRAGMA user_version = 3 (default true)
 * @param {boolean} [options.wal] leave the database in WAL mode with an uncheckpointed frame
 */
export function buildRegistry({ candidates = SAMPLE_CANDIDATES, withHoldoutReceipt = false, withUserVersion = true, wal = false } = {}) {
  const directory = mkdtempSync(join(tmpdir(), "aiquant-console-fixture-"));
  const path = join(directory, "registry.sqlite");
  const db = new DatabaseSync(path);
  if (wal) db.exec("PRAGMA journal_mode = WAL");
  db.exec(DDL);
  for (const [from, to] of EDGES) {
    db.prepare("INSERT INTO trial_transition_allowed (from_state, to_state) VALUES (?, ?)").run(from, to);
  }

  let eventId = 0;
  candidates.forEach((candidate, index) => {
    const canonicalHash =
      candidate.canonical_hash === undefined
        ? candidate.canonical_dsl === null
          ? null
          : createHashOf(candidate.canonical_dsl)
        : candidate.canonical_hash;
    const reason = candidate.canonical_hash_reason_code ?? (canonicalHash === null ? "compilation_failed" : null);

    db.prepare(
      `INSERT INTO hypothesis (attempt_id, trial_id, hypothesis_id, campaign_id, row_json, null_reasons_json, created_at_utc, code_commit)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
    ).run(
      candidate.attempt_id,
      candidate.trial_id,
      candidate.hypothesis_id,
      candidate.campaign_id,
      JSON.stringify({
        attempt_id: candidate.attempt_id,
        trial_id: candidate.trial_id,
        hypothesis_id: candidate.hypothesis_id,
        campaign_id: candidate.campaign_id,
        parent_ids: candidate.parent_ids,
        family: candidate.family,
        mechanism: `${candidate.family} mechanism`,
        expected_sign: "positive",
        falsification_condition: "the effect reverses out of sample",
      }),
      JSON.stringify(candidate.parent_ids === null ? { parent_ids: "no_predecessor" } : {}),
      TS,
      CODE_COMMIT,
    );

    if (candidate.canonical_dsl !== null) {
      db.prepare(
        `INSERT INTO trial_specification (attempt_id, trial_id, campaign_id, row_json, null_reasons_json, created_at_utc, code_commit)
         VALUES (?, ?, ?, ?, ?, ?, ?)`,
      ).run(
        candidate.attempt_id,
        candidate.trial_id,
        candidate.campaign_id,
        JSON.stringify({
          original_proposal: candidate.canonical_dsl,
          canonical_dsl: candidate.canonical_dsl,
          parameters: [],
          portfolio_rule: "top_bottom_quintile",
          code_commit: CODE_COMMIT,
          compiler_version: "c2-v1",
        }),
        "{}",
        TS,
        CODE_COMMIT,
      );
    }

    db.prepare(
      `INSERT INTO trial_attempt (attempt_id, trial_id, hypothesis_id, campaign_id, canonical_hash,
        canonical_hash_reason_code, outcome, return_vector, evaluation_reused, reuses_evaluation_of,
        retry_of, predecessor_state, inputs_changed, predecessor_canonical_hash, created_at_utc, code_commit)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    ).run(
      candidate.attempt_id,
      candidate.trial_id,
      candidate.hypothesis_id,
      candidate.campaign_id,
      canonicalHash,
      reason,
      candidate.state,
      candidate.return_vector,
      0,
      null,
      null,
      null,
      null,
      null,
      // Order the rows so the newest attempt sorts first, matching the panel's ORDER BY.
      `2026-10-12T09:0${9 - index}:00.000000Z`,
      CODE_COMMIT,
    );

    if (candidate.trial_id !== null && candidate.return_vector === 1) {
      db.prepare(
        `INSERT INTO trial_results (attempt_id, trial_id, campaign_id, row_json, null_reasons_json, created_at_utc, code_commit)
         VALUES (?, ?, ?, ?, ?, ?, ?)`,
      ).run(
        candidate.attempt_id,
        candidate.trial_id,
        candidate.campaign_id,
        JSON.stringify({
          daily_gross_returns: { path: "data/reports/x.parquet", sha256: "a".repeat(64), row_count: 100 },
          daily_net_returns: { path: "data/reports/y.parquet", sha256: "b".repeat(64), row_count: 100 },
          costs: { declared_scenario: "1x", taker_bp_per_side: 10 },
          funding: null,
          turnover: null,
          exposures: null,
          diagnostics: null,
          gate_values: candidate.gate_values,
          rejection_reasons: candidate.rejection_reasons ?? [],
        }),
        "{}",
        TS,
        CODE_COMMIT,
      );
    }

    db.prepare(
      `INSERT INTO search_provenance (attempt_id, trial_id, campaign_id, proposer_policy_version, seed, row_json, null_reasons_json, created_at_utc, code_commit)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    ).run(
      candidate.attempt_id,
      candidate.trial_id,
      candidate.campaign_id,
      "scripted-pd40-v1",
      4242,
      JSON.stringify({
        proposer_policy_version: "scripted-pd40-v1",
        model_version: null,
        prompt_hash: null,
        seed: 4242,
        elapsed_time_seconds: candidate.elapsed_time_seconds,
        cost: candidate.cost,
      }),
      JSON.stringify({ model_version: "no_llm_in_0c", prompt_hash: "no_llm_in_0c" }),
      TS,
      CODE_COMMIT,
    );

    for (const [toState, fromState] of candidate.events) {
      eventId += 1;
      db.prepare(
        `INSERT INTO event (event_id, entity_type, entity_id, from_state, to_state, payload_json, created_at_utc, code_commit)
         VALUES (?, 'attempt', ?, ?, ?, ?, ?, ?)`,
      ).run(eventId, candidate.attempt_id, fromState, toState, "{}", TS, CODE_COMMIT);
    }
  });

  if (withHoldoutReceipt) {
    db.prepare(
      `INSERT INTO holdout_access_receipt (access_id, access_index, holdout_id, freeze_id, artefact_path,
        artefact_sha256, artefact_bytes, roles_json, requested_at, written_at, manifest_json, manifest_sha256,
        recorded_at_utc, code_commit)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    ).run(
      "acc-0001",
      1,
      "holdout-2026",
      "freeze-0001",
      "sealed-results/primary_test.json",
      "c".repeat(64),
      2048,
      JSON.stringify(["final_reviewer"]),
      TS,
      TS,
      JSON.stringify({ access_id: "acc-0001", schema_version: 1 }),
      "d".repeat(64),
      TS,
      CODE_COMMIT,
    );
    eventId += 1;
    db.prepare(
      `INSERT INTO event (event_id, entity_type, entity_id, from_state, to_state, payload_json, created_at_utc, code_commit)
       VALUES (?, 'holdout_access', 'acc-0001', NULL, 'exposed', ?, ?, ?)`,
    ).run(eventId, JSON.stringify({ access_index: 1, holdout_id: "holdout-2026", freeze_id: "freeze-0001" }), TS, CODE_COMMIT);
  }

  if (withUserVersion) db.exec("PRAGMA user_version = 3");
  db.close();
  // `wal` leaves a -wal file behind only if a write happened after the mode change, which the
  // inserts above guarantee. That is the point: it reproduces the live registry's on-disk shape.
  return { directory, path };
}

/** Remove a fixture directory. */
export function disposeRegistry(directory) {
  rmSync(directory, { recursive: true, force: true });
}

/** A bare 64-char hex digest of a string — enough to satisfy the schema's CHECK constraints. */
function createHashOf(text) {
  return createHash("sha256").update(text, "utf8").digest("hex");
}
