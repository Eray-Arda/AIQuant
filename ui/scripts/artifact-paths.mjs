/**
 * Path rules shared by the artifact HTTP middleware (`artifact-server.mjs`) and the digest
 * index generator (`artifact-index.mjs`).
 *
 * The dashboard is READ-ONLY over the repository. Nothing in this file (or its callers) ever
 * opens an artifact for writing, creates one, or deletes one. The only reason this module
 * exists is to make "which files may the browser ask for" a single, auditable decision.
 *
 * Plain JavaScript on purpose: it is imported both by the Vite config (bundled by esbuild)
 * and by a bare `node scripts/artifact-index.mjs` run, so it must need no build step.
 */

/** The URL prefix the browser fetches from. */
export const ARTIFACT_BASE = "/artifacts";

/**
 * Repository-relative directories that may be served. `reports/` holds the committed
 * aggregates; `data/reports/` holds the gitignored detail artifacts (for example the PB5
 * `baselines_detail.jsonl.gz`, which is far too large to commit).
 */
export const ARTIFACT_ROOTS = ["reports", "data/reports"];

/**
 * Extensions the middleware will serve. A closed allow-list: an artifact type that is not
 * listed here is not reachable over HTTP, which keeps the exposed surface to the artifact
 * formats the panels actually render.
 */
export const CONTENT_TYPES = {
  ".json": "application/json; charset=utf-8",
  ".md": "text/plain; charset=utf-8",
  ".txt": "text/plain; charset=utf-8",
  ".csv": "text/csv; charset=utf-8",
  ".jsonl": "application/x-ndjson; charset=utf-8",
  ".gz": "application/gzip",
  ".yaml": "text/plain; charset=utf-8",
  ".yml": "text/plain; charset=utf-8",
};

/**
 * Resolve a repository-relative artifact path to an absolute path, or return `null` when the
 * request must be refused.
 *
 * Refused: absolute paths, `..` in any position, empty/`.` segments, backslashes, NUL bytes,
 * percent-encoding that decodes into any of the above, and any path outside `ARTIFACT_ROOTS`.
 *
 * This is a pure string decision — it touches no filesystem — so it is cheap to unit-test
 * exhaustively. `isContainedIn` does the filesystem-level check (symlinks) afterwards.
 */
export function resolveArtifactPath(repoRoot, requestPath) {
  if (typeof requestPath !== "string" || requestPath.length === 0) return null;
  if (requestPath.includes("\0")) return null;

  let decoded;
  try {
    decoded = decodeURIComponent(requestPath);
  } catch {
    return null; // malformed percent-encoding
  }
  if (decoded.includes("\0")) return null;
  if (decoded.includes("\\")) return null;
  if (decoded.startsWith("/")) decoded = decoded.slice(1);
  if (decoded.length === 0) return null;

  const segments = decoded.split("/");
  for (const segment of segments) {
    if (segment === "" || segment === "." || segment === "..") return null;
  }

  const allowed = ARTIFACT_ROOTS.some((root) => {
    const rootSegments = root.split("/");
    return rootSegments.every((part, index) => segments[index] === part);
  });
  if (!allowed) return null;

  const extension = extensionOf(segments[segments.length - 1]);
  if (!(extension in CONTENT_TYPES)) return null;

  return { absolutePath: [repoRoot, ...segments].join("/"), extension };
}

export function extensionOf(fileName) {
  const dot = fileName.lastIndexOf(".");
  return dot === -1 ? "" : fileName.slice(dot).toLowerCase();
}

/**
 * Filesystem-level containment check. `resolveArtifactPath` already refuses `..` textually;
 * this additionally refuses a *symlink* inside an allowed root that points outside it.
 *
 * Uses `realpathSync` on both sides so the comparison is between fully resolved paths.
 */
export function isContainedIn(repoRoot, absolutePath, realpathSync) {
  try {
    const realRoot = realpathSync(repoRoot);
    const realFile = realpathSync(absolutePath);
    const separator = realRoot.endsWith("/") ? "" : "/";
    if (realFile === realRoot) return false;
    if (!realFile.startsWith(realRoot + separator)) return false;
    // The real path must still sit under one of the allowed roots.
    const relative = realFile.slice(realRoot.length + separator.length);
    const segments = relative.split("/");
    return ARTIFACT_ROOTS.some((root) => {
      const rootSegments = root.split("/");
      return rootSegments.every((part, index) => segments[index] === part);
    });
  } catch {
    return false;
  }
}
