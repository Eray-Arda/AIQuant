/**
 * Where the console's data layer is reached.
 *
 * In development the service is mounted INSIDE the Vite dev server (see `vite.config.ts`), so the
 * console API is same-origin and the app's Content-Security-Policy needs no relaxation:
 * `connect-src 'self'` already covers it. Running the standalone service (`npm run console`) serves
 * the built bundle from the same origin too, so the default holds in both modes.
 *
 * `VITE_CONSOLE_BASE` exists for the one case the default cannot cover: a bundle served from
 * somewhere else that must reach a console service on another port.
 */
export const CONSOLE_BASE: string = normalizeBase(
  (import.meta.env.VITE_CONSOLE_BASE as string | undefined) ?? "/console",
);

function normalizeBase(base: string): string {
  const trimmed = base.trim();
  if (trimmed === "" || trimmed === "/") return "";
  return trimmed.endsWith("/") ? trimmed.slice(0, -1) : trimmed;
}

/** The absolute URL for one console endpoint (a path beginning with `/`). */
export function consoleUrl(endpoint: string): string {
  return `${CONSOLE_BASE}${endpoint}`;
}

/** How often a live panel re-asks the service. */
export const LIVE_POLL_MS = 5000;
