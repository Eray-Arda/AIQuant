/**
 * Equity reports panel.
 *
 * The decisive behaviour: there is NO committed equity series, so the panel must refuse to
 * draw one and say why. A derived curve here would be exactly the "recalculates a statistic"
 * that PD61 forbids.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { PATHS, accountPerformance, runnerCounts, runnerPerformance } from "../test/fixtures";
import { registry, serve } from "../test/registry";
import { EquityPanel } from "./EquityPanel";

vi.mock("../artifacts/read", async () => {
  const { readMock } = await import("../test/support");
  const { registry: shared } = await import("../test/registry");
  return { readArtifact: readMock(shared) };
});

beforeEach(() => {
  serve({
    [PATHS.accountPerformance]: accountPerformance,
    [PATHS.runnerPerformance]: runnerPerformance,
    [PATHS.runnerCounts]: runnerCounts,
  });
});

describe("EquityPanel", () => {
  it("states that no equity series is committed, instead of deriving one", async () => {
    render(<EquityPanel />);
    expect(await screen.findByText("Why there is no equity curve on this page")).toBeInTheDocument();
    expect(screen.getByText(/No equity series is committed/)).toBeInTheDocument();
    // The digest of the withheld series is shown, so a reader can see it exists.
    expect(screen.getAllByText(/842b59646e7f2eaf/).length).toBeGreaterThan(0);
  });

  it("cites all three runner artifacts", async () => {
    render(<EquityPanel />);
    expect((await screen.findAllByText("reports/runner/account_performance.json")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("reports/runner/performance.json").length).toBeGreaterThan(0);
    expect(screen.getAllByText("reports/runner/counts_and_distributions.json").length).toBeGreaterThan(0);
  });

  it("renders the 36-account panel summary", async () => {
    render(<EquityPanel />);
    expect(await screen.findByText("Complete runs")).toBeInTheDocument();
    expect(screen.getAllByText("36").length).toBeGreaterThan(0);
    expect(screen.getByText("Flat segments")).toBeInTheDocument();
  });

  it("repeats the U21 withheld notice from the runner artifact", async () => {
    render(<EquityPanel />);
    expect(await screen.findByText(/how labelled segments of one account combine is undecided/)).toBeInTheDocument();
  });

  it("renders the account row with its scalar equity and the series digest", async () => {
    render(<EquityPanel />);
    const heading = await screen.findByText(/Accounts \(1\)/);
    const section = heading.closest("section") as HTMLElement;
    expect(within(section).getByText("1491297.210146468")).toBeInTheDocument();
    expect(within(section).getByText("momentum")).toBeInTheDocument();
  });

  it("charts the published cumulative RETURN series, labelled as a return", async () => {
    render(<EquityPanel />);
    expect(await screen.findByText("Cumulative economic-factor spread — momentum")).toBeInTheDocument();
    expect(screen.getByText(/a RETURN, not an equity level/)).toBeInTheDocument();
    expect(screen.getByText(/cumulative\.<factor>\[\]\.points\[\]\.cumulative_spread/)).toBeInTheDocument();
  });

  it("renders the signal distribution per factor", async () => {
    render(<EquityPanel />);
    const heading = await screen.findByText("Monthly counts and signal distributions");
    const section = heading.closest("section") as HTMLElement;
    expect(within(section).getByText("-0.0323551649144460")).toBeInTheDocument();
    expect(within(section).getAllByText("lowvol").length).toBeGreaterThan(0);
  });

  it("shows an empty state per artifact rather than one global one", async () => {
    serve({ [PATHS.accountPerformance]: accountPerformance });
    render(<EquityPanel />);
    expect(await screen.findAllByText("Not produced yet")).toHaveLength(2);
    expect(screen.getByText("Complete runs")).toBeInTheDocument();
  });

  it("surfaces a digest mismatch", async () => {
    registry[PATHS.accountPerformance] = { body: accountPerformance, forceDigest: "e".repeat(64) };
    render(<EquityPanel />);
    expect(await screen.findByText("DIGEST MISMATCH")).toBeInTheDocument();
  });
});
