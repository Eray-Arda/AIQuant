/**
 * Programme panel.
 *
 * Status here is derived from artifact PRESENCE alone, so the tests check the two directions
 * that matter: a produced artifact makes its gate read "produced", and an absent one makes it
 * read "not produced yet" — never a zero, and never a stored status that could drift.
 */
import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { artifactIndex } from "../artifacts/index";
import { ProgrammePanel } from "./ProgrammePanel";

describe("ProgrammePanel", () => {
  it("lists every phase and gate from the programme's own order", () => {
    render(<ProgrammePanel />);
    expect(screen.getByText("1. 0A — equity validation")).toBeInTheDocument();
    expect(screen.getByText("2. 0B — crypto mechanics")).toBeInTheDocument();
    expect(screen.getByText("3. 0C — reject noise")).toBeInTheDocument();
    expect(screen.getByText("2b. 0B — Gate B record")).toBeInTheDocument();
  });

  it("states each gate's question from docs/status.md", () => {
    render(<ProgrammePanel />);
    expect(
      screen.getByText("Can the implementation reconstruct known equity signals?"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Does the entire search process reject false discoveries?"),
    ).toBeInTheDocument();
  });

  it("reports Gate A as produced, since its record is committed", () => {
    const entry = artifactIndex.artifacts.gate_a_record;
    expect(entry?.present).toBe(true);
    render(<ProgrammePanel />);
    expect(screen.getAllByText("produced").length).toBeGreaterThan(0);
  });

  it("derives status from presence: every indexed artifact appears with its state", () => {
    render(<ProgrammePanel />);
    const section = screen.getByText("Every declared artifact").closest("section") as HTMLElement;
    const rows = within(section).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(Object.keys(artifactIndex.artifacts).length);

    for (const [id, entry] of Object.entries(artifactIndex.artifacts)) {
      const row = rows.find((candidate) => within(candidate).queryByText(id) !== null);
      expect(row, `${id} must be listed`).toBeDefined();
      const expected = entry.present ? "produced" : "not produced yet";
      expect(within(row as HTMLElement).getByText(expected)).toBeInTheDocument();
    }
  });

  it("shows the digest the index recorded, so a gate's identity is visible", () => {
    render(<ProgrammePanel />);
    const digest = artifactIndex.artifacts.gate_a_record?.sha256;
    expect(digest).toBeTruthy();
    expect(screen.getAllByText(digest as string).length).toBeGreaterThan(0);
  });

  it("counts present artifacts without claiming the absent ones exist", () => {
    render(<ProgrammePanel />);
    const present = Object.values(artifactIndex.artifacts).filter((entry) => entry.present).length;
    const total = Object.keys(artifactIndex.artifacts).length;
    expect(screen.getByText(`${present}`)).toBeInTheDocument();
    expect(screen.getByText(`/ ${total}`)).toBeInTheDocument();
    // One declared artifact is still absent in the committed index: wp12_evidence_by_instrument.
    expect(present).toBeLessThan(total);
  });

  it("marks the artifact that has not been produced rather than dressing it as a value", () => {
    render(<ProgrammePanel />);
    // The committed index names exactly one artifact this checkout has not produced. The panel
    // must state that absence, and it must not present it as a produced artifact.
    expect(artifactIndex.artifacts.wp12_evidence_by_instrument?.present).toBe(false);
    const section = screen.getByText("Every declared artifact").closest("section") as HTMLElement;
    const row = within(section)
      .getAllByRole("row")
      .slice(1)
      .find((candidate) => within(candidate).queryByText("wp12_evidence_by_instrument") !== null);
    expect(row).toBeDefined();
    expect(within(row as HTMLElement).getByText("not produced yet")).toBeInTheDocument();
    expect(within(row as HTMLElement).queryByText("produced")).toBeNull();
  });
});
