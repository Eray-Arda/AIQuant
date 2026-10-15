/**
 * Turning a published value into a mark position.
 *
 * This is the ONE place in the UI that evaluates an exact rational as a floating-point
 * number, and it is used for exactly one purpose: deciding where a point sits on a chart.
 * The number it returns is NEVER displayed. Every chart carries the artifact's own text in
 * its tooltip and a table of the same values beside it, so a viewer always sees the published
 * value rather than this double.
 *
 * A value this function cannot evaluate returns null, and the point is skipped — a chart is
 * never completed by guessing.
 */
import { isEncodedNumber, isFractionText } from "../artifacts/types";

export function numericValueOf(value: unknown): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value !== "string") {
    if (isEncodedNumber(value)) return numericValueOf(value.decimal);
    return null;
  }

  const trimmed = value.trim();
  if (trimmed === "") return null;

  if (isFractionText(trimmed)) {
    const [numeratorText, denominatorText] = trimmed.split("/");
    if (numeratorText === undefined || denominatorText === undefined) return null;
    const numerator = Number(numeratorText);
    const denominator = Number(denominatorText);
    if (!Number.isFinite(numerator) || !Number.isFinite(denominator) || denominator === 0) return null;
    return numerator / denominator;
  }

  const asNumber = Number(trimmed);
  return Number.isFinite(asNumber) ? asNumber : null;
}
