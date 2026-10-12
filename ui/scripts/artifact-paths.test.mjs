// @vitest-environment node
/**
 * The artifact path rules are the app's security boundary: everything the browser can reach
 * over HTTP passes through them. These tests are exhaustive on purpose — a traversal that
 * slips through here is arbitrary file read.
 */
import { describe, expect, it } from "vitest";
import { realpathSync } from "node:fs";
import { isContainedIn, resolveArtifactPath, ARTIFACT_ROOTS } from "./artifact-paths.mjs";
import { REPO_ROOT } from "./artifact-index.mjs";

const ROOT = "/repo";

describe("resolveArtifactPath", () => {
  it("resolves a path under an allowed root", () => {
    const resolved = resolveArtifactPath(ROOT, "/reports/gate_a/gate_a.json");
    expect(resolved).not.toBeNull();
    expect(resolved.absolutePath).toBe("/repo/reports/gate_a/gate_a.json");
    expect(resolved.extension).toBe(".json");
  });

  it("resolves the gitignored data/reports root", () => {
    const resolved = resolveArtifactPath(ROOT, "/data/reports/pb5/baselines_detail.jsonl.gz");
    expect(resolved).not.toBeNull();
    expect(resolved.extension).toBe(".gz");
  });

  it.each([
    ["/etc/passwd", "outside the allowed roots"],
    ["/src/aiquant/gates/gate_a.py", "source tree is not an artifact root"],
    ["/reports/../../etc/passwd", "traversal"],
    ["/reports/./gate_a/gate_a.json", "dot segment"],
    ["/reports//gate_a.json", "empty segment"],
    ["/data/reports.json", "not a declared root prefix but a sibling file"],
    ["/reports/%2e%2e/%2e%2e/etc/passwd", "percent-encoded traversal"],
    ["/reports/..%2f..%2fetc%2fpasswd", "encoded separators"],
    ["/reports/gate_a/gate_a.json\0.png", "NUL byte"],
    ["/reports/gate_a\\..\\secret.json", "backslash"],
    ["", "empty request"],
    ["/reports/gate_a/gate_a.exe", "extension outside the allow-list"],
    ["/reports/gate_a/gate_a", "no extension"],
  ])("refuses %s (%s)", (requestPath) => {
    expect(resolveArtifactPath(ROOT, requestPath)).toBeNull();
  });

  it("serves only the two declared roots", () => {
    expect(ARTIFACT_ROOTS).toEqual(["reports", "data/reports"]);
  });

  it("refuses a root-prefix lookalike directory", () => {
    // `reports_private/` starts with the string "reports" but is not under `reports/`.
    expect(resolveArtifactPath(ROOT, "/reports_private/secret.json")).toBeNull();
  });
});

describe("isContainedIn", () => {
  const identity = (path) => path;

  it("accepts a file under the repository", () => {
    expect(isContainedIn(ROOT, "/repo/reports/gate_a/gate_a.json", identity)).toBe(true);
  });

  it("refuses a symlink that resolves outside the repository", () => {
    const realpath = (path) => (path === "/repo/reports/leak.json" ? "/etc/passwd" : path);
    expect(isContainedIn(ROOT, "/repo/reports/leak.json", realpath)).toBe(false);
  });

  it("refuses a symlink that resolves into a non-artifact root", () => {
    const realpath = (path) => (path === "/repo/reports/leak.json" ? "/repo/src/secret.py" : path);
    expect(isContainedIn(ROOT, "/repo/reports/leak.json", realpath)).toBe(false);
  });

  it("refuses the repository root itself", () => {
    expect(isContainedIn(ROOT, ROOT, identity)).toBe(false);
  });

  it("refuses when realpath throws (a missing or unreadable path)", () => {
    const realpath = () => {
      throw new Error("ENOENT");
    };
    expect(isContainedIn(ROOT, "/repo/reports/nope.json", realpath)).toBe(false);
  });

  it("agrees with node's realpath on a real committed artifact", () => {
    // Sanity: the injected-realpath contract matches the real filesystem, on both sides.
    const artifact = `${REPO_ROOT}/reports/gate_c/record_schema.json`;
    expect(isContainedIn(REPO_ROOT, artifact, realpathSync)).toBe(true);
    expect(isContainedIn(REPO_ROOT, `${REPO_ROOT}/package.json`, realpathSync)).toBe(false);
  });
});
