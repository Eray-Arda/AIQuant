/**
 * Types for `artifact-paths.mjs`.
 *
 * The implementation stays plain JavaScript so a bare `node scripts/artifact-index.mjs` needs
 * no build step; this declaration gives the Vite config and the tests a checked surface.
 */

export declare const ARTIFACT_BASE: string;
export declare const ARTIFACT_ROOTS: string[];
export declare const CONTENT_TYPES: Record<string, string>;

export interface ResolvedArtifact {
  absolutePath: string;
  extension: string;
}

export declare function resolveArtifactPath(repoRoot: string, requestPath: string): ResolvedArtifact | null;

export declare function extensionOf(fileName: string): string;

export declare function isContainedIn(
  repoRoot: string,
  absolutePath: string,
  realpathSync: (path: string) => string,
): boolean;
