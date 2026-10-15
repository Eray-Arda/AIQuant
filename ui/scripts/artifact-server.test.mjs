// @vitest-environment node
/**
 * The artifact middleware, tested against a REAL http server rather than a mocked
 * request/response pair — the stream piping, the status codes and the headers are exactly
 * what the browser will meet.
 *
 * This is the only server-side surface the dashboard has, so the assertions are about safety
 * properties, not just the happy path: GET/HEAD only, a closed root and extension allow-list,
 * no directory listing, no path traversal, no symlink escape, and no caching (a stale body
 * would silently defeat the digest badge).
 *
 * Paths are sent using `http.request` with an explicit `path`, because `fetch`/`URL` would
 * normalize `..` away before it ever reached the server — hiding the very case under test.
 */
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { createServer } from "node:http";
import { request } from "node:http";
import { mkdtempSync, mkdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createArtifactMiddleware } from "./artifact-server.mjs";

let root;
let server;
let port;
let warnings;

beforeAll(async () => {
  server = createServer();
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  port = server.address().port;
});

afterAll(async () => {
  await new Promise((resolve) => server.close(resolve));
});

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), "aiquant-server-"));
  warnings = [];
  mkdirSync(join(root, "reports", "gate_a"), { recursive: true });
  mkdirSync(join(root, "data", "reports", "pb5"), { recursive: true });
  writeFileSync(join(root, "reports", "gate_a", "gate_a.json"), '{"ok":true}');
  writeFileSync(join(root, "data", "reports", "pb5", "detail.jsonl.gz"), "gz-bytes");
  writeFileSync(join(root, "secret.txt"), "top secret");
  server.removeAllListeners("request");
  const middleware = createArtifactMiddleware({ repoRoot: root, onWarn: (message) => warnings.push(message) });
  // Vite/Connect always passes a `next`; stand one in that answers 404, so a declined
  // request is distinguishable from a served one.
  server.on("request", (req, res) => {
    middleware(req, res, () => {
      res.statusCode = 404;
      res.setHeader("Content-Type", "text/plain; charset=utf-8");
      res.end("declined by the artifact middleware\n");
    });
  });
});

afterEach(() => {
  rmSync(root, { recursive: true, force: true });
});

function raw(method, path) {
  return new Promise((resolve, reject) => {
    const req = request({ host: "127.0.0.1", port, method, path }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => (body += chunk));
      res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body }));
    });
    req.on("error", reject);
    req.end();
  });
}

describe("createArtifactMiddleware", () => {
  it("serves a committed artifact with the right type and no-store", async () => {
    const res = await raw("GET", "/artifacts/reports/gate_a/gate_a.json");
    expect(res.status).toBe(200);
    expect(res.body).toBe('{"ok":true}');
    expect(res.headers["content-type"]).toBe("application/json; charset=utf-8");
    expect(res.headers["cache-control"]).toBe("no-store");
    expect(res.headers["x-content-type-options"]).toBe("nosniff");
    expect(res.headers["content-length"]).toBe("11");
  });

  it("serves the gitignored data/reports root as gzip", async () => {
    const res = await raw("GET", "/artifacts/data/reports/pb5/detail.jsonl.gz");
    expect(res.status).toBe(200);
    expect(res.headers["content-type"]).toBe("application/gzip");
    expect(res.body).toBe("gz-bytes");
  });

  it("answers HEAD with headers and no body", async () => {
    const res = await raw("HEAD", "/artifacts/reports/gate_a/gate_a.json");
    expect(res.status).toBe(200);
    expect(res.body).toBe("");
    expect(res.headers["content-length"]).toBe("11");
  });

  it.each(["POST", "PUT", "DELETE", "PATCH"])("refuses %s with 405 and an Allow header", async (method) => {
    const res = await raw(method, "/artifacts/reports/gate_a/gate_a.json");
    expect(res.status).toBe(405);
    expect(res.headers.allow).toBe("GET, HEAD");
    // The refusal must not have touched the file.
    expect(res.body).not.toContain("ok");
  });

  it.each([
    ["/artifacts/../secret.txt", "raw traversal"],
    ["/artifacts/reports/../../secret.txt", "traversal from inside a root"],
    ["/artifacts/secret.txt", "a file at the repository root"],
    ["/artifacts/reports/../secret.txt", "sibling escape"],
    ["/artifacts/reports/%2e%2e/secret.txt", "percent-encoded traversal"],
    ["/artifacts/reports/..%2Fsecret.txt", "encoded separator"],
    ["/artifacts/src/aiquant/thing.py", "a non-artifact root"],
    ["/artifacts/reports/gate_a/gate_a.exe", "an extension outside the allow-list"],
    ["/artifacts/reports/gate_a", "a directory"],
  ])("refuses %s (%s) with a uniform 404", async (path) => {
    const res = await raw("GET", path);
    expect(res.status).toBe(404);
    expect(res.body).toBe("not found\n");
  });

  it("refuses a symlink that escapes the artifact roots", async () => {
    symlinkSync(join(root, "secret.txt"), join(root, "reports", "leak.json"));
    const res = await raw("GET", "/artifacts/reports/leak.json");
    expect(res.status).toBe(404);
    expect(res.body).not.toContain("top secret");
    expect(warnings.some((message) => message.includes("outside the artifact roots"))).toBe(true);
  });

  it("ignores a query string", async () => {
    const res = await raw("GET", "/artifacts/reports/gate_a/gate_a.json?cachebust=1");
    expect(res.status).toBe(200);
  });

  it("declines a request outside the artifact base instead of serving it", async () => {
    const res = await raw("GET", "/index.html");
    expect(res.status).toBe(404);
    expect(res.body).toBe("declined by the artifact middleware\n");
  });
});
