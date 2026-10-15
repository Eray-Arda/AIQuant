/**
 * PB2 crypto universe panel.
 *
 * Two properties worth pinning: the counts shown are the artifact's OWN published counts (the
 * panel does not sum 1,051 coverage rows into a total the writer never stated), and the large
 * arrays are paged rather than dumped into the DOM.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { PATHS, pb2Universe } from "../test/fixtures";
import { registry, serve } from "../test/registry";
import { Pb2Panel } from "./Pb2Panel";

vi.mock("../artifacts/read", async () => {
  const { readMock } = await import("../test/support");
  const { registry: shared } = await import("../test/registry");
  return { readArtifact: readMock(shared) };
});

beforeEach(() => {
  serve({ [PATHS.pb2Universe]: pb2Universe });
});

describe("Pb2Panel", () => {
  it("cites the artifact and verifies its digest", async () => {
    render(<Pb2Panel />);
    expect((await screen.findAllByText("reports/pb2/universe.json")).length).toBeGreaterThan(0);
    expect(screen.getByTitle(/matches the generated index/)).toBeInTheDocument();
  });

  it("renders the artifact's own headline counts", async () => {
    render(<Pb2Panel />);
    expect(await screen.findByText("Instruments")).toBeInTheDocument();
    expect(screen.getAllByText("1,051").length).toBeGreaterThan(0);
    expect(screen.getByText("2,376")).toBeInTheDocument();
  });

  it("renders the contract-family tally as published, without re-summing", async () => {
    render(<Pb2Panel />);
    const heading = await screen.findByText("Contract families");
    const section = heading.closest("section") as HTMLElement;
    expect(within(section).getByText("crypto_perpetual")).toBeInTheDocument();
    expect(within(section).getByText("769")).toBeInTheDocument();
    expect(within(section).getByText("213")).toBeInTheDocument();
  });

  it("renders the input digests and the gitignored membership log's digest", async () => {
    render(<Pb2Panel />);
    expect(await screen.findByText("Membership log")).toBeInTheDocument();
    expect(screen.getByText(/2,497,176 rows/)).toBeInTheDocument();
  });

  it("presents the bias diagnostic as diagnostic-only", async () => {
    render(<Pb2Panel />);
    expect(await screen.findByText("Bias diagnostic")).toBeInTheDocument();
    expect(screen.getByText("diagnostic_only")).toBeInTheDocument();
    expect(screen.getByText(/never an alternative to select by Sharpe/)).toBeInTheDocument();
  });

  it("renders the universe table row from the instrument shape", async () => {
    render(<Pb2Panel />);
    const heading = await screen.findByText(/Universe table \(instruments\)/);
    const section = heading.closest("section") as HTMLElement;
    expect(within(section).getByText("binance_usdm:0GUSDT")).toBeInTheDocument();
    expect(within(section).getByText("TRADING")).toBeInTheDocument();
  });

  it("renders an exact fraction in the excluded-notional column as a fraction, not a decimal", async () => {
    render(<Pb2Panel />);
    expect(await screen.findByText("158697399614469/400000")).toBeInTheDocument();
  });

  it("does not compute a coverage total the artifact never published", async () => {
    render(<Pb2Panel />);
    expect(await screen.findByText(/Coverage \(source-by-instrument\)/)).toBeInTheDocument();
    expect(screen.getByText(/does not compute one/)).toBeInTheDocument();
  });

  it("shows a clean empty state when the audit is absent", async () => {
    serve({});
    render(<Pb2Panel />);
    expect(await screen.findByText("Not produced yet")).toBeInTheDocument();
    expect(screen.queryByText("1,051")).toBeNull();
  });

  it("surfaces a digest mismatch", async () => {
    registry[PATHS.pb2Universe] = { body: pb2Universe, forceDigest: "f".repeat(64) };
    render(<Pb2Panel />);
    expect(await screen.findByText("DIGEST MISMATCH")).toBeInTheDocument();
  });
});
