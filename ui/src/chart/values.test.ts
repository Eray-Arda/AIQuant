/**
 * Chart positioning values.
 *
 * This is the only place the UI turns an exact rational into a float. It is used for mark
 * placement alone, and every case here that returns null matters: a null means the point is
 * skipped rather than drawn at a guessed position.
 */
import { describe, expect, it } from "vitest";
import { numericValueOf } from "./values";

describe("numericValueOf", () => {
  it("evaluates a decimal string", () => {
    expect(numericValueOf("0.494764912121859")).toBeCloseTo(0.494764912121859, 12);
  });

  it("evaluates exact fraction text", () => {
    // The PB2 writer publishes excluded notional as an exact fraction.
    expect(numericValueOf("158697399614469/400000")).toBeCloseTo(396743499.0361725, 5);
    expect(numericValueOf("1/2")).toBe(0.5);
    expect(numericValueOf("-3/4")).toBe(-0.75);
  });

  it("reads an encoded value's decimal", () => {
    expect(numericValueOf({ decimal: "1000000", decimal_is_exact: true, fraction: "1000000" })).toBe(1000000);
  });

  it("handles a number primitive", () => {
    expect(numericValueOf(42)).toBe(42);
  });

  it("refuses a divide-by-zero rather than returning Infinity", () => {
    expect(numericValueOf("1/0")).toBeNull();
  });

  it.each([
    [null, "null"],
    [undefined, "undefined"],
    ["", "empty string"],
    ["not a number", "prose"],
    [{}, "an object with no decimal"],
    [{ fraction_sha256: "a".repeat(64) }, "a digest-only value"],
    [Number.NaN, "NaN"],
    [Number.POSITIVE_INFINITY, "Infinity"],
    ["1/2/3", "a malformed fraction"],
  ])("returns null for %s (%s)", (value, _description) => {
    expect(numericValueOf(value)).toBeNull();
  });
});
