/**
 * The minimized P2 chain campaign browser.
 *
 * The default detail is a status line, four numbers and compact hypothesis rows. The tests assert
 * that the technical blocks and the full hypothesis cards are ABSENT from the document until their
 * disclosure is pressed, and that pressing it reveals the existing honest rendering. They also
 * cover the service's `record_absent` state: a quiet directory is never presented as running.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { serveConsole } from "../test/console-support";
import {
  P2_CHAIN,
  P2_CHAIN_ABSENT,
  P2_CHAIN_BARE,
  P2_CHAIN_CAMPAIGN,
  P2_CHAIN_LOG_TAIL,
  P2_CHAIN_MEASURED_CAMPAIGN,
  P2_CHAIN_RECORD_ABSENT,
  PROMOTED_CANDIDATE,
  TRIALS_CAMPAIGN,
  TRIALS_CAMPAIGN_EMPTY,
} from "../test/console-fixtures";
import type { P2ChainPayload, TrialsPayload } from "../console/types";
import { P2ChainPanel } from "./P2ChainPanel";

vi.mock("../console/client", async () => {
  const support = await import("../test/console-support");
  return { readConsoleJson: support.readConsoleJsonMock };
});

/** The available variant, so a test can spread one campaign without re-typing the payload. */
const CHAIN: Extract<P2ChainPayload, { available: true }> = P2_CHAIN as Extract<P2ChainPayload, { available: true }>;

beforeEach(() => {
  serveConsole({
    "/p2chain": P2_CHAIN,
    "/trials?campaign=P1-REAL-0001": TRIALS_CAMPAIGN_EMPTY,
    "/trials?campaign=P1-REAL-0003": TRIALS_CAMPAIGN_EMPTY,
    "/trials?campaign=P1-REAL-0007": TRIALS_CAMPAIGN,
  });
});

/** Click the campaign in the list and return the detail region it opens. */
async function selectCampaign(campaignId: string): Promise<HTMLElement> {
  const user = userEvent.setup();
  const button = await screen.findByRole("button", { name: new RegExp(campaignId) });
  await user.click(button);
  return await screen.findByRole("region", { name: `campaign ${campaignId}` });
}

/** Open the single Technical detail disclosure. */
async function openTechnical(detail: HTMLElement): Promise<void> {
  const user = userEvent.setup();
  await user.click(within(detail).getByRole("button", { name: "Technical detail" }));
}

/** Expand one hypothesis row by its variant name. */
async function expandHypothesis(detail: HTMLElement, variant: string): Promise<void> {
  const user = userEvent.setup();
  await user.click(within(detail).getByRole("button", { name: new RegExp(variant) }));
}

/** The `.tile` carrying one of the campaign's four numbers. */
function campaignTile(detail: HTMLElement, label: string): HTMLElement {
  const match = within(detail)
    .getAllByText(label)
    .map((node) => node.closest(".tile"))
    .find((node): node is HTMLElement => node !== null);
  if (match === undefined) throw new Error(`no campaign tile labelled ${label}`);
  return match;
}

describe("P2ChainPanel - the campaign list and chain line", () => {
  it("lists every campaign with the service's status", async () => {
    render(<P2ChainPanel />);
    const running = await screen.findByRole("button", { name: /P1-REAL-0001/ });
    expect(within(running).getByText("running")).toBeInTheDocument();
    const recorded = screen.getByRole("button", { name: /P1-REAL-0007/ });
    expect(within(recorded).getByText("recorded")).toBeInTheDocument();
  });

  it("shows a compact chain line and keeps the chain explanation behind Chain summary", async () => {
    render(<P2ChainPanel />);
    expect(await screen.findByText("3 campaigns")).toBeInTheDocument();
    expect(screen.getByText("2 recorded")).toBeInTheDocument();
    expect(screen.getByText("1 without a record")).toBeInTheDocument();
    expect(screen.queryByText(/The union of evaluated canonical hashes is not computed here/)).not.toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Chain summary" }));
    expect(screen.getByText(/data\/reports\/phase1/)).toBeInTheDocument();
    expect(screen.getByText(/The union of evaluated canonical hashes is not computed here/)).toBeInTheDocument();
  });

  it("shows a recorded campaign's own proposals, unique evaluations and cost", async () => {
    render(<P2ChainPanel />);
    const recorded = await screen.findByRole("button", { name: /P1-REAL-0007/ });
    const scope = within(recorded);
    expect(scope.getByText("4 proposals")).toBeInTheDocument();
    expect(scope.getByText("2 unique evals")).toBeInTheDocument();
    // runtime_cost is null on this record: the list says so rather than showing a zero.
    expect(scope.getByText("cost not stated")).toBeInTheDocument();
  });

  it("opens the first campaign in chain order and keeps only that campaign's detail on screen", async () => {
    render(<P2ChainPanel />);
    expect(await screen.findByRole("region", { name: "campaign P1-REAL-0001" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "campaign P1-REAL-0007" })).not.toBeInTheDocument();

    const detail = await selectCampaign("P1-REAL-0007");
    expect(screen.queryByRole("region", { name: "campaign P1-REAL-0001" })).not.toBeInTheDocument();
    expect(within(detail).getByText("budget_reached")).toBeInTheDocument();
  });
});

describe("P2ChainPanel - the default campaign detail", () => {
  it("shows the status line, the four numbers and the compact hypothesis rows", async () => {
    render(<P2ChainPanel />);
    const detail = await selectCampaign("P1-REAL-0007");
    const scope = within(detail);

    expect(scope.getByText("recorded")).toBeInTheDocument();
    expect(scope.getAllByText("budget_reached").length).toBeGreaterThanOrEqual(1);
    expect(within(campaignTile(detail, "Unique evals")).getByText("2")).toBeInTheDocument();
    expect(within(campaignTile(detail, "Proposals")).getByText("4")).toBeInTheDocument();
    expect(within(campaignTile(detail, "Campaign seconds")).getByText(/the record states no a campaign duration/)).toBeInTheDocument();
    expect(within(campaignTile(detail, "Model cost")).getByText(/the record states no a model cost/)).toBeInTheDocument();

    expect(scope.getAllByText("trend").length).toBeGreaterThanOrEqual(1);
    expect(scope.getByRole("button", { name: /trend_30/ })).toBeInTheDocument();
    expect(scope.getByRole("button", { name: /trend_60/ })).toBeInTheDocument();
    expect(scope.getByRole("button", { name: /funding_reversal_7/ })).toBeInTheDocument();
    expect(scope.getAllByText(/score: rank\(momentum/).length).toBe(3);

    expect(scope.getByRole("button", { name: "Technical detail" }).getAttribute("aria-expanded")).toBe("false");
  });

  it("keeps every technical block and the full card out of the default document", async () => {
    render(<P2ChainPanel />);
    const scope = within(await selectCampaign("P1-REAL-0007"));

    expect(scope.queryByText("Code commit")).not.toBeInTheDocument();
    expect(scope.queryByText("Budget")).not.toBeInTheDocument();
    expect(scope.queryByText("Rounds run")).not.toBeInTheDocument();
    expect(scope.queryByText("Pipeline exits")).not.toBeInTheDocument();
    expect(scope.queryByText("Failed evaluations")).not.toBeInTheDocument();
    expect(scope.queryByText("Evaluation reuse")).not.toBeInTheDocument();
    expect(scope.queryByText("Runtime and cost")).not.toBeInTheDocument();
    expect(scope.queryByText(/The critic block/)).not.toBeInTheDocument();
    expect(scope.queryByText("Promotion")).not.toBeInTheDocument();
    expect(scope.queryByText(/Attempts \(/)).not.toBeInTheDocument();

    // The card and the DSL source are inside the collapsed hypothesis rows.
    expect(scope.queryByText("momentum persists for 30 days")).not.toBeInTheDocument();
    expect(scope.queryByLabelText("canonical_dsl source")).not.toBeInTheDocument();
    expect(scope.queryByText("the record states no why the effect might exist (no_llm_in_0c)")).not.toBeInTheDocument();
  });

  it("shows measured runtime numbers when the record states them", async () => {
    serveConsole({
      "/p2chain": { ...CHAIN, campaigns: [P2_CHAIN_MEASURED_CAMPAIGN] },
      "/trials?campaign=P1-REAL-0007": TRIALS_CAMPAIGN,
    });
    render(<P2ChainPanel />);
    const detail = await screen.findByRole("region", { name: "campaign P1-REAL-0007" });
    expect(within(campaignTile(detail, "Unique evals")).getByText("2")).toBeInTheDocument();
    expect(within(campaignTile(detail, "Proposals")).getByText("4")).toBeInTheDocument();
    expect(within(campaignTile(detail, "Campaign seconds")).getByText("900.5")).toBeInTheDocument();
    expect(within(campaignTile(detail, "Model cost")).getByText("0.05")).toBeInTheDocument();
  });
});

describe("P2ChainPanel - Technical detail", () => {
  it("reveals identity, budget, rounds, exits, failures, reuse, runtime, critic, promotion and attempts", async () => {
    render(<P2ChainPanel />);
    const detail = await selectCampaign("P1-REAL-0007");
    await openTechnical(detail);
    const scope = within(detail);

    expect(within(detail).getByRole("button", { name: "Technical detail" }).getAttribute("aria-expanded")).toBe("true");
    expect(scope.getByText("2b279448205e4a936533df80aaa6189a621ee353")).toBeInTheDocument();
    expect(scope.getAllByText("real_panel").length).toBeGreaterThanOrEqual(1);
    expect(scope.getAllByText(/real_discovery/).length).toBeGreaterThanOrEqual(1);
    expect(scope.getByText("W-RD")).toBeInTheDocument();
    expect(scope.getByTitle(`record sha256 ${"a".repeat(64)}`)).toBeInTheDocument();
    expect(scope.getByText(/sha256 aaaaaaaaaaaa/)).toBeInTheDocument();

    expect(scope.getByText(/hypothesis_proposals = 4/)).toBeInTheDocument();
    expect(scope.getByText(/unique_evaluations_used = 2/)).toBeInTheDocument();
    expect(scope.getByText("Rounds run")).toBeInTheDocument();
    expect(scope.getByText("9 / 4 / 5")).toBeInTheDocument();
    expect(scope.getByText(/Per-round rows \(1\)/)).toBeInTheDocument();
    expect(scope.getByText("hypothesis ceiling reached")).toBeInTheDocument();
    expect(scope.getByText("Pipeline exits")).toBeInTheDocument();
    expect(scope.getByText("evaluation_failed:ValueError")).toBeInTheDocument();
    expect(scope.getByText(/panel cannot provide the parameter 'cap'/)).toBeInTheDocument();
    expect(scope.getByText(/The record states no reuse block/)).toBeInTheDocument();
    expect(scope.getByText(/The record states no runtime measurement/)).toBeInTheDocument();
    expect(scope.getByText(/propose_stage_filter/)).toBeInTheDocument();
    expect(scope.getByText(/cannot promote \(PD54\)/)).toBeInTheDocument();
    expect(scope.getAllByText("already_represented").length).toBeGreaterThanOrEqual(1);
    expect(scope.getByText("R_b = 0")).toBeInTheDocument();
    expect(scope.getByText("I_b = 0")).toBeInTheDocument();
    expect(scope.getByText(/final_decision_is_phase_1_only/)).toBeInTheDocument();
    expect(scope.getByText("Attempts (3)")).toBeInTheDocument();
    expect(scope.getByText("2026-10-16T12:02:00.000000Z")).toBeInTheDocument();
  });

  it("keeps an unparseable record's digest visible while rendering nothing from it", async () => {
    serveConsole({
      "/p2chain": {
        ...CHAIN,
        campaigns: [
          {
            ...P2_CHAIN_CAMPAIGN,
            status: "record_unparseable",
            status_reason: "Unexpected token } in JSON at position 2",
            record_state: "unparseable",
            record_error: "Unexpected token } in JSON at position 2",
          },
        ],
      },
      "/trials?campaign=P1-REAL-0007": TRIALS_CAMPAIGN,
    });
    render(<P2ChainPanel />);
    const detail = await screen.findByRole("region", { name: "campaign P1-REAL-0007" });
    expect(within(detail).getByText("record unparseable")).toBeInTheDocument();
    expect(within(detail).getByText(/Unexpected token } in JSON at position 2/)).toBeInTheDocument();

    await openTechnical(detail);
    const scope = within(detail);
    expect(scope.getByText(/This record is not JSON/)).toBeInTheDocument();
    expect(scope.getByText(/sha256 aaaaaaaaaaaa/)).toBeInTheDocument();
    expect(scope.queryByText("Rounds run")).not.toBeInTheDocument();
  });

  it("surfaces a record that names a different campaign than its directory", async () => {
    serveConsole({
      "/p2chain": {
        ...CHAIN,
        campaigns: [{ ...P2_CHAIN_CAMPAIGN, stated_campaign_id: "P1-REAL-0099", campaign_id_matches_directory: false }],
      },
      "/trials?campaign=P1-REAL-0007": TRIALS_CAMPAIGN,
    });
    render(<P2ChainPanel />);
    const detail = await screen.findByRole("region", { name: "campaign P1-REAL-0007" });
    expect(within(detail).queryByText(/This record names a different campaign/)).not.toBeInTheDocument();
    await openTechnical(detail);
    expect(within(detail).getByText(/This record names a different campaign/)).toBeInTheDocument();
    expect(within(detail).getByText("P1-REAL-0099")).toBeInTheDocument();
  });

  it("keeps the absent-block wording for a bare record", async () => {
    render(<P2ChainPanel />);
    const detail = await selectCampaign("P1-REAL-0003");
    await openTechnical(detail);
    const scope = within(detail);
    expect(scope.getByText(/The record states no rounds block/)).toBeInTheDocument();
    expect(scope.getByText(/The record states no reuse block/)).toBeInTheDocument();
    expect(scope.getByText("the record states no a workers block")).toBeInTheDocument();
    expect(scope.getByText("the record states no a cache block")).toBeInTheDocument();
    expect(scope.getByText(/The record states no critic block/)).toBeInTheDocument();
    expect(scope.getByText(/The record states no ceiling-refusal keys/)).toBeInTheDocument();
  });
});

describe("P2ChainPanel - hypothesis rows", () => {
  it("expands one row to the seven-field card, declared parameters and DSL source", async () => {
    render(<P2ChainPanel />);
    const detail = await selectCampaign("P1-REAL-0007");
    await expandHypothesis(detail, "trend_30");
    const scope = within(detail);

    expect(scope.getByText("momentum persists for 30 days")).toBeInTheDocument();
    expect(scope.getByText(/the record states no why the effect might exist \(no_llm_in_0c\)/)).toBeInTheDocument();
    expect(scope.getByText(/the record states no which known factor could explain it \(no_llm_in_0c\)/)).toBeInTheDocument();
    expect(scope.getByText("short-horizon trend continuation")).toBeInTheDocument();
    expect(scope.getByText("positive")).toBeInTheDocument();
    expect(scope.getByText(/days = 30/)).toBeInTheDocument();
    expect(scope.getByText(/cap = 1\/10/)).toBeInTheDocument();
    const source = scope.getByLabelText("canonical_dsl source");
    expect(source).toHaveTextContent("strategy: trend_30");
    expect(scope.getByText(/original_proposal \(as recorded, verbatim\)/)).toBeInTheDocument();
    expect(scope.getAllByText("P1-REAL-0007-A0001").length).toBeGreaterThanOrEqual(1);
  });

  it("expands rows independently, with their own variant sources and reuse links", async () => {
    render(<P2ChainPanel />);
    const detail = await selectCampaign("P1-REAL-0007");
    await expandHypothesis(detail, "trend_60");
    let scope = within(detail);
    expect(scope.getByText("momentum persists for 60 days")).toBeInTheDocument();
    expect(scope.getByLabelText("canonical_dsl source")).toHaveTextContent("strategy: trend_60");
    expect(scope.getAllByText("P1-REAL-0013-A0001").length).toBeGreaterThanOrEqual(1);
    // The first trend row was not expanded, so its card value stays out of the document.
    expect(scope.queryByText("momentum persists for 30 days")).not.toBeInTheDocument();

    await expandHypothesis(detail, "funding_reversal_7");
    scope = within(detail);
    expect(scope.getByText("a funding extreme reverses")).toBeInTheDocument();
    const fundingRow = scope.getByRole("button", { name: /funding_reversal_7/ }).closest(".hypothesis-row");
    expect(fundingRow).not.toBeNull();
    expect(within(fundingRow as HTMLElement).getByLabelText("canonical_dsl source")).toHaveTextContent(
      "strategy: funding_reversal_7",
    );
  });
});

describe("P2ChainPanel - live and record-absent campaigns", () => {
  it("renders the live log tail for a running campaign", async () => {
    render(<P2ChainPanel />);
    const scope = within(await screen.findByRole("region", { name: "campaign P1-REAL-0001" }));
    expect(scope.getAllByText("running").length).toBeGreaterThanOrEqual(1);
    expect(scope.getByText(/P1-REAL-0001 round 1: 3 proposals drawn/)).toBeInTheDocument();
    expect(scope.getByText(/4,096 bytes/)).toBeInTheDocument();
    expect(scope.getByText(/last written 2026-10-16T14:12:00.000Z/)).toBeInTheDocument();
    expect(scope.getByText(/truncated: the head of the log is not shown/)).toBeInTheDocument();
    // The record has not been written: the only record-shaped evidence is behind Technical detail.
    expect(scope.queryByText("Rounds run")).not.toBeInTheDocument();
  });

  it("says no log was captured when the service has no tail, and repeats its reason", async () => {
    serveConsole({
      "/p2chain": {
        ...CHAIN,
        campaigns: [{ ...CHAIN.campaigns[0]!, log_tail: null, log_tail_reason: "run.log does not exist yet" }],
      },
      "/trials?campaign=P1-REAL-0001": TRIALS_CAMPAIGN_EMPTY,
    });
    render(<P2ChainPanel />);
    const scope = within(await screen.findByRole("region", { name: "campaign P1-REAL-0001" }));
    expect(scope.getByText(/no log captured for this run/)).toBeInTheDocument();
    expect(scope.getByText(/run.log does not exist yet/)).toBeInTheDocument();
  });

  it("says no proposal is recorded yet, and that the next round will appear on a later poll", async () => {
    render(<P2ChainPanel />);
    const scope = within(await screen.findByRole("region", { name: "campaign P1-REAL-0001" }));
    expect(await scope.findByText("No proposal is recorded yet")).toBeInTheDocument();
    expect(scope.getByText(/Proposals recorded from the next round appear here on a later poll/)).toBeInTheDocument();
    expect(scope.queryByText(/recording landed after it ran/)).not.toBeInTheDocument();
  });

  it("presents a quiet recordless campaign as record absent, never as running", async () => {
    serveConsole({
      "/p2chain": P2_CHAIN_RECORD_ABSENT,
      "/trials?campaign=P1-REAL-0002": TRIALS_CAMPAIGN_EMPTY,
    });
    render(<P2ChainPanel />);
    const detail = await screen.findByRole("region", { name: "campaign P1-REAL-0002" });
    const scope = within(detail);
    expect(scope.getByText("record absent")).toBeInTheDocument();
    expect(scope.getByText(/nothing in it changed within the last 15 minutes/)).toBeInTheDocument();
    expect(scope.queryByText("running")).not.toBeInTheDocument();
    expect(scope.queryByText(/Run log/)).not.toBeInTheDocument();
    expect(within(campaignTile(detail, "Unique evals")).getByText(/the record states no a unique-evaluation count/)).toBeInTheDocument();

    await openTechnical(detail);
    expect(within(detail).getByText("Not produced yet")).toBeInTheDocument();
  });
});

describe("P2ChainPanel - a campaign that ran before proposal recording landed", () => {
  it("states the recording sentence and shows no hypothesis or DSL source", async () => {
    render(<P2ChainPanel />);
    const scope = within(await selectCampaign("P1-REAL-0003"));
    const sentence = `the proposal text was not recorded for this campaign ${String.fromCharCode(0x2014)} recording landed after it ran`;
    expect(await scope.findByText(sentence)).toBeInTheDocument();
    expect(scope.getByText(/recording landed after it ran/)).toBeInTheDocument();
    expect(scope.getByText(/Nothing is reconstructed from the families, the run log or the campaign record/)).toBeInTheDocument();
    expect(scope.queryByLabelText("canonical_dsl source")).not.toBeInTheDocument();
  });
});

describe("P2ChainPanel - record and source failure states", () => {
  it("withholds candidate rows that name another campaign", async () => {
    serveConsole({
      "/p2chain": P2_CHAIN,
      "/trials?campaign=P1-REAL-0007": {
        ...TRIALS_CAMPAIGN,
        campaign_filter: { campaign: "P1-REAL-0007", applied: true, candidates: 1 },
        candidates: [PROMOTED_CANDIDATE],
      } satisfies TrialsPayload,
    });
    render(<P2ChainPanel />);
    const scope = within(await selectCampaign("P1-REAL-0007"));
    expect(await scope.findByText(/1 candidate row names another campaign/)).toBeInTheDocument();
    expect(await scope.findByText(/the proposal text was not recorded for this campaign/)).toBeInTheDocument();
  });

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

  it("reports the campaign-filtered trials endpoint missing", async () => {
    serveConsole({ "/p2chain": P2_CHAIN });
    render(<P2ChainPanel />);
    const scope = within(await selectCampaign("P1-REAL-0007"));
    expect(await scope.findByText(/does not answer the campaign-filtered trials endpoint/)).toBeInTheDocument();
    expect(scope.getByText(/\/console\/trials\?campaign=P1-REAL-0007/)).toBeInTheDocument();
  });
});

describe("P2ChainPanel - the fixtures the browser reads", () => {
  it("keeps the in-progress log fixture bounded and the bare campaign free of record blocks", () => {
    expect(P2_CHAIN_LOG_TAIL.truncated).toBe(true);
    expect(P2_CHAIN_BARE.rounds).toBeNull();
    expect(P2_CHAIN_BARE.reuse).toBeNull();
  });
});
