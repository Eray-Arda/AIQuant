/**
 * Artifact fetch + digest + parse, off the main thread.
 *
 * The PB5 frozen-baselines report is expected to run 13-24 MiB and the PB2 universe audit is
 * 6.9 MiB. Fetching is already async, but `crypto.subtle.digest` and especially `JSON.parse`
 * on a document that size are heavy enough to drop frames on the main thread — and the digest
 * must complete before a panel can honestly claim "verified". So the read path lives here.
 *
 * One worker serves EVERY panel, so several requests are in flight at once. Each response
 * carries its request's `id` back, which is what lets the caller match them up; without it
 * two concurrent reads can be delivered to each other's callers.
 *
 * GET only. There is no other network traffic anywhere in this app.
 */
import { readArtifact } from "../artifacts/read";
import type { ArtifactRequest, ArtifactResponse } from "../artifacts/protocol";

const worker = self as unknown as {
  addEventListener(type: "message", listener: (event: MessageEvent<ArtifactRequest>) => void): void;
  postMessage(message: ArtifactResponse): void;
};

worker.addEventListener("message", (event) => {
  const request = event.data;
  void readArtifact(request.url, request.mode).then((response) => {
    worker.postMessage({ ...response, id: request.id });
  });
});
