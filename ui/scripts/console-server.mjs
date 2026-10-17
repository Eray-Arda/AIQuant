/**
 * The admin console's READ-ONLY data layer.
 *
 * This is a standalone `node:http` service. It is stdlib-only: `node:http`, `node:fs`,
 * `node:path`, `node:crypto`, `node:sqlite`, `node:os` — no framework, no ORM, no client library.
 * It exists because the console's questions ("what is running now?", "what has the search tried?")
 * cannot be answered from committed files alone: they need the process table, a log tail and the
 * registry.
 *
 * ## The guarantees, stated once here and enforced by tests
 *
 *  1. **GET and HEAD only.** Every other method gets `405` with an `Allow` header, on every
 *     surface — the console API, the artifact middleware and the static bundle alike. There is no
 *     write path because there is no handler that could write.
 *  2. **No shell execution.** This service never imports `node:child_process` and never calls
 *     `exec`, `spawn`, `fork` or `execFile`. `console-server.test.mjs` asserts that against this
 *     file's own source. (The one process-related call is `process.kill(pid, 0)`, which delivers no
 *     signal and does not execute anything: it is an existence probe for the liveness panel.)
 *  3. **The repository is opened for reading only.** Artifacts come from the v1 middleware's closed
 *     allow-list. The registry is copied into this service's own temporary directory and the COPY
 *     is opened with `mode=ro`, so even SQLite's own sidecar bookkeeping cannot land next to the
 *     live database. Logs and pid files are read, never touched.
 *  4. **Nothing is written outside the service's own temporary directory.** That directory holds
 *     registry snapshots and nothing else. The service creates no file in the repository.
 *  5. **127.0.0.1 only.** The listener binds the loopback address; `console-cli.mjs` is the only
 *     place a port is chosen.
 *  6. **Every response carries its provenance** — the file, its SHA-256, its size and its mtime —
 *     so a viewer can check any number against the bytes it came from.
 *
 * ## Caching
 *
 * The registry, the campaign records, the Gate C record and the Phase-1 chain are re-read only when
 * their source bytes change (a size+mtime signature; the chain's also lists the campaign
 * directories, because a new record moves no directory's mtime), and the parsed result is kept
 * otherwise. Liveness observations deliberately persist across requests: "is the log advancing?"
 * needs two samples, and a cache that reset every poll could never answer it.
 */
import { createServer } from "node:http";
import { readFileSync, realpathSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createArtifactMiddleware } from "./artifact-server.mjs";
import {
  DEFAULT_LOG_TAIL_BYTES,
  JOBS_MANIFEST_PATH,
  LivenessTracker,
  MAX_LOG_TAIL_BYTES,
  livenessVerdict,
  parseJobsManifest,
  pidAlive,
  readLogTail,
} from "./console-jobs.mjs";
import { DEFAULT_CANDIDATE_LIMIT, MAX_CANDIDATE_LIMIT, readTrials } from "./console-registry.mjs";
import { DEFAULT_RECORDS_PATH, GATE_C_PATH, readCampaigns, readGateC, readJsonFile } from "./console-campaigns.mjs";
import { DEFAULT_CHAIN_ROOT, listChainCampaignIds, readChain } from "./console-p2chain.mjs";
import { buildP2Overview } from "./console-p2overview.mjs";
import { readFindings } from "./console-findings.mjs";
import { readPaperSessions } from "./console-paper-sessions.mjs";
import {
  DIST_CONTENT_TYPES,
  isWithinRoot,
  resolveArtifactPath,
  resolveDistPath,
  resolveJobPath,
} from "./console-paths.mjs";

/** The URL prefix the console API lives under. */
export const CONSOLE_BASE = "/console";

/** The default port. 5173 is the dev server; 5174 is free for the console to own. */
export const DEFAULT_CONSOLE_PORT = 5174;

const ALLOWED_METHODS = new Set(["GET", "HEAD"]);

/** The endpoints this service answers, as data — used by `/console/about` and by the tests. */
export const ENDPOINTS = [
  {
    path: "/console/about",
    what: "this service's contract: the method allow-list, the roots it may read, and why each is safe",
  },
  { path: "/console/overview", what: "the first-load summary: what is running, how many candidates, what is promoted, which records exist" },
  { path: "/console/activity", what: "data/runs/jobs.json: per-job liveness, elapsed time, artifacts and a bounded log tail" },
  { path: "/console/trials", what: "data/registry.sqlite read-only: every candidate the search has tried, with its DSL source" },
  { path: "/console/findings", what: "promoted candidates, the shortlist, the holdout receipt rows and the declared-but-unbuilt records" },
  { path: "/console/campaigns", what: "the C6 campaign records (stage counts, critic block, promotions, runtime/cost) and the Gate C record" },
  { path: "/console/p2chain", what: "the Phase-1 REAL campaign chain: data/reports/phase1/P1-REAL-<id>/record.json, read-only" },
  { path: "/console/p2overview", what: "the Phase-1 search overview: totals, averages, the funnel and per-campaign rows from the chain records only" },
  { path: "/console/paper/sessions", what: "data/reports/paper/sessions: the operational paper sessions (state identity, progress, latest equity/PnL and the last day's row), read-only" },
  { path: "/artifacts/*", what: "the v1 artifact middleware: reports/ and data/reports/ over a closed allow-list" },
  { path: "/*", what: "the built bundle in ui/dist/ (GET/HEAD only)" },
];

/**
 * Build the console service.
 *
 * @param {object} options
 * @param {string} options.repoRoot        the repository root (resolved from this module's own URL by the CLI)
 * @param {string} [options.distRoot]      the built bundle; defaults to `<repoRoot>/ui/dist`
 * @param {string} [options.registryPath]  the registry database; defaults to `<repoRoot>/data/registry.sqlite`
 * @param {string} [options.manifestPath]  the jobs manifest; defaults to `<repoRoot>/data/runs/jobs.json`
 * @param {string} [options.recordsPath]   the campaign-records array; defaults to `<repoRoot>/data/reports/campaigns/records.json`
 * @param {string} [options.chainRoot]     the Phase-1 real chain root; defaults to `<repoRoot>/data/reports/phase1`
 * @param {string} [options.discoveryRecordPath]  optional; when set and present, the Findings panel lights up
 * @param {string} [options.tempDir]       this service's private temp directory
 * @param {number} [options.logTailBytes]  the bounded tail size (default 8 KiB, ceiling 64 KiB)
 * @param {number} [options.candidateLimit] how many candidates one response may carry
 * @param {() => number} [options.now]     injectable clock, for deterministic tests
 * @param {(message: string) => void} [options.onWarn]
 */
export function createConsoleService({
  repoRoot,
  distRoot = join(repoRoot, "ui", "dist"),
  registryPath = join(repoRoot, "data", "registry.sqlite"),
  manifestPath = join(repoRoot, JOBS_MANIFEST_PATH),
  recordsPath = join(repoRoot, DEFAULT_RECORDS_PATH),
  chainRoot = join(repoRoot, DEFAULT_CHAIN_ROOT),
  discoveryRecordPath = null,
  tempDir = join(tmpdir(), "aiquant-console"),
  logTailBytes = DEFAULT_LOG_TAIL_BYTES,
  candidateLimit = DEFAULT_CANDIDATE_LIMIT,
  now = () => Date.now(),
  onWarn = () => {},
} = {}) {
  if (typeof repoRoot !== "string" || repoRoot.length === 0) {
    throw new Error("createConsoleService requires a repoRoot");
  }

  const tailBytes = Math.max(1, Math.min(logTailBytes, MAX_LOG_TAIL_BYTES));
  const tracker = new LivenessTracker();
  /**
   * The absolute roots a jobs-manifest `log_path` / `pid_file` may resolve into.
   *
   * Both temporary spellings are listed because they are different directories on macOS:
   * `os.tmpdir()` is `/var/folders/<hash>/T`, while the running pair's launcher writes to `/tmp`
   * (which itself resolves to `/private/tmp`). `isWithinRoot` compares fully resolved paths, so
   * listing `/tmp` here is what lets the documented `/tmp/pb5_pair_conc.log` be read while keeping
   * every other absolute path out.
   */
  const allowedJobRoots = [repoRoot, tmpdir(), "/tmp"];

  const artifactMiddleware = createArtifactMiddleware({ repoRoot, onWarn });

  // --- memoisation by source signature ---------------------------------------------------------
  const memo = { trials: null, campaigns: null, gateC: null, manifest: null, p2chain: null, p2overview: null };

  const registrySignature = () => signatureOf([registryPath, `${registryPath}-wal`]);
  const fileSignature = (path) => signatureOf([path]);

  /**
   * The Trials payload, memoised per registry signature AND per campaign filter.
   *
   * A filter is a different SQL query, so it is a different payload; caching it under the
   * unfiltered key (or vice versa) would serve one campaign's rows for another. The registry is a
   * 160 MB snapshot per read, so the by-filter cache matters as much as the unfiltered one.
   */
  function cachedTrials(campaignId = null) {
    const signature = registrySignature();
    const key = campaignId === null ? "" : campaignId;
    if (memo.trials !== null && memo.trials.signature === signature) {
      const hit = memo.trials.byCampaign.get(key);
      if (hit !== undefined) return hit;
    } else {
      memo.trials = { signature, byCampaign: new Map() };
    }
    const value = readTrials(registryPath, tempDir, { limit: candidateLimit, campaignId });
    memo.trials.byCampaign.set(key, value);
    return value;
  }

  function cachedCampaigns() {
    const signature = fileSignature(recordsPath);
    if (memo.campaigns !== null && memo.campaigns.signature === signature) return memo.campaigns.value;
    const value = readCampaigns(recordsPath);
    memo.campaigns = { signature, value };
    return value;
  }

  function cachedGateC() {
    const path = join(repoRoot, GATE_C_PATH);
    const signature = fileSignature(path);
    if (memo.gateC !== null && memo.gateC.signature === signature) return memo.gateC.value;
    const value = readGateC(path);
    memo.gateC = { signature, value };
    return value;
  }

  /**
   * The Phase-1 chain's signature: the campaign directories it lists, and each record's size+mtime.
   *
   * A directory's own mtime moves when a campaign directory appears or disappears, but an fsync
   * inside one does not move it — so the record files are listed too. A signature that missed
   * either would serve a chain the disk no longer holds, which is exactly the staleness this console
   * exists to avoid.
   */
  function chainSignature() {
    const listing = listChainCampaignIds(chainRoot);
    if (!listing.ok) return `absent:${chainRoot}:${listing.error ?? ""}`;
    const paths = [];
    for (const id of listing.ids) {
      // The record is the campaign's result; the log advances while the run is live; the world
      // directory's appearance turns a bare directory into an in-progress campaign. A signature
      // that missed the latter two would freeze the live tail and the status until the record
      // appeared.
      paths.push(`${chainRoot}/${id}/record.json`);
      paths.push(`${chainRoot}/${id}/run.log`);
      paths.push(`${chainRoot}/${id}/world`);
    }
    return [`${chainRoot}:${listing.ids.join(",")}`, signatureOf(paths)].join("|");
  }

  function cachedChain() {
    const signature = chainSignature();
    if (memo.p2chain !== null && memo.p2chain.signature === signature) return memo.p2chain.value;
    const value = readChain(chainRoot, { logTailBytes: tailBytes });
    memo.p2chain = { signature, value };
    return value;
  }

  /** The search overview, memoised on the same chain signature (records only; never SQLite). */
  function cachedOverview() {
    const signature = chainSignature();
    if (memo.p2overview !== null && memo.p2overview.signature === signature) {
      return memo.p2overview.value;
    }
    const value = buildP2Overview(cachedChain(), { as_of_utc: new Date(now()).toISOString() });
    memo.p2overview = { signature, value };
    return value;
  }

  // --- the API ---------------------------------------------------------------------------------

  function about() {
    return {
      service: "aiquant-console",
      read_only: true,
      methods: [...ALLOWED_METHODS],
      endpoints: ENDPOINTS,
      guarantees: [
        "GET and HEAD only; every other method is refused with 405 and an Allow header",
        "no shell execution: node:child_process is never imported and no process is ever spawned",
        "the registry is copied to this service's temp directory and the copy is opened with mode=ro",
        "artifacts are served from the closed allow-lists reports/ and data/reports/ (the v1 middleware)",
        "nothing is written outside the console's own temporary directory",
        "the listener binds 127.0.0.1",
      ],
      roots: {
        repo_root: repoRoot,
        dist_root: distRoot,
        registry_path: registryPath,
        jobs_manifest_path: manifestPath,
        campaign_records_path: recordsPath,
        p2_chain_root: chainRoot,
        discovery_record_path: discoveryRecordPath,
        paper_sessions_root: join(repoRoot, "data", "reports", "paper", "sessions"),
        temp_dir: tempDir,
      },
      tail_bytes: tailBytes,
      candidate_limit: candidateLimit,
    };
  }

  function activity() {
    const manifest = readManifest();
    const observedAtMs = now();
    const jobs = manifest.jobs.map((job) => probeJob(job, observedAtMs));
    return {
      as_of_utc: new Date(observedAtMs).toISOString(),
      recorded: manifest.recorded,
      reason: manifest.reason ?? null,
      error: manifest.error ?? null,
      manifest: manifest.source,
      jobs,
      invalid_entries: manifest.invalid,
      tail_bytes: tailBytes,
      liveness_note:
        "a job is never reported as running on the strength of a fresh log alone: the pid decides, and the log only corroborates. A pid with no second log observation yet is reported as unconfirmed.",
    };
  }

  function readManifest() {
    const signature = fileSignature(manifestPath);
    if (memo.manifest !== null && memo.manifest.signature === signature) return memo.manifest.value;

    let value;
    let text = null;
    let source = null;
    try {
      const stats = statSync(manifestPath);
      source = {
        path: manifestPath,
        bytes: stats.size,
        mtime_utc: new Date(stats.mtimeMs).toISOString(),
      };
      if (stats.size <= 4 * 1024 * 1024) text = readFileSync(manifestPath, "utf8");
    } catch {
      text = null;
    }

    if (text === null) {
      value = {
        recorded: false,
        reason: "no jobs manifest exists at this path",
        source: { path: manifestPath, present: false },
        jobs: [],
        invalid: [],
      };
    } else {
      const parsed = parseJobsManifest(text);
      value = parsed.ok
        ? { recorded: true, source: { present: true, ...source }, jobs: parsed.jobs, invalid: parsed.invalid }
        : { recorded: true, source: { present: true, ...source }, jobs: [], invalid: [], error: parsed.error };
    }
    memo.manifest = { signature, value };
    return value;
  }

  function probeJob(job, observedAtMs) {
    // 1. The pid: from the entry, or from the pid file it names.
    let pid = job.pid;
    let pidSource = job.pid !== null ? "the manifest entry's \"pid\"" : null;
    let pidError = null;
    if (pid === null && job.pidFile !== null) {
      const resolved = resolveJobPath(repoRoot, tmpdir(), job.pidFile);
      if (resolved === null) {
        pidError = "the pid_file path was refused by the console's path rules";
      } else if (!isWithinRoot(allowedJobRoots, resolved.absolutePath, realpathSync)) {
        pidError = "the pid_file resolves outside the allowed roots";
      } else {
        try {
          const text = readFileSync(resolved.absolutePath, "utf8").trim();
          if (/^[0-9]{1,10}$/.test(text)) {
            pid = Number(text);
            pidSource = `pid_file ${job.pidFile}`;
          } else {
            pidError = `the pid_file does not contain a pid (${JSON.stringify(text.slice(0, 32))})`;
          }
        } catch (error) {
          pidError = `the pid_file could not be read: ${messageOf(error)}`;
        }
      }
    }

    // 2. The log: a bounded tail, and one observation recorded for the next poll to compare with.
    const logResolved = resolveJobPath(repoRoot, tmpdir(), job.logPath);
    let log = { present: false, error: "the log path was refused by the console's path rules" };
    if (logResolved !== null && isWithinRoot(allowedJobRoots, logResolved.absolutePath, realpathSync)) {
      log = readLogTail(logResolved.absolutePath, tailBytes);
    }

    const observation =
      log.present === true
        ? tracker.observe(job.id, { atMs: observedAtMs, logMtimeMs: log.mtime_ms, logSize: log.size_bytes })
        : { advancing: null, previous_at_ms: null, observed_window_ms: null };

    // 3. The verdict. A dead pid short-circuits before any log reasoning, so a stale-but-fresh
    //    looking log file can never produce a "running" claim.
    const alive = pid === null ? null : pidAlive(pid);
    const verdict =
      pidError !== null
        ? { verdict: "error", basis: pidError }
        : livenessVerdict({
            pid,
            pidAlive: alive,
            logPresent: log.present === true,
            advancing: observation.advancing,
            logError: log.error ?? null,
          });

    // 4. The declared artifacts: existence, size and mtime, under the v1 artifact roots.
    const artifacts = job.artifacts.map((path) => describeArtifact(path));

    return {
      id: job.id,
      label: job.label,
      phase: job.phase,
      command: job.command,
      started_at_utc: job.startedAtUtc,
      expected_completion_utc: job.expectedCompletionUtc,
      notes: job.notes,
      pid,
      pid_source: pidSource,
      pid_file: job.pidFile,
      pid_alive: alive,
      verdict: verdict.verdict,
      verdict_basis: verdict.basis,
      log: {
        declared_path: job.logPath,
        present: log.present === true,
        error: log.error ?? null,
        mtime_utc: log.mtime_utc ?? null,
        seconds_since_last_write:
          log.present === true ? Math.max(0, Math.round((observedAtMs - log.mtime_ms) / 1000)) : null,
        byte_range: log.byte_range ?? null,
        truncated: log.truncated ?? null,
        text: log.text ?? null,
      },
      log_advancing: observation.advancing,
      observed_window_seconds:
        observation.observed_window_ms === null ? null : Math.round(observation.observed_window_ms / 1000),
      ...elapsedOf(job.startedAtUtc, observedAtMs),
      artifacts,
    };
  }

  function describeArtifact(path) {
    // Job artifacts use the same closed allow-list as the artifact middleware, so a manifest cannot
    // turn the panel into a file browser for the rest of the disk.
    const resolved = resolveArtifactPath(repoRoot, path);
    if (resolved === null) {
      return { path, state: "refused", basis: "outside the artifact roots (reports/, data/reports/)" };
    }
    // Existence first. Applying the symlink check before this would turn "not produced yet" into a
    // refusal, because `realpath` cannot resolve a file that does not exist — and an artifact the
    // job has not written yet is the most ordinary state there is.
    let stats;
    try {
      stats = statSync(resolved.absolutePath);
    } catch {
      return { path, state: "absent", basis: "not produced yet" };
    }
    if (!stats.isFile()) return { path, state: "not_a_file", basis: null };
    // Now the containment check: the file exists, so a symlink that escapes the repository can be
    // detected and refused.
    if (!isWithinRoot([repoRoot], resolved.absolutePath, realpathSync)) {
      return { path, state: "refused", basis: "the path resolves outside the repository" };
    }
    return {
      path,
      state: "present",
      bytes: stats.size,
      mtime_utc: new Date(stats.mtimeMs).toISOString(),
      // The artifact middleware serves it at this URL, so the panel can link to the bytes.
      url: `/artifacts/${path}`,
    };
  }

  function overview() {
    const manifest = readManifest();
    const trials = cachedTrials();
    const campaigns = cachedCampaigns();
    const gateC = cachedGateC();
    const chain = cachedChain();

    // The jobs are probed with a fresh observation, exactly as `/console/activity` does, so the
    // overview's "running" count and the activity panel's verdicts can never disagree.
    const observedAtMs = now();
    const jobs = manifest.jobs.map((job) => probeJob(job, observedAtMs));
    const running = jobs.filter((job) => job.verdict === "running" || job.verdict === "running_stalled").length;

    const candidates = trials.available ? trials.candidates : [];
    const promoted = candidates.filter((candidate) =>
      ["frozen_for_validation", "frozen_for_holdout", "final_decision"].includes(candidate.state),
    ).length;

    return {
      as_of_utc: new Date(observedAtMs).toISOString(),
      activity: {
        recorded: manifest.recorded,
        manifest_path: manifestPath,
        jobs: jobs.length,
        running,
        invalid_entries: manifest.invalid.length,
      },
      trials: {
        available: trials.available,
        reason: trials.available ? null : trials.reason,
        candidates: candidates.length,
        promoted,
        source: trials.available ? trials.source : null,
        schema: trials.available ? trials.schema : null,
      },
      findings: {
        holdout_reads_recorded: trials.available ? trials.holdout_receipts.length : null,
      },
      campaigns: {
        available: campaigns.available,
        reason: campaigns.available ? null : campaigns.reason,
        records: campaigns.available ? campaigns.count : null,
        source: campaigns.available ? campaigns.source : null,
        gate_c_available: gateC.available,
        gate_c_status: gateC.status ?? null,
        gate_c_present_properties: gateC.available ? gateC.present_properties.length : 0,
        gate_c_required_properties: gateC.required.length,
      },
      // The Phase-1 chain: how many discovery campaigns exist and how many have written their
      // record. A count of the campaigns the root lists, never a count of anything computed.
      p2_chain: {
        available: chain.available,
        reason: chain.available ? null : chain.reason,
        root: chainRoot,
        campaigns_listed: chain.available ? chain.summary.campaigns_listed : null,
        records_parsed: chain.available ? chain.summary.records_parsed : null,
        records_absent: chain.available ? chain.summary.records_absent : null,
      },
    };
  }

  /**
   * `/console/trials[?campaign=<id>]`.
   *
   * The campaign is a query value, never a path: it is passed to the reader as a BOUND SQL
   * parameter. An empty value means no filter (the pre-D180 response).
   */
  function trials(url) {
    const requested = url.searchParams.get("campaign");
    const campaignId = requested === null || requested === "" ? null : requested;
    const payload = cachedTrials(campaignId);
    return {
      as_of_utc: new Date(now()).toISOString(),
      ...payload,
      limit: candidateLimit,
      max_limit: MAX_CANDIDATE_LIMIT,
    };
  }

  function findings() {
    const registry = cachedTrials();
    const campaigns = cachedCampaigns();
    const discovery = discoveryRecordPath === null ? null : readJsonFileForFindings(discoveryRecordPath);
    return { as_of_utc: new Date(now()).toISOString(), ...readFindings({ trials: registry, campaigns, discoveryRecord: discovery }) };
  }

  function campaigns_() {
    const records = cachedCampaigns();
    return {
      as_of_utc: new Date(now()).toISOString(),
      records: { ...records, default_path_note: `the documented convention is \`--records-out ${DEFAULT_RECORDS_PATH}\`` },
      gate_c: cachedGateC(),
    };
  }

  function p2chain() {
    return { as_of_utc: new Date(now()).toISOString(), ...cachedChain() };
  }

  function p2overview() {
    // The computed body is memoised on the chain's bytes; the observation time is per request,
    // exactly as /console/p2chain's own as_of_utc is (a cached clock would freeze the panel).
    return { ...cachedOverview(), as_of_utc: new Date(now()).toISOString() };
  }

  /**
   * `/console/paper/sessions`.
   *
   * The sessions root is a directory of small JSON/JSONL files, so no snapshot is needed: every
   * read is bounded (the state by a size cap, the event tail by a byte window) and the ids are
   * validated before they are joined into a path. Nothing is written.
   */
  function paperSessions() {
    return {
      as_of_utc: new Date(now()).toISOString(),
      ...readPaperSessions(repoRoot, { tailBytes }),
    };
  }

  // --- HTTP ------------------------------------------------------------------------------------

  function handleConsole(req, res, pathname, url) {
    if (!ALLOWED_METHODS.has(req.method ?? "")) {
      methodNotAllowed(res);
      return;
    }
    let payload;
    try {
      switch (pathname) {
        case "/about":
          payload = about();
          break;
        case "/overview":
          payload = overview();
          break;
        case "/activity":
          payload = activity();
          break;
        case "/trials":
          payload = trials(url);
          break;
        case "/findings":
          payload = findings();
          break;
        case "/campaigns":
          payload = campaigns_();
          break;
        case "/p2chain":
          payload = p2chain();
          break;
        case "/p2overview":
          payload = p2overview();
          break;
        case "/paper/sessions":
          payload = paperSessions();
          break;
        default:
          sendJson(req, res, 404, { error: "not_found", path: `${CONSOLE_BASE}${pathname}` });
          return;
      }
    } catch (error) {
      // A handler that throws must not look like an empty result: say it failed.
      onWarn(`console endpoint ${pathname} failed: ${messageOf(error)}`);
      sendJson(req, res, 500, { error: "handler_failed", path: `${CONSOLE_BASE}${pathname}`, message: messageOf(error) });
      return;
    }
    sendJson(req, res, 200, payload);
  }

  function handleDist(req, res, pathname) {
    if (!ALLOWED_METHODS.has(req.method ?? "")) {
      methodNotAllowed(res);
      return;
    }
    const resolved = resolveDistPath(distRoot, pathname);
    if (resolved === null) {
      notFound(res);
      return;
    }
    const candidate = hasExtension(resolved.absolutePath) ? resolved.absolutePath : join(distRoot, "index.html");
    if (!isWithinRoot([distRoot], candidate, realpathSync)) {
      notFound(res);
      return;
    }
    let stats;
    try {
      stats = statSync(candidate);
    } catch {
      // A clean miss on a static asset is a 404; the bundle has not been built, or the path is
      // genuinely not part of it.
      notFound(res, "not found; if the bundle has not been built yet, run `npm run build` in ui/\n");
      return;
    }
    if (!stats.isFile()) {
      notFound(res);
      return;
    }
    res.statusCode = 200;
    res.setHeader("Content-Type", contentTypeFor(candidate));
    res.setHeader("Content-Length", String(stats.size));
    res.setHeader("X-Content-Type-Options", "nosniff");
    res.setHeader("Cache-Control", "no-store");
    if (req.method === "HEAD") {
      res.end();
      return;
    }
    res.end(readFileSync(candidate));
  }

  function handle(req, res) {
    let url;
    try {
      url = new URL(req.url ?? "/", "http://127.0.0.1");
    } catch {
      notFound(res);
      return;
    }
    const pathname = url.pathname;

    if (pathname === CONSOLE_BASE || pathname.startsWith(`${CONSOLE_BASE}/`)) {
      handleConsole(req, res, pathname.slice(CONSOLE_BASE.length) || "/", url);
      return;
    }
    // The artifact middleware owns /artifacts and calls on when the path is not its own.
    artifactMiddleware(req, res, () => handleDist(req, res, pathname));
  }

  /**
   * The console API alone, as connect-style middleware.
   *
   * The dev server mounts THIS rather than `handle`: Vite already owns the bundle, so the console
   * contributes only its own data layer, at the same origin, which keeps the app's
   * `connect-src 'self'` Content-Security-Policy intact.
   */
  function handleApi(req, res, next) {
    let url;
    try {
      url = new URL(req.url ?? "/", "http://127.0.0.1");
    } catch {
      if (typeof next === "function") next();
      else notFound(res);
      return;
    }
    const pathname = url.pathname;
    if (pathname !== CONSOLE_BASE && !pathname.startsWith(`${CONSOLE_BASE}/`)) {
      if (typeof next === "function") next();
      else notFound(res);
      return;
    }
    handleConsole(req, res, pathname.slice(CONSOLE_BASE.length) || "/", url);
  }

  return {
    handle,
    handleApi,
    about,
    endpoints: ENDPOINTS,
    paths: { registryPath, manifestPath, recordsPath, chainRoot, tempDir, paperSessionsRoot: join(repoRoot, "data", "reports", "paper", "sessions") },
  };
}

/** Start the service on the loopback interface. Returns the listening server. */
export function startConsoleService(options, { port = DEFAULT_CONSOLE_PORT, host = "127.0.0.1" } = {}) {
  const service = createConsoleService(options);
  const server = createServer((req, res) => service.handle(req, res));
  server.listen(port, host);
  return { server, service };
}

/* ------------------------------------------------------------------------------------------------ */

/**
 * A job's elapsed time, as the difference between two timestamps the record and the clock state.
 *
 * A start time LATER than now is reported as such rather than clamped to zero. Clamping looks
 * harmless and is not: a manifest written with a local time where a UTC time was meant produces a
 * future start, and silently showing "0 s" hides exactly the mistake a viewer needs to see.
 */
function elapsedOf(startedAtUtc, observedAtMs) {
  const started = Date.parse(startedAtUtc);
  if (Number.isNaN(started)) {
    return { elapsed_seconds: null, started_in_future: false, elapsed_note: "the start time is not a parseable timestamp" };
  }
  const seconds = Math.round((observedAtMs - started) / 1000);
  if (seconds < 0) {
    return {
      elapsed_seconds: null,
      started_in_future: true,
      elapsed_note: `the declared start time is ${-seconds} s in the future relative to this reading: it is probably not UTC`,
    };
  }
  return { elapsed_seconds: seconds, started_in_future: false, elapsed_note: null };
}

function signatureOf(paths) {
  const parts = [];
  for (const path of paths) {
    try {
      const stats = statSync(path);
      parts.push(`${path}:${stats.size}:${stats.mtimeMs}`);
    } catch {
      parts.push(`${path}:absent`);
    }
  }
  return parts.join("|");
}

function hasExtension(path) {
  const last = path.slice(path.lastIndexOf("/") + 1);
  return last.includes(".");
}

function contentTypeFor(path) {
  const dot = path.lastIndexOf(".");
  const extension = dot === -1 ? "" : path.slice(dot).toLowerCase();
  return DIST_CONTENT_TYPES[extension] ?? "application/octet-stream";
}

function readJsonFileForFindings(path) {
  const file = readJsonFile(path);
  return file.present ? { path, sha256: file.sha256, body: file.body, parse_error: file.parse_error ?? null } : null;
}

function sendJson(req, res, status, payload) {
  const body = JSON.stringify(payload, null, 2);
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.setHeader("Content-Length", String(Buffer.byteLength(body)));
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Cache-Control", "no-store");
  // An API response is data, never a document: it may load nothing and run nothing.
  res.setHeader("Content-Security-Policy", "default-src 'none'; sandbox");
  if (req.method === "HEAD") {
    res.end();
    return;
  }
  res.end(body);
}

function methodNotAllowed(res) {
  res.statusCode = 405;
  res.setHeader("Allow", "GET, HEAD");
  res.setHeader("Content-Type", "text/plain; charset=utf-8");
  res.setHeader("Cache-Control", "no-store");
  res.end("method not allowed\n");
}

function notFound(res, message = "not found\n") {
  res.statusCode = 404;
  res.setHeader("Content-Type", "text/plain; charset=utf-8");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Cache-Control", "no-store");
  res.end(message);
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error);
}
