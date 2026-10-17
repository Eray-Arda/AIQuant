/**
 * The console service over real HTTP.
 *
 * These tests start the service on an ephemeral loopback port and talk to it with `fetch`, so what
 * is exercised is the actual request path: the method guard, the routing, the JSON envelope, the
 * path refusals and the honest states.
 *
 * Three properties are asserted against the service's own source, because they are absence
 * properties that no request can demonstrate:
 *
 *  - **no shell execution** — `node:child_process` is never imported and no process is ever spawned;
 *  - **no write relative to the repository** — the only filesystem writes are registry snapshots
 *    inside the service's own temporary directory, and the only `child_process`-free process call is
 *    `process.kill(pid, 0)`, a signal-0 existence probe;
 *  - **no dependency** — the only imports are Node built-ins and the v1 middleware.
 */
// @vitest-environment node
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { buildRegistry, disposeRegistry } from "./test-registry-fixture.mjs";
import { CONSOLE_BASE, ENDPOINTS, createConsoleService } from "./console-server.mjs";

const running = [];

/** Start the service on an ephemeral 127.0.0.1 port and return its base URL. */
async function startService(options) {
  const service = createConsoleService(options);
  const server = createServer((request, response) => service.handle(request, response));
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  running.push(server);
  return { base: `http://127.0.0.1:${port}`, service, server };
}

afterEach(async () => {
  await Promise.all(
    running.splice(0).map((server) => new Promise((resolve) => server.close(() => resolve(undefined)))),
  );
});

/** A scratch "repository" plus a temp directory, cleaned up by the caller. */
function scratch() {
  const root = mkdtempSync(join(tmpdir(), "aiquant-console-repo-"));
  return {
    root,
    dispose: () => rmSync(root, { recursive: true, force: true }),
  };
}

/** The seeded manifest entry for the PB5 pair, pointing at a log this test can write to. */
function pairManifest({ pid, logPath }) {
  return {
    schema_version: 1,
    jobs: [
      {
        id: "pb5-baselines-pair",
        label: "PB5 frozen baselines — concurrent pair A + B",
        phase: "0B",
        command: "zsh /tmp/pb5_pair_conc.sh",
        started_at_utc: "2026-10-12T13:33:18Z",
        pid,
        pid_file: null,
        log_path: logPath,
        artifacts: ["reports/pb5/baselines.json", "reports/pb5/baselines.md", "reports/pb5/baseline_freeze.json"],
        expected_completion_utc: null,
        notes: "attempt 2, detached",
      },
    ],
  };
}

describe("the method guard", () => {
  it("answers GET and HEAD and refuses every other method with 405 and Allow", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      for (const path of ["/console/about", "/console/overview", "/console/activity", "/console/trials", "/console/findings", "/console/campaigns", "/console/p2chain", "/console/p2overview", "/console/paper/sessions"]) {
        expect((await fetch(`${base}${path}`)).status).toBe(200);
        const head = await fetch(`${base}${path}`, { method: "HEAD" });
        expect(head.status).toBe(200);
        expect(head.headers.get("content-length")).toBeTruthy();

        for (const method of ["POST", "PUT", "DELETE", "PATCH", "OPTIONS"]) {
          const response = await fetch(`${base}${path}`, { method });
          expect(response.status).toBe(405);
          expect(response.headers.get("allow")).toBe("GET, HEAD");
          await response.text();
        }
      }
    } finally {
      repo.dispose();
    }
  });

  it("returns a HEAD response with no body", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      const response = await fetch(`${base}/console/about`, { method: "HEAD" });
      expect(response.status).toBe(200);
      expect(await response.text()).toBe("");
    } finally {
      repo.dispose();
    }
  });

  it("refuses a write to the artifact surface too", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      for (const method of ["POST", "PUT", "DELETE"]) {
        const response = await fetch(`${base}/artifacts/reports/gate_a/gate_a.json`, { method });
        expect(response.status).toBe(405);
        await response.text();
      }
    } finally {
      repo.dispose();
    }
  });
});

describe("the JSON envelope", () => {
  it("marks every response no-store, nosniff, and sandboxed", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      const response = await fetch(`${base}/console/about`);
      expect(response.headers.get("content-type")).toBe("application/json; charset=utf-8");
      expect(response.headers.get("cache-control")).toBe("no-store");
      expect(response.headers.get("x-content-type-options")).toBe("nosniff");
      expect(response.headers.get("content-security-policy")).toBe("default-src 'none'; sandbox");
      await response.json();
    } finally {
      repo.dispose();
    }
  });

  it("answers an unknown console route with a uniform 404", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      const response = await fetch(`${base}/console/nope`);
      expect(response.status).toBe(404);
      expect(await response.json()).toEqual({ error: "not_found", path: "/console/nope" });
    } finally {
      repo.dispose();
    }
  });
});

describe("/console/about", () => {
  it("states the read-only contract as data", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      const about = await (await fetch(`${base}/console/about`)).json();
      expect(about.read_only).toBe(true);
      expect(about.methods).toEqual(["GET", "HEAD"]);
      expect(about.guarantees.join(" ")).toContain("no shell execution");
      expect(about.guarantees.join(" ")).toContain("mode=ro");
      expect(about.guarantees.join(" ")).toContain("127.0.0.1");
      expect(about.roots.registry_path).toContain("registry.sqlite");
    } finally {
      repo.dispose();
    }
  });

  it("lists every endpoint it serves", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      const about = await (await fetch(`${base}/console/about`)).json();
      expect(about.endpoints.map((entry) => entry.path)).toEqual([
        "/console/about",
        "/console/overview",
        "/console/activity",
        "/console/trials",
        "/console/findings",
        "/console/campaigns",
        "/console/p2chain",
        "/console/p2overview",
        "/console/paper/sessions",
        "/artifacts/*",
        "/*",
      ]);
    } finally {
      repo.dispose();
    }
  });
});

describe("absent data renders an honest state, never a zero", () => {
  it("says no jobs manifest is recorded", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      const activity = await (await fetch(`${base}/console/activity`)).json();
      expect(activity.recorded).toBe(false);
      expect(activity.jobs).toEqual([]);
      expect(activity.manifest).toEqual({ path: expect.stringContaining("jobs.json"), present: false });
    } finally {
      repo.dispose();
    }
  });

  it("says the registry is absent rather than showing zero candidates", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      const trials = await (await fetch(`${base}/console/trials`)).json();
      expect(trials.available).toBe(false);
      expect(trials.reason).toBe("absent");
      expect(trials.candidates).toBeUndefined();
    } finally {
      repo.dispose();
    }
  });

  it("says the campaign records are absent, and names the convention that would produce them", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      const campaigns = await (await fetch(`${base}/console/campaigns`)).json();
      expect(campaigns.records.available).toBe(false);
      expect(campaigns.records.reason).toBe("absent");
      expect(campaigns.records.default_path_note).toContain("--records-out");
      // Gate C does not exist yet, and the panel says which of its 21 properties are missing.
      expect(campaigns.gate_c.available).toBe(false);
      expect(campaigns.gate_c.required).toHaveLength(21);
    } finally {
      repo.dispose();
    }
  });

  it("reports the overview's absent sources without inventing counts", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      const overview = await (await fetch(`${base}/console/overview`)).json();
      expect(overview.activity.recorded).toBe(false);
      expect(overview.activity.jobs).toBe(0);
      expect(overview.trials.available).toBe(false);
      expect(overview.trials.candidates).toBe(0);
      expect(overview.campaigns.available).toBe(false);
      expect(overview.campaigns.gate_c_required_properties).toBe(21);
      expect(overview.campaigns.gate_c_present_properties).toBe(0);
    } finally {
      repo.dispose();
    }
  });
});

describe("liveness over HTTP — a dead pid is never running", () => {
  it("reports the running pair as running once the log has been observed advancing", async () => {
    const repo = scratch();
    const fixture = buildRegistry({});
    const logPath = join(tmpdir(), `aiquant-console-${process.pid}.log`);
    const manifestPath = join(repo.root, "data", "runs", "jobs.json");
    try {
      writeFileSync(logPath, "== PB5 A + B concurrent 2026-10-12T13:33:18Z ==\n");
      mkdirSync(join(repo.root, "data", "runs"), { recursive: true });
      writeFileSync(manifestPath, JSON.stringify(pairManifest({ pid: process.pid, logPath })));

      const { base } = await startService({
        repoRoot: repo.root,
        registryPath: fixture.path,
        manifestPath,
        tempDir: join(repo.root, "temp"),
      });

      // First poll: the pid is alive but the log has not been observed twice, so the console must
      // NOT yet claim "advancing".
      const first = await (await fetch(`${base}/console/activity`)).json();
      const job = first.jobs[0];
      expect(job.pid_alive).toBe(true);
      expect(job.log_advancing).toBeNull();
      expect(job.verdict).toBe("running_unconfirmed");
      expect(job.verdict_basis).toContain("not claimed");
      expect(job.log.byte_range.total_bytes).toBe(48);
      expect(job.log.truncated).toBe(false);
      expect(job.elapsed_seconds).toBeGreaterThan(0);

      // The job writes to its log, and the second poll can corroborate.
      appendFileSync(logPath, "worker 1: 4200 s elapsed\n");
      const second = await (await fetch(`${base}/console/activity`)).json();
      expect(second.jobs[0].log_advancing).toBe(true);
      expect(second.jobs[0].verdict).toBe("running");
      expect(second.jobs[0].log.text).toContain("worker 1: 4200 s elapsed");
      expect(second.jobs[0].observed_window_seconds).toBeGreaterThanOrEqual(0);
    } finally {
      rmSync(logPath, { force: true });
      disposeRegistry(fixture.directory);
      repo.dispose();
    }
  });

  it("reports a dead pid as not running even though its log file is present and recent", async () => {
    const repo = scratch();
    const logPath = join(tmpdir(), `aiquant-console-dead-${process.pid}.log`);
    const manifestPath = join(repo.root, "data", "runs", "jobs.json");
    try {
      // A log written moments ago by a process that has since died: the exact trap.
      writeFileSync(logPath, "PB5 CONCURRENT PAIR DONE\n");
      mkdirSync(join(repo.root, "data", "runs"), { recursive: true });
      writeFileSync(manifestPath, JSON.stringify(pairManifest({ pid: 999999, logPath })));

      const { base } = await startService({ repoRoot: repo.root, manifestPath, tempDir: join(repo.root, "temp") });
      const activity = await (await fetch(`${base}/console/activity`)).json();
      const job = activity.jobs[0];

      expect(job.pid_alive).toBe(false);
      expect(job.verdict).toBe("not_running");
      expect(job.verdict_basis).toContain("does not exist");
      // The log is still shown — hiding it would conceal the evidence — but it is not liveness.
      expect(job.log.present).toBe(true);
      expect(job.log.text).toContain("PAIR DONE");
      expect(job.log.seconds_since_last_write).toBeLessThan(600);
    } finally {
      rmSync(logPath, { force: true });
      repo.dispose();
    }
  });

  it("bounds the log tail and states the byte range it returned", async () => {
    const repo = scratch();
    const logPath = join(tmpdir(), `aiquant-console-tail-${process.pid}.log`);
    const manifestPath = join(repo.root, "data", "runs", "jobs.json");
    try {
      const line = "x".repeat(99) + "\n"; // exactly 100 bytes
      writeFileSync(logPath, line.repeat(500)); // 50 000 bytes
      mkdirSync(join(repo.root, "data", "runs"), { recursive: true });
      writeFileSync(manifestPath, JSON.stringify(pairManifest({ pid: process.pid, logPath })));

      const { base } = await startService({
        repoRoot: repo.root,
        manifestPath,
        tempDir: join(repo.root, "temp"),
        logTailBytes: 1024,
      });
      const job = (await (await fetch(`${base}/console/activity`)).json()).jobs[0];

      expect(job.log.truncated).toBe(true);
      expect(job.log.byte_range.total_bytes).toBe(50_000);
      expect(job.log.byte_range.returned_bytes).toBeLessThanOrEqual(1024);
      // The range describes the bytes on screen, and it ends at the file's end.
      expect(job.log.byte_range.end).toBe(50_000);
      expect(job.log.byte_range.start).toBe(50_000 - job.log.byte_range.returned_bytes);
      expect(job.log.text).not.toContain("x".repeat(200)); // it really is a window, not the file
    } finally {
      rmSync(logPath, { force: true });
      repo.dispose();
    }
  });

  it("refuses a job path outside the allowed roots", async () => {
    const repo = scratch();
    const manifestPath = join(repo.root, "data", "runs", "jobs.json");
    try {
      mkdirSync(join(repo.root, "data", "runs"), { recursive: true });
      writeFileSync(
        manifestPath,
        JSON.stringify(pairManifest({ pid: process.pid, logPath: "repo:../../../../etc/hosts" })),
      );
      const { base } = await startService({ repoRoot: repo.root, manifestPath, tempDir: join(repo.root, "temp") });
      const job = (await (await fetch(`${base}/console/activity`)).json()).jobs[0];
      expect(job.log.present).toBe(false);
      expect(job.log.error).toContain("refused");
      expect(job.log.text).toBeNull();
    } finally {
      repo.dispose();
    }
  });

  it("reports an artifact the job has not written as ABSENT, not as refused", async () => {
    const repo = scratch();
    const logPath = join(tmpdir(), `aiquant-console-artifact-${process.pid}.log`);
    const manifestPath = join(repo.root, "data", "runs", "jobs.json");
    try {
      writeFileSync(logPath, "running\n");
      mkdirSync(join(repo.root, "data", "runs"), { recursive: true });
      // `reports/pb5/` does not exist in this scratch repository: the pair has not written yet.
      writeFileSync(manifestPath, JSON.stringify(pairManifest({ pid: process.pid, logPath })));
      const { base } = await startService({ repoRoot: repo.root, manifestPath, tempDir: join(repo.root, "temp") });
      const job = (await (await fetch(`${base}/console/activity`)).json()).jobs[0];

      const baselines = job.artifacts.find((artifact) => artifact.path === "reports/pb5/baselines.json");
      // The distinction matters: "absent" is the ordinary not-yet-produced state, while "refused"
      // would tell the viewer the console declined to look.
      expect(baselines.state).toBe("absent");
      expect(baselines.basis).toBe("not produced yet");

      // And an artifact that DOES exist is served, with its size and a link to the bytes.
      mkdirSync(join(repo.root, "reports", "pb5"), { recursive: true });
      writeFileSync(join(repo.root, "reports", "pb5", "baselines.md"), "# baselines\n");
      const refreshed = (await (await fetch(`${base}/console/activity`)).json()).jobs[0];
      const md = refreshed.artifacts.find((artifact) => artifact.path === "reports/pb5/baselines.md");
      expect(md.state).toBe("present");
      expect(md.url).toBe("/artifacts/reports/pb5/baselines.md");
    } finally {
      rmSync(logPath, { force: true });
      repo.dispose();
    }
  });

  it("says a start time in the future is probably not UTC, rather than showing zero elapsed", async () => {
    const repo = scratch();
    const logPath = join(tmpdir(), `aiquant-console-future-${process.pid}.log`);
    const manifestPath = join(repo.root, "data", "runs", "jobs.json");
    try {
      writeFileSync(logPath, "running\n");
      mkdirSync(join(repo.root, "data", "runs"), { recursive: true });
      const manifest = pairManifest({ pid: process.pid, logPath });
      // A local time written where UTC was meant — the mistake this guard exists to surface.
      manifest.jobs[0].started_at_utc = "2099-01-01T00:00:00Z";
      writeFileSync(manifestPath, JSON.stringify(manifest));

      const { base } = await startService({ repoRoot: repo.root, manifestPath, tempDir: join(repo.root, "temp") });
      const job = (await (await fetch(`${base}/console/activity`)).json()).jobs[0];

      expect(job.started_in_future).toBe(true);
      expect(job.elapsed_seconds).toBeNull();
      expect(job.elapsed_note).toContain("in the future");
      expect(job.elapsed_note).toContain("not UTC");
    } finally {
      rmSync(logPath, { force: true });
      repo.dispose();
    }
  });
});

describe("the registry over HTTP", () => {
  it("renders candidates with their DSL source and honest tallies", async () => {
    const repo = scratch();
    const fixture = buildRegistry({ withHoldoutReceipt: true });
    try {
      const { base } = await startService({ repoRoot: repo.root, registryPath: fixture.path, tempDir: join(repo.root, "temp") });
      const trials = await (await fetch(`${base}/console/trials`)).json();
      expect(trials.available).toBe(true);
      expect(trials.candidates).toHaveLength(3);
      expect(trials.candidates[0].canonical_dsl).toContain("strategy: trend_v1");
      expect(trials.candidates[0].family).toBe("cross_sectional_reversal");
      expect(trials.tallies.by_state.frozen_for_validation).toBe(1);
      expect(trials.lifecycle.states).toHaveLength(12);
      expect(trials.lifecycle.transitions).toHaveLength(12);
      expect(trials.source.sha256).toMatch(/^[0-9a-f]{64}$/);
    } finally {
      disposeRegistry(fixture.directory);
      repo.dispose();
    }
  });

  it("serves the findings the registry and the campaign records support", async () => {
    const repo = scratch();
    const fixture = buildRegistry({ withHoldoutReceipt: true });
    try {
      const { base } = await startService({ repoRoot: repo.root, registryPath: fixture.path, tempDir: join(repo.root, "temp") });
      const findings = await (await fetch(`${base}/console/findings`)).json();

      expect(findings.promoted.candidates).toHaveLength(1);
      expect(findings.promoted.candidates[0].state).toBe("frozen_for_validation");
      expect(findings.holdout.recorded_reads).toBe(1);
      expect(findings.holdout.status).toBe("used");
      expect(findings.holdout.receipts[0].holdout_id).toBe("holdout-2026");
      // The two declared-but-unbuilt records are named with their own reasons, not lumped together.
      const reasons = findings.absent.map((entry) => entry.reason);
      expect(reasons.some((reason) => reason.includes("P3 shortlist freeze"))).toBe(true);
      expect(reasons.some((reason) => reason.includes("P6 Phase-1 record"))).toBe(true);
    } finally {
      disposeRegistry(fixture.directory);
      repo.dispose();
    }
  });

  it("says no holdout read has been recorded when there are no receipt rows", async () => {
    const repo = scratch();
    const fixture = buildRegistry({ withHoldoutReceipt: false });
    try {
      const { base } = await startService({ repoRoot: repo.root, registryPath: fixture.path, tempDir: join(repo.root, "temp") });
      const findings = await (await fetch(`${base}/console/findings`)).json();
      expect(findings.holdout.recorded_reads).toBe(0);
      expect(findings.holdout.status).toBe("never_used");
      expect(findings.holdout.status_basis).toContain("no holdout_access_receipt row");
      expect(findings.holdout.never_used_reason).toContain("PD51");
    } finally {
      disposeRegistry(fixture.directory);
      repo.dispose();
    }
  });
});

describe("the campaign records over HTTP", () => {
  it("renders the stage counts, the critic block and null-with-key runtime_cost", async () => {
    const repo = scratch();
    const recordsPath = join(repo.root, "data", "reports", "campaigns", "records.json");
    try {
      mkdirSync(join(repo.root, "data", "reports", "campaigns"), { recursive: true });
      // A fixture-shaped record: the keys a real record carries, at fixture scale.
      writeFileSync(
        recordsPath,
        JSON.stringify([
          {
            campaign_id: "cal-zero-edge-0001",
            world: "zero_edge",
            design: "zero_edge",
            design_role: "principal",
            scale: "fixture_scale",
            campaign_seed: 4242,
            code_commit: "0".repeat(40),
            reached_primary_test: true,
            critic: {
              reviewed: 12,
              reviewed_reason: null,
              accepted: 4,
              refused: 8,
              refused_per_check: { depends_on_unavailable_inputs: 8 },
              board: [
                {
                  attempt_id: "att-0001",
                  family: "trend",
                  variant: "trend_v1",
                  accepted: true,
                  failed_checks: [],
                  detail: "mechanism coherence: pass",
                },
                {
                  attempt_id: "att-0002",
                  family: "past_funding_interaction",
                  variant: "carry_v1",
                  accepted: false,
                  failed_checks: ["depends_on_unavailable_inputs"],
                  detail: "the C3 panel carries close, eligible and quote_volume only",
                },
              ],
            },
            promotion: { R_b: 4, I_b: 1, final_decision: null, final_decision_reason: "final_decision_is_phase_1_only" },
            stages: [
              { stage: 0, name: "admission", reaching: 12, rejected: 0, passed_to_next: 12 },
              { stage: 7, name: "shortlist_cap", order: 6, reaching: 4, frozen_families: 3, held_for_shortlist_cap: 1, cap: 3 },
            ],
            candidate_level_pass_rates: [{ gate: "primary_test", reached: 4, passed: 4, rate: "4/4" }],
            frozen_families: ["trend", "funding_carry", "cross_sectional_reversal"],
            held_families: [{ family: "volatility", reason: "shortlist_cap_held" }],
            runtime_cost: null,
            proposer_policy_version: "scripted-pd40-v1",
            proposer_seed: null,
            proposer_seed_reason: "deterministic_scripted_proposer_no_rng",
            critic_version: "scripted-critic-v1",
            prompt_hash: null,
            prompt_hash_reason: "no_llm_in_0c",
          },
        ]),
      );

      const { base } = await startService({ repoRoot: repo.root, recordsPath, tempDir: join(repo.root, "temp") });
      const payload = await (await fetch(`${base}/console/campaigns`)).json();

      expect(payload.records.available).toBe(true);
      expect(payload.records.count).toBe(1);
      const record = payload.records.records[0];
      expect(record.campaign_id).toBe("cal-zero-edge-0001");
      expect(record.stages).toHaveLength(2);
      expect(record.critic.reviewed).toBe(12);
      expect(record.critic.accepted).toBe(4);
      expect(record.critic.refused).toBe(8);
      expect(record.critic.refused_per_check).toEqual({ depends_on_unavailable_inputs: 8 });
      expect(record.critic.board).toHaveLength(2);
      expect(record.critic.board[1].accepted).toBe(false);
      expect(record.critic.board[1].failed_checks).toEqual(["depends_on_unavailable_inputs"]);
      expect(record.promotion).toEqual({
        R_b: 4,
        I_b: 1,
        final_decision: null,
        final_decision_reason: "final_decision_is_phase_1_only",
      });
      expect(record.frozen_families).toHaveLength(3);
      expect(record.held_families).toEqual([{ family: "volatility", reason: "shortlist_cap_held" }]);
      // The runner writes `runtime_cost: null`; the panel keeps the null and the key's presence.
      expect(record.runtime_cost).toBeNull();
      expect(record.runtime_cost_key_present).toBe(true);
      expect(payload.records.source.sha256).toMatch(/^[0-9a-f]{64}$/);
    } finally {
      repo.dispose();
    }
  });

  it("says a record states no critic block when the key is absent", async () => {
    const repo = scratch();
    const recordsPath = join(repo.root, "records.json");
    try {
      writeFileSync(recordsPath, JSON.stringify([{ campaign_id: "old-0001", stages: [], promotion: { R_b: 0, I_b: 0 } }]));
      const { base } = await startService({ repoRoot: repo.root, recordsPath, tempDir: join(repo.root, "temp") });
      const record = (await (await fetch(`${base}/console/campaigns`)).json()).records.records[0];
      expect(record.critic).toBeNull();
      expect(record.campaign_id).toBe("old-0001");
    } finally {
      repo.dispose();
    }
  });

  it("refuses a records file that is not an array rather than reading it as empty", async () => {
    const repo = scratch();
    const recordsPath = join(repo.root, "records.json");
    try {
      writeFileSync(recordsPath, JSON.stringify({ records: [] }));
      const { base } = await startService({ repoRoot: repo.root, recordsPath, tempDir: join(repo.root, "temp") });
      const payload = (await (await fetch(`${base}/console/campaigns`)).json()).records;
      expect(payload.available).toBe(false);
      expect(payload.reason).toBe("not_an_array");
    } finally {
      repo.dispose();
    }
  });


  it("reads the Gate C record when it exists and reports which properties are present", async () => {
    const repo = scratch();
    try {
      const gateDir = join(repo.root, "reports", "gate_c");
      mkdirSync(gateDir, { recursive: true });
      writeFileSync(
        join(gateDir, "gate_c.json"),
        JSON.stringify({
          schema_version: 1,
          record_type: "gate_c",
          status: "proceed_to_phase_1_at_certified_budget",
          spec: { path: "specs/search_spec.yaml", status: "FROZEN_v1", sha256: "a".repeat(64) },
          code_commit: "b".repeat(40),
          seed_manifest_sha256: "c".repeat(64),
          partition_lock: { market_data_cutoff: "2026-09-30" },
          gates: { c1: { verdict: "pass" }, c2: { verdict: "pass" } },
          certification: { designs: [] },
          campaigns_reaching_primary_test: 4,
          power: { cells: [] },
          accounting_fixtures_verdict: "pass",
          structural_traps_verdict: "pass",
          runtime_and_cost: { runtime_hours: 12.5, cost_note: "measured on a slice" },
          certified_budget: { unique_evaluations_max: 1000, hypothesis_family_count: 20, neighborhood_size: 8, phase_1_relation: "real_search_budget_must_match_null" },
          exceptions: [],
          sign_offs: [],
          limitations: "…",
          s_item_evidence: { S1: { status: "satisfied", pointer: "x" } },
          determinism: { manifest_sha256: "d".repeat(64), regeneration_hash: "e".repeat(64), bit_identical: true, content_assertions_passed: true },
          enduring_rule: "…",
        }),
      );
      const { base } = await startService({ repoRoot: repo.root, tempDir: join(repo.root, "temp") });
      const gateC = (await (await fetch(`${base}/console/campaigns`)).json()).gate_c;
      expect(gateC.available).toBe(true);
      expect(gateC.missing_properties).toEqual([]);
      expect(gateC.status).toBe("proceed_to_phase_1_at_certified_budget");
      expect(gateC.runtime_and_cost).toEqual({ runtime_hours: 12.5, cost_note: "measured on a slice" });
      expect(gateC.certified_budget.phase_1_relation).toBe("real_search_budget_must_match_hash".replace("must_match_hash", "must_match_null"));
    } finally {
      repo.dispose();
    }
  });
});

describe("the Phase-1 chain over HTTP", () => {
  /** Write one campaign's record under a scratch repo and return the chain root. */
  function writeChainRecord(root, campaignId, record) {
    const directory = join(root, "data", "reports", "phase1", campaignId);
    mkdirSync(directory, { recursive: true });
    writeFileSync(join(directory, "record.json"), JSON.stringify(record));
    return join(root, "data", "reports", "phase1");
  }

  it("reads the chain in campaign-id order, with each record's digest and blocks", async () => {
    const repo = scratch();
    try {
      const chainRoot = writeChainRecord(repo.root, "P1-REAL-0007", {
        campaign_id: "P1-REAL-0007",
        code_commit: "2".repeat(40),
        design: "real_panel",
        design_role: "real_discovery",
        world: "W-RD",
        world_root: "/repo/data/reports/phase1/P1-REAL-0007/world",
        generator_parameters: { tables_hash: "8".repeat(64), values: { tables_world_hash: "8".repeat(64), world_kind: "real_panel" } },
        stages: [
          {
            name: "evaluation",
            evaluations_attempted: 2,
            evaluations_completed: 1,
            evaluations_failed: 1,
            failure_reason: "unexpected:ValueError",
            failure_reason_reason: null,
          },
        ],
        pipeline_exits: { "evaluation_failed:ValueError": 1, "feasibility_screen:unresolved_terminal_positions": 1 },
        evaluation_failures: [
          { attempt_id: "P1-REAL-0007-A0003", family: "trend", canonical_hash: "sha256:" + "c".repeat(64), code: "ValueError", detail: "panel cannot provide the parameter 'cap'" },
        ],
        budget: { hypothesis_proposals: 2, hypothesis_proposals_max: 20, unique_evaluations_used: 2 },
        promotion: { I_b: 0, R_b: 0, final_decision: null, final_decision_reason: "final_decision_is_phase_1_only" },
        critic: { reviewed: 6, accepted: 5, refused: 1, refused_per_check: { already_represented: 1 }, role: "propose_stage_filter", overrides_promotion: false, board: [] },
        runtime_cost: null,
        workers: { workers: 4, mode: "fork_pool", reason: null, cap: 8 },
      });
      // A campaign that has started and written no record yet: listed, not a row of zeros.
      mkdirSync(join(chainRoot, "P1-REAL-0008"), { recursive: true });

      const { base } = await startService({ repoRoot: repo.root, tempDir: join(repo.root, "temp") });
      const payload = await (await fetch(`${base}/console/p2chain`)).json();

      expect(payload.available).toBe(true);
      expect(payload.root.path).toBe(chainRoot);
      expect(payload.summary.campaigns_listed).toBe(2);
      expect(payload.summary.records_parsed).toBe(1);
      expect(payload.summary.records_absent).toBe(1);
      expect(payload.campaigns.map((campaign) => campaign.campaign_id)).toEqual(["P1-REAL-0007", "P1-REAL-0008"]);

      const record = payload.campaigns[0];
      expect(record.record_state).toBe("present");
      expect(record.record_sha256).toMatch(/^[0-9a-f]{64}$/);
      expect(record.code_commit).toBe("2".repeat(40));
      expect(record.exits.by_stage).toEqual({ evaluation_failed: 1, feasibility_screen: 1 });
      expect(record.evaluations.failed).toBe(1);
      expect(record.critic.overrides_promotion).toBe(false);
      // The certified paths write `runtime_cost: null`; the null and the key's presence both survive.
      expect(record.runtime_cost).toBeNull();
      expect(record.keys.runtime_cost).toBe(true);
      expect(record.rounds).toBeNull();
      expect(record.keys.rounds).toBe(false);

      const pending = payload.campaigns[1];
      expect(pending.record_state).toBe("absent");
      expect(pending.rounds).toBeNull();
      expect(pending.budget).toBeNull();
      // The union of evaluated hashes is the registry's, and this payload says so rather than
      // carrying one.
      expect(payload.summary.evaluated_canonical_hashes.carried_by_the_records).toBe(false);
      expect(payload.summary.evaluated_canonical_hashes.authority).toContain("the C1 registry");
    } finally {
      repo.dispose();
    }
  });

  it("says the chain root is absent rather than showing a chain with zero campaigns", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root, tempDir: join(repo.root, "temp") });
      const payload = await (await fetch(`${base}/console/p2chain`)).json();
      expect(payload.available).toBe(false);
      expect(payload.reason).toBe("absent");
      expect(payload.campaigns).toBeUndefined();
      expect(payload.path).toContain("phase1");
    } finally {
      repo.dispose();
    }
  });

  it("serves the chain from an explicitly overridden root", async () => {
    const repo = scratch();
    try {
      const chainRoot = writeChainRecord(repo.root, "P1-REAL-0001", { campaign_id: "P1-REAL-0001", runtime_cost: null });
      const { base } = await startService({ repoRoot: repo.root, chainRoot, tempDir: join(repo.root, "temp") });
      const payload = await (await fetch(`${base}/console/p2chain`)).json();
      expect(payload.root.path).toBe(chainRoot);
      expect(payload.summary.campaigns_listed).toBe(1);
      // The overview carries the same reading, so the first-load summary cannot drift from the panel.
      const overview = await (await fetch(`${base}/console/overview`)).json();
      expect(overview.p2_chain.available).toBe(true);
      expect(overview.p2_chain.campaigns_listed).toBe(1);
      expect(overview.p2_chain.records_parsed).toBe(1);
      const about = await (await fetch(`${base}/console/about`)).json();
      expect(about.roots.p2_chain_root).toBe(chainRoot);
    } finally {
      repo.dispose();
    }
  });

  it("serves the search overview from the chain records only, with null-vs-zero aggregates", async () => {
    const repo = scratch();
    try {
      const first = {
        campaign_id: "P1-REAL-0007",
        stages: [
          { name: "evaluation", evaluations_attempted: 2, evaluations_completed: 1, evaluations_failed: 1 },
        ],
        pipeline_exits: {
          "compile_refused:DslRefusalError": 1,
          "feasibility_screen:unresolved_terminal_positions": 1,
          "cost_screen:net_mean_not_positive_at_1x": 2,
        },
        evaluation_failures: [{ attempt_id: "P1-REAL-0007-A0002" }],
        budget: {
          hypothesis_proposals: 2,
          hypothesis_proposals_admitted: 2,
          hypothesis_proposals_drawn: 2,
          hypothesis_proposals_refused_by_ceiling: 0,
          unique_evaluations_used: 1,
        },
        promotion: { R_b: 1 },
        primary_test_evidence: [{ attempt_id: "P1-REAL-0007-A0001" }],
        reached_primary_test: true,
        runtime_cost: {
          campaign_seconds: "10.000000",
          evaluation_seconds: "4.000000",
          model_cost_per_campaign: "0.100000",
          usd_upper_bounds: { total: "0.200000" },
        },
        reuse: { declared: true, evaluations_reused: 1, misses: { resolutions: 2 } },
      };
      const second = {
        campaign_id: "P1-REAL-0008",
        // no runtime_cost, no reuse, no primary evidence, no rounds block
        stages: [
          { name: "evaluation", evaluations_attempted: 2, evaluations_completed: 2, evaluations_failed: 0 },
        ],
        pipeline_exits: {},
        evaluation_failures: [],
        budget: { hypothesis_proposals: 2, unique_evaluations_used: 1 },
        promotion: { R_b: 0 },
      };
      const chainRoot = writeChainRecord(repo.root, "P1-REAL-0007", first);
      writeChainRecord(repo.root, "P1-REAL-0008", second);
      // a campaign directory that exists with a world but no record yet
      mkdirSync(join(chainRoot, "P1-REAL-0009", "world"), { recursive: true });

      const { base } = await startService({ repoRoot: repo.root, chainRoot, tempDir: join(repo.root, "temp") });
      const payload = await (await fetch(`${base}/console/p2overview`)).json();

      expect(payload.campaigns).toEqual({ recorded: 2, in_progress: 1, total: 3 });
      expect(payload.totals.proposed).toEqual({ value: 4, records_lacking: [], reason: null });
      // The second record carries no refusal key, which the schema defines as a genuine zero.
      expect(payload.totals.refused_by_ceiling.value).toBe(0);
      // One record states no runtime cost: the sum covers the stated records and names the rest.
      expect(payload.totals.model_cost.value).toEqual("0.100000");
      expect(payload.totals.model_cost.records_lacking).toEqual(["P1-REAL-0008"]);
      expect(payload.totals.model_cost.reason).toContain("partial:");
      expect(payload.totals.campaign_seconds.value).not.toBeNull();
      expect(payload.totals.campaign_seconds.records_lacking).toEqual(["P1-REAL-0008"]);
      expect(payload.totals.compile_refusals).toEqual({ value: 1, records_lacking: [], reason: null });
      expect(payload.totals.feasibility_refusals.value).toBe(1);
      expect(payload.totals.cost_screen_exits.value).toBe(2);
      // the reuse block is stated by one record only
      expect(payload.averages.reuse_rate.value).toBeNull();
      expect(payload.averages.reuse_rate.records_lacking).toEqual(["P1-REAL-0008"]);
      expect(payload.funnel.map((row) => row.stage)).toEqual([
        "drawn",
        "admitted",
        "proposed",
        "evaluations_completed",
        "primary_arrivals",
        "promotions",
      ]);
      expect(payload.exits_by_stage).toEqual({
        compile_refused: 1,
        feasibility_screen: 1,
        cost_screen: 2,
      });

      const rows = Object.fromEntries(payload.per_campaign.map((row) => [row.campaign_id, row]));
      expect(rows["P1-REAL-0007"].record_sha256).toMatch(/^[0-9a-f]{64}$/);
      expect(rows["P1-REAL-0007"].primary_arrivals).toBe(1);
      expect(rows["P1-REAL-0007"].rounds_count).toBe(1);
      expect(rows["P1-REAL-0009"].status).toBe("in_progress");
      expect(rows["P1-REAL-0009"].proposed).toBeNull();
      expect(rows["P1-REAL-0009"].record_sha256).toBeNull();
    } finally {
      repo.dispose();
    }
  });

  it("says the chain is absent rather than showing an empty search", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root, tempDir: join(repo.root, "temp") });
      const payload = await (await fetch(`${base}/console/p2overview`)).json();
      expect(payload.campaigns).toEqual({ recorded: null, in_progress: null, total: null });
      expect(payload.per_campaign).toEqual([]);
      expect(payload.totals.proposed.value).toBeNull();
      expect(payload.totals.proposed.reason).toContain("not available");
    } finally {
      repo.dispose();
    }
  });
});

describe("/console/trials?campaign=", () => {
  it("filters the candidates to one campaign and reports what it matched", async () => {
    const repo = scratch();
    const fixture = buildRegistry();
    try {
      const { base } = await startService({
        repoRoot: repo.root,
        registryPath: fixture.path,
        tempDir: join(repo.root, "temp"),
      });
      const filtered = await (await fetch(`${base}/console/trials?campaign=cal-zero-edge-0001`)).json();
      expect(filtered.available).toBe(true);
      expect(filtered.campaign_filter).toEqual({ campaign_id: "cal-zero-edge-0001", matched: 2 });
      expect(filtered.candidates.map((row) => row.attempt_id)).toEqual(["att-0001", "att-0002"]);
      expect(filtered.candidates.every((row) => row.campaign_id === "cal-zero-edge-0001")).toBe(true);
      // the registry-wide total is still the whole table; only the page is filtered
      expect(filtered.tallies.total_attempts_in_registry).toBe(3);
      expect(filtered.tallies.truncated).toBe(false);

      const other = await (await fetch(`${base}/console/trials?campaign=cal-broken-link-0001`)).json();
      expect(other.campaign_filter).toEqual({ campaign_id: "cal-broken-link-0001", matched: 1 });
      expect(other.candidates.map((row) => row.attempt_id)).toEqual(["att-0003"]);
      expect(other.candidates[0].canonical_dsl).toBeNull();

      const none = await (await fetch(`${base}/console/trials?campaign=no-such-campaign`)).json();
      expect(none.campaign_filter).toEqual({ campaign_id: "no-such-campaign", matched: 0 });
      expect(none.candidates).toEqual([]);
      expect(none.tallies.truncated).toBe(false);

      const unfiltered = await (await fetch(`${base}/console/trials`)).json();
      expect(unfiltered.campaign_filter).toBeNull();
      expect(unfiltered.candidates).toHaveLength(3);

      const empty = await (await fetch(`${base}/console/trials?campaign=`)).json();
      expect(empty.campaign_filter).toBeNull();
      expect(empty.candidates).toHaveLength(3);
    } finally {
      disposeRegistry(fixture.directory);
      repo.dispose();
    }
  });
});

describe("the repository is never written", () => {
  it("creates no file in the repository while answering every endpoint", async () => {
    const repo = scratch();
    const fixture = buildRegistry({ withHoldoutReceipt: true });
    const logPath = join(tmpdir(), `aiquant-console-nowrite-${process.pid}.log`);
    const manifestPath = join(repo.root, "data", "runs", "jobs.json");
    try {
      writeFileSync(logPath, "running\n");
      mkdirSync(join(repo.root, "data", "runs"), { recursive: true });
      writeFileSync(manifestPath, JSON.stringify(pairManifest({ pid: process.pid, logPath })));
      // A committed artifact, so the artifact surface has something real to serve.
      const gateDir = join(repo.root, "reports", "gate_a");
      mkdirSync(gateDir, { recursive: true });
      writeFileSync(join(gateDir, "gate_a.json"), JSON.stringify({ record_type: "gate_a" }));

      const before = treeSnapshot(repo.root);
      const { base } = await startService({
        repoRoot: repo.root,
        registryPath: fixture.path,
        manifestPath,
        tempDir: join(repo.root, "temp"),
      });

      for (const path of [
        "/console/about",
        "/console/overview",
        "/console/activity",
        "/console/trials",
        "/console/findings",
        "/console/campaigns",
        "/console/p2chain",
        "/console/p2overview",
        "/console/paper/sessions",
        "/artifacts/reports/gate_a/gate_a.json",
      ]) {
        const response = await fetch(`${base}${path}`);
        expect(response.status).toBe(200);
        await response.text();
      }

      // `temp/` is the service's OWN directory and is allowed; everything else must be untouched.
      const after = treeSnapshot(repo.root).filter((entry) => !entry.startsWith("temp/"));
      expect(after).toEqual(before.filter((entry) => !entry.startsWith("temp/")));
    } finally {
      rmSync(logPath, { force: true });
      disposeRegistry(fixture.directory);
      repo.dispose();
    }
  });

  it("refuses an artifact traversal before touching the filesystem", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root, tempDir: join(repo.root, "temp") });
      for (const path of [
        "/artifacts/../.env",
        "/artifacts/reports/../../.env",
        "/artifacts/reports/%2e%2e/%2e%2e/.env",
        "/artifacts//etc/passwd",
        "/artifacts/reports/gate_a/gate_a.json%00.txt",
        "/artifacts/data/registry.sqlite",
      ]) {
        const response = await fetch(`${base}${path}`);
        expect([403, 404]).toContain(response.status);
        await response.text();
      }
    } finally {
      repo.dispose();
    }
  });
});

describe("the service's own source", () => {
  const source = () => readFileSync(join(import.meta.dirname, "console-server.mjs"), "utf8");

  it("never imports node:child_process and never spawns anything", () => {
    // Comments are stripped first: this module's own documentation discusses spawning in order to
    // say it never does it. The `/console/about` payload likewise NAMES `node:child_process` as a
    // guarantee the viewer can read, so the check is on the import list and the call sites, not on
    // the mere appearance of the word.
    const code = source().replace(/\/\*[\s\S]*?\*\//g, "").replace(/^[ \t]*\/\/.*$/gm, "");

    const imports = [...code.matchAll(/import\s[^;]*?from\s+"([^"]+)"/g)].map((match) => match[1]);
    expect(imports).not.toContain("node:child_process");
    expect(code).not.toMatch(/require\(\s*["']node:child_process["']\s*\)/);
    // No way to start a process.
    expect(code).not.toMatch(/childProcess\.\w+/);
    for (const call of ["spawn(", "spawnSync(", "execSync(", "execFile(", "execFileSync(", "fork("]) {
      expect(code).not.toContain(call);
    }

    // The one process-related call in the whole data layer is the liveness probe, and it passes
    // signal 0, which delivers nothing. It lives in the jobs module, so assert it there.
    const jobs = readFileSync(join(import.meta.dirname, "console-jobs.mjs"), "utf8");
    expect(jobs).toContain("kill(pid, 0)");
    expect(jobs).not.toContain("child_process");
  });

  it("imports only Node built-ins and the v1 middleware", () => {
    const imports = [...source().matchAll(/^import\s[^;]*from\s+"([^"]+)";?$/gm)].map((match) => match[1]);
    for (const specifier of imports) {
      const isBuiltin = specifier.startsWith("node:");
      const isSibling = specifier.startsWith("./");
      expect(isBuiltin || isSibling).toBe(true);
    }
    // No third-party package may enter the data layer.
    const packages = imports.filter((specifier) => !specifier.startsWith("node:") && !specifier.startsWith("./"));
    expect(packages).toEqual([]);
  });

  it("binds the loopback interface by default", () => {
    const text = source();
    expect(text).toContain('host = "127.0.0.1"');
    expect(text).not.toContain('"0.0.0.0"');
  });

  it("declares the endpoint list as data", () => {
    expect(ENDPOINTS.map((entry) => entry.path)).toContain(`${CONSOLE_BASE}/activity`);
    expect(CONSOLE_BASE).toBe("/console");
  });
});

describe("the paper sessions endpoint", () => {
  it("serves the sessions written by the session engine, read-only", async () => {
    const repo = scratch();
    try {
      const directory = join(repo.root, "data", "reports", "paper", "sessions", "S1");
      mkdirSync(directory, { recursive: true });
      writeFileSync(
        join(directory, "state.json"),
        JSON.stringify({
          run_type: "paper_session",
          schema_version: 1,
          session_id: "S1",
          identity: {
            source: { kind: "baseline", baseline: "cash", book: "cash", label: "baseline:cash" },
            region: "validation",
            window: { start: "2024-01-01", end: "2025-03-31", decision_days: 456 },
            reference: { kind: "frozen_pb5_baseline", comparable: true, reason: null },
            code_commit: "abc",
          },
          days_done: 1,
          next_decision_index: 1,
          equity_usd: "100000",
          cumulative_pnl_usd: "0",
        }),
        "utf8",
      );
      writeFileSync(
        join(directory, "events.jsonl"),
        `${JSON.stringify({ day: "2024-01-01", equity_usd: "100000", cumulative_pnl_usd: "0" })}\n`,
        "utf8",
      );
      const { base } = await startService({ repoRoot: repo.root });
      const response = await fetch(`${base}/console/paper/sessions`);
      expect(response.status).toBe(200);
      const payload = await response.json();
      expect(payload.available).toBe(true);
      expect(payload.sessions_dir).toBe("data/reports/paper/sessions");
      expect(payload.sessions).toHaveLength(1);
      expect(payload.sessions[0].identity.source.kind).toBe("baseline");
      expect(payload.sessions[0].days_remaining).toBe(455);
      expect(payload.sessions[0].last_day.day).toBe("2024-01-01");
      expect(payload.as_of_utc).toMatch(/Z$/);
    } finally {
      repo.dispose();
    }
  });

  it("reports an absent sessions root as unavailable", async () => {
    const repo = scratch();
    try {
      const { base } = await startService({ repoRoot: repo.root });
      const payload = await (await fetch(`${base}/console/paper/sessions`)).json();
      expect(payload.available).toBe(false);
      expect(payload.reason).toBe("absent");
      expect(payload.sessions).toEqual([]);
    } finally {
      repo.dispose();
    }
  });
});

/** Every path under `root`, relative and sorted, with sizes — enough to spot a new or changed file. */
function treeSnapshot(root) {
  const entries = [];
  const walk = (directory, prefix) => {
    for (const name of readdirSync(directory).sort()) {
      const path = join(directory, name);
      const relative = prefix === "" ? name : `${prefix}/${name}`;
      const stats = statSync(path);
      if (stats.isDirectory()) walk(path, relative);
      else entries.push(`${relative}:${stats.size}`);
    }
  };
  if (existsSync(root)) walk(root, "");
  return entries.sort();
}
