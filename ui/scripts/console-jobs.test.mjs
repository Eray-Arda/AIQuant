/**
 * The jobs manifest, liveness and the bounded log tail.
 *
 * The load-bearing test in this file is the one about **truthfulness**: a job whose pid is dead is
 * never reported as running, however fresh its log file looks. That is the failure the panel exists
 * to avoid — a dead run that keeps showing "running" because its log was written a minute ago.
 */
// @vitest-environment node
import { mkdtempSync, rmSync, writeFileSync, appendFileSync, utimesSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  JOBS_MANIFEST_PATH,
  LivenessTracker,
  MAX_LOG_TAIL_BYTES,
  VERDICTS,
  livenessVerdict,
  normaliseJob,
  parseJobsManifest,
  pidAlive,
  readLogTail,
} from "./console-jobs.mjs";

const MANIFEST = {
  schema_version: 1,
  jobs: [
    {
      id: "pb5-baselines-pair",
      label: "PB5 frozen baselines — concurrent pair A + B",
      phase: "0B",
      command: "zsh /tmp/pb5_pair_conc.sh",
      started_at_utc: "2026-10-12T13:33:18Z",
      pid: 41337,
      pid_file: "tmp:pb5_pair_conc.pid",
      log_path: "tmp:pb5_pair_conc.log",
      artifacts: ["reports/pb5/baselines.json", "reports/pb5/baselines.md", "reports/pb5/baseline_freeze.json"],
      expected_completion_utc: null,
      notes: "attempt 2",
    },
  ],
};

function withTempDir(body) {
  const directory = mkdtempSync(join(tmpdir(), "aiquant-jobs-test-"));
  try {
    return body(directory);
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}

describe("the manifest path", () => {
  it("is the documented gitignored convention", () => {
    expect(JOBS_MANIFEST_PATH).toBe("data/runs/jobs.json");
  });
});

describe("parseJobsManifest", () => {
  it("accepts a well-formed manifest and normalises the entry", () => {
    const parsed = parseJobsManifest(JSON.stringify(MANIFEST));
    expect(parsed.ok).toBe(true);
    expect(parsed.invalid).toEqual([]);
    expect(parsed.jobs).toHaveLength(1);
    const job = parsed.jobs[0];
    expect(job.id).toBe("pb5-baselines-pair");
    expect(job.startedAtUtc).toBe("2026-10-12T13:33:18Z");
    expect(job.pidFile).toBe("tmp:pb5_pair_conc.pid");
    expect(job.artifacts).toEqual(["reports/pb5/baselines.json", "reports/pb5/baselines.md", "reports/pb5/baseline_freeze.json"]);
    expect(job.expectedCompletionUtc).toBeNull();
  });

  it("accepts an empty jobs array as a recorded-but-empty manifest, not an error", () => {
    const parsed = parseJobsManifest(JSON.stringify({ schema_version: 1, jobs: [] }));
    expect(parsed.ok).toBe(true);
    expect(parsed.jobs).toEqual([]);
  });

  it("refuses a body that is not JSON", () => {
    const parsed = parseJobsManifest("{oops");
    expect(parsed.ok).toBe(false);
    expect(parsed.error).toContain("not valid JSON");
  });

  it("refuses a schema_version other than 1", () => {
    const parsed = parseJobsManifest(JSON.stringify({ schema_version: 2, jobs: [] }));
    expect(parsed.ok).toBe(false);
    expect(parsed.error).toContain("unsupported manifest schema_version");
  });

  it("refuses a document with no jobs array", () => {
    const parsed = parseJobsManifest(JSON.stringify({ schema_version: 1 }));
    expect(parsed.ok).toBe(false);
    expect(parsed.error).toContain('no "jobs" array');
  });

  it("quarantines a bad entry and keeps the healthy ones", () => {
    const parsed = parseJobsManifest(
      JSON.stringify({ schema_version: 1, jobs: [{ id: "no-fields" }, MANIFEST.jobs[0]] }),
    );
    expect(parsed.ok).toBe(true);
    expect(parsed.jobs).toHaveLength(1);
    expect(parsed.invalid).toHaveLength(1);
    expect(parsed.invalid[0]).toContain('has no "label"');
  });
});

describe("normaliseJob", () => {
  it("requires the documented fields", () => {
    for (const field of ["id", "label", "phase", "command", "started_at_utc", "log_path", "artifacts"]) {
      const entry = { ...MANIFEST.jobs[0] };
      delete entry[field];
      expect(normaliseJob(entry, 0).error).toContain(field);
    }
  });

  it("refuses a non-integer pid and a non-array artifacts", () => {
    expect(normaliseJob({ ...MANIFEST.jobs[0], pid: "41337" }, 0).error).toContain('"pid" must be an integer');
    expect(normaliseJob({ ...MANIFEST.jobs[0], artifacts: "reports/x.json" }, 0).error).toContain('"artifacts" must be an array');
  });

  it("allows a job with neither pid nor pid_file — it is the entry, not the schema, that fails", () => {
    const entry = { ...MANIFEST.jobs[0] };
    delete entry.pid;
    delete entry.pid_file;
    const result = normaliseJob(entry, 0);
    expect(result.error).toBeUndefined();
    expect(result.job.pid).toBeNull();
    expect(result.job.pidFile).toBeNull();
  });
});

describe("pidAlive", () => {
  it("reports a live process as alive", () => {
    expect(pidAlive(process.pid)).toBe(true);
  });

  it("reports a dead pid as dead", () => {
    const killed = () => {
      const error = new Error("no such process");
      error.code = "ESRCH";
      throw error;
    };
    expect(pidAlive(999999, { kill: killed })).toBe(false);
  });

  it("treats EPERM as ALIVE — the process exists, we simply may not signal it", () => {
    const refused = () => {
      const error = new Error("operation not permitted");
      error.code = "EPERM";
      throw error;
    };
    expect(pidAlive(1, { kill: refused })).toBe(true);
  });

  it("returns null when existence cannot be established", () => {
    const weird = () => {
      const error = new Error("unexpected");
      error.code = "EINVAL";
      throw error;
    };
    expect(pidAlive(1234, { kill: weird })).toBeNull();
    expect(pidAlive(0)).toBeNull();
    expect(pidAlive(-1)).toBeNull();
    expect(pidAlive(null)).toBeNull();
  });

  it("probes with signal 0, which delivers nothing", () => {
    const calls = [];
    pidAlive(4242, { kill: (pid, signal) => calls.push([pid, signal]) });
    expect(calls).toEqual([[4242, 0]]);
  });
});

describe("LivenessTracker", () => {
  it("cannot claim advancing from a single observation", () => {
    const tracker = new LivenessTracker();
    const first = tracker.observe("job", { atMs: 1000, logMtimeMs: 900, logSize: 10 });
    expect(first.advancing).toBeNull();
    expect(first.previous_at_ms).toBeNull();
    expect(first.observed_window_ms).toBeNull();
  });

  it("claims advancing only when the file grew or was written", () => {
    const tracker = new LivenessTracker();
    tracker.observe("job", { atMs: 1000, logMtimeMs: 900, logSize: 10 });
    expect(tracker.observe("job", { atMs: 2000, logMtimeMs: 1900, logSize: 20 }).advancing).toBe(true);

    const still = new LivenessTracker();
    still.observe("job", { atMs: 1000, logMtimeMs: 900, logSize: 10 });
    const second = still.observe("job", { atMs: 2000, logMtimeMs: 900, logSize: 10 });
    expect(second.advancing).toBe(false);
    expect(second.observed_window_ms).toBe(1000);
  });

  it("counts an in-place rewrite (same size, newer mtime) as advancing", () => {
    const tracker = new LivenessTracker();
    tracker.observe("job", { atMs: 1000, logMtimeMs: 900, logSize: 10 });
    expect(tracker.observe("job", { atMs: 2000, logMtimeMs: 1500, logSize: 10 }).advancing).toBe(true);
  });

  it("tracks each job separately", () => {
    const tracker = new LivenessTracker();
    tracker.observe("a", { atMs: 1000, logMtimeMs: 900, logSize: 10 });
    expect(tracker.observe("b", { atMs: 1000, logMtimeMs: 900, logSize: 10 }).advancing).toBeNull();
  });
});

describe("livenessVerdict — the truthfulness rule", () => {
  it("NEVER reports a dead pid as running, however fresh the log is", () => {
    const verdict = livenessVerdict({
      pid: 41337,
      pidAlive: false,
      logPresent: true,
      advancing: true, // the log is growing, yet the process is gone
      logError: null,
    });
    expect(verdict.verdict).toBe(VERDICTS.notRunning);
    expect(verdict.basis).toContain("does not exist");
  });

  it("reports a dead pid as not running even when the log has not been observed twice", () => {
    expect(livenessVerdict({ pid: 1, pidAlive: false, logPresent: true, advancing: null }).verdict).toBe(VERDICTS.notRunning);
  });

  it("reports a dead pid as not running even when the log is unreadable", () => {
    expect(
      livenessVerdict({ pid: 1, pidAlive: false, logPresent: false, advancing: null, logError: "ENOENT" }).verdict,
    ).toBe(VERDICTS.notRunning);
  });

  it("reports running only when the pid is alive AND the log advanced", () => {
    expect(livenessVerdict({ pid: 1, pidAlive: true, logPresent: true, advancing: true }).verdict).toBe(VERDICTS.running);
  });

  it("reports a stall, not a run, when the pid is alive but the log did not advance", () => {
    const verdict = livenessVerdict({ pid: 1, pidAlive: true, logPresent: true, advancing: false });
    expect(verdict.verdict).toBe(VERDICTS.runningStalled);
    expect(verdict.basis).toContain("did not grow");
  });

  it("refuses to claim advancing before a second observation exists", () => {
    const verdict = livenessVerdict({ pid: 1, pidAlive: true, logPresent: true, advancing: null });
    expect(verdict.verdict).toBe(VERDICTS.runningUnconfirmed);
    expect(verdict.basis).toContain('not claimed');
  });

  it("says so when no pid was recorded rather than guessing from the log", () => {
    const verdict = livenessVerdict({ pid: null, pidAlive: null, logPresent: true, advancing: true });
    expect(verdict.verdict).toBe(VERDICTS.unknown);
    expect(verdict.basis).toContain("cannot be established");
  });

  it("reports an error when the pid's existence could not be established", () => {
    expect(livenessVerdict({ pid: 7, pidAlive: null, logPresent: true, advancing: true }).verdict).toBe(VERDICTS.error);
  });
});

describe("readLogTail", () => {
  it("reads the whole file when it is smaller than the window, with the range stated", () => {
    withTempDir((directory) => {
      const path = join(directory, "small.log");
      writeFileSync(path, "line one\nline two\n");
      const tail = readLogTail(path, 8192);
      expect(tail.present).toBe(true);
      expect(tail.text).toBe("line one\nline two\n");
      expect(tail.byte_range).toEqual({ start: 0, end: 18, total_bytes: 18, returned_bytes: 18 });
      expect(tail.truncated).toBe(false);
    });
  });

  it("returns at most the window, and drops the partial first line so the range describes the screen", () => {
    withTempDir((directory) => {
      const path = join(directory, "big.log");
      writeFileSync(path, "AAAAAAAAAA\nBBBBBBBBBB\nCCCCCCCCCC\n");
      const tail = readLogTail(path, 15);
      // The last 15 bytes are "BBBBBBBBB\nCCCCCCCCCC\n" — the partial "BBBBBBBBB" is dropped.
      expect(tail.text).toBe("CCCCCCCCCC\n");
      expect(tail.byte_range.end).toBe(33);
      expect(tail.byte_range.start).toBe(22);
      expect(tail.byte_range.total_bytes).toBe(33);
      expect(tail.byte_range.returned_bytes).toBe(11);
      expect(tail.truncated).toBe(true);
    });
  });

  it("never reads beyond the ceiling, whatever the caller asks for", () => {
    withTempDir((directory) => {
      const path = join(directory, "huge.log");
      writeFileSync(path, "x".repeat(1024) + "\n");
      const tail = readLogTail(path, 10 * 1024 * 1024);
      expect(tail.max_bytes).toBe(MAX_LOG_TAIL_BYTES);
      expect(tail.text.length).toBeLessThanOrEqual(MAX_LOG_TAIL_BYTES + 1);
    });
  });

  it("reports a missing file as absent rather than empty", () => {
    const tail = readLogTail(join(tmpdir(), "aiquant-does-not-exist.log"));
    expect(tail.present).toBe(false);
    expect(tail.error).toBeTruthy();
    expect(tail.text).toBeUndefined();
  });

  it("refuses a directory", () => {
    withTempDir((directory) => {
      const tail = readLogTail(directory);
      expect(tail.present).toBe(false);
      expect(tail.error).toBe("not a regular file");
    });
  });

  it("reports the mtime it observed, so a viewer can judge freshness", () => {
    withTempDir((directory) => {
      const path = join(directory, "stamped.log");
      writeFileSync(path, "hello\n");
      utimesSync(path, new Date("2026-10-12T13:00:00Z"), new Date("2026-10-12T13:00:00Z"));
      const tail = readLogTail(path, 8192);
      expect(tail.mtime_utc).toBe("2026-10-12T13:00:00.000Z");
      expect(tail.size_bytes).toBe(6);
    });
  });

  it("follows a growing file: the window moves and the total stays honest", () => {
    withTempDir((directory) => {
      const path = join(directory, "grow.log");
      writeFileSync(path, "first\n");
      const one = readLogTail(path, 8192);
      appendFileSync(path, "second\n");
      const two = readLogTail(path, 8192);
      expect(one.byte_range.total_bytes).toBe(6);
      expect(two.byte_range.total_bytes).toBe(13);
      expect(two.text).toBe("first\nsecond\n");
    });
  });
});

describe("the seeded manifest entry for the running pair", () => {
  it("is the entry the console documents, and it round-trips", () => {
    withTempDir((directory) => {
      const runs = join(directory, "data", "runs");
      mkdirSync(runs, { recursive: true });
      writeFileSync(join(runs, "jobs.json"), JSON.stringify(MANIFEST, null, 2) + "\n");
      const parsed = parseJobsManifest(JSON.stringify(MANIFEST));
      expect(parsed.ok).toBe(true);
      const job = parsed.jobs[0];
      expect(job.command).toBe("zsh /tmp/pb5_pair_conc.sh");
      expect(job.logPath).toBe("tmp:pb5_pair_conc.log");
      expect(job.artifacts).toContain("reports/pb5/baseline_freeze.json");
      expect(job.phase).toBe("0B");
    });
  });
});
