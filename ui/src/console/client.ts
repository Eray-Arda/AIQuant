/**
 * The read path for the console's own endpoints.
 *
 * The same discipline as `src/artifacts/read.ts`, for the same reasons: a `GET`, `no-store` so a
 * live panel never renders a cached answer as current, `credentials: "omit"`, and `redirect:
 * "error"`. This is the only place the console panels call `fetch`, so "the console issues GETs and
 * nothing else" is one function's worth of code.
 *
 * The three outcomes are kept distinct, because the panels must render them differently:
 *
 *  - `ok` — the service answered with a document;
 *  - `absent` — the service answered `404`, which for the console means the endpoint itself is
 *    missing (the DATA being absent is not a 404: it is a `200` whose payload says so, and the
 *    panel renders that payload's own reason);
 *  - `error` — anything else, with the status and a message.
 */
export type ConsoleOutcome<T> =
  | { kind: "ok"; status: number; body: T; bytes: number }
  | { kind: "absent"; status: number }
  | { kind: "error"; status: number | null; message: string };

export async function readConsoleJson<T>(
  url: string,
  fetchImpl: typeof fetch = globalThis.fetch,
): Promise<ConsoleOutcome<T>> {
  let response: Response;
  try {
    response = await fetchImpl(url, {
      method: "GET",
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

  let text: string;
  try {
    text = await response.text();
  } catch (error) {
    return { kind: "error", status: response.status, message: messageOf(error) };
  }

  try {
    return { kind: "ok", status: response.status, body: JSON.parse(text) as T, bytes: text.length };
  } catch (error) {
    // The bytes arrived; only the decode failed. Say which, rather than rendering an empty object.
    return { kind: "error", status: response.status, message: `the response was not JSON: ${messageOf(error)}` };
  }
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
