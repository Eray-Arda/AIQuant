/**
 * Gate A panel.
 *
 * The two things that must never go wrong here: an exception must not be presented as a
 * register row when it is record-local, and a sign-off must never look signed.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { PATHS, gateARecord } from "../test/fixtures";
import { registry, serve } from "../test/registry";
import { GateAPanel } from "./GateAPanel";

vi.mock("../artifacts/read", async () => {
  const { readMock } = await import("../test/support");
  const { registry: shared } = await import("../test/registry");
  return { readArtifact: readMock(shared) };
});

beforeEach(() => {
  serve({ [PATHS.gateARecord]: gateARecord });
});

describe("GateAPanel", () => {
  it("cites the artifact it renders, with its digest", async () => {
    render(<GateAPanel />);
    expect((await screen.findAllByText("reports/gate_a/gate_a.json")).length).toBeGreaterThan(0);
    // The indexed digest for the real artifact: the badge must be able to reach "verified".
    expect(screen.getByTitle(/matches the generated index/)).toBeInTheDocument();
  });

  it("renders the A1/A2/A3 verdicts from the ledger", async () => {
    render(<GateAPanel />);
    expect(await screen.findByText("A1")).toBeInTheDocument();
    expect(screen.getByText("A2")).toBeInTheDocument();
    expect(screen.getByText("A3")).toBeInTheDocument();
    expect(screen.getAllByText("satisfied").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("partially_satisfied_with_exception")).toBeInTheDocument();
  });

  it("renders a numeric schema_version rather than a dash", async () => {
    // `schema_version` is the NUMBER 1, not a string: a string-only reader lost it.
    render(<GateAPanel />);
    expect(await screen.findByText("Schema version")).toBeInTheDocument();
    expect(screen.getByText("1")).toBeInTheDocument();
  });

  it("renders the engine verdict and the decision outcome", async () => {
    render(<GateAPanel />);
    expect(await screen.findByText("PASS")).toBeInTheDocument();
    expect(screen.getByText("accept_gate_a_with_documented_limitations")).toBeInTheDocument();
  });

  it("separates the register rows from the record-local limitations", async () => {
    render(<GateAPanel />);
    // The record's `register_row` flag is the only discriminator, and it must be honoured:
    // an L-* row is a limitation OF THIS RECORD, never a register row.
    const register = (await screen.findByText("Exceptions — the register rows (E1–E5)")).closest("section") as HTMLElement;
    const local = screen.getByText("Record-local limitations (L-*)").closest("section") as HTMLElement;

    expect(within(register).getByText("E1")).toBeInTheDocument();
    expect(within(register).queryByText("L-U21")).toBeNull();
    expect(within(local).getByText("L-U21")).toBeInTheDocument();
    expect(within(local).queryByText("E1")).toBeNull();
  });

  it("renders every sign-off row as UNSIGNED, with the pinned marker verbatim", async () => {
    render(<GateAPanel />);
    const rows = await screen.findAllByText("CONTROLLER-SIGNOFF-REQUIRED");
    // One per sign-off row plus the decision tile.
    expect(rows.length).toBeGreaterThanOrEqual(gateARecord.sign_offs.length);
    expect(screen.getAllByText(/^not signed/).length).toBe(gateARecord.sign_offs.length);
    // Nothing anywhere claims a signature.
    expect(screen.queryByText("SIGNED")).toBeNull();
  });

  it("does not present a triggered decision-if-missing when none fired", async () => {
    render(<GateAPanel />);
    expect(await screen.findByText("A1")).toBeInTheDocument();
    expect(screen.queryByText(/decision_if_missing TRIGGERED/)).toBeNull();
  });

  it("shows the record-local limitations object, including a false flag", async () => {
    render(<GateAPanel />);
    expect(await screen.findByText("independent_review_claimed")).toBeInTheDocument();
    expect(screen.getByText("false")).toBeInTheDocument();
  });

  it("renders the U21 limitation text from the record", async () => {
    render(<GateAPanel />);
    expect(await screen.findByText(/no account-level Sharpe, drawdown or turnover is combined/)).toBeInTheDocument();
  });

  it("shows a clean empty state when the record has not been produced", async () => {
    for (const key of Object.keys(registry)) delete registry[key];
    render(<GateAPanel />);
    expect(await screen.findByText("Not produced yet")).toBeInTheDocument();
    expect((await screen.findAllByText("reports/gate_a/gate_a.json")).length).toBeGreaterThan(0);
    // No verdict, no decision, and above all no zero.
    expect(screen.queryByText("accept_gate_a_with_documented_limitations")).toBeNull();
    expect(screen.queryByText("partially_satisfied_with_exception")).toBeNull();
  });

  it("flags a digest mismatch while still showing what arrived", async () => {
    registry[PATHS.gateARecord] = { body: gateARecord, forceDigest: "b".repeat(64) };
    render(<GateAPanel />);
    expect(await screen.findByText("DIGEST MISMATCH")).toBeInTheDocument();
    expect(screen.getByText(/treat it as unverified/)).toBeInTheDocument();
    expect(screen.getByText("accept_gate_a_with_documented_limitations")).toBeInTheDocument();
  });
});
