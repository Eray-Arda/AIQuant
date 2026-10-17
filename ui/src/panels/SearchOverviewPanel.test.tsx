/**
 * The Search overview panel.
 *
 * Four claims get the careful treatment:
 *
 *  - the KPI tiles and tallies render the service's own numbers;
 *  - a null aggregate shows its reason and names the records that lack it, and never a zero;
 *  - the funnel and the table carry the service's counts, with null cells stated;
 *  - the cumulative charts are labelled running sums and stop at the first unstated value.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { serveConsole } from "../test/console-support";
import { P2_OVERVIEW, P2_OVERVIEW_NULLS } from "../test/console-fixtures";
import type { P2OverviewPayload } from "../console/types";
import { SearchOverviewPanel } from "./SearchOverviewPanel";

vi.mock("../console/client", async () => {
  const support = await import("../test/console-support");
  return { readConsoleJson: support.readConsoleJsonMock };
});

beforeEach(() => {
  serveConsole({ "/p2overview": P2_OVERVIEW });
});

/** The `.tile` that carries this KPI label, even when the label also appears in the table. */
function tile(label: string): HTMLElement {
  const match = screen
    .getAllByText(label)
    .map((node) => node.closest(".tile"))
    .find((node): node is HTMLElement => node !== null);
  if (match === undefined) throw new Error(`no tile labelled ${label}`);
  return match;
}

/** The `.tally` that carries this count label. */
function tally(label: string): HTMLElement {
  const match = screen
    .getAllByText(label)
    .map((node) => node.closest(".tally"))
    .find((node): node is HTMLElement => node !== null);
  if (match === undefined) throw new Error(`no tally labelled ${label}`);
  return match;
}

function section(title: string): HTMLElement {
  const node = screen.getByText(title).closest("section");
  if (node === null) throw new Error(`no section titled ${title}`);
  return node as HTMLElement;
}

describe("SearchOverviewPanel - the whole overview", () => {
  it("renders the campaign counts and every KPI with its unit", async () => {
    render(<SearchOverviewPanel />);
    expect(await screen.findByText("Campaigns")).toBeInTheDocument();

    expect(within(tally("campaigns recorded")).getByText("2")).toBeInTheDocument();
    expect(within(tally("campaigns in progress")).getByText("1")).toBeInTheDocument();
    expect(within(tally("campaigns total")).getByText("3")).toBeInTheDocument();

    expect(within(tile("total unique evaluations")).getByText("6")).toBeInTheDocument();
    expect(within(tile("proposals admitted")).getByText("3")).toBeInTheDocument();
    expect(within(tile("primary-test arrivals")).getByText("0")).toBeInTheDocument();
    expect(within(tile("promotions")).getByText("0")).toBeInTheDocument();
    expect(within(tile("model cost sum (USD)")).getByText("0.05")).toBeInTheDocument();
    expect(within(tile("priced upper bound sum (USD)")).getByText("0.1")).toBeInTheDocument();
    expect(within(tile("avg cost per evaluation (USD)")).getByText("0.0083")).toBeInTheDocument();
    expect(within(tile("avg evaluation seconds (s)")).getByText("100.04")).toBeInTheDocument();
    expect(within(tile("reuse rate")).getByText("0.1667")).toBeInTheDocument();

    // A sum over records that do not all state the value names the lacking record.
    expect(within(tile("model cost sum (USD)")).getByText(/records lacking this value: P1-REAL-0003/)).toBeInTheDocument();
  });

  it("draws the funnel with the funnel's own counts, in the service's order", async () => {
    render(<SearchOverviewPanel />);
    await screen.findByText("Campaigns");
    const scope = within(section("Funnel"));
    const stages = ["proposals", "admitted", "evaluated", "cost-screen survivors", "primary arrivals", "promotions"];
    for (const [index, stage] of stages.entries()) {
      const row = scope.getByText(stage).closest(".funnel__row");
      expect(row).not.toBeNull();
      const expected = ["6", "3", "6", "2", "0", "0"][index] as string;
      expect(within(row as HTMLElement).getByText(expected)).toBeInTheDocument();
    }
  });

  it("renders the per-campaign table with the service's values", async () => {
    render(<SearchOverviewPanel />);
    await screen.findByText("Campaigns");
    const table = within(section("Per campaign")).getByRole("table");
    const rows = within(table).getAllByRole("row");
    expect(rows.length).toBe(3); // header + two campaigns
    expect(within(rows[1] as HTMLElement).getByText("P1-REAL-0003")).toBeInTheDocument();
    expect(within(rows[2] as HTMLElement).getByText("P1-REAL-0007")).toBeInTheDocument();
    expect(within(rows[2] as HTMLElement).getByText("budget_reached")).toBeInTheDocument();
    expect(within(rows[2] as HTMLElement).getByText("900.5")).toBeInTheDocument();
    expect(within(rows[2] as HTMLElement).getByText("0.05")).toBeInTheDocument();
  });

  it("draws the cumulative evaluations line and states where the cost line must stop", async () => {
    render(<SearchOverviewPanel />);
    await screen.findByText("Campaigns");
    expect(screen.getByText("Cumulative unique evaluations, by campaign")).toBeInTheDocument();
    expect(screen.getAllByText("unique evaluations").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/each point is the running sum of the service's per-campaign values/)).toBeInTheDocument();
    // P1-REAL-0003 states no model cost, so the cost line cannot start: the panel says why.
    expect(
      within(section("Cumulative model cost")).getByText("No cumulative series is drawn"),
    ).toBeInTheDocument();
    expect(
      within(section("Cumulative model cost")).getByText(/P1-REAL-0003 states no model cost/),
    ).toBeInTheDocument();

    const exits = within(section("Exits by stage")).getByRole("table");
    const compile = within(exits).getByText("compile_refused").closest("tr");
    expect(within(compile as HTMLElement).getByText("1")).toBeInTheDocument();
  });

  it("draws the cumulative cost line when every campaign states a cost", async () => {
    const withCosts: P2OverviewPayload = {
      ...P2_OVERVIEW,
      totals: {
        ...P2_OVERVIEW.totals,
        model_cost: { value: 0.07, records_lacking: [], reason: null },
      },
      per_campaign: (P2_OVERVIEW.per_campaign ?? []).map((row) =>
        row.campaign_id === "P1-REAL-0003" ? { ...row, model_cost: 0.02 } : row,
      ),
    };
    serveConsole({ "/p2overview": withCosts });
    render(<SearchOverviewPanel />);
    await screen.findByText("Campaigns");
    expect(screen.getByText("Cumulative model cost, by campaign")).toBeInTheDocument();
    expect(screen.getAllByText("model cost (USD)").length).toBeGreaterThanOrEqual(1);
  });

  it("sorts the per-campaign table from a header click, with nulls last", async () => {
    render(<SearchOverviewPanel />);
    await screen.findByText("Campaigns");
    const table = within(section("Per campaign")).getByRole("table");
    const user = userEvent.setup();

    const proposalsHeader = within(table).getByRole("columnheader", { name: "proposals" });
    await user.click(within(proposalsHeader).getByRole("button"));
    expect(proposalsHeader.getAttribute("aria-sort")).toBe("ascending");
    expect(within(within(table).getAllByRole("row")[1] as HTMLElement).getByText("P1-REAL-0003")).toBeInTheDocument();

    await user.click(within(proposalsHeader).getByRole("button"));
    expect(proposalsHeader.getAttribute("aria-sort")).toBe("descending");
    expect(within(within(table).getAllByRole("row")[1] as HTMLElement).getByText("P1-REAL-0007")).toBeInTheDocument();
  });
});

describe("SearchOverviewPanel - null aggregates", () => {
  it("shows each null metric's reason and the records that lack it, never a zero", async () => {
    serveConsole({ "/p2overview": P2_OVERVIEW_NULLS });
    render(<SearchOverviewPanel />);
    expect(await screen.findByText("Campaigns")).toBeInTheDocument();

    const evaluations = tile("total unique evaluations");
    expect(within(evaluations).getByText(/not stated/)).toBeInTheDocument();
    expect(within(evaluations).getByText(/the record does not state this count/)).toBeInTheDocument();
    expect(within(evaluations).getByText(/records lacking this value: P1-REAL-0003/)).toBeInTheDocument();
    expect(within(evaluations).queryByText("0")).not.toBeInTheDocument();

    const cost = tile("model cost sum (USD)");
    expect(within(cost).getByText(/the record states no runtime_cost/)).toBeInTheDocument();
    expect(within(cost).queryByText("0")).not.toBeInTheDocument();
  });

  it("states a null funnel row and a null per-campaign cell with their reasons", async () => {
    serveConsole({ "/p2overview": P2_OVERVIEW_NULLS });
    render(<SearchOverviewPanel />);
    await screen.findByText("Campaigns");

    const proposalsRow = within(section("Funnel")).getByText("proposals").closest(".funnel__row");
    expect(within(proposalsRow as HTMLElement).getByText(/the record states no proposals/)).toBeInTheDocument();
    expect(within(proposalsRow as HTMLElement).queryByText("0")).not.toBeInTheDocument();

    const table = within(section("Per campaign")).getByRole("table");
    const row = within(table).getByText("P1-REAL-0003").closest("tr");
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getAllByText(/not stated/).length).toBeGreaterThanOrEqual(1);
    // Both rounds cells repeat the aggregate's own reason.
    expect(within(row as HTMLElement).getAllByText(/the record states no rounds block/).length).toBeGreaterThanOrEqual(1);
    expect(within(row as HTMLElement).getByText("recorded")).toBeInTheDocument();
  });

  it("does not draw a cumulative line when the first campaign states no value", async () => {
    serveConsole({ "/p2overview": P2_OVERVIEW_NULLS });
    render(<SearchOverviewPanel />);
    await screen.findByText("Campaigns");
    expect(screen.getAllByText("No cumulative series is drawn").length).toBe(2);
    expect(screen.getAllByText(/The line is not started from a zero/).length).toBe(2);
    expect(screen.getAllByText(/P1-REAL-0003 states no/).length).toBeGreaterThanOrEqual(1);
  });

  it("renders an empty exits map as an empty map, not as zero rows", async () => {
    serveConsole({ "/p2overview": P2_OVERVIEW_NULLS });
    render(<SearchOverviewPanel />);
    await screen.findByText("Campaigns");
    expect(
      within(section("Exits by stage")).getByText(/an empty map: no proposal left the pipeline/),
    ).toBeInTheDocument();
  });
});

describe("SearchOverviewPanel - absent states", () => {
  it("reports the endpoint itself missing", async () => {
    serveConsole({});
    render(<SearchOverviewPanel />);
    expect(await screen.findByText(/The console service does not answer this endpoint/)).toBeInTheDocument();
  });

  it("renders a partial payload as absent sections rather than zeros", async () => {
    const partial: P2OverviewPayload = { as_of_utc: "2026-10-16T14:15:00.000Z" };
    serveConsole({ "/p2overview": partial });
    render(<SearchOverviewPanel />);
    expect(await screen.findByText("Campaigns")).toBeInTheDocument();
    expect(within(tally("campaigns recorded")).getByText(/the record states no campaigns recorded/)).toBeInTheDocument();
    expect(within(tile("total unique evaluations")).getByText(/the record states no total unique evaluations/)).toBeInTheDocument();
    expect(screen.getByText(/The service states no funnel/)).toBeInTheDocument();
    expect(within(section("Per campaign")).getByText(/The service states no per-campaign rows/)).toBeInTheDocument();
    expect(screen.getAllByText(/No cumulative series is drawn/).length).toBe(2);
    expect(screen.getByText(/The service states no exits-by-stage counts/)).toBeInTheDocument();
  });

  it("renders no rows for an empty per-campaign list", async () => {
    serveConsole({ "/p2overview": { ...P2_OVERVIEW, per_campaign: [] } });
    render(<SearchOverviewPanel />);
    await screen.findByText("Campaigns");
    expect(
      within(section("Per campaign")).getByText(/The service states an empty per-campaign list/),
    ).toBeInTheDocument();
  });
});
