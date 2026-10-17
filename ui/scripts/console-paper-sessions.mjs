/**
 * The operational paper sessions: the read-only data layer of `/console/paper/sessions`.
 *
 * The session engine (`aiquant.phase1.paper_sessions`, design `specs/paper_trading_design.md`
 * section 11) writes one gitignored directory per session under
 * `data/reports/paper/sessions/<session_id>/`: `state.json`, `events.jsonl`, `plan.jsonl`,
 * `panel.json`, `reference.jsonl`, `reference.json`, `export.json`.
 *
 * This module reads (`state.json`, `events.jsonl`) and derives nothing: every number it returns is
 * a key of those files, renamed for the panel. The last day's row is read from the final complete
 * line of `events.jsonl`; a torn final line is not a committed row and is ignored, exactly as the
 * Python reader does. A malformed state is an honest per-session error, never an empty session; an
 * absent directory is `available: false`, never "zero sessions".
 *
 * Read-only posture: `node:fs` reads only (no write, no shell, no network). A session id is
 * validated against `[A-Za-z0-9][A-Za-z0-9._-]*` before it is joined into a path, so a crafted id
 * cannot leave the sessions root; the module never follows a symlinked directory out of the root
 * (the reader stats the resolved entry and every file is opened from the validated join).
 */
import {
  closeSync,
  openSync,
  readFileSync,
  readSync,
  readdirSync,
  statSync,
} from "node:fs";
import { join } from "node:path";

/** The documented sessions root, relative to the repository root. */
export const SESSIONS_SUBDIR = "data/reports/paper/sessions";

/** A safe single path segment (the Python writer applies the same rule). */
export const SESSION_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

/** The state doc is small; a larger one is refused rather than read into memory. */
export const DEFAULT_MAX_STATE_BYTES = 4 * 1024 * 1024;

/** The last complete event line is found within this many trailing bytes. */
export const DEFAULT_EVENT_TAIL_BYTES = 2 * 1024 * 1024;

/** The session run type (`aiquant.phase1.paper_sessions.RUN_TYPE`). */
export const SESSION_RUN_TYPE = "paper_session";

function messageOf(error) {
  return error instanceof Error ? error.message : String(error);
}

function readJsonLimited(path, limitBytes) {
  let stats;
  try {
    stats = statSync(path);
  } catch (error) {
    return { ok: false, reason: "absent", error: messageOf(error) };
  }
  if (!stats.isFile()) return { ok: false, reason: "not_a_file", error: null };
  if (stats.size > limitBytes) {
    return { ok: false, reason: "too_large", error: `${stats.size} bytes > ${limitBytes}` };
  }
  try {
    return { ok: true, body: JSON.parse(readFileSync(path, "utf8")), bytes: stats.size };
  } catch (error) {
    return { ok: false, reason: "unreadable", error: messageOf(error) };
  }
}

/**
 * The last complete JSON object of a JSONL file.
 *
 * A trailing line without a newline is a torn append (the Python writer fsyncs a complete line
 * before it advances the state), so it is not a committed row. A file larger than the tail bound
 * is read from its end; the first partial line of that window is discarded.
 */
export function lastEventRow(path, { tailBytes = DEFAULT_EVENT_TAIL_BYTES } = {}) {
  let stats;
  try {
    stats = statSync(path);
  } catch (error) {
    return { ok: true, row: null, error: null, absent: true };
  }
  if (!stats.isFile()) return { ok: false, row: null, error: "not a regular file" };
  if (stats.size === 0) return { ok: true, row: null, error: null };
  let buffer;
  if (stats.size <= tailBytes) {
    buffer = readFileSync(path);
  } else {
    buffer = Buffer.alloc(tailBytes);
    const fd = openSync(path, "r");
    try {
      readSync(fd, buffer, 0, tailBytes, stats.size - tailBytes);
    } finally {
      closeSync(fd);
    }
  }
  let text = buffer.toString("utf8");
  if (stats.size > tailBytes) {
    const firstNewline = text.indexOf("\n");
    text = firstNewline === -1 ? "" : text.slice(firstNewline + 1);
  }
  const lines = text.split("\n");
  // A complete line is newline-terminated: the last element after split is either "" (the file
  // ended with a newline) or the torn tail, which is dropped in both cases.
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    const line = lines[index].trim();
    if (line.length === 0) continue;
    if (index === lines.length - 1 && !text.endsWith("\n")) continue;
    try {
      const row = JSON.parse(line);
      if (row === null || typeof row !== "object" || Array.isArray(row)) {
        return { ok: false, row: null, error: "the last event row is not a JSON object" };
      }
      return { ok: true, row, error: null };
    } catch (error) {
      return { ok: false, row: null, error: `the last event row is not JSON: ${messageOf(error)}` };
    }
  }
  return { ok: true, row: null, error: null };
}

function sourceOf(identity) {
  const source = identity?.source;
  if (source === null || typeof source !== "object") return null;
  return {
    kind: source.kind ?? null,
    label: source.label ?? null,
    attempt_id: source.attempt_id ?? null,
    campaign_id: source.campaign_id ?? null,
    canonical_hash: source.canonical_hash ?? null,
    family: source.family ?? null,
    baseline: source.baseline ?? null,
    book: source.book ?? null,
  };
}

function identityOf(identity) {
  const window = identity?.window;
  const reference = identity?.reference;
  return {
    source: sourceOf(identity),
    region: identity?.region ?? null,
    window:
      window === null || typeof window !== "object"
        ? null
        : {
            start: window.start ?? null,
            end: window.end ?? null,
            decision_days: Number.isInteger(window.decision_days) ? window.decision_days : null,
          },
    code_commit: identity?.code_commit ?? null,
    reference:
      reference === null || typeof reference !== "object"
        ? null
        : {
            kind: reference.kind ?? null,
            comparable: reference.comparable === true,
            reason: reference.reason ?? null,
          },
    cost_model: identity?.cost_model ?? null,
  };
}

function sessionEntry(root, sessionId) {
  const directory = join(root, sessionId);
  const stateRead = readJsonLimited(join(directory, "state.json"), DEFAULT_MAX_STATE_BYTES);
  if (!stateRead.ok) {
    return {
      session_id: sessionId,
      ok: false,
      identity: null,
      days_done: null,
      days_total: null,
      days_remaining: null,
      latest_equity_usd: null,
      cumulative_pnl_usd: null,
      daily_net_return: null,
      last_day: null,
      state_error: `state.json: ${stateRead.reason}${stateRead.error === null ? "" : ` (${stateRead.error})`}`,
    };
  }
  const state = stateRead.body;
  if (state === null || typeof state !== "object" || Array.isArray(state)) {
    return malformed(sessionId, "state.json is not a JSON object");
  }
  if (state.run_type !== SESSION_RUN_TYPE) {
    return malformed(sessionId, `state.run_type is ${JSON.stringify(state.run_type)}, not ${SESSION_RUN_TYPE}`);
  }
  const identity = identityOf(state.identity);
  const daysTotal = identity.window?.decision_days ?? null;
  const daysDone = Number.isInteger(state.days_done) ? state.days_done : null;
  const last = lastEventRow(join(directory, "events.jsonl"));
  const lastRow = last.ok ? last.row : null;
  return {
    session_id: sessionId,
    ok: last.ok,
    identity,
    days_done: daysDone,
    days_total: daysTotal,
    days_remaining:
      daysTotal !== null && daysDone !== null ? Math.max(0, daysTotal - daysDone) : null,
    latest_equity_usd: lastRow?.equity_usd ?? state.equity_usd ?? null,
    cumulative_pnl_usd: lastRow?.cumulative_pnl_usd ?? state.cumulative_pnl_usd ?? null,
    daily_net_return: lastRow?.daily_net_return ?? null,
    last_day: lastRow,
    state_error: last.ok ? null : `events.jsonl: ${last.error}`,
  };
}

function malformed(sessionId, reason) {
  return {
    session_id: sessionId,
    ok: false,
    identity: null,
    days_done: null,
    days_total: null,
    days_remaining: null,
    latest_equity_usd: null,
    cumulative_pnl_usd: null,
    daily_net_return: null,
    last_day: null,
    state_error: reason,
  };
}

/**
 * Read every session under the root.
 *
 * @param {string} repoRoot  the repository root (the default root is `<repoRoot>/data/...`)
 * @param {{sessionsDir?: string, tailBytes?: number}} [options]
 * @returns {{available: boolean, reason: string|null, sessions_dir: string, sessions: object[], warnings: string[]}}
 */
export function readPaperSessions(
  repoRoot,
  { sessionsDir = join(repoRoot, SESSIONS_SUBDIR), tailBytes = DEFAULT_EVENT_TAIL_BYTES } = {},
) {
  let entries;
  try {
    const stats = statSync(sessionsDir);
    if (!stats.isDirectory()) {
      return { available: false, reason: "not_a_directory", sessions_dir: SESSIONS_SUBDIR, sessions: [], warnings: [] };
    }
    entries = readdirSync(sessionsDir, { withFileTypes: true });
  } catch (error) {
    return {
      available: false,
      reason: "absent",
      sessions_dir: SESSIONS_SUBDIR,
      sessions: [],
      warnings: [messageOf(error)],
    };
  }
  const sessions = [];
  const warnings = [];
  const ids = entries
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort();
  for (const sessionId of ids) {
    if (!SESSION_ID_RE.test(sessionId)) {
      warnings.push(`ignored a directory named ${JSON.stringify(sessionId)}: not a safe session id`);
      continue;
    }
    try {
      const entry = sessionEntry(sessionsDir, sessionId);
      if (entry.state_error !== null && entry.ok) warnings.push(`${sessionId}: ${entry.state_error}`);
      sessions.push(entry);
    } catch (error) {
      sessions.push(malformed(sessionId, messageOf(error)));
    }
  }
  return { available: true, reason: null, sessions_dir: SESSIONS_SUBDIR, sessions, warnings };
}
