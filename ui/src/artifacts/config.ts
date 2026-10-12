/**
 * Where the artifacts are fetched from.
 *
 * Configurable, because the dashboard must be able to read a checkout that is not this one
 * (a served copy of `reports/` on another port, a built bundle pointed at a static host).
 * Override with `VITE_ARTIFACT_BASE` at build/dev time; the default matches the dev-time
 * middleware in `vite.config.ts`.
 *
 * The app makes no other network request of any kind.
 */
export const ARTIFACT_BASE: string = normalizeBase(
  (import.meta.env.VITE_ARTIFACT_BASE as string | undefined) ?? "/artifacts",
);

function normalizeBase(base: string): string {
  const trimmed = base.trim();
  if (trimmed === "" || trimmed === "/") return "";
  return trimmed.endsWith("/") ? trimmed.slice(0, -1) : trimmed;
}

/** The absolute URL for a repository-relative artifact path. */
export function artifactUrl(path: string): string {
  return `${ARTIFACT_BASE}/${path}`;
}
