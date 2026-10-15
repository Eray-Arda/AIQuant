/**
 * `useConsole` — ask the console service for one endpoint, optionally on a timer.
 *
 * The live panels (Activity, Trials) poll: the service's liveness verdict needs a second
 * observation, and a view of "what is running now" that never refreshes would be a snapshot
 * pretending to be live. Polling is opt-in per panel via `pollMs`, and the hook always reports the
 * fetch's `as_of_utc`, so the panel can show WHEN the view was taken.
 *
 * A poll failure does not blank the panel: the last good document stays on screen and the error is
 * reported beside it. Replacing live data with an empty state on a transient failure would be a
 * worse lie than showing slightly stale data with its timestamp and an error note.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { consoleUrl } from "./config";
import { readConsoleJson } from "./client";

export interface ConsoleResult<T> {
  /** True only on the FIRST load; a background refresh does not blank the view. */
  loading: boolean;
  data: T | null;
  /** Set when the most recent read failed. The previous data, if any, is still in `data`. */
  error: string | null;
  /** True when the service answered 404 for the endpoint itself. */
  endpointMissing: boolean;
  /** Epoch milliseconds of the last successful read, or null. */
  loadedAtMs: number | null;
  refresh: () => void;
}

export interface ConsoleOptions {
  /** Re-read this often. Zero or omitted means read once. */
  pollMs?: number;
  enabled?: boolean;
}

export function useConsole<T>(endpoint: string, { pollMs = 0, enabled = true }: ConsoleOptions = {}): ConsoleResult<T> {
  const [state, setState] = useState<{
    loading: boolean;
    data: T | null;
    error: string | null;
    endpointMissing: boolean;
    loadedAtMs: number | null;
  }>({ loading: true, data: null, error: null, endpointMissing: false, loadedAtMs: null });

  const [nonce, setNonce] = useState(0);
  const refresh = useCallback(() => setNonce((value) => value + 1), []);
  const url = consoleUrl(endpoint);

  // Keep the latest data in a ref so the polling effect does not need it as a dependency (which
  // would restart the interval on every successful fetch).
  const latest = useRef(state);
  latest.current = state;

  useEffect(() => {
    if (!enabled) {
      setState((previous) => ({ ...previous, loading: false }));
      return;
    }
    let live = true;

    const read = async () => {
      const outcome = await readConsoleJson<T>(url);
      if (!live) return;
      if (outcome.kind === "ok") {
        setState({ loading: false, data: outcome.body, error: null, endpointMissing: false, loadedAtMs: Date.now() });
        return;
      }
      if (outcome.kind === "absent") {
        setState((previous) => ({
          ...previous,
          loading: false,
          error: "the console service does not answer this endpoint",
          endpointMissing: true,
        }));
        return;
      }
      setState((previous) => ({ ...previous, loading: false, error: outcome.message }));
    };

    void read();
    if (pollMs > 0) {
      const timer = setInterval(() => void read(), pollMs);
      return () => {
        live = false;
        clearInterval(timer);
      };
    }
    return () => {
      live = false;
    };
  }, [url, pollMs, enabled, nonce]);

  return { ...state, refresh };
}
