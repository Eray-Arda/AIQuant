/**
 * Date and timestamp rendering.
 *
 * The programme's records are explicit that a missing date is `null` (or `""` in the PB5
 * `drawdown` block), never a fabricated one. These helpers therefore return the input
 * unchanged whenever it does not look like what they expect — an unrecognized string is shown
 * as-is rather than mangled into a plausible-looking date.
 */

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const ISO_TIMESTAMP = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:\.\d+)?Z?$/;

export function isIsoDate(value: string): boolean {
  return ISO_DATE.test(value);
}

export function formatIsoDate(value: string | null | undefined): string | null {
  if (value === null || value === undefined) return null;
  if (value === "") return null; // the PB5 writer uses "" for an absent date
  return value;
}

/** "2026-10-12T10:50:40.123Z" -> "2026-10-12 10:50:40Z"; anything else is passed through. */
export function formatTimestampUtc(value: string | null | undefined): string | null {
  if (value === null || value === undefined || value === "") return null;
  const match = ISO_TIMESTAMP.exec(value);
  if (match === null) return value;
  return `${match[1]} ${match[2]}Z`;
}

/**
 * A span the writer rendered as "first .. last" or "first..last". Rendered as the two dates
 * it names; a span that does not parse is passed through untouched.
 */
export function formatSpan(value: string | null | undefined): { from: string; to: string } | null {
  if (value === null || value === undefined || value.trim() === "" || value.trim() === "none") return null;
  const parts = value.split("..").map((part) => part.trim());
  if (parts.length !== 2 || parts[0] === undefined || parts[1] === undefined) return null;
  return { from: parts[0], to: parts[1] };
}

/** A session count rendered with its unit, or an honest dash. */
export function formatCount(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value) ? value.toLocaleString("en-US") : "—";
}
