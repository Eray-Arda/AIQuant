/**
 * Test setup.
 *
 * jsdom does not implement SubtleCrypto, but the digest verifier depends on it. Node ships a
 * real WebCrypto, so the tests exercise the same `crypto.subtle.digest` the browser will —
 * no digest is stubbed, which means these tests would catch a genuine hashing mistake.
 */
import "@testing-library/jest-dom/vitest";
import { webcrypto } from "node:crypto";

if (globalThis.crypto?.subtle === undefined) {
  Object.defineProperty(globalThis, "crypto", {
    value: webcrypto,
    configurable: true,
  });
}

// jsdom has no ResizeObserver; the chart tolerates its absence, and so do the tests.
if (globalThis.ResizeObserver === undefined) {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
}
