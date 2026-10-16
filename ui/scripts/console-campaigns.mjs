/**
 * The C6 campaign records and the Gate C record (the Campaigns panel's data layer).
 *
 * ## Where campaign records come from, and why the path is a convention
 *
 * `make calibrate` writes NO file unless `--records-out <path>` is passed; its `--out-dir`
 * (`data/reports/campaigns`) is the world-table root, not a records file. So the console cannot
 * guess a path — it states one. The convention this console documents and reads is:
 *
 * ```bash
 * uv run python -m aiquant.campaigns.cli --command calibrate \
 *     --records-out data/reports/campaigns/records.json --out-dir data/reports/campaigns
 * ```
 *
 * and the panel's default is exactly `data/reports/campaigns/records.json` (gitignored, like every
 * other detail artifact). `--records-path` overrides it. The file is a top-level JSON ARRAY of
 * campaign records, which is `PhaseResult.records_json()` verbatim.
 *
 * The Gate C record is read from its fixed, committed location `reports/gate_c/gate_c.json`. It does
 * not exist yet — the real command refuses with `SPEC_NOT_FROZEN` while the spec is `DRAFT_v1`, and
 * `reports/gate_c/README.md` is explicit that no placeholder may be mistaken for a record.
 *
 * ## What is rendered, and what is refused
 *
 * Per campaign, from the record's own keys:
 *
 *  - **stage counts** — `record.stages[]`, the eight stage rows the writer already derived,
 *    including the nulls and their `null_reasons` (a rate over an empty denominator is `None` plus a
 *    reason, never a zero, and the panel keeps that distinction);
 *  - **the `critic` block** (C6-R15) — `reviewed`, `accepted`, `refused`, `refused_per_check` and the
 *    per-proposal `board[]` (`attempt_id`, `family`, `variant`, `accepted`, `failed_checks`,
 *    `detail`). The block is written by the propose-stage filter; a record produced before the
 *    filter was wired has NO `critic` key, and the panel says "the record states no critic block"
 *    rather than showing a zero;
 *  - **promotions** — `record.promotion.R_b` and `I_b`, and `record.reached_primary_test`;
 *  - **runtime/cost** — `record.runtime_cost` when present. The Phase-1 real campaign entry
 *    (`phase1.campaign.run_p2_campaign`) fills it with **measured** terms (`specs/p2_design.md`
 *    §16.4), while a record built by the certified runner — the C6 phases and the fixture campaigns
 *    — passes no measurements and so carries `null`. For a record that carries none, the panel
 *    renders "the record states no runtime measurement" and names the field rather than showing a
 *    zero: a missing measurement is not a measurement of zero.
 *
 * No arithmetic is performed here beyond reading a value the record states.
 */
import { readFileSync, statSync } from "node:fs";
import { createHash } from "node:crypto";

/** The documented default records path (gitignored). */
export const DEFAULT_RECORDS_PATH = "data/reports/campaigns/records.json";

/** The Gate C record's fixed, committed location. */
export const GATE_C_PATH = "reports/gate_c/gate_c.json";

/** The Gate C record's 21 required top-level properties (`reports/gate_c/record_schema.json`). */
export const GATE_C_REQUIRED = [
  "schema_version",
  "record_type",
  "status",
  "spec",
  "code_commit",
  "seed_manifest_sha256",
  "partition_lock",
  "gates",
  "certification",
  "campaigns_reaching_primary_test",
  "power",
  "accounting_fixtures_verdict",
  "structural_traps_verdict",
  "runtime_and_cost",
  "certified_budget",
  "exceptions",
  "sign_offs",
  "limitations",
  "s_item_evidence",
  "determinism",
  "enduring_rule",
];

/** The eight stage names the writer emits, in order, for a compact rendering. */
export const STAGE_ORDER = [
  "admission",
  "dedup",
  "evaluation",
  "feasibility_screen",
  "cost_screen",
  "neighborhood_study",
  "primary_test",
  "freeze_rule",
  "shortlist_cap",
];

/**
 * Read one JSON file beneath the repository root, with its provenance.
 *
 * Absence is a state; a malformed file is an error. A file larger than `maxBytes` is refused rather
 * than loaded, so a runaway artifact cannot take the service down.
 */
export function readJsonFile(absolutePath, { maxBytes = 64 * 1024 * 1024 } = {}) {
  let stats;
  try {
    stats = statSync(absolutePath);
  } catch (error) {
    return { present: false, error: messageOf(error) };
  }
  if (!stats.isFile()) return { present: false, error: "not a regular file" };
  if (stats.size > maxBytes) {
    return { present: false, error: `refused: ${stats.size} bytes exceeds the ${maxBytes}-byte read ceiling` };
  }
  let bytes;
  try {
    bytes = readFileSync(absolutePath);
  } catch (error) {
    return { present: false, error: messageOf(error) };
  }
  const sha256 = createHash("sha256").update(bytes).digest("hex");
  let body;
  try {
    body = JSON.parse(bytes.toString("utf8"));
  } catch (error) {
    return {
      present: true,
      sha256,
      bytes: bytes.length,
      mtime_utc: new Date(stats.mtimeMs).toISOString(),
      parse_error: messageOf(error),
      body: null,
    };
  }
  return {
    present: true,
    sha256,
    bytes: bytes.length,
    mtime_utc: new Date(stats.mtimeMs).toISOString(),
    parse_error: null,
    body,
  };
}

/**
 * The campaign-records collection: every record, with its stage counts, critic block and promotions.
 *
 * A record that is not an object, or that is missing the keys a panel needs, is quarantined into
 * `invalid` with its index — one bad record never blanks the panel.
 */
export function readCampaigns(absolutePath) {
  const file = readJsonFile(absolutePath);
  if (!file.present) {
    return { available: false, reason: "absent", error: file.error ?? null, path: absolutePath };
  }
  if (file.parse_error !== null) {
    return { available: false, reason: "unparseable", error: file.parse_error, source: sourceOf(file, absolutePath) };
  }
  if (!Array.isArray(file.body)) {
    return {
      available: false,
      reason: "not_an_array",
      error: "the campaign-records file is not a JSON array (PhaseResult.records_json() writes one)",
      source: sourceOf(file, absolutePath),
    };
  }

  const records = [];
  const invalid = [];
  file.body.forEach((raw, index) => {
    if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
      invalid.push(`records[${index}] is not an object`);
      return;
    }
    records.push(summariseCampaign(raw));
  });

  return {
    available: true,
    source: sourceOf(file, absolutePath),
    count: records.length,
    records,
    invalid,
  };
}

/** One campaign record, flattened to what the panel renders. Nothing is computed across records. */
export function summariseCampaign(record) {
  const stages = Array.isArray(record.stages) ? record.stages : null;
  const promotion = isObject(record.promotion) ? record.promotion : null;
  const critic = isObject(record.critic) ? record.critic : null;
  const budget = isObject(record.budget) ? record.budget : null;
  const passRates = Array.isArray(record.candidate_level_pass_rates) ? record.candidate_level_pass_rates : null;

  return {
    campaign_id: typeof record.campaign_id === "string" ? record.campaign_id : null,
    world_id: typeof record.world === "string" ? record.world : null,
    design: typeof record.design === "string" ? record.design : null,
    design_role: typeof record.design_role === "string" ? record.design_role : null,
    scale: typeof record.scale === "string" ? record.scale : null,
    campaign_seed: typeof record.campaign_seed === "number" ? record.campaign_seed : null,
    code_commit: typeof record.code_commit === "string" ? record.code_commit : null,
    spec_path: typeof record.spec_path === "string" ? record.spec_path : null,
    spec_sha256: typeof record.spec_sha256 === "string" ? record.spec_sha256 : null,
    reached_primary_test: record.reached_primary_test === true,
    // The writer's own stage rows, verbatim: reaching/rejected/passed and every null reason.
    stages,
    stage_names: stages === null ? null : stages.map((stage) => (isObject(stage) ? stage.name ?? null : null)),
    candidate_level_pass_rates: passRates,
    // The critic block (C6-R15). Absent on a record written before the filter was wired.
    critic: critic === null ? null : summariseCritic(critic),
    // Promotions. R_b is the promoted count; I_b is the campaign error event 1[R_b > 0].
    promotion:
      promotion === null
        ? null
        : {
            R_b: promotion.R_b ?? null,
            I_b: promotion.I_b ?? null,
            final_decision: promotion.final_decision ?? null,
            final_decision_reason: promotion.final_decision_reason ?? null,
          },
    budget,
    // Families, when the record states them.
    frozen_families: Array.isArray(record.frozen_families) ? record.frozen_families : null,
    held_families: Array.isArray(record.held_families) ? record.held_families : null,
    // Runtime/cost, when the record carries it. The Phase-1 real path fills it with measured terms
    // (§16.4); the certified paths write `null`, so the panel names the field and says the record
    // states no measurement rather than printing a zero.
    runtime_cost: isObject(record.runtime_cost) ? record.runtime_cost : null,
    runtime_cost_key_present: "runtime_cost" in record,
    // Provenance of the campaign's own run.
    proposer_policy_version: typeof record.proposer_policy_version === "string" ? record.proposer_policy_version : null,
    proposer_seed: record.proposer_seed ?? null,
    proposer_seed_reason: record.proposer_seed_reason ?? null,
    critic_version: typeof record.critic_version === "string" ? record.critic_version : null,
    prompt_hash: record.prompt_hash ?? null,
    prompt_hash_reason: record.prompt_hash_reason ?? null,
    hypothesis_families: isObject(record.hypothesis_families) ? record.hypothesis_families : null,
  };
}

/** The `critic` block, exactly as `CriticReview.to_mapping()` writes it. */
function summariseCritic(critic) {
  const board = Array.isArray(critic.board) ? critic.board : null;
  return {
    reviewed: typeof critic.reviewed === "number" ? critic.reviewed : null,
    reviewed_reason: critic.reviewed_reason ?? null,
    accepted: typeof critic.accepted === "number" ? critic.accepted : null,
    refused: typeof critic.refused === "number" ? critic.refused : null,
    refused_per_check: isObject(critic.refused_per_check) ? critic.refused_per_check : null,
    board:
      board === null
        ? null
        : board.filter(isObject).map((row) => ({
            attempt_id: row.attempt_id ?? null,
            family: row.family ?? null,
            variant: row.variant ?? null,
            accepted: row.accepted === true,
            failed_checks: Array.isArray(row.failed_checks) ? row.failed_checks : null,
            detail: typeof row.detail === "string" ? row.detail : null,
          })),
  };
}

/**
 * Read the Gate C record when it exists, and always report which of its 21 required properties are
 * present. A missing record is the README's own declared state, not a failure of the console.
 */
export function readGateC(absolutePath) {
  const file = readJsonFile(absolutePath);
  if (!file.present) {
    return {
      available: false,
      reason: "absent",
      error: file.error ?? null,
      path: absolutePath,
      required: GATE_C_REQUIRED,
    };
  }
  if (file.parse_error !== null) {
    return { available: false, reason: "unparseable", error: file.parse_error, path: absolutePath, required: GATE_C_REQUIRED };
  }
  const body = isObject(file.body) ? file.body : null;
  const present = body === null ? [] : GATE_C_REQUIRED.filter((key) => key in body);
  const missing = GATE_C_REQUIRED.filter((key) => !present.includes(key));

  return {
    available: true,
    source: sourceOf(file, absolutePath),
    required: GATE_C_REQUIRED,
    present_properties: present,
    missing_properties: missing,
    // Selected blocks, read as the record states them — never recomputed.
    status: body?.status ?? null,
    record_type: body?.record_type ?? null,
    spec: isObject(body?.spec) ? body.spec : null,
    code_commit: body?.code_commit ?? null,
    partition_lock: isObject(body?.partition_lock) ? body.partition_lock : null,
    gates: isObject(body?.gates) ? body.gates : null,
    certification: body?.certification ?? null,
    campaigns_reaching_primary_test: body?.campaigns_reaching_primary_test ?? null,
    power: isObject(body?.power) ? body.power : null,
    accounting_fixtures_verdict: body?.accounting_fixtures_verdict ?? null,
    structural_traps_verdict: body?.structural_traps_verdict ?? null,
    // The [G p.32] measurement block is exactly {runtime_hours, cost_note}.
    runtime_and_cost: isObject(body?.runtime_and_cost) ? body.runtime_and_cost : null,
    certified_budget: isObject(body?.certified_budget) ? body.certified_budget : null,
    exceptions: Array.isArray(body?.exceptions) ? body.exceptions : null,
    sign_offs: Array.isArray(body?.sign_offs) ? body.sign_offs : null,
    limitations: body?.limitations ?? null,
    s_item_evidence: isObject(body?.s_item_evidence) ? body.s_item_evidence : null,
    determinism: isObject(body?.determinism) ? body.determinism : null,
    enduring_rule: body?.enduring_rule ?? null,
  };
}

function sourceOf(file, absolutePath) {
  return {
    path: absolutePath,
    sha256: file.sha256,
    bytes: file.bytes,
    mtime_utc: file.mtime_utc,
  };
}

function isObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error);
}
