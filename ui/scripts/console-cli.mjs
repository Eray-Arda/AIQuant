#!/usr/bin/env node
/**
 * `npm run console` — start the console's read-only service.
 *
 * It serves the WHOLE console from one process on the loopback interface: the JSON API under
 * `/console`, the repository's artifacts under `/artifacts` (the v1 middleware, unchanged), and the
 * built bundle at `/`.
 *
 * The repository root is derived from THIS file's location, never from `process.cwd()`, so the
 * service reads the same checkout no matter where it is launched from and no absolute path is ever
 * committed. `--repo-root` overrides it when the console must watch a DIFFERENT checkout — which is
 * the normal case during a run, because the running job's `data/` and `reports/` live in the
 * checkout that launched it.
 *
 * READ-ONLY: the listener answers GET and HEAD; there is no route that writes, and no shell is ever
 * executed. See `console-server.mjs` for the guarantees and `docs/ui.md` for the contract.
 */
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { CONSOLE_BASE, DEFAULT_CONSOLE_PORT, startConsoleService } from "./console-server.mjs";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url)).replace(/\/$/, "");
const DIST_ROOT = fileURLToPath(new URL("../dist", import.meta.url)).replace(/\/$/, "");

const USAGE = `aiquant console — a read-only service over the programme's live state and artifacts

Usage: npm run console -- [options]

  --repo-root <path>        the checkout to read (default: this repository)
  --port <n>                the port to bind on 127.0.0.1 (default: ${DEFAULT_CONSOLE_PORT})
  --registry <path>         the C1 registry (default: <repo-root>/data/registry.sqlite)
  --manifest <path>         the jobs manifest (default: <repo-root>/data/runs/jobs.json)
  --records-path <path>     the campaign-records array
                            (default: <repo-root>/data/reports/campaigns/records.json)
  --chain-root <path>       the Phase-1 real campaign chain
                            (default: <repo-root>/data/reports/phase1)
  --discovery-record <path> an optional Phase-1 record; when present the Findings panel shows it
  --log-tail-bytes <n>      the bounded log tail, at most 65536 (default: 8192)
  --candidate-limit <n>     how many candidates one response carries, at most 2000 (default: 200)
  --help                    this text

The service answers GET and HEAD only. It never writes to the repository, never executes a shell,
and opens the registry with mode=ro on a copy in its own temporary directory.
`;

function parseArgs(argv) {
  const options = { repoRoot: REPO_ROOT, port: DEFAULT_CONSOLE_PORT, tailBytes: undefined, candidateLimit: undefined };
  const take = (index, name) => {
    const value = argv[index + 1];
    if (value === undefined || value.startsWith("--")) {
      throw new Error(`${name} needs a value`);
    }
    return value;
  };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    switch (arg) {
      case "--repo-root":
        options.repoRoot = take(index, arg);
        index += 1;
        break;
      case "--port":
        options.port = Number(take(index, arg));
        index += 1;
        break;
      case "--registry":
        options.registryPath = take(index, arg);
        index += 1;
        break;
      case "--manifest":
        options.manifestPath = take(index, arg);
        index += 1;
        break;
      case "--records-path":
        options.recordsPath = take(index, arg);
        index += 1;
        break;
      case "--chain-root":
        options.chainRoot = take(index, arg);
        index += 1;
        break;
      case "--discovery-record":
        options.discoveryRecordPath = take(index, arg);
        index += 1;
        break;
      case "--log-tail-bytes":
        options.tailBytes = Number(take(index, arg));
        index += 1;
        break;
      case "--candidate-limit":
        options.candidateLimit = Number(take(index, arg));
        index += 1;
        break;
      case "--help":
      case "-h":
        options.help = true;
        break;
      default:
        throw new Error(`unknown option ${arg}`);
    }
  }
  return options;
}

function main() {
  let options;
  try {
    options = parseArgs(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`${error.message}\n\n${USAGE}`);
    process.exit(2);
  }
  if (options.help === true) {
    process.stdout.write(USAGE);
    return;
  }
  if (!Number.isInteger(options.port) || options.port < 0 || options.port > 65535) {
    process.stderr.write(`--port must be an integer in 0..65535\n`);
    process.exit(2);
  }
  const repoRoot = options.repoRoot;
  if (!existsSync(join(repoRoot, "src", "aiquant"))) {
    // A loud warning, not a refusal: the console is useful against a partial checkout, and the
    // panels' own absent states will say what is missing.
    process.stderr.write(
      `warning: ${repoRoot} does not look like the AIQuant checkout (no src/aiquant). The panels will report their sources as absent.\n`,
    );
  }

  const { server, service } = startConsoleService(
    {
      repoRoot,
      distRoot: DIST_ROOT,
      ...(options.registryPath === undefined ? {} : { registryPath: options.registryPath }),
      ...(options.manifestPath === undefined ? {} : { manifestPath: options.manifestPath }),
      ...(options.recordsPath === undefined ? {} : { recordsPath: options.recordsPath }),
      ...(options.chainRoot === undefined ? {} : { chainRoot: options.chainRoot }),
      discoveryRecordPath: options.discoveryRecordPath ?? null,
      ...(options.tailBytes === undefined ? {} : { logTailBytes: options.tailBytes }),
      ...(options.candidateLimit === undefined ? {} : { candidateLimit: options.candidateLimit }),
      onWarn: (message) => process.stderr.write(`warning: ${message}\n`),
    },
    { port: options.port },
  );

  // `listen` is asynchronous: `server.address()` is null until the socket is actually bound, so the
  // banner waits for the event (and a bind failure is reported rather than crashing on null).
  server.on("error", (error) => {
    const detail =
      error && error.code === "EADDRINUSE"
        ? `port ${options.port} is already in use; pass --port <n> to pick another`
        : String(error && error.message ? error.message : error);
    process.stderr.write(`the console service could not start: ${detail}\n`);
    process.exit(1);
  });
  server.on("listening", () => {
    const { port } = server.address();
    const paths = service.paths;
    process.stdout.write(
      [
        `AIQuant console — read-only service on http://127.0.0.1:${port}`,
        `  console API : http://127.0.0.1:${port}${CONSOLE_BASE}/about`,
        `  bundle      : ${existsSync(DIST_ROOT) ? DIST_ROOT : `${DIST_ROOT} (not built — run npm run build)`}`,
        `  repo root   : ${repoRoot}`,
        `  registry    : ${paths.registryPath}`,
        `  jobs        : ${paths.manifestPath}`,
        `  campaigns   : ${paths.recordsPath}`,
        `  p2 chain    : ${paths.chainRoot}`,
        `  temp        : ${paths.tempDir}`,
        `  methods     : GET, HEAD (everything else is 405)`,
        "",
      ].join("\n"),
    );
  });

  const shutdown = () => {
    server.close(() => process.exit(0));
  };
  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}

main();
