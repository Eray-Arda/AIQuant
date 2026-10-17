/**
 * The PNL panel — the paper run's record (PD62).
 *
 * These fixtures follow the record the writer (`aiquant.phase1.paper.build_artifacts`) produces:
 * the six books' daily series, the cross-check's measured differences and the empty-shortlist
 * statements. The panel's job is to render them without inventing anything: the BTC comparator's
 * `max_abs_diff` is absent (the frozen artefact publishes a full-sample two-point return, not a
 * daily series), the cash row's difference is exactly zero, and the empty shortlist is stated.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { PAPER_SESSIONS } from "../test/console-fixtures";
import { serveConsole, withdrawConsole } from "../test/console-support";
import { PATHS, paperPnl } from "../test/fixtures";
import { serve } from "../test/registry";
import { PnlPanel } from "./PnlPanel";

vi.mock("../artifacts/read", async () => {
  const { readMock } = await import("../test/support");
  const { registry: shared } = await import("../test/registry");
  return { readArtifact: readMock(shared) };
});

vi.mock("../console/client", async () => {
  const support = await import("../test/console-support");
  return { readConsoleJson: support.readConsoleJsonMock };
});

beforeEach(() => {
  serve({ [PATHS.paperPnl]: paperPnl });
  serveConsole({ "/paper/sessions": PAPER_SESSIONS });
});

describe("PnlPanel", () => {
  it("lists the operational paper sessions with their equity, PnL and progress", async () => {
    render(<PnlPanel />);
    const heading = await screen.findByText("Paper sessions");
    const section = heading.closest("section") as HTMLElement;
    const select = within(section).getByLabelText("Paper session") as HTMLSelectElement;
    expect(Array.from(select.options).map((option) => option.value)).toEqual(["cand-1", "cash-1"]);
    expect(within(section).getAllByText("97225.2346777").length).toBeGreaterThan(0);
    expect(within(section).getAllByText("-2774.76532230").length).toBeGreaterThan(0);
    expect(within(section).getByText("1 / 456")).toBeInTheDocument();
    expect(within(section).getByText("455 remaining")).toBeInTheDocument();
    expect(within(section).getByText(/candidate P1-REAL-0026-A0014-N04/)).toBeInTheDocument();
  });

  it("lets the reader select another session and shows its own cold-start state", async () => {
    const user = userEvent.setup();
    render(<PnlPanel />);
    const heading = await screen.findByText("Paper sessions");
    const section = heading.closest("section") as HTMLElement;
    await user.selectOptions(within(section).getByLabelText("Paper session"), "cash-1");
    expect(within(section).getByText(/baseline cash \(cash\)/)).toBeInTheDocument();
    expect(within(section).getByText("0 / 456")).toBeInTheDocument();
    expect(within(section).getByText("100000")).toBeInTheDocument();
  });

  it("states an absent sessions root without disturbing the static record", async () => {
    serveConsole({
      "/paper/sessions": {
        ...PAPER_SESSIONS,
        available: false,
        reason: "absent",
        sessions: [],
      },
    });
    render(<PnlPanel />);
    expect(await screen.findByText(/No sessions directory is readable/)).toBeInTheDocument();
    expect(await screen.findByText(/The frozen Phase-1 shortlist is empty/)).toBeInTheDocument();
  });

  it("states a missing endpoint and still renders the static record", async () => {
    withdrawConsole("/paper/sessions");
    render(<PnlPanel />);
    expect(await screen.findByText(/does not answer/)).toBeInTheDocument();
    expect(await screen.findByText(/The frozen Phase-1 shortlist is empty/)).toBeInTheDocument();
  });

  it("reports a malformed session state honestly", async () => {
    serveConsole({
      "/paper/sessions": {
        ...PAPER_SESSIONS,
        sessions: [
          {
            session_id: "broken",
            ok: false,
            identity: null,
            days_done: null,
            days_total: null,
            days_remaining: null,
            latest_equity_usd: null,
            cumulative_pnl_usd: null,
            daily_net_return: null,
            last_day: null,
            state_error: "state.json: unreadable",
          },
        ],
      },
    });
    render(<PnlPanel />);
    expect(await screen.findByText(/could not be read: state\.json: unreadable/)).toBeInTheDocument();
  });

  it("shows a clean empty state while the run has not landed", async () => {
    serve({});
    render(<PnlPanel />);
    expect(await screen.findByText("Not produced yet")).toBeInTheDocument();
    expect(screen.queryByText("Cumulative net")).toBeNull();
    expect(screen.queryByText("The books — PNL, drawdown, turnover and positions")).toBeNull();
  });

  it("cites the artifact it renders", async () => {
    render(<PnlPanel />);
    expect((await screen.findAllByText("reports/paper/paper_run.json")).length).toBeGreaterThan(0);
  });

  it("states the empty shortlist and that the run is not evidence for the discovery", async () => {
    render(<PnlPanel />);
    expect(await screen.findByText(/The frozen Phase-1 shortlist is empty/)).toBeInTheDocument();
    expect(screen.getByText(/NOT evidence for the Phase-1 discovery/)).toBeInTheDocument();
    expect(screen.getByText(/demonstrates the paper harness/)).toBeInTheDocument();
    expect(screen.getAllByText("P1-SHORTLIST-0001").length).toBeGreaterThan(0);
    expect(
      screen.getAllByText("8efdbf7521ed6c5b6fd42f1a9e2d59f43ef762101676b5c9f4ce389f8e168ef8").length,
    ).toBeGreaterThan(0);
  });

  it("renders the window and the holdout proof", async () => {
    render(<PnlPanel />);
    expect(await screen.findAllByText("2024-01-01")).not.toHaveLength(0);
    expect(screen.getAllByText("2025-04-01").length).toBeGreaterThan(0);
    expect(screen.getByText("Strictly before the holdout")).toBeInTheDocument();
    expect(screen.getAllByText(/^pass$/).length).toBeGreaterThan(0);
  });

  it("renders the tape, spec and seal identities", async () => {
    render(<PnlPanel />);
    expect(
      (await screen.findAllByText("b466046c4a660414c818aae4830e08e6517025d83c0241578f64b76fd6972a5d")).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getAllByText("75e2ac1f9f3651cab28a68251255fdc5be400bf1b4360e103781e7935cb1de16").length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByText("FROZEN_v3").length).toBeGreaterThan(0);
    expect(screen.getByText("Holdout seal")).toBeInTheDocument();
    expect(screen.getAllByText(/never_used/).length).toBeGreaterThan(0);
  });

  it("renders the measured tape boundary at the holdout", async () => {
    render(<PnlPanel />);
    expect(await screen.findByText("Holdout boundary")).toBeInTheDocument();
    expect(
      screen.getByText(
        "25858 entries excluded at/after the holdout; 0 loaded rows reach it",
      ),
    ).toBeInTheDocument();
  });

  it("renders the six books in the record's own order", async () => {
    render(<PnlPanel />);
    const heading = await screen.findByText("The books — PNL, drawdown, turnover and positions");
    const section = heading.closest("section") as HTMLElement;
    const rows = within(section).getAllByRole("row");
    const names = ["trend", "xsmom", "carry", "venue_benchmark", "btc_buy_and_hold", "cash"];
    names.forEach((name, index) => {
      expect(within(rows[index + 1] as HTMLElement).getByText(name)).toBeInTheDocument();
    });
  });

  it("charts the record's daily net-return series with the record's provenance", async () => {
    render(<PnlPanel />);
    expect(await screen.findByText("Daily net account returns")).toBeInTheDocument();
    expect(screen.getAllByText(/books\.<name>\.daily\[\]\.net_return/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("trend").length).toBeGreaterThan(0);
    expect(screen.getAllByText("xsmom").length).toBeGreaterThan(0);
  });

  it("shows the cash cross-check as exactly zero and explains it", async () => {
    render(<PnlPanel />);
    const heading = await screen.findByText("Cross-check against reports/pb5/baselines.json");
    const section = heading.closest("section") as HTMLElement;
    expect(within(section).getAllByText("exactly zero").length).toBeGreaterThan(0);
    expect(within(section).getByText(/constant-cash account holds no position/)).toBeInTheDocument();
  });

  it("states the BTC comparator as not day-comparable, never as a zero difference", async () => {
    render(<PnlPanel />);
    const heading = await screen.findByText("Cross-check against reports/pb5/baselines.json");
    const section = heading.closest("section") as HTMLElement;
    expect(within(section).getAllByText("not compared").length).toBeGreaterThan(0);
    expect(within(section).getAllByText("not day-comparable").length).toBeGreaterThan(0);
    expect(within(section).getByText(/full-sample two-point return/)).toBeInTheDocument();
    // the frozen full-sample value is context, on a different window
    expect(within(section).getByText(/frozen full-sample value/)).toBeInTheDocument();
  });

  it("renders the detail digest and the sizes the record carries", async () => {
    render(<PnlPanel />);
    expect(await screen.findByText("data/reports/paper/paper_detail.jsonl.gz")).toBeInTheDocument();
    expect(screen.getAllByText("f".repeat(64)).length).toBeGreaterThan(0);
    expect(screen.getByText("100")).toBeInTheDocument();
    expect(screen.getByText("1000")).toBeInTheDocument();
  });

  it("renders the limitations the record carries", async () => {
    render(<PnlPanel />);
    expect(
      await screen.findByText("The evaluated search candidates cannot be replayed."),
    ).toBeInTheDocument();
    expect(screen.getByText("The shortlist is empty.")).toBeInTheDocument();
  });

  it("states the rule set and why the candidates cannot be replayed", async () => {
    render(<PnlPanel />);
    expect(await screen.findByText("aiquant.crypto.baselines.trend")).toBeInTheDocument();
    expect(
      screen.getByText(/only canonical hashes were persisted/),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Persist the canonical DSL source with every attempt in any future search."),
    ).toBeInTheDocument();
  });

  it("never presents an unindexed artifact as verified", async () => {
    interface MutableEntry {
      sha256: string | null;
    }
    const index = (await import("../artifacts/index")).artifactIndex;
    const entry = index.artifacts.paper_pnl as unknown as MutableEntry | undefined;
    if (entry === undefined) throw new Error("the paper_pnl entry must be in the index");
    const saved = entry.sha256;
    entry.sha256 = null;
    try {
      render(<PnlPanel />);
      expect((await screen.findAllByText("not indexed")).length).toBeGreaterThan(0);
      expect(screen.queryByText("digest verified")).toBeNull();
      expect(screen.getAllByText(/paper_run\.json/).length).toBeGreaterThan(0);
    } finally {
      entry.sha256 = saved;
    }
  });
});
