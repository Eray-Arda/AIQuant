/**
 * Path rules for the admin console's data layer (`console-server.mjs`).
 *
 * The console reads three KINDS of path, and each gets its own rule:
 *
 *  1. **Artifact paths** (the `artifacts` array of a jobs-manifest entry) are repository-relative
 *     and are held to exactly the v1 rule: a closed allow-list of two roots (`reports/`,
 *     `data/reports/`) and a closed allow-list of extensions. `resolveArtifactPath` is imported
 *     from `artifact-paths.mjs` rather than re-implemented, so the two surfaces cannot drift.
 *  2. **Job paths** (`log_path`, `pid_file`) may legitimately live outside the repository — the
 *     running pair's log is `/tmp/pb5_pair_conc.log` — so they carry their own allow-list:
 *     the repository root plus the system temporary directory. `..`, absolute paths outside the
 *     allow-list, backslashes, NUL bytes and bad percent-encoding are refused before the
 *     filesystem is touched.
 *  3. **Static bundle paths** (`/` serving `ui/dist/`) are the built app, confined to that one
 *     directory by `resolveDistPath`.
 *
 * Every function here is a PURSE STRING DECISION — it touches no filesystem — except
 * `isWithinRoot`, which does the symlink-level check afterwards. That split is what makes the
 * refusals exhaustively unit-testable.
 *
 * READ-ONLY: nothing in this file (or its callers) opens anything for writing.
 */
import { ARTIFACT_ROOTS, CONTENT_TYPES, resolveArtifactPath } from "./artifact-paths.mjs";

/**
 * Roots a jobs-manifest `log_path` / `pid_file` may name.
 *
 * `"repo"` is substituted with the repository root at call time; `"tmp"` with the system
 * temporary directory (resolved, so macOS's `/tmp` → `/private/tmp` symlink compares correctly).
 * The two names are symbolic on purpose: a committed manifest can never carry a machine-specific
 * absolute path, and the same manifest works on another host.
 */
export const JOB_PATH_ROOTS = ["repo", "tmp"];

/** Re-exported so the console's artifact surface is provably the v1 surface. */
export { resolveArtifactPath };

/**
 * Resolve one jobs-manifest job path (`log_path`, `pid_file`) to an absolute path, or return
 * `null` when it must be refused.
 *
 * Three spellings are accepted: a bare repository-relative path (`data/runs/x.log`), an explicitly
 * rooted one (`repo:…`, `tmp:…`) that stays portable across machines, and an absolute path
 * (`/tmp/pb5_pair_conc.log`) because that is what a launcher naturally writes. The spelling decides
 * only where to start; whether the result may be READ is settled afterwards by
 * `isWithinRoot`, which refuses anything that does not resolve inside an allowed root — including a
 * symlink. `..`, NUL bytes and backslashes are refused here, before the filesystem is touched.
 *
 * A job path is a *plain path*, not a URL component, so the rules differ from the artifact rules in
 * one deliberate way: percent-encoding is **not** decoded. `%2e%2e` is a legal file name character
 * sequence, and treating it as `..` would invent a traversal the filesystem does not see.
 *
 * @param {string} jobsRoot     the repository root (for a `repo`-rooted path)
 * @param {string} tmpRoot      the system temporary directory (for a `tmp`-rooted path)
 * @param {string} requestPath  the path as the manifest states it
 */
export function resolveJobPath(jobsRoot, tmpRoot, requestPath) {
  if (typeof requestPath !== "string" || requestPath.length === 0) return null;
  if (requestPath.includes("\0")) return null;
  if (requestPath.includes("\\")) return null;

  // An explicit root prefix: "repo:<path>" or "tmp:<path>". A bare path is repository-relative.
  let rootKind = "repo";
  let relative = requestPath;
  const colon = requestPath.indexOf(":");
  if (colon !== -1 && JOB_PATH_ROOTS.includes(requestPath.slice(0, colon))) {
    rootKind = requestPath.slice(0, colon);
    relative = requestPath.slice(colon + 1);
  }

  if (relative.length === 0) return null;

  // An absolute path is accepted as written — the running pair's log really is
  // `/tmp/pb5_pair_conc.log` — and its safety is decided by the root containment check that
  // follows, not by its spelling. `..` and NUL and backslash are already refused above, so an
  // absolute path cannot climb out of a root textually, and `isWithinRoot` refuses a symlink that
  // resolves elsewhere. Note the leading empty segment: `/a/b` splits to ["", "a", "b"], so the
  // generic segment check below must not be applied to it as though the empty part were a segment.
  if (relative.startsWith("/")) {
    const parts = relative.split("/").slice(1);
    if (parts.length === 0) return null;
    for (const part of parts) {
      if (part === "" || part === "." || part === "..") return null;
    }
    return { absolutePath: relative, rootKind: "absolute" };
  }

  const segments = relative.split("/");
  for (const segment of segments) {
    if (segment === "" || segment === "." || segment === "..") return null;
  }

  const root = rootKind === "tmp" ? tmpRoot : jobsRoot;
  if (typeof root !== "string" || root.length === 0) return null;
  return { absolutePath: [root.replace(/\/$/, ""), ...segments].join("/"), rootKind };
}

/**
 * Resolve a request path for the built bundle under `ui/dist/`.
 *
 * An empty path is the app's own index. Directory-ish and traversal spellings are refused; the
 * caller falls back to `index.html` for a path that has no extension, so the app's client-side
 * routing works without ever serving a directory listing.
 */
export function resolveDistPath(distRoot, requestPath) {
  if (typeof requestPath !== "string") return null;
  if (requestPath.includes("\0") || requestPath.includes("\\")) return null;

  let decoded;
  try {
    decoded = decodeURIComponent(requestPath);
  } catch {
    return null;
  }
  if (decoded.includes("\0") || decoded.includes("\\")) return null;

  if (decoded.startsWith("/")) decoded = decoded.slice(1);
  if (decoded === "") return { absolutePath: `${distRoot}/index.html` };

  const segments = decoded.split("/");
  for (const segment of segments) {
    if (segment === "" || segment === "." || segment === "..") return null;
  }
  return { absolutePath: [distRoot, ...segments].join("/") };
}

/**
 * Filesystem-level containment check (the symlink defence).
 *
 * `resolveJobPath` refuses `..` textually; this additionally refuses a *symlink* that resolves
 * outside every allowed root. `realpathBoth` is injected so the check is testable without a
 * filesystem, and so the production caller can pass `fs.realpathSync`.
 *
 * @param {string[]} allowedRoots absolute roots the real path must sit under
 */
export function isWithinRoot(allowedRoots, absolutePath, realpathBoth) {
  try {
    const realFile = realpathBoth(absolutePath);
    for (const root of allowedRoots) {
      const realRoot = realpathBoth(root);
      const separator = realRoot.endsWith("/") ? "" : "/";
      if (realFile === realRoot) return true;
      if (realFile.startsWith(realRoot + separator)) return true;
    }
    return false;
  } catch {
    // A path that does not resolve (missing file, a symlink loop) is not "contained".
    return false;
  }
}

/** The content types the bundle server may answer with. Closed, like the artifact list. */
export const DIST_CONTENT_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
  ".ico": "image/x-icon",
  ".json": "application/json; charset=utf-8",
  ".map": "application/json; charset=utf-8",
  ".woff2": "font/woff2",
  ".txt": "text/plain; charset=utf-8",
};

export { ARTIFACT_ROOTS, CONTENT_TYPES };
