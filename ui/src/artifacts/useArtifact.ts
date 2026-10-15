/**
 * `useArtifact` — fetch one artifact, verify its digest, and hand the panel the parsed body.
 *
 * Lazy by construction: a panel calls this only for what it renders, and only the active
 * panel is mounted, so opening the dashboard never pulls the 24 MiB PB5 report unless the
 * viewer opens that panel.
 *
 * Every result carries a `DigestVerdict` — that is what the panel's badge renders. A body is
 * still handed over when the digest MISMATCHES: the panel then says so loudly. Rendering
 * nothing instead would hide the very thing the viewer needs to see.
 */
import { useEffect, useState } from "react";
import { artifactUrl } from "./config";
import { entryFor, isIndexed, type ArtifactIndexEntry } from "./index";
import type { ArtifactOutcome, ArtifactRequest, ParseMode } from "./protocol";
import { readArtifact } from "./read";
import { judgeDigest, type DigestVerdict } from "./verify";
import { nextRequestId, readViaWorker, type WorkerLike } from "./worker-client";

export interface ArtifactResult {
  id: string;
  entry: ArtifactIndexEntry;
  /** True when the generated index lists this artifact at all. */
  indexed: boolean;
  /** True while the read is in flight. */
  loading: boolean;
  /** True when the server answered 200 for the file. */
  served: boolean;
  /** SHA-256 of the bytes received, verified against the index. */
  digest: DigestVerdict;
  byteLength: number | null;
  /** Parsed JSON object/array, the decoded string for `text` mode, or null. */
  body: unknown;
  /** Populated on a transport or parse failure; null otherwise. */
  error: string | null;
}

const INITIAL = (id: string): ArtifactResult => ({
  id,
  entry: entryFor(id),
  indexed: isIndexed(id),
  loading: true,
  served: false,
  digest: judgeDigest(null, entryFor(id).sha256),
  byteLength: null,
  body: null,
  error: null,
});

/** A module-level singleton: one worker serves every panel. */
let sharedWorker: Worker | null | undefined;

function parseWorker(): Worker | null {
  if (sharedWorker !== undefined) return sharedWorker;
  if (typeof Worker === "undefined") {
    sharedWorker = null;
    return sharedWorker;
  }
  try {
    sharedWorker = new Worker(new URL("../workers/parse.worker.ts", import.meta.url), { type: "module" });
  } catch {
    // No worker available (or the bundler refused the URL): the main thread does the work.
    sharedWorker = null;
  }
  return sharedWorker;
}

export function modeForFormat(format: string): ParseMode {
  if (format === "markdown" || format === "text") return "text";
  if (format === "jsonl.gz" || format === "gzip") return "meta";
  return "json";
}

/**
 * @param id    an id from `artifacts.manifest.json`
 * @param enabled  set false to defer the fetch entirely (default true)
 */
export function useArtifact(id: string, enabled = true): ArtifactResult {
  const [result, setResult] = useState<ArtifactResult>(() => INITIAL(id));

  // Reset synchronously when the id changes so a panel never renders the previous
  // artifact's body under the new artifact's heading.
  const [trackedId, setTrackedId] = useState(id);
  if (trackedId !== id) {
    setTrackedId(id);
    setResult(INITIAL(id));
  }

  useEffect(() => {
    if (!enabled) {
      setResult((previous) => ({ ...previous, loading: false }));
      return;
    }
    let live = true;
    const entry = entryFor(id);
    // `id` correlates the worker's answer with this request. One worker serves every panel,
    // so several reads are in flight at once as soon as a panel mounts more than one
    // artifact — and an uncorrelated answer once landed under the wrong heading.
    const request: ArtifactRequest = {
      id: nextRequestId(),
      url: artifactUrl(entry.path),
      mode: modeForFormat(entry.format),
    };

    const finish = (response: ArtifactOutcome) => {
      if (!live) return;
      const body = response.kind === "ok" ? response.body : null;
      const digest =
        response.kind === "ok" ? judgeDigest(response.digest, entry.sha256) : judgeDigest(null, entry.sha256);
      setResult({
        id,
        entry,
        indexed: isIndexed(id),
        loading: false,
        served: response.kind === "ok",
        digest,
        byteLength: response.kind === "ok" ? response.byteLength : null,
        body: body ?? null,
        error: response.kind === "error" ? response.message : null,
      });
    };

    const worker = parseWorker();
    if (worker !== null) {
      // A worker that dies mid-flight must not strand the panel: fall back in place.
      readViaWorker(worker as unknown as WorkerLike, request)
        .then(finish)
        .catch(() => readArtifact(request.url, request.mode).then(finish));
    } else {
      void readArtifact(request.url, request.mode).then(finish);
    }

    return () => {
      live = false;
    };
  }, [id, enabled]);

  return result;
}
