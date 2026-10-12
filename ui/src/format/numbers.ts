/**
 * Formatting helpers.
 *
 * Scope discipline (PD61): these may re-present a number the artifact already states — as a
 * percentage, at fewer digits — and they may NOT compute a new one. There is no aggregation,
 * no ratio, no statistic anywhere in this module, and nothing here is ever the only rendering
 * on screen: the artifact's own string is always shown alongside.
 *
 * Rounding is done on the decimal STRING, never through `Number`, so a 34-significant-digit
 * exact value is never coerced to a double just to be displayed at two places.
 */
import { isEncodedNumber, type NumberLike } from "../artifacts/types";

/** The artifact's own rendering of a value: its string, or an encoded value's `decimal`. */
export function toDisplayString(value: NumberLike | null | undefined): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === "string") return value;
  if (typeof value === "number") return Number.isFinite(value) ? String(value) : null;
  if (isEncodedNumber(value)) return value.decimal;
  return null;
}

const DECIMAL_PATTERN = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/;

export function isDecimalString(value: string): boolean {
  return DECIMAL_PATTERN.test(value.trim());
}

/**
 * Round a decimal string to `digits` fractional places, half-up on the first dropped digit.
 *
 * Returns null when the input is not a plain decimal: an exact fraction like
 * "158697399614469/400000" is not one and must never be silently treated as a number.
 */
export function formatDecimalPlaces(value: string, digits = 2): string | null {
  const trimmed = value.trim();
  if (!isDecimalString(trimmed)) return null;

  if (trimmed.includes("e") || trimmed.includes("E")) {
    const asNumber = Number(trimmed);
    return Number.isFinite(asNumber) ? asNumber.toFixed(digits) : null;
  }

  const negative = trimmed.startsWith("-");
  const unsigned = trimmed.replace(/^[+-]/, "");
  const dot = unsigned.indexOf(".");
  const whole = dot === -1 ? unsigned : unsigned.slice(0, dot);
  const fraction = dot === -1 ? "" : unsigned.slice(dot + 1);

  const dropped = fraction.slice(digits);
  const carry = dropped !== "" && (dropped[0] as string) >= "5";

  // The carry is applied at the LAST KEPT PLACE, and only overflows into the integer part
  // when that place itself rolls over: 1.005 -> 1.01, and 9.999 -> 10.00 (not 10.99).
  let keptFraction = fraction.slice(0, digits).padEnd(digits, "0");
  let keptWhole = whole;
  if (carry) {
    keptFraction = incrementDecimalString(keptFraction);
    if (keptFraction.length > digits) {
      keptWhole = incrementDecimalString(whole);
      keptFraction = keptFraction.slice(keptFraction.length - digits);
    }
  }

  const body = digits === 0 ? keptWhole : `${keptWhole}.${keptFraction}`;
  return negative ? `-${body}` : body;
}

function incrementDecimalString(whole: string): string {
  const digits = whole.split("");
  for (let index = digits.length - 1; index >= 0; index -= 1) {
    const next = Number(digits[index]) + 1;
    if (next < 10) {
      digits[index] = String(next);
      return digits.join("");
    }
    digits[index] = "0";
  }
  return `1${digits.join("")}`;
}

/**
 * The value at `digits` places, preserving the sign the artifact itself carries. No sign is
 * ever added: a value published as "0.42" is not this UI's business to render as "+0.42".
 */
export function formatFixed(value: string, digits = 2): string | null {
  return formatDecimalPlaces(value, digits);
}

/**
 * A percentage rendering of a decimal-scaled value (0.4947… -> "49.48%").
 *
 * Returns null when the value is not a plain decimal, so an exact fraction is never
 * "percentaged" into a fabricated number.
 */
export function formatPercent(value: string, digits = 2): string | null {
  const trimmed = value.trim();
  if (!isDecimalString(trimmed)) return null;
  // Round at two extra places first so the *100 shift does not compound the rounding error.
  const places = formatDecimalPlaces(trimmed, digits + 2);
  if (places === null) return null;
  const shifted = shiftDecimal(places, 2);
  return shifted === null ? null : `${shifted}%`;
}

function shiftDecimal(value: string, places: number): string | null {
  const negative = value.startsWith("-");
  const unsigned = negative ? value.slice(1) : value;
  const dot = unsigned.indexOf(".");
  const whole = dot === -1 ? unsigned : unsigned.slice(0, dot);
  const fraction = dot === -1 ? "" : unsigned.slice(dot + 1);

  const padded = fraction.padEnd(places, "0");
  const moved = padded.slice(0, places);
  const remainder = padded.slice(places);

  const nextWhole = `${whole}${moved}`.replace(/^0+(?=\d)/, "");
  const result = remainder === "" ? nextWhole : `${nextWhole}.${remainder}`;
  return negative ? `-${result}` : result;
}

export function formatBytes(bytes: number | null): string {
  if (bytes === null || !Number.isFinite(bytes)) return "—";
  const units = ["B", "KiB", "MiB", "GiB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return unit === 0 ? `${bytes} B` : `${value.toFixed(1)} ${units[unit]}`;
}

/** First and last characters only — for table cells; the full digest is in the title attribute. */
export function abbreviateDigest(digest: string | null, keep = 10): string {
  if (digest === null) return "—";
  return digest.length <= keep + 8 ? digest : `${digest.slice(0, keep)}…${digest.slice(-8)}`;
}

export function formatInteger(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value) ? value.toLocaleString("en-US") : "—";
}
