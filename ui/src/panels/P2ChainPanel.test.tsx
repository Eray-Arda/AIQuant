/**
 * The P2 chain panel.
 *
 * Three things get careful treatment here, and they are the panel's whole point:
 *
 *  - **the absent-field rule** — a campaign whose record has not been written says exactly that;
 *    a record with no `rounds` / `reuse` / `workers` / `cache` / `evaluation_failures` / `critic`
 *    block says "the record states no …" rather than showing a zero;
 *  - **`runtime_cost: null`** — a measurement that does not exist, never a measurement of zero;
 *  - **the statistic it refuses** — the union of evaluated canonical hashes is the registry's, and
 *    the panel names the Trials panel as the authority instead of computing one.
 *
 * A campaign's id appears twice on screen (the summary table names every campaign, and each card
 * carries its own heading), so the card is located by its record path, which only that card shows,
 * and the per-campaign claims are asserted within it.
 */
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { serveConsole } from "../test/console-support";
import { P2_CHAIN, P2_CHAIN_ABSENT, P2_CHAIN_BARE, P2_CHAIN_CAMPAIGN } from "../test/console-fixtures";
import { P2ChainPanel } from "./P2ChainPanel";

vi.mock("../console/client", async () => {
  const support = await import("../test/console-support");
  return { readConsoleJson: support.readConsoleJsonMock };
});

beforeEach(() => {
  serveConsole({ "/p2chain": P2_CHAIN });
});

/** The card for one campaign, located by the record path only that campaign's card renders. */
async function cardFor(campaignId: string): Promise<HTMLElement> {
  const path = await screen.findByText(`data/reports/phase1/${campaignId}/record.json`);
  const card = path.closest("section.campaign");
  if (card === null) throw new Error(`no chain card renders ${campaignId}`);
  return card as HTMLElement;
}

describe("P2ChainPanel — the chain", () => {
  it("lists every campaign in the chain, in the order the service sent", async () => {
    render(<P2ChainPanel />);
    expect((await screen.findAllByText("P1-REAL-0001")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("P1-REAL-0003").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("P1-REAL-0007").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/The chain \(3 campaigns\)/)).toBeInTheDocument();
  });

  it("counts the campaigns and the records it read, without inventing a total", async () => {
    render(<P2ChainPanel />);
    await cardFor("P1-REAL-0007");
    const section = screen.getByText(/The chain \(3 campaigns\)/).closest("section");
    expect(section).not.toBeNull();
    const scope = within(section as HTMLElement);
    expect(scope.getByText("campaigns listed")).toBeInTheDocument();
    expect(scope.getByText("records read")).toBeInTheDocument();
    expect(scope.getByText("records not written yet")).toBeInTheDocument();
  });

  it("renders each campaign's exits counted by stage, from the record's own rows", async () => {
    render(<P2ChainPanel />);
    await cardFor("P1-REAL-0007");
    const section = screen.getByText(/Exits, counted by stage/).closest("section");
    expect(section).not.toBeNull();
    const scope = within(section as HTMLElement);
    expect(scope.getByText("evaluation_failed 1 · feasibility_screen 1")).toBeInTheDocument();
    expect(scope.getByText("evaluation_failed 2")).toBeInTheDocument();
    // A campaign with no record states no exits — the cell is not a zero.
    expect(scope.getByText("the record states no exits")).toBeInTheDocument();
  });

  it("states that the evaluated-hash union belongs to the registry, and does not compute one", async () => {
    render(<P2ChainPanel />);
    await cardFor("P1-REAL-0007");
    expect(screen.getByText(/The union of evaluated canonical hashes is not computed here/)).toBeInTheDocument();
    expect(screen.getByText(/the C1 registry: trial_attempt\.canonical_hash/)).toBeInTheDocument();
    expect(screen.getByText(/never the set of the campaign's evaluated specifications/)).toBeInTheDocument();
  });

  it("cites the record's path and digest for the campaign it renders", async () => {
    render(<P2ChainPanel />);
    const card = await cardFor("P1-REAL-0007");
    const scope = within(card);
    expect(scope.getByText(/sha256 aaaaaaaaaaaa…/)).toBeInTheDocument();
    expect(scope.getByText(/14\.2 KiB \/ 14249 B|13\.9 KiB|14\.2 KiB/)).toBeInTheDocument();
  });
});

describe("P2ChainPanel — a campaign record", () => {
  it("renders the identity the record states", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText("2b279448205e4a936533df80aaa6189a621ee353")).toBeInTheDocument();
    expect(scope.getAllByText("real_panel").length).toBeGreaterThanOrEqual(1);
    expect(scope.getByText(/real_discovery/)).toBeInTheDocument();
    expect(scope.getByText("frozen")).toBeInTheDocument();
    expect(scope.getByText("W-RD")).toBeInTheDocument();
    expect(scope.getByText("/repo/data/reports/phase1/P1-REAL-0007/world")).toBeInTheDocument();
    expect(scope.getByText(/specs\/search_spec\.yaml/)).toBeInTheDocument();
  });

  it("shows the promotion counts and the record's own final_decision reason", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText("R_b = 0")).toBeInTheDocument();
    expect(scope.getByText("I_b = 0")).toBeInTheDocument();
    expect(scope.getByText(/final_decision_is_phase_1_only/)).toBeInTheDocument();
  });

  it("shows evaluations beside failures, from the record's evaluation stage row", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText("attempted 2")).toBeInTheDocument();
    expect(scope.getByText("completed 1")).toBeInTheDocument();
    expect(scope.getByText("failed 1")).toBeInTheDocument();
    // The failure rows carry the evidence behind the failed count.
    expect(scope.getByText("P1-REAL-0007-A0003")).toBeInTheDocument();
    expect(scope.getByText(/panel cannot provide the parameter 'cap'/)).toBeInTheDocument();
  });

  it("renders the exits map as the record wrote it, stage and code apart", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText("evaluation_failed:ValueError")).toBeInTheDocument();
    expect(scope.getByText("feasibility_screen:unresolved_terminal_positions")).toBeInTheDocument();
    expect(scope.getAllByText("ValueError").length).toBeGreaterThanOrEqual(1);
  });

  it("renders the rounds block, the stop reason and the per-round rows", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText("Rounds run")).toBeInTheDocument();
    expect(scope.getByText("budget_reached")).toBeInTheDocument();
    expect(scope.getByText("9 / 4 / 5")).toBeInTheDocument();
    expect(scope.getByText(/Per-round rows \(1\)/)).toBeInTheDocument();
    expect(scope.getByText(/hypothesis_ceiling_reached 1/)).toBeInTheDocument();
  });

  it("shows the ceiling's own accounting when a refusal fired", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText("hypothesis ceiling reached")).toBeInTheDocument();
    expect(scope.getByText(/The record states the ceiling/)).toBeInTheDocument();
    expect(scope.getByText(/reconciling exactly/)).toBeInTheDocument();
  });

  it("renders the critic block with its own role and overrides_promotion", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText("propose_stage_filter")).toBeInTheDocument();
    expect(scope.getByText(/overrides_promotion/)).toBeInTheDocument();
    expect(scope.getByText(/= false\. The critic is/)).toBeInTheDocument();
    expect(scope.getByText(/cannot promote \(PD54\)/)).toBeInTheDocument();
    expect(scope.getAllByText("already_represented").length).toBeGreaterThanOrEqual(1);
    expect(scope.getByText(/The board \(2 reviewed proposals\)/)).toBeInTheDocument();
  });

  it("renders the workers and cache blocks verbatim", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText(/fork_pool/)).toBeInTheDocument();
    expect(scope.getByText(/p2panel:v1/)).toBeInTheDocument();
  });
});

describe("P2ChainPanel — the absent-field rule", () => {
  beforeEach(() => {
    serveConsole({ "/p2chain": { ...P2_CHAIN, campaigns: [P2_CHAIN_BARE] } });
  });

  it("says the record states no rounds block, and why a single-round campaign has none", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0003"));
    expect(scope.getByText(/The record states no rounds block/)).toBeInTheDocument();
    expect(scope.getByText(/it exists exactly when the loop is a loop/)).toBeInTheDocument();
    // Never read as "one round".
    expect(scope.queryByText("Rounds run")).not.toBeInTheDocument();
  });

  it("says the record states no reuse block, and that its absence means none was declared", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0003"));
    expect(scope.getByText(/The record states no reuse block/)).toBeInTheDocument();
    expect(scope.getByText(/this campaign declared none — not that it reused nothing/)).toBeInTheDocument();
  });

  it("says the record states no workers, cache, failure rows or critic block", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0003"));
    expect(scope.getByText("the record states no a workers block")).toBeInTheDocument();
    expect(scope.getByText("the record states no a cache block")).toBeInTheDocument();
    // The heading and the exit class survive; only the failure rows are absent.
    expect(scope.getByText("evaluation_failures")).toBeInTheDocument();
    expect(scope.getByText(/The exits map above still names the class of every failure/)).toBeInTheDocument();
    expect(scope.getByText(/The record states no critic block/)).toBeInTheDocument();
  });

  it("says the record states no ceiling-refusal keys, and what their absence means", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0003"));
    expect(scope.getByText(/The record states no ceiling-refusal keys/)).toBeInTheDocument();
    expect(scope.getByText("exactly when a refusal fired")).toBeInTheDocument();
    expect(scope.getByText(/stayed under its declared ceiling/)).toBeInTheDocument();
  });

  it("says a record states no runtime measurement, and that it is not a measurement of zero", async () => {
    serveConsole({ "/p2chain": P2_CHAIN });
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText(/The record states no runtime measurement/)).toBeInTheDocument();
    expect(scope.getByText(/is present and null/)).toBeInTheDocument();
    expect(scope.getByText(/not a measurement of zero/)).toBeInTheDocument();
  });

  it("renders a measured runtime block key by key, a null cell with the record's own reason", async () => {
    serveConsole({
      "/p2chain": {
        ...P2_CHAIN,
        campaigns: [
          {
            ...P2_CHAIN_CAMPAIGN,
            runtime_cost: {
              measured: true,
              campaign_seconds: "1234.500000",
              seconds_per_evaluation: "100.000000",
              memory_peak_mib: null,
              memory_peak_mib_reason: "this_campaign_path_does_not_measure_this_term",
            },
          },
        ],
      },
    });
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText("campaign_seconds")).toBeInTheDocument();
    expect(scope.getByText("1234.500000")).toBeInTheDocument();
    // The null cell names itself AND the record's reason — never a zero.
    expect(scope.getByText(/the record states no memory_peak_mib/)).toBeInTheDocument();
    expect(scope.getByText(/this_campaign_path_does_not_measure_this_term/)).toBeInTheDocument();
    expect(scope.queryByText(/The record states no runtime measurement/)).not.toBeInTheDocument();
  });
});

describe("P2ChainPanel — a campaign whose record is not there", () => {
  it("says not produced yet, and never shows a row of zeros", async () => {
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0001"));
    expect(scope.getByText("Not produced yet")).toBeInTheDocument();
    expect(scope.getByText("record not written yet")).toBeInTheDocument();
    expect(scope.getByText(/A campaign that is still running has a directory and no record yet/)).toBeInTheDocument();
    expect(scope.getByText(/No block is shown as a zero/)).toBeInTheDocument();
    // Not one block of the record is rendered for this campaign.
    expect(scope.queryByText("Rounds run")).not.toBeInTheDocument();
    expect(scope.queryByText("Evaluations")).not.toBeInTheDocument();
    expect(scope.queryByText("Pipeline exits")).not.toBeInTheDocument();
  });

  it("keeps an unparseable record's digest visible while rendering nothing from it", async () => {
    serveConsole({
      "/p2chain": {
        ...P2_CHAIN,
        campaigns: [
          {
            ...P2_CHAIN_CAMPAIGN,
            record_state: "unparseable",
            record_error: "Unexpected token } in JSON at position 2",
          },
        ],
      },
    });
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText("record not parseable")).toBeInTheDocument();
    expect(scope.getByText(/This record is not JSON/)).toBeInTheDocument();
    expect(scope.getByText(/Unexpected token } in JSON at position 2/)).toBeInTheDocument();
    expect(scope.getByText(/sha256 aaaaaaaaaaaa…/)).toBeInTheDocument();
    expect(scope.queryByText("Rounds run")).not.toBeInTheDocument();
  });

  it("surfaces a record that names a different campaign than its directory", async () => {
    serveConsole({
      "/p2chain": {
        ...P2_CHAIN,
        campaigns: [{ ...P2_CHAIN_CAMPAIGN, stated_campaign_id: "P1-REAL-0099", campaign_id_matches_directory: false }],
      },
    });
    render(<P2ChainPanel />);
    const scope = within(await cardFor("P1-REAL-0007"));
    expect(scope.getByText(/This record names a different campaign/)).toBeInTheDocument();
    expect(scope.getByText("P1-REAL-0099")).toBeInTheDocument();
  });
});

describe("P2ChainPanel — the chain root absent", () => {
  it("says the chain root does not exist, and that it is not a chain with zero campaigns", async () => {
    serveConsole({ "/p2chain": P2_CHAIN_ABSENT });
    render(<P2ChainPanel />);
    expect(await screen.findByText("No Phase-1 campaign chain at this path")).toBeInTheDocument();
    expect(screen.getByText(/Looked at data\/reports\/phase1 for directories named P1-REAL-\*/)).toBeInTheDocument();
    expect(screen.getByText(/--chain-root/)).toBeInTheDocument();
    expect(screen.getByText(/not a chain with zero campaigns/)).toBeInTheDocument();
  });

  it("reports the endpoint itself missing rather than an empty chain", async () => {
    serveConsole({});
    render(<P2ChainPanel />);
    expect(await screen.findByText(/The console service does not answer this endpoint/)).toBeInTheDocument();
  });
});
