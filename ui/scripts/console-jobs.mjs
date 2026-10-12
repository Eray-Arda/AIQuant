/**
 * The jobs manifest, process liveness and the bounded log tail (the Activity panel's data layer).
 *
 * ## The manifest
 *
 * `data/runs/jobs.json` (gitignored) is the console's convention for "what is running or recently
 * ran". A launcher writes it; the console only ever reads it. Schema (this module is the
 * authority, and `docs/ui.md` restates it):
 *
 * ```json
 * {
 *   "schema_version": 1,
 *   "jobs": [
 *     {
 *       "id": "pb5-baselines-pair",
 *       "label": "PB5 frozen baselines — concurrent pair A + B",
 *       "phase": "0B",
 *       "command": "zsh /tmp/pb5_pair_conc.sh",
 *       "started_at_utc": "2026-10-12T13:33:18Z",
 *       "pid": 41337,
 *       "pid_file": "tmp:pb5_pair_conc.pid",
 *       "log_path": "tmp:pb5_pair_conc.log",
 *       "artifacts": ["reports/pb5/baselines.json", "reports/pb5/baselines.md"],
 *       "expected_completion_utc": null,
 *       "notes": "free text"
 *     }
 *   ]
 * }
 * ```
 *
 * `id`, `label`, `command`, `started_at_utc`, `phase`, `log_path` and `artifacts` are required;
 * `pid` and `pid_file` are each optional but at least one is required for liveness to be
 * *establishable* (with neither, the entry renders an explicit "cannot be established" state
 * rather than a guess). `log_path` and `pid_file` use the `repo:`/`tmp:` root prefixes of
 * `console-paths.mjs`; a bare path is repository-relative.
 *
 * ## The liveness rule (the whole point of this module)
 *
 * A fresh log mtime is NOT liveness. A log file left behind by a dead job keeps its last mtime
 * forever, and for the first minutes of a long run that mtime looks perfectly recent. So:
 *
 *  - the **pid** decides whether the process exists, and a dead pid is *never* reported as running;
 *  - the **log** only ever *corroborates* (did it advance between two observations?) or flags a
 *    stall (alive, but nothing written for a while);
 *  - **advancing is `null` until a second observation exists**, because one sample cannot tell a
 *    growing file from a frozen one. The panel says "not yet observed" rather than "stalled".
 *
 * ## Bounded log tail
 *
 * The tail is the last `maxBytes` bytes (default 8 KiB, ceiling 64 KiB), never the whole file, and
 * the response always states the **byte range actually returned** as `{start, end, total_bytes}`.
 * A partial first line is dropped so the text starts on a line boundary, and the byte range moves
 * with it — the range is of the bytes on screen, not of the bytes read.
 *
 * READ-ONLY: this module opens files for reading and calls `kill(pid, 0)` (a pure existence
 * probe — signal 0 is never delivered). It never spawns a process and never writes anything.
 */
import { closeSync, openSync, readSync, realpathSync, statSync } from "node:fs";

/** The repository-relative manifest path. Gitignored: a launcher owns it, not git. */
export const JOBS_MANIFEST_PATH = "data/runs/jobs.json";

/** Default and maximum tail sizes. A job's log can be enormous; the panel shows a window. */
export const DEFAULT_LOG_TAIL_BYTES = 8 * 1024;
export const MAX_LOG_TAIL_BYTES = 64 * 1024;

/** Liveness verdicts. Each is a statement about what was OBSERVED, never an inference. */
export const VERDICTS = {
  running: "running",
  runningStalled: "running_stalled",
  runningUnconfirmed: "running_unconfirmed",
  notRunning: "not_running",
  unknown: "unknown",
  error: "error",
};

const REQUIRED_JOB_FIELDS = [
  "id",
  "label",
  "phase",
  "command",
  "started_at_utc",
  "log_path",
  "artifacts",
];

/**
 * Validate and normalise one manifest entry.
 *
 * Returns `{job}` or `{error}` — never throws, so one malformed entry cannot hide the rest of
 * the manifest. The caller reports the error in an `invalid` list that the panel renders.
 */
export function normaliseJob(raw, index) {
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    return { error: `jobs[${index}] is not an object` };
  }
  for (const field of REQUIRED_JOB_FIELDS) {
    if (!(field in raw)) return { error: `jobs[${index}] (${raw.id ?? "no id"}) has no "${field}"` };
  }
  if (typeof raw.id !== "string" || raw.id.length === 0) {
    return { error: `jobs[${index}] "id" must be a non-empty string` };
  }
  for (const field of ["label", "phase", "command", "started_at_utc", "log_path"]) {
    if (typeof raw[field] !== "string" || raw[field].length === 0) {
      return { error: `jobs[${index}] (${raw.id}) "${field}" must be a non-empty string` };
    }
  }
  if (!Array.isArray(raw.artifacts) || raw.artifacts.some((a) => typeof a !== "string")) {
    return { error: `jobs[${index}] (${raw.id}) "artifacts" must be an array of strings` };
  }
  if (raw.pid !== undefined && raw.pid !== null && !Number.isInteger(raw.pid)) {
    return { error: `jobs[${index}] (${raw.id}) "pid" must be an integer or null` };
  }
  if (raw.pid_file !== undefined && raw.pid_file !== null && typeof raw.pid_file !== "string") {
    return { error: `jobs[${index}] (${raw.id}) "pid_file" must be a string or null` };
  }
  if (raw.expected_completion_utc !== undefined && raw.expected_completion_utc !== null) {
    if (typeof raw.expected_completion_utc !== "string") {
      return { error: `jobs[${index}] (${raw.id}) "expected_completion_utc" must be a string or null` };
    }
  }

  return {
    job: {
      id: raw.id,
      label: raw.label,
      phase: raw.phase,
      command: raw.command,
      startedAtUtc: raw.started_at_utc,
      pid: raw.pid ?? null,
      pidFile: raw.pid_file ?? null,
      logPath: raw.log_path,
      artifacts: [...raw.artifacts],
      expectedCompletionUtc: raw.expected_completion_utc ?? null,
      notes: typeof raw.notes === "string" ? raw.notes : null,
    },
  };
}

/**
 * Parse the manifest text. Absence is a state, not an error: `{recorded: false}`.
 *
 * A malformed manifest is an error (the operator must know their launcher wrote garbage) while a
 * malformed *entry* is quarantined into `invalid` so the healthy jobs still render.
 */
export function parseJobsManifest(text) {
  let document;
  try {
    document = JSON.parse(text);
  } catch (error) {
    return { ok: false, error: `the manifest is not valid JSON: ${messageOf(error)}` };
  }
  if (typeof document !== "object" || document === null || Array.isArray(document)) {
    return { ok: false, error: "the manifest is not a JSON object" };
  }
  if (document.schema_version !== 1) {
    return {
      ok: false,
      error: `unsupported manifest schema_version: ${JSON.stringify(document.schema_version)} (this console reads 1)`,
    };
  }
  if (!Array.isArray(document.jobs)) {
    return { ok: false, error: 'the manifest has no "jobs" array' };
  }

  const jobs = [];
  const invalid = [];
  document.jobs.forEach((raw, index) => {
    const result = normaliseJob(raw, index);
    if (result.error !== undefined) invalid.push(result.error);
    else jobs.push(result.job);
  });
  return { ok: true, jobs, invalid };
}

/**
 * Probe whether a pid exists.
 *
 * `kill(pid, 0)` performs the permission/existence check and delivers **no** signal, so this is
 * a read-only probe. `EPERM` means the process exists but belongs to another user — that is
 * ALIVE, and reporting it dead would be a lie.
 */
export function pidAlive(pid, { kill = process.kill } = {}) {
  if (!Number.isInteger(pid) || pid <= 0) return null;
  try {
    kill(pid, 0);
    return true;
  } catch (error) {
    if (error && error.code === "EPERM") return true;
    if (error && error.code === "ESRCH") return false;
    return null; // cannot be established (EINVAL, an unknown error) — say so
  }
}

/**
 * In-memory observation history, so "is the log advancing?" can be answered from two samples.
 *
 * Deliberately per-process and never persisted: a fresh console has no history, and the honest
 * answer on its first poll is "not yet observed".
 */
export class LivenessTracker {
  constructor() {
    this.observations = new Map();
  }

  /**
   * Record one observation of a job's log and return whether it advanced since the previous one.
   *
   * @returns {{advancing: boolean|null, previous_at_ms: number|null, observed_window_ms: number|null}}
   */
  observe(jobId, { atMs, logMtimeMs, logSize }) {
    const previous = this.observations.get(jobId) ?? null;
    this.observations.set(jobId, { atMs, logMtimeMs, logSize });

    if (previous === null) {
      return { advancing: null, previous_at_ms: null, observed_window_ms: null };
    }
    // A file that grew, or was written in place, has moved. Size alone would miss an in-place
    // rewrite; mtime alone would miss a writer touching the file without appending. Both.
    const advancing = logSize > previous.logSize || logMtimeMs > previous.logMtimeMs;
    return {
      advancing,
      previous_at_ms: previous.atMs,
      observed_window_ms: Math.max(0, atMs - previous.atMs),
    };
  }
}

/** Read the last `maxBytes` of a file, dropping a partial first line. */
export function readLogTail(absolutePath, maxBytes = DEFAULT_LOG_TAIL_BYTES) {
  const limit = Math.max(1, Math.min(maxBytes, MAX_LOG_TAIL_BYTES));

  let stats;
  try {
    stats = statSync(absolutePath);
  } catch (error) {
    return { present: false, error: messageOf(error) };
  }
  if (!stats.isFile()) return { present: false, error: "not a regular file" };

  const total = stats.size;
  const start = Math.max(0, total - limit);
  const length = total - start;

  let buffer = Buffer.alloc(length);
  if (length > 0) {
    let fd;
    try {
      fd = openSync(absolutePath, "r");
      // Read exactly the window. A short read is reported as such rather than padded.
      let offset = 0;
      while (offset < length) {
        const read = readSync(fd, buffer, offset, length - offset, start + offset);
        if (read <= 0) break;
        offset += read;
      }
      if (offset < length) buffer = buffer.subarray(0, offset);
    } catch (error) {
      return { present: false, error: messageOf(error) };
    } finally {
      if (fd !== undefined) closeSync(fd);
    }
  }

  // A tail that begins mid-line would show a mangled first row; drop it and move the range.
  let returned = buffer;
  if (start > 0 && buffer.length > 0) {
    const newline = buffer.indexOf(0x0a);
    if (newline !== -1) returned = buffer.subarray(newline + 1);
  }

  const returnedStart = total - returned.length;
  return {
    present: true,
    text: returned.toString("utf8"),
    byte_range: {
      start: returnedStart,
      end: total,
      total_bytes: total,
      returned_bytes: returned.length,
    },
    // "truncated" means the log is longer than the window: the panel must say the head is hidden.
    truncated: returnedStart > 0,
    max_bytes: limit,
    mtime_utc: new Date(stats.mtimeMs).toISOString(),
    mtime_ms: stats.mtimeMs,
    size_bytes: total,
  };
}

/**
 * Compose the verdict for one job from its observations.
 *
 * The order of the branches IS the rule: a dead pid returns `not_running` before any log-based
 * reasoning is reached, so no log state can ever produce a "running" claim.
 */
export function livenessVerdict({ pid, pidAlive: alive, logPresent, advancing, logError }) {
  if (pid === null) {
    return {
      verdict: VERDICTS.unknown,
      basis: "no pid and no pid_file in the manifest entry, so process liveness cannot be established",
    };
  }
  if (alive === null) {
    return {
      verdict: VERDICTS.error,
      basis: `the existence of pid ${pid} could not be established`,
    };
  }
  if (alive === false) {
    return {
      verdict: VERDICTS.notRunning,
      basis: `pid ${pid} does not exist (the process has exited)`,
    };
  }
  if (!logPresent) {
    return {
      verdict: VERDICTS.runningUnconfirmed,
      basis: `pid ${pid} is alive but the log could not be read (${logError ?? "unknown"}), so output cannot be corroborated`,
    };
  }
  if (advancing === null) {
    return {
      verdict: VERDICTS.runningUnconfirmed,
      basis: `pid ${pid} is alive; the log has not been observed twice yet, so "advancing" is not claimed`,
    };
  }
  if (advancing === false) {
    return {
      verdict: VERDICTS.runningStalled,
      basis: `pid ${pid} is alive, but the log did not grow between the two observations`,
    };
  }
  return { verdict: VERDICTS.running, basis: `pid ${pid} is alive and the log advanced between the two observations` };
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error);
}

export { realpathSync };
