/**
 * The value shapes the backend's artifacts actually publish.
 *
 * Two rules drive everything here, both from PD61 ("it invents no number and recalculates no
 * statistic"):
 *
 *  1. An exact rational is serialized as a *string* or as an *encoded object*, never as a
 *     JavaScript float. Parsing one into `number` would silently round it, so numbers are
 *     carried through as the strings the writer produced.
 *  2. A value that is only approximate says so, in its own field (`decimal_is_exact: false`).
 *     The UI must surface that flag rather than present the approximation as the value.
 */

export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonValue[] | { [key: string]: JsonValue };
export type JsonObject = { [key: string]: JsonValue };

/**
 * A rational published in a parseable-but-possibly-approximate form.
 *
 * The field set is deliberately open: different writers publish different subsets (the WP12
 * packet adds `decimal_significant_digits` and `exact_square`; the PB5/runner writers use
 * `fraction` below the 200-character threshold and `fraction_chars` + `fraction_sha256`
 * above it). A renderer must key off *which fields are present*, never off a fixed shape.
 */
export interface EncodedNumber {
  /** A decimal rendering. EXACT only when `decimal_is_exact` is true. */
  decimal: string;
  /** When false, `decimal` is a rounded reading and is NOT the value. */
  decimal_is_exact: boolean;
  /** Present when the exact fraction text is short enough to publish inline. */
  fraction?: string;
  /** Character count of the exact fraction text that `fraction_sha256` stands in for. */
  fraction_chars?: number;
  /** Digest of the exact value; the only identity available when `fraction` is absent. */
  fraction_sha256?: string;
  decimal_significant_digits?: number;
  exact_square?: string;
}

/**
 * Anything a panel might read as a number. A plain string is the common case (the PB5 and
 * Gate A writers publish exact fractions as bare strings); an encoded object is used where
 * the writer needed to carry exactness or a digest alongside.
 */
export type NumberLike = string | number | EncodedNumber;

export function isEncodedNumber(value: unknown): value is EncodedNumber {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    typeof (value as { decimal?: unknown }).decimal === "string" &&
    typeof (value as { decimal_is_exact?: unknown }).decimal_is_exact === "boolean"
  );
}

export function isNumberLike(value: unknown): value is NumberLike {
  return typeof value === "string" || typeof value === "number" || isEncodedNumber(value);
}

/**
 * The PB5 `exact_text` form for a value whose exact text is too long to publish: an object
 * carrying ONLY `fraction_sha256`. There is no numeric value here at all, and rendering one
 * would be invention.
 */
export function isDigestOnly(value: unknown): value is { fraction_sha256: string } {
  const object = asObjectLike(value);
  return (
    object !== null &&
    typeof object.fraction_sha256 === "string" &&
    object.decimal === undefined &&
    object.fraction === undefined
  );
}

function asObjectLike(value: unknown): Record<string, unknown> | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
  return value as Record<string, unknown>;
}

/**
 * A bare exact fraction written as "n/d" (or an integer "n"). The writer publishes exact
 * values this way when the text is short enough — it is exact, not an approximation, and must
 * not be confused with a decimal.
 */
export function isFractionText(value: string): boolean {
  return /^-?\d+\/\d+$/.test(value.trim());
}

/** Safe structural accessors. Artifacts change shape across versions; a panel must degrade. */
export function asObject(value: unknown): JsonObject | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
  return value as JsonObject;
}

export function asArray(value: unknown): JsonValue[] | null {
  return Array.isArray(value) ? value : null;
}

export function asString(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

export function asBoolean(value: unknown): boolean | null {
  return typeof value === "boolean" ? value : null;
}

export function asNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * Any scalar as display text. Records mix types on purpose — `schema_version` is the number
 * 1, `phase` is the string "0A" — and a panel that only accepted strings would render the
 * number as a dash, quietly losing a field the record did state.
 */
export function scalarText(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (typeof value === "number") return Number.isFinite(value) ? String(value) : null;
  if (typeof value === "boolean") return String(value);
  return null;
}

/** Read a dotted path, returning `undefined` for any missing link. */
export function get(root: unknown, path: string): unknown {
  let cursor: unknown = root;
  for (const segment of path.split(".")) {
    const object = asObject(cursor);
    if (object === null) return undefined;
    cursor = object[segment];
  }
  return cursor;
}

/** The entries of an object-as-map, sorted by key for stable rendering. */
export function entriesOf(value: unknown): Array<[string, JsonValue]> {
  const object = asObject(value);
  if (object === null) return [];
  return Object.entries(object).sort(([a], [b]) => a.localeCompare(b));
}

/** The entries of an object-as-map in the writer's declared order. */
export function entriesInOrder(value: unknown, order: readonly string[]): Array<[string, JsonValue]> {
  const object = asObject(value);
  if (object === null) return [];
  const ranked = Object.entries(object) as Array<[string, JsonValue]>;
  const rank = (key: string) => {
    const index = order.indexOf(key);
    return index === -1 ? order.length : index;
  };
  return ranked.sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b));
}
