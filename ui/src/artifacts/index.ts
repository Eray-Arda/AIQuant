/**
 * The generated digest index (`npm run index` writes `src/generated/artifact-index.json`).
 *
 * This is the app's only source of truth for "what does this artifact's bytes hash to". The
 * artifact files themselves cannot supply it — none of the committed records embeds its own
 * file digest, only its *inputs'* digests.
 */
import raw from "../generated/artifact-index.json";

export interface ArtifactIndexEntry {
  /** Repository-relative path; the browser fetches `<base>/<path>`. */
  path: string;
  panel: string;
  label: string;
  format: string;
  /** False when the producing job has not run yet. Legitimate, not an error. */
  present: boolean;
  sha256: string | null;
  bytes: number | null;
}

export interface ArtifactIndex {
  generatedAtUtc: string;
  generator: string;
  artifacts: Record<string, ArtifactIndexEntry>;
}

export const artifactIndex = raw as ArtifactIndex;

/**
 * The indexed entry for an id, or a synthesized placeholder for an id the index does not
 * know. An unindexed artifact is *not* silently treated as absent — the caller gets
 * `sha256: null`, which the verifier reports as `unindexed` rather than `verified`.
 */
export function entryFor(id: string): ArtifactIndexEntry {
  const found = artifactIndex.artifacts[id];
  if (found !== undefined) return found;
  return {
    path: id,
    panel: "unknown",
    label: id,
    format: "json",
    present: false,
    sha256: null,
    bytes: null,
  };
}

export function isIndexed(id: string): boolean {
  return Object.prototype.hasOwnProperty.call(artifactIndex.artifacts, id);
}

/** Every indexed artifact id belonging to a panel, in manifest order. */
export function idsForPanel(panel: string): string[] {
  return Object.entries(artifactIndex.artifacts)
    .filter(([, entry]) => entry.panel === panel)
    .map(([id]) => id);
}
