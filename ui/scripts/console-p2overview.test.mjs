/**
 * The search overview: derivations, exact arithmetic, and the null-vs-zero rule.
 *
 * Every fixture is a scratch directory this test writes itself (records under
 * `P1-REAL-<id>/record.json` plus a directory listing); nothing reads `data/` or the registry.
 * The module is a pure function of `readChain()`'s payload, so the tests call it directly.
 */
// @vitest-environment node
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { readChain } from "./console-p2chain.mjs";
import { DERIVED_DECIMAL_PLACES, FUNNEL_STAGES, TOTAL_KEYS, buildP2Overview } from "./console-p2overview.mjs";

function withScratch(body) {
  const root = mkdtempSync(join(tmpdir(), "aiquant-p2overview-test-"));
  try {
    return body(root);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

function writeRecord(root, campaignId, record) {
  const directory = join(root, campaignId);
  mkdirSync(directory, { recursive: true });
  writeFileSync(join(directory, "record.json"), JSON.stringify(record));
  return join(root, campaignId);
}

/** A record shaped like a real campaign's: the blocks the overview derives from. */
function record(campaignId, overrides = {}) {
  return {
    campaign_id: campaignId,
    stages: [
      { name: "evaluation", evaluations_attempted: 3, evaluations_completed: 2, evaluations_failed: 1 },
    ],
    pipeline_exits: {
      "compile_refused:DslRefusalError": 1,
      "feasibility_screen:unresolved_terminal_positions": 2,
      "cost_screen:net_mean_not_positive_at_1x": 3,
    },
    evaluation_failures: [{ attempt_id: `${campaignId}-A0003` }],
    budget: {
      hypothesis_proposals: 4,
      hypothesis_proposals_admitted: 5,
      hypothesis_proposals_drawn: 6,
      hypothesis_proposals_refused_by_ceiling: 1,
      unique_evaluations_used: 2,
    },
    promotion: { R_b: 1 },
    primary_test_evidence: [{ attempt_id: `${campaignId}-A0001` }],
    reached_primary_test: true,
    runtime_cost: {
      campaign_seconds: "10.000000",
      evaluation_seconds: "4.000000",
      model_cost_per_campaign: "0.100000",
      usd_upper_bounds: { total: "0.200000" },
    },
    reuse: { declared: true, evaluations_reused: 1, misses: { resolutions: 2 } },
    ...overrides,
  };
}

/** A real `readChain()` payload for a scratch root and a fixed overview clock. */
function overviewOf(root, options = {}) {
  return buildP2Overview(readChain(root), { as_of_utc: "2026-10-17T12:00:00.000Z", ...options });
}

describe("the fixed contract", () => {
  it("publishes every contract key", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0001", record("P1-REAL-0001"));
      const payload = overviewOf(root);
      expect(Object.keys(payload)).toEqual([
        "as_of_utc",
        "campaigns",
        "totals",
        "averages",
        "funnel",
        "exits_by_stage",
        "per_campaign",
      ]);
      expect(Object.keys(payload.totals)).toEqual(TOTAL_KEYS);
      expect(payload.funnel.map((row) => row.stage)).toEqual(FUNNEL_STAGES);
      expect(payload.averages.per_campaign).toHaveProperty("cost");
      expect(payload.averages.per_evaluation).toHaveProperty("seconds");
      expect(DERIVED_DECIMAL_PLACES).toBe(6);
    }));
});

describe("the derivations", () => {
  it("sums the record's own blocks exactly (no float arithmetic)", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0001", record("P1-REAL-0001"));
      writeRecord(
        root,
        "P1-REAL-0002",
        record("P1-REAL-0002", {
          runtime_cost: {
            campaign_seconds: "5.500000",
            evaluation_seconds: "1.500000",
            model_cost_per_campaign: "0.200001",
            usd_upper_bounds: { total: "0.300000" },
          },
          budget: {
            hypothesis_proposals: 2,
            hypothesis_proposals_admitted: 3,
            hypothesis_proposals_drawn: 4,
            hypothesis_proposals_refused_by_ceiling: 1,
            unique_evaluations_used: 1,
          },
          promotion: { R_b: 0 },
          reuse: { declared: true, evaluations_reused: 2, misses: { resolutions: 4 } },
        }),
      );
      const payload = overviewOf(root);
      expect(payload.totals.campaign_seconds).toEqual({
        value: "15.500000",
        records_lacking: [],
        reason: null,
      });
      expect(payload.totals.evaluation_seconds.value).toBe("5.500000");
      expect(payload.totals.model_cost.value).toBe("0.300001");
      expect(payload.totals.usd_upper_bound.value).toBe("0.500000");
      expect(payload.totals.proposed.value).toBe(6);
      expect(payload.totals.admitted.value).toBe(8);
      expect(payload.totals.drawn.value).toBe(10);
      expect(payload.totals.refused_by_ceiling.value).toBe(2);
      expect(payload.totals.unique_evaluations_used.value).toBe(3);
      expect(payload.totals.evaluations_completed.value).toBe(4);
      expect(payload.totals.evaluations_failed.value).toBe(2);
      expect(payload.totals.primary_arrivals.value).toBe(2);
      expect(payload.totals.promotions.value).toBe(1);
      expect(payload.totals.compile_refusals.value).toBe(2);
      expect(payload.totals.feasibility_refusals.value).toBe(4);
      expect(payload.totals.cost_screen_exits.value).toBe(6);
      expect(payload.totals.reuse_reused.value).toBe(3);
      expect(payload.totals.rounds.value).toBe(2); // the records carry no rounds block: one each
      // averages: exact means, rounded half-even at six places
      expect(payload.averages.per_campaign.seconds.value).toBe("7.750000");
      expect(payload.averages.per_campaign.cost.value).toBe("0.150000"); // .1500005 -> half-even
      expect(payload.averages.per_campaign.evaluations.value).toBe("1.500000");
      expect(payload.averages.per_evaluation.seconds.value).toBe("1.833333"); // 5.5 / 3
      expect(payload.averages.per_evaluation.cost.value).toBe("0.100000"); // .300001 / 3
      expect(payload.averages.reuse_rate.value).toBe("0.500000"); // 3 / 6
      expect(payload.exits_by_stage).toEqual({
        compile_refused: 2,
        feasibility_screen: 4,
        cost_screen: 6,
      });
    }));

  it("takes refused-by-ceiling, exit keys and arrivals as genuine zeros only where the schema says so", () =>
    withScratch((root) => {
      writeRecord(
        root,
        "P1-REAL-0003",
        record("P1-REAL-0003", {
          budget: { hypothesis_proposals: 1, unique_evaluations_used: 0 },
          pipeline_exits: {},
          promotion: { R_b: 0 },
          primary_test_evidence: undefined,
          reached_primary_test: false,
        }),
      );
      const payload = overviewOf(root);
      expect(payload.totals.refused_by_ceiling.value).toBe(0);
      expect(payload.totals.compile_refusals.value).toBe(0);
      expect(payload.totals.primary_arrivals.value).toBe(0);
      expect(payload.totals.rounds.value).toBe(1);
      // the budget carries no admitted/drawn keys and the record has no rounds block: not stated
      expect(payload.totals.admitted.value).toBeNull();
      expect(payload.totals.admitted.records_lacking).toEqual(["P1-REAL-0003"]);
      expect(payload.totals.drawn.value).toBeNull();
      // zero unique evaluations makes the per-evaluation ratios undefined, never 0
      expect(payload.averages.per_evaluation.seconds.value).toBeNull();
      expect(payload.averages.per_evaluation.seconds.reason).toContain("no denominator");
    }));

  it("reads the rounds block's totals when the budget does not carry the ceiling keys", () =>
    withScratch((root) => {
      writeRecord(
        root,
        "P1-REAL-0004",
        record("P1-REAL-0004", {
          budget: { hypothesis_proposals: 2, unique_evaluations_used: 1 },
          rounds: { count: 3, stop_reason: "fixed_budget_reached", drawn: 9, admitted: 7 },
        }),
      );
      const payload = overviewOf(root);
      expect(payload.per_campaign[0].drawn).toBe(9);
      expect(payload.per_campaign[0].admitted).toBe(7);
      expect(payload.per_campaign[0].rounds_count).toBe(3);
      expect(payload.per_campaign[0].stop_reason).toBe("fixed_budget_reached");
    }));

  it("treats a reached-but-unrecorded primary arrival as lacking, not zero", () =>
    withScratch((root) => {
      writeRecord(
        root,
        "P1-REAL-0009",
        record("P1-REAL-0009", {
          primary_test_evidence: undefined,
          reached_primary_test: true,
        }),
      );
      const payload = overviewOf(root);
      expect(payload.per_campaign[0].primary_arrivals).toBeNull();
      expect(payload.totals.primary_arrivals.value).toBeNull();
      expect(payload.totals.primary_arrivals.records_lacking).toEqual(["P1-REAL-0009"]);
    }));

  it("reports a disagreement between the failed count and the failure rows as lacking", () =>
    withScratch((root) => {
      writeRecord(
        root,
        "P1-REAL-0005",
        record("P1-REAL-0005", {
          stages: [
            { name: "evaluation", evaluations_attempted: 2, evaluations_completed: 1, evaluations_failed: 1 },
          ],
          evaluation_failures: [{ attempt_id: "A1" }, { attempt_id: "A2" }],
        }),
      );
      const payload = overviewOf(root);
      expect(payload.per_campaign[0].evaluations_failed).toBeNull();
      expect(payload.totals.evaluations_failed.value).toBeNull();
      expect(payload.totals.evaluations_failed.records_lacking).toEqual(["P1-REAL-0005"]);
    }));
});

describe("null is never zero", () => {
  it("sums the stated records and names the rest as partial coverage, never zeroing a missing term", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0001", record("P1-REAL-0001"));
      writeRecord(
        root,
        "P1-REAL-0002",
        record("P1-REAL-0002", { runtime_cost: null, reuse: undefined }),
      );
      const payload = overviewOf(root);
      // A partial sum states its value and its coverage; the missing term is never counted as 0.
      expect(payload.totals.model_cost.value).toEqual("0.100000");
      expect(payload.totals.model_cost.records_lacking).toEqual(["P1-REAL-0002"]);
      expect(payload.totals.model_cost.reason).toContain("partial:");
      expect(payload.totals.model_cost.reason).toContain("P1-REAL-0002");
      expect(payload.totals.campaign_seconds.value).not.toBeNull();
      expect(payload.totals.campaign_seconds.records_lacking).toEqual(["P1-REAL-0002"]);
      expect(payload.averages.per_campaign.cost.value).not.toBeNull();
      // A ratio needs both terms per record, so partial coverage is null WITH the ids.
      expect(payload.averages.reuse_rate.value).toBeNull();
      expect(payload.averages.reuse_rate.records_lacking).toEqual(["P1-REAL-0002"]);
      // the fields both records state are still summed
      expect(payload.totals.proposed.value).toBe(8);
    }));

  it("is null with the ids when NO recorded campaign states the source key", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0002", record("P1-REAL-0002", { runtime_cost: null }));
      const payload = overviewOf(root);
      expect(payload.totals.model_cost.value).toBeNull();
      expect(payload.totals.model_cost.records_lacking).toEqual(["P1-REAL-0002"]);
    }));

  it("nulls exits_by_stage when a recorded record lacks the exits map", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0001", record("P1-REAL-0001"));
      writeRecord(root, "P1-REAL-0002", record("P1-REAL-0002", { pipeline_exits: undefined }));
      expect(overviewOf(root).exits_by_stage).toBeNull();
    }));

  it("states no aggregate over an empty recorded population", () =>
    withScratch((root) => {
      mkdirSync(join(root, "P1-REAL-0010", "world"), { recursive: true });
      const payload = overviewOf(root);
      expect(payload.campaigns).toEqual({ recorded: 0, in_progress: 1, total: 1 });
      expect(payload.totals.proposed.value).toBeNull();
      expect(payload.totals.proposed.reason).toContain("no recorded campaign");
      expect(payload.per_campaign[0].status).toBe("in_progress");
      expect(payload.per_campaign[0].proposed).toBeNull();
      expect(payload.exits_by_stage).toEqual({});
    }));

  it("says the chain is absent instead of publishing empty totals", () => {
    const payload = buildP2Overview(
      { available: false, reason: "absent" },
      { as_of_utc: "2026-10-17T12:00:00.000Z" },
    );
    expect(payload.campaigns).toEqual({ recorded: null, in_progress: null, total: null });
    expect(payload.per_campaign).toEqual([]);
    expect(payload.totals.rounds.value).toBeNull();
    expect(payload.totals.rounds.reason).toContain("not available");
    expect(payload.funnel.every((row) => row.count === null && row.reason !== null)).toBe(true);
  });
});

describe("the overview's own source", () => {
  const source = () => readFileSync(join(import.meta.dirname, "console-p2overview.mjs"), "utf8");
  // the prose explains what the module refuses to import; the code is what is scanned
  const code = () =>
    source()
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/^[ \t]*\/\/.*$/gm, "");

  it("never opens SQLite and never imports the registry reader (PD61)", () => {
    expect(code()).not.toContain("node:sqlite");
    expect(code()).not.toContain("console-registry");
    expect(code()).not.toContain("data/registry.sqlite");
  });

  it("imports nothing at all: it is a pure function of the chain payload", () => {
    const text = code();
    for (const call of [
      "writeFileSync",
      "appendFileSync",
      "mkdirSync",
      "rmSync",
      "unlinkSync",
      "createWriteStream",
      "openSync",
      "copyFileSync",
      "child_process",
      "spawn(",
      "execSync(",
      "fork(",
    ]) {
      expect(text).not.toContain(call);
    }
    expect(text).not.toContain("import ");
  });
});
