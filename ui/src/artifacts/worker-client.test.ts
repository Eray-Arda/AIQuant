/**
 * Worker response correlation.
 *
 * This is a regression test for a bug the browser caught: one worker serves every panel, so a
 * panel that mounts several artifacts has several requests in flight at once. When the client
 * resolved on the first message to arrive, answers were delivered to the wrong callers — the
 * counts artifact rendered under the performance artifact's heading. Only the digest badge
 * made it visible.
 *
 * The fake worker below replies OUT OF ORDER on purpose.
 */
import { describe, expect, it } from "vitest";
import type { ArtifactRequest, ArtifactResponse } from "./protocol";
import { nextRequestId, readViaWorker, type WorkerLike } from "./worker-client";

type Listener = (event: MessageEvent<ArtifactResponse>) => void;

/** A worker that lets the test decide when each answer is delivered, in any order. */
class FakeWorker implements WorkerLike {
  private listeners = new Set<Listener>();
  private errorListeners = new Set<() => void>();
  readonly posted: ArtifactRequest[] = [];

  addEventListener(type: "message" | "error", listener: Listener | (() => void)): void {
    if (type === "message") this.listeners.add(listener as Listener);
    else this.errorListeners.add(listener as () => void);
  }

  removeEventListener(type: "message" | "error", listener: Listener | (() => void)): void {
    if (type === "message") this.listeners.delete(listener as Listener);
    else this.errorListeners.delete(listener as () => void);
  }

  postMessage(message: ArtifactRequest): void {
    this.posted.push(message);
  }

  /** Deliver a response, as the real worker's `postMessage` would. */
  deliver(response: ArtifactResponse): void {
    for (const listener of [...this.listeners]) {
      listener({ data: response } as MessageEvent<ArtifactResponse>);
    }
  }

  fail(): void {
    for (const listener of [...this.errorListeners]) listener();
  }

  get listenerCount(): number {
    return this.listeners.size;
  }
}

const ok = (id: number, digest: string): ArtifactResponse => ({
  id,
  kind: "ok",
  status: 200,
  digest,
  byteLength: 10,
  body: { digest },
});

describe("nextRequestId", () => {
  it("hands out a distinct id every time", () => {
    const ids = new Set([nextRequestId(), nextRequestId(), nextRequestId(), nextRequestId()]);
    expect(ids.size).toBe(4);
  });
});

describe("readViaWorker", () => {
  it("tags every request with its own id", async () => {
    const worker = new FakeWorker();
    void readViaWorker(worker, { id: 41, url: "/a.json", mode: "json" });
    expect(worker.posted[0]?.id).toBe(41);
  });

  it("delivers each response to the request that asked for it, even out of order", async () => {
    const worker = new FakeWorker();
    const first = readViaWorker(worker, { id: 1, url: "/first.json", mode: "json" });
    const second = readViaWorker(worker, { id: 2, url: "/second.json", mode: "json" });

    // The second request's answer arrives FIRST — the case that used to cross them over.
    worker.deliver(ok(2, "bbb"));
    worker.deliver(ok(1, "aaa"));

    expect(await first).toMatchObject({ id: 1, digest: "aaa" });
    expect(await second).toMatchObject({ id: 2, digest: "bbb" });
  });

  it("ignores a response for an unknown id and keeps waiting", async () => {
    const worker = new FakeWorker();
    const pending = readViaWorker(worker, { id: 7, url: "/x.json", mode: "json" });

    worker.deliver(ok(999, "not-ours"));
    expect(worker.listenerCount).toBe(1); // still armed

    worker.deliver(ok(7, "ours"));
    await expect(pending).resolves.toMatchObject({ id: 7, digest: "ours" });
  });

  it("unsubscribes once its own answer has arrived", async () => {
    const worker = new FakeWorker();
    const pending = readViaWorker(worker, { id: 1, url: "/a.json", mode: "json" });
    worker.deliver(ok(1, "aaa"));
    await pending;

    // The listener must be gone: a later response has no business reaching a settled request.
    expect(worker.listenerCount).toBe(0);
    worker.deliver(ok(1, "aaa"));
    expect(worker.listenerCount).toBe(0);
  });

  it("rejects when the worker errors, so the caller can fall back", async () => {
    const worker = new FakeWorker();
    const pending = readViaWorker(worker, { id: 5, url: "/x.json", mode: "json" });
    worker.fail();
    await expect(pending).rejects.toThrow(/worker failed/);
    expect(worker.listenerCount).toBe(0);
  });

  it("resolves a request whose answer arrives after an unrelated one from a concurrent read", async () => {
    const worker = new FakeWorker();
    const a = readViaWorker(worker, { id: 10, url: "/a", mode: "json" });
    const b = readViaWorker(worker, { id: 11, url: "/b", mode: "json" });
    const c = readViaWorker(worker, { id: 12, url: "/c", mode: "meta" });
    expect(worker.listenerCount).toBe(3);

    worker.deliver({ id: 12, kind: "absent", status: 404 });
    worker.deliver(ok(10, "aaa"));
    worker.deliver(ok(11, "bbb"));

    expect(await c).toEqual({ id: 12, kind: "absent", status: 404 });
    expect(await a).toMatchObject({ digest: "aaa" });
    expect(await b).toMatchObject({ digest: "bbb" });
    expect(worker.listenerCount).toBe(0);
  });
});

// Keep `vi` imported for symmetry with the other test files' style.
void vi;
