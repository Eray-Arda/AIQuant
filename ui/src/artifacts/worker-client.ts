/**
 * Talks to the parsing worker.
 *
 * Kept separate from the hook so the correlation logic — the part that actually broke — is
 * unit-testable against a fake worker, with no browser and no bundler.
 */
import type { ArtifactRequest, ArtifactResponse } from "./protocol";

/** The slice of `Worker` this client needs, so a test can stand in for it. */
export interface WorkerLike {
  addEventListener(type: "message", listener: (event: MessageEvent<ArtifactResponse>) => void): void;
  addEventListener(type: "error", listener: () => void): void;
  removeEventListener(type: "message", listener: (event: MessageEvent<ArtifactResponse>) => void): void;
  removeEventListener(type: "error", listener: () => void): void;
  postMessage(message: ArtifactRequest): void;
}

let counter = 0;

/** Monotonic request ids, unique for the life of the page. */
export function nextRequestId(): number {
  counter += 1;
  return counter;
}

/**
 * Post a request and resolve with the response whose id matches it.
 *
 * A response carrying any OTHER id is ignored and the listener stays armed — that is the
 * whole point of this function. Resolving on the first message to arrive is what once
 * delivered the counts artifact under the performance artifact's heading.
 *
 * Rejects if the worker itself errors, so the caller can fall back to the main thread rather
 * than hanging.
 */
export function readViaWorker(worker: WorkerLike, request: ArtifactRequest): Promise<ArtifactResponse> {
  return new Promise((resolve, reject) => {
    const onMessage = (event: MessageEvent<ArtifactResponse>) => {
      if (event.data === undefined || event.data === null || event.data.id !== request.id) {
        return; // another request's answer — not ours to consume
      }
      cleanup();
      resolve(event.data);
    };
    const onError = () => {
      cleanup();
      reject(new Error("the artifact worker failed"));
    };
    const cleanup = () => {
      worker.removeEventListener("message", onMessage);
      worker.removeEventListener("error", onError);
    };

    worker.addEventListener("message", onMessage);
    worker.addEventListener("error", onError);
    worker.postMessage(request);
  });
}
