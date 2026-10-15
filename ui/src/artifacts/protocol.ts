/**
 * The message contract between the main thread and the parsing worker.
 *
 * Shared by both sides, so it imports nothing: it must be valid under the DOM type library
 * (the main thread) and the WebWorker one (the worker) alike.
 *
 * Every message carries a correlation `id`, and it is not optional. One worker serves every
 * panel, so several requests are in flight at once the moment a panel mounts more than one
 * artifact — and a `message` event does not say which request it answers. Without the id, a
 * response can be delivered to the wrong caller: the counts artifact once rendered under the
 * performance artifact's heading, and only the digest badge caught it.
 */

/** How the worker should treat the body once it has hashed it. */
export type ParseMode =
  /** Decode and `JSON.parse`. For the JSON artifacts. */
  | "json"
  /** Decode to a string and stop. For the `.md` companions. */
  | "text"
  /** Do not decode at all — the digest and the byte length are the whole result. */
  | "meta";

export interface ArtifactRequest {
  /** Correlates a response with its request. Unique per in-flight request. */
  id: number;
  url: string;
  mode: ParseMode;
}

export interface ArtifactSuccess {
  id: number;
  kind: "ok";
  status: number;
  /** SHA-256 of the received bytes, lowercase hex. */
  digest: string;
  byteLength: number;
  /** `unknown` for JSON (the caller narrows), `string` for text, `null` for meta. */
  body: unknown;
}

export interface ArtifactAbsent {
  id: number;
  kind: "absent";
  status: number;
}

export interface ArtifactFailure {
  id: number;
  kind: "error";
  status: number | null;
  message: string;
}

export type ArtifactResponse = ArtifactSuccess | ArtifactAbsent | ArtifactFailure;

/**
 * What the read layer produces: the same outcomes BEFORE correlation is attached. The id is
 * added by whoever owns the correlation — the worker, on its way back to the main thread — so
 * the read path itself stays free of any notion of who asked.
 */
export type ArtifactOutcome =
  | Omit<ArtifactSuccess, "id">
  | Omit<ArtifactAbsent, "id">
  | Omit<ArtifactFailure, "id">;
