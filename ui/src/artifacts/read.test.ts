/**
 * The read path, with only `fetch` replaced.
 *
 * The hashing and decoding are real, so this test would catch a truncated body, a wrong
 * status mapping, or a digest taken over the wrong bytes — the failure modes that would
 * quietly turn "verified" into a lie.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { readArtifact } from "./read";
import { sha256Hex } from "./verify";

function jsonResponse(body: string, status = 200): Response {
  return new Response(body, { status, statusText: status === 200 ? "OK" : "Error" });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("readArtifact", () => {
  it("hashes the bytes it received and parses them", async () => {
    const payload = '{"a":1}';
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(payload)));

    const result = await readArtifact("/artifacts/reports/x.json", "json");

    expect(result.kind).toBe("ok");
    if (result.kind !== "ok") return;
    expect(result.body).toEqual({ a: 1 });
    expect(result.byteLength).toBe(payload.length);
    expect(result.digest).toBe(await sha256Hex(new TextEncoder().encode(payload).buffer as ArrayBuffer));
  });

  it("maps 404 to absent rather than an error", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse("not found", 404)));
    const result = await readArtifact("/artifacts/reports/missing.json", "json");
    expect(result.kind).toBe("absent");
  });

  it("reports a non-404 HTTP failure as an error with its status", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse("boom", 500)));
    const result = await readArtifact("/artifacts/reports/x.json", "json");
    expect(result.kind).toBe("error");
    if (result.kind !== "error") return;
    expect(result.status).toBe(500);
  });

  it("reports a transport failure rather than throwing", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("network down");
      }),
    );
    const result = await readArtifact("/artifacts/reports/x.json", "json");
    expect(result.kind).toBe("error");
    if (result.kind !== "error") return;
    expect(result.status).toBeNull();
    expect(result.message).toContain("network down");
  });

  it("reports a malformed JSON body as an error, not as an empty object", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse("{not json")));
    const result = await readArtifact("/artifacts/reports/x.json", "json");
    expect(result.kind).toBe("error");
    if (result.kind !== "error") return;
    expect(result.message).toContain("parse failed");
  });

  it("returns text undecoded for the text mode", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse("# heading\n")));
    const result = await readArtifact("/artifacts/reports/x.md", "text");
    expect(result.kind).toBe("ok");
    if (result.kind !== "ok") return;
    expect(result.body).toBe("# heading\n");
  });

  it("skips the body entirely in meta mode but still hashes it", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse("gzip-bytes-here")));
    const result = await readArtifact("/artifacts/data/reports/pb5/detail.jsonl.gz", "meta");
    expect(result.kind).toBe("ok");
    if (result.kind !== "ok") return;
    expect(result.body).toBeNull();
    expect(result.digest).toBe(await sha256Hex(new TextEncoder().encode("gzip-bytes-here").buffer as ArrayBuffer));
  });

  it("asks for no caching and no credentials", async () => {
    const fetchMock = vi.fn(async () => jsonResponse("{}"));
    vi.stubGlobal("fetch", fetchMock);
    await readArtifact("/artifacts/reports/x.json", "json");
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(init.method).toBe("GET");
    expect(init.cache).toBe("no-store");
    expect(init.credentials).toBe("omit");
    expect(init.redirect).toBe("error");
  });
});
