/**
 * The paper sessions data layer: what `/console/paper/sessions` returns.
 *
 * Every fixture is a scratch directory this test writes itself; nothing reads `data/` or the
 * registry. The module is a pure read of `state.json` and the final complete line of
 * `events.jsonl`, so the tests write exactly those files.
 */
// @vitest-environment node
import { appendFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  DEFAULT_EVENT_TAIL_BYTES,
  SESSION_ID_RE,
  lastEventRow,
  readPaperSessions,
} from "./console-paper-sessions.mjs";

function withScratch(body) {
  const root = mkdtempSync(join(tmpdir(), "aiquant-paper-sessions-test-"));
  try {
    return body(root);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

function state(overrides = {}) {
  return {
    run_type: "paper_session",
    schema_version: 1,
    session_id: "S1",
    identity: {
      source: {
        kind: "candidate",
        label: "candidate:P1-REAL-9000-A0001",
        attempt_id: "P1-REAL-9000-A0001",
        campaign_id: "P1-REAL-9000",
        canonical_hash: "a".repeat(64),
        family: "funding",
        baseline: null,
        book: null,
      },
      region: "validation",
      window: {
        start: "2024-01-01",
        end: "2025-03-31",
        decision_days: 456,
        holdout_start: "2025-04-01",
      },
      reference: { kind: "evaluator_stored_series", comparable: true, reason: null },
      code_commit: "abc123",
      cost_model: { label: "declared conservative cost scenario", total_bp_per_side: "10" },
    },
    starting_cash_usd: "100000",
    days_done: 2,
    next_decision_index: 2,
    equity_usd: "101000",
    cumulative_pnl_usd: "1000",
    cumulative_net_return: "1/100",
    last_day: "2024-01-02",
    ...overrides,
  };
}

function dayRow(day, equity, pnl) {
  return {
    day,
    equity_usd: equity,
    cumulative_pnl_usd: pnl,
    daily_net_return: "0.005",
    state_after: { equity_usd: equity },
  };
}

function writeSession(root, sessionId, { stateBody, events, tornTail = null }) {
  const directory = join(root, "data", "reports", "paper", "sessions", sessionId);
  mkdirSync(directory, { recursive: true });
  if (stateBody !== undefined) {
    writeFileSync(join(directory, "state.json"), JSON.stringify(stateBody), "utf8");
  }
  let text = (events ?? []).map((row) => `${JSON.stringify(row)}\n`).join("");
  if (tornTail !== null) text += tornTail;
  writeFileSync(join(directory, "events.jsonl"), text, "utf8");
  return directory;
}

describe("readPaperSessions", () => {
  it("reports an absent directory as unavailable, never as zero sessions", () => {
    withScratch((root) => {
      const payload = readPaperSessions(root);
      expect(payload.available).toBe(false);
      expect(payload.reason).toBe("absent");
      expect(payload.sessions).toEqual([]);
    });
  });

  it("lists a session with its identity, progress and the last complete day row", () => {
    withScratch((root) => {
      writeSession(root, "S1", {
        stateBody: state(),
        events: [dayRow("2024-01-01", "100500", "500"), dayRow("2024-01-02", "101000", "1000")],
      });
      const payload = readPaperSessions(root);
      expect(payload.available).toBe(true);
      expect(payload.sessions_dir).toBe("data/reports/paper/sessions");
      const entry = payload.sessions[0];
      expect(entry.session_id).toBe("S1");
      expect(entry.ok).toBe(true);
      expect(entry.identity.source.kind).toBe("candidate");
      expect(entry.identity.source.attempt_id).toBe("P1-REAL-9000-A0001");
      expect(entry.identity.region).toBe("validation");
      expect(entry.days_done).toBe(2);
      expect(entry.days_total).toBe(456);
      expect(entry.days_remaining).toBe(454);
      expect(entry.latest_equity_usd).toBe("101000");
      expect(entry.cumulative_pnl_usd).toBe("1000");
      expect(entry.last_day.day).toBe("2024-01-02");
      expect(entry.last_day.equity_usd).toBe("101000");
    });
  });

  it("falls back to the state's equity before the first day is recorded", () => {
    withScratch((root) => {
      writeSession(root, "S1", { stateBody: state({ days_done: 0 }), events: [] });
      const entry = readPaperSessions(root).sessions[0];
      expect(entry.days_done).toBe(0);
      expect(entry.days_remaining).toBe(456);
      expect(entry.latest_equity_usd).toBe("101000");
      expect(entry.last_day).toBeNull();
    });
  });

  it("ignores a torn final event line (a crashed append is not a committed row)", () => {
    withScratch((root) => {
      writeSession(root, "S1", {
        stateBody: state(),
        events: [dayRow("2024-01-01", "100500", "500")],
        tornTail: '{"day": "2024-01-02", "equity_usd": "10',
      });
      const entry = readPaperSessions(root).sessions[0];
      expect(entry.ok).toBe(true);
      expect(entry.last_day.day).toBe("2024-01-01");
      expect(entry.latest_equity_usd).toBe("100500");
    });
  });

  it("returns an honest per-session error for a malformed state", () => {
    withScratch((root) => {
      writeSession(root, "broken", { stateBody: { run_type: "something_else" }, events: [] });
      writeSession(root, "badjson", { stateBody: undefined, events: [] });
      const payload = readPaperSessions(root);
      expect(payload.available).toBe(true);
      const broken = payload.sessions.find((entry) => entry.session_id === "broken");
      expect(broken.ok).toBe(false);
      expect(broken.state_error).toMatch(/run_type/);
      const badjson = payload.sessions.find((entry) => entry.session_id === "badjson");
      expect(badjson.ok).toBe(false);
      expect(badjson.state_error).toMatch(/absent/);
    });
  });

  it("ignores a directory whose name is not a safe session id", () => {
    withScratch((root) => {
      writeSession(root, ".hidden", { stateBody: state(), events: [] });
      writeSession(root, "S1", { stateBody: state(), events: [] });
      const payload = readPaperSessions(root);
      expect(payload.sessions.map((entry) => entry.session_id)).toEqual(["S1"]);
      expect(payload.warnings.some((warning) => warning.includes(".hidden"))).toBe(true);
    });
  });

  it("reads the last row of a file larger than the tail window", () => {
    withScratch((root) => {
      const directory = writeSession(root, "S1", {
        stateBody: state(),
        events: [dayRow("2024-01-01", "100500", "500")],
      });
      const path = join(directory, "events.jsonl");
      appendFileSync(path, `${JSON.stringify(dayRow("2024-01-02", "101000", "1000"))}\n`);
      const last = lastEventRow(path, { tailBytes: 256 });
      expect(last.ok).toBe(true);
      expect(last.row.day).toBe("2024-01-02");
    });
  });

  it("applies the writer's id rule", () => {
    expect(SESSION_ID_RE.test("S1")).toBe(true);
    expect(SESSION_ID_RE.test("paper-2024_01.01")).toBe(true);
    expect(SESSION_ID_RE.test("../escape")).toBe(false);
    expect(SESSION_ID_RE.test(".hidden")).toBe(false);
    expect(SESSION_ID_RE.test("a/b")).toBe(false);
    expect(DEFAULT_EVENT_TAIL_BYTES).toBeGreaterThan(0);
  });
});
