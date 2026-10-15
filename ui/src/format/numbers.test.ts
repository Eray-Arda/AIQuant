/**
 * The formatters.
 *
 * These may re-present a number the artifact already states and must never fabricate one.
 * The exact-fraction cases below are the important ones: a value like "158697399614469/400000"
 * is an EXACT rational, and any formatter that quietly turned it into a decimal would be
 * inventing a number the artifact never published.
 */
import { describe, expect, it } from "vitest";
import {
  abbreviateDigest,
  formatBytes,
  formatDecimalPlaces,
  formatFixed,
  formatInteger,
  formatPercent,
  isDecimalString,
  toDisplayString,
} from "./numbers";

describe("toDisplayString", () => {
  it("passes a string through untouched", () => {
    expect(toDisplayString("158697399614469/400000")).toBe("158697399614469/400000");
  });

  it("reads an encoded value's decimal", () => {
    expect(toDisplayString({ decimal: "0.494764912121859", decimal_is_exact: false })).toBe("0.494764912121859");
  });

  it("handles a number and the absent cases", () => {
    expect(toDisplayString(42)).toBe("42");
    expect(toDisplayString(null)).toBeNull();
    expect(toDisplayString(undefined)).toBeNull();
  });
});

describe("isDecimalString", () => {
  it("accepts plain decimals and rejects exact fractions", () => {
    expect(isDecimalString("0.5")).toBe(true);
    expect(isDecimalString("-12")).toBe(true);
    expect(isDecimalString("1e-7")).toBe(true);
    expect(isDecimalString("1/2")).toBe(false);
    expect(isDecimalString("0x10")).toBe(false);
    expect(isDecimalString("")).toBe(false);
  });
});

describe("formatDecimalPlaces", () => {
  it("rounds half-up at the last kept place", () => {
    expect(formatDecimalPlaces("0.494764912121859", 2)).toBe("0.49");
    expect(formatDecimalPlaces("0.4950", 2)).toBe("0.50");
  });

  it("carries into the kept fraction, not straight into the integer part", () => {
    // The bug this guards: 1.005 must be 1.01, not 2.00.
    expect(formatDecimalPlaces("1.005", 2)).toBe("1.01");
    expect(formatDecimalPlaces("2.345", 2)).toBe("2.35");
  });

  it("overflows into the integer part only when the kept place rolls over", () => {
    expect(formatDecimalPlaces("9.999", 2)).toBe("10.00");
    expect(formatDecimalPlaces("0.999", 2)).toBe("1.00");
    expect(formatDecimalPlaces("99.999", 2)).toBe("100.00");
  });

  it("keeps a negative sign and rounds away from zero correctly", () => {
    expect(formatDecimalPlaces("-0.005", 2)).toBe("-0.01");
    expect(formatDecimalPlaces("-0.494764912121859", 2)).toBe("-0.49");
  });

  it("pads and truncates to the requested places", () => {
    expect(formatDecimalPlaces("7", 2)).toBe("7.00");
    expect(formatDecimalPlaces("7.123456789", 4)).toBe("7.1235");
    expect(formatDecimalPlaces("7", 0)).toBe("7");
    expect(formatDecimalPlaces("7.6", 0)).toBe("8");
  });

  it("never rounds an exact fraction, because it is not a decimal", () => {
    expect(formatDecimalPlaces("158697399614469/400000", 2)).toBeNull();
    expect(formatDecimalPlaces("abc", 2)).toBeNull();
    expect(formatDecimalPlaces("", 2)).toBeNull();
  });

  it("rounds far more digits than a double can carry", () => {
    // A 34-significant-digit value: going through Number would lose the tail.
    expect(formatDecimalPlaces("1.9999999999999999999999999999999999", 20)).toBe("2.00000000000000000000");
  });
});

describe("formatPercent", () => {
  it("shifts a decimal-scaled value by two places", () => {
    expect(formatPercent("0.494764912121859")).toBe("49.48%");
    expect(formatPercent("0.9054744886337981")).toBe("90.55%");
  });

  it("handles negatives and small magnitudes", () => {
    expect(formatPercent("-0.010893898135587562")).toBe("-1.09%");
    expect(formatPercent("0")).toBe("0.00%");
    expect(formatPercent("1")).toBe("100.00%");
  });

  it("does not fabricate a percentage from an exact fraction", () => {
    expect(formatPercent("1/2")).toBeNull();
  });

  it("does not compound rounding across the shift", () => {
    // 0.0049999 -> at two extra places 0.0050 -> shifted is 0.50%, not 0.49%.
    expect(formatPercent("0.0049999")).toBe("0.50%");
  });
});

describe("formatFixed", () => {
  it("preserves the sign the artifact carries and adds none", () => {
    expect(formatFixed("0.42", 2)).toBe("0.42");
    expect(formatFixed("-0.42", 2)).toBe("-0.42");
  });
});

describe("formatBytes", () => {
  it("scales to a readable unit", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1024)).toBe("1.0 KiB");
    expect(formatBytes(7269092)).toBe("6.9 MiB");
    expect(formatBytes(null)).toBe("—");
  });
});

describe("abbreviateDigest", () => {
  it("shortens a long digest and keeps a short one whole", () => {
    const digest = "fcb17e407c06f9a4176dad32442705abb62085fc227a86c82eb0ded7e6c82a09";
    expect(abbreviateDigest(digest)).toBe("fcb17e407c…e6c82a09");
    expect(abbreviateDigest("abc")).toBe("abc");
    expect(abbreviateDigest(null)).toBe("—");
  });
});

describe("formatInteger", () => {
  it("groups thousands and dashes the absent case", () => {
    expect(formatInteger(6508)).toBe("6,508");
    expect(formatInteger(null)).toBe("—");
  });
});
