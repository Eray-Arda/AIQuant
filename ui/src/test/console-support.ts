/**
 * Test support for the console panel tests.
 *
 * The panel tests mock the console READ LAYER (`src/console/client.ts`) rather than the hook, so the
 * real `useConsole` runs: the real endpoint URL, the real polling setup, the real error/absent
 * handling and the real panel rendering. Only the document comes from a fixture.
 *
 * Fixtures are small synthetic documents that follow the REAL payload shapes the service emits —
 * `ui/scripts/console-*.mjs` is the authority. Production payloads (a registry with thousands of
 * candidates, a 50 000-byte log tail) are never copied into the repository.
 */
import type { ConsoleOutcome } from "../console/client";

/** The endpoint fixtures, keyed by the path AFTER the console base (e.g. "/activity"). */
export const consoleFixtures: Record<string, unknown> = {};

/** Replace the fixture set, so each test starts from a known state. */
export function serveConsole(entries: Record<string, unknown> = {}): void {
  for (const key of Object.keys(consoleFixtures)) delete consoleFixtures[key];
  Object.assign(consoleFixtures, entries);
}

/** Withdraw one fixture, so a test can exercise the service-reported absent state. */
export function withdrawConsole(endpoint: string): void {
  delete consoleFixtures[endpoint];
}

/**
 * A `readConsoleJson` replacement that serves the fixture registry.
 *
 * An unregistered endpoint is a 404 — which is what a service that does not implement an endpoint
 * looks like over the wire, so the panels' "the service does not answer this" state is exercised
 * through the same path the browser takes.
 */
export async function readConsoleJsonMock<T>(url: string): Promise<ConsoleOutcome<T>> {
  const endpoint = url.startsWith("/console") ? url.slice("/console".length) : url;
  if (!(endpoint in consoleFixtures)) return { kind: "absent", status: 404 };
  return { kind: "ok", status: 200, body: consoleFixtures[endpoint] as T, bytes: 256 };
}
