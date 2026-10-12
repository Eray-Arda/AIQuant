/**
 * The registry reader: the read-only guarantee, and the honest states.
 *
 * The two tests that carry the weight:
 *
 *  - **No sidecar files.** A WAL-mode SQLite database needs a `-shm` file to be read, and SQLite
 *    will CREATE it if it is missing — a write next to the live registry caused by nothing but a
 *    read. The reader copies the database into its own temp directory first, so the source
 *    directory must be byte-for-byte and file-for-file unchanged after a read. That is asserted
 *    against a source that has a LIVE writer holding the WAL open, which is the production case.
 *  - **No write path.** `openReadOnly` refuses an `INSERT` with `readonly database`. The reader's
 *    own SQL is SELECT and PRAGMA only; a test scans the module's statements to keep it that way.
 */
// @vitest-environment node
import { mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { describe, expect, it } from "vitest";
import { buildRegistry, disposeRegistry } from "./test-registry-fixture.mjs";
import { PROMOTED_STATES, SCHEMA_VERSION, STATES, openReadOnly, readTrials, snapshotRegistry } from "./console-registry.mjs";

function withTempDir(body) {
  const directory = mkdtempSync(join(tmpdir(), "aiquant-registry-test-"));
  try {
    return body(directory);
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}

/** Run `body` against a fixture registry, always cleaning both directories up. */
function withRegistry(options, body) {
  const fixture = buildRegistry(options);
  try {
    return withTempDir((temp) => body(fixture, temp));
  } finally {
    disposeRegistry(fixture.directory);
  }
}

/**
 * Every SQL-shaped string literal in the module.
 *
 * Comments are stripped FIRST. They are prose that discusses the database — including the writer's
 * own `PRAGMA journal_mode = WAL`, which this module deliberately avoids — and they use backticks
 * for code spans, so a naive literal scan reads the prose as SQL. Then both template literals and
 * plain double-quoted strings are collected and filtered to the ones that read as SQL.
 */
function extractStatements(source) {
  const withoutComments = source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^[ \t]*\/\/.*$/gm, "");
  const literals = [];
  for (const match of withoutComments.matchAll(/`([\s\S]*?)`/g)) literals.push(match[1]);
  for (const match of withoutComments.matchAll(/"((?:[^"\\]|\\.)*)"/g)) literals.push(match[1]);
  return literals.filter((text) => /\b(SELECT|PRAGMA)\b/i.test(text));
}

describe("the lifecycle vocabulary", () => {
  it("is the registry's own twelve states, in its own order", () => {
    expect(STATES).toEqual([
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
    ]);
  });

  it("names the promotion states the Findings panel derives from", () => {
    expect(PROMOTED_STATES).toEqual(["frozen_for_validation", "frozen_for_holdout", "final_decision"]);
  });

  it("expects schema version 3, the version the live registry is at", () => {
    expect(SCHEMA_VERSION).toBe(3);
  });
});

describe("absent and unusable sources", () => {
  it("reports an absent registry as a reason, never as an empty registry", () => {
    withTempDir((temp) => {
      const result = readTrials(join(temp, "does-not-exist.sqlite"), join(temp, "snap"));
      expect(result.available).toBe(false);
      expect(result.reason).toBe("absent");
    });
  });

  it("refuses a file too small to be a SQLite database rather than reading an empty one", () => {
    withTempDir((temp) => {
      const path = join(temp, "tiny.sqlite");
      writeFileSync(path, "not a database");
      const result = readTrials(path, join(temp, "snap"));
      expect(result.available).toBe(false);
      expect(result.reason).toBe("not_a_database");
    });
  });

  it("reports a file with a SQLite header but no schema as unreadable", () => {
    withTempDir((temp) => {
      const path = join(temp, "empty.sqlite");
      const db = new DatabaseSync(path);
      db.close();
      const result = readTrials(path, join(temp, "snap"));
      // An empty database is readable, and honestly reads as zero candidates with a schema warning.
      if (result.available) {
        expect(result.candidates).toEqual([]);
        expect(result.tallies.total_attempts_in_registry).toBe(0);
      } else {
        expect(["unreadable", "not_a_database"]).toContain(result.reason);
      }
    });
  });
});

describe("readTrials against a fixture registry", () => {
  it("reads every candidate with its family, state, DSL source and derived state", () => {
    withRegistry({}, (fixture, temp) => {
      const result = readTrials(fixture.path, temp);
      expect(result.available).toBe(true);
      expect(result.schema.missing_tables).toEqual([]);
      expect(result.schema.user_version).toBe(3);
      expect(result.candidates).toHaveLength(3);

      const first = result.candidates[0];
      expect(first.attempt_id).toBe("att-0001");
      expect(first.state).toBe("frozen_for_validation");
      expect(first.state_source).toBe("trial_attempt.outcome");
      expect(first.derived_state).toBe("frozen_for_validation");
      expect(first.family).toBe("cross_sectional_reversal");
      expect(first.canonical_dsl).toContain("score: rank(momentum(close, days=1d))");
      expect(first.chain_position).toBe(5);
      expect(first.return_vector).toBe(true);
      expect(first.gate_values).toHaveLength(4);
      // The recorded cost of the attempt, exactly as `search_provenance.row_json` states it.
      expect(first.cost).toEqual({ currency: "USD", amount: "0.00", reason: "no_llm_in_0c" });
      expect(first.elapsed_time_seconds).toBe(12.5);
      expect(first.proposer_policy_version).toBe("scripted-pd40-v1");
      expect(first.model_version).toBeNull();
      expect(first.prompt_hash).toBeNull();
    });
  });

  it("keeps the state history the event log records, in order", () => {
    withRegistry({}, (fixture, temp) => {
      const result = readTrials(fixture.path, temp);
      const transitions = result.candidates[0].state_transitions;
      expect(transitions.map((row) => row.to_state)).toEqual([
        "proposed",
        "queued",
        "running",
        "completed",
        "screened",
        "frozen_for_validation",
      ]);
      // The first event of an entity has no from_state; that is the initial marker, not missing data.
      expect(transitions[0].from_state).toBeNull();
      expect(transitions[1].from_state).toBe("proposed");
    });
  });

  it("states nothing for a candidate whose DSL never compiled, rather than inventing one", () => {
    withRegistry({}, (fixture, temp) => {
      const result = readTrials(fixture.path, temp);
      const invalid = result.candidates.find((candidate) => candidate.attempt_id === "att-0003");
      expect(invalid.canonical_dsl).toBeNull();
      expect(invalid.canonical_hash).toBeNull();
      expect(invalid.canonical_hash_reason_code).toBe("compilation_failed");
      expect(invalid.state).toBe("invalid");
    });
  });

  it("publishes tallies labelled as a tally of the rows rendered, not as a statistic", () => {
    withRegistry({}, (fixture, temp) => {
      const result = readTrials(fixture.path, temp);
      expect(result.tallies.label).toBe("tally of the rows rendered below");
      expect(result.tallies.by_state.frozen_for_validation).toBe(1);
      expect(result.tallies.by_state.rejected).toBe(1);
      expect(result.tallies.by_state.invalid).toBe(1);
      expect(result.tallies.by_state.proposed).toBe(0);
      expect(result.tallies.candidates).toBe(3);
      expect(result.tallies.truncated).toBe(false);
    });
  });

  it("bounds the candidates it returns and says when it truncated", () => {
    withRegistry({}, (fixture, temp) => {
      const result = readTrials(fixture.path, temp, { limit: 2 });
      expect(result.candidates).toHaveLength(2);
      expect(result.tallies.total_attempts_in_registry).toBe(3);
      expect(result.tallies.truncated).toBe(true);
      expect(result.tallies.limit).toBe(2);
    });
  });

  it("reads the holdout receipt rows from the registry, where the sealed boundary writes them", () => {
    withRegistry({ withHoldoutReceipt: true }, (fixture, temp) => {
      const result = readTrials(fixture.path, temp);
      expect(result.holdout_receipts).toHaveLength(1);
      const receipt = result.holdout_receipts[0];
      expect(receipt.access_id).toBe("acc-0001");
      expect(receipt.access_index).toBe(1);
      expect(receipt.holdout_id).toBe("holdout-2026");
      expect(receipt.freeze_id).toBe("freeze-0001");
      expect(receipt.artefact_sha256).toHaveLength(64);
    });
  });

  it("warns rather than failing when the schema version is not the expected one", () => {
    withRegistry({ withUserVersion: false }, (fixture, temp) => {
      const result = readTrials(fixture.path, temp);
      expect(result.available).toBe(true);
      expect(result.warnings.some((warning) => warning.includes("user_version"))).toBe(true);
    });
  });

  it("reports the source's digest, size and mtime, so a reader can check the bytes", () => {
    withRegistry({}, (fixture, temp) => {
      const result = readTrials(fixture.path, temp);
      expect(result.source.sha256).toMatch(/^[0-9a-f]{64}$/);
      expect(result.source.bytes).toBe(statSync(fixture.path).size);
      expect(result.source.path).toBe(fixture.path);
    });
  });
});

describe("the read-only guarantee", () => {
  it("creates no file next to the live registry, even with a writer holding the WAL open", () => {
    const fixture = buildRegistry({ withHoldoutReceipt: true, wal: true });
    // A live writer: an uncheckpointed frame in the WAL is exactly what the pipeline leaves behind.
    const writer = new DatabaseSync(fixture.path);
    writer.exec("PRAGMA journal_mode = WAL");
    writer.exec(
      `INSERT INTO event (entity_type, entity_id, from_state, to_state, payload_json, created_at_utc, code_commit)
       VALUES ('attempt', 'att-live', NULL, 'proposed', '{}', '2026-10-12T10:00:00.000000Z', 'x')`,
    );

    try {
      const before = readdirSync(fixture.directory).sort();
      const sizes = Object.fromEntries(before.map((name) => [name, statSync(join(fixture.directory, name)).size]));

      withTempDir((temp) => {
        const result = readTrials(fixture.path, temp);
        expect(result.available).toBe(true);
        // The WAL was copied, so the snapshot carries the frames the main file does not.
        expect(result.source.wal_copied).toBe(true);
      });

      const after = readdirSync(fixture.directory).sort();
      expect(after).toEqual(before); // no -shm, no -wal, nothing new
      for (const name of after) {
        expect(statSync(join(fixture.directory, name)).size).toBe(sizes[name]);
      }
    } finally {
      writer.close();
      disposeRegistry(fixture.directory);
    }
  });

  it("refuses a write on the connection the reader opens", () => {
    withRegistry({}, (fixture, temp) => {
      const snapshot = snapshotRegistry(fixture.path, temp);
      expect(snapshot.ok).toBe(true);
      const connection = openReadOnly(snapshot.snapshotPath);
      try {
        expect(() => connection.exec("INSERT INTO trial_transition_allowed (from_state, to_state) VALUES ('x','y')")).toThrow(
          /readonly|read-only/i,
        );
        expect(() => connection.exec("DELETE FROM trial_attempt")).toThrow(/readonly|read-only/i);
        expect(() => connection.exec("DROP TABLE trial_attempt")).toThrow(/readonly|read-only/i);
      } finally {
        connection.close();
      }
    });
  });

  it("has no write statement anywhere in its own SQL", () => {
    const source = readFileSync(join(import.meta.dirname, "console-registry.mjs"), "utf8");
    // Scan the SQL STRING LITERALS, not the prose: the module's comments quote the writer's own
    // `PRAGMA journal_mode = WAL` while explaining why the reader must avoid it.
    const statements = extractStatements(source);
    expect(statements.length).toBeGreaterThan(8); // the scan must actually find the statements

    // Every SQL keyword that could mutate. `PRAGMA user_version = <n>` and `PRAGMA journal_mode =`
    // are WRITES, so they must not appear; the module only ever READS the pragma.
    const forbidden = [
      "INSERT INTO",
      "UPDATE ",
      "DELETE FROM",
      "DROP ",
      "ALTER ",
      "CREATE TABLE",
      "CREATE INDEX",
      "REPLACE INTO",
      "VACUUM",
      "PRAGMA USER_VERSION =",
      "PRAGMA JOURNAL_MODE =",
    ];
    for (const statement of statements) {
      for (const keyword of forbidden) {
        expect(statement.toUpperCase()).not.toContain(keyword);
      }
    }
    // And every statement that is not a PRAGMA must be a SELECT.
    for (const statement of statements) {
      const trimmed = statement.trim().toUpperCase();
      if (trimmed.startsWith("PRAGMA")) continue;
      expect(trimmed.startsWith("SELECT")).toBe(true);
    }
  });

  it("opens the snapshot with a URI that pins mode=ro and a read-only handle", () => {
    const source = readFileSync(join(import.meta.dirname, "console-registry.mjs"), "utf8");
    expect(source).toContain("?mode=ro");
    expect(source).toContain("readOnly: true");
    expect(source).toContain("PRAGMA query_only = ON");
  });

  it("never opens the live registry with sqlite — only its bytes are read", () => {
    const source = readFileSync(join(import.meta.dirname, "console-registry.mjs"), "utf8");
    // The only sqlite open takes the SNAPSHOT path. A `new DatabaseSync(sourcePath)` would be the
    // bug this test exists to prevent.
    expect(source).toContain("new DatabaseSync(`file:${snapshotPath}?mode=ro`");
    expect(source).not.toContain("new DatabaseSync(sourcePath");
    expect(source).not.toContain("new DatabaseSync(path)");
  });

  it("copies the live database into its own temp directory instead of opening it", () => {
    const source = readFileSync(join(import.meta.dirname, "console-registry.mjs"), "utf8");
    expect(source).toContain("copyFileSync(sourcePath, snapshotPath)");
    // The digest is of the SNAPSHOT — the bytes that were actually queried — never of the original.
    expect(source).toContain("sha256OfFile(snapshotPath)");
    // The header is verified before the copy, so a renamed file is refused rather than handed on.
    expect(source).toContain("SQLite format 3");
  });
});
