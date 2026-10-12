/**
 * The fixture registry the panel tests serve from.
 *
 * It is a single mutable object shared by the test body and the `readArtifact` mock, so a
 * test can register a body, withdraw it to exercise the empty state, or force a digest to
 * exercise the mismatch state — all without re-installing a mock.
 */
export const registry: Record<string, unknown> = {};

/** Replace the registry's contents, so each test starts from a known set. */
export function serve(entries: Record<string, unknown> = {}): void {
  for (const key of Object.keys(registry)) delete registry[key];
  Object.assign(registry, entries);
}
