/**
 * Date rendering.
 *
 * The records publish `null` (and, in the PB5 drawdown block, `""`) for an absent date. None
 * of those may become a plausible-looking date.
 */
import { describe, expect, it } from "vitest";
import { formatCount, formatIsoDate, formatSpan, formatTimestampUtc, isIsoDate } from "./datetime";

describe("isIsoDate", () => {
  it("accepts a calendar date and rejects anything else", () => {
    expect(isIsoDate("2026-10-12")).toBe(true);
    expect(isIsoDate("2026-10-12T00:00:00Z")).toBe(false);
    expect(isIsoDate("12/10/2026")).toBe(false);
  });
});

describe("formatIsoDate", () => {
  it("returns the artifact's own date string", () => {
    expect(formatIsoDate("2020-01-01")).toBe("2020-01-01");
  });

  it("maps null and the writer's empty string to null", () => {
    expect(formatIsoDate(null)).toBeNull();
    expect(formatIsoDate(undefined)).toBeNull();
    expect(formatIsoDate("")).toBeNull();
  });

  it("passes an unrecognized value through rather than guessing", () => {
    expect(formatIsoDate("whenever")).toBe("whenever");
  });
});

describe("formatTimestampUtc", () => {
  it("condenses an ISO timestamp", () => {
    expect(formatTimestampUtc("2026-10-12T10:50:40.123Z")).toBe("2026-10-12 10:50:40Z");
  });

  it("handles a timestamp with no fractional part and no Z", () => {
    expect(formatTimestampUtc("2026-10-12T10:50:40")).toBe("2026-10-12 10:50:40Z");
  });

  it("dashes the absent case and passes an unknown shape through", () => {
    expect(formatTimestampUtc(null)).toBeNull();
    expect(formatTimestampUtc("")).toBeNull();
    expect(formatTimestampUtc("not a date")).toBe("not a date");
  });
});

describe("formatSpan", () => {
  it("splits a published span", () => {
    expect(formatSpan("2020-03-31 .. 2026-10-01")).toEqual({ from: "2020-03-31", to: "2026-10-01" });
    expect(formatSpan("2020-03-31..2026-10-01")).toEqual({ from: "2020-03-31", to: "2026-10-01" });
  });

  it("returns null for the writer's 'none' and for unparseable spans", () => {
    expect(formatSpan("none")).toBeNull();
    expect(formatSpan("")).toBeNull();
    expect(formatSpan(null)).toBeNull();
    expect(formatSpan("2020-01-01")).toBeNull();
  });
});

describe("formatCount", () => {
  it("groups and dashes", () => {
    expect(formatCount(2376)).toBe("2,376");
    expect(formatCount(null)).toBe("—");
    expect(formatCount(Number.NaN)).toBe("—");
  });
});
