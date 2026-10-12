/**
 * The digest verifier.
 *
 * These tests hash for real — no digest is stubbed — so a mistake in the hex encoding or in
 * the comparison direction would show up here rather than as a wrong badge in the browser.
 */
import { describe, expect, it } from "vitest";
import { judgeDigest, sha256Hex, toHex } from "./verify";

const encode = (text: string): ArrayBuffer => new TextEncoder().encode(text).buffer as ArrayBuffer;

describe("sha256Hex", () => {
  it("matches the published SHA-256 of the empty input", async () => {
    expect(await sha256Hex(encode(""))).toBe("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
  });

  it("matches the published SHA-256 of 'abc'", async () => {
    expect(await sha256Hex(encode("abc"))).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  });

  it("hashes bytes, not characters", async () => {
    // The same text in different encodings must not collide.
    const utf8 = await sha256Hex(encode("é"));
    const latin1 = new Uint8Array([0xe9]).buffer as ArrayBuffer;
    expect(utf8).not.toBe(await sha256Hex(latin1));
  });

  it("produces 64 lowercase hex characters", async () => {
    const digest = await sha256Hex(encode("anything"));
    expect(digest).toMatch(/^[0-9a-f]{64}$/);
  });
});

describe("toHex", () => {
  it("pads a low byte to two characters", () => {
    expect(toHex(new Uint8Array([0, 1, 15, 16, 255]))).toBe("00010f10ff");
  });
});

describe("judgeDigest", () => {
  it("verifies a matching digest", () => {
    expect(judgeDigest("abc", "abc").status).toBe("verified");
  });

  it("verifies regardless of hex case, because a digest has no meaningful case", () => {
    expect(judgeDigest("ABC", "abc").status).toBe("verified");
  });

  it("reports a mismatch when the bytes moved", () => {
    const verdict = judgeDigest("aaa", "bbb");
    expect(verdict.status).toBe("mismatch");
    expect(verdict.actual).toBe("aaa");
    expect(verdict.expected).toBe("bbb");
  });

  it("reports unavailable when nothing was served", () => {
    expect(judgeDigest(null, "bbb").status).toBe("unavailable");
  });

  it("reports unindexed — never verified — when no digest was recorded", () => {
    // The important one: bytes with no expectation must not be presented as checked.
    const verdict = judgeDigest("aaa", null);
    expect(verdict.status).toBe("unindexed");
    expect(verdict.actual).toBe("aaa");
    expect(verdict.expected).toBeNull();
  });

  it("reports unavailable, not verified, when neither side exists", () => {
    expect(judgeDigest(null, null).status).toBe("unavailable");
  });
});
