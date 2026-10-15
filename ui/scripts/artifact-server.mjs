/**
 * Read-only HTTP middleware exposing the repository's artifacts to the dashboard.
 *
 * Security posture (this is the app's only server-side surface):
 *  - GET and HEAD only. Every other method is refused with 405, so there is no write path
 *    at all — not for artifacts, not for anything else.
 *  - A closed allow-list of roots (`reports/`, `data/reports/`) and extensions.
 *  - Textual traversal (`..`, absolute, backslash, NUL, bad percent-encoding) is refused by
 *    `resolveArtifactPath`; symlink escapes are refused by `isContainedIn`.
 *  - No directory listing: a directory request is a 404, not an index.
 *  - `X-Content-Type-Options: nosniff` and `Cache-Control: no-store`; the latter matters
 *    because the dashboard verifies the digest of the bytes it receives, and a cached
 *    response could mask a change on disk.
 *  - Refusals are uniform and reveal nothing beyond "not found".
 */
import { createReadStream, realpathSync, statSync } from "node:fs";
import { ARTIFACT_BASE, CONTENT_TYPES, isContainedIn, resolveArtifactPath } from "./artifact-paths.mjs";

const ALLOWED_METHODS = new Set(["GET", "HEAD"]);

/**
 * @param {{ repoRoot: string, onWarn?: (message: string) => void }} options
 * @returns {import("node:http").RequestListener}
 */
export function createArtifactMiddleware({ repoRoot, onWarn }) {
  const warn = onWarn ?? (() => {});

  return function artifactMiddleware(req, res, next) {
    const url = req.url ?? "";
    const queryIndex = url.indexOf("?");
    const pathname = queryIndex === -1 ? url : url.slice(0, queryIndex);

    if (pathname !== ARTIFACT_BASE && !pathname.startsWith(`${ARTIFACT_BASE}/`)) {
      next();
      return;
    }

    if (!ALLOWED_METHODS.has(req.method ?? "")) {
      res.statusCode = 405;
      res.setHeader("Allow", "GET, HEAD");
      res.setHeader("Content-Type", "text/plain; charset=utf-8");
      res.end("method not allowed\n");
      return;
    }

    const relative = pathname.slice(ARTIFACT_BASE.length);
    const resolved = resolveArtifactPath(repoRoot, relative);
    if (resolved === null) {
      notFound(res);
      return;
    }

    if (!isContainedIn(repoRoot, resolved.absolutePath, realpathSync)) {
      warn(`artifact request refused (outside the artifact roots): ${pathname}`);
      notFound(res);
      return;
    }

    let stats;
    try {
      stats = statSync(resolved.absolutePath);
    } catch {
      notFound(res);
      return;
    }
    if (!stats.isFile()) {
      notFound(res);
      return;
    }

    res.statusCode = 200;
    res.setHeader("Content-Type", CONTENT_TYPES[resolved.extension]);
    res.setHeader("Content-Length", String(stats.size));
    res.setHeader("X-Content-Type-Options", "nosniff");
    res.setHeader("Content-Security-Policy", "default-src 'none'; sandbox");
    // A digest-verifying client must never read a stale body.
    res.setHeader("Cache-Control", "no-store");

    if (req.method === "HEAD") {
      res.end();
      return;
    }

    const stream = createReadStream(resolved.absolutePath);
    stream.on("error", () => {
      // Headers are already sent; the only honest move is to break the body so the client
      // sees a truncated read rather than a silently short file with a valid status.
      res.destroy();
    });
    stream.pipe(res);
  };
}

function notFound(res) {
  res.statusCode = 404;
  res.setHeader("Content-Type", "text/plain; charset=utf-8");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Cache-Control", "no-store");
  res.end("not found\n");
}
