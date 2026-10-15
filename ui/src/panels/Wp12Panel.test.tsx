/**
 * WP12 reconciliation panel.
 *
 * The U21 notice is the load-bearing behaviour: the packet withholds the combination of an
 * account's segments, so the panel must publish per-segment facts and never a combined
 * account-level Sharpe.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { PATHS, wp12Packet } from "../test/fixtures";
import { registry, serve } from "../test/registry";
import { Wp12Panel } from "./Wp12Panel";

vi.mock("../artifacts/read", async () => {
  const { readMock } = await import("../test/support");
  const { registry: shared } = await import("../test/registry");
  return { readArtifact: readMock(shared) };
});

beforeEach(() => {
  serve({ [PATHS.wp12Packet]: wp12Packet });
});

describe("Wp12Panel", () => {
  it("cites the packet and verifies its digest", async () => {
    render(<Wp12Panel />);
    expect((await screen.findAllByText("reports/wp12/packet.json")).length).toBeGreaterThan(0);
    expect(screen.getByTitle(/matches the generated index/)).toBeInTheDocument();
  });

  it("renders the correlation, beta and interval readings from the packet's own paths", async () => {
    render(<Wp12Panel />);
    expect(await screen.findByText("Rolling correlation (rho)")).toBeInTheDocument();
    expect(screen.getByText("0.909026894532554")).toBeInTheDocument();

    expect(screen.getByText("Regression beta and alpha, with uncertainty")).toBeInTheDocument();
    expect(screen.getByText("1.03746309893323")).toBeInTheDocument();
    // The bootstrap interval as published, not recomputed.
    expect(screen.getByText("0.947491262817442")).toBeInTheDocument();
    expect(screen.getByText("1.20760012112598")).toBeInTheDocument();
  });

  it("flags an approximate reading rather than presenting it as the value", async () => {
    render(<Wp12Panel />);
    expect((await screen.findAllByText("≈25 s.f.")).length).toBeGreaterThan(0);
  });

  it("renders the U21 withheld notice verbatim", async () => {
    render(<Wp12Panel />);
    expect(await screen.findByText("Withheld combination (U21)")).toBeInTheDocument();
    expect(screen.getByText("withheld")).toBeInTheDocument();
    expect(screen.getByText("U21")).toBeInTheDocument();
    expect(screen.getByText(/leaves how labelled segments of one account are combined/)).toBeInTheDocument();
  });

  it("renders the net panel summary counts", async () => {
    render(<Wp12Panel />);
    const heading = await screen.findByText("Net panel summary");
    const section = heading.closest("section") as HTMLElement;
    expect(within(section).getByText("Complete runs")).toBeInTheDocument();
    // "36" is published for both runs and complete runs.
    expect(within(section).getAllByText("36").length).toBeGreaterThan(0);
  });

  it("renders one row per account with its segment facts", async () => {
    render(<Wp12Panel />);
    const heading = await screen.findByText(/Net panel accounts/);
    const section = heading.closest("section") as HTMLElement;
    expect(within(section).getByText("momentum")).toBeInTheDocument();
    expect(within(section).getAllByText("ECONOMIC_FACTOR_SPREAD").length).toBeGreaterThan(0);
    expect(within(section).getByText("1491297.210146468")).toBeInTheDocument();
  });

  it("shows an honest empty state when the packet is absent", async () => {
    serve({});
    render(<Wp12Panel />);
    expect(await screen.findByText("Not produced yet")).toBeInTheDocument();
    expect(screen.queryByText("Withheld combination (U21)")).toBeNull();
  });

  it("surfaces a digest mismatch", async () => {
    registry[PATHS.wp12Packet] = { body: wp12Packet, forceDigest: "c".repeat(64) };
    render(<Wp12Panel />);
    expect(await screen.findByText("DIGEST MISMATCH")).toBeInTheDocument();
  });
});
