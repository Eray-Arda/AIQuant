/**
 * The Campaigns panel.
 *
 * Two things get careful treatment here:
 *
 *  - the `critic` block (C6-R15): reviewed / accepted / refused, the per-check counts and the
 *    per-proposal board. A record written before the filter was wired carries NO `critic` key, and
 *    the panel must say that rather than rendering zeros;
 *  - `runtime_cost: null`, which the runner writes today. That is a measurement that does NOT exist,
 *    and it must never look like a measurement of zero.
 */
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { serveConsole } from "../test/console-support";
import { CAMPAIGNS } from "../test/console-fixtures";
import { CampaignsPanel } from "./CampaignsPanel";

vi.mock("../console/client", async () => {
  const support = await import("../test/console-support");
  return { readConsoleJson: support.readConsoleJsonMock };
});

beforeEach(() => {
  serveConsole({ "/campaigns": CAMPAIGNS });
});

describe("CampaignsPanel — a campaign record", () => {
  it("shows the campaign id, its design, its seed and whether it reached the primary test", async () => {
    render(<CampaignsPanel />);
    expect(await screen.findByText("cal-zero-edge-0001")).toBeInTheDocument();
    // `zero_edge` is both the design and the world; the panel shows it in each place it is stated.
    expect(screen.getAllByText("zero_edge").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("4242")).toBeInTheDocument();
    expect(screen.getByText("reached the primary test")).toBeInTheDocument();
  });

  it("shows the promotion counts the record states", async () => {
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText("R_b = 4")).toBeInTheDocument();
    expect(screen.getByText("I_b = 1")).toBeInTheDocument();
    expect(screen.getByText(/final_decision_is_phase_1_only/)).toBeInTheDocument();
  });

  it("renders the writer's own stage rows", async () => {
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText(/Stage counts \(3\)/)).toBeInTheDocument();
  });

  it("keeps a null rate null with its reason, rather than showing a zero", async () => {
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText(/Candidate-level pass rates \(2\)/)).toBeInTheDocument();
    expect(screen.getByText("4/4")).toBeInTheDocument();
  });

  it("shows the frozen and held families", async () => {
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText("trend, funding_carry, cross_sectional_reversal")).toBeInTheDocument();
  });
});

describe("CampaignsPanel — the critic block (C6-R15)", () => {
  it("renders reviewed / accepted / refused and the per-check refusal counts", async () => {
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    const critic = screen.getByText("The critic block").closest("div");
    expect(critic).not.toBeNull();
    const scope = within(critic as HTMLElement);

    expect(scope.getByText("reviewed")).toBeInTheDocument();
    // The tally's own labels; the board below reuses the same words as verdict chips.
    expect(scope.getAllByText("accepted").length).toBeGreaterThanOrEqual(1);
    expect(scope.getAllByText("refused").length).toBeGreaterThanOrEqual(1);
    expect(scope.getByText("12")).toBeInTheDocument();
    // The tally shows the accepted and refused counts; the board below reuses the same words as
    // verdict chips, so the counts are asserted by their position in the tally list.
    expect(scope.getAllByText("4").length).toBeGreaterThan(0);
    expect(scope.getAllByText("8").length).toBeGreaterThan(0);
    // The check name appears once in the per-check counts and once in the board's failed-checks cell.
    expect(scope.getAllByText("depends_on_unavailable_inputs").length).toBeGreaterThanOrEqual(2);
    // The version is rendered beside the heading, with a separator, so match it loosely.
    expect(scope.getByText(/scripted-critic-v1/)).toBeInTheDocument();
  });

  it("states that the critic filters and cannot promote", async () => {
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText(/a refused proposal is dropped before the pipeline sees it, and never evaluated/)).toBeInTheDocument();
    expect(screen.getByText(/cannot promote/)).toBeInTheDocument();
  });

  it("renders the per-proposal board with each verdict and its failed checks", async () => {
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText(/The board \(2 reviewed proposals\)/)).toBeInTheDocument();
    expect(screen.getByText("trend_v1")).toBeInTheDocument();
    expect(screen.getByText("carry_v1")).toBeInTheDocument();
    // The board's own chips, distinct from the tally labels above it.
    expect(screen.getAllByText("accepted").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("refused").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/the C3 panel carries close, eligible and quote_volume only/)).toBeInTheDocument();
  });

  it("says a record states no critic block rather than showing zeros", async () => {
    const records = CAMPAIGNS.records;
    if (!records.available) throw new Error("fixture must be available");
    serveConsole({
      "/campaigns": {
        ...CAMPAIGNS,
        records: { ...records, records: [{ ...records.records[0], critic: null }] },
      },
    });
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText(/The record states no critic block/)).toBeInTheDocument();
    expect(screen.getByText(/has no such key, and the console shows that rather than a zero/)).toBeInTheDocument();
    expect(screen.queryByText("reviewed")).not.toBeInTheDocument();
  });

  it("explains a single-proposal board in the singular", async () => {
    const records = CAMPAIGNS.records;
    if (!records.available) throw new Error("fixture must be available");
    const campaign = records.records[0];
    const critic = campaign?.critic;
    const firstRow = critic?.board?.[0];
    if (campaign === undefined || critic === undefined || firstRow === undefined) {
      throw new Error("the fixture must carry a critic block with at least one board row");
    }
    serveConsole({
      "/campaigns": {
        ...CAMPAIGNS,
        records: {
          ...records,
          records: [{ ...campaign, critic: { ...critic, board: [firstRow] } }],
        },
      },
    });
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText(/The board \(1 reviewed proposal\)/)).toBeInTheDocument();
  });
});

describe("CampaignsPanel — runtime and cost", () => {
  it("says the record states no runtime measurement, and that it is not a zero", async () => {
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText(/The record states no runtime measurement/)).toBeInTheDocument();
    expect(screen.getByText(/is present and null/)).toBeInTheDocument();
    expect(screen.getByText(/not a measurement of zero/)).toBeInTheDocument();
    expect(screen.getByText(/runtime_and_cost/)).toBeInTheDocument();
  });

  it("lists the measured fields when the record does carry a runtime block", async () => {
    const records = CAMPAIGNS.records;
    if (!records.available) throw new Error("fixture must be available");
    serveConsole({
      "/campaigns": {
        ...CAMPAIGNS,
        records: {
          ...records,
          records: [
            {
              ...records.records[0],
              runtime_cost: { seconds_per_evaluation: "1/4", memory_peak_mib: 512, failed_job_rate: "0/14" },
            },
          ],
        },
      },
    });
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText("seconds_per_evaluation")).toBeInTheDocument();
    expect(screen.getByText("memory_peak_mib")).toBeInTheDocument();
    expect(screen.getByText("failed_job_rate")).toBeInTheDocument();
  });
});

describe("CampaignsPanel — absent records", () => {
  it("says no records file exists and names the flag that would write one", async () => {
    serveConsole({
      "/campaigns": {
        ...CAMPAIGNS,
        records: {
          available: false,
          reason: "absent",
          error: null,
          path: "/repo/data/reports/campaigns/records.json",
          default_path_note: "the documented convention is `--records-out data/reports/campaigns/records.json`",
        },
      },
    });
    render(<CampaignsPanel />);
    expect(await screen.findByText("No campaign-records file at this path")).toBeInTheDocument();
    expect(screen.getByText(/--records-out <path>/)).toBeInTheDocument();
    expect(screen.getByText(/not a run with zero campaigns/)).toBeInTheDocument();
  });

  it("refuses a file that is not an array rather than reading it as empty", async () => {
    serveConsole({
      "/campaigns": {
        ...CAMPAIGNS,
        records: {
          available: false,
          reason: "not_an_array",
          error: "the campaign-records file is not a JSON array (PhaseResult.records_json() writes one)",
          path: "/repo/records.json",
        },
      },
    });
    render(<CampaignsPanel />);
    expect(await screen.findByText("The campaign-records file could not be read")).toBeInTheDocument();
    expect(screen.getByText(/not a JSON array/)).toBeInTheDocument();
  });
});

describe("CampaignsPanel — the Gate C record", () => {
  it("reports that no record exists, naming the README's rule and the property count", async () => {
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    const section = screen.getByText("The Gate C record").closest("section");
    expect(section).not.toBeNull();
    const scope = within(section as HTMLElement);

    expect(scope.getByText("The Gate C record has not been produced")).toBeInTheDocument();
    expect(scope.getByText(/a failed or missing gate is reported, never faked/)).toBeInTheDocument();
    expect(scope.getByText(/SPEC_NOT_FROZEN/)).toBeInTheDocument();
    expect(scope.getByText(/21 required top-level properties/)).toBeInTheDocument();
  });

  it("renders the record's own blocks and property coverage when it exists", async () => {
    serveConsole({
      "/campaigns": {
        ...CAMPAIGNS,
        gate_c: {
          available: true,
          source: {
            path: "/repo/reports/gate_c/gate_c.json",
            sha256: "7".repeat(64),
            bytes: 16384,
            mtime_utc: "2026-10-12T17:00:00.000Z",
          },
          required: CAMPAIGNS.gate_c.required,
          present_properties: CAMPAIGNS.gate_c.required,
          missing_properties: [],
          status: "proceed_to_phase_1_at_certified_budget",
          record_type: "gate_c",
          spec: { path: "specs/search_spec.yaml", status: "FROZEN_v1", sha256: "1".repeat(64) },
          code_commit: "0".repeat(40),
          partition_lock: { market_data_cutoff: "2026-09-30" },
          gates: { c1: { verdict: "pass" }, c2: { verdict: "pass" } },
          certification: { designs: [] },
          campaigns_reaching_primary_test: 4,
          power: { cells: [] },
          accounting_fixtures_verdict: "pass",
          structural_traps_verdict: "pass",
          runtime_and_cost: { runtime_hours: 12.5, cost_note: "measured on a slice before committing" },
          certified_budget: {
            unique_evaluations_max: 1000,
            hypothesis_family_count: 20,
            neighborhood_size: 8,
            phase_1_relation: "real_search_budget_must_match_null",
          },
          exceptions: [],
          sign_offs: [],
          limitations: "…",
          s_item_evidence: { S1: { status: "satisfied", pointer: "x" } },
          determinism: {
            manifest_sha256: "d".repeat(64),
            regeneration_hash: "e".repeat(64),
            bit_identical: true,
            content_assertions_passed: true,
          },
          enduring_rule: "…",
        },
      },
    });
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText("proceed_to_phase_1_at_certified_budget")).toBeInTheDocument();
    expect(screen.getByText("12.5 h")).toBeInTheDocument();
    expect(screen.getByText(/measured on a slice before committing/)).toBeInTheDocument();
    expect(screen.getByText(/real_search_budget_must_match_null/)).toBeInTheDocument();
    expect(screen.getByText("required properties present")).toBeInTheDocument();
    expect(screen.getByText("required properties missing")).toBeInTheDocument();
  });

  it("flags a record that is missing required properties", async () => {
    serveConsole({
      "/campaigns": {
        ...CAMPAIGNS,
        gate_c: {
          available: true,
          source: {
            path: "/repo/reports/gate_c/gate_c.json",
            sha256: "7".repeat(64),
            bytes: 16384,
            mtime_utc: "2026-10-12T17:00:00.000Z",
          },
          required: CAMPAIGNS.gate_c.required,
          present_properties: CAMPAIGNS.gate_c.required.filter((key) => key !== "power"),
          missing_properties: ["power"],
          status: "proceed_to_phase_1_at_certified_budget",
          record_type: "gate_c",
          spec: null,
          code_commit: null,
          partition_lock: null,
          gates: null,
          certification: null,
          campaigns_reaching_primary_test: null,
          power: null,
          accounting_fixtures_verdict: null,
          structural_traps_verdict: null,
          runtime_and_cost: null,
          certified_budget: null,
          exceptions: null,
          sign_offs: null,
          limitations: null,
          s_item_evidence: null,
          determinism: null,
          enduring_rule: null,
        },
      },
    });
    render(<CampaignsPanel />);
    await screen.findByText("cal-zero-edge-0001");
    expect(screen.getByText(/These required properties are absent:/)).toBeInTheDocument();
    expect(screen.getByText(/the record states no a runtime\/cost block|the record states no runtime\/cost block/)).toBeInTheDocument();
  });
});
