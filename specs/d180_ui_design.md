# D180 UI: Search overview and the P2 chain campaign browser

Status: implementation design for the UI half of D180 (`docs/decision_log.md`).
Owner: UI builder. The data layer (`ui/scripts/`, `src/`) is owned by the parallel builder; this
work package touches `ui/src/` and this spec only.

## 1. Scope

D180 directs that the search be visible live in the console. Two UI surfaces deliver that:

1. a new **Search overview** panel (new navigation group **Search**, label **Search overview**)
   reading `/console/p2overview`; and
2. the existing **P2 chain** panel (`id: "p2chain"`) turned into a **campaign browser** reading
   `/console/p2chain` and, per selected campaign, `/console/trials?campaign=<id>`.

Both poll at 5000 ms. The panel invents no number, reconstructs no proposal text, and renders every
missing value with its reason rather than a zero.

Out of scope: registry writers, endpoint implementations, fixture files under `tests/fixtures/hand/`,
any change under `src/` or `ui/scripts/`.

## 2. Governing sources ([G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`)

| Reference | Provision used here |
|---|---|
| D180 (`docs/decision_log.md`) | The user's live-console directive; the two panels; null-vs-zero discipline; proposal recording landed after earlier campaigns, which must be stated honestly. |
| [G p.25] | "Publish runtime and cost alongside error/power estimates"; record model randomness as part of the campaign. The overview's model-cost and upper-bound KPIs and the runtime/cost blocks. |
| [G p.26] | The six record groups (identity/rationale, specification, provenance, results, governance); "report attempt, unique evaluation and statistically analyzable trial counts separately"; exact duplicates reuse a cached evaluation but every attempt remains in the log. The overview separates unique evaluations from attempts; the browser shows both hypotheses and attempts. |
| [G p.27] | The typed DSL grammar; canonical DSL is displayed, never evaluated. `DslSource` is reused unchanged. |
| [G p.28] | The seven-field economic hypothesis card: what is predicted, over what horizon, why the effect might exist, why it survives costs, which population, what would refute it, which known factor could explain it. Each field is shown with its value or its recorded null reason. Also the stop rules and campaign budget. |
| [G p.32] | "Measure evaluation seconds, memory peak, failed-job rate and model cost per campaign." The average evaluation seconds / cost KPIs and the per-campaign cost/seconds columns. |
| PD61 (`docs/plan_phase1.md`) | The UI invents no number and recalculates no statistic; where a statistic is absent it says why. |

No numeric threshold is introduced by this work package. The only arithmetic performed in the UI is
a visually labelled running sum for the two cumulative charts (see section 5.4); it is not a
statistic the panels publish as a source value.

## 3. Data contracts

### 3.1 `/console/p2overview`

```
{
  as_of_utc,
  campaigns: { recorded, in_progress, total },
  totals: {
    proposed, admitted, drawn, refused_by_ceiling, unique_evaluations_used,
    evaluations_completed, evaluations_failed, primary_arrivals, promotions,
    compile_refusals, feasibility_refusals, cost_screen_exits, reuse_reused,
    campaign_seconds, evaluation_seconds, model_cost, usd_upper_bound, rounds
  },                                  // each {value: number|null, records_lacking: string[], reason: string|null}
  averages: {
    per_campaign: { cost, seconds, evaluations },
    per_evaluation: { seconds, cost },
    reuse_rate
  },                                  // same wrapper form
  funnel: [{ stage, count: number|null, reason: string|null }],
  exits_by_stage: { stage: number },
  per_campaign: [{
    campaign_id, status, rounds_count, stop_reason, proposed, admitted, drawn,
    unique_evaluations_used, evaluations_completed, evaluations_failed,
    primary_arrivals, promotions, compile_refusals, feasibility_refusals,
    cost_screen_exits, reuse_reused, campaign_seconds, evaluation_seconds,
    model_cost, usd_upper_bound, record_sha256
  }]
}
```

Types are declared at `ui/src/console/types.ts`. Every top-level key is optional in the TypeScript
type because the service is being extended in parallel: an absent key is rendered as an absent
value, never as a zero. Per-campaign numeric fields are `number | null`.

The endpoint may answer 404 while the service predates it. The panel renders the standard
"The console service does not answer this endpoint" state, not an empty overview.

### 3.2 `/console/p2chain` (extended)

The existing payload is unchanged; each campaign gains:

```
status: "recorded" | "in_progress",     // in_progress = directory with a world but no record yet
record_sha256: string | null,            // already carried
log_tail: { text, bytes, truncated, mtime_utc } | null,
log_tail_reason: string | null
```

`status`, `log_tail` and `log_tail_reason` are optional in the type for defensive reading. When
`status` is absent, a campaign whose record was parsed is displayed as recorded; a campaign with no
record is displayed as "record not written" (not claimed running).

### 3.3 `/console/trials?campaign=<id>`

The response gains `campaign_filter` (requested/applied/candidates are read defensively; the exact
extra keys are not assumed). Candidates carry at least: `attempt_id`, `hypothesis_id`, `family`,
`canonical_dsl`, `original_proposal`, `parameters`, `null_reasons`, `state`, `evaluation_reused`,
`reuses_evaluation_of`, `created_at_utc` (plus the existing fields). The browser additionally reads
the seven [G p.28] card fields when the service exposes them, either flat on the candidate or under
`card[field] = {value, null_reason}`; their absence is rendered as "the record states no ...".

## 4. Invariants

1. **Missing is never zero.** Every null metric renders its `reason` and names the records that
   lack it; every null per-campaign cell renders "not stated", with the aggregate metric's reason
   when that campaign is named in `records_lacking`. A partial-coverage sum (the controller's
   `partial:` reason) is shown with the one-line coverage note "over N of M records that state it".
   No null is formatted as `0`.
2. **No invented content.** Proposal text and DSL are shown only when the registry states them.
   A campaign whose proposals predate recording shows the exact sentence: "the proposal text was
   not recorded for this campaign - recording landed after it ran." It is never reconstructed from
   families, logs or the campaign record.
3. **The DSL is rendered, never evaluated.** The existing `DslSource` tokenizer is used unchanged.
4. **No cross-campaign statistic is derived.** The funnel renders the funnel's own counts. The
   overview table renders the per-campaign values. The two cumulative charts are the only derived
   series and are labelled as a running sum of the service's per-campaign values; the line stops at
   the first campaign whose value is not stated, because continuing would treat missing as zero.
5. **One source per number.** Every value on screen is a field of a console payload; provenance is
   the endpoint and its `as_of_utc` in `ConsoleHead`.
6. **Read-only.** No new fetch call sites: `useConsole` -> `readConsoleJson` (GET, no-store,
   credentials omitted, redirects refused). The campaign id is URL-encoded into the query.
7. **Output safety.** All record text is rendered as React text or as tokenizer spans; no
   `dangerouslySetInnerHTML`, no HTML injection, no `eval`.
8. **Determinism.** No randomness, no timers other than the documented 5 s polls, no retries.

## 5. UI design

### 5.1 Navigation (minimized)

Two top-level groups only:

- **Search**, always visible: `{ id: "search_overview", label: "Overview" }` and
  `{ id: "p2chain", label: "Campaigns" }`. The default panel is `search_overview`.
- **More**, COLLAPSED by default: Activity, Trials, Findings, `{ id: "campaigns", label: "C6
  records" }`, Paper PNL, and the eight artifact panels (under a small "Artifacts" sub-label).
  A panel reached through the URL hash opens the group so it is not hidden.

All existing ids are unchanged.

### 5.2 Search overview (`ui/src/panels/SearchOverviewPanel.tsx`), minimized

The default view is:

1. **Four big tiles**: Campaigns (recorded / total, with the in-progress count as the note), Unique
   evaluations, Promotions, Model cost. When a metric's `records_lacking` is non-empty, its note is
   "over N of M records that state it", where M is the service's recorded-campaign population
   (`per_campaign.length`); a null metric names the reason and the records that lack it.
2. **Compact campaign list**: id, status, unique evals, model cost, stop reason/promotion. Null
   cells say "not stated" with the aggregate's reason when it names the campaign.

Everything else is inside ONE collapsed **"More detail"** disclosure: the remaining totals and the
averages; the funnel (the service's own counts as labelled bars); the full sortable per-campaign
table (id, status, rounds, stop reason, proposals, unique evals, cost, seconds, promotions);
the two cumulative `LineChart`s (a labelled running sum in chain order that stops at the first
unstated value); and the exits-by-stage table. Null honesty is unchanged inside the disclosure.

### 5.3 P2 chain campaign browser (`ui/src/panels/P2ChainPanel.tsx`), minimized

Layout: a compact chain line (counts; the root/invalid/authority note behind a collapsed **Chain
summary** disclosure), then a two-column browser:

- **Left: campaign list.** One keyboard-accessible `<button>` per campaign: id, status badge
  (`running`, `recorded`, `record absent`, `no world`, or the record's unreadable state), and, when
  recorded, proposals / unique evaluations / cost from the record's own budget and runtime/cost
  blocks. `aria-pressed` marks the selection.
- **Right: default detail for the selected campaign** (default: first in chain order; selection is
  kept across polls). The detail component is keyed by campaign id.
  - **Status line**: recorded / running / record absent (or the unreadable state), the record's
    stop reason, and the service's `status_reason` when it carries one.
  - **Four numbers**: unique evaluations, proposals, campaign seconds, model cost, from the
    record's own budget/runtime block; a missing value is stated, never zero.
  - **Live run log** only while `status === "in_progress"`: the bounded `log_tail` with bytes,
    mtime and the truncation note; no log -> "no log captured for this run" plus
    `log_tail_reason`. A captured log for a non-running campaign is inside Technical detail.
  - **Hypotheses as compact rows**: family | variant name (the recorded `strategy:` value, else
    the attempt id) | a one-line score/source preview. Expanding a row reveals the seven [G p.28]
    card fields (value or recorded null reason), mechanism/expected sign/falsification condition,
    the declared parameters, the canonical DSL through `DslSource`, the verbatim
    `original_proposal`, and the reuse link.
  - **ONE collapsed "Technical detail" disclosure** holds identity and digests, the record source
    line, budget, rounds, exits by stage, failed evaluations, reuse, runtime/cost, the critic
    block, promotion, the attempts table (attempt id, family, outcome, reused-of, created), the
    record-absence explanation and any captured non-running log. These keep the existing helpers
    and absent-block wording.
  - Registry empty state: for a recorded campaign that predates proposal recording, candidates
    `[]` renders the exact recording sentence from invariant 2; for an in-progress campaign with no
    proposals yet, the panel says "No proposal is recorded yet" and that proposals from the next
    round appear on a later poll. Candidates whose `campaign_id` is not the selected campaign are
    not shown; if any arrived, the panel says they were withheld as belonging to another campaign.

Polling: `/console/p2chain` every 5000 ms. `/console/trials?campaign=` polls at 5000 ms only while
the selected campaign is `in_progress`; otherwise it is read once per selection. Both use
`useConsole`'s `enabled`/`pollMs` options and a child keyed by campaign id.

## 6. Failure modes

| Situation | Rendering |
|---|---|
| Endpoint 404 | Standard "The console service does not answer this endpoint" |
| p2overview payload missing a section | That section's honest "the service states no ..." state; other sections still render |
| Metric value null | `reason`, plus `records_lacking` names; never `0` |
| Funnel row count null | Row's reason; no bar |
| Cumulative value missing | Line stops before that campaign; a note names the campaign and reason |
| Chain root absent | Existing absent state (not a chain with zero campaigns) |
| Record absent for an in-progress campaign | Live block plus "record not written yet"; no zeroed record blocks |
| Record unparseable/refused | Digest stays visible; no blocks rendered; the reader's error shown |
| `log_tail: null` | "no log captured for this run", with `log_tail_reason` |
| Trials endpoint 404 | Error state naming `/console/trials?campaign=` |
| Trials payload unavailable | Its own reason/error |
| No recorded proposals, campaign already run | The recording sentence; never reconstructed content |
| No proposals yet, campaign in progress | "No proposal is recorded yet"; the next round will appear on a later poll |
| Candidates from another campaign | Withheld with a one-line warning |
| Chain campaign `status` absent | Recorded if a record parsed, otherwise "record not written" |
| Chain campaign `record_absent` | Status chip "record absent", the service's reason, no live log and no liveness claim |

## 7. Acceptance test map

`ui/src/App.test.tsx`:

- exactly two nav groups (Search, More); Overview and Campaigns always visible;
- More collapsed by default and revealed by one click, with C6 records distinct from Campaigns;
- default panel is Overview; Campaigns opens the browser; a More hash starts with More open.

`ui/src/panels/SearchOverviewPanel.test.tsx`:

- default view: the four essential tiles and the compact campaign list;
- the funnel, charts, exits, remaining totals and full table are ABSENT until More detail is pressed;
- after More detail: the same deep assertions (funnel counts, full table, charts, exits, sorting);
- partial coverage: "over N of M records that state it";
- null aggregates: reason text and `records_lacking` visible, no zero substituted;
- null per-campaign cells: "not stated";
- header click sorts the full table; nulls last;
- endpoint-missing state.

`ui/src/panels/P2ChainPanel.test.tsx`:

- the default detail is the status line, four numbers and compact hypothesis rows;
- every technical block and the full card are ABSENT until Technical detail / the row is expanded;
- expanding a row reveals the seven-field card, parameters and DSL source;
- a `record_absent` campaign is not shown as running;
- the campaign list, live-log, recorded/bare record, no-proposal, endpoint-missing and
  source-failure assertions are kept, with the deep blocks reached through their disclosures.

Commands: `npm test -- --run` (vitest), `npm run typecheck`, `npm run build`.

## 8. Deviations and ambiguities

1. **P2ChainPanel was not present on this branch.** The branch base predates commit `2fbe24b`
   ("The P2 discovery chain panel"), while the phase1 line carries it. The committed panel, its
   test, the chain types and the chain fixtures were imported byte-identically from that commit and
   then extended, so the panel id and its existing record-block rendering are preserved. This
   should be noted at merge time.
2. **The cumulative charts are derived.** The stated `/console/p2overview` contract carries
   per-campaign values and no cumulative series. D180's UI directive asks for cumulative charts, so
   the panel sums the stated per-campaign values and says so; it stops at the first unstated value
   rather than treating it as zero. If the service later publishes a cumulative series, the
   derived one should be replaced.
3. **The [G p.28] card fields are not in the enumerated `?campaign=` contract.** The browser reads
   them defensively (flat or under `card`) and shows "the record states no ..." when absent. The
   enumerated fields (family, mechanism, expected sign, falsification condition, DSL, parameters,
   null reasons) are always shown.
4. **`campaign_filter`'s exact shape is unspecified.** The type accepts an optional object with
   `campaign`, `applied`, `candidates` and unknown extra keys; the UI does not depend on it and
   independently withholds candidates belonging to another campaign.
5. **Status handling and fallback.** The service's `record_absent` is shown as "record absent",
   with its `status_reason`; it is never presented as running and its trials are not polled. The
   unreadable-record statuses keep their own labels. If the extended service omits `status`, the
   browser derives "recorded" from a parsed record and otherwise says "record not written"; it
   never claims liveness it cannot establish.

No numeric threshold is proposed; none is needed by the UI.

## 9. Security checklist (fullstack-guardian)

- **Auth/authz:** unchanged. The console is a loopback-only, read-only service; no new endpoint or
  write path is introduced in the UI, and the app sends no credentials.
- **Input:** the campaign id is encoded with `encodeURIComponent` before entering the query string;
  the UI never concatenates raw record text into URLs or HTML.
- **Output:** all record text renders through React's text escaping; DSL text renders as tokenizer
  spans; there is no `dangerouslySetInnerHTML`, `eval`, `new Function`, `innerHTML`, or dynamic
  import in the new code.
- **Data exposure:** no new source; the console API already returns the fields rendered.
- **Rate:** the two panels poll at 5 s, matching the existing live panels; the trials filter polls
  only while a campaign is in progress.

## 10. Deliverables

- `ui/src/console/types.ts` -- P2 overview types, extended chain campaign/log-tail fields, trials
  campaign filter and card fields.
- `ui/src/panels/SearchOverviewPanel.tsx` -- new panel.
- `ui/src/panels/P2ChainPanel.tsx` -- campaign browser (existing ids and helpers preserved).
- `ui/src/App.tsx` -- Search group registration and the P2 chain registration.
- `ui/src/test/console-fixtures.ts` -- overview, extended chain and per-campaign trials fixtures.
- `ui/src/panels/SearchOverviewPanel.test.tsx`, `ui/src/panels/P2ChainPanel.test.tsx`.
- `ui/src/console.css` -- browser/funnel layout classes.
