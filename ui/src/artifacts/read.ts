/**
 * The read path: GET an artifact, hash the bytes that arrive, then (optionally) decode.
 *
 * Deliberately free of DOM-only APIs so the identical function runs on the main thread and
 * inside the parsing worker — one implementation, two hosts, no drift between them.
 *
 * Read-only by construction: this issues GET requests and nothing else.
 */
import { sha256Hex } from "./verify";
import type { ArtifactOutcome, ParseMode } from "./protocol";

export async function readArtifact(
  url: string,
  mode: ParseMode,
  fetchImpl: typeof fetch = globalThis.fetch,
): Promise<ArtifactOutcome> {
  let response: Response;
  try {
    response = await fetchImpl(url, {
      method: "GET",
      // The digest must describe the bytes on disk now, never a cached copy of them.
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
    });
  } catch (error) {
    return { kind: "error", status: null, message: messageOf(error) };
  }

  if (response.status === 404) {
    return { kind: "absent", status: 404 };
  }
  if (!response.ok) {
    return { kind: "error", status: response.status, message: `HTTP ${response.status} ${response.statusText}` };
  }

  let buffer: ArrayBuffer;
  try {
    buffer = await response.arrayBuffer();
  } catch (error) {
    return { kind: "error", status: response.status, message: messageOf(error) };
  }

  let digest: string;
  try {
    digest = await sha256Hex(buffer);
  } catch (error) {
    return { kind: "error", status: response.status, message: `digest failed: ${messageOf(error)}` };
  }

  let body: unknown = null;
  if (mode !== "meta") {
    try {
      const text = new TextDecoder("utf-8", { fatal: false }).decode(buffer);
      body = mode === "json" ? JSON.parse(text) : text;
    } catch (error) {
      // The bytes arrived and were hashed; only the decode failed. `status` and `digest`
      // are still reported so the caller can tell "malformed" apart from "not there".
      return { kind: "error", status: response.status, message: `parse failed: ${messageOf(error)}` };
    }
  }

  return { kind: "ok", status: response.status, digest, byteLength: buffer.byteLength, body };
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
