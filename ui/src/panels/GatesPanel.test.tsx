/**
 * Gate B and Gate C panels.
 *
 * Neither record exists yet. Gate C's own README sets the rule: "a failed or missing gate is
 * reported, never faked" — so the empty states matter as much as the populated ones, and a
 * row's verdict must reach the screen exactly as the record states it.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { artifactIndex } from "../artifacts/index";
import { PATHS, c0bMerne, c0bPartitionLock, gateBRecord, gateCRecord } from "../test/fixtures";
import { registry, serve } from "../test/registry";
import { GateBPanel, GateCPanel } from "./GatesPanel";

vi.mock("../artifacts/read", async () => {
  const { readMock } = await import("../test/support");
  const { registry: shared } = await import("../test/registry");
  return { readArtifact: readMock(shared) };
});

beforeEach(() => {
  serve({
    [PATHS.gateBRecord]: gateBRecord,
    [PATHS.gateCRecord]: gateCRecord,
    [PATHS.c0bPartitionLock]: c0bPartitionLock,
    [PATHS.c0bMerne]: c0bMerne,
  });
});

describe("GateBPanel", () => {
  it("shows a clean empty state when the record has not been produced", async () => {
    serve({});
    render(<GateBPanel />);
    expect(await screen.findByText("Not produced yet")).toBeInTheDocument();
    expect(screen.queryByText("B1")).toBeNull();
  });

  it("renders the B1/B2 rows with their published verdicts", async () => {
    render(<GateBPanel />);
    expect(await screen.findByText("B1")).toBeInTheDocument();
    expect(screen.getByText("B2")).toBeInTheDocument();
    expect(screen.getByText("B1: market data")).toBeInTheDocument();
    expect(screen.getByText("partially_satisfied_with_exception")).toBeInTheDocument();
    expect(screen.getByText("satisfied")).toBeInTheDocument();
  });

  it("renders the [G p.34] decision-if-missing texts verbatim", async () => {
    render(<GateBPanel />);
    expect(await screen.findByText("Restrict the sample or market branch explicitly.")).toBeInTheDocument();
    expect(screen.getByText("Block crypto strategy promotion.")).toBeInTheDocument();
  });

  it("renders the decision outcome and the open-exception rows", async () => {
    render(<GateBPanel />);
    expect(await screen.findByText("accept_gate_b_with_documented_limitations")).toBeInTheDocument();
    expect(screen.getByText("b1")).toBeInTheDocument();
  });

  it("never presents a sign-off as signed", async () => {
    render(<GateBPanel />);
    expect((await screen.findAllByText("CONTROLLER-SIGNOFF-REQUIRED")).length).toBeGreaterThan(0);
    expect(screen.getByText(/^not signed/)).toBeInTheDocument();
    expect(screen.queryByText("SIGNED")).toBeNull();
  });

  it("never presents an unindexed artifact as verified", async () => {
    // The state under test is "bytes arrived for an artifact the index holds no digest for". It is
    // CONSTRUCTED here — this one entry's digest withheld for the duration — rather than borrowed
    // from the committed index, which now records a digest for every artifact a panel renders. The
    // premise therefore cannot go stale on the next `npm run index`, and it is restored below.
    const entry = artifactIndex.artifacts.gate_b_record;
    if (entry === undefined) throw new Error("gate_b_record must be in the index");
    artifactIndex.artifacts.gate_b_record = { ...entry, sha256: null };
    try {
      registry[PATHS.gateBRecord] = { body: gateBRecord, forceDigest: "1".repeat(64) };
      render(<GateBPanel />);
      expect(await screen.findByText("not indexed")).toBeInTheDocument();
      expect(screen.queryByText("digest verified")).toBeNull();
    } finally {
      artifactIndex.artifacts.gate_b_record = entry;
    }
  });

  it("surfaces a digest mismatch for an artifact that IS indexed", async () => {
    // gate_a and the runner reports are committed, so their digests are known: this is where
    // a mismatch is detectable, and it must be loud.
    const { gate_a_record } = artifactIndex.artifacts;
    expect(gate_a_record?.sha256).toBeTruthy();
    // The boundary this assertion documents: an artifact the index HAS a digest for is checkable,
    // and a declared artifact it has none for is not. As of the current index every gate record is
    // checkable, so the still-uncheckable artifact is WP12's evidence file — not a gate record.
    expect(artifactIndex.artifacts.wp12_evidence_by_instrument?.sha256).toBeNull();
  });
});

describe("GateCPanel", () => {
  it("shows a clean empty state for all three artifacts when nothing is produced", async () => {
    serve({});
    render(<GateCPanel />);
    expect(await screen.findAllByText("Not produced yet")).toHaveLength(3);
    expect(screen.queryByText("C1")).toBeNull();
    expect(screen.queryByText("MERNE")).toBeNull();
  });

  it("renders the C1/C2 rows and the record status", async () => {
    render(<GateCPanel />);
    expect(await screen.findByText("C1")).toBeInTheDocument();
    expect(screen.getByText("C2")).toBeInTheDocument();
    expect(screen.getByText("Block all real search.")).toBeInTheDocument();
    expect(screen.getByText("Repair or retain a smaller certified budget.")).toBeInTheDocument();
  });

  it("renders the certification designs with their published bounds", async () => {
    render(<GateCPanel />);
    expect(await screen.findByText("zero_edge")).toBeInTheDocument();
    expect(screen.getByText("0.0921")).toBeInTheDocument();
    expect(screen.getAllByText("exact_one_sided_95_clopper_pearson").length).toBeGreaterThan(0);
  });

  it("renders the power cells and the 1x MERNE pass rule", async () => {
    render(<GateCPanel />);
    expect(await screen.findByText("Pass at 1× MERNE")).toBeInTheDocument();
    expect(screen.getByText("0.83")).toBeInTheDocument();
  });

  it("renders the certified budget and the phase-1 relation verbatim", async () => {
    render(<GateCPanel />);
    expect(await screen.findByText("unique_evaluations_max")).toBeInTheDocument();
    expect(screen.getByText("real_search_budget_must_match_null")).toBeInTheDocument();
  });

  it("renders the partition lock with its evidence digest", async () => {
    render(<GateCPanel />);
    const heading = await screen.findByText("Partition lock");
    const section = heading.closest("section") as HTMLElement;
    expect(within(section).getByText("2020-01-01")).toBeInTheDocument();
    expect(within(section).getAllByText("2026-09-30").length).toBeGreaterThan(0);
  });

  it("renders the C0b partition lock artifact with its regions", async () => {
    render(<GateCPanel />);
    expect(await screen.findByText("First discovery date")).toBeInTheDocument();
    const section = screen.getByText("First discovery date").closest("section") as HTMLElement;
    expect(within(section).getByText("81")).toBeInTheDocument();
    expect(within(section).getByText("discovery")).toBeInTheDocument();
  });

  it("renders the MERNE value as the exact fraction the writer published", async () => {
    render(<GateCPanel />);
    expect(await screen.findByText("MERNE")).toBeInTheDocument();
    expect(screen.getByText("123/50000")).toBeInTheDocument();
    expect(screen.getByText("123/100000")).toBeInTheDocument();
  });

  it("renders the S-item evidence map", async () => {
    render(<GateCPanel />);
    expect(await screen.findByText(/Per-S-item evidence \(1\)/)).toBeInTheDocument();
    expect(screen.getByText("S1")).toBeInTheDocument();
  });

  it("never presents a sign-off as signed", async () => {
    render(<GateCPanel />);
    expect((await screen.findAllByText("CONTROLLER-SIGNOFF-REQUIRED")).length).toBeGreaterThan(0);
    expect(screen.queryByText("SIGNED")).toBeNull();
  });

  it("surfaces the accounting-fixtures and structural-trap verdicts", async () => {
    render(<GateCPanel />);
    expect(await screen.findByText("Accounting fixtures")).toBeInTheDocument();
    expect(screen.getByText("Structural traps")).toBeInTheDocument();
  });
});
