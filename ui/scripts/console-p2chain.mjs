/**
 * The Phase-1 REAL campaign chain — the records at
 * `data/reports/phase1/P1-REAL-<campaign id>/record.json` (the P2 chain panel's data layer).
 *
 * ## What the chain is, and why nothing in the console surfaced it
 *
 * `phase1.campaign.run_p2_campaign` — the Phase-1 real discovery entry — persists one record per
 * campaign through `write_campaign_record(record, directory=campaign_directory(site.root))`
 * (`specs/p2_design.md` §13.9): the canonical JSON the CLI's printed SHA-256 is taken over, at
 * `data/reports/phase1/<campaign_id>/record.json`, **beside** the campaign's `world/`. The
 * Campaigns panel reads the C6 records (`--records-out`) and the Trials panel reads the registry;
 * neither reads these. This module reads them, and only them.
 *
 * The root is a conventional path, not a guessed one: the entry derives the campaign directory from
 * the world root, whose parent is `data/reports/phase1` (gitignored, like every other detail
 * artifact). `--chain-root` overrides it.
 *
 * ## What is rendered, and what is refused
 *
 * Per campaign, from the record's own keys, and never from a derivation:
 *
 *  - the **identity** — `campaign_id` (which IS the directory's name; a record stating a different
 *    one is a disagreement, surfaced rather than resolved), `code_commit`, `design`, `design_role`,
 *    `scale`, the frozen `spec_path`/`spec_sha256` and the **world identity cells** (`world`,
 *    `world_root`, and the two world digests the record carries in `generator_parameters`);
 *  - the **`rounds` block** (§14, §16.3) — written exactly when the campaign declared more than one
 *    round, so a single-round record states none and the panel says that rather than showing a 1;
 *  - the **`budget` block** verbatim, and the ceiling's own three keys
 *    (`hypothesis_proposals_drawn` / `_admitted` / `_refused_by_ceiling`) which §16.1 writes
 *    **exactly when a refusal fired** — their absence means nothing was refused;
 *  - the **`pipeline_exits`** map (`stage:code` → count) and the same rows grouped by their own
 *    stage prefix, which is the only aggregation this module performs: counting the record's own
 *    rows;
 *  - the **evaluation stage row** (`stages[]`, name `evaluation`) — attempted / completed / failed
 *    and the record's own `failure_reason` — and the **`evaluation_failures`** rows that carry the
 *    evidence behind those failures;
 *  - **promotion** (`R_b`, `I_b`, `final_decision`), the **`critic`** block (C6-R15's propose-stage
 *    filter: reviewed / accepted / refused, the per-check counts and the board) and the **`reuse`**
 *    block when declared (§15, §16.5), its `misses` breakdown included;
 *  - **runtime/cost** ([G p.25] "publish runtime and cost alongside error/power estimates") when the
 *    record carries it — the Phase-1 real path fills it with measured terms (§16.4); **workers** and
 *    **cache** ([G p.32]).
 *
 * No performance number exists in these records and none is implied: `R_b`/`I_b` are promotion
 * counts, the pass rates live in `stages`/`candidate_level_pass_rates`, and a rate over an empty
 * denominator is null with its reason — never a zero.
 *
 * ## The one statistic this module refuses to compute
 *
 * The chain summary reports the campaigns listed and each campaign's exits counted by stage. It does
 * **not** publish a union of evaluated canonical hashes: a record carries a canonical hash only for
 * a row it states (a FAILED evaluation in `evaluation_failures`, a reused evaluation in `reuse`),
 * never the set of its evaluated specifications. That set is the C1 registry's
 * (`trial_attempt.canonical_hash`, [G p.26]), which the Trials panel already owns, and PD61 forbids
 * a second panel deriving the same statistic. `summary.evaluated_canonical_hashes` states exactly
 * that.
 *
 * READ-ONLY: this module opens nothing for writing and creates no file.
 */
import { readdirSync, statSync } from "node:fs";
import { readJsonFile } from "./console-campaigns.mjs";

/** The documented chain root (gitignored). */
export const DEFAULT_CHAIN_ROOT = "data/reports/phase1";

/** The campaign-id prefix of the Phase-1 real chain. The directory's name IS the campaign id. */
export const CHAIN_PREFIX = "P1-REAL-";

/** The record's file name inside a campaign directory (`specs/p2_design.md` §13.9). */
export const RECORD_FILENAME = "record.json";

/** Why a record's evaluated-hash union is not computed here. Stated once, rendered verbatim. */
export const EVALUATED_HASHES_AUTHORITY = {
  carried_by_the_records: false,
  authority: "the C1 registry: trial_attempt.canonical_hash, which the Trials panel reads",
  note:
    "these records carry a canonical hash only for a row they state — a FAILED evaluation " +
    "(evaluation_failures[].canonical_hash) or a reused evaluation (reuse.reused[].canonical_hash) — " +
    "never the set of the campaign's evaluated specifications. A union computed here would be a " +
    "statistic the records do not carry, so the console leaves it to the Trials panel.",
};

/**
 * The campaign directories under `chainRoot`, in campaign-id order.
 *
 * A name matching the prefix that is not a directory is reported in `invalid` rather than skipped
 * silently (the campaign-records reader's precedent: one bad entry never blanks the panel).
 * Following a symlink is deliberate — `statSync` resolves it — because the world root a campaign
 * names may legitimately be linked; the record read then decides what is readable.
 */
export function listChainCampaignIds(chainRoot) {
  let names;
  try {
    names = readdirSync(chainRoot);
  } catch (error) {
    return { ok: false, reason: "absent", error: messageOf(error), ids: [], invalid: [] };
  }

  const ids = [];
  const invalid = [];
  for (const name of names) {
    if (!name.startsWith(CHAIN_PREFIX)) continue;
    let stats;
    try {
      stats = statSync(`${chainRoot}/${name}`);
    } catch (error) {
      invalid.push(`${name} could not be inspected: ${messageOf(error)}`);
      continue;
    }
    if (!stats.isDirectory()) {
      invalid.push(`${name} is not a directory, so it holds no ${RECORD_FILENAME}`);
      continue;
    }
    ids.push(name);
  }
  // The ids are zero-padded, so a byte-wise compare is the numeric order, and it never depends on
  // the locale. Nothing else is sorted: the panel's order is the chain's own.
  ids.sort((left, right) => (left < right ? -1 : left > right ? 1 : 0));
  return { ok: true, ids, invalid };
}

/**
 * The whole chain: every campaign directory, in order, with the record it holds (or the reason it
 * holds none), plus the summary over those records.
 *
 * A missing root is `available: false` — the chain has not started, which is not the same statement
 * as an empty chain. A root with no matching directory is an empty chain and says so.
 */
export function readChain(chainRoot) {
  const listed = listChainCampaignIds(chainRoot);
  if (!listed.ok) {
    return {
      available: false,
      reason: listed.reason,
      error: listed.error ?? null,
      path: chainRoot,
      prefix: CHAIN_PREFIX,
      record_filename: RECORD_FILENAME,
    };
  }

  const campaigns = [];
  const invalid = [...listed.invalid];
  for (const campaignId of listed.ids) {
    const recordPath = `${chainRoot}/${campaignId}/${RECORD_FILENAME}`;
    campaigns.push(readChainRecord(campaignId, recordPath));
  }

  return {
    available: true,
    root: { path: chainRoot, campaigns: campaigns.length, prefix: CHAIN_PREFIX, record_filename: RECORD_FILENAME },
    campaigns,
    invalid,
    summary: summariseChain(campaigns),
  };
}

/** The record's state, decided before its bytes are parsed: five states, never collapsed. */
function readChainRecord(campaignId, recordPath) {
  let stats;
  try {
    stats = statSync(recordPath);
  } catch (error) {
    // The ordinary "not produced yet": the campaign directory exists and no record was written.
    return summariseChainRecord(null, { campaignId, recordPath, state: "absent", error: messageOf(error) });
  }
  if (!stats.isFile()) {
    return summariseChainRecord(null, { campaignId, recordPath, state: "not_a_file", error: "not a regular file" });
  }
  const file = readJsonFile(recordPath);
  if (!file.present) {
    // The file is there and this module refused it (its byte ceiling, most likely). That is NOT
    // "not produced yet", and reporting it as one would be a lie about a record that exists.
    return summariseChainRecord(null, { campaignId, recordPath, state: "refused", error: file.error ?? null });
  }
  if (file.parse_error !== null) {
    return summariseChainRecord(null, { campaignId, recordPath, file, state: "unparseable", error: file.parse_error });
  }
  return summariseChainRecord(file.body, { campaignId, recordPath, file, state: "present" });
}

/**
 * The chain's summary over the records themselves.
 *
 * Counts of the rows this module read (campaigns listed, and the record states beside it) and, per
 * campaign, the exits counted by their own stage prefix. The evaluated-hash union is NOT computed —
 * see :data:`EVALUATED_HASHES_AUTHORITY`, which the payload carries verbatim.
 */
export function summariseChain(campaigns) {
  const countOfState = (state) => campaigns.filter((campaign) => campaign.record_state === state).length;
  return {
    campaigns_listed: campaigns.length,
    records_parsed: countOfState("present"),
    records_absent: countOfState("absent"),
    records_unparseable: countOfState("unparseable"),
    // A record that exists and was refused, or a path that is not a file: not a run with no record.
    records_not_readable: countOfState("refused") + countOfState("not_a_file"),
    by_campaign: campaigns.map((campaign) => ({
      campaign_id: campaign.campaign_id,
      record_state: campaign.record_state,
      exits_by_stage: campaign.exits === null ? null : campaign.exits.by_stage,
    })),
    // A union of evaluated canonical hashes is the registry's to publish (see the note above).
    evaluated_canonical_hashes: { ...EVALUATED_HASHES_AUTHORITY },
  };
}

/**
 * One campaign's row, flattened to what the panel renders. Every field is the record's own key or a
 * directory listing; nothing is computed across records.
 *
 * `record_state` is one of `"present"`, `"unparseable"`, `"refused"`, `"absent"`, `"not_a_file"`.
 * Only `"absent"` means the campaign has written no record yet; the others each say their own thing.
 *
 * @param {unknown} record      the parsed record, or `null` when there is none to parse
 * @param {object} where        `{campaignId, recordPath, file, state, error}`
 */
export function summariseChainRecord(record, { campaignId, recordPath, file = null, state = "absent", error = null }) {
  const body = isObject(record) ? record : null;
  const stated = body === null ? null : body.campaign_id;
  const statedCampaignId = typeof stated === "string" ? stated : null;
  const generator = body !== null && isObject(body.generator_parameters) ? body.generator_parameters : null;
  const generatorValues = generator !== null && isObject(generator.values) ? generator.values : null;
  const worldHash = generatorValues === null ? null : stringOrNull(generatorValues.tables_world_hash);
  const tablesHash = generator === null ? null : stringOrNull(generator.tables_hash);
  const stages = body !== null && Array.isArray(body.stages) ? body.stages : null;

  return {
    campaign_id: campaignId,
    // The record's state, and its provenance: the path always, the bytes when a file was read.
    record_state: state,
    record_path: recordPath,
    record_sha256: file === null ? null : file.sha256,
    record_bytes: file === null ? null : file.bytes,
    record_mtime_utc: file === null ? null : file.mtime_utc,
    // Why the record is not readable, in the reader's own words. `null` when a record was parsed.
    record_error: state === "present" ? null : error,
    // A record that names a different campaign id than its directory is a disagreement between two
    // sources: it is reported, never resolved in either direction (the Trials panel's precedent).
    stated_campaign_id: statedCampaignId,
    campaign_id_matches_directory: statedCampaignId === null ? null : statedCampaignId === campaignId,
    // Which of the blocks this record actually carries. A key that is absent is a state, not a zero.
    keys:
      body === null
        ? null
        : {
            code_commit: "code_commit" in body,
            design: "design" in body,
            design_role: "design_role" in body,
            scale: "scale" in body,
            stages: "stages" in body,
            budget: "budget" in body,
            critic: "critic" in body,
            promotion: "promotion" in body,
            rounds: "rounds" in body,
            reuse: "reuse" in body,
            runtime_cost: "runtime_cost" in body,
            workers: "workers" in body,
            cache: "cache" in body,
            pipeline_exits: "pipeline_exits" in body,
            evaluation_failures: "evaluation_failures" in body,
            generator_parameters: "generator_parameters" in body,
          },

    code_commit: body === null ? null : stringOrNull(body.code_commit),
    design: body === null ? null : stringOrNull(body.design),
    design_role: body === null ? null : stringOrNull(body.design_role),
    scale: body === null ? null : stringOrNull(body.scale),
    spec: {
      path: body === null ? null : stringOrNull(body.spec_path),
      sha256: body === null ? null : stringOrNull(body.spec_sha256),
      status_required: body === null ? null : stringOrNull(body.spec_status_required),
    },

    // The world's identity: the id the record names, the root it names, and the two digests it
    // carries. A campaign's record and its tables are cross-referenced by exactly these cells.
    world: {
      world_id: body === null ? null : stringOrNull(body.world),
      world_root: body === null ? null : stringOrNull(body.world_root),
      tables_world_hash: worldHash,
      world_kind: generatorValues === null ? null : stringOrNull(generatorValues.world_kind),
      generator_tables_hash: tablesHash,
      // Both digests are the record's own; a reader checking them against each other is the point.
      tables_hash_matches_world_hash: tablesHash === null || worldHash === null ? null : tablesHash === worldHash,
    },

    rounds: body === null ? null : summariseRounds(body.rounds),
    budget: body === null ? null : summariseBudget(body.budget),
    exits: body === null ? null : summariseExits(body.pipeline_exits),
    evaluations: summariseEvaluations(stages),
    evaluation_failures: body === null ? null : summariseEvaluationFailures(body.evaluation_failures),
    promotion: body === null ? null : summarisePromotion(body.promotion),
    critic: body !== null && isObject(body.critic) ? summariseCritic(body.critic) : null,
    critic_version: body === null ? null : stringOrNull(body.critic_version),
    reuse: body !== null && isObject(body.reuse) ? summariseReuse(body.reuse) : null,
    // `null` here is the certified paths' own behaviour (the C6 runner and the fixtures pass no
    // measurements): the panel names the field and says the record states no measurement rather
    // than printing a zero.
    runtime_cost: body !== null && isObject(body.runtime_cost) ? body.runtime_cost : null,
    // The [G p.32] evidence: how the evaluations ran (count, mode, reason, cap) and what the panel
    // cache did (version, world digest, hits/misses) — the record's own blocks, verbatim.
    workers: body !== null && isObject(body.workers) ? body.workers : null,
    cache: body !== null && isObject(body.cache) ? body.cache : null,
  };
}

/** The `rounds` block (§14): written exactly when the campaign declared more than one round. */
function summariseRounds(raw) {
  if (!isObject(raw)) return null;
  const perRound = Array.isArray(raw.per_round)
    ? raw.per_round.filter(isObject).map((row) => ({
        index: numberOrNull(row.index),
        proposed: numberOrNull(row.proposed),
        drawn: numberOrNull(row.drawn),
        admitted: numberOrNull(row.admitted),
        refused_by_ceiling: numberOrNull(row.refused_by_ceiling),
        reviewed: numberOrNull(row.reviewed),
        accepted: numberOrNull(row.accepted),
        refused: numberOrNull(row.refused),
        rejected_per_check: isObject(row.rejected_per_check) ? row.rejected_per_check : null,
        evaluated: numberOrNull(row.evaluated),
        failed: numberOrNull(row.failed),
        screened: numberOrNull(row.screened),
        kept: numberOrNull(row.kept),
        repeated_specifications: numberOrNull(row.repeated_specifications),
        stopped_families: numberOrNull(row.stopped_families),
      }))
    : null;
  return {
    count: numberOrNull(raw.count),
    stop_reason: stringOrNull(raw.stop_reason),
    drawn: numberOrNull(raw.drawn),
    admitted: numberOrNull(raw.admitted),
    refused_by_ceiling: numberOrNull(raw.refused_by_ceiling),
    per_round: perRound,
  };
}

/**
 * The `budget` block: the record's own keys verbatim, plus the declared-hypothesis ceiling's three
 * keys, which §16.1 writes **exactly when a refusal fired**.
 *
 * `hypothesis_proposals` keeps its documented meaning — the proposals that entered the pipeline —
 * and is never re-read as the ceiling's own number.
 */
function summariseBudget(raw) {
  if (!isObject(raw)) return null;
  const refusedKey = "hypothesis_proposals_refused_by_ceiling";
  return {
    block: { ...raw },
    // The refusal's own evidence. `stated: false` means nothing was refused — which is why the
    // three keys are absent, not why they are unknown.
    ceiling: {
      stated: refusedKey in raw,
      drawn: numberOrNull(raw.hypothesis_proposals_drawn),
      admitted: numberOrNull(raw.hypothesis_proposals_admitted),
      refused_by_ceiling: numberOrNull(raw[refusedKey]),
    },
  };
}

/**
 * The `pipeline_exits` map, and the same rows grouped by their own stage prefix.
 *
 * A key is `"<stage>:<code>"` (§13.9); the split is at the FIRST colon, so a code that itself
 * contains a colon stays with its code. `by_stage` counts the record's own rows — no other
 * arithmetic exists in this module — and no total is published.
 */
function summariseExits(raw) {
  if (!isObject(raw)) return null;
  const rows = [];
  const byStage = {};
  for (const [key, count] of Object.entries(raw)) {
    const at = key.indexOf(":");
    const stage = at === -1 ? key : key.slice(0, at);
    const code = at === -1 ? null : key.slice(at + 1);
    rows.push({ key, stage, code, count });
    if (Number.isFinite(count)) byStage[stage] = (byStage[stage] ?? 0) + count;
  }
  return { rows, by_stage: byStage };
}

/** The record's own evaluation stage row: what ran, what completed and why the rest did not. */
function summariseEvaluations(stages) {
  if (stages === null) return null;
  const row = stages.find((stage) => isObject(stage) && stage.name === "evaluation");
  if (row === undefined) return null;
  return {
    attempted: numberOrNull(row.evaluations_attempted),
    completed: numberOrNull(row.evaluations_completed),
    failed: numberOrNull(row.evaluations_failed),
    failure_reason: stringOrNull(row.failure_reason),
    // The record's own note when a failure reason is null: "no_failure_in_this_campaign" is a
    // statement, not a missing value.
    failure_reason_reason: stringOrNull(row.failure_reason_reason),
  };
}

/**
 * The `evaluation_failures` rows: the evidence behind each failed evaluation ([G p.26]'s attempt
 * ids and canonical hashes). `null` means the record states no such block at all — a record written
 * before the block existed — while `[]` means it states that nothing failed.
 */
function summariseEvaluationFailures(raw) {
  if (!Array.isArray(raw)) return null;
  return raw.filter(isObject).map((row) => ({
    attempt_id: stringOrNull(row.attempt_id),
    family: stringOrNull(row.family),
    canonical_hash: stringOrNull(row.canonical_hash),
    code: stringOrNull(row.code),
    detail: stringOrNull(row.detail),
  }));
}

/** The promotion block. `I_b` is the campaign error event `1[R_b > 0]`, as the record states it. */
function summarisePromotion(raw) {
  if (!isObject(raw)) return null;
  return {
    R_b: numberOrNull(raw.R_b),
    I_b: numberOrNull(raw.I_b),
    final_decision: raw.final_decision ?? null,
    final_decision_reason: stringOrNull(raw.final_decision_reason),
  };
}

/** The `critic` block (C6-R15): the propose-stage filter's own record. */
function summariseCritic(raw) {
  const board = Array.isArray(raw.board)
    ? raw.board.filter(isObject).map((row) => ({
        attempt_id: stringOrNull(row.attempt_id),
        family: stringOrNull(row.family),
        variant: stringOrNull(row.variant),
        accepted: row.accepted === true,
        failed_checks: Array.isArray(row.failed_checks) ? row.failed_checks : null,
        detail: stringOrNull(row.detail),
      }))
    : null;
  return {
    reviewed: numberOrNull(raw.reviewed),
    reviewed_reason: stringOrNull(raw.reviewed_reason),
    accepted: numberOrNull(raw.accepted),
    refused: numberOrNull(raw.refused),
    refused_per_check: isObject(raw.refused_per_check) ? raw.refused_per_check : null,
    role: stringOrNull(raw.role),
    // The filter cannot promote (PD54). The record states it; the panel repeats the record's value
    // rather than asserting its own.
    overrides_promotion: typeof raw.overrides_promotion === "boolean" ? raw.overrides_promotion : null,
    board,
  };
}

/**
 * The `reuse` block (§15): what a reuse-enabled campaign reused, from where, and the resolver's own
 * miss breakdown (§16.5) — the three reasons a zero could not previously be told apart.
 */
function summariseReuse(raw) {
  const reused = Array.isArray(raw.reused)
    ? raw.reused.filter(isObject).map((row) => ({
        attempt_id: stringOrNull(row.attempt_id),
        canonical_hash: stringOrNull(row.canonical_hash),
        trial_id: stringOrNull(row.trial_id),
        prior_attempt_id: stringOrNull(row.prior_attempt_id),
        prior_campaign_id: stringOrNull(row.prior_campaign_id),
      }))
    : null;
  return {
    declared: raw.declared === true,
    evaluations_reused: numberOrNull(raw.evaluations_reused),
    reason: stringOrNull(raw.reason),
    reused,
    // A plain count map the resolver writes: resolutions = reused + the three miss reasons. Rendered
    // as the record states it, one row per key.
    misses: isObject(raw.misses) ? { ...raw.misses } : null,
  };
}

function isObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function stringOrNull(value) {
  return typeof value === "string" ? value : null;
}

function numberOrNull(value) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error);
}
