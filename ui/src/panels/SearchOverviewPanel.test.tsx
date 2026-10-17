/**
 * The Search overview panel, minimized.
 *
 * The default view is four essentials and a compact campaign list. The tests assert that the deep
 * blocks are absent from the document until "More detail" is pressed, and that pressing it reveals
 * the funnel, charts, exits and the full table without losing the null-vs-zero discipline.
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

/** The `.tile` that carries this KPI label, even when the label also appears elsewhere. */
function tile(label: string): HTMLElement {
  const match = screen
    .getAllByText(label)
    .map((node) => node.closest(".tile"))
    .find((node): node is HTMLElement => node !== null);
  if (match === undefined) throw new Error(`no tile labelled ${label}`);
  return match;
}

function section(title: string): HTMLElement {
  const node = screen.getByText(title).closest("section");
  if (node === null) throw new Error(`no section titled ${title}`);
  return node as HTMLElement;
}

/** Open the single "More detail" disclosure; return the user for further clicks. */
async function openMoreDetail(): Promise<ReturnType<typeof userEvent.setup>> {
  const user = userEvent.setup();
  const button = await screen.findByRole("button", { name: "More detail" });
  if (button.getAttribute("aria-expanded") !== "true") await user.click(button);
  return user;
}

describe("SearchOverviewPanel - the default essentials", () => {
  it("shows the four big tiles and the compact campaign list", async () => {
    render(<SearchOverviewPanel />);
    expect(await screen.findByText("Unique evaluations")).toBeInTheDocument();

    const campaigns = tile("Campaigns");
    expect(campaigns).toHaveTextContent("2 / 3");
    expect(within(campaigns).getByText("1 in progress")).toBeInTheDocument();

    expect(within(tile("Unique evaluations")).getByText("6")).toBeInTheDocument();
    expect(within(tile("Promotions")).getByText("0")).toBeInTheDocument();
    expect(within(tile("Model cost")).getByText("0.05")).toBeInTheDocument();

    // A partial-coverage sum states its coverage in one line.
    expect(within(tile("Model cost")).getByText("over 1 of 2 records that state it")).toBeInTheDocument();

    // The compact list: id, status, unique evals, model cost, stop/promotion.
    expect(screen.getByText("P1-REAL-0003")).toBeInTheDocument();
    expect(screen.getByText("P1-REAL-0007")).toBeInTheDocument();
    expect(screen.getByText("budget_reached")).toBeInTheDocument();
    expect(screen.getAllByText("0.05").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("0 promotions").length).toBeGreaterThanOrEqual(1);
  });

  it("keeps the funnel, charts, exits and full table out of the default document", async () => {
    render(<SearchOverviewPanel />);
    expect(await screen.findByText("Unique evaluations")).toBeInTheDocument();

    expect(screen.queryByText("Funnel")).not.toBeInTheDocument();
    expect(screen.queryByText("Cumulative unique evaluations")).not.toBeInTheDocument();
    expect(screen.queryByText("Exits by stage")).not.toBeInTheDocument();
    expect(screen.queryByText("Totals and averages")).not.toBeInTheDocument();
    // The full table's columns are not in the compact view.
    expect(screen.queryByText("rounds")).not.toBeInTheDocument();
    expect(screen.queryByText("seconds (s)")).not.toBeInTheDocument();

    const toggle = screen.getByRole("button", { name: "More detail" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
  });

  it("reveals the deep blocks when More detail is pressed", async () => {
    render(<SearchOverviewPanel />);
    await screen.findByText("Unique evaluations");
    await openMoreDetail();

    expect(screen.getByRole("button", { name: "More detail" }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("Totals and averages")).toBeInTheDocument();
    expect(screen.getByText("Funnel")).toBeInTheDocument();
    expect(screen.getByText("Cumulative unique evaluations")).toBeInTheDocument();
    expect(screen.getByText("Cumulative model cost")).toBeInTheDocument();
    expect(screen.getByText("Exits by stage")).toBeInTheDocument();
    expect(within(section("Per campaign")).getByText("rounds")).toBeInTheDocument();
    expect(within(section("Per campaign")).getByText("proposals")).toBeInTheDocument();
    expect(within(section("Per campaign")).getByText("seconds (s)")).toBeInTheDocument();
  });
});

describe("SearchOverviewPanel - the deep blocks", () => {
  it("draws the funnel with the funnel's own counts, in the service's order", async () => {
    render(<SearchOverviewPanel />);
    await screen.findByText("Unique evaluations");
    await openMoreDetail();
    const scope = within(section("Funnel"));
    const stages = ["proposals", "admitted", "evaluated", "cost-screen survivors", "primary arrivals", "promotions"];
    for (const [index, stage] of stages.entries()) {
      const row = scope.getByText(stage).closest(".funnel__row");
      expect(row).not.toBeNull();
      const expected = ["6", "3", "6", "2", "0", "0"][index] as string;
      expect(within(row as HTMLElement).getByText(expected)).toBeInTheDocument();
    }
  });

  it("renders the full per-campaign table with the service's values", async () => {
    render(<SearchOverviewPanel />);
    await screen.findByText("Unique evaluations");
    await openMoreDetail();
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
    await screen.findByText("Unique evaluations");
    await openMoreDetail();
    expect(screen.getByText("Cumulative unique evaluations, by campaign")).toBeInTheDocument();
    expect(screen.getAllByText("unique evaluations").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/each point is the running sum of the service's per-campaign values/)).toBeInTheDocument();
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
    await screen.findByText("Unique evaluations");
    await openMoreDetail();
    expect(screen.getByText("Cumulative model cost, by campaign")).toBeInTheDocument();
    expect(screen.getAllByText("model cost (USD)").length).toBeGreaterThanOrEqual(1);
  });

  it("sorts the full table from a header click, with nulls last", async () => {
    render(<SearchOverviewPanel />);
    await screen.findByText("Unique evaluations");
    const user = await openMoreDetail();
    const table = within(section("Per campaign")).getByRole("table");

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
  it("shows a null essential's reason and the records that lack it, never a zero", async () => {
    serveConsole({ "/p2overview": P2_OVERVIEW_NULLS });
    render(<SearchOverviewPanel />);
    expect(await screen.findByText("Unique evaluations")).toBeInTheDocument();

    const evaluations = tile("Unique evaluations");
    expect(within(evaluations).getAllByText(/not stated/).length).toBeGreaterThanOrEqual(1);
    expect(within(evaluations).getByText(/the record does not state this count/)).toBeInTheDocument();
    expect(within(evaluations).getByText(/not stated by: P1-REAL-0003/)).toBeInTheDocument();
    expect(within(evaluations).queryByText("0")).not.toBeInTheDocument();

    const cost = tile("Model cost");
    expect(within(cost).getByText(/the record states no runtime_cost/)).toBeInTheDocument();
    expect(within(cost).queryByText("0")).not.toBeInTheDocument();
  });

  it("states a null compact-list cell with its reason", async () => {
    serveConsole({ "/p2overview": P2_OVERVIEW_NULLS });
    render(<SearchOverviewPanel />);
    await screen.findByText("Unique evaluations");
    const row = screen.getByText("P1-REAL-0003").closest("tr");
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getAllByText(/not stated/).length).toBeGreaterThanOrEqual(1);
    expect(within(row as HTMLElement).getByText("recorded")).toBeInTheDocument();
  });

  it("states a null funnel row and a null full-table cell with their reasons", async () => {
    serveConsole({ "/p2overview": P2_OVERVIEW_NULLS });
    render(<SearchOverviewPanel />);
    await screen.findByText("Unique evaluations");
    await openMoreDetail();

    const proposalsRow = within(section("Funnel")).getByText("proposals").closest(".funnel__row");
    expect(within(proposalsRow as HTMLElement).getByText(/the record states no proposals/)).toBeInTheDocument();
    expect(within(proposalsRow as HTMLElement).queryByText("0")).not.toBeInTheDocument();

    const table = within(section("Per campaign")).getByRole("table");
    const row = within(table).getByText("P1-REAL-0003").closest("tr");
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getAllByText(/not stated/).length).toBeGreaterThanOrEqual(1);
    expect(within(row as HTMLElement).getAllByText(/the record states no rounds block/).length).toBeGreaterThanOrEqual(1);
  });

  it("does not draw a cumulative line when the first campaign states no value", async () => {
    serveConsole({ "/p2overview": P2_OVERVIEW_NULLS });
    render(<SearchOverviewPanel />);
    await screen.findByText("Unique evaluations");
    await openMoreDetail();
    expect(screen.getAllByText("No cumulative series is drawn").length).toBe(2);
    expect(screen.getAllByText(/The line is not started from a zero/).length).toBe(2);
    expect(screen.getAllByText(/P1-REAL-0003 states no/).length).toBeGreaterThanOrEqual(1);
  });

  it("renders an empty exits map as an empty map, not as zero rows", async () => {
    serveConsole({ "/p2overview": P2_OVERVIEW_NULLS });
    render(<SearchOverviewPanel />);
    await screen.findByText("Unique evaluations");
    await openMoreDetail();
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

  it("renders a partial payload as absent essentials and absent deep sections", async () => {
    const partial: P2OverviewPayload = { as_of_utc: "2026-10-16T14:15:00.000Z" };
    serveConsole({ "/p2overview": partial });
    render(<SearchOverviewPanel />);
    expect(await screen.findByText("Unique evaluations")).toBeInTheDocument();
    expect(within(tile("Campaigns")).getByText(/the record states no campaign counts/)).toBeInTheDocument();
    expect(within(tile("Unique evaluations")).getByText(/the record states no Unique evaluations/)).toBeInTheDocument();
    expect(screen.getByText(/The service states no per-campaign rows/)).toBeInTheDocument();

    await openMoreDetail();
    expect(screen.getByText(/The service states no funnel/)).toBeInTheDocument();
    expect(within(section("Per campaign")).getByText(/The service states no per-campaign rows/)).toBeInTheDocument();
    expect(screen.getAllByText(/No cumulative series is drawn/).length).toBe(2);
    expect(screen.getByText(/The service states no exits-by-stage counts/)).toBeInTheDocument();
  });

  it("renders no rows for an empty per-campaign list", async () => {
    serveConsole({ "/p2overview": { ...P2_OVERVIEW, per_campaign: [] } });
    render(<SearchOverviewPanel />);
    await screen.findByText("Unique evaluations");
    expect(screen.getByText(/The service states an empty per-campaign list/)).toBeInTheDocument();

    await openMoreDetail();
    expect(
      within(section("Per campaign")).getByText(/The service states an empty per-campaign list/),
    ).toBeInTheDocument();
  });
});
