/**
 * The console API's payload shapes, as TypeScript types.
 *
 * These mirror `ui/scripts/console-*.mjs` field for field. They are declared rather than inferred
 * so a panel cannot read a field the service does not send: a typo becomes a compile error rather
 * than an `undefined` on screen.
 *
 * Every optional field is optional because the SOURCE may not state it — an absent key means the
 * record does not carry the value, which the panels render as "the record states no …", never as a
 * zero.
 */

/** The provenance every response carries for the bytes it read. */
export interface SourceRef {
  path: string;
  sha256: string;
  bytes: number;
  mtime_utc: string;
}

/* ------------------------------------- /console/about ---------------------------------------- */

export interface AboutPayload {
  service: string;
  read_only: boolean;
  methods: string[];
  endpoints: { path: string; what: string }[];
  guarantees: string[];
  roots: Record<string, string | null>;
  tail_bytes: number;
  candidate_limit: number;
}

/* ------------------------------------ /console/overview ------------------------------------- */

export interface OverviewPayload {
  as_of_utc: string;
  activity: { recorded: boolean; manifest_path: string; jobs: number; running: number; invalid_entries: number };
  trials: {
    available: boolean;
    reason: string | null;
    candidates: number;
    promoted: number;
    source: SourceRef | null;
    schema: { user_version: number | null; expected_user_version: number; tables: number; missing_tables: string[] } | null;
  };
  findings: { holdout_reads_recorded: number | null };
  campaigns: {
    available: boolean;
    reason: string | null;
    records: number | null;
    source: SourceRef | null;
    gate_c_available: boolean;
    gate_c_status: string | null;
    gate_c_present_properties: number;
    gate_c_required_properties: number;
  };
}

/* ------------------------------------ /console/activity ------------------------------------- */

/** The liveness verdicts, as the service's own vocabulary. */
export type LivenessVerdict =
  | "running"
  | "running_stalled"
  | "running_unconfirmed"
  | "not_running"
  | "unknown"
  | "error";

export interface JobArtifact {
  path: string;
  state: "present" | "absent" | "refused" | "not_a_file";
  /** Why the artifact is not present. Absent on a served artifact, where there is nothing to explain. */
  basis?: string | null;
  bytes?: number;
  mtime_utc?: string;
  url?: string;
}

export interface JobLog {
  declared_path: string;
  present: boolean;
  error: string | null;
  mtime_utc: string | null;
  seconds_since_last_write: number | null;
  byte_range: { start: number; end: number; total_bytes: number; returned_bytes: number } | null;
  truncated: boolean | null;
  text: string | null;
}

export interface JobStatus {
  id: string;
  label: string;
  phase: string;
  command: string;
  started_at_utc: string;
  expected_completion_utc: string | null;
  notes: string | null;
  pid: number | null;
  pid_source: string | null;
  pid_file: string | null;
  pid_alive: boolean | null;
  verdict: LivenessVerdict;
  verdict_basis: string;
  log: JobLog;
  /** True when the log grew or was written between the last two observations; null until then. */
  log_advancing: boolean | null;
  observed_window_seconds: number | null;
  /** Null when the start time is unparseable OR lies in the future — see `started_in_future`. */
  elapsed_seconds: number | null;
  /** True when the declared start time is later than the reading, which usually means a local time was written as UTC. */
  started_in_future: boolean;
  /** A reason for a null `elapsed_seconds`, or null. */
  elapsed_note: string | null;
  artifacts: JobArtifact[];
}

export interface ActivityPayload {
  as_of_utc: string;
  recorded: boolean;
  reason: string | null;
  error: string | null;
  manifest: { path: string; present?: boolean; bytes?: number; mtime_utc?: string };
  jobs: JobStatus[];
  invalid_entries: string[];
  tail_bytes: number;
  liveness_note: string;
}

/* ------------------------------------- /console/trials -------------------------------------- */

export interface CandidateStateTransition {
  event_id: number;
  from_state: string | null;
  to_state: string;
  created_at_utc: string;
}

/**
 * One [G p.28] hypothesis-card entry, when the service exposes the card as a mapping.
 *
 * A field with no value carries the registry's own null reason; the two are rendered side by side
 * and a missing reason is never invented.
 */
export interface CandidateCardField {
  value?: string | null;
  null_reason?: string | null;
}

export interface Candidate {
  attempt_id: string;
  trial_id: string | null;
  hypothesis_id: string;
  campaign_id: string;
  canonical_hash: string | null;
  canonical_hash_reason_code: string | null;
  state: string;
  state_source: string;
  derived_state: string | null;
  derived_state_source: string | null;
  state_transitions: CandidateStateTransition[];
  chain_position: number | null;
  created_at_utc: string;
  code_commit: string;
  return_vector: boolean;
  evaluation_reused: boolean;
  parent_ids: string[] | null;
  reuses_evaluation_of: string | null;
  retry_of: string | null;
  predecessor_state: string | null;
  inputs_changed: boolean | null;
  predecessor_canonical_hash: string | null;
  family: string | null;
  mechanism: string | null;
  expected_sign: string | null;
  falsification_condition: string | null;
  null_reasons: Record<string, string> | null;
  canonical_dsl: string | null;
  original_proposal: string | null;
  parameters: unknown;
  portfolio_rule: string | null;
  compiler_version: string | null;
  spec_code_commit: string | null;
  gate_values: { gate: string; verdict: string }[] | null;
  rejection_reasons: { code: string; source: string }[] | null;
  costs: Record<string, unknown> | null;
  proposer_policy_version: string | null;
  proposer_seed: number | null;
  seed_reason: string | null;
  model_version: string | null;
  prompt_hash: string | null;
  elapsed_time_seconds: number | null;
  cost: unknown;
  /**
   * The seven [G p.28] card fields, when the service exposes them. The card may arrive either as a
   * mapping here or as flat optional fields below; both are read defensively.
   */
  card?: Record<string, CandidateCardField> | null;
  what_is_predicted?: string | null;
  over_what_horizon?: string | null;
  why_the_effect_might_exist?: string | null;
  why_it_survives_costs?: string | null;
  which_population?: string | null;
  what_would_refute_it?: string | null;
  which_known_factor_could_explain_it?: string | null;
}

/**
 * The `?campaign=` filter, as the service reports it.
 *
 * The first three keys are the ones the UI reads; extra keys are accepted because the parallel
 * data-layer builder may add detail. The browser never depends on this block for correctness: it
 * withholds candidates whose own `campaign_id` is not the selected campaign.
 */
export interface TrialsCampaignFilter {
  campaign?: string | null;
  applied?: boolean | null;
  candidates?: number | null;
  [key: string]: unknown;
}

export interface HoldoutReceipt {
  access_id: string;
  access_index: number;
  holdout_id: string;
  freeze_id: string;
  artefact_path: string;
  artefact_sha256: string;
  artefact_bytes: number;
  requested_at: string;
  written_at: string;
  recorded_at_utc: string;
  code_commit: string;
}

export interface TrialsPayload {
  as_of_utc: string;
  available: boolean;
  reason?: string;
  error?: string | null;
  source?: SourceRef;
  schema?: { user_version: number | null; expected_user_version: number; tables: number; missing_tables: string[] };
  tallies?: {
    label: string;
    by_state: Record<string, number>;
    candidates: number;
    total_attempts_in_registry: number | null;
    truncated: boolean;
    limit: number;
  };
  candidates?: Candidate[];
  lifecycle?: {
    states: string[];
    initial: string;
    terminal: string[];
    transitions: [string, string][];
    chain_stages: string[][];
    first_position: Record<string, number>;
  };
  holdout_receipts?: HoldoutReceipt[];
  campaign_receipts?: { campaign_id: string; spec_sha256: string; code_commit: string; manifest_sha256: string; created_at_utc: string }[];
  campaign_events?: { event_id: number; entity_id: string; from_state: string | null; to_state: string; created_at_utc: string }[];
  warnings?: string[];
  limit?: number;
  max_limit?: number;
  /** The `?campaign=` filter the service applied, when the endpoint reports it. */
  campaign_filter?: TrialsCampaignFilter | null;
}

/* ----------------------------------- /console/campaigns ------------------------------------- */

export interface CriticBoardRow {
  attempt_id: string | null;
  family: string | null;
  variant: string | null;
  accepted: boolean;
  failed_checks: string[] | null;
  detail: string | null;
}

export interface CriticBlock {
  reviewed: number | null;
  reviewed_reason: string | null;
  accepted: number | null;
  refused: number | null;
  refused_per_check: Record<string, number> | null;
  board: CriticBoardRow[] | null;
}

export interface CampaignStage {
  stage?: number;
  name?: string;
  order?: number;
  reaching?: number;
  rejected?: number;
  passed?: number;
  passed_to_next?: number;
  frozen_for_validation?: number;
  frozen_families?: number;
  held_for_shortlist_cap?: number;
  cap?: number;
  null_reasons?: Record<string, string>;
  [key: string]: unknown;
}

export interface CampaignSummary {
  campaign_id: string | null;
  world_id: string | null;
  design: string | null;
  design_role: string | null;
  scale: string | null;
  campaign_seed: number | null;
  code_commit: string | null;
  spec_path: string | null;
  spec_sha256: string | null;
  reached_primary_test: boolean;
  stages: CampaignStage[] | null;
  stage_names: (string | null)[] | null;
  candidate_level_pass_rates: { gate: string; reached: number; passed: number; rate: string | null; null_reason?: string }[] | null;
  critic: CriticBlock | null;
  promotion: { R_b: number | null; I_b: number | null; final_decision: string | null; final_decision_reason: string | null } | null;
  budget: Record<string, unknown> | null;
  frozen_families: string[] | null;
  held_families: unknown[] | null;
  runtime_cost: Record<string, unknown> | null;
  runtime_cost_key_present: boolean;
  proposer_policy_version: string | null;
  proposer_seed: number | null;
  proposer_seed_reason: string | null;
  critic_version: string | null;
  prompt_hash: string | null;
  prompt_hash_reason: string | null;
  hypothesis_families: Record<string, unknown> | null;
}

export type RecordsPayload =
  | { available: false; reason: string; error: string | null; path: string; source?: SourceRef; default_path_note?: string }
  | {
      available: true;
      source: SourceRef;
      count: number;
      records: CampaignSummary[];
      invalid: string[];
      default_path_note?: string;
    };

export type GateCPayload =
  | { available: false; reason: string; error: string | null; path: string; required: string[] }
  | {
      available: true;
      source: SourceRef;
      required: string[];
      present_properties: string[];
      missing_properties: string[];
      status: string | null;
      record_type: string | null;
      spec: { path: string; status: string; sha256: string } | null;
      code_commit: string | null;
      partition_lock: Record<string, unknown> | null;
      gates: Record<string, unknown> | null;
      certification: unknown;
      campaigns_reaching_primary_test: number | null;
      power: Record<string, unknown> | null;
      accounting_fixtures_verdict: unknown;
      structural_traps_verdict: unknown;
      runtime_and_cost: { runtime_hours: number; cost_note: string } | null;
      certified_budget: Record<string, unknown> | null;
      exceptions: unknown[] | null;
      sign_offs: unknown[] | null;
      limitations: unknown;
      s_item_evidence: Record<string, unknown> | null;
      determinism: Record<string, unknown> | null;
      enduring_rule: unknown;
    };

export interface CampaignsPayload {
  as_of_utc: string;
  records: RecordsPayload;
  gate_c: GateCPayload;
}

/* ------------------------------------ /console/p2chain -------------------------------------- */

/** The five states a chain campaign's record can be in. Only `absent` is "not produced yet". */
export type ChainRecordState = "present" | "unparseable" | "refused" | "absent" | "not_a_file";

/**
 * The service's directory-level campaign status.
 *
 * `recorded` is a parsed record. `in_progress` is a campaign with a world and no record that is
 * demonstrably active. `record_absent` is the same shape after the activity window: the campaign
 * ended without writing a record, and is never presented as running. The four `record_*` states
 * name the unreadable-record cases so they are not collapsed into "absent".
 */
export type ChainCampaignStatus =
  | "recorded"
  | "in_progress"
  | "record_absent"
  | "no_world"
  | "record_unparseable"
  | "record_refused"
  | "record_not_a_file";

/** The bounded tail of a campaign's `run.log`, as the service read it. */
export interface ChainLogTail {
  text: string;
  /** The log's total size in bytes, as the service states it; null when it states none. */
  bytes: number | null;
  /** True when the head of the log is not included. */
  truncated: boolean;
  mtime_utc: string | null;
}

export interface ChainExits {
  /** The record's `pipeline_exits` rows, one per `stage:code` it states. */
  rows: { key: string; stage: string; code: string | null; count: number }[];
  /** The same rows counted by their own stage prefix - the record's own numbers, grouped. */
  by_stage: Record<string, number>;
}

export interface ChainRound {
  index: number | null;
  proposed: number | null;
  drawn: number | null;
  admitted: number | null;
  refused_by_ceiling: number | null;
  reviewed: number | null;
  accepted: number | null;
  refused: number | null;
  rejected_per_check: Record<string, number> | null;
  evaluated: number | null;
  failed: number | null;
  screened: number | null;
  kept: number | null;
  repeated_specifications: number | null;
  stopped_families: number | null;
}

export interface ChainRounds {
  count: number | null;
  stop_reason: string | null;
  drawn: number | null;
  admitted: number | null;
  refused_by_ceiling: number | null;
  per_round: ChainRound[] | null;
}

export interface ChainCampaign {
  campaign_id: string;
  /**
   * The service's status. Optional because a service that predates D180 does not state it; the
   * panel then derives only what a parsed record proves and never claims liveness.
   */
  status?: ChainCampaignStatus;
  /** Why the directory carries its status, in the service's own words. */
  status_reason?: string | null;
  /** True when the campaign directory holds a world/. */
  world_present?: boolean | null;
  record_state: ChainRecordState;
  record_path: string;
  record_sha256: string | null;
  record_bytes: number | null;
  record_mtime_utc: string | null;
  /** Why the record could not be read, in the reader's own words; null when it was parsed. */
  record_error: string | null;
  stated_campaign_id: string | null;
  /** False when the record names a campaign other than its own directory. Null when not stated. */
  campaign_id_matches_directory: boolean | null;
  /** Which blocks the record carries. Null when there is no record to read. */
  keys: Record<string, boolean> | null;
  code_commit: string | null;
  design: string | null;
  design_role: string | null;
  scale: string | null;
  spec: { path: string | null; sha256: string | null; status_required: string | null };
  world: {
    world_id: string | null;
    world_root: string | null;
    tables_world_hash: string | null;
    world_kind: string | null;
    generator_tables_hash: string | null;
    tables_hash_matches_world_hash: boolean | null;
  };
  rounds: ChainRounds | null;
  budget: { block: Record<string, unknown>; ceiling: ChainCeiling } | null;
  exits: ChainExits | null;
  evaluations: {
    attempted: number | null;
    completed: number | null;
    failed: number | null;
    failure_reason: string | null;
    failure_reason_reason: string | null;
  } | null;
  evaluation_failures:
    | { attempt_id: string | null; family: string | null; canonical_hash: string | null; code: string | null; detail: string | null }[]
    | null;
  promotion: { R_b: number | null; I_b: number | null; final_decision: unknown; final_decision_reason: string | null } | null;
  critic: {
    reviewed: number | null;
    reviewed_reason: string | null;
    accepted: number | null;
    refused: number | null;
    refused_per_check: Record<string, number> | null;
    role: string | null;
    overrides_promotion: boolean | null;
    board:
      | {
          attempt_id: string | null;
          family: string | null;
          variant: string | null;
          accepted: boolean;
          failed_checks: string[] | null;
          detail: string | null;
        }[]
      | null;
  } | null;
  critic_version: string | null;
  reuse: {
    declared: boolean;
    evaluations_reused: number | null;
    reason: string | null;
    reused:
      | {
          attempt_id: string | null;
          canonical_hash: string | null;
          trial_id: string | null;
          prior_attempt_id: string | null;
          prior_campaign_id: string | null;
        }[]
      | null;
    /** The resolver's own counts (sec.16.5): resolutions = reused + the three miss reasons. */
    misses: Record<string, number> | null;
  } | null;
  /** The measured block the Phase-1 real path writes, or null for a certified-runner record. */
  runtime_cost: Record<string, unknown> | null;
  workers: Record<string, unknown> | null;
  cache: Record<string, unknown> | null;
  /** The campaign's bounded `run.log` tail, when the service captured one. */
  log_tail?: ChainLogTail | null;
  /** True when a run.log exists (even if its tail could not be read). */
  run_log_present?: boolean | null;
  /** Why no log tail was captured (an unwritten log, a refusal, a read error). */
  log_tail_reason?: string | null;
}

/** The declared-hypothesis ceiling's three keys (sec.16.1): written exactly when a refusal fired. */
export interface ChainCeiling {
  stated: boolean;
  drawn: number | null;
  admitted: number | null;
  refused_by_ceiling: number | null;
}

export type P2ChainPayload =
  | {
      as_of_utc: string;
      available: false;
      reason: string;
      error: string | null;
      path: string;
      prefix: string;
      record_filename: string;
    }
  | {
      as_of_utc: string;
      available: true;
      root: { path: string; campaigns: number; prefix: string; record_filename: string };
      campaigns: ChainCampaign[];
      /** A prefixed name that is not a campaign directory. Never silently dropped. */
      invalid: string[];
      summary: {
        campaigns_listed: number;
        records_parsed: number;
        records_absent: number;
        records_unparseable: number;
        records_not_readable: number;
        by_campaign: { campaign_id: string; record_state: ChainRecordState; exits_by_stage: Record<string, number> | null }[];
        /**
         * The union of evaluated canonical hashes is the registry's to publish, and this panel says
         * so rather than computing one the records do not carry.
         */
        evaluated_canonical_hashes: { carried_by_the_records: false; authority: string; note: string };
      };
    };

/* ----------------------------------- /console/p2overview ------------------------------------ */

/**
 * One aggregate the overview service states.
 *
 * `value: null` is a measurement the records do not provide. `records_lacking` names the campaign
 * records that lack it and `reason` says why; the panel renders both and never substitutes a zero.
 */
export interface OverviewMetric {
  value: number | null;
  records_lacking: string[];
  reason: string | null;
}

/** The totals the overview publishes, in the contract's own order. */
export type OverviewTotalName =
  | "proposed"
  | "admitted"
  | "drawn"
  | "refused_by_ceiling"
  | "unique_evaluations_used"
  | "evaluations_completed"
  | "evaluations_failed"
  | "primary_arrivals"
  | "promotions"
  | "compile_refusals"
  | "feasibility_refusals"
  | "cost_screen_exits"
  | "reuse_reused"
  | "campaign_seconds"
  | "evaluation_seconds"
  | "model_cost"
  | "usd_upper_bound"
  | "rounds";

export type OverviewTotals = Record<OverviewTotalName, OverviewMetric>;

export interface OverviewAverages {
  per_campaign: { cost?: OverviewMetric; seconds?: OverviewMetric; evaluations?: OverviewMetric } | null;
  per_evaluation: { seconds?: OverviewMetric; cost?: OverviewMetric } | null;
  reuse_rate?: OverviewMetric;
}

/** One funnel row. The service's own stage name and count; no stage is synthesized here. */
export interface OverviewFunnelRow {
  stage: string;
  count: number | null;
  reason: string | null;
}

/** One campaign row of the overview table. Every numeric cell may be unstated. */
export interface OverviewCampaignRow {
  campaign_id: string;
  status?: ChainCampaignStatus;
  rounds_count?: number | null;
  stop_reason?: string | null;
  proposed?: number | null;
  admitted?: number | null;
  drawn?: number | null;
  unique_evaluations_used?: number | null;
  evaluations_completed?: number | null;
  evaluations_failed?: number | null;
  primary_arrivals?: number | null;
  promotions?: number | null;
  compile_refusals?: number | null;
  feasibility_refusals?: number | null;
  cost_screen_exits?: number | null;
  reuse_reused?: number | null;
  campaign_seconds?: number | null;
  evaluation_seconds?: number | null;
  model_cost?: number | null;
  usd_upper_bound?: number | null;
  record_sha256?: string | null;
}

/**
 * `/console/p2overview`.
 *
 * Every top-level key is optional because the endpoint is being extended in parallel: an absent
 * key is an absent value, which the panel renders as such. A missing endpoint is a 404 and is
 * rendered by `useConsole`'s `endpointMissing`.
 */
export interface P2OverviewPayload {
  as_of_utc: string;
  campaigns?: { recorded?: number | null; in_progress?: number | null; total?: number | null } | null;
  totals?: Partial<OverviewTotals> | null;
  averages?: Partial<OverviewAverages> | null;
  funnel?: OverviewFunnelRow[] | null;
  exits_by_stage?: Record<string, number> | null;
  per_campaign?: OverviewCampaignRow[] | null;
}

/* ------------------------------------ /console/findings ------------------------------------- */

export interface PromotedCandidate {
  attempt_id: string;
  trial_id: string | null;
  campaign_id: string;
  family: string | null;
  state: string;
  canonical_hash: string | null;
  canonical_dsl: string | null;
  created_at_utc: string;
  gate_values: { gate: string; verdict: string }[] | null;
  rejection_reasons: { code: string; source: string }[] | null;
  parent_ids: string[] | null;
}

export interface ShortlistEntry {
  campaign_id: string | null;
  design: string | null;
  cap: number;
  shortlist_reaching: number | null;
  frozen_families: string[] | null;
  held_families: unknown[] | null;
  frozen_families_count: number | null;
  held_for_shortlist_cap: number | null;
  shortlist_reason: string;
}

export interface FindingsPayload {
  as_of_utc: string;
  promoted: {
    states: string[];
    count: number;
    candidates: PromotedCandidate[];
    source: string | null;
  };
  shortlist: ShortlistEntry[];
  holdout: {
    recorded_reads: number;
    receipts: HoldoutReceipt[];
    exposure_events: { event_id: number; entity_id: string; to_state: string; created_at_utc: string }[];
    status: string;
    status_basis: string;
    never_used_reason: string | null;
  };
  discovery_record: { path: string; sha256: string; body: unknown; parse_error: string | null } | null;
  absent: { what: string; reason: string; where_the_data_is: string | null; authority: string }[];
  sources: {
    registry: SourceRef | null;
    registry_available: boolean;
    registry_reason: string | null;
    campaigns_available: boolean;
    campaigns_reason: string | null;
    campaigns_source: SourceRef | null;
  };
}

/* --------------------------------- /console/paper/sessions ---------------------------------- */

/** One session identity, as the engine's `state.identity` states it (renamed, never derived). */
export interface PaperSessionIdentity {
  source: {
    kind: string | null;
    label: string | null;
    attempt_id: string | null;
    campaign_id: string | null;
    canonical_hash: string | null;
    family: string | null;
    baseline: string | null;
    book: string | null;
  } | null;
  region: string | null;
  window: { start: string | null; end: string | null; decision_days: number | null } | null;
  code_commit: string | null;
  reference: { kind: string | null; comparable: boolean; reason: string | null } | null;
  cost_model: Record<string, unknown> | null;
}

/** One session's last complete day row (`events.jsonl`), verbatim. */
export interface PaperSessionDayRow {
  day: string;
  equity_usd?: string;
  cumulative_pnl_usd?: string;
  daily_net_return?: string;
  [key: string]: unknown;
}

export interface PaperSessionEntry {
  session_id: string;
  ok: boolean;
  identity: PaperSessionIdentity | null;
  days_done: number | null;
  days_total: number | null;
  days_remaining: number | null;
  latest_equity_usd: string | null;
  cumulative_pnl_usd: string | null;
  daily_net_return: string | null;
  last_day: PaperSessionDayRow | null;
  state_error: string | null;
}

export interface PaperSessionsPayload {
  as_of_utc: string;
  available: boolean;
  reason: string | null;
  sessions_dir: string;
  sessions: PaperSessionEntry[];
  warnings: string[];
}
