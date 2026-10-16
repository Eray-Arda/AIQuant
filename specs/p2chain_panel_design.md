# The P2 discovery chain — the console panel (design)

## 1. Scope

The console surfaces the C6 campaign records (Campaigns panel) and the C1 registry (Trials panel).
Neither shows the **Phase-1 real campaign chain**: the records `phase1.campaign.run_p2_campaign`
writes for `P1-REAL-0001…N` at `data/reports/phase1/<campaign_id>/record.json`
(`specs/p2_design.md` §13.9: the record is persisted beside `world/`, and its bytes are the
canonical JSON the printed SHA-256 is taken over).

This work package adds one read-only panel over those records:

* `ui/scripts/console-p2chain.mjs` — the data layer (scan, read, state);
* `ui/src/panels/P2ChainPanel.tsx` — the panel;
* the console wiring (`console-server.mjs` route + `about` roots + `overview` cell,
  `console-cli.mjs --chain-root`) and the panel's registration in `src/App.tsx`.

Out of scope, and deliberately so: **no Python change**, nothing written under `data/**` or
`reports/**`, no new statistic, no change to the Trial→registry read path (the Trials panel owns it).

## 2. The [G] pages this panel is accountable to

* **[G p.25]** — "Publish runtime and cost alongside error/power estimates": the panel must render
  `record.runtime_cost` as measured-or-absent, never as a zero. The block's own writer is
  `phase1.campaign.runtime_cost_block` (`specs/p2_design.md` §16.4).
* **[G p.26]** — "Give every proposal an attempt_id before compilation. Give every distinct
  executable specification a trial_id and canonical hash": the record names attempt ids (critic
  board, `evaluation_failures`, reuse rows) and hashes only for the rows it states. It carries **no
  list of the campaign's evaluated canonical hashes** — that set is the registry's
  (`trial_attempt.canonical_hash`), which is the Trials panel's own source (PD61: no panel
  recomputes another's statistic).
* **[G p.28]** — "Use 20 hypothesis proposals … with a hard total ceiling": the ceiling's accounting
  (`drawn = admitted + refused_by_ceiling`) is written into `budget` **exactly when a refusal fired**
  (`specs/p2_design.md` §16.1), and the refused tail appears in `pipeline_exits` under
  `hypothesis_ceiling_refused`. Both are rendered as the record states them.
* **[G p.32]** — "Measure evaluation seconds, memory peak, failed-job rate and model cost per
  campaign": the runtime/cost block's `null` + reason cells (`memory_peak_mib`, `host_cost`) are
  rendered as *not measured by this path*, with the record's own reason.

Nothing else is claimed. The panel states no error rate, no power figure, no promotion probability
and no performance number — **the records carry none**, and inventing one is the failure mode this
console exists to prevent (PD61, `docs/ui.md`).

## 3. The data contract

`readChain(chainRoot)` → one of

```jsonc
{ "available": false, "reason": "absent", "error": "…", "path": "…", "prefix": "P1-REAL-" }
{ "available": true,  "root": {…}, "campaigns": [ … ], "summary": { … } }
```

### 3.1 The scan

* `DEFAULT_CHAIN_ROOT = "data/reports/phase1"`; `CHAIN_PREFIX = "P1-REAL-"`;
  `RECORD_FILENAME = "record.json"`.
* The root is **listed** (`readdirSync`), never guessed: a directory whose name starts with the
  prefix is one campaign, and its id **is** that directory's name. Order is `campaign_id` ascending
  (the ids are zero-padded, so a byte-wise compare is the numeric order).
* A missing root is `available: false, reason: "absent"` — the chain has not started, which is a
  different statement from "the chain is empty". A root with **no** matching directory is
  `available: true` with zero campaigns (an empty chain is not a failed read).
* Every read goes through `readJsonFile` (imported from `console-campaigns.mjs`, so the size ceiling
  and the digest/provenance rules cannot drift between the two readers). The module performs **no
  write call of any kind** — asserted against its own source.

### 3.2 One campaign row

| field | source | rendered when absent as |
|---|---|---|
| `campaign_id` | the directory name | — (always present) |
| `record_state` | existence, then the read | `"present"` \| `"unparseable"` \| `"refused"` \| `"absent"` \| `"not_a_file"` — the row's single state cell |
| `record_path`, `record_sha256`, `record_bytes`, `record_mtime_utc` | the read | the path always; the digest/bytes/mtime only when a file was read |
| `record_error` | the reader / `JSON.parse` | `null` when a record was parsed; otherwise the reader's own words |
| `stated_campaign_id`, `campaign_id_matches_directory` | `record.campaign_id` | a disagreement is **surfaced**, never resolved (the Trials panel's precedent) |
| `code_commit`, `design`, `design_role`, `scale` | the record | "the record states no …" |
| `world` | `record.world`, `record.world_root`, `generator_parameters.tables_hash`, `generator_parameters.values.{tables_world_hash,world_kind}` | the field name it is read from |
| `rounds` | `record.rounds` (`count`, `stop_reason`, `drawn`, `admitted`, `refused_by_ceiling`, `per_round[]`) | "the record states no rounds block" — **and why**: a `rounds=1` campaign has none by design (§14/§16.3) |
| `budget` | `record.budget` verbatim, plus the three ceiling keys when present | the key list the record states |
| `exits` | `record.pipeline_exits` (the `stage:code` map) | "the record states no pipeline_exits map" |
| `exits_by_stage` | the map's own rows, grouped at the **first** `:` | — |
| `evaluations` | the record's `stages[]` row named `evaluation` (`evaluations_attempted/_completed/_failed`, `failure_reason(_reason)`) | "the record states no evaluation stage row" |
| `evaluation_failures` | `record.evaluation_failures` rows | "the record states no evaluation_failures rows" (the exit *class* is still shown in `exits`) |
| `promotion` | `record.promotion.{R_b,I_b,final_decision,final_decision_reason}` | "the record states no promotion block" |
| `critic` | `record.critic` (`reviewed(+reason)`, `accepted`, `refused`, `refused_per_check`, `role`, `overrides_promotion`, `board[]`) | "the record states no critic block" |
| `reuse` | `record.reuse` (`declared`, `evaluations_reused`, `reason`, `reused[]`, `misses` when the resolver ran) | "the record states no reuse block" (the option was not declared) |
| `runtime_cost` | `record.runtime_cost` object, key by key | "the record states no runtime measurement", naming `<key>_reason` for each null cell |
| `workers`, `cache` | `record.workers`, `record.cache` | "the record states no workers/cache block" |
| `keys` | which of the above keys the record actually carries | — |

### 3.3 The chain summary

Over the records themselves, and nothing else:

```jsonc
"summary": {
  "campaigns_listed": 8, "records_parsed": 5, "records_absent": 3,
  "records_unparseable": 0, "records_not_readable": 0,
  "by_campaign": [ { "campaign_id": "P1-REAL-0007", "record_state": "present",
                     "exits_by_stage": { "evaluation_failed": 1, "feasibility_screen": 1 } } ],
  "evaluated_canonical_hashes": {
    "carried_by_the_records": false,
    "authority": "the C1 registry: trial_attempt.canonical_hash, read by the Trials panel",
    "note": "…the records carry a canonical hash only for a FAILED evaluation … and for a reused evaluation …, never the set of the campaign's evaluated hashes…"
  }
}
```

**The union is not computed here.** It is not in the records (verified against the writers:
`campaigns/record.py` carries no hash list; `phase1.campaign.evaluation_failures` and
`campaigns/runner.reuse_block` are the only hash-carrying rows), so the panel says the registry is
the authority and leaves it to the Trials panel. No arithmetic beyond grouping the record's own
`pipeline_exits` rows by their own stage prefix — and no total is published.

## 4. Invariants

1. **Read-only.** No write call in the data layer; the console's existing guarantees (`GET`/`HEAD`,
   no shell, loopback, nothing outside the temp dir) are unchanged by this route.
2. **State only what the artifact states.** Every rendered value is a key of the record or a
   directory listing; every absent field is named, with the field's own reason where it has one.
3. **Missing is never zero.** `0` appears only where the record itself says `0`.
4. **The record's own digest is cited** — the SHA-256 of the bytes `readJsonFile` read, with the
   path, the size and the mtime.
5. **No cross-panel duplication.** The union of evaluated hashes, the promotion states and the
   registry counts belong to the Trials/Findings panels; the chain panel states the registry
   authority and stops.
6. **Determinism.** The scan is ordered by `campaign_id`; no clock, no randomness, no locale
   compare.

## 5. Failure modes considered

| state | what the panel does |
|---|---|
| the chain root does not exist | `available: false, "absent"` + where the records would come from |
| the root exists, no `P1-REAL-*` directory | an empty chain, stated as empty (not as absent) |
| a campaign directory with no `record.json` (in flight, or never written) | the row is listed, `record_state: "absent"`, "not produced yet" — **never** a row of zeros |
| a record that is not JSON | `record_state: "unparseable"` + the parse error, and the row stays listed |
| a record the reader refused (the byte ceiling) or a path that is not a file | `"refused"` / `"not_a_file"` — **never** reported as "not produced yet" |
| a record whose `campaign_id` disagrees with its directory | a disagreement chip naming both |
| a record missing `rounds` / `reuse` / `workers` / `cache` / `runtime_cost` | each said as "the record states no …", with the by-design reasons where they exist |
| a `runtime_cost` block that is present | rendered key by key; a null cell names its `<key>_reason` |
| a huge record | refused by `readJsonFile`'s byte ceiling, reported as such |

## 6. How each acceptance test of the brief is satisfied

| the brief's acceptance test | where it is discharged |
|---|---|
| the chain in campaign-id order | `console-p2chain.test.mjs` — "lists the chain in campaign-id order" |
| a record missing **each** optional block | the same file — one test per block (`rounds`, `reuse`, `runtime_cost`, `workers`, `cache`, `evaluation_failures`, the ceiling keys) |
| an empty chain directory | "an existing root with no P1-REAL-* directory is an empty chain" |
| the absent root, and a campaign without a record | "reports the chain root as absent" / "lists a campaign whose record has not been written" |
| no evaluated-hash union is computed | "states that the records carry no evaluated-hash union, and names the registry as the authority" |
| the record digest is cited | "reports each record's own SHA-256, bytes and mtime" |
| read-only | "performs no write call" (source-level) |
| the panel renders and obeys the absent-field rule | `src/panels/P2ChainPanel.test.tsx` |
| the service answers the route | `console-server.test.mjs` — the method guard, the endpoint list and the no-write walk now include `/console/p2chain` |
| `npm test` / `typecheck` / `build` / `index` stay green | the commit's verification commands |

## 7. Deliberate non-goals

* No polling: a record is written once, at the end of a campaign, so the panel reads once (the
  Campaigns panel's `pollMs={0}` precedent).
* No chart, no Sparkline, no derived series.
* No attempt to reconstruct the chain from `data/runs/jobs.json` or the registry: the records are
  files, and the panel reads exactly those files.
