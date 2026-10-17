/**
 * The minimized console navigation.
 *
 * Exactly two top-level groups: Search (Overview, Campaigns) and the collapsed More. The viewer
 * lands on Overview; Campaigns opens the discovery-chain browser; everything else is one More
 * click away. The C6 records panel is labelled "C6 records" so there is only one "Campaigns".
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { serveConsole } from "./test/console-support";
import {
  ACTIVITY_RUNNING,
  P2_CHAIN,
  P2_OVERVIEW,
  TRIALS_CAMPAIGN_EMPTY,
} from "./test/console-fixtures";
import { App } from "./App";

vi.mock("./console/client", async () => {
  const support = await import("./test/console-support");
  return { readConsoleJson: support.readConsoleJsonMock };
});

beforeEach(() => {
  window.location.hash = "";
  serveConsole({
    "/p2overview": P2_OVERVIEW,
    "/p2chain": P2_CHAIN,
    "/trials?campaign=P1-REAL-0001": TRIALS_CAMPAIGN_EMPTY,
    "/activity": ACTIVITY_RUNNING,
  });
});

function nav(): HTMLElement {
  return screen.getByRole("navigation", { name: "Panels" });
}

describe("App - the minimized navigation", () => {
  it("has exactly two groups and lands on Search > Overview", async () => {
    render(<App />);
    const scope = within(nav());

    expect(scope.getByText("Search")).toBeInTheDocument();
    expect(scope.getByText("More")).toBeInTheDocument();
    expect(scope.getByRole("button", { name: "Overview" })).toHaveAttribute("aria-current", "page");
    expect(scope.getByRole("button", { name: "Campaigns" })).toBeInTheDocument();

    // The default panel is the search overview.
    expect(await screen.findByRole("heading", { name: "Search overview" })).toBeInTheDocument();
  });

  it("keeps More collapsed by default", () => {
    render(<App />);
    const scope = within(nav());

    const more = scope.getByRole("button", { name: "More" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    expect(scope.queryByRole("button", { name: "Activity" })).not.toBeInTheDocument();
    expect(scope.queryByRole("button", { name: "Trials" })).not.toBeInTheDocument();
    expect(scope.queryByRole("button", { name: "Findings" })).not.toBeInTheDocument();
    expect(scope.queryByRole("button", { name: "C6 records" })).not.toBeInTheDocument();
    expect(scope.queryByRole("button", { name: "Paper PNL" })).not.toBeInTheDocument();
    expect(scope.queryByRole("button", { name: "Programme" })).not.toBeInTheDocument();
  });

  it("reveals everything else on one More click, with C6 records distinct from Campaigns", async () => {
    render(<App />);
    const scope = within(nav());
    const user = userEvent.setup();
    await user.click(scope.getByRole("button", { name: "More" }));

    expect(scope.getByRole("button", { name: "More" })).toHaveAttribute("aria-expanded", "true");
    for (const label of [
      "Activity",
      "Trials",
      "Findings",
      "C6 records",
      "Paper PNL",
      "Programme",
      "Gate A",
      "WP12 reconciliation",
      "Equity reports",
      "Crypto universe",
      "PB5 baselines",
      "Gate B",
      "Gate C",
    ]) {
      expect(scope.getByRole("button", { name: label })).toBeInTheDocument();
    }
    expect(scope.getByText("Artifacts")).toBeInTheDocument();
    // The Search group's campaign browser is the only button called "Campaigns".
    expect(scope.getAllByRole("button", { name: "Campaigns" })).toHaveLength(1);
  });

  it("opens the campaign browser from Search", async () => {
    render(<App />);
    const user = userEvent.setup();
    await user.click(within(nav()).getByRole("button", { name: "Campaigns" }));

    expect(await screen.findByRole("heading", { name: "Campaign browser - the discovery chain" })).toBeInTheDocument();
    expect(await screen.findByText("3 campaigns")).toBeInTheDocument();
    expect(within(nav()).getByRole("button", { name: "Campaigns" })).toHaveAttribute("aria-current", "page");
  });

  it("opens a More panel, and a hash to a More panel starts with the group open", async () => {
    const { unmount } = render(<App />);
    const user = userEvent.setup();
    await user.click(within(nav()).getByRole("button", { name: "More" }));
    await user.click(within(nav()).getByRole("button", { name: "Activity" }));
    expect(await screen.findByRole("heading", { name: /Activity/ })).toBeInTheDocument();
    unmount();

    window.location.hash = "#/activity";
    render(<App />);
    expect(within(nav()).getByRole("button", { name: "More" })).toHaveAttribute("aria-expanded", "true");
    expect(within(nav()).getByRole("button", { name: "Activity" })).toHaveAttribute("aria-current", "page");
  });
});
