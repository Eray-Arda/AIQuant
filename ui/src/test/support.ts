/**
 * Test support for the panel component tests.
 *
 * Panel tests mock the READ LAYER (`src/artifacts/read.ts`) rather than the hook, so the real
 * `useArtifact` runs: the real index lookup, the real `judgeDigest` comparison, and the real
 * panel rendering. Only the bytes come from a fixture.
 *
 * Fixtures are small synthetic documents that follow the REAL artifact schemas — the fields a
 * panel actually reads, nothing more. Production artifacts (the 7 MiB PB2 audit, a future
 * 24 MiB PB5 report) are never copied into the repository.
 *
 * The hashing path itself is exercised for real, with no stubs, in `src/artifacts/read.test.ts`
 * and `src/artifacts/verify.test.ts`.
 */
import { artifactIndex } from "../artifacts/index";
import type { ArtifactOutcome, ParseMode } from "../artifacts/protocol";

export const FIXTURE_DIGEST = "a".repeat(64);
export const OTHER_DIGEST = "b".repeat(64);

/** A fixture: a body, optionally with a forced digest to drive the mismatch state. */
export interface Fixture {
  body: unknown;
  /** When set, the served bytes "hash" to this instead of the indexed digest. */
  forceDigest?: string;
  /** When true, the server answers 404 even though a body is registered. */
  absent?: boolean;
}

export type FixtureRegistry = Record<string, Fixture | unknown>;

function isFixture(value: unknown): value is Fixture {
  return typeof value === "object" && value !== null && "body" in value;
}

function digestForPath(path: string): string | null {
  for (const entry of Object.values(artifactIndex.artifacts)) {
    if (entry.path === path) return entry.sha256;
  }
  return null;
}

/**
 * A `readArtifact` replacement that serves the fixture registry.
 *
 * An unregistered path is a 404 — which is exactly what a not-yet-produced artifact looks
 * like over the wire, so the panels' empty states are exercised through the same path the
 * browser takes.
 */
export function readMock(registry: FixtureRegistry) {
  return async (url: string, mode: ParseMode): Promise<ArtifactOutcome> => {
    const path = url.startsWith("/artifacts/") ? url.slice("/artifacts/".length) : url;
    if (!(path in registry)) return { kind: "absent", status: 404 };

    const raw = registry[path];
    const fixture: Fixture = isFixture(raw) ? raw : { body: raw };
    if (fixture.absent === true) return { kind: "absent", status: 404 };

    const digest = fixture.forceDigest ?? digestForPath(path) ?? FIXTURE_DIGEST;
    const body = mode === "json" ? fixture.body : mode === "text" ? JSON.stringify(fixture.body) : null;
    return { kind: "ok", status: 200, digest, byteLength: 128, body };
  };
}
