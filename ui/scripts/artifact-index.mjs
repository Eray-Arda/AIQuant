/**
 * Digest index generator: `npm run index`.
 *
 * Walks the declared artifact list (`ui/artifacts.manifest.json`), computes the SHA-256 of
 * each file's BYTES, and writes `ui/src/generated/artifact-index.json`. The browser then
 * re-computes the same digest over the bytes it actually receives and compares — so a panel
 * can say "verified" only when the bytes on screen are the bytes that were indexed.
 *
 * Why an index at all: none of the committed JSON records embeds its own file digest (they
 * carry their *inputs'* digests, never their own). PD61 requires every panel to cite the
 * artifact + digest it renders, so the digest has to come from somewhere we control.
 *
 * Absence is a normal state, not an error: the programme's artifacts appear over time, and
 * "not produced yet" is a legitimate, honest panel state. A missing file is recorded as
 * `present: false` and the command still succeeds.
 *
 * READ-ONLY: this opens artifacts for reading only. It never writes anywhere except the
 * generated index under `ui/src/generated/`.
 */
import { createHash } from "node:crypto";
import { readFileSync, statSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
/** `ui/` — derived from this file's location, never a machine-specific literal. */
export const UI_ROOT = resolve(HERE, "..");
/** The repository root, one level above `ui/`. */
export const REPO_ROOT = resolve(UI_ROOT, "..");

export const MANIFEST_PATH = join(UI_ROOT, "artifacts.manifest.json");
export const INDEX_PATH = join(UI_ROOT, "src", "generated", "artifact-index.json");

export function readManifest(manifestPath = MANIFEST_PATH) {
  const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
  if (!Array.isArray(manifest.artifacts)) {
    throw new Error(`${manifestPath}: "artifacts" must be an array`);
  }
  const seen = new Set();
  for (const artifact of manifest.artifacts) {
    for (const field of ["id", "path", "panel", "label", "format"]) {
      if (typeof artifact[field] !== "string" || artifact[field].length === 0) {
        throw new Error(`${manifestPath}: artifact ${JSON.stringify(artifact.id)} lacks "${field}"`);
      }
    }
    if (seen.has(artifact.id)) {
      throw new Error(`${manifestPath}: duplicate artifact id ${JSON.stringify(artifact.id)}`);
    }
    seen.add(artifact.id);
    if (artifact.path.startsWith("/") || artifact.path.includes("..")) {
      throw new Error(`${manifestPath}: artifact ${artifact.id} path must be repository-relative`);
    }
  }
  return manifest;
}

export function sha256OfFile(absolutePath) {
  return createHash("sha256").update(readFileSync(absolutePath)).digest("hex");
}

/**
 * @returns {{ generatedAtUtc: string, generator: string, artifacts: Record<string, object> }}
 */
export function buildIndex({ manifest, repoRoot = REPO_ROOT, now = new Date() }) {
  const artifacts = {};
  for (const artifact of manifest.artifacts) {
    const absolutePath = join(repoRoot, artifact.path);
    let entry;
    try {
      const stats = statSync(absolutePath);
      if (!stats.isFile()) throw new Error("not a file");
      entry = {
        path: artifact.path,
        panel: artifact.panel,
        label: artifact.label,
        format: artifact.format,
        present: true,
        sha256: sha256OfFile(absolutePath),
        bytes: stats.size,
      };
    } catch {
      entry = {
        path: artifact.path,
        panel: artifact.panel,
        label: artifact.label,
        format: artifact.format,
        present: false,
        sha256: null,
        bytes: null,
      };
    }
    artifacts[artifact.id] = entry;
  }
  return {
    generatedAtUtc: now.toISOString(),
    generator: "ui/scripts/artifact-index.mjs",
    artifacts,
  };
}

export function writeIndex(index, indexPath = INDEX_PATH) {
  mkdirSync(dirname(indexPath), { recursive: true });
  // One artifact per line keeps the committed index readable in a diff.
  const ids = Object.keys(index.artifacts).sort();
  const lines = ids.map((id) => `    ${JSON.stringify(id)}: ${JSON.stringify(index.artifacts[id], null, 2).replace(/\n/g, "\n    ")}`);
  const body =
    `{\n` +
    `  "generatedAtUtc": ${JSON.stringify(index.generatedAtUtc)},\n` +
    `  "generator": ${JSON.stringify(index.generator)},\n` +
    `  "artifacts": {\n${lines.join(",\n")}\n  }\n}\n`;
  writeFileSync(indexPath, body, "utf8");
}

function main() {
  const manifest = readManifest();
  const index = buildIndex({ manifest });
  writeIndex(index);

  const entries = Object.entries(index.artifacts).sort(([a], [b]) => a.localeCompare(b));
  const present = entries.filter(([, entry]) => entry.present);
  for (const [id, entry] of entries) {
    const status = entry.present ? `${String(entry.bytes).padStart(10)}  ${entry.sha256}` : "        --  (not produced yet)";
    process.stdout.write(`${status}  ${id}  ${entry.path}\n`);
  }
  process.stdout.write(
    `\nindexed ${present.length}/${entries.length} artifacts -> ${INDEX_PATH.replace(`${REPO_ROOT}/`, "")}\n`,
  );
}

// Run only when invoked directly (`node scripts/artifact-index.mjs`), not when imported by a test.
if (process.argv[1] && resolve(process.argv[1]) === resolve(fileURLToPath(import.meta.url))) {
  main();
}
