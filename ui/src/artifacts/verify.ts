/**
 * Digest verification in the browser (PD61: every panel cites the artifact + digest it
 * renders).
 *
 * The check is deliberately end-to-end: we hash the BYTES THE BROWSER RECEIVED, not a value
 * read out of the JSON. Hashing a parsed object would be meaningless — the artifact cannot
 * vouch for itself, and a file could be truncated into something that still parses.
 */

export type DigestStatus = "verified" | "mismatch" | "unavailable" | "unindexed";

export interface DigestVerdict {
  status: DigestStatus;
  /** The digest of the bytes actually received, when they could be hashed. */
  actual: string | null;
  /** The digest the generated index recorded, when there is one. */
  expected: string | null;
}

const HEX = "0123456789abcdef";

export function toHex(bytes: Uint8Array): string {
  let out = "";
  for (const byte of bytes) {
    out += HEX[(byte >> 4) & 0x0f] as string;
    out += HEX[byte & 0x0f] as string;
  }
  return out;
}

/** SHA-256 of raw bytes, lowercase hex. Web Crypto, so this runs off the main thread. */
export async function sha256Hex(bytes: ArrayBuffer): Promise<string> {
  const digest = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  return toHex(new Uint8Array(digest));
}

/**
 * Compare a received body against the indexed digest.
 *
 * `expected === null` means the artifact is not in the index at all — we can report what we
 * hashed, but we cannot call it verified, and saying "verified" there would be a lie.
 */
export function judgeDigest(actual: string | null, expected: string | null): DigestVerdict {
  if (actual === null) {
    return { status: "unavailable", actual: null, expected };
  }
  if (expected === null) {
    return { status: "unindexed", actual, expected: null };
  }
  return {
    status: actual.toLowerCase() === expected.toLowerCase() ? "verified" : "mismatch",
    actual,
    expected,
  };
}
