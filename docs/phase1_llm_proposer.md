# Phase 1 (P1) — the LLM proposer and the LLM critic

Status: **P1 build, dated 2026-10-12.** Authority: the plan's P1 bullet and PD53–PD55
(`docs/plan_phase1.md`), the [G p.28] process contract frozen in `docs/search_protocol.md` section 9,
the frozen `specs/search_spec.yaml` (`proposer.*`) and `specs/c6_design.md` (the campaign path).
[G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`; `[G p.N]` is the printed
page number (= the PDF page index). This document is the operator's page for the Phase-1 roles: what
they record, how to dry-run them, and the manual smoke procedure for a live provider. It adds no
threshold and restates no number the spec owns.

## 1. What P1 is, in one paragraph

The 0C campaign path already fixes the two swappable roles: the `Proposer` and `Critic` protocols of
`aiquant.campaigns.interfaces`, implemented in 0C by `aiquant.campaigns.proposer.ScriptedProposer`
and `aiquant.campaigns.critic.ScriptedCritic`. PD53: "The 0C scripted proposer and Phase 1's LLM
proposer sit behind the same request/response contract; swapping in the LLM changes no downstream
code path." P1 adds `aiquant.search.proposer`: an LLM proposer, an LLM critic and their provider
layer. Nothing downstream changes — the pipeline (`aiquant.campaigns.pipeline`) still imports neither
role — and what *does* change is what gets **recorded** (section 3) and the ability to run the loop
offline (section 4).

## 2. The [G p.28] contract, mapped to code

| [G p.28] contract element | Where it lives |
|---|---|
| Request: discovery-only summaries + the recorded feedback payload | `PromptEnvelope` (summary: C1's `ProposerContext`; feedback: `FeedbackPayload`) |
| Response: proposals carrying the hypothesis card | `parse_response` + `HypothesisCard` (seven fields, frozen order) |
| The seven card fields | `aiquant.search.proposer.prompt.CARD_FIELDS` = `proposer.hypothesis_card_fields` |
| "at most five declared variants each", 20 hypotheses | `ProposalLimits` (read from the spec by `from_spec`); the request's ceilings are the operative ones |
| The four critic checks | `CRITIC_CHECKS_DECLARED` = `proposer.critic_checks` = `aiquant.campaigns.critic.CRITIC_CHECKS` |
| A falsifiable hypothesis | the `falsifiability` check + the card's `what_would_refute_it` (null only with a reason) |
| No model invents a result | the model emits proposal *text*; every statistic comes from the deterministic evaluator |

**Nullable-with-reason is enforced, never assumed.** A card field that is missing, empty, null
without a reason, or carries a reason beside a stated value is a typed refusal
(`CARD_FIELD_MISSING` / `CARD_FIELD_EMPTY` / `CARD_NULL_WITHOUT_REASON` /
`CARD_REASON_WITHOUT_NULL`); a response that exceeds a frozen ceiling is refused, never truncated
(`PROPOSAL_LIMIT_EXCEEDED`, `VARIANT_LIMIT_EXCEEDED`).

**The prompt is discovery-only by construction** (PD55; [G p.21]: "It receives no validation ranking
or holdout metrics"). `build_prompt` takes exactly one `PromptEnvelope`, whose summary field is C1's
`ProposerContext` — the type whose closed field set and recursive redaction (every mapping key,
sequence element and string) make a validation or holdout *value* unrepresentable — and whose
feedback field is the campaign's recorded `FeedbackPayload`. A raw mapping is refused at runtime
(`PROMPT_CONTEXT_NOT_REDACTED`), so the isolation is not a convention the caller is trusted to keep.

The **feedback payload is free text**, so it is redacted by the same *machinery* rather than by the
type: `redacted_feedback` scans its strings with C1's recursive rule before an envelope exists, and a
payload that names validation/holdout information is refused (`PROMPT_FEEDBACK_NOT_REDACTED`,
chained to C1's own refusal). The channel is closed symmetrically for both prompt inputs.

**The critic cannot move a candidate** (PD54; [G p.35]). Its verdicts are `CritiqueOutcome` rows:
recorded evidence, no more. The campaign path takes no critic at all, and the guard is asserted both
by an AST scan (no `src/aiquant/campaigns` module outside the critic's own and the interface module
names the verdict type or reads `.accepted`) and behaviourally (the same planted campaign records the
same digest under a critic that rejects every proposal and one that accepts every proposal, with the
frozen-rule promotion `R_b ≥ 1` intact in both).

**The recorded `critic_version` names a critic that actually reviewed.** A version string alone
proves nothing — any caller can declare one — so the runner derives the field from the critic's own
evidence (`LlmCritic.campaign_evidence(campaign_id)` → a `CampaignCritique`: the version, the
campaign and the verdict rows together) and records `critic_version_reason:
no_critic_evidence_recorded` whenever the version is only a declaration, which is the honest 0C
reading while no critic is wired into the campaign path. Evidence for another campaign, an evidence
object with no verdicts, or a declared version that contradicts the evidence is a refusal.

*On the in-process fake's agreement with the scripted critic:* the fake **calls the scripted
critic's own check functions**, so the conformance suite's "both critics agree" test is a **drift
guard** (frozen check list, order and verdict envelope), not independent verification. The
non-override suite builds a reviewer that genuinely disagrees (`FixedVerdictProvider`).

## 3. What every call records ([G p.25], [G p.32], PD53)

`LlmProposer` implements the frozen `Proposer` protocol and adds recording. Per completed call
(`CallRecord`, published by `ProposerRecording.to_mapping()`):

| Field | Meaning |
|---|---|
| `prompt_hash` | SHA-256 over the canonical JSON of the **exact two messages** (`canonical_prompt_hash`); a campaign's value is that hash, or the digest over the ordered hashes when a campaign needed several calls — **of that campaign only** (see the scoping note below) |
| `response_sha256` | SHA-256 of the response text (the proposals themselves are recorded as proposals) |
| `provider`, `model_id`, `model_version` | the declared provider, the explicit model id sent as `model`, and the model string the provider reported |
| `proposer_seed` / `proposer_seed_reason` | the seed sent, or the reason none was (`provider_accepts_no_seed_parameter`) |
| `prompt_tokens`, `completion_tokens` / `tokens_reason` | the reported counts, or null with `provider_reported_no_usage` (missing is never zero) |
| `cost_estimate` / `cost_reason` | tokens × the declared price table, or null with the reason |
| `refusal_code` | the parse refusal this call's response hit (`None` for a response that parsed): a **billed** call is recorded even when its response is refused, so the cost evidence is complete rather than a lower bound |
| `seed_capability_note` | the provider's **declared** statement about honouring a seed (see the smoke procedure) |

**The recording is scoped to one campaign.** A proposer is reused across a phase (one object,
hundreds of campaigns), so `LlmProposer.start_campaign(campaign_id)` opens the scope that
`last_recording`/`prompt_hash` read, and the runner calls it before asking for proposals. Proposing
with no scope is `CAMPAIGN_SCOPE_MISSING`; proposing for another campaign without a fresh scope is
`CAMPAIGN_SCOPE_MISMATCH`. Without that, the second campaign's `prompt_hash` would cover the first
campaign's calls as well (failing the plan's P1 gate: the hash must regenerate from *that* campaign's
inputs) and its cost line would be a running total.

A call that **did not return** records nothing: the provider call happens before the recorder is
touched, so a timeout or a transport error leaves no row — and the campaign's whole evidence stays
honest, because a call that never returned was never answered.

**The campaign record's live fields.** `run_campaign` reads the provenance of any proposer that
implements `aiquant.campaigns.interfaces.ProposerProvenance` (a read-only `prompt_hash` /
`prompt_hash_reason` pair). With the LLM proposer the record carries the canonical hash and
`prompt_hash_reason: None`; with the scripted proposer it keeps the 0C pair (`None` +
`no_llm_in_0c`). The record builder refuses a hash without provenance or a null without a reason, so
the field cannot be half-live. `run_campaign` additionally accepts `critic_version`, so a record
names the critic that actually reviewed the campaign (`llm-p1-critic-v2`) instead of the scripted
default.

**Cost where the C6 runtime expects it** ([G p.32]: "Measure … model cost per campaign"):
`aiquant.campaigns.runtime.measurement_field_rows(model_cost_per_campaign=...)` publishes the value
in the `model_cost_per_campaign` row (unit `currency`, denominator "one campaign"); without a value
the row keeps `None` + `no_llm_in_0c`, which is the correct 0C reading.

**The price table is a declared input, not a measurement.** `aiquant.search.proposer.PRICE_TABLE`
holds US dollars per million tokens for the declared model ids, each with its `source` label. It is
operator-maintained: **check it against the vendor's published price list before a live call.** A
model with no entry records its cost as null with `no_declared_price_for_the_model` rather than
guessing.

## 4. The dry run (no campaign, no real data, no live call)

```console
$ uv run python -m aiquant.search.proposer.cli --dry-run --provider fake \
      --spec <a FROZEN search spec> [--seed 20261012] [--out-dir <dir>]
```

It runs **one** propose → critique cycle against the **fixture-scale** null world (the nulls
generator's own `zero_edge` site, built in a temporary directory and never written), prints the
request, the provider's response text, the proposals with their attempt ids and card fill counts, the
critic's verdicts, the recorded fields and the cost line, and exits 0. Exit codes follow the campaign
CLI: 0 ok, 2 input missing, 3 refused.

Two refusals are deliberate:

* **a DRAFT spec is refused.** The dry run reads the spec through the campaign-path gate
  (`require_frozen`), exactly as a campaign does; today `specs/search_spec.yaml` is `DRAFT_v1`, so the
  dry run needs an explicit frozen spec. Build one the way the C6 tests do
  (`tests/unit/campaigns/support.py:frozen_spec_file`: the real tree with the declared fixture
  overrides, re-validated through the real loader).
* **a live provider is refused** unless `--allow-live-call` is given *and* its key is present. Even
  then the command performs **one** cycle and never a campaign.

[G p.32] governs the whole path: "implement a minimal proposer/compiler loop before null
certification, **without exposing it to real discovery performance**". A dry run views no discovery
performance, real or simulated: the fake's responses are declared texts, no evaluation runs, and the
campaign's own statistics are never computed.

## 5. Manual smoke procedure (a live provider, operator-run)

This is a **manual** procedure. It is not part of `make check`, no test performs it, and no Phase-1
artifact may depend on it.

1. **Keys.** `OPENAI_API_KEY` / `DEEPSEEK_API_KEY` exist only in the gitignored `.env` (or the
   operator's shell). Never put a key in a file, a log, a commit or a command line: this repo's keys
   are read from the environment only (`ProviderKey.from_env`), and a redacted `repr` is all anything
   prints. To export from `.env` for one shell: `set -a; . ./.env; set +a`.
2. **Prices.** Check `PRICE_TABLE` against the vendor's published list before spending anything.
3. **Spec.** Use a FROZEN spec file (section 4); the real spec's status is still `DRAFT_v1`.
3b. **Check the seed parameter is honoured** before relying on reproducibility. Every endpoint
   declares its seed claim *and the evidence behind it* (`Endpoint.seeds_note`). To verify: run the
   same prompt twice with the same seed and the same model, and confirm the two responses are
   identical; record the outcome in the endpoint's note (and set `seeds_supported=False` for a
   vendor that ignores the parameter, which makes the record carry no seed rather than a seed that
   was not honoured).
   **OUTCOME (measured 2026-10-16, both endpoints, the frozen spec):** the check FAILED for both —
   OpenAI (gpt-4.1-mini-2025-04-14) returned different responses on two same-seed cycles under the
   v2 prompt (2 vs 6 proposals; one earlier v1-prompt pair matched and was not reproduced), and
   DeepSeek (deepseek-chat) likewise differed. **Both endpoints now set `seeds_supported=False`**;
   the seed is not sent, and the records carry `proposer_seed_reason` (the vendor's parameter is
   not honoured) instead of a seed. A call's reproducibility rests on its recorded `prompt_hash` +
   `response_sha256` + model id/version, exactly as the call rows already carry.
4. **Run one cycle.**
   ```console
   $ uv run python -m aiquant.search.proposer.cli --dry-run --provider deepseek \
         --allow-live-call --spec <a FROZEN search spec> --out-dir /tmp/p1-smoke
   ```
   The cost line prints the estimated spend for the cycle (one proposer call plus one critic call per
   proposal); a 12-proposal cycle is 13 calls, which at the declared prices and roughly 1k prompt /
   2k completion tokens per call is a few US cents.
5. **Check, then record.** The output must show `status=FROZEN_v1`, a 64-hex `prompt_hash`, the
   model version the provider reported, the token counts and a non-null cost. **Verify by hand that
   the response's card fields are honest rationales** ([G p.28]: "A story written after seeing a
   winning chart is not a preregistered rationale") — a live smoke call is a check of the plumbing,
   never evidence of an effect, and its output must not be presented as a discovery.
6. **Stop.** One cycle. No campaign is run from a smoke call; the certified campaign is P2's, at the
   frozen budget.

## 6. Known finding reported to the controller (0C, not P1; resolved)

While building the dry run, the **scripted** critic was run against the **scripted** proposer's own
output for the first time (the 0C critic is delivered but not wired into any campaign path):
`ScriptedCritic().review(...)` refuses **all 12** of `ScriptedProposer().propose(...)`'s proposals
with `dependent_on_unavailable_inputs`, naming `['decision:', 'execution:', 'gross_limit:', 'mask:',
'portfolio:', 'score:', 'strategy:', '<family>_v1']`. The cause is the tokenizer: `_tokens` strips
`(),=*+/<>-` but **not** `:` or newlines, so the block keys (`strategy:`, `score:`, …) survive as
unknown tokens, and the strategy *name* value on the `strategy:` line (`trend_v1`) is not in
`AVAILABLE_TOKENS`/`_BLOCK_KEYWORDS` either. The two 0C deliverables are therefore mutually
inconsistent; the fix belongs to the 0C work package (it changes `aiquant/campaigns/critic.py`
behaviour and its fixture readings, which this work package must not touch). Phase-1 code is not
affected: the LLM critic's own contract (the four frozen checks, a typed refusal when one is
missing, recorded verdicts) is independent of it, and the in-process fake **mirrors** the scripted
checks faithfully — which is why a dry run prints `dependent_on_unavailable_inputs` failures rather
than a clean sweep. The conformance suite cross-checks the two critics over the same proposals, so
whichever way the controller resolves it, drift between the pair will fail that suite.

**Resolved in 0C** (the critic-reference fix, 2026-10-12): the check no longer tokenises raw text.
It extracts what the source **references** through the frozen C2 parse stage
(`aiquant.search.dsl.referenced_inputs`), so the seven [G p.27] block keys and their declared values
are declarations and never references, an operator name is the grammar's own vocabulary, and a
source the grammar refuses fails closed. All 12 scripted proposals now pass all four checks, and a
source naming an input the pipeline does not have is still refused by the same check with the same
message (``tests/unit/campaigns/test_critic.py``). The mirror needed no change - it calls the
scripted functions themselves - and the conformance suite passes on both sides. The campaign path is
untouched: it never consults the critic (PD54), so the fix changes no campaign record.

## 7. Boundaries

* No campaign is run by P1 code, and no real crypto data is read: the dry run's world is the
  generator's own fixture-scale null, and every test is offline.
* No API key is needed to build, test or dry-run: the providers that would use one are opt-in and
  refused by default, and the suite asserts the refusal.
* The LLM roles change neither the frozen decision function, nor the budget, nor the region rules;
  the historian of this work is `docs/plan_phase1.md` P1 and PD53–PD55.

## 8. The re-ask policy and the `declared_parameters` clarification (design delta, 2026-10-16)

**Why, in one paragraph.** The first live smoke call (DeepSeek, this procedure) was refused:

```
REFUSED: RESPONSE_MALFORMED: hypotheses[0].variants[0].declared_parameters.portfolio is not an
exact number: Invalid literal for Fraction: 'top_bottom_quintile'
```

The model put a *structural choice* (the block key `portfolio` and its category value
`top_bottom_quintile`) into `declared_parameters`, where a tunable symbol with an exact numeric
value belongs - exactly the kind of guess the prompt must not invite, because [G p.27]'s own
example block declares `portfolio: top_bottom_quintile` **in the source** and the cap as the
tunable parameter. And with no re-ask policy, that one malformed response would have killed a P2
campaign. The full design is `specs/lpr_design.md`.

### 8.1 The re-ask policy

* **Scope.** `LlmProposer.propose` re-asks a *completed* call whose response the parser refused
  with `RESPONSE_MALFORMED` or a `CARD_*` code (`CARD_FIELD_MISSING`, `CARD_FIELD_EMPTY`,
  `CARD_NULL_WITHOUT_REASON`, `CARD_REASON_WITHOUT_NULL`). Nothing else is re-asked: a provider
  failure (`PROVIDER_*`) records nothing and propagates (a call that never returned was never
  answered), and a ceiling breach (`PROPOSAL_LIMIT_EXCEEDED`, `VARIANT_LIMIT_EXCEEDED`) or any
  pre-call boundary propagates on its first refusal.
* **Bounded attempts.** One first attempt plus **two re-asks** - at most 3 calls per request, same
  prompt, same seed, every call's request identical. The cap is the declared constant
  `MAX_PROPOSER_ATTEMPTS` in `aiquant/search/proposer/llm.py`; it is not a CLI flag, not a
  constructor argument and not a spec leaf. [G] states no retry count: the number is the
  controller's declared policy default (package brief 2026-10-16), recorded in the constant.
* **Every attempt is recorded.** Each attempt is its own `CallRecord` in the open campaign scope,
  with its 1-based `attempt_index`, its `refusal_code` (or `None`), the tokens and the cost the
  provider reported: the schedule is billed per call, so the campaign's cost line covers every
  attempt rather than a lower bound. `ProposerRecording.to_mapping()` publishes `reattempts`
  (how many of the campaign's calls were attempts after a first one: **the attempt count in the
  campaign's evidence**) - and the dry run prints it. The recording also carries `policy_version`
  (below), so the evidence names the policy that produced it.
* **All attempts malformed ⇒ still refused.** With the cap reached the last refusal is re-raised
  and every attempt stays recorded; the proposer never fabricates a proposal set, and the campaign
  fails *with complete cost evidence* instead of failing on attempt one.
* **The [G p.25] reading.** "Do not overwrite a failed run with a successful retry. A retry links
  to its predecessor and declares whether inputs changed." Nothing is overwritten: the refused
  attempts stay in the record, the attempt index links each attempt to its predecessor, and the
  identical `prompt_hash` and seed declare that the inputs did not change.
* **Who is unaffected.** The caller and `run_campaign` do not change (the runner still calls
  `propose` once, unguarded); the scripted 0C proposer has no path into the policy; the in-process
  fake provider is untouched (it simply never emits a malformed response).
* **The critic's live path carries the same policy** (added 2026-10-16: section 8.5): `review`'s
  refusal path is guarded exactly as `propose`'s, so one malformed critique no longer kills a
  campaign either.
* **Controller rulings recorded (2026-10-16).** Two escalations from this delta were ruled and are
  now part of the policy: (a) `PROPOSAL_LIMIT_EXCEEDED`/`VARIANT_LIMIT_EXCEEDED` are deliberately
  **not** re-asked - a ceiling breach is a behavioral signal, re-asking an over-eager model wastes
  calls, and the refusal is recorded; (b) the frozen **window grid stays out of the request
  block** for P2 - an off-grid window is refused later by the C2 compiler
  (`WINDOW_NOT_ON_GRID`), recorded per proposal; publishing the grid into the request block is a
  schema change deferred to a future prompt schema version.

### 8.2 The prompt clarification

`SYSTEM_PROMPT` (`src/aiquant/search/proposer/prompt.py`) gained three instructions between the
existing variant paragraph and the JSON skeleton, and the skeleton's leaf now reads
`[[str, number]]`:

1. `declared_windows_days` is a list of whole day counts, e.g. `[2, 7]` - never `"2d"`, never a
   word;
2. `declared_parameters` carries **only** the variant's tunable symbols, each as `[symbol, value]`
   with an **exact numeric value** (a JSON number like `0.01`, or a decimal string like `"0.01"`);
   the symbol is one the variant's `source` uses. The block keys (`strategy`, `score`, `mask`,
   `portfolio`, `gross_limit`, `decision`, `execution`) and descriptive categories (a portfolio
   name, a decision time, an execution rule) are **never** declared parameters: those structural
   choices are written in `source`, where [G p.27]'s example declares
   `portfolio: top_bottom_quintile` and `cap` as the tunable symbol;
3. a minimal **well-formed variant example**: the full [G p.27] seven-line block with the tunable
   `cap`, `declared_windows_days: [2, 7]` and `declared_parameters: [["cap", 0.01]]`. (The *bare*
   expression form is deliberately not used as the example: it is refused at compile time with
   `MISSING_CROSS_SECTIONAL_UNIVERSE`, verified offline against the frozen limits. The example's
   values are declared ones - the repo's frozen block values and the declared example cap of
   `tests/unit/search/proposer_support.py:declared_parameter_proposal` - never improvised
   numbers.)

The wire-shape review of the other instructed fields (`family`, `name`, `source`, the card
`value`/`null_reason`) found no further improvised-value hazard: each is parser-checked as a
non-empty string and the example shows them as text. One hazard is **not** fixed here and is
flagged: the prompt cites "the frozen window grid" but the request block does not publish the grid,
so an off-grid window parses and is refused later by the C2 compiler
(`WINDOW_NOT_ON_GRID`) - publishing the grid would change the request-block schema.

### 8.3 The policy-version bump (PD53)

PD53: "a prompt change is a new `proposer_policy_version`, never a silent edit." The prompt text
changed, so `LLM_PROPOSER_POLICY_VERSION` is **`llm-p1-proposer-v2`** (from
`llm-p1-proposer-v1`), with the change list in the constant's comment. It reaches every campaign
record through the existing `proposer.policy_version` → `proposer_policy_version` field of the C6
record - no record field is added or renamed. `PROMPT_SCHEMA_VERSION` stays
`p1-proposal-request-v1`: the *request block's* wire shape did not change; the prompt-text change
is what the policy version carries.

**The critic's version does not change.** `LLM_CRITIC_VERSION` stays **`llm-p1-critic-v1`**
(2026-10-16): PD53's version rule is prompt-driven, and the reviewer's system prompt, its four
checks and its inputs are identical - the re-ask is behavior around an unchanged question. (The
proposer's bump was owed to its *prompt* change; its re-ask rode along because the version changed
anyway.) The critic's re-ask is still visible under v1: every call row it records carries its
`attempt_index` and its refusal code, so the evidence is self-describing rather than merely
versioned.

### 8.4 The smoke procedure after this change

The procedure in section 5 stands, with one consequence to expect: a cycle can now cost up to
three proposer calls **per propose request**, and up to three critic calls **per review**, where a
response is malformed (each attempt is recorded and priced); a cycle on well-formed responses
costs exactly what it did before. The printed "recorded fields: proposer: {...}" and
"critic: {...}" rows carry the policy version and the attempt counts (`reattempts`), so the
controller can see from the output alone whether a re-ask happened.

### 8.5 The critic's live path: the same bounded re-ask (2026-10-16 follow-up)

`LlmCritic.review` had the identical exposure: the runner's propose-stage filter calls `review`
unguarded (`runner.py:522`), so one malformed critique killed the campaign. It now mirrors the
proposer's policy:

* **Scope.** A completed review whose response `_verdicts` refuses with `CRITIC_CHECK_MISSING` (a
  frozen check omitted) or `RESPONSE_MALFORMED` (no JSON, a malformed verdict) is re-asked - same
  prompt, same seed, same checks and selection history - per `CRITIC_REASK_REFUSALS`, the critic's
  own declared set.
* **Bounded attempts.** `MAX_CRITIC_ATTEMPTS = 3` (one first review plus two re-asks), declared in
  the critic's module and pinned equal to `MAX_PROPOSER_ATTEMPTS` by the suite, so neither role's
  cap can drift from the other's silently.
* **A verdict is never re-asked.** A well-formed review stands, accepting or rejecting: the policy
  re-asks shape errors, never judgment (PD54). `CRITIC_CHECK_UNKNOWN` (a requested check outside
  the frozen four - a request/configuration boundary) and every `PROVIDER_*` failure propagate on
  their first occurrence.
* **Every attempt is recorded**, in the shared `CriticLedger`, with its `attempt_index`, its
  `refusal_code`, tokens and cost; `CriticLedger.reattempts` (published by `to_mapping()`, printed
  in the dry run's critic row) is the reviewer's re-ask count. All attempts malformed ⇒ the last
  refusal is re-raised and **no verdict row is recorded**.
* **The version stays `llm-p1-critic-v1`** (section 8.3).

One consequence flagged to the controller (the P2 package is not this package's to change): the
per-review critic cost bound printed before a review
(`aiquant.phase1.campaign._LoggedCritic`) declares `critic_calls=1`; under this policy a review
can consume up to `MAX_CRITIC_ATTEMPTS` calls when the response is malformed, so that printed
bound is exact only for well-formed reviews.

## 9. The input vocabularies in the request (2026-10-16; prompt schema v2)

**Why, in one paragraph.** The first real campaign (P1-REAL-0001) proposed 3 hypotheses; the critic
reviewed them; **zero evaluations ran**. The pipeline refuses every compiled program that reads a
field outside its evaluator's decision panel (`campaigns.pipeline.READABLE_FIELDS` =
`{close, eligible, quote_volume}`, the C3 panel's own columns) with
`reliance_on_an_unavailable_input` at the pre-evaluation feasibility screen ([G p.29]: "Reject
candidates with … reliance on an unavailable input"), and the model could know neither the readable
vocabulary nor the window grid: the request published neither. This delta publishes both, as a
**new request-block schema** (`PROMPT_SCHEMA_VERSION` v1 → v2) and a **new system prompt**
(`LLM_PROPOSER_POLICY_VERSION` v2 → v3, PD53).

### 9.1 The request block v2

A new top-level `available_inputs` section joins the canonical request block (canonical JSON sorts
it first):

```json
{"available_inputs": {"readable_fields": ["close", "eligible", "quote_volume"],
                      "window_grid_days": [1, 2, 3, 5, 7, 10, 14, 21, 30, 60, 90, 180, 365]},
 "campaign": {...}, "discovery_summary": {...}, "feedback": {...}, "limits": {...},
 "schema_version": "p1-proposal-request-v2"}
```

* **`readable_fields`** is C3's decision-panel vocabulary,
  `aiquant.search.eval.features.PANEL_FIELDS` - the evaluator's own declared columns
  (`build_decision_panel`) - **not** a copy of the campaigns literal: the proposer layer imports
  the search-layer tuple, and the test suite pins `set(PANEL_FIELDS) ==
  campaigns.pipeline.READABLE_FIELDS` (the gate that refused P1-REAL-0001),
  `tuple(PANEL_FIELDS) == ProposalLimits.from_spec(spec).readable_fields`, and
  `set(PANEL_FIELDS) < {spec.field_id for spec in dsl.FIELDS}`. The DSL grammar declares eight
  fields (`ret_1d`, `volatility`, `dollar_volume`, `funding_rate`, `past_funding_sum` among them);
  the panel carries three, so publishing the wider grammar vocabulary would teach the model fields
  the pipeline refuses.
* **`window_grid_days`** is the frozen PD43 grid - the spec leaf `dsl_limits.window_grid_days`,
  read by `ProposalLimits.from_spec` exactly as the C2 compiler reads it (`load_limits`); a test
  pins the proposer's grid equal to the compiler's.
* Both live on `ProposalLimits` (the frozen-limits object the envelope renders), are **required
  fields** - a limits object that does not declare its vocabularies cannot silently render a
  prompt - and are validated at construction: non-empty, unique, and every readable field a
  declared DSL field.

### 9.2 The prompt

The system prompt gains the availability rule and points at the section:

> The request's `available_inputs` declares the readable fields and the frozen window grid: a
> `source` may read only those fields, and every window it declares must be a grid day count -
> anything else is refused before evaluation ([G p.27, 29]).

and the `declared_windows_days` sentence now says "whole day counts drawn from the request's window
grid". The variant example's mask now reads `quote_volume` instead of `past_funding_sum`: the
example added in section 8.2 would **itself** have been refused at the pipeline's screen (measured:
its dependency graph reads `close`, `eligible`, `past_funding_sum`, and only the first two are
readable), so the example is corrected to be executable under the published vocabulary
(`mask: eligible AND quote_volume < cap`, reading exactly the panel's three fields).

### 9.3 Versions

* `PROMPT_SCHEMA_VERSION` v1 → **`p1-proposal-request-v2`**: the request block's wire shape changed
  (the new section) - unlike the re-ask package, which changed no request shape and deliberately
  kept the schema at v1.
* `LLM_PROPOSER_POLICY_VERSION` v2 → **`llm-p1-proposer-v3`**: the system prompt *text* changed
  (PD53: "a prompt change is a new `proposer_policy_version`, never a silent edit"). The two
  versions move independently and name different things: the schema names the request block's
  shape, the policy names the prompt that interprets it.
* `LLM_CRITIC_VERSION` stays `llm-p1-critic-v1` (no critic prompt change).

### 9.4 Untouched, and flagged

The card fields, the critic checks, the start list, the pipeline, the runner and the P2 package are
untouched. **Flagged to the controller (not this package's to change): the [G p.28] start-list
tension.** The frozen start list names `past_funding_interaction`, whose scripted variants read
`past_funding_sum`; the scripted critic's `AVAILABLE_TOKENS` holds the full DSL field table (so the
critic *accepts* that family), while the pipeline's panel vocabulary refuses it at the feasibility
screen. The LLM proposer now sees only the readable three, so a funding-based mechanism is not
expressible from the model's side either; whether the scripted proposer's funding family is a
deliberate pre-rejection or a residual inconsistency is a design ruling for the controller
(evidence: `campaigns/proposer.py` `_FAMILY_EXPRESSIONS["past_funding_interaction"]`,
`campaigns/critic.py` `AVAILABLE_TOKENS`, `campaigns/pipeline.py` `READABLE_FIELDS`).

## 10. The proposal-width nudge (design delta, 2026-10-16; prompt policy v4)

**Why, in one paragraph.** The seven real Phase-1 campaigns (P1-REAL-0001..0007,
`data/reports/phase1/`, read-only) ran the live proposer under policy v3 and drew **tiny, narrow
proposals**: the critic reviewed 3 proposals in each of 0003-0006 and 3 per round in 0007, and every
proposal in every campaign belonged to the single family `trend` — against the certified
`search.hypotheses_max = 20`, `proposer.variants_per_hypothesis_max = 5` and
`search.unique_evaluations_max = 1000` ([G p.28]: "Use 20 hypothesis proposals, at most five
declared variants each, plus a fixed neighborhood study, with a hard total ceiling of 1,000 unique
evaluations"). P1-REAL-0007 is the sharpest case: three rounds of 3 proposals, `stop_reason =
stopped_family_all_variants_failed`, 2 unique evaluations of 1,000. The search was starved on the
model's side of a contract the budget already permits. The full design is `specs/lpr_design.md`
section 9.

### 10.1 What changed, and what did not

The system prompt's text changed; **nothing else did**. The request block stays **schema v2** (its
wire shape is identical - the numbers were already published in `limits`), the seven-field card
contract is untouched, `parse_response` and its refusals are untouched, the frozen ceilings, the
start list, the critic checks, the pipeline and the runner are untouched, and no campaign-record
field is added, renamed or re-typed. The two version axes move independently, as in section 9.3:
the *schema* names the request block's shape, the *policy* names the prompt that interprets it.

### 10.2 The exact change

Replaced (one sentence):

> Propose at most the declared number of hypotheses.

with (one paragraph; the worked-example and card paragraphs below it are unchanged):

> The request's `limits` declare this request's budget: up to `max_hypotheses` distinct hypotheses,
> each with up to `max_variants_per_hypothesis` declared variants (the [G p.28] pilot ceilings). Use
> that budget: proposing several distinct, independently reasoned hypotheses is preferred to one,
> and diversity across the declared start-list families is encouraged wherever the published
> `available_inputs` vocabulary can express them. Those ceilings are a suggested pilot ceiling, not
> a target to fill with duplicates ([G p.28]): every hypothesis still carries its own reasoning.

The pre-existing sentence that follows it is unchanged: "Each hypothesis names one family from the
declared start list, declares its variants, and carries the seven-field hypothesis card:".

Three properties are design, not prose:

* **Anchored, not hardcoded.** The fixed text names the `limits` *keys*; the numbers and the start
  list reach the model only through the canonical request block the same call already carries. A
  prompt that baked `20` in would go stale with the spec and could contradict the block beside it;
  a test renders the same envelope at three declared ceilings and pins one unchanged system message
  with three different `limits` values.
* **Truthful about the panel.** Family diversity is asked for **only where the published
  `available_inputs` vocabulary can express it** - the funding family is not expressible in the
  current panel (section 9.4), and this delta must not manufacture an unexpressible proposal.
  Whether the frozen [G p.28] start list should keep such a family is the controller's ruling; it
  is now more load-bearing because the model is explicitly encouraged to diversify.
* **No filler.** [G p.28]'s own qualifier travels with the nudge ("not a target to fill with
  duplicates") and the card/parse contract remains the bar: one well-reasoned hypothesis is still a
  compliant answer, and an over-draw is still refused (`PROPOSAL_LIMIT_EXCEEDED`), never truncated.

### 10.3 The policy-version bump (PD53)

PD53: "a prompt change is a new `proposer_policy_version`, never a silent edit." The prompt text
changed, so `LLM_PROPOSER_POLICY_VERSION` is **`llm-p1-proposer-v4`** (from `llm-p1-proposer-v3`),
with the change list in the constant's comment. It reaches every campaign record through the
existing `proposer.policy_version` → `proposer_policy_version` field of the C6 record - no record
field is added or renamed. `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`**: the request
block's wire shape did not change (unlike section 9, where the new `available_inputs` section moved
the schema to v2 and the text followed in the same change). `LLM_CRITIC_VERSION` stays
`llm-p1-critic-v1` (no critic text, check or input changed).

### 10.4 What to expect, and what is flagged

* **The dry run and the offline suite are unaffected**: the in-process `FakeProvider` reads the
  request block only (`providers.py::_proposals`), so its deterministic responses, the printed
  hashes and the cost lines do not move. What does move - by design - is the *prompt hash* of every
  real call, which is why the policy version is recorded beside it.
* **The next real campaign should draw wider**, which raises the review and evaluation counts per
  round toward the certified ceilings; the cost per cycle scales with the draw, and [G p.25]'s
  matched-budget obligation (PD56) is computed at the realized operating point, not at this
  package's.
* **Flagged to the controller (not this package's to change): the start-list tension** of section
  9.4 is now more likely to be exercised - a diversifying model may declare
  `past_funding_interaction`, which the panel cannot express; the prompt's qualifier is the guard
  this package can ship.
* **Flagged: the draw size is not a recorded field.** A record carries proposal counts, not the
  number of hypotheses per round (a hypothesis is represented by its variant-level proposals), so
  this delta's evidence is reconstructed from `critic.board` and `rounds.per_round[*].proposed`. If
  the controller wants the per-round draw as first-class evidence, that is a P2 record-shape change,
  not this package's.

## 11. The scale-aware worked example (design delta, 2026-10-16; prompt policy v5)

**Why, in one paragraph.** The worked example's mask was `eligible AND quote_volume < cap` with
`declared_parameters: [["cap", 0.01]]` - and the prompt never stated what scale `quote_volume` is
on. A live model copies the example's shape (P1-REAL-0007's A0003 declared exactly this `cap` and
its evaluation refused at the then-unbound symbol; `docs/status.md` section 7), so the prompt was
teaching a **degenerate cross-section**: the C3 fixture's eligible volumes run 12,000,000 to
28,800,000 (the mask admits **nothing** there, and every rebalance is `per_leg = 0`), and the real
W-RD panel's eligible volumes run from 1.06e7 (p1) to 8.61e8 (p90) (the mask admits at most one
zero-volume cell on any of the panel's 1,461 days). With the binding machinery now merged, the
example's *values* are load-bearing: a faithful copy must be executable **and** buy a tradeable
draw. The full design is `specs/lpr_design.md` section 10.

### 11.1 What changed, and what did not

The system prompt's text changed; **nothing else did**. The request block stays **schema v2** (its
wire shape is identical), the seven-field card contract is untouched, `parse_response` and its
refusals are untouched, the frozen ceilings, the start list, the critic checks, the pipeline and the
runner are untouched, and no campaign-record field is added, renamed or re-typed. `quote_volume`'s
measure and scale are stated as a **unit declaration about a readable field**, not as a protocol
value: no request-block ceiling, no start-list family and no [G p.28] limit value moves into the
fixed text (the v4 nudge's anchoring property is unchanged). The two version axes move
independently, as in section 10.3: the *schema* names the request block's shape, the *policy* names
the prompt that interprets it.

### 11.2 The exact change

**One new sentence**, appended to the `available_inputs` paragraph (the v3 availability rule below
it is unchanged):

> `quote_volume` is a per-day USD-notional measure (order 10^6 to 10^9 on this panel): a mask
> threshold over it is chosen on that scale, and a threshold like 0.01 is off-scale - it admits
> nothing that trades.

**The example variant**, in the same place, with every other element byte-for-byte unchanged (the
seven block keys and their declared values, the strategy name, the score line's `days=2d` window,
`declared_windows_days: [2]`, the JSON shape):

```diff
-{"name": "trend_cap", "source": "strategy: trend_v1\nscore: rank(momentum(close, days=2d))\n
- mask: eligible AND quote_volume < cap\nportfolio: top_bottom_quintile\n gross_limit: 0.98\n
- decision: daily_00_UTC\nexecution: next_hour_with_delay_costs\n",
- "declared_windows_days": [2], "declared_parameters": [["cap", 0.01]]}
+{"name": "trend_floor", "source": "strategy: trend_v1\nscore: rank(momentum(close, days=2d))\n
+ mask: eligible AND quote_volume > floor\nportfolio: top_bottom_quintile\n gross_limit: 0.98\n
+ decision: daily_00_UTC\nexecution: next_hour_with_delay_costs\n",
+ "declared_windows_days": [2], "declared_parameters": [["floor", 1000000]]}
```

(The single logical lines above are wrapped for this document only; the example JSON inside the
prompt string carries `\n` escapes for the source block, exactly as a JSON response would. The
variant name follows its mask: `trend_cap` -> `trend_floor`.)

Three properties are design, not prose:

* **The example can be copied.** The declared `floor = 1,000,000` is at the bottom of the band the
  sentence states; on the C3 fixture panel the mask admits the **full** eligible cross-section
  (five names on every decision day) and the walk's legs are available, and on the real panel it
  admits 60,383 of 60,401 eligible cells. Both directions are pinned by test: the v4 shape
  (`quote_volume < 1/100`) admits none on the same fixture panel.
* **A floor, not a re-scaled cap.** The panel's liquidity screen is a floor ([G p.14]'s "above $10
  million" carried by the PB2 eligibility leaf), a copied floor variant trades, and a re-scaled cap
  would teach the inverse screen (exclude the most liquid names). Nothing pinned the cap direction:
  the `cap`-by-name pins in the suite belong to *other fixtures* - the critic-conformance proposal
  `proposer_support.declared_parameter_proposal` and `test_critic.py`'s own `[G p.27]` block, both
  `past_funding_sum` sources - not to the prompt's example; `specs/lpr_design.md` section 10.2 is
  the check.
* **Stated, not hidden.** The failure mode this delta fixes was an *unstated unit*; the sentence
  now states it once, and the example shows a value on that scale. The claim is measured on this
  repository's two panels, not asserted: on both, a 0.01 threshold selects nothing that trades.

### 11.3 The policy-version bump (PD53)

PD53: "a prompt change is a new `proposer_policy_version`, never a silent edit." The prompt text
changed, so `LLM_PROPOSER_POLICY_VERSION` is **`llm-p1-proposer-v5`** (from `llm-p1-proposer-v4`),
with the change list in the constant's comment. It reaches every campaign record through the
existing `proposer.policy_version` -> `proposer_policy_version` field of the C6 record - no record
field is added or renamed. `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`** (no
wire-shape change), and `LLM_CRITIC_VERSION` stays **`llm-p1-critic-v1`** (no critic text, check or
input changed) - both pinned by test.

### 11.4 What to expect, and what is flagged

* **The dry run still runs**; the fake provider reads the request block only, so its responses and
  the cost lines are unchanged. The dry run's printed **prompt hash moves by design** (the system
  message is part of the hash) - that is what the policy version is recorded beside.
* **The next real campaign's copied variants should trade.** A faithful copy of the example now
  admits the eligible cross-section instead of an empty one; the evaluation, screen and promotion
  rules are untouched, and nothing about this delta promises a *good* candidate - only a draw that
  can enter the pipeline.
* **Flagged to the controller: the example floor's value (10^6) is a package-declared illustration
  value** (no [G] page states a mask floor over `quote_volume`); it is recorded in
  `specs/lpr_design.md` section 10.7 for ratification, with the PB2 leaf's $10^7 ([G p.14]) named as
  the one-line alternative.
* **Flagged: the 18 zero-volume eligible cells** on the real panel (LENDUSDT 2020-10,
  ICPUSDT 2022-06, COCOSUSDT 2023-05/06) - the eligibility *window's* reading, recorded as 0 and
  never as a missing code. Not this package's to change; named because the v4 example's mask turned
  on exactly such cells.

## 12. The critic's check polarity and declared vocabulary (design delta, 2026-10-16; critic v2)

**Why, in one paragraph.** The live proposer -> critic smoke of 2026-10-16 (policy v5,
`gpt-4.1-mini`, run by the controller) returned **8 proposals across all four families**, and the
live critic **rejected 7 of 8 on `already_represented`** with reasons that say the opposite of a
failure - "The declared selection history shows no accepted variants or represented families, so
the 'trend' family is **not yet represented**" - recorded `passed: false`. The one accepted row was
the only one the model judged represented-in-history: the recorded polarity is the **inverse** of
the scripted critic's (`ScriptedCritic.already_represented` returns True exactly when the family is
*not* in history). The cause is in the fixed text: `CRITIC_SYSTEM_PROMPT` stated the four checks as
**questions** ("`already_represented` - is the family already represented in the declared selection
history?") while the response schema demands `{"passed": bool, "reason": str}`; a reviewer
answering the question literally writes `passed: false` for a family that should pass, refusing
exactly the proposals the protocol wanted accepted. The same ambiguity cut the other way for
`dependent_on_unavailable_inputs`: the smoke accepted a proposal scoring `past_funding_sum`, a
field the real panel cannot provide, because the review request published no available-input
vocabulary to judge against. The failure starves the search, and it is the throttle the "thin draw"
finding (sections 10-11) was partially mis-attributed to: much of the draw that *was* made was
thrown away at the review stage. The fix is prompt- and input-side only: the checks are stated as
**PASS conditions** under one stated `passed` convention, and the review request publishes the same
declared vocabularies the proposer's request already publishes. The full design is
`specs/lpr_design.md` section 11.

### 12.1 What changed, and what did not

Two things changed, both in the reviewer's own inputs:

1. the fixed system text (`CRITIC_SYSTEM_PROMPT`): every check is one explicit PASS condition,
   under one convention sentence;
2. the built review request (`LlmCritic.build_prompt`): it gains an `available_inputs` block
   (critique request schema v2) and one sentence stating what the request declares - or that a
   vocabulary is **not declared**.

Nothing else did. The response JSON shape (`{"checks": {"<check name>": {"passed": bool,
"reason": str}, ...}}`), the seven-field [G p.28] card contract, `_verdicts` and its refusals, the
bounded re-ask policy and its caps, the frozen decision function, the runner and every
campaign-record field are untouched. The *proposer* is untouched too: `SYSTEM_PROMPT`,
`LLM_PROPOSER_POLICY_VERSION` (v5) and `PROMPT_SCHEMA_VERSION` (`p1-proposal-request-v2`) do not
move - this is the critic's own axis. The vocabulary reaches the reviewer at the two construction
sites, from the same `limits.readable_fields` / `limits.window_grid_days` the proposer's request
publishes: the campaign path (`aiquant.phase1.campaign`) and the dry run / section-5 smoke path
(`aiquant.search.proposer.cli`).

### 12.2 The exact change

**The fixed text** (the changed lines verbatim; the [G p.28] citation, the RECORDED EVIDENCE
sentences and the JSON shape are the v1 text's, byte for byte):

```diff
-You review ONE proposal and answer the four frozen checks, in order:
-  mechanism_coherence - is the stated mechanism coherent, and is a prediction stated for a
-  declared family?
-  already_represented - is the family already represented in the declared selection history?
-  dependent_on_unavailable_inputs - does the proposal name any field or operator outside the
-  declared available set?
-  falsifiability - does the card state what would refute the hypothesis?
-You see the proposal and the campaign's declared selection history only. No performance
-number exists in your input, and a reviewer must not invent one.
+You review ONE proposal and answer the four frozen checks, in order. `passed` is true exactly
+when the check's PASS condition holds:
+  mechanism_coherence - PASS when a coherent mechanism is stated and a prediction is given for
+  a declared family.
+  already_represented - PASS when the family is NOT already represented in the declared
+  selection history (this check exists to stop duplicates; a new family passes).
+  dependent_on_unavailable_inputs - PASS when the proposal names no field or operator outside
+  the declared available set.
+  falsifiability - PASS when the card states what would refute the hypothesis.
+You see the proposal, the campaign's declared selection history and the request's declared
+available-input vocabulary only. No performance number exists in your input, and a reviewer
+must not invent one. The request's `available_inputs` block declares the closed set this
+campaign can read - the readable fields and the frozen window grid - and the set is closed:
+a field or operator outside it fails `dependent_on_unavailable_inputs`. A vocabulary the
+request does not declare is not declared: never invent one.
```

(The diff's lines are wrapped for this document only; the constant's own text carries one check
per line, exactly as v1 did. The check-line and convention wording is pinned in
`tests/unit/search/test_p1_resilience.py::test_the_critic_text_states_every_check_as_a_pass_condition`,
and the text carries no `?` at all.)

**The request block** gains one section, carrying what the proposer's `available_inputs` already
carries (the C3 decision-panel fields and the PD43 grid the C2 compiler enforces):

```json
"available_inputs": {"readable_fields": ["close", "eligible", "quote_volume"],
                     "window_grid_days": [1, 2, 3, 5, 7, 10, 14, 21, 30, 60, 90, 180, 365]}
```

(The values shown are the frozen `specs/search_spec.yaml` leaves the campaign path reads - C3's
`PANEL_FIELDS` and the PD43 grid; a different spec renders its own declared leaves, and *never* a
substituted default.)

A review with **no** declared vocabulary renders both entries `null` and the user message says, in
words, "The available-input vocabulary is not declared: the request declares no readable fields and
no window grid, and a reviewer must never invent one."; a half-declared request names the missing
half. An undeclared set is never rendered as an empty list, which a reviewer would read as "nothing
is available" - the same missing-is-never-zero discipline the record's null-with-reason fields
follow. The declared vocabulary is validated like `ProposalLimits`' own: a non-empty
`readable_fields` must be non-blank, duplicate-free and declared by the frozen DSL grammar; a
non-empty `window_grid_days` must be positive whole day counts, strictly ascending; a malformed one
is `SPEC_MISMATCH` at construction, before any call.

**The reproduction, offline.** With the v1 text and a stub provider that answers the question
literally ("... the family is not yet represented", `passed: false`), `LlmCritic.review` records
`accepted=False` where `ScriptedCritic.review` accepts the identical proposal - the recorded
polarity inverted, in one test, with no live call. The v1 request block's missing
`available_inputs` key is readable from `build_prompt` directly. Both are pinned by the new tests
(doc section 12.4).

### 12.3 The version bump (PD53)

PD53: "a prompt change is a new ... version, never a silent edit." This delta changes the
reviewer's prompt (text *and* request block), so `LLM_CRITIC_VERSION` is **`llm-p1-critic-v2`**
(from `llm-p1-critic-v1`), with the change list in the constant's comment. The bounded re-ask
policy rode under v1 because it changed no prompt, check or input (section 8.5); it rides under v2
unchanged, and every call row still carries its `attempt_index` and refusal code. The critique
request block's own `schema_version` moves `p1-critique-request-v1` -> **`p1-critique-request-v2`**
(its wire shape gained a key), named by the new `CRITIQUE_SCHEMA_VERSION` constant - the critique
request's axis is its own, not `PROMPT_SCHEMA_VERSION`'s. `LLM_PROPOSER_POLICY_VERSION` **stays
`llm-p1-proposer-v5`** and `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`**. Every pin
that asserted v1 is carried to v2, never weakened (`test_p1_proposal_width.py`,
`test_p1_resilience.py`, `test_p1_dry_run_cli.py`, `tests/unit/phase1/test_p2_campaign.py`,
`tests/unit/phase1/test_p2_cli.py`; `test_p2_rounds.py`'s critique-call filter now reads the
constant).

### 12.4 What to expect, and what is flagged

* **The scripted critic is untouched and remains the polarity reference.** The conformance suite
  keeps asserting the LLM critic (over the in-process fake, which mirrors the scripted checks)
  agrees with `ScriptedCritic` check-for-check; the new tests add the literal-answer case end to
  end: the reviewer's own "not yet represented" with `passed: true` is recorded as an
  **acceptance**, and the same sentence with `passed: false` as a rejection. The recording is
  literal (PD54: a verdict is the reviewer's declared evidence) - which is exactly why the *prompt*
  had to change.
* **The smoke's raw rows are the controller's record, not this package's artefact.** The evidence
  used here is the controller's report (8 proposals, 4 families, 7 rejections on
  `already_represented` with "not yet represented" reasons); `data/reports/phase1/` is read-only
  and this package reads none of it. Honest limit, as in section 10.1: a campaign record carries
  verdicts, not prompts or the reviewer's request, so the defect is reproduced offline from the
  fixed text itself and the live confirmation is the controller's re-smoke (section 5).
* **What the re-smoke should show is a checkable row, not a good candidate.** A rejection's reason
  now has to name a failure of a stated PASS condition; a rejection whose reason says the family is
  *not* represented would contradict the text the reviewer was given - the contradiction is visible
  in the row itself.
* **Flagged: the dry run's critic prompt hash moves by design** (the system message and the request
  block are part of it). The dry run's printed lines and the *proposer's* hash are unchanged; the
  printed `critic_version` moves to v2, which is the one pinned line this delta moves there. The
  dry run's critique requests are pinned to carry the declared vocabularies by
  `test_p1_dry_run_cli.py::test_the_dry_runs_reviews_carry_the_vocabularies_the_request_declares`,
  and the campaign path's by the extended end-to-end test in `tests/unit/phase1/test_p2_campaign.py`.
* **Flagged: the `phase1/campaign.py` threading is a two-line edit in another agent's live file**
  (the campaign-accounting package); it is reported to the controller for merge resolution. The
  `search/proposer/cli.py` threading is this package's own, and is flagged because the brief named
  one construction site and there are two.

## 13. The card field's either-or rule (design delta, 2026-10-17; prompt policy v6)

**Why, in one paragraph.** P1-REAL-0009's third attempt refused **in seconds**:

```
REFUSED: CARD_REASON_WITHOUT_NULL: hypotheses[3].card.what_is_predicted states a value and a
null_reason together
```

with `proposer: calls=3`. The bounded re-ask policy worked exactly as declared - the live model
returned the same malformed card shape on all three attempts, each call was recorded with its
refusal code, and the third refusal was re-raised - so the campaign was refused rather than
recorded with a cherry-picked subset. The cause is in the prompt: it never said that exactly one
of `value`/`null_reason` may be populated per card field, while the answer sketch beside it
(`{"value": str|null, "null_reason": str|null}`) shows both keys and invites filling both. The
parser is the recording and was right; it stays untouched. The prompt now states the rule. (The
failure is sampling-dependent: earlier v4/v5 campaigns parsed fine.) The full design is
`specs/lpr_design.md` section 12.

### 13.1 What changed, and what did not

The system prompt's text changed; **nothing else did**. The request block stays **schema v2** (its
wire shape is identical), the response sketch and the seven-field card contract are untouched,
`parse_response` and its refusals are untouched (`CARD_REASON_WITHOUT_NULL` still refuses a value
beside a reason, with the same message), the re-ask sets and cap are untouched, the frozen
ceilings, the start list, the critic checks, the pipeline, the runner and the campaign record are
untouched, and no campaign-record field is added, renamed or re-typed. The v4 width-nudge
paragraph is carried **byte-for-byte** and the v5 scale sentence is unchanged. The two version
axes move independently, as in sections 10.3 and 11.3: the *schema* names the request block's
shape, the *policy* names the prompt that interprets it.

### 13.2 The exact change

The v5 card paragraph's package-authored sentence (the one that stated only the null branch) is
replaced by the explicit either-or rule; the paragraph's other sentences are byte-for-byte:

```diff
-Every card field must be present in your response. A field you cannot state is null WITH a
-non-empty reason string; an omitted field is refused. A story written after seeing a winning
-chart is not a rationale ([G p.28]).
+Every card field must be present in your response. Each card field is either a stated value with
+its `null_reason` null or omitted, or `value` null with a non-empty `null_reason` - never both; a
+field that carries a value and a `null_reason` together is refused and re-asked, and so is an
+omitted field. A story written after seeing a winning chart is not a rationale ([G p.28]).
```

(The diff's lines are wrapped for this document only; the constant carries them as one logical
paragraph. The [G p.28] sentences - the seven-field list and "A story written after seeing a
winning chart is not a rationale ([G p.28])" - are verbatim.)

Three properties are design, not prose:

* **The rule has one home, and it reads before the sketch.** The exclusivity is stated in the
  card paragraph, ahead of the answer sketch, so the sketch's two typed keys cannot be read as an
  invitation to fill both. It is pinned byte-for-byte by
  `test_p1_card_either_or.py::test_the_fixed_text_states_the_either_or_rule`.
* **The old wording is gone, not shadowed.** The replacement carries both halves of the old
  sentence ("or omitted" for the value branch; "a non-empty `null_reason`" for the null branch),
  so nothing is lost and no second, ambiguous statement of the same contract stands beside the
  rule. Pinned by `::test_the_old_ambiguous_wording_is_gone`.
* **The record stays literal.** The parser's strictness is unchanged: a value beside a reason
  still refuses with `CARD_REASON_WITHOUT_NULL`, the whole response is refused (never a
  cherry-picked subset of hypotheses), the re-ask cap still bounds the spend, and after it the
  campaign-level refusal propagates. Pinned by
  `::test_a_value_with_a_reason_still_refuses_with_the_same_code` and the two end-to-end re-ask
  tests.

### 13.3 The policy-version bump (PD53)

PD53: "a prompt change is a new `proposer_policy_version`, never a silent edit." The prompt text
changed, so `LLM_PROPOSER_POLICY_VERSION` is **`llm-p1-proposer-v6`** (from `llm-p1-proposer-v5`),
with the change list in the constant's comment. It reaches every campaign record through the
existing `proposer.policy_version` -> `proposer_policy_version` field - no record field is added
or renamed. `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`** (no wire-shape change), and
`LLM_CRITIC_VERSION` stays **`llm-p1-critic-v2`** (no critic text, check or input changed) - both
pinned by test. Every v5 pin is carried to v6, never weakened (`test_p1_proposal_width.py`,
`test_p1_resilience.py`, the new `test_p1_card_either_or.py`).

### 13.4 What to expect, and what is flagged

* **The dry run still runs**; the fake provider reads the request block only, so its responses and
  the cost lines are unchanged. The dry run's printed **proposer prompt hash moves by design**
  (the system message is part of the hash) - that is what the policy version is recorded beside.
* **The re-ask path is verified end to end offline.** With a stub provider returning the malformed
  shape twice and then a valid response, the third attempt is accepted and `reattempts` records
  `2`; with the malformed shape three times, the campaign-level call refuses with
  `CARD_REASON_WITHOUT_NULL` and the recording names all three refused attempts. The existing
  re-ask tests covered a different malformed code (one re-ask to success) and the cap on other
  codes; the new module closes exactly that gap.
* **Flagged: the either-or sentence is package-authored prompt text.** No [G] page states
  card-field exclusivity in those words; its basis is [G p.28]'s card, the plan's
  nullable-with-reason discipline and the parser the 0C record already fixes. It is recorded in
  `specs/lpr_design.md` section 12.7 for ratification.
* **Flagged: the fix states the rule; it does not guarantee the model obeys it.** The malformed
  shape is sampling-dependent, and the re-ask cap stays three attempts (no cap or retry change is
  commissioned). If the first v6 live campaign still fails on this code, the refusal is the honest
  recorded outcome - and the row now names a contradiction with explicit printed text, which is
  evidence about the model rather than a silent prompt defect.
* **Flagged: `docs/status.md`'s "current policy of record" bullet still names `v5`.** It is the
  controller's journal, not this package's file; the controller updates it on the merge.

## 14. The negation form (design delta, 2026-10-17; prompt policy v7)

**Why, in one paragraph.** P1-REAL-0009 - the first campaign to complete and reach the primary
test (D166) - recorded **four compile refusals, all of them the reversal family**, each with the
same typed code and detail (the evidence D160 added):

```
UNRESTRICTED_CODE_EXECUTION: malformed expression: unexpected token '-'
```

The model wrote the negation the way one normally writes it - `score: rank(-momentum(close,
days=2))` - and the frozen grammar refused it: the DSL has **no unary minus** (`-` is a binary
operator; a minus attached to a digit is a literal sign). The controller verified against the real
compiler that `rank(0 - momentum(close, days=2))`, `rank(momentum(close, days=2) * -1)` and
`rank(-1 * momentum(close, days=2))` all compile. One of the four [G p.28] start-list families -
reversal with cost limits - was therefore systematically un-compilable as the model naturally wrote
it: 4 of 8 proposals in P1-REAL-0008 and -0009. The ruling (D166, the D165 precedent): **teach the
form in the fixed text and do not touch the grammar** - the C2 grammar/compiler is frozen and
certified, and a unary-minus production would need its own typing, canonicalisation and
certification analysis to express what the language already expresses three ways. The prompt now
states the form. The full design is `specs/lpr_design.md` section 13.

### 14.1 What changed, and what did not

The system prompt's text changed; **nothing else did**. One sentence is **appended** to the
variant-source paragraph; no existing sentence is edited, because no existing sentence is
superseded (unlike section 13.2's replacement). The request block stays **schema v2** (its wire
shape is identical), the response sketch and the seven-field card contract are untouched,
`parse_response` and its refusals are untouched, the re-ask sets and cap are untouched, the frozen
ceilings, the start list, the critic checks, the pipeline, the runner and the campaign record are
untouched, and no campaign-record field is added, renamed or re-typed. The v4 width-nudge
paragraph, the v5 scale sentence and the v6 either-or rule are carried **byte-for-byte**. The
grammar, compiler and canonicaliser are **not edited** (`COMPILER_VERSION` stays `c2-dsl-1`; no
file under `src/aiquant/search/dsl/` changes), so no canonical hash or certified fixture can move
for this delta. The two version axes move independently, as in sections 10.3, 11.3 and 13.3: the
*schema* names the request block's shape, the *policy* names the prompt that interprets it.

### 14.2 The exact change

The new sentence follows the variant-source paragraph's last sentence; the four existing sentences
are byte-for-byte:

```diff
 Each variant carries a DSL source built only from the declared primitives, and declares its
 windows (in days, on the frozen window grid) and its parameters BEFORE any evaluation
 ([G p.27, 29]). Proposal text is a declared input to a deterministic evaluator: no model
 invents a result ([G p.28]).
+The DSL has no unary minus: to negate a score, write `0 - X` or multiply by the literal `-1`,
+e.g. `rank(0 - momentum(close, days=2))`.
```

(The diff's lines are wrapped for this document only; the constant carries the paragraph as one
logical line, its line pieces cut for the source's 100-column limit. The prompt pins the sentence
by test: `test_p1_negation_form.py::test_the_fixed_text_states_the_negation_form`.)

Three properties are design, not prose:

* **The example is extracted, not asserted beside the text.** The test reads the inline example
  out of `SYSTEM_PROMPT` itself and feeds that string through `parse_expression` ->
  `compile_source` (the real `specs/search_spec.yaml` limits) -> `accept_for_evaluation`, and then
  one fixture-scale walk. A fixed text that taught a form the compiler refuses would fail the
  test; the prompt and the machinery are pinned to agree.
  (`test_p1_negation_form.py::test_the_negation_example_is_the_prompt_own_text`,
  `::test_the_prompt_negation_example_compiles_through_the_real_compiler`,
  `::test_the_prompt_negation_example_evaluates_on_the_fixture_world`.)
* **The recording stays literal.** The grammar is untouched: `rank(-momentum(close, days=2))` still
  refuses with `UNRESTRICTED_CODE_EXECUTION` and the same detail, `COMPILER_VERSION` is still
  `c2-dsl-1`, and the frozen operator set still carries `-` as a binary operator only. Pinned by
  `::test_the_unary_minus_form_is_still_refused_by_the_frozen_grammar` and
  `::test_the_frozen_grammar_is_the_certified_one`.
* **Every existing sentence is carried byte-for-byte.** The paragraph's four existing sentences,
  the v4 nudge, the v5 scale sentence and the v6 either-or rule are asserted whole by
  `::test_the_carried_text_is_byte_for_byte_unchanged`, and the earlier modules' own byte pins stay
  green unchanged.

### 14.3 The policy-version bump (PD53)

PD53: "a prompt change is a new `proposer_policy_version`, never a silent edit." The prompt text
changed, so `LLM_PROPOSER_POLICY_VERSION` is **`llm-p1-proposer-v7`** (from `llm-p1-proposer-v6`),
with the change list in the constant's comment. It reaches every campaign record through the
existing `proposer.policy_version` -> `proposer_policy_version` field - no record field is added
or renamed. `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`** (no wire-shape change), and
`LLM_CRITIC_VERSION` stays **`llm-p1-critic-v2`** (no critic text, check or input changed) - both
pinned by test. Every v6 pin is carried to v7, never weakened (`test_p1_proposal_width.py`,
`test_p1_resilience.py`, `test_p1_card_either_or.py`, the new `test_p1_negation_form.py`).

### 14.4 What to expect, and what is flagged

* **The dry run still runs**; the fake provider reads the request block only, so its responses and
  the cost lines are unchanged. The dry run's printed **proposer prompt hash moves by design**
  (the system message is part of the hash) - that is what the policy version is recorded beside.
* **The taught form is verified end to end offline.** The extracted example compiles under the real
  limits and evaluates once on the C3 fixture world; the second taught form (`X * -1`) produces the
  identical series, summary and legs there (its canonical hash differs because its source differs).
  The un-negated form is re-derived as a refusal. No live call, no campaign, nothing under `data/`.
* **Flagged: the negation sentence is package-authored prompt text.** No [G] page states that the
  DSL has no unary minus or how to spell a negation; its basis is the frozen C2 grammar
  (`specs/c2_design.md`), the language's own accepted forms and D166's ruling. It is recorded in
  `specs/lpr_design.md` section 13.7 for ratification.
* **Flagged: the fix states the form; it does not guarantee the model obeys it.** If a v7 live
  campaign still writes unary minus, the compile refusal is the honest recorded outcome - and the
  `compile_refusals` row now names a contradiction with explicit printed text, which is evidence
  about the model rather than a silent prompt defect. A compile refusal is not re-asked (the
  response parsed; the failure is after the proposer returns), and no retry or cap change is
  commissioned.
* **Flagged: the inline example uses `days=2`, the worked example uses `days=2d`.** Both are on the
  published grid and both compile (measured in `specs/lpr_design.md` section 13.1); the brief's
  suggested example is reproduced verbatim, and no existing sentence is edited to align the
  spelling because every existing sentence must stay byte-for-byte.
* **Flagged: `docs/status.md`'s "current policy of record" bullet still names `v6`.** It is the
  controller's journal, not this package's file; the controller updates it on the merge.

## 15. The expressibility constraint (design delta, 2026-10-17; prompt policy v8)

**Why, in one paragraph.** The real chain's last four campaigns show one start-list family
consuming draw budget and producing **zero** evaluations. P1-REAL-0011's record carries two
compile refusals, both `past_funding_interaction`, both `UNRESTRICTED_CODE_EXECUTION` with detail
`'funding_rate_average' is not a frozen operator ([G p.27])` - the model *invented* an operator
name. P1-REAL-0010's record carries one feasibility refusal, `past_funding_interaction`,
`reliance_on_an_unavailable_input`, detail `the compiled program reads ['funding_rate'], which the
evaluator's decision panel does not carry`. P1-REAL-0009's record carries four compile refusals of
eight proposals, of which two are `past_funding_interaction` inventing `funding_rate_interaction`
(the other two are the reversal family's unary minus, fixed by v7); P1-REAL-0008's
`pipeline_exits` records `compile_refused:DslRefusalError: 4` of eight proposals, though that
record predates the per-refusal detail and cannot attribute them. The family drew 2 of 8 proposals
in 0008, 2 of 8 in 0009, 1 of 7 in 0010 and 2 of 8 in 0011 - about 2 of every 8 draws - and none
of those proposals reached an evaluation. The panel's readable vocabulary is
`available_inputs.readable_fields = close, eligible, quote_volume`; `funding_rate` is declared by
the DSL grammar but the evaluator's decision panel does not carry it, so no variant can read
funding. The family is therefore not expressible, and every draw on it is refused before
evaluation. D154 nevertheless ratified that the **frozen four-family [G p.28] start list stays
published verbatim** in the request: the start list is the protocol's declaration, and hiding a
data limitation inside the protocol text would be wrong. The fix is therefore the v5/v7 kind - one
factual sentence in the fixed text that explains the constraint the model cannot otherwise know.
The full design is `specs/lpr_design.md` section 14.

### 15.1 What changed, and what did not

The system prompt's text changed; **nothing else did**. One sentence is **inserted into** the
`available_inputs` paragraph, immediately after the availability sentence and before the
`quote_volume` scale sentence; no existing sentence is edited, added to or removed. The request
block stays **schema v2** and its content is untouched - in particular
`limits.start_list_families` still publishes the frozen four families verbatim (D154), so the
protocol declaration is not hidden or rewritten. No family is forbidden: the sentence states a
consequence of the published vocabulary ("cannot be turned into a variant here"), never an
instruction not to propose a family. The response sketch, the seven-field card contract,
`parse_response` and its refusals, the re-ask sets and cap, the frozen ceilings, the critic checks,
the pipeline, the runner and the campaign record are untouched. The [G p.28] paragraphs, the v4
width nudge, the v5 scale sentence, the v6 either-or rule and the v7 negation sentence are carried
**byte-for-byte**. The grammar, compiler and canonicaliser are **not edited**
(`COMPILER_VERSION` stays `c2-dsl-1`; no file under `src/aiquant/search/dsl/` changes), so no
canonical hash or certified fixture can move for this delta.

### 15.2 The exact change

The new sentence is inserted in the `available_inputs` paragraph; the paragraph's two existing
sentences are byte-for-byte:

```diff
 The request's `available_inputs` declares the readable fields and the frozen window grid: a
 `source` may read only those fields, and every window it declares must be a grid day count -
 anything else is refused before evaluation ([G p.27, 29]).
+The request's `available_inputs` block is the closed vocabulary a variant's `source` may read:
+a start-list family whose mechanism requires an input outside that set cannot be turned into a
+variant here, and a proposal that names such an input - or invents an operator - is refused
+before evaluation and spends draw budget for nothing.
 `quote_volume` is a per-day USD-notional measure (order 10^6 to 10^9 on this panel): a mask
 threshold over it is chosen on that scale, and a threshold like 0.01 is off-scale - it admits
 nothing that trades.
```

(The diff's lines are wrapped for this document only; the constant carries the paragraph as one
logical line, its line pieces cut for the source's 100-column limit. The prompt pins the sentence
by test: `test_p1_expressibility.py::test_the_fixed_text_states_the_expressibility_constraint`.)

Three properties are design, not prose:

* **The sentence is factual, not a prohibition.** It says a family whose mechanism needs an input
  outside the published set "cannot be turned into a variant here" - a statement about
  expressibility under this request - and that a proposal naming such an input, or inventing an
  operator, "is refused before evaluation and spends draw budget for nothing". It never says a
  family may not be proposed, never names a family, and does not touch the published start list.
  The v4 diversity clause ("diversity across the declared start-list families is encouraged
  wherever the published `available_inputs` vocabulary can express them") is unchanged; the new
  sentence explains it rather than replacing it. Pinned by
  `test_p1_expressibility.py::test_the_sentence_informs_and_forbids_no_family` and
  `::test_the_start_list_publication_is_untouched`.
* **The sentence's claims are the machinery's own.** A valid source reading the grammar field
  `funding_rate` compiles (the grammar declares it) and is refused by the pipeline's own
  `feasibility_screen` with `reliance_on_an_unavailable_input` before evaluation; an invented
  operator (`funding_rate_average`) refuses at compile with `UNRESTRICTED_CODE_EXECUTION` and
  detail `'funding_rate_average' is not a frozen operator ([G p.27])`, the exact recorded shape
  of P1-REAL-0011. Pinned by
  `test_p1_expressibility.py::test_the_sentence_is_factual_about_the_machinery`.
* **Every existing sentence is carried byte-for-byte.** The [G p.28] paragraphs (including "not
  a target to fill with duplicates"), the v4 width nudge, the v5 scale sentence, the v6 either-or
  rule and the v7 negation sentence are asserted whole by
  `test_p1_expressibility.py::test_the_carried_text_is_byte_for_byte_unchanged`, and the earlier
  modules' own byte pins stay green unchanged.

### 15.3 The policy-version bump (PD53)

PD53: "a prompt change is a new `proposer_policy_version`, never a silent edit." The prompt text
changed, so `LLM_PROPOSER_POLICY_VERSION` is **`llm-p1-proposer-v8`** (from `llm-p1-proposer-v7`),
with the change list in the constant's comment. It reaches every campaign record through the
existing `proposer.policy_version` -> `proposer_policy_version` field - no record field is added
or renamed. `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`** (no wire-shape change), and
`LLM_CRITIC_VERSION` stays **`llm-p1-critic-v2`** (no critic text, check or input changed); the
compiler stays **`c2-dsl-1`** - all pinned by test. Every v7 pin is carried to v8, never weakened
(`test_p1_proposal_width.py`, `test_p1_resilience.py`, `test_p1_card_either_or.py`,
`test_p1_negation_form.py`, the new `test_p1_expressibility.py`).

### 15.4 What to expect, and what is flagged

* **The dry run still runs**; the fake provider reads the request block only, so its responses and
  the cost lines are unchanged. The dry run's printed **proposer prompt hash moves by design**
  (the system message is part of the hash) - that is what the policy version is recorded beside.
* **The start list is untouched.** `limits.start_list_families` in every rendered request is still
  the frozen four [G p.28] families, verbatim, in the same order; the sentence does not move,
  filter, reorder or hide one. Pinned by
  `test_p1_expressibility.py::test_the_start_list_publication_is_untouched`.
* **Flagged: the expressibility sentence is package-authored prompt text.** No [G] page says that
  a start-list family may be unexpressible under a panel; its basis is the recorded evidence
  (P1-REAL-0008..0011), the published `available_inputs` vocabulary, [G p.29]'s "reliance on an
  unavailable input" rejection and D154's ruling. It is recorded in `specs/lpr_design.md` section
  14.7 for ratification.
* **Flagged: the fix informs; it does not forbid and does not guarantee the model obeys it.** If a
  v8 campaign still draws `past_funding_interaction`, the pre-evaluation refusal remains the honest
  recorded outcome - now against an explicit printed explanation, which is evidence about the
  model rather than a silent prompt gap. No retry, sleep, cap change or family removal is
  commissioned.
* **Flagged: the sentence names no family and no field.** It points at the request's own
  `available_inputs` block, so it cannot go stale beside the panel it accompanies and it keeps the
  fixed text free of values (the v4 design rule). A future panel that carries funding would make
  the sentence true in a new way without an edit; the version bump would still be required only
  for a text change.
* **Flagged: `docs/status.md`'s "current policy of record" bullet still names `v7`.** It is the
  controller's journal, not this package's file; the controller updates it on the merge.

## 16. The at-least-one-variant rule (design delta, 2026-10-17; prompt policy v9)

**Why, in one paragraph.** P1-REAL-0014 ran round 1 fully and then **refused in round 2**:
`RESPONSE_MALFORMED: hypotheses[3] declares no variants; a hypothesis declares at least one`
(RC=3; the campaign's completed round was discarded, which is a separate fix in flight and not this
package's file). The fixed text's sentence - "Each hypothesis names one family from the declared
start list, **declares its variants**, and carries the seven-field hypothesis card" - never states
that **at least one** variant is mandatory. The parser refuses an empty `variants` list with that
exact message under `RESPONSE_MALFORMED` (the variant-list branch of
`src/aiquant/search/proposer/prompt.py::parse_response`), and `RESPONSE_MALFORMED` is in
`REASK_REFUSALS`, so a model that returned the empty-variant shape answered the re-ask the same way
every time: the bounded policy spent its attempts and the campaign refused. This is another live
response-shape gap of the same class as v6 (the card either-or rule), v7 (the negation form) and
v8 (the expressibility constraint): each was a prompt gap the recording correctly refused. The
ruling is D165's precedent - **fix the prompt, keep the parser strict**. The full design is
`specs/lpr_design.md` section 15.

### 16.1 What changed, and what did not

The system prompt's text changed; **nothing else did**. One sentence is **inserted** into the
hypothesis-card paragraph, immediately after the seven-field card list and before "Every card field
must be present in your response."; no existing sentence is edited, added to or removed. The request
block stays **schema v2** and its content is untouched; the response sketch, `parse_response` and
its refusals, `REASK_REFUSALS`, `MAX_PROPOSER_ATTEMPTS`, the frozen ceilings, the critic checks, the
pipeline, the runner and the campaign record are untouched. The [G p.28] paragraphs, the v4 width
nudge, the v5 scale sentence, the v6 either-or rule, the v7 negation sentence and the v8
expressibility sentence are carried **byte-for-byte**. The grammar, compiler and canonicaliser are
**not edited** (`COMPILER_VERSION` stays `c2-dsl-1`; no file under `src/aiquant/search/dsl/`
changes), so no canonical hash or certified fixture can move for this delta.

### 16.2 The exact change

The new sentence follows the card field list; the surrounding text is byte-for-byte:

```diff
 Each hypothesis names one family from the declared start list, declares its variants, and
 carries the seven-field hypothesis card:
   what_is_predicted, over_what_horizon, why_the_effect_might_exist, why_it_survives_costs,
   which_population, what_would_refute_it, which_known_factor_could_explain_it.
+Every hypothesis must declare at least one variant in its `variants` list; a hypothesis that
+declares none is refused and re-asked.
 Every card field must be present in your response. ...
```

(The diff's lines are wrapped for this document only; the constant carries the paragraph as one
logical string, its line pieces cut for the source's 100-column limit. The prompt pins the sentence
by test: `test_p1_at_least_one_variant.py::test_the_fixed_text_states_the_at_least_one_variant_rule`.)

Three properties are design, not prose:

* **The sentence states the parser's own rule.** `parse_response` has refused an empty `variants`
  list since the initial P1 build with `RESPONSE_MALFORMED` and the message
  `hypotheses[<i>] declares no variants; a hypothesis declares at least one`; the sentence adds no
  new threshold, it states the existing invariant in the fixed text. It names the response's own
  key (`variants`) and no family, field or value that could go stale. Pinned by
  `test_p1_at_least_one_variant.py::test_the_parser_refuses_an_empty_variant_list_with_the_same_code_and_message`.
* **The sentence is truthful about the re-ask.** `RESPONSE_MALFORMED` is in `REASK_REFUSALS` and
  the cap is `MAX_PROPOSER_ATTEMPTS` (one first attempt plus two re-asks); a hypothesis that
  declares none is refused and re-asked, and if every attempt returns the same shape the refusal
  stands at the cap. Pinned by
  `test_p1_at_least_one_variant.py::test_an_empty_variant_shape_twice_then_a_valid_response_is_accepted` and
  `::test_the_response_sketch_and_the_reask_sets_are_unchanged`.
* **Every existing sentence is carried byte-for-byte.** The [G p.28] paragraphs (including "not a
  target to fill with duplicates"), the v4 width nudge, the v5 scale sentence, the v6 either-or
  rule, the v7 negation sentence and the v8 expressibility sentence are asserted whole by
  `test_p1_at_least_one_variant.py::test_the_carried_text_is_byte_for_byte_unchanged`, and the
  earlier modules' own byte pins stay green unchanged.

### 16.3 The policy-version bump (PD53)

PD53: "a prompt change is a new `proposer_policy_version`, never a silent edit." The prompt text
changed, so `LLM_PROPOSER_POLICY_VERSION` is **`llm-p1-proposer-v9`** (from
`llm-p1-proposer-v8`), with the change list in the constant's comment. It reaches every campaign
record through the existing `proposer.policy_version` -> `proposer_policy_version` field - no record
field is added or renamed. `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`** (no wire-shape
change), and `LLM_CRITIC_VERSION` stays **`llm-p1-critic-v2`** (no critic text, check or input
changed); the compiler stays **`c2-dsl-1`** - all pinned by test. Every v8 pin is carried to v9,
never weakened (`test_p1_proposal_width.py`, `test_p1_resilience.py`,
`test_p1_card_either_or.py`, `test_p1_negation_form.py`, `test_p1_expressibility.py`, the new
`test_p1_at_least_one_variant.py`).

### 16.4 What to expect, and what is flagged

* **The dry run still runs**; the fake provider reads the request block only, so its responses and
  the cost lines are unchanged. The dry run's printed **proposer prompt hash moves by design**
  (the system message is part of the hash) - that is what the policy version is recorded beside.
* **The parser and the re-ask policy are untouched.** An empty variant list still refuses with the
  same code and message, and `RESPONSE_MALFORMED` is still re-askable; a test asserts both, so a
  future "helpful" parser that accepted `[]` - or a widened/weakened re-ask set - fails offline.
* **Flagged: the at-least-one sentence is package-authored prompt text.** [G p.28] says "at most
  five declared variants each" and states no minimum; the minimum is the frozen response
  contract's own invariant (`parse_response`'s empty-list refusal, present since the initial P1
  build). The sentence merely states that invariant to the model. It is recorded in
  `specs/lpr_design.md` section 15.7 for ratification.
* **Flagged: the fix informs; it does not guarantee the model obeys it.** If a v9 campaign still
  returns a hypothesis with no variants, the recorded `RESPONSE_MALFORMED` refusal after the
  bounded re-asks remains the honest outcome - now against an explicit printed rule, which is
  evidence about the model rather than a silent prompt gap. No retry, sleep, cap change or parser
  relaxation is commissioned.
* **Flagged: the discarded completed round is a separate fix in flight.** This package does not
  touch `src/aiquant/phase1/campaign.py` or `src/aiquant/campaigns/**` (another agent's files); it
  changes only the prompt text, its version and the proposer tests.
* **Flagged: `docs/status.md`'s "current policy of record" bullet still names `v8`.** It is the
  controller's journal, not this package's file; the controller updates it on the merge.

## 17. The declared-symbol converse rule (design delta, 2026-10-17; prompt policy v10)

**Why, in one paragraph.** Two real campaigns record the same failure class,
`evaluation_failed:EvaluationInputError`: P1-REAL-0015's `evaluation_failures[0]` is
`P1-REAL-0015-A0008` with the detail "the compiled program reads the declared parameter(s)
`['funding_rate_30d']`, which this evaluation does not declare; the funding cap has to be declared
before evaluation ([G p.27]) and is never read from the panel, defaulted or invented", and
P1-REAL-0017 records one failure with the same code and the symbol `funding_rate_lag` (both
`past_funding_interaction`). The model wrote a variant whose `source` **reads a symbol** but did
**not** declare it in `declared_parameters`. The fixed text's `declared_parameters` paragraph is
one-directional - "`declared_parameters` carries the variant's tunable symbols and nothing else, ...
the symbol is one the variant's `source` uses" - and never states the **converse**: every symbol a
`source` reads outside the declared readable fields and the frozen operator set **must** be
declared with an exact value, and an undeclared one is refused at the walk (the D155 binding guard,
fail-closed, never defaulted or read from the panel). The refusal is correct; the draw is wasted.
The ruling follows D165's precedent (the recording stays literal, the prompt teaches) and is the
ninth prompt-text fix of the same class. The full design is `specs/lpr_design.md` section 16.

### 17.1 What changed, and what did not

The system prompt's text changed; **nothing else did**. One sentence is **inserted** into the
`declared_parameters` paragraph, immediately after the one-directional sentence it completes
("...; the symbol is one the variant's `source` uses.") and before "The block keys (strategy,
score, mask, portfolio, gross_limit, ...) are never declared parameters". No existing sentence is
edited, added to or removed. The request block stays **schema v2** and its content is untouched;
the response sketch, `parse_response` and its refusals, `REASK_REFUSALS`,
`MAX_PROPOSER_ATTEMPTS`, the frozen ceilings, the compiler, the binding guard
(`evaluate.py::_declared_parameters_of`), the critic checks, the pipeline, the runner and the
campaign record are untouched. The [G p.28] paragraphs, the v4 width nudge, the v5 scale sentence,
the v6 either-or rule, the v7 negation sentence, the v8 expressibility sentence and the v9
at-least-one-variant sentence are carried **byte-for-byte**. The grammar, compiler and
canonicaliser are **not edited** (`COMPILER_VERSION` stays `c2-dsl-1`; no file under
`src/aiquant/search/dsl/` changes), so no canonical hash or certified fixture can move for this
delta.

### 17.2 The exact change

The new sentence completes the `declared_parameters` rule; the surrounding text is byte-for-byte:

```diff
 `declared_parameters` carries the variant's tunable symbols and nothing else, each as [symbol,
 value] with an exact numeric value (a JSON number like 0.01, or a decimal string like "0.01");
-the symbol is one the variant's `source` uses. The block keys ...
+the symbol is one the variant's `source` uses. Every symbol a `source` reads that is not a
+declared readable field or a frozen operator must appear in `declared_parameters` with an exact
+numeric value; a variant whose `source` reads an undeclared symbol is refused before or at
+evaluation, never defaulted or read from the panel. The block keys ...
```

(The diff's lines are wrapped for this document only; the constant carries the paragraph as one
logical string, its line pieces cut for the source's 100-column limit. The prompt pins the sentence
by test: `test_p1_declared_symbols.py::test_the_fixed_text_states_the_undeclared_symbol_rule`.)

Three properties are design, not prose:

* **The sentence states the guard's own rule.** `evaluate_trial` binds the proposal's declared
  table to the symbols the unit reads (`_declared_parameters_of`, D155): a symbol the unit reads
  that the declaration omits has no value, so the evaluation refuses with `EvaluationInputError`
  and the recorded detail. The sentence adds no new threshold; it states that invariant. It names
  the request's own vocabulary (`available_inputs.readable_fields`) and the response's own key
  (`declared_parameters`), and no field, family or numeric value that could go stale. Pinned by
  `test_p1_declared_symbols.py::test_the_binding_guard_refuses_an_undeclared_symbol_with_the_recorded_message`
  (the exact P1-REAL-0015 detail, byte-for-byte).
* **The full path is exercised, both ways.** A parsed variant whose `source` reads
  `funding_rate_30d` and whose declaration carries it compiles and evaluates on the C3 fixture
  world; the same variant with an empty declaration still compiles and refuses at the walk with
  `EvaluationInputError`. Pinned by
  `test_p1_declared_symbols.py::test_a_declared_symbol_evaluates_and_the_undeclared_one_refuses`.
* **Every existing sentence is carried byte-for-byte.** The [G p.28] paragraphs (including "not a
  target to fill with duplicates"), the v4 width nudge, the v5 scale sentence, the v6 either-or
  rule, the v7 negation sentence, the v8 expressibility sentence and the v9 at-least-one-variant
  sentence are asserted whole by
  `test_p1_declared_symbols.py::test_the_carried_text_is_byte_for_byte_unchanged`, and the earlier
  modules' own byte pins stay green unchanged.

### 17.3 The policy-version bump (PD53)

PD53: "a prompt change is a new `proposer_policy_version`, never a silent edit." The prompt text
changed, so `LLM_PROPOSER_POLICY_VERSION` is **`llm-p1-proposer-v10`** (from `llm-p1-proposer-v9`),
with the change list in the constant's comment. It reaches every campaign record through the
existing `proposer.policy_version` -> `proposer_policy_version` field - no record field is added or
renamed. `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`** (no wire-shape change), and
`LLM_CRITIC_VERSION` stays **`llm-p1-critic-v2`** (no critic text, check or input changed); the
compiler stays **`c2-dsl-1`** - all pinned by test. Every v9 pin is carried to v10, never weakened
(`test_p1_proposal_width.py`, `test_p1_resilience.py`, `test_p1_card_either_or.py`,
`test_p1_negation_form.py`, `test_p1_expressibility.py`, `test_p1_at_least_one_variant.py`, the new
`test_p1_declared_symbols.py`).

### 17.4 What to expect, and what is flagged

* **The dry run still runs**; the fake provider reads the request block only, so its responses and
  the cost lines are unchanged. The dry run's printed **proposer prompt hash moves by design**
  (the system message is part of the hash) - that is what the policy version is recorded beside.
* **The parser, the compiler and the binding guard are untouched.** An undeclared symbol still
  refuses at the walk with the same `EvaluationInputError` and the same detail; a test asserts it,
  so a future "helpful" guard that defaulted, invented or panel-read the value fails offline.
* **Flagged: the converse sentence is package-authored prompt text.** [G p.27] states "The funding
  cap has to be declared before evaluation"; the converse - every symbol read must be declared -
  is the D155 binding guard's own invariant, present since the binding fix. The sentence merely
  states that invariant to the model. It is recorded in `specs/lpr_design.md` section 16.6 for
  ratification.
* **Flagged: the fix informs; it does not guarantee the model obeys it.** If a v10 campaign still
  reads an undeclared symbol, the recorded `evaluation_failed:EvaluationInputError` is the honest
  outcome - now against an explicit printed rule, which is evidence about the model rather than a
  silent prompt gap. No retry, sleep, default, panel read or guard relaxation is commissioned.
* **Flagged: `docs/status.md`'s "current policy of record" bullet still names v9.** It is the
  controller's journal, not this package's file; the controller updates it on the merge.
* **Flagged: the two records' policy version is v9, not v10.** The failures happened under v9;
  this delta changes no recorded byte. The records are evidence, not inputs to be rewritten.

## 18. The windowed-field form and the closed operator set (design delta, 2026-10-17; prompt policy v11)

**Why, in one paragraph.** P1-REAL-0022's re-run is the first campaign under the widened,
recertified funding vocabulary, and it recorded **three compile refusals of six proposals**:
`'sum' is not a frozen operator ([G p.27])` on `P1-REAL-0022-A0004` (cross_sectional_momentum) and
`P1-REAL-0022-A0005` (reversal_with_cost_limit), and a bare `past_funding_sum` on
`P1-REAL-0022-A0006` (past_funding_interaction) - `WINDOW_UNIT_NOT_EXPLICIT`: "past_funding_sum is
a field carrying a trailing window (R13); write past_funding_sum(days=<n>) so the window is
explicit". The request's `available_inputs` block publishes the readable-field **names** and the
window grid; it does not publish the calling convention of the two windowed fields
(`past_funding_sum`, `volatility`) or the frozen operator set, and the fixed text stated neither.
The model could not know either rule, and half the draw budget was spent on refusals. The ruling
follows D165's precedent (the grammar's refusals stay literal, the prompt teaches) and is the
tenth prompt-text fix of the v6-v11 class. The full design is `specs/lpr_design.md` section 17.

### 18.1 What changed, and what did not

The system prompt's text changed; **nothing else did**. One paragraph is **inserted** after the
`quote_volume` scale sentence and before the `declared_windows_days` paragraph. It states (a) the
calling convention of the two windowed fields - each is read only with an explicit grid day count,
and a bare mention is refused before evaluation - and (b) the frozen operator set, enumerated, with
`past_funding_sum(days=<n>)` named the only summing primitive. No existing sentence is edited,
added to or removed. The request block stays **schema v2** and its content is untouched; the
response sketch, `parse_response` and its refusals, `REASK_REFUSALS`, `MAX_PROPOSER_ATTEMPTS`,
the frozen ceilings, the grammar, the compiler (`COMPILER_VERSION` stays `c2-dsl-1`), the binding
guard, the critic checks, the pipeline, the runner and the campaign record are untouched. The
[G p.28] paragraphs, the v4 width nudge, the v5 scale sentence, the v6 either-or rule, the v7
negation sentence, the v8 expressibility sentence, the v9 at-least-one-variant sentence and the
v10 declared-symbol sentence are carried **byte-for-byte**. No file under
`src/aiquant/search/dsl/` changes, so no canonical hash or certified fixture can move for this
delta.

### 18.2 The exact change

The new paragraph is inserted between the scale sentence and the declarations paragraph:

```diff
+Two published fields carry a trailing window and are written with it explicitly:
+`past_funding_sum(days=<n>)` is the exact sum of `funding_rate` over the n completed days before
+the decision, and `volatility(days=<n>)` is the trailing sample standard deviation of `ret_1d`
+over that window; both are read only with a grid day count, and a bare mention of either is
+refused before evaluation because the window would be implicit. The frozen operator set is
+closed: `lag`, `trailing_mean`, `trailing_sd`, `delta` (also written `momentum`), `rank`,
+`zscore`, `sign`, `clip`, the arithmetic operators + - * /, the comparisons < <= > >= ==, and
+AND, OR, NOT; a call to any other name - `sum`, `mean`, `std`, `min`, `max` included - is not an
+operator and is refused, and `past_funding_sum(days=<n>)` is the only summing primitive.
 `declared_windows_days` is a list of whole day counts drawn from the request's window grid, ...
```

**Version**: `LLM_PROPOSER_POLICY_VERSION` `llm-p1-proposer-v10` -> `llm-p1-proposer-v11` (PD53: a
prompt change is a new version, never a silent edit). The request schema, the critic version and
the compiler version do not move.

### 18.3 The tests

`tests/unit/search/test_p1_windowed_field_form.py` pins the paragraph byte-for-byte and its
placement; re-derives both claims from the machinery (`compile_source` accepts
`rank(past_funding_sum(days=7))` and `volatility(days=7)`; the bare fields refuse with
`WINDOW_UNIT_NOT_EXPLICIT` and the quoted message; `sum(close, days=7)` refuses with
`UNRESTRICTED_CODE_EXECUTION` and the recorded detail); asserts the enumerated operator set is the
grammar's own `FROZEN_OPERATORS`/`OPERATOR_ALIASES`/`WINDOWED_FIELDS`; and checks the carried text
and the version axes. Every current v10 pin moved to v11 (`test_p1_at_least_one_variant.py`,
`test_p1_card_either_or.py`, `test_p1_declared_symbols.py`, `test_p1_expressibility.py`,
`test_p1_negation_form.py`, `test_p1_proposal_width.py`, `test_p1_resilience.py`).

### 18.4 What to expect, and what is flagged

* **The dry run still runs**; the fake provider reads the request block only, so its responses and
  cost lines are unchanged. The dry run's printed proposer prompt hash moves by design.
* **The grammar's refusals are untouched.** A bare windowed field still refuses with
  `WINDOW_UNIT_NOT_EXPLICIT` and `sum(...)` with `UNRESTRICTED_CODE_EXECUTION`; tests assert both,
  so a future grammar that defaulted a window or admitted an aggregate fails offline.
* **Flagged: the paragraph is package-authored prompt text.** The calling convention is the
  grammar's own (R13 and `check_structure`), and the operator tuple is `FROZEN_OPERATORS`; the
  paragraph merely states both to the model. Recorded in `specs/lpr_design.md` section 17.8 for
  ratification.
* **Flagged: the fix informs; it does not guarantee the model obeys it.** If a v11 campaign still
  writes a bare windowed field or an invented operator, the recorded compile refusal is the honest
  outcome - now against an explicit printed rule, which is evidence about the model rather than a
  silent prompt gap. The grammar is not relaxed and the refusal codes do not move.
* **Flagged: 0022's three refusals are v10 evidence and are not rewritten.** The record
  (`71c91612…`) was drawn under `llm-p1-proposer-v10`; this delta changes no recorded byte. The
  record is read read-only; `data/` is gitignored and no test reads it.


## 19. The rolling operators' calling conventions (design delta, 2026-10-18; prompt policy v12)

**Why, in one paragraph.** P1-REAL-0026, the first campaign on gpt-6.1-sol, recorded ten compile
refusals of one shape: `lag needs a non-negative integer shift, got None`. The recorded source
(`P1-REAL-0026-A0005`) was `rank(lag(close, days=2) / lag(close, days=30) - 1)` - the model applied
the v11 paragraph's `days=` convention, correctly read, to `lag`, which takes its shift as `n=`. The
refusal is the grammar's own and stays; the draw is wasted. D165's precedent applies again: the
fixed text states the calling convention, the machinery is untouched.

### 19.1 What changed, and what did not

One sentence is inserted after the v11 operator-set sentence and before the `declared_windows_days`
paragraph: `lag(x, n=<integer>)` shifts by a number of decisions (its argument is `n`, never
`days`); `trailing_mean(x, days=<n>)`, `trailing_sd(x, days=<n>)` and `delta(x, days=<n>)` take a
grid window as `days`; a rolling call without its window or with the wrong argument name is refused
before evaluation. `LLM_PROPOSER_POLICY_VERSION` moves v11 -> v12. The grammar, compiler, binding
guard, response sketch, `REASK_REFUSALS` and the attempt cap are untouched; the [G p.28] text and
the v4-v11 sentences are carried byte-for-byte.

### 19.2 The tests

`tests/unit/search/test_p1_lag_signature.py` pins the sentence byte-for-byte and its placement,
re-derives the claims through `compile_source` (`lag(close, n=2)` compiles; `lag(close, days=2)`
refuses with the recorded detail; `trailing_mean`/`trailing_sd`/`delta` with `days=` compile), and
checks the carried text and version axes. Every policy pin moves v11 -> v12 across the eight policy
test modules.

### 19.3 Flagged

* The sentence is package-authored prompt text stating the grammar's own convention; it is recorded
  for ratification (`specs/lpr_design.md` section 18.5).
* If a v12 campaign still writes `days=` on `lag`, the recorded refusal is the honest outcome; the
  grammar does not relax.
* P1-REAL-0026's record is v11 evidence and is not rewritten.

## 20. The gross-limit literal rule (design delta, 2026-10-18; prompt policy v13)

**Why, in one paragraph.** P1-REAL-0027, the first campaign on policy v12, recorded sixteen compile
refusals of one shape: `gross_limit must be a decimal literal, got 'cap'`. Every source declared
`cap: 49/50` in `declared_parameters` and wrote `gross_limit: cap`. A block key is a structural
declaration; `_check_declaration` refuses a symbol there (C2's deliberate reading;
`specs/c2_design.md` FR-6), correctly, and the draw was wasted sixteen times. The guide's tunable is
the mask's threshold (`quote_volume > floor`), not the gross limit; the prompt's worked example
writes `gross_limit: 0.98`, but no sentence said the value must be a literal. One sentence now says
it (D165's precedent: teach the prompt, keep the grammar).

### 20.1 What changed, and what did not

One sentence after the v12 rolling-signatures sentence: `gross_limit` is a decimal literal written
in the source (`gross_limit: 0.98`), never a declared symbol; a block key is a structural
declaration, a symbol there is refused before evaluation, and a tunable threshold belongs in the
mask or the score (e.g. `mask: eligible AND quote_volume > floor` with `floor` declared).
`LLM_PROPOSER_POLICY_VERSION` v12 -> v13. The grammar, compiler, binding guard, response sketch,
`REASK_REFUSALS` and the attempt cap are untouched; the [G p.28] text and the v4-v12 sentences are
carried byte-for-byte.

### 20.2 The tests

`tests/unit/search/test_p1_gross_limit_literal.py` pins the sentence and its placement, derives
both claims through `compile_source` (a symbol gross_limit refuses with the recorded detail; the
literal compiles with the mask's `floor` as its only parameter), and checks the carried text and
version axes. Every policy pin moves v12 -> v13 across the nine policy test modules.

### 20.3 Flagged

* The sentence states the parse stage's own rule; recorded for ratification
  (`specs/lpr_design.md` section 19.5).
* The guide's "cap as the tunable symbol" refers to the mask threshold, not the gross limit; the
  grammar's block-key rule is unchanged and correct.
* P1-REAL-0027's record is v12 evidence and is not rewritten.

## 21. The expression-depth limit (design delta, 2026-10-18; prompt policy v14)

**Why, in one paragraph.** P1-REAL-0028 recorded fourteen `EXPRESSION_DEPTH_EXCEEDED` refusals:
depth 5 or 6 against the frozen limit of 4, along nested mask paths (`AND -> == -> sign ->
trailing_mean -> ret_1d`) and score paths (`rank -> / -> * -> trailing_mean -> quote_volume`). The
depth is the number of nodes on any root-to-leaf path, leaf included (`compiler._max_depth`); the
frozen spec fixes the limit (`search.expression_depth_max: 4`). The fixed text stated neither the
value nor the counting rule - the model could not know where the boundary was. One sentence now
states both with two boundary examples (depth 3 and depth 4 compile; the depth-5 mask path is the
recorded refusal shape) and the rewrite guidance (split a deep condition or drop a wrapper).

### 21.1 What changed, and what did not

One sentence after the v13 gross-limit sentence. `LLM_PROPOSER_POLICY_VERSION` v13 -> v14. The
request schema stays v2, the critic v3, the compiler `c2-dsl-1`; the limit check and every
declaration-position refusal are untouched. The [G p.28] text and the v4-v13 sentences are carried
byte-for-byte.

### 21.2 The tests

`tests/unit/search/test_p1_expression_depth.py` pins the sentence and its placement, ties the
stated number to `load_limits().expression_depth_max`, derives the depth-3/depth-4 compile and the
depth-5 refusal (exact detail) through `compile_source`, and checks the carried text and version
axes. Every policy pin moves v13 -> v14 across the ten policy modules.

### 21.3 Flagged

* The sentence states the compiler's own counting rule and the frozen spec's value; a test ties
  the number to the spec so it cannot drift.
* A v14 campaign that exceeds the depth records the same correct refusal; the limit check is not
  relaxed.
* P1-REAL-0028's record is v13 evidence and is not rewritten.

## 22. The exact-surd boundary (design delta, 2026-10-18; prompt policy v15)

**Why, in one paragraph.** P1-REAL-0029 recorded three evaluation failures of one shape:
`ValueError: arithmetic on an exact surd is not used by the reference library`, from sources such
as `trailing_mean(ret_1d, days=7) / volatility(days=7)` - the standard risk-scaled momentum shape.
The library returns `ExactRoot` (an exact sign*sqrt(radicand)) whenever a standard deviation or a
z-score is irrational; D193 made those values **orderable** exactly (rank, block comparisons, the
evaluator's cross-section), while **arithmetic on them stays refused** - exactness is not extended
where the result need not be rational. The fixed text stated neither half, so the model kept
writing divisions by volatility. One sentence now states the boundary.

### 22.1 What changed, and what did not

One sentence after the v14 depth sentence: `volatility(days=<n>)`, `trailing_sd(x, days=<n>)` and
`zscore(x)` are exact values that may be irrational; rank them or compare them to a literal (their
ordering is exact), but never use them inside arithmetic - `trailing_mean(...) / volatility(...)`
is refused at evaluation; rank the raw series instead. `LLM_PROPOSER_POLICY_VERSION` v14 -> v15.
The library, grammar, response sketch, `REASK_REFUSALS` and the attempt cap are untouched; the
[G p.28] text and the v4-v14 sentences are carried byte-for-byte.

### 22.2 The tests

`tests/unit/search/test_p1_surd_boundary.py` pins the sentence and its placement, derives both
halves through the machinery (`rank(volatility(days=7))` evaluates on the fixture world after
D193's ordering fix; the division refuses with the recorded message), and checks the carried text
and version axes. Every policy pin moves v14 -> v15 across the eleven policy modules.

### 22.3 Flagged

* The sentence states the library's own boundary (D193's design note); recorded for ratification
  (`specs/lpr_design.md` section 21.5).
* The three P1-REAL-0029 failures remain refused by design - the sentence tells the model not to
  write them, it does not change the library.
* P1-REAL-0029's record is v14 evidence and is not rewritten.

## 23. The operand-type rule (design delta, 2026-10-18; prompt policy v16)

**Why, in one paragraph.** P1-REAL-0032 recorded two compile refusals of one shape:
`TYPE_INCOMPATIBLE_ADDITIVE` - `- requires identical operand types (T2): return vs
dimensionless_score`. The model subtracted a dimensionless score from a raw return. The type
system has always required identical units in arithmetic: a return combines only with a return; a
funding rate (`funding_rate`, `past_funding_sum`) is neither a return nor a score, and `rank`,
`zscore`, `sign` yield dimensionless scores that combine only with other scores. The fixed text
never stated it. One sentence now states the rule and the rank-each-side rewrite.

### 23.1 What changed, and what did not

One sentence after the v15 surd sentence: same-unit arithmetic; the funding-rate/return
separation; `rank(0 - past_funding_sum(days=7)) - rank(ret_1d)` as the allowed combination.
`LLM_PROPOSER_POLICY_VERSION` v15 -> v16. The grammar, compiler, response sketch,
`REASK_REFUSALS` and the attempt cap are untouched; the [G p.28] text and the v4-v15 sentences are
carried byte-for-byte.

### 23.2 The tests

`tests/unit/search/test_p1_operand_types.py` pins the sentence and its placement, derives the
type system's facts (`ret_1d + rank(close)` refuses with the recorded detail; `ret_1d +
lag(ret_1d, n=1)` compiles; `past_funding_sum - ret_1d` refuses as a unit mismatch; the
rank-each-side form compiles), and checks the carried text and version axes. Every policy pin
moves v15 -> v16 across the twelve policy modules.

### 23.3 Flagged

* The sentence states the type system's own rule (`types.check_node` T2/T3); recorded for
  ratification (`specs/lpr_design.md` section 22.5).
* A v16 campaign that mixes units records the same correct refusal; nothing is relaxed.
* P1-REAL-0032's record is v15 evidence and is not rewritten.

## 24. The PD52 neighborhood budget (design delta, 2026-10-18; prompt policy v17)

**Why, in one paragraph.** P1-REAL-0035 refused at the end of a 75-minute campaign with
`CAMPAIGN_COUNT_MISMATCH: the neighborhood declares 9 slots, above PD52's cap 8`. One candidate
declared two interior windows and two parameters: the construction gives 2 (window 7) + 2 (window
30) + 2 + 2 (parameters) + 1 (universe) = 9. The construction and the cap are the protocol's and
correct; the fixed text never stated the budget, so the model could not know it. One sentence now
states the construction and the practical maxima.

### 24.1 What changed, and what did not

One sentence after the v16 operand-type sentence: each declared window contributes up to 2 slots,
each parameter 2, one universe variant is added; at most 3 windows with no parameters, 2 with one,
1 with two; a declaration constructing more than 8 slots is refused before evaluation.
`LLM_PROPOSER_POLICY_VERSION` v16 -> v17. The construction (`screen.neighborhood_slots`) and the
cap (`neighborhood.variants_per_candidate_max`) are untouched; the late count check stays. The
admission-time candidate refusal (so a single oversized candidate no longer discards the campaign)
is a separate code fix.

### 24.2 The tests

`tests/unit/search/test_p1_neighborhood_budget.py` pins the sentence and its placement, ties the
stated 8 to the frozen spec, and derives the construction's counts through
`screen.neighborhood_slots` (two windows + two parameters = 9; one window + two = 7). Every policy
pin moves v16 -> v17 across the thirteen policy modules.

### 24.3 Flagged

* The sentence states the construction's own arithmetic; recorded for ratification
  (`specs/lpr_design.md` section 23.5).
* A v17 campaign that still declares an oversized neighborhood records the same refusal (now at
  admission, once the code fix lands); nothing is relaxed.
* P1-REAL-0035 is an infrastructure event (D204), not a search draw; the id is reusable.
