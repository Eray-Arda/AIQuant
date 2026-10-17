/**
 * The P2 chain campaign browser.
 *
 * The tests cover the browser's two sources and its three honesty claims:
 *
 *  - the **campaign list** carries the service's status and, for a recorded campaign, the record's
 *    own budget figures; selecting a campaign switches the detail and reads that campaign's
 *    registry rows;
 *  - an **in-progress campaign** shows the live log tail (or says no log was captured) while its
 *    record is still absent - never a row of zeros;
 *  - a **recorded campaign** shows its identity blocks, families, the [G p.28] card (value or null
 *    reason), each variant's DSL source and the attempts table;
 *  - a campaign that ran before proposal recording landed states that plainly and shows no
 *    invented hypothesis.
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

describe("P2ChainPanel - the campaign list", () => {
  it("lists every campaign with the service's status", async () => {
    render(<P2ChainPanel />);
    const running = await screen.findByRole("button", { name: /P1-REAL-0001/ });
    expect(within(running).getByText("running")).toBeInTheDocument();
    const recorded = screen.getByRole("button", { name: /P1-REAL-0007/ });
    expect(within(recorded).getByText("recorded")).toBeInTheDocument();
    expect(screen.getByText(/The chain \(3 campaigns\)/)).toBeInTheDocument();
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
    expect(within(detail).getByText("2b279448205e4a936533df80aaa6189a621ee353")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "campaign P1-REAL-0001" })).not.toBeInTheDocument();
  });
});

describe("P2ChainPanel - an in-progress campaign", () => {
  it("renders the live log tail with its bytes, mtime and truncation note", async () => {
    render(<P2ChainPanel />);
    const scope = within(await screen.findByRole("region", { name: "campaign P1-REAL-0001" }));
    expect(scope.getByText(/P1-REAL-0001 round 1: 3 proposals drawn/)).toBeInTheDocument();
    expect(scope.getByText(/4,096 bytes/)).toBeInTheDocument();
    expect(scope.getByText(/last written 2026-10-16T14:12:00.000Z/)).toBeInTheDocument();
    expect(scope.getByText(/truncated: the head of the log is not shown/)).toBeInTheDocument();
    // The record has not been written: the browser says so rather than showing zeroed blocks.
    expect(scope.getAllByText("record not written yet").length).toBeGreaterThanOrEqual(1);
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
    // The recording-landed empty state is for campaigns that already ran; it is not claimed here.
    expect(scope.queryByText(/recording landed after it ran/)).not.toBeInTheDocument();
  });
});

describe("P2ChainPanel - a recorded campaign", () => {
  it("renders identity, the record digest and the source line", async () => {
    render(<P2ChainPanel />);
    const scope = within(await selectCampaign("P1-REAL-0007"));
    expect(scope.getByText("2b279448205e4a936533df80aaa6189a621ee353")).toBeInTheDocument();
    expect(scope.getAllByText("real_panel").length).toBeGreaterThanOrEqual(1);
    expect(scope.getAllByText(/real_discovery/).length).toBeGreaterThanOrEqual(1);
    expect(scope.getByText("frozen")).toBeInTheDocument();
    expect(scope.getByText("W-RD")).toBeInTheDocument();
    expect(scope.getByText("/repo/data/reports/phase1/P1-REAL-0007/world")).toBeInTheDocument();
    expect(scope.getByText(/specs\/search_spec\.yaml/)).toBeInTheDocument();
    expect(scope.getByTitle(`record sha256 ${"a".repeat(64)}`)).toBeInTheDocument();
    expect(scope.getByText(/sha256 aaaaaaaaaaaa/)).toBeInTheDocument();
  });

  it("renders budget, rounds, exits, failures, reuse, runtime, critic and promotion", async () => {
    render(<P2ChainPanel />);
    const scope = within(await selectCampaign("P1-REAL-0007"));
    expect(scope.getByText(/hypothesis_proposals = 4/)).toBeInTheDocument();
    expect(scope.getByText(/unique_evaluations_used = 2/)).toBeInTheDocument();
    expect(scope.getByText("Rounds run")).toBeInTheDocument();
    expect(scope.getByText("budget_reached")).toBeInTheDocument();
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
  });

  it("groups hypotheses by family and renders the card value or its null reason", async () => {
    render(<P2ChainPanel />);
    const detail = within(await selectCampaign("P1-REAL-0007"));
    const trend = within(await detail.findByRole("region", { name: "hypothesis H-0007-01" }));
    expect(trend.getByText("trend")).toBeInTheDocument();
    expect(trend.getByText("momentum persists for 30 days")).toBeInTheDocument();
    expect(trend.getByText(/the record states no why the effect might exist \(no_llm_in_0c\)/)).toBeInTheDocument();
    expect(trend.getByText(/the record states no which known factor could explain it \(no_llm_in_0c\)/)).toBeInTheDocument();
    expect(trend.getByText("short-horizon trend continuation")).toBeInTheDocument();
    expect(trend.getByText("positive")).toBeInTheDocument();
    expect(detail.getByRole("region", { name: "hypothesis H-0007-02" })).toBeInTheDocument();
  });

  it("renders each variant's canonical DSL, declared parameters and original proposal", async () => {
    render(<P2ChainPanel />);
    const detail = within(await selectCampaign("P1-REAL-0007"));
    const trend = within(await detail.findByRole("region", { name: "hypothesis H-0007-01" }));
    const sources = trend.getAllByLabelText("canonical_dsl source");
    expect(sources.length).toBe(2);
    expect(sources[0]).toHaveTextContent("strategy: trend_v1");
    expect(trend.getByText(/days = 30/)).toBeInTheDocument();
    expect(trend.getAllByText(/cap = 1\/10/).length).toBe(2);
    expect(trend.getAllByText(/original_proposal \(as recorded, verbatim\)/).length).toBe(2);
    expect(trend.getAllByText("P1-REAL-0007-A0001").length).toBeGreaterThanOrEqual(1);
    expect(trend.getAllByText("P1-REAL-0013-A0001").length).toBeGreaterThanOrEqual(1);
  });

  it("renders the attempts table with attempt, family, outcome, reused-of and created", async () => {
    render(<P2ChainPanel />);
    const detail = within(await selectCampaign("P1-REAL-0007"));
    expect(detail.getByText("Attempts (3)")).toBeInTheDocument();
    expect(detail.getAllByText("P1-REAL-0007-A0003").length).toBeGreaterThanOrEqual(1);
    expect(detail.getAllByText("past_funding_interaction").length).toBeGreaterThanOrEqual(1);
    expect(detail.getAllByText("failed").length).toBeGreaterThanOrEqual(1);
    expect(detail.getByText("2026-10-16T12:02:00.000000Z")).toBeInTheDocument();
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

  it("keeps the absent-block wording for a bare record", async () => {
    render(<P2ChainPanel />);
    const scope = within(await selectCampaign("P1-REAL-0003"));
    expect(scope.getByText(/The record states no rounds block/)).toBeInTheDocument();
    expect(scope.getByText(/The record states no reuse block/)).toBeInTheDocument();
    expect(scope.getByText("the record states no a workers block")).toBeInTheDocument();
    expect(scope.getByText("the record states no a cache block")).toBeInTheDocument();
    expect(scope.getByText(/The record states no critic block/)).toBeInTheDocument();
    expect(scope.getByText(/The record states no ceiling-refusal keys/)).toBeInTheDocument();
  });
});

describe("P2ChainPanel - record and source failure states", () => {
  it("keeps an unparseable record's digest visible while rendering nothing from it", async () => {
    serveConsole({
      "/p2chain": {
        ...CHAIN,
        campaigns: [
          {
            ...P2_CHAIN_CAMPAIGN,
            record_state: "unparseable",
            record_error: "Unexpected token } in JSON at position 2",
          },
        ],
      },
      "/trials?campaign=P1-REAL-0007": TRIALS_CAMPAIGN,
    });
    render(<P2ChainPanel />);
    const scope = within(await screen.findByRole("region", { name: "campaign P1-REAL-0007" }));
    expect(scope.getAllByText("record not parseable").length).toBeGreaterThanOrEqual(1);
    expect(scope.getByText(/This record is not JSON/)).toBeInTheDocument();
    expect(scope.getByText(/Unexpected token } in JSON at position 2/)).toBeInTheDocument();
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
    const scope = within(await screen.findByRole("region", { name: "campaign P1-REAL-0007" }));
    expect(scope.getByText(/This record names a different campaign/)).toBeInTheDocument();
    expect(scope.getByText("P1-REAL-0099")).toBeInTheDocument();
  });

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
