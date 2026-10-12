/**
 * The Findings panel.
 *
 * The load-bearing assertions are about the THREE DIFFERENT ABSENCES the panel must keep apart: the
 * holdout receipt (a registry row, not a file), the P3 shortlist freeze record (declared, no writer,
 * no path) and the P6 discovery record (declared, no builder, no schema). Collapsing them into one
 * "not produced yet" would be the failure this console exists to prevent, so each is asserted to
 * carry its own reason.
 */
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { serveConsole } from "../test/console-support";
import { FINDINGS } from "../test/console-fixtures";
import { FindingsPanel } from "./FindingsPanel";

vi.mock("../console/client", async () => {
  const support = await import("../test/console-support");
  return { readJsonFile: undefined, readConsoleJson: support.readConsoleJsonMock };
});

beforeEach(() => {
  serveConsole({ "/findings": FINDINGS });
});

describe("FindingsPanel — promoted candidates", () => {
  it("shows the promoted candidate with its family, state and DSL source", async () => {
    render(<FindingsPanel />);
    expect(await screen.findByText("att-0001")).toBeInTheDocument();
    expect(screen.getByText("cross_sectional_reversal")).toBeInTheDocument();
    expect(screen.getByText("Promoted candidates (1)")).toBeInTheDocument();
    expect(screen.getByLabelText("canonical_dsl source")).toBeInTheDocument();
  });

  it("states where the promotion comes from, and that a critic cannot promote", async () => {
    render(<FindingsPanel />);
    await screen.findByText("att-0001");
    expect(screen.getByText(/trial_attempt.outcome, restricted to the promotion states/)).toBeInTheDocument();
    expect(screen.getByText(/a critic's verdict can never do so \(PD54\)/)).toBeInTheDocument();
  });

  it("explains that no promotion under a complete null is the expected result", async () => {
    serveConsole({ "/findings": { ...FINDINGS, promoted: { ...FINDINGS.promoted, count: 0, candidates: [] } } });
    render(<FindingsPanel />);
    expect(await screen.findByText(/No candidate is in a promotion state/)).toBeInTheDocument();
    expect(screen.getByText(/the system working, not a failure/)).toBeInTheDocument();
  });
});

describe("FindingsPanel — the shortlist", () => {
  it("shows the frozen and held families the campaign record publishes", async () => {
    render(<FindingsPanel />);
    await screen.findByText("att-0001");
    const shortlist = screen.getByText("The shortlist").closest("section");
    expect(shortlist).not.toBeNull();
    expect(within(shortlist as HTMLElement).getByText("trend")).toBeInTheDocument();
    expect(within(shortlist as HTMLElement).getByText("funding_carry")).toBeInTheDocument();
    expect(within(shortlist as HTMLElement).getByText(/shortlist_cap_held/)).toBeInTheDocument();
    expect(within(shortlist as HTMLElement).getByText(/cap 3 families/)).toBeInTheDocument();
  });

  it("states that the standalone freeze record has no writer, and where the data really is", async () => {
    render(<FindingsPanel />);
    await screen.findByText("att-0001");
    const shortlist = screen.getByText("The shortlist").closest("section");
    expect(within(shortlist as HTMLElement).getByText(/no writer or path for one exists yet/)).toBeInTheDocument();
  });
});

describe("FindingsPanel — the holdout", () => {
  it("says no read has been recorded when there are no receipt rows, and why that is correct", async () => {
    render(<FindingsPanel />);
    await screen.findByText("att-0001");
    const holdout = screen.getByText("The holdout").closest("section");
    expect(holdout).not.toBeNull();
    expect(within(holdout as HTMLElement).getByText("never_used")).toBeInTheDocument();
    expect(within(holdout as HTMLElement).getByText(/no holdout_access_receipt row exists/)).toBeInTheDocument();
    expect(within(holdout as HTMLElement).getByText(/never read in Phase 0C \(PD51\)/)).toBeInTheDocument();
  });

  it("renders the receipt rows when the sealed boundary has recorded a read", async () => {
    serveConsole({
      "/findings": {
        ...FINDINGS,
        holdout: {
          ...FINDINGS.holdout,
          recorded_reads: 1,
          status: "used",
          status_basis: "1 holdout_access_receipt row(s) are recorded in this registry",
          never_used_reason: null,
          receipts: [
            {
              access_id: "acc-0001",
              access_index: 1,
              holdout_id: "holdout-2026",
              freeze_id: "freeze-0001",
              artefact_path: "sealed-results/primary_test.json",
              artefact_sha256: "9".repeat(64),
              artefact_bytes: 2048,
              requested_at: "2026-10-12T09:00:00.000000Z",
              written_at: "2026-10-12T09:00:01.000000Z",
              recorded_at_utc: "2026-10-12T09:00:01.000000Z",
              code_commit: "0".repeat(40),
            },
          ],
        },
      },
    });
    render(<FindingsPanel />);
    await screen.findByText("att-0001");
    expect(screen.getByText("holdout-2026")).toBeInTheDocument();
    expect(screen.getByText("freeze-0001")).toBeInTheDocument();
    expect(screen.getByText("sealed-results/primary_test.json")).toBeInTheDocument();
  });
});

describe("FindingsPanel — the three absences stay distinct", () => {
  it("reports the P3 and P6 records with their OWN reasons", async () => {
    render(<FindingsPanel />);
    await screen.findByText("att-0001");
    const section = screen.getByText("Records the console looked for and did not find").closest("section");
    expect(section).not.toBeNull();
    const scope = within(section as HTMLElement);

    expect(scope.getByText(/The shortlist freeze record \(P3, PD58\)/)).toBeInTheDocument();
    expect(scope.getByText(/no writer and no path in the repository yet/)).toBeInTheDocument();
    expect(scope.getByText(/The Phase-1 \/ discovery record \(P6\)/)).toBeInTheDocument();
    expect(scope.getByText(/no builder, no path and no schema in the repository yet/)).toBeInTheDocument();
    expect(scope.getAllByText(/docs\/plan_phase1\.md/).length).toBe(2);
  });

  it("says the discovery record is not defined, rather than looking for a file", async () => {
    render(<FindingsPanel />);
    await screen.findByText("att-0001");
    expect(screen.getByText("Not produced — and not yet defined")).toBeInTheDocument();
  });
});

describe("FindingsPanel — unavailable sources", () => {
  it("distinguishes an unreadable registry from an empty one", async () => {
    serveConsole({
      "/findings": {
        ...FINDINGS,
        promoted: { ...FINDINGS.promoted, count: 0, candidates: [], source: null },
        sources: { ...FINDINGS.sources, registry: null, registry_available: false, registry_reason: "absent" },
      },
    });
    render(<FindingsPanel />);
    expect(await screen.findByText(/The registry is not readable \(absent\)/)).toBeInTheDocument();
    expect(screen.getByText(/which is different from showing none/)).toBeInTheDocument();
    expect(screen.getByText(/The registry is not readable, so no promotion can be derived/)).toBeInTheDocument();
  });
});
