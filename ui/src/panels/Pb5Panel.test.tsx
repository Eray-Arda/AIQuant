/**
 * PB5 frozen-baselines panel.
 *
 * The artifact does not exist yet, so these fixtures are written against the WRITER's
 * contract. The panel's job when the file lands is to render it without inventing anything:
 * the encoded series through their `decimal` field with exactness flagged, the funding
 * coverage block when it is present, and a clean empty state while it is not.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { artifactIndex } from "../artifacts/index";
import { PATHS, pb5Baselines, pb5BaselinesWithFundingHoles, pb5Freeze } from "../test/fixtures";
import { registry, serve } from "../test/registry";
import { Pb5Panel } from "./Pb5Panel";

vi.mock("../artifacts/read", async () => {
  const { readMock } = await import("../test/support");
  const { registry: shared } = await import("../test/registry");
  return { readArtifact: readMock(shared) };
});

beforeEach(() => {
  serve({ [PATHS.pb5Baselines]: pb5Baselines, [PATHS.pb5Freeze]: pb5Freeze });
});

describe("Pb5Panel", () => {
  it("shows a clean empty state while the run has not landed", async () => {
    serve({});
    render(<Pb5Panel />);
    expect(await screen.findAllByText("Not produced yet")).toHaveLength(2);
    // No baseline name, no number, no zero anywhere.
    expect(screen.queryByText("Cumulative return")).toBeNull();
    expect(screen.queryByText("baselines.json")).toBeNull();
  });

  it("cites both artifacts", async () => {
    render(<Pb5Panel />);
    expect((await screen.findAllByText("reports/pb5/baselines.json")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("reports/pb5/baseline_freeze.json").length).toBeGreaterThan(0);
  });

  it("renders the identity header", async () => {
    render(<Pb5Panel />);
    expect(await screen.findByText("pb5_crypto_baselines")).toBeInTheDocument();
    expect(screen.getByText("binance_usdm (linear stablecoin-margined perpetuals; [G p.13])")).toBeInTheDocument();
    expect(screen.getByText("2020-01-01 .. 2026-09-30")).toBeInTheDocument();
  });

  it("renders the per-baseline summary in the writer's own order", async () => {
    render(<Pb5Panel />);
    const heading = await screen.findByText("Per-baseline summary");
    const section = heading.closest("section") as HTMLElement;
    const rows = within(section).getAllByRole("row");
    // Header row, then trend (1/100), then xsmom (3/100) — BASELINE_REPORT_ORDER, not sorted keys.
    expect(within(rows[1] as HTMLElement).getByText("trend")).toBeInTheDocument();
    expect(within(rows[2] as HTMLElement).getByText("xsmom")).toBeInTheDocument();
  });

  it("renders the cumulative return and flags its exactness", async () => {
    render(<Pb5Panel />);
    expect((await screen.findAllByText("1/100")).length).toBeGreaterThan(0);
    // An exact fraction carries the chip; the decimal reading carries the approximation chip.
    expect(screen.getAllByText("exact fraction").length).toBeGreaterThan(0);
  });

  it("renders a withheld value as digest-only rather than as a number", async () => {
    render(<Pb5Panel />);
    // `equity_usd` publishes its second point only as a digest.
    expect((await screen.findAllByText("digest only")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("exact value not published").length).toBeGreaterThan(0);
  });

  it("charts the published daily series with the artifact's own values in the tooltip source", async () => {
    render(<Pb5Panel />);
    expect(await screen.findByText("Daily net account returns")).toBeInTheDocument();
    expect(screen.getAllByText(/baselines\.<name>\.daily_net_account_returns/).length).toBeGreaterThan(0);
    // One legend entry per baseline that published a series.
    expect(screen.getAllByText("trend").length).toBeGreaterThan(0);
    expect(screen.getAllByText("xsmom").length).toBeGreaterThan(0);
  });

  it("says the funding-coverage block is absent BY DESIGN, not that it is unknown", async () => {
    render(<Pb5Panel />);
    expect(await screen.findByText("Funding coverage")).toBeInTheDocument();
    expect(screen.getByText(/its absence means no hole was recorded/)).toBeInTheDocument();
  });

  it("renders the funding-coverage block when the run recorded holes", async () => {
    serve({ [PATHS.pb5Baselines]: pb5BaselinesWithFundingHoles, [PATHS.pb5Freeze]: pb5Freeze });
    render(<Pb5Panel />);
    expect(await screen.findByText("118/120")).toBeInTheDocument();
    expect(screen.getByText("Settlements missing")).toBeInTheDocument();
  });

  it("renders the freeze manifest with frozen_before_search", async () => {
    render(<Pb5Panel />);
    expect(await screen.findByText("Frozen before search")).toBeInTheDocument();
    expect(screen.getByText("2026-10-12 10:50:40Z")).toBeInTheDocument();
    expect(screen.getAllByText(/^e{12}…/).length).toBeGreaterThan(0);
  });

  it("never presents an unindexed artifact as verified", async () => {
    // The state under test is "bytes arrived for an artifact the index holds no digest for", for
    // BOTH artifacts this panel renders — one "digest verified" badge would be enough to fail the
    // claim. It is CONSTRUCTED here (those two digests withheld for the duration) rather than
    // borrowed from the committed index, which now records a digest for both, so the premise cannot
    // go stale on the next `npm run index`. Both entries are restored below.
    const baselines = artifactIndex.artifacts.pb5_baselines;
    const freeze = artifactIndex.artifacts.pb5_baseline_freeze;
    if (baselines === undefined || freeze === undefined) throw new Error("both PB5 entries must be in the index");
    artifactIndex.artifacts.pb5_baselines = { ...baselines, sha256: null };
    artifactIndex.artifacts.pb5_baseline_freeze = { ...freeze, sha256: null };
    try {
      registry[PATHS.pb5Baselines] = { body: pb5Baselines, forceDigest: "d".repeat(64) };
      render(<Pb5Panel />);
      expect((await screen.findAllByText("not indexed")).length).toBeGreaterThan(0);
      expect(screen.queryByText("digest verified")).toBeNull();
      // And it still renders what arrived, so the viewer can see it.
      expect(screen.getAllByText("pb5_crypto_baselines").length).toBeGreaterThan(0);
    } finally {
      artifactIndex.artifacts.pb5_baselines = baselines;
      artifactIndex.artifacts.pb5_baseline_freeze = freeze;
    }
  });
});
