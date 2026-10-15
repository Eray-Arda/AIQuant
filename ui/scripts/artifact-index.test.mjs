// @vitest-environment node
/**
 * The digest index generator.
 *
 * The load-bearing property is that the recorded digest is the SHA-256 of the file's BYTES —
 * the browser re-computes exactly that from what it receives, so any other definition would
 * make the badge meaningless. The second property is that absence is not an error: the
 * programme produces artifacts over time and "not produced yet" is a legitimate state.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createHash } from "node:crypto";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { existsSync } from "node:fs";
import { buildIndex, readManifest, writeIndex, sha256OfFile, MANIFEST_PATH, REPO_ROOT, UI_ROOT } from "./artifact-index.mjs";

let root;

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), "aiquant-index-"));
});

afterEach(() => {
  rmSync(root, { recursive: true, force: true });
});

function manifestOf(entries) {
  return { version: 1, artifacts: entries };
}

function artifact(id, path, extra = {}) {
  return { id, path, panel: "test", label: id, format: "json", ...extra };
}

function write(root, relativePath, contents) {
  const absolute = join(root, relativePath);
  mkdirSync(join(absolute, ".."), { recursive: true });
  writeFileSync(absolute, contents);
  return absolute;
}

describe("buildIndex", () => {
  it("records the sha256 of the file's bytes and its size", () => {
    write(root, "reports/a/thing.json", '{"hello":"world"}\n');
    const expected = createHash("sha256").update('{"hello":"world"}\n').digest("hex");

    const index = buildIndex({ manifest: manifestOf([artifact("thing", "reports/a/thing.json")]), repoRoot: root });

    expect(index.artifacts.thing.present).toBe(true);
    expect(index.artifacts.thing.sha256).toBe(expected);
    expect(index.artifacts.thing.bytes).toBe(18);
  });

  it("hashes bytes, not a re-serialized value", () => {
    // Same JSON, different whitespace -> different digest. A parser-based index would miss this.
    write(root, "reports/a/compact.json", '{"a":1}');
    write(root, "reports/a/pretty.json", '{\n  "a": 1\n}');
    const index = buildIndex({
      manifest: manifestOf([artifact("compact", "reports/a/compact.json"), artifact("pretty", "reports/a/pretty.json")]),
      repoRoot: root,
    });
    expect(index.artifacts.compact.sha256).not.toBe(index.artifacts.pretty.sha256);
  });

  it("records absence as present:false rather than failing", () => {
    const index = buildIndex({ manifest: manifestOf([artifact("missing", "reports/nope.json")]), repoRoot: root });
    expect(index.artifacts.missing.present).toBe(false);
    expect(index.artifacts.missing.sha256).toBeNull();
    expect(index.artifacts.missing.bytes).toBeNull();
  });

  it("treats a directory as absent, not as a zero-byte artifact", () => {
    mkdirSync(join(root, "reports", "adir"), { recursive: true });
    const index = buildIndex({ manifest: manifestOf([artifact("dir", "reports/adir")]), repoRoot: root });
    expect(index.artifacts.dir.present).toBe(false);
  });

  it("records repo-relative paths only, never a machine path", () => {
    write(root, "reports/a/thing.json", "{}");
    const index = buildIndex({ manifest: manifestOf([artifact("thing", "reports/a/thing.json")]), repoRoot: root });
    expect(index.artifacts.thing.path).toBe("reports/a/thing.json");
    expect(JSON.stringify(index)).not.toContain(root);
  });

  it("covers the gitignored data/reports root too", () => {
    write(root, "data/reports/pb5/baselines_detail.jsonl.gz", "gz");
    const index = buildIndex({
      manifest: manifestOf([artifact("detail", "data/reports/pb5/baselines_detail.jsonl.gz", { format: "jsonl.gz" })]),
      repoRoot: root,
    });
    expect(index.artifacts.detail.present).toBe(true);
  });

  it("writes a re-readable index with an entry per artifact", () => {
    write(root, "reports/a/thing.json", "{}");
    const index = buildIndex({ manifest: manifestOf([artifact("thing", "reports/a/thing.json")]), repoRoot: root });
    const out = join(root, "out", "artifact-index.json");
    writeIndex(index, out);
    const parsed = JSON.parse(readFileSync(out, "utf8"));
    expect(Object.keys(parsed.artifacts)).toEqual(["thing"]);
    expect(parsed.generator).toBe("ui/scripts/artifact-index.mjs");
  });
});

describe("sha256OfFile", () => {
  it("matches node's own digest", () => {
    const absolute = write(root, "reports/a/thing.json", "abc");
    expect(sha256OfFile(absolute)).toBe(createHash("sha256").update("abc").digest("hex"));
  });
});

describe("the repository root", () => {
  it("is derived from this file's location, never from the working directory", () => {
    // The regression this guards: rooting the artifact server at `process.cwd()` made EVERY
    // artifact 404 under `npm run dev`, because vite runs with its cwd set to `ui/`. The root
    // must therefore come from the module's own path, and must be the parent of `ui/`.
    expect(resolve(UI_ROOT, "..")).toBe(REPO_ROOT);
    expect(existsSync(`${REPO_ROOT}/reports`)).toBe(true);
    expect(existsSync(`${UI_ROOT}/reports`)).toBe(false);
  });

  it("reaches a real committed artifact from that root", () => {
    expect(existsSync(`${REPO_ROOT}/reports/gate_a/gate_a.json`)).toBe(true);
  });

  it("never leaks the machine path into the generated index", () => {
    const index = buildIndex({ manifest: readManifest(MANIFEST_PATH) });
    expect(JSON.stringify(index)).not.toContain(REPO_ROOT);
  });
});

describe("readManifest", () => {
  it("accepts the committed manifest and covers every artifact-owning panel", () => {
    const manifest = readManifest(MANIFEST_PATH);
    expect(manifest.artifacts.length).toBeGreaterThan(0);
    const panels = new Set(manifest.artifacts.map((entry) => entry.panel));
    // The Programme panel is deliberately absent: it derives gate status from the index
    // itself and therefore owns no artifact.
    for (const panel of ["gate_a", "wp12", "equity", "pb2", "pb5", "gate_b", "gate_c"]) {
      expect([...panels]).toContain(panel);
    }
    expect([...panels]).not.toContain("programme");
  });

  it("declares the artifacts each panel needs to render", () => {
    const manifest = readManifest(MANIFEST_PATH);
    const byId = new Map(manifest.artifacts.map((entry) => [entry.id, entry]));
    for (const id of [
      "gate_a_record",
      "wp12_packet",
      "runner_account_performance",
      "runner_performance",
      "runner_counts_and_distributions",
      "pb2_universe",
      "pb5_baselines",
      "pb5_baseline_freeze",
      "gate_b_record",
      "gate_c_record",
      "c0b_partition_lock",
      "c0b_merne",
    ]) {
      expect(byId.get(id)?.path).toMatch(/^(reports|data\/reports)\//);
    }
  });

  it("rejects a duplicate id", () => {
    const path = join(root, "manifest.json");
    writeFileSync(path, JSON.stringify(manifestOf([artifact("dup", "reports/a.json"), artifact("dup", "reports/b.json")])));
    expect(() => readManifest(path)).toThrow(/duplicate artifact id/);
  });

  it("rejects an absolute or traversing path", () => {
    const path = join(root, "manifest.json");
    writeFileSync(path, JSON.stringify(manifestOf([artifact("bad", "../outside.json")])));
    expect(() => readManifest(path)).toThrow(/repository-relative/);
  });

  it("rejects an artifact missing a required field", () => {
    const path = join(root, "manifest.json");
    writeFileSync(path, JSON.stringify(manifestOf([{ id: "x", path: "reports/a.json", panel: "test", label: "x" }])));
    expect(() => readManifest(path)).toThrow(/lacks "format"/);
  });

  it("rejects a manifest whose artifacts key is not an array", () => {
    const path = join(root, "manifest.json");
    writeFileSync(path, JSON.stringify({ artifacts: {} }));
    expect(() => readManifest(path)).toThrow(/must be an array/);
  });
});
