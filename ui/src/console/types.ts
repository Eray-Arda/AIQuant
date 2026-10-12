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
