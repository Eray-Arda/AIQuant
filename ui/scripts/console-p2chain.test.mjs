/**
 * The P2 chain reader: the chain's order, every block it renders, and every absence.
 *
 * Two things carry the weight:
 *
 *  - **What a record states, and what it does not.** Once per optional block (`rounds`, `reuse`,
 *    `runtime_cost`, `workers`, `cache`, `evaluation_failures`, the ceiling keys) the reader must
 *    hand the panel a `null` and the reason, never a zero standing in for a missing measurement —
 *    and the record a campaign has NOT written yet must be a state of its own, not a row of zeros.
 *  - **The statistic this module refuses to compute.** The union of evaluated canonical hashes is
 *    the registry's ([G p.26]); the payload must say so rather than deriving one.
 *
 * The module is filesystem-only (no SQLite, no snapshot), so every test runs against a scratch
 * directory it writes itself — never against `data/`.
 */
// @vitest-environment node
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, utimesSync, writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  CHAIN_PREFIX,
  DEFAULT_CHAIN_ROOT,
  EVALUATED_HASHES_AUTHORITY,
  RECORD_FILENAME,
  listChainCampaignIds,
  readChain,
} from "./console-p2chain.mjs";

/** Run `body` against a fresh scratch directory, always cleaning it up. */
function withScratch(body) {
  const root = mkdtempSync(join(tmpdir(), "aiquant-p2chain-test-"));
  try {
    return body(root);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

/** Write one campaign's record under a scratch root and return the record's absolute path. */
function writeRecord(root, campaignId, record) {
  const directory = join(root, campaignId);
  mkdirSync(directory, { recursive: true });
  const path = join(directory, RECORD_FILENAME);
  writeFileSync(path, JSON.stringify(record));
  return path;
}

/**
 * A record shaped like the ones `phase1.campaign.run_p2_campaign` writes: the identity and world
 * cells, the exits map, the evaluation stage row, `workers` and `cache` — and `runtime_cost: null`,
 * which is what the certified paths write.
 */
function realRecord(campaignId, overrides = {}) {
  return {
    campaign_id: campaignId,
    code_commit: "a".repeat(40),
    design: "real_panel",
    design_role: "real_discovery",
    scale: "frozen",
    spec_path: "specs/search_spec.yaml",
    spec_sha256: "b".repeat(64),
    spec_status_required: "FROZEN_v4",
    world: "W-RD",
    world_root: `/tmp/${campaignId}/world`,
    generator_parameters: {
      manifest_sha256: "c".repeat(64),
      tables_hash: "8".repeat(64),
      values: { tables_world_hash: "8".repeat(64), world_kind: "real_panel" },
    },
    stages: [
      { name: "admission", stage: 0, reaching: 2, rejected: 0, passed_to_next: 2 },
      {
        name: "evaluation",
        stage: 1,
        evaluations_attempted: 2,
        evaluations_completed: 0,
        evaluations_failed: 2,
        failure_reason: "MissingObservationError",
        failure_reason_reason: null,
      },
    ],
    pipeline_exits: { "evaluation_failed:MissingObservationError": 2 },
    evaluation_failures: [
      {
        attempt_id: `${campaignId}-A0001`,
        family: "trend",
        canonical_hash: "sha256:" + "d".repeat(64),
        code: "MissingObservationError",
        detail: "binance_usdm:YFIIUSDT: held on 2022-04-13",
      },
    ],
    budget: {
      hypothesis_proposals: 2,
      hypothesis_proposals_max: 20,
      unique_evaluations_used: 2,
      unique_evaluations_max: 1000,
      scheduler_ceiling_respected: true,
    },
    promotion: { I_b: 0, R_b: 0, final_decision: null, final_decision_reason: "final_decision_is_phase_1_only" },
    reached_primary_test: false,
    critic_version: "llm-p1-critic-v1",
    critic: {
      reviewed: 2,
      reviewed_reason: null,
      accepted: 2,
      refused: 0,
      refused_per_check: {},
      role: "propose_stage_filter",
      overrides_promotion: false,
      board: [
        {
          attempt_id: `${campaignId}-A0001`,
          family: "trend",
          variant: "trend_short_term",
          accepted: true,
          failed_checks: [],
          detail: "every check passed",
        },
      ],
    },
    runtime_cost: null,
    workers: { workers: 1, mode: "serial", reason: "worker_cap_is_one", cap: 8 },
    cache: { version: "p2panel:v1", hits: 0, misses: 1, keys: ["e".repeat(64)], world_digest: "sha256:" + "f".repeat(64) },
    ...overrides,
  };
}

describe("the chain's order and the scan", () => {
  it("lists the chain in campaign-id order, not in directory order", () =>
    withScratch((root) => {
      // Written deliberately out of order, and beyond 0009, so the sort cannot be an accident of
      // the directory's own listing.
      writeRecord(root, "P1-REAL-0010", realRecord("P1-REAL-0010"));
      writeRecord(root, "P1-REAL-0002", realRecord("P1-REAL-0002"));
      writeRecord(root, "P1-REAL-0009", realRecord("P1-REAL-0009"));
      writeRecord(root, "P1-REAL-0001", realRecord("P1-REAL-0001"));

      const listed = listChainCampaignIds(root);
      expect(listed.ok).toBe(true);
      expect(listed.ids).toEqual(["P1-REAL-0001", "P1-REAL-0002", "P1-REAL-0009", "P1-REAL-0010"]);

      const chain = readChain(root);
      expect(chain.available).toBe(true);
      expect(chain.campaigns.map((campaign) => campaign.campaign_id)).toEqual(listed.ids);
    }));

  it("ignores a directory that is not part of the chain", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0001", realRecord("P1-REAL-0001"));
      mkdirSync(join(root, "cache"), { recursive: true });
      mkdirSync(join(root, "cal-zero-edge-0001"), { recursive: true });
      const chain = readChain(root);
      expect(chain.campaigns.map((campaign) => campaign.campaign_id)).toEqual(["P1-REAL-0001"]);
    }));

  it("reports a prefixed name that is not a directory instead of skipping it silently", () =>
    withScratch((root) => {
      writeFileSync(join(root, "P1-REAL-0002"), "not a directory");
      const chain = readChain(root);
      expect(chain.campaigns).toEqual([]);
      expect(chain.invalid).toHaveLength(1);
      expect(chain.invalid[0]).toContain("P1-REAL-0002 is not a directory");
    }));

  it("reports the chain root as absent rather than as an empty chain", () =>
    withScratch((root) => {
      const chain = readChain(join(root, "no-such-directory"));
      expect(chain.available).toBe(false);
      expect(chain.reason).toBe("absent");
      expect(chain.path).toContain("no-such-directory");
      expect(chain.campaigns).toBeUndefined();
      expect(chain.prefix).toBe(CHAIN_PREFIX);
    }));

  it("treats an existing root with no campaign directory as an empty chain, not a failure", () =>
    withScratch((root) => {
      const chain = readChain(root);
      expect(chain.available).toBe(true);
      expect(chain.campaigns).toEqual([]);
      expect(chain.summary.campaigns_listed).toBe(0);
      expect(chain.summary.records_absent).toBe(0);
      expect(chain.root.path).toBe(root);
    }));

  it("points at the real chain's convention, and reads nothing else", () => {
    expect(DEFAULT_CHAIN_ROOT).toBe("data/reports/phase1");
    expect(CHAIN_PREFIX).toBe("P1-REAL-");
    expect(RECORD_FILENAME).toBe("record.json");
  });
});

describe("a campaign whose record has not been written", () => {
  it("lists the campaign with its own state, never as a row of zeros", () =>
    withScratch((root) => {
      mkdirSync(join(root, "P1-REAL-0008"), { recursive: true });
      const chain = readChain(root);
      const campaign = chain.campaigns[0];
      expect(campaign.campaign_id).toBe("P1-REAL-0008");
      expect(campaign.record_state).toBe("absent");
      expect(campaign.record_path.endsWith("P1-REAL-0008/record.json")).toBe(true);
      expect(campaign.record_sha256).toBeNull();
      expect(campaign.record_bytes).toBeNull();
      expect(campaign.record_error).toContain("ENOENT");
      // No block is a zero: every one of them is null, from the record that does not exist.
      expect(campaign.rounds).toBeNull();
      expect(campaign.budget).toBeNull();
      expect(campaign.exits).toBeNull();
      expect(campaign.evaluations).toBeNull();
      expect(campaign.evaluation_failures).toBeNull();
      expect(campaign.promotion).toBeNull();
      expect(campaign.critic).toBeNull();
      expect(campaign.reuse).toBeNull();
      expect(campaign.runtime_cost).toBeNull();
      expect(campaign.workers).toBeNull();
      expect(campaign.cache).toBeNull();
      expect(campaign.keys).toBeNull();
      expect(chain.summary.records_absent).toBe(1);
      expect(chain.summary.records_parsed).toBe(0);
    }));

  it("refuses to call a file that is not JSON a missing record", () =>
    withScratch((root) => {
      const path = writeRecord(root, "P1-REAL-0001", realRecord("P1-REAL-0001"));
      writeFileSync(path, "{ this is not json");
      const campaign = readChain(root).campaigns[0];
      expect(campaign.record_state).toBe("unparseable");
      expect(campaign.record_error).not.toBeNull();
      // The bytes ARE there, so the digest is cited: the viewer can check the file that failed.
      expect(campaign.record_sha256).toMatch(/^[0-9a-f]{64}$/);
      expect(readChain(root).summary.records_unparseable).toBe(1);
    }));

  it("does not report a record the reader refused as one that was never written", () =>
    withScratch((root) => {
      const directory = join(root, "P1-REAL-0001");
      mkdirSync(join(directory, RECORD_FILENAME), { recursive: true });
      const campaign = readChain(root).campaigns[0];
      expect(campaign.record_state).toBe("not_a_file");
      expect(campaign.record_error).toBe("not a regular file");
      expect(readChain(root).summary.records_not_readable).toBe(1);
      expect(readChain(root).summary.records_absent).toBe(0);
    }));
});

describe("the record's own provenance and identity", () => {
  it("reports the record's SHA-256, its bytes and its mtime", () =>
    withScratch((root) => {
      const path = writeRecord(root, "P1-REAL-0007", realRecord("P1-REAL-0007"));
      const campaign = readChain(root).campaigns[0];
      const bytes = readFileSync(path);
      expect(campaign.record_sha256).toBe(createHash("sha256").update(bytes).digest("hex"));
      expect(campaign.record_bytes).toBe(statSync(path).size);
      expect(campaign.record_mtime_utc).toMatch(/^\d{4}-\d{2}-\d{2}T/);
    }));

  it("reads the identity and the world identity cells from the record", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0005", realRecord("P1-REAL-0005"));
      const campaign = readChain(root).campaigns[0];
      expect(campaign.code_commit).toBe("a".repeat(40));
      expect(campaign.design).toBe("real_panel");
      expect(campaign.design_role).toBe("real_discovery");
      expect(campaign.scale).toBe("frozen");
      expect(campaign.spec).toEqual({
        path: "specs/search_spec.yaml",
        sha256: "b".repeat(64),
        status_required: "FROZEN_v4",
      });
      expect(campaign.world).toEqual({
        world_id: "W-RD",
        world_root: "/tmp/P1-REAL-0005/world",
        tables_world_hash: "8".repeat(64),
        world_kind: "real_panel",
        generator_tables_hash: "8".repeat(64),
        tables_hash_matches_world_hash: true,
      });
    }));

  it("surfaces a record whose campaign id disagrees with its directory", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0003", realRecord("P1-REAL-0099"));
      const campaign = readChain(root).campaigns[0];
      expect(campaign.campaign_id).toBe("P1-REAL-0003");
      expect(campaign.stated_campaign_id).toBe("P1-REAL-0099");
      expect(campaign.campaign_id_matches_directory).toBe(false);
    }));

  it("says a world-cell disagreement rather than picking a side", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0003");
      record.generator_parameters.values.tables_world_hash = "9".repeat(64);
      writeRecord(root, "P1-REAL-0003", record);
      expect(readChain(root).campaigns[0].world.tables_hash_matches_world_hash).toBe(false);
    }));
});

describe("the blocks a record may state", () => {
  it("renders the exits map and counts its rows by their own stage prefix", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0007");
      record.pipeline_exits = {
        "evaluation_failed:ValueError": 1,
        "feasibility_screen:unresolved_terminal_positions": 1,
        "hypothesis_ceiling_refused:hypothesis_ceiling_reached": 4,
      };
      writeRecord(root, "P1-REAL-0007", record);
      const exits = readChain(root).campaigns[0].exits;
      expect(exits.by_stage).toEqual({ evaluation_failed: 1, feasibility_screen: 1, hypothesis_ceiling_refused: 4 });
      expect(exits.rows[0]).toEqual({
        key: "evaluation_failed:ValueError",
        stage: "evaluation_failed",
        code: "ValueError",
        count: 1,
      });
      // No total is published: the map's rows are the record's, and summing them is not this
      // module's business.
      expect(exits.total).toBeUndefined();
    }));

  it("reads the evaluation stage row and the failure rows beside it", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0004", realRecord("P1-REAL-0004"));
      const campaign = readChain(root).campaigns[0];
      expect(campaign.evaluations).toEqual({
        attempted: 2,
        completed: 0,
        failed: 2,
        failure_reason: "MissingObservationError",
        failure_reason_reason: null,
      });
      expect(campaign.evaluation_failures).toEqual([
        {
          attempt_id: "P1-REAL-0004-A0001",
          family: "trend",
          canonical_hash: "sha256:" + "d".repeat(64),
          code: "MissingObservationError",
          detail: "binance_usdm:YFIIUSDT: held on 2022-04-13",
        },
      ]);
    }));

  it("keeps a null failure reason's own reason code", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0006");
      record.stages[1] = {
        name: "evaluation",
        evaluations_attempted: 1,
        evaluations_completed: 1,
        evaluations_failed: 0,
        failure_reason: null,
        failure_reason_reason: "no_failure_in_this_campaign",
      };
      record.pipeline_exits = {};
      record.evaluation_failures = [];
      writeRecord(root, "P1-REAL-0006", record);
      const campaign = readChain(root).campaigns[0];
      expect(campaign.evaluations.failure_reason).toBeNull();
      expect(campaign.evaluations.failure_reason_reason).toBe("no_failure_in_this_campaign");
      // An empty map and an empty list are the record stating "nothing left / nothing failed" —
      // which is not the same as the block being absent.
      expect(campaign.exits.rows).toEqual([]);
      expect(campaign.evaluation_failures).toEqual([]);
      expect(campaign.keys.pipeline_exits).toBe(true);
      expect(campaign.keys.evaluation_failures).toBe(true);
    }));

  it("states the promotion block the record carries", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0001");
      record.promotion = { I_b: 1, R_b: 4, final_decision: null, final_decision_reason: "final_decision_is_phase_1_only" };
      writeRecord(root, "P1-REAL-0001", record);
      expect(readChain(root).campaigns[0].promotion).toEqual({
        R_b: 4,
        I_b: 1,
        final_decision: null,
        final_decision_reason: "final_decision_is_phase_1_only",
      });
    }));

  it("reads the critic block, board included, and its own role and flag", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0005", realRecord("P1-REAL-0005"));
      const critic = readChain(root).campaigns[0].critic;
      expect(critic.reviewed).toBe(2);
      expect(critic.accepted).toBe(2);
      expect(critic.refused).toBe(0);
      expect(critic.refused_per_check).toEqual({});
      expect(critic.role).toBe("propose_stage_filter");
      expect(critic.overrides_promotion).toBe(false);
      expect(critic.board[0].variant).toBe("trend_short_term");
      expect(critic.board[0].accepted).toBe(true);
      expect(critic.board[0].failed_checks).toEqual([]);
      expect(readChain(root).campaigns[0].critic_version).toBe("llm-p1-critic-v1");
    }));

  it("states the records carry no critic block when the key is absent", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0001");
      delete record.critic;
      writeRecord(root, "P1-REAL-0001", record);
      const campaign = readChain(root).campaigns[0];
      expect(campaign.critic).toBeNull();
      expect(campaign.keys.critic).toBe(false);
    }));

  it("reads the workers and cache blocks verbatim", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0007", realRecord("P1-REAL-0007"));
      const campaign = readChain(root).campaigns[0];
      expect(campaign.workers).toEqual({ workers: 1, mode: "serial", reason: "worker_cap_is_one", cap: 8 });
      expect(campaign.cache.hits).toBe(0);
      expect(campaign.cache.misses).toBe(1);
      expect(campaign.cache.keys).toHaveLength(1);
    }));

  it("states the record carries no rounds block rather than reporting one round", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0005", realRecord("P1-REAL-0005"));
      const campaign = readChain(root).campaigns[0];
      expect(campaign.rounds).toBeNull();
      expect(campaign.keys.rounds).toBe(false);
    }));

  it("reads a multi-round record's rounds block and its per-round rows", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0008");
      record.rounds = {
        count: 2,
        stop_reason: "budget_reached",
        drawn: 24,
        admitted: 20,
        refused_by_ceiling: 4,
        per_round: [
          {
            index: 1,
            proposed: 12,
            drawn: 12,
            admitted: 12,
            refused_by_ceiling: 0,
            reviewed: 12,
            accepted: 10,
            refused: 2,
            rejected_per_check: { already_represented: 2 },
            evaluated: 4,
            failed: 1,
            screened: 2,
            kept: 1,
            repeated_specifications: 0,
            stopped_families: 0,
          },
          {
            index: 2,
            proposed: 12,
            drawn: 12,
            admitted: 8,
            refused_by_ceiling: 4,
            reviewed: 8,
            accepted: 8,
            refused: 0,
            rejected_per_check: { hypothesis_ceiling_reached: 4 },
            evaluated: 3,
            failed: 0,
            screened: 1,
            kept: 0,
            repeated_specifications: 1,
            stopped_families: 1,
          },
        ],
      };
      writeRecord(root, "P1-REAL-0008", record);
      const rounds = readChain(root).campaigns[0].rounds;
      expect(rounds.count).toBe(2);
      expect(rounds.stop_reason).toBe("budget_reached");
      expect(rounds.drawn).toBe(24);
      expect(rounds.admitted).toBe(20);
      expect(rounds.refused_by_ceiling).toBe(4);
      expect(rounds.per_round).toHaveLength(2);
      expect(rounds.per_round[1].admitted).toBe(8);
      expect(rounds.per_round[1].refused_by_ceiling).toBe(4);
      expect(rounds.per_round[1].rejected_per_check).toEqual({ hypothesis_ceiling_reached: 4 });
      expect(rounds.per_round[1].stopped_families).toBe(1);
    }));

  it("reads the budget block verbatim, and the ceiling keys only when a refusal fired", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0005", realRecord("P1-REAL-0005"));
      const budget = readChain(root).campaigns[0].budget;
      expect(budget.block).toEqual({
        hypothesis_proposals: 2,
        hypothesis_proposals_max: 20,
        unique_evaluations_used: 2,
        unique_evaluations_max: 1000,
        scheduler_ceiling_respected: true,
      });
      // §16.1: the three keys are written exactly when a refusal fired, so their absence means
      // nothing was refused — it does not mean the ceiling accounting is unknown.
      expect(budget.ceiling.stated).toBe(false);
      expect(budget.ceiling.refused_by_ceiling).toBeNull();
    }));

  it("reads the ceiling accounting when a refusal fired", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0008");
      record.budget = {
        hypothesis_proposals: 20,
        hypothesis_proposals_max: 20,
        unique_evaluations_used: 7,
        unique_evaluations_max: 1000,
        scheduler_ceiling_respected: true,
        hypothesis_proposals_drawn: 24,
        hypothesis_proposals_admitted: 20,
        hypothesis_proposals_refused_by_ceiling: 4,
      };
      writeRecord(root, "P1-REAL-0008", record);
      const budget = readChain(root).campaigns[0].budget;
      expect(budget.ceiling.stated).toBe(true);
      expect(budget.ceiling.drawn).toBe(24);
      expect(budget.ceiling.admitted).toBe(20);
      expect(budget.ceiling.refused_by_ceiling).toBe(4);
      // `hypothesis_proposals` keeps its documented meaning: what entered the pipeline.
      expect(budget.block.hypothesis_proposals).toBe(20);
    }));

  it("states the record carries no reuse block when the option was not declared", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0005", realRecord("P1-REAL-0005"));
      const campaign = readChain(root).campaigns[0];
      expect(campaign.reuse).toBeNull();
      expect(campaign.keys.reuse).toBe(false);
    }));

  it("reads the reuse block, its rows and the resolver's miss breakdown", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0008");
      record.reuse = {
        declared: true,
        evaluations_reused: 1,
        reason: null,
        reused: [
          {
            attempt_id: "P1-REAL-0008-A0002",
            canonical_hash: "sha256:" + "7".repeat(64),
            trial_id: "T-0009",
            prior_attempt_id: "P1-REAL-0007-A0001",
            prior_campaign_id: "P1-REAL-0007",
          },
        ],
        misses: {
          resolutions: 3,
          reused: 1,
          no_prior_attempt: 1,
          prior_attempt_at_other_inputs: 1,
          prior_attempt_not_successfully_evaluated: 0,
        },
      };
      writeRecord(root, "P1-REAL-0008", record);
      const reuse = readChain(root).campaigns[0].reuse;
      expect(reuse.declared).toBe(true);
      expect(reuse.evaluations_reused).toBe(1);
      expect(reuse.reused[0]).toEqual({
        attempt_id: "P1-REAL-0008-A0002",
        canonical_hash: "sha256:" + "7".repeat(64),
        trial_id: "T-0009",
        prior_attempt_id: "P1-REAL-0007-A0001",
        prior_campaign_id: "P1-REAL-0007",
      });
      expect(reuse.misses.prior_attempt_at_other_inputs).toBe(1);
      expect(reuse.misses.resolutions).toBe(3);
    }));

  it("states zero reuse with the record's own reason", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0008");
      record.reuse = { declared: true, evaluations_reused: 0, reason: "no_proposal_matched_a_prior_evaluation_at_identical_inputs", reused: [] };
      writeRecord(root, "P1-REAL-0008", record);
      const reuse = readChain(root).campaigns[0].reuse;
      expect(reuse.evaluations_reused).toBe(0);
      expect(reuse.reason).toBe("no_proposal_matched_a_prior_evaluation_at_identical_inputs");
      expect(reuse.misses).toBeNull();
    }));

  it("states the record carries no runtime measurement, and names the field", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0005", realRecord("P1-REAL-0005"));
      const campaign = readChain(root).campaigns[0];
      expect(campaign.runtime_cost).toBeNull();
      expect(campaign.keys.runtime_cost).toBe(true);
    }));

  it("renders the measured runtime block when the real path wrote one", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0008");
      record.runtime_cost = {
        measured: true,
        clock: "the declared clock argument (wall seconds, rendered at six decimal places)",
        campaign_seconds: "1234.500000",
        per_round_seconds: ["600.000000", "634.500000"],
        panel_seconds: "0.125000",
        evaluation_seconds: "400.000000",
        evaluation_seconds_reason: null,
        seconds_per_evaluation: "100.000000",
        seconds_per_evaluation_reason: null,
        failed_job_rate: "1/4",
        failed_job_rate_reason: null,
        model_calls: { proposer: { calls: 2 }, critic: { calls: 24 } },
        usd_upper_bounds: { per_round: ["0.10"], total: "0.10", reason: null },
        model_cost_per_campaign: null,
        model_cost_reason: "no_price_declared",
        workers: { workers: 4, mode: "fork_pool", reason: null, cap: 8 },
        memory_peak_mib: null,
        memory_peak_mib_reason: "this_campaign_path_does_not_measure_this_term",
        host_cost: null,
        host_cost_reason: "this_campaign_path_does_not_measure_this_term",
      };
      writeRecord(root, "P1-REAL-0008", record);
      const campaign = readChain(root).campaigns[0];
      expect(campaign.runtime_cost.measured).toBe(true);
      expect(campaign.runtime_cost.campaign_seconds).toBe("1234.500000");
      // The two [G p.32] terms this path does not measure stay null WITH their reason: never a 0.
      expect(campaign.runtime_cost.memory_peak_mib).toBeNull();
      expect(campaign.runtime_cost.memory_peak_mib_reason).toBe("this_campaign_path_does_not_measure_this_term");
      expect(campaign.runtime_cost.host_cost).toBeNull();
      expect(campaign.runtime_cost.host_cost_reason).toBe("this_campaign_path_does_not_measure_this_term");
    }));

  it("states a record that carries no workers or cache block", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0003");
      delete record.workers;
      delete record.cache;
      writeRecord(root, "P1-REAL-0003", record);
      const campaign = readChain(root).campaigns[0];
      expect(campaign.workers).toBeNull();
      expect(campaign.cache).toBeNull();
      expect(campaign.keys.workers).toBe(false);
      expect(campaign.keys.cache).toBe(false);
    }));
});

describe("the chain summary", () => {
  it("counts the campaigns and the record states it actually read", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0001", realRecord("P1-REAL-0001"));
      writeRecord(root, "P1-REAL-0002", realRecord("P1-REAL-0002"));
      mkdirSync(join(root, "P1-REAL-0003"), { recursive: true });
      mkdirSync(join(root, "P1-REAL-0004"), { recursive: true });
      const summary = readChain(root).summary;
      expect(summary.campaigns_listed).toBe(4);
      expect(summary.records_parsed).toBe(2);
      expect(summary.records_absent).toBe(2);
      expect(summary.records_unparseable).toBe(0);
    }));

  it("carries each campaign's exits counted by stage, and nothing else", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0007");
      record.pipeline_exits = { "evaluation_failed:ValueError": 1, "feasibility_screen:unresolved_terminal_positions": 1 };
      writeRecord(root, "P1-REAL-0007", record);
      mkdirSync(join(root, "P1-REAL-0008"), { recursive: true });
      const summary = readChain(root).summary;
      expect(summary.by_campaign).toEqual([
        {
          campaign_id: "P1-REAL-0007",
          record_state: "present",
          exits_by_stage: { evaluation_failed: 1, feasibility_screen: 1 },
        },
        { campaign_id: "P1-REAL-0008", record_state: "absent", exits_by_stage: null },
      ]);
    }));

  it("states that the records carry no evaluated-hash union, and names the registry's authority", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0007", realRecord("P1-REAL-0007"));
      const summary = readChain(root).summary;
      expect(summary.evaluated_canonical_hashes).toEqual(EVALUATED_HASHES_AUTHORITY);
      expect(summary.evaluated_canonical_hashes.carried_by_the_records).toBe(false);
      expect(summary.evaluated_canonical_hashes.authority).toContain("the C1 registry");
      // The union is NOT published as data under any other name.
      expect(summary.evaluated_canonical_hashes.hashes).toBeUndefined();
      expect(summary.evaluated_canonical_hashes.union).toBeUndefined();
    }));
});

describe("the reader's own source", () => {
  const source = () => readFileSync(join(import.meta.dirname, "console-p2chain.mjs"), "utf8");

  it("performs no write call and imports no child_process", () => {
    const code = source()
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/^[ \t]*\/\/.*$/gm, "");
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
      "execFile(",
      "fork(",
    ]) {
      expect(code).not.toContain(call);
    }
    // ...and it reads through the campaign-records reader, so the digest and the byte ceiling are
    // one implementation, not two.
    expect(code).toContain('from "./console-campaigns.mjs"');
  });

  it("never opens SQLite: the records are files", () => {
    expect(source()).not.toContain("node:sqlite");
  });
});

describe("a campaign that is still running", () => {
  it("marks a directory with a world and no record in_progress, never a row of zeros", () =>
    withScratch((root) => {
      mkdirSync(join(root, "P1-REAL-0010", "world"), { recursive: true });
      const chain = readChain(root);
      const campaign = chain.campaigns[0];
      expect(campaign.status).toBe("in_progress");
      expect(campaign.world_present).toBe(true);
      expect(campaign.status_reason).toContain("world/");
      expect(campaign.record_state).toBe("absent");
      // every record-shaped block is null, from the record that does not exist yet
      expect(campaign.budget).toBeNull();
      expect(campaign.exits).toBeNull();
      expect(campaign.evaluations).toBeNull();
      expect(campaign.record_sha256).toBeNull();
      // no run.log yet: null WITH the reason, never an empty log
      expect(campaign.run_log_present).toBe(false);
      expect(campaign.log_tail).toBeNull();
      expect(campaign.log_tail_reason).toContain("run.log");
      expect(chain.summary.records_absent).toBe(1);
    }));

  it("does not call a directory with neither a world nor a record in progress", () =>
    withScratch((root) => {
      mkdirSync(join(root, "P1-REAL-0011"), { recursive: true });
      const campaign = readChain(root).campaigns[0];
      expect(campaign.status).toBe("no_world");
      expect(campaign.world_present).toBe(false);
      expect(campaign.status_reason).toContain("neither");
    }));

  it("calls a parsed record recorded", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0001", realRecord("P1-REAL-0001"));
      expect(readChain(root).campaigns[0].status).toBe("recorded");
      expect(readChain(root).campaigns[0].status_reason).toBeNull();
    }));
});

describe("the campaign's run.log", () => {
  it("returns a bounded tail with its total size, truncation flag and mtime", () =>
    withScratch((root) => {
      const directory = join(root, "P1-REAL-0012");
      mkdirSync(directory, { recursive: true });
      // longer than the 8 KiB default window, so the head must be hidden
      const head = "x".repeat(9000);
      const tail = "the last line of the run\n";
      const text = `${head}\n${tail}`;
      writeFileSync(join(directory, "run.log"), text);
      const campaign = readChain(root).campaigns[0];
      expect(campaign.run_log_present).toBe(true);
      expect(campaign.log_tail.truncated).toBe(true);
      expect(campaign.log_tail.bytes).toBe(Buffer.byteLength(text));
      expect(campaign.log_tail.text.endsWith("the last line of the run\n")).toBe(true);
      expect(campaign.log_tail.text.startsWith("x")).toBe(false);
      expect(campaign.log_tail.mtime_utc).toMatch(/^\d{4}-\d{2}-\d{2}T/);
      expect(campaign.log_tail_reason).toBeNull();
    }));

  it("honours a caller's smaller window", () =>
    withScratch((root) => {
      const directory = join(root, "P1-REAL-0013");
      mkdirSync(directory, { recursive: true });
      writeFileSync(join(directory, "run.log"), "a\nb\nc\n");
      const campaign = readChain(root, { logTailBytes: 3 }).campaigns[0];
      expect(campaign.log_tail.bytes).toBe(6);
      expect(campaign.log_tail.truncated).toBe(true);
      expect(campaign.log_tail.text).toBe("c\n");
    }));

  it("states a missing log as null with a reason", () =>
    withScratch((root) => {
      writeRecord(root, "P1-REAL-0001", realRecord("P1-REAL-0001"));
      const campaign = readChain(root).campaigns[0];
      expect(campaign.log_tail).toBeNull();
      expect(campaign.log_tail_reason).toContain("no such file");
    }));
});

describe("the primary test's own evidence", () => {
  it("states the evidence rows and the reached flag the record carries", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0007");
      record.reached_primary_test = true;
      record.primary_test_evidence = [{ attempt_id: "A1" }, { attempt_id: "A2" }];
      writeRecord(root, "P1-REAL-0007", record);
      const campaign = readChain(root).campaigns[0];
      expect(campaign.reached_primary_test).toBe(true);
      expect(campaign.primary_test_evidence_rows).toBe(2);
      expect(campaign.keys.primary_test_evidence).toBe(true);
    }));

  it("states no evidence array when the record predates the field", () =>
    withScratch((root) => {
      const record = realRecord("P1-REAL-0009");
      record.reached_primary_test = true;
      writeRecord(root, "P1-REAL-0009", record);
      const campaign = readChain(root).campaigns[0];
      expect(campaign.reached_primary_test).toBe(true);
      expect(campaign.primary_test_evidence_rows).toBeNull();
      expect(campaign.keys.primary_test_evidence).toBe(false);
    }));
});

describe("a record the reader is asked to re-read", () => {
  it("reports the bytes it read, not the bytes it read last time", () =>
    withScratch((root) => {
      const path = writeRecord(root, "P1-REAL-0001", realRecord("P1-REAL-0001"));
      const first = readChain(root).campaigns[0].record_sha256;
      appendFileSync(path, "\n");
      // A mtime bump makes the change unambiguous even on a filesystem with coarse timestamps.
      const later = new Date(Date.now() + 1000);
      utimesSync(path, later, later);
      const second = readChain(root).campaigns[0];
      expect(second.record_sha256).not.toBe(first);
      expect(second.record_bytes).toBe(statSync(path).size);
    }));
});
