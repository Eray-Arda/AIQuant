# D180 design: the search visible live (recording + console data layer)

Status: implementation design for the D180 commission (2026-10-17), builder A (recording + data
layer). The UI half is a separate builder's work and is **not** in this design.

Authority: the user's live-console directive and D180 in `docs/decision_log.md`; [G p.26] (the
trial registry is the research memory: an `attempt_id` before compilation, a `trial_id` and
canonical hash per distinct executable specification, the six record groups, append-only state
transitions, "Exact duplicates can reuse a cached evaluation, but every attempt remains in the
log"); [G p.25] ("Record model randomness, data-generator parameters and prompts as part of each
campaign"); [G p.27] (the DSL source and the compiled expression); PD61 (`docs/plan_phase1.md`: the
UI is a read-only view that invents no number and recalculates no statistic); PD36 (the registry's
unique-evaluation count is the headline N); D170 (`docs/decision_log.md`: per-round registry writes,
fired before the next proposer call); D173 (the owed improvement: proposals were never persisted).

## 1. Scope

### Task A - registry writers (`src/aiquant/registry/trials.py`)

Two append-only row writers, in the style of `record_attempt`:

* `record_hypothesis(registry, record, *, code_commit) -> int`
* `record_trial_specification(registry, record, *, code_commit) -> int`

and two frozen dataclasses carrying the columns' fields:

```python
@dataclass(frozen=True)
class HypothesisRecord:
    attempt_id: str
    hypothesis_id: str
    campaign_id: str
    row_json: Mapping[str, object]
    null_reasons_json: Mapping[str, str]
    trial_id: str | None = None


@dataclass(frozen=True)
class TrialSpecificationRecord:
    attempt_id: str
    campaign_id: str
    row_json: Mapping[str, object]
    null_reasons_json: Mapping[str, str]
    canonical_hash: str | None = None
    trial_id: str | None = None
```

A third typed error, `RecordRowError(ValueError)`, carries a `code` member for the defect family
(`required_field_missing`, `null_reason_mismatch`, `invalid_card`, `invalid_canonical_hash`,
`refusal_code_missing`, `join_key_missing`). It is raised at dataclass construction (the
`AttemptRecord` precedent), so a malformed row can never reach the writer.

### Task B - the Phase-1 campaign path

`src/aiquant/campaigns/pipeline.py`:

* `CampaignExecution` gains `proposals: tuple[Proposal, ...] = ()`, the round's **ceiling-admitted**
  proposals. It is in-memory only; no record or count serializes it, so every certified record's
  bytes are unchanged. `execute_campaign` fills it with the proposals the pipeline saw;
  `run_campaign` replaces it with the round's admitted set (the ceiling's complement) before the
  round is stored and handed to `round_recorder`, so hypothesis rows exist for proposals the critic
  or the family stop refused too.
* `rounds.campaign_execution` concatenates the rounds' proposal tuples in round order. The
  one-round aggregate remains the round's own object field for field.

`src/aiquant/phase1/campaign.py`:

* `record_campaign_trials` additionally writes, per round, before the existing attempt rows:
  * one `hypothesis` row per admitted proposal (all of them, including the ones the critic or the
    family stop refused - they are hypotheses the campaign admitted and spent the ceiling on), and
  * one `trial_specification` row per candidate that entered the pipeline (including duplicates and
    compile refusals), and
  * one `trial_specification` row per neighborhood trial the pipeline ran.

The recorder is not called on a second, aggregate path (D170): the same rows are written once, in
round order, through the per-round callback. A campaign whose later round raises keeps every
completed round's hypotheses, specifications, attempts and arrays.

### Task C - the console data layer (`ui/scripts`, node, no new dependencies)

1. `console-registry.mjs`: optional campaign filter; `console-server.mjs` parses
   `/console/trials?campaign=<id>`.
2. `console-p2chain.mjs`: `status: "in_progress"` for campaign directories without a `record.json`,
   `record_sha256` (already carried), and a bounded `run.log` tail.
3. `console-p2overview.mjs`: `/console/p2overview`, computed only from the chain records and the
   directory listing. It never imports `node:sqlite` and never reads the registry (PD61).
4. Node tests in `ui/scripts/*.test.mjs`, temp-directory fixtures only.

## 2. Data contracts

### 2.1 `hypothesis.row_json` (exact shape)

```json
{
  "attempt_id": "<the proposal's attempt id>",
  "campaign_id": "<campaign>",
  "hypothesis_id": "HYP-<family>",
  "family": "<family>",
  "variant_name": "<the proposal variant's name>",
  "card": {
    "<card field>": {"value": "<text>" | null, "null_reason": null | "<reason>"}
  },
  "declared_windows_days": [7, 30],
  "declared_parameters": {"<name>": "<n/d or n>"}
}
```

Only the card fields can be null; every null card value carries a non-empty reason, and
`null_reasons_json` is exactly `{"card.<field>.value": "<reason>", ...}` for those fields. No other
null appears in the row (the writer enforces `set(null_paths(row_json)) == set(null_reasons_json)`).

`declared_parameters` is a name -> text map produced with
`aiquant.runs.numbers.fraction_text` (`"n/d"`, or `"n"` for an integer). Floats are never produced
and never accepted by construction.

### 2.2 `trial_specification.row_json` (exact shape)

```json
{
  "attempt_id": "<attempt id>",
  "campaign_id": "<campaign>",
  "family": "<family>",
  "variant_name": "<variant name>",
  "canonical_dsl": "<the proposal's source, verbatim>",
  "original_proposal": "<the same source, verbatim>",
  "declared_windows_days": [7, 30],
  "declared_parameters": {"<name>": "<n/d or n>"},
  "compiled": true,
  "refusal_code": "<only when compiled=false>"
}
```

`canonical_hash` is the bare 64-hex digest (`registry_digest` strips the `sha256:` prefix) when the
candidate compiled, and `NULL` when it did not; a null hash requires a non-empty `refusal_code`
(the candidate's DSL refusal code, else the exception class name). A neighborhood row is the same
shape with `trial.source`, the owner's family, the owner's declared values, and
`variant_name = "<owner variant>::neighborhood-<NN>"`; a neighborhood trial always carries its hash.

### 2.3 The console additions

`/console/trials?campaign=<id>`: unchanged payload plus
`campaign_filter: {campaign_id: "<id>", matched: <attempts matching>}`. Without the query,
`campaign_filter` is null. The filter is a bound SQL parameter; the response reports the snapshot's
SHA-256 exactly as before. The registry is still copied into the console's temp directory and the
copy is opened `mode=ro`.

`/console/p2chain` campaign rows gain `status` (`recorded`, `in_progress`, `unparseable`,
`refused`, `not_a_file`), `status_reason`, `world_present`, `run_log_present`, `log_tail` and
`log_tail_reason`. The existing `record_state` and every record-shaped block keep their meaning.
`log_tail` is `{text, bytes, truncated, mtime_utc}` from `console-jobs.mjs`'s bounded reader
(default window 8 KiB, hard ceiling 64 KiB); `bytes` is the log file's total size and `truncated`
says the text starts after byte 0. A missing log is `log_tail: null` with a reason, never `""`.

`/console/p2overview`:

```
{ as_of_utc,
  campaigns: {recorded, in_progress, total},
  totals: { <key>: aggregate, ... },
  averages: { per_campaign: {cost, seconds, evaluations},
              per_evaluation: {seconds, cost}, reuse_rate },
  funnel: [ {stage, count, reason}, ... ],
  exits_by_stage: { <stage>: <count> },
  per_campaign: [ {campaign_id, status, rounds_count, stop_reason, proposed, admitted,
                   drawn, unique_evaluations_used, evaluations_completed, evaluations_failed,
                   primary_arrivals, promotions, compile_refusals, feasibility_refusals,
                   cost_screen_exits, reuse_reused, campaign_seconds, evaluation_seconds,
                   model_cost, usd_upper_bound, record_sha256}, ... ] }
```

An **aggregate** is `{value, records_lacking, reason}`. `value` is `null` whenever any recorded
campaign lacks the source key; `records_lacking` names those campaign ids; `reason` explains the
absence. When `value` is present, `records_lacking` is `[]` and `reason` is null. The population is
the campaigns with a parsed record; an in-progress campaign is counted in `campaigns.in_progress`,
never folded into a total (a sum over a non-existent record is not zero).

Derivations (all from the record's own keys):

| field | source |
|---|---|
| `proposed`, `admitted`, `drawn`, `refused_by_ceiling`, `unique_evaluations_used` | `budget.hypothesis_proposals`, `budget.hypothesis_proposals_admitted` (fallback `rounds.admitted`), `budget.hypothesis_proposals_drawn` (fallback `rounds.drawn`), `budget.hypothesis_proposals_refused_by_ceiling`, `budget.unique_evaluations_used` |
| `evaluations_completed`, `evaluations_failed` | the `stages[]` row named `evaluation`; `evaluation_failures` rows cross-check `failed` and, when both are present and disagree, the record's failed count is reported as lacking |
| `primary_arrivals` | length of `primary_test_evidence` when it is an array; absent with `reached_primary_test === true` is lacking; absent otherwise is 0 |
| `promotions` | `promotion.R_b` |
| `compile_refusals` | sum of `pipeline_exits` counts whose key starts `compile_refused` |
| `feasibility_refusals` | keys starting `feasibility_screen` |
| `cost_screen_exits` | keys starting `cost_screen` |
| `reuse_reused` | `reuse.evaluations_reused` |
| `campaign_seconds`, `evaluation_seconds`, `model_cost`, `usd_upper_bound` | `runtime_cost.campaign_seconds`, `.evaluation_seconds`, `.model_cost_per_campaign`, `.usd_upper_bounds.total` |
| `rounds_count` | `rounds.count`; a record without a `rounds` block took the certified one-round path, so it counts 1 (the block is written only when more than one round ran) |
| `stop_reason` | `rounds.stop_reason`; null when the record carries no block |

Schema-defined absences that are genuine zeros (documented, not guessed): the three ceiling keys
`hypothesis_proposals_drawn/_admitted/_refused_by_ceiling` are written exactly when a refusal fired,
so a present `budget` without them contributes 0 refusals; an absent `pipeline_exits` key is not a
refusal of that stage because the map classifies every proposal exactly once.

Averages: `per_campaign.cost` = mean of `model_cost`; `per_campaign.seconds` = mean of
`campaign_seconds`; `per_campaign.evaluations` = mean of `unique_evaluations_used`;
`per_evaluation.seconds` = sum(`evaluation_seconds`) / sum(`unique_evaluations_used`) (the record's
own `seconds_per_evaluation` denominator); `per_evaluation.cost` = sum(`model_cost`) /
sum(`unique_evaluations_used`); `reuse_rate` = sum(`evaluations_reused`) /
sum(`reuse.misses.resolutions`). Each is the same aggregate shape and is null if any recorded
campaign lacks either term, or if a denominator is zero (with the reason stated). Money and seconds
are exact decimal strings (the records' own strings); means are rounded half-even to 6 decimal
places (the record's own seconds/money scale). Counts are JSON integers; a mean of counts is a
6-decimal string. No float arithmetic is used anywhere in this module: sums are BigInt scaled
decimals.

`campaigns`: `recorded` = parsed records, `in_progress` = directories with no `record.json`,
`total` = directories listed. A record that exists but cannot be read is neither and is reported in
`per_campaign.status` (so the three need not sum when such a record exists; the status names the
third class).

`funnel`: `[drawn, admitted, proposed, evaluations_completed, primary_arrivals, promotions]`, each
`{stage, count, reason}` from the corresponding total.

`exits_by_stage`: the `pipeline_exits` stage-prefix counts summed over the recorded records; null if
any recorded record lacks `pipeline_exits` (a partial map would be a statistic the records do not
carry).

## 3. Invariants

1. **Certified bytes do not move.** `CampaignExecution.proposals` and the new writers are in-memory
   / registry-only. No record field, count, hash or ordering changes. The pinned fixture and phase
   record digest tests must stay green without editing a digest.
2. **Append-only.** Both writers use `registry.transaction()`, insert once, and rely on the
   registry's BEFORE UPDATE/DELETE triggers; no update/delete code exists.
3. **Canonical JSON.** `row_json` and `null_reasons_json` are stored through
   `aiquant.registry.sqlite_events.canonical_json` (sorted keys, compact, no NaN/Infinity).
4. **Exact rationals.** Declared parameters are `fraction_text` strings; no float is produced.
5. **Missing is never zero.** A card null carries a reason; a null canonical hash carries a
   refusal code; console aggregates are null with the lacking campaign ids named.
6. **Per-round discipline.** The recorder fires once per completed round, before the next proposer
   call; nothing is written twice on the success path (D170).
7. **Read-only console.** GET/HEAD only; no write call; the registry is copied to the console's temp
   directory and opened `mode=ro`; the overview never touches SQLite and never derives registry
   statistics (PD61).
8. **Determinism.** Row contents are functions of the proposal, the candidate and the campaign id
   only; no clock or randomness enters them (the clock only stamps `created_at_utc`).

## 4. Failure modes

| failure | response |
|---|---|
| missing required row key, a null without a reason, a reason without a null | `RecordRowError` with its code; nothing inserted |
| a card entry without both `value` and `null_reason`, or a null card value without a reason | `RecordRowError("invalid_card")` |
| `canonical_hash` not 64 lowercase hex | `RecordRowError("invalid_canonical_hash")` |
| null `canonical_hash` without a `refusal_code` | `RecordRowError("refusal_code_missing")` |
| duplicate insert / UPDATE / DELETE | SQLite `IntegrityError` from the append-only triggers |
| a candidate whose proposal is not attached to the execution | no specification row is invented; the recorder skips it (an execution that does not carry proposal sources cannot supply one) |
| a neighborhood trial whose owner proposal is absent | `CampaignError(CAMPAIGN_COUNT_MISMATCH)`: the owner is required for the declared values |
| campaign directory with no record | `status: "in_progress"`, every record block null, `status_reason` states the directory/world observation |
| `run.log` absent or unreadable | `log_tail: null`, `log_tail_reason` carries the reader's own message |
| registry absent / not a database | unchanged honest states (`available: false`, reason) |
| chain root absent | `available: false`, reason `absent`; the overview says it has no chain (never an empty statistic) |

## 5. Acceptance-test mapping

| task requirement | test |
|---|---|
| writers insert one row; canonical JSON round-trips; required keys refused | `tests/unit/registry/test_c1_hypothesis_specification.py` |
| append-only triggers refuse UPDATE/DELETE | same file |
| exact fraction encoding, never floats | same file |
| null hash only with a refusal code | same file |
| two-round campaign: round 1's hypothesis/spec rows survive round 2's raise (D170) | `tests/unit/phase1/test_p2_proposal_recording.py` |
| one hypothesis per admitted proposal, one spec per candidate (duplicates and compile refusals included) | same file |
| neighborhood spec rows with source and hash, linked to their attempt rows | same file |
| sources verbatim; attempt links correct | same file |
| certified record bytes unchanged | the existing `tests/unit/campaigns` and `tests/unit/phase1` digest pins (re-run, not edited) |
| `/console/trials?campaign=` filter and `campaign_filter` payload | `ui/scripts/console-registry.test.mjs` + `ui/scripts/console-server.test.mjs` |
| in-progress campaigns, `record_sha256`, bounded `run.log` tail | `ui/scripts/console-p2chain.test.mjs` |
| `/console/p2overview` derivations, null-vs-zero aggregates, averages, funnel | `ui/scripts/console-p2overview.test.mjs` + `ui/scripts/console-server.test.mjs` |
| console read-only guarantee holds for the new endpoint | `ui/scripts/console-server.test.mjs` (method guard, source scan) |
