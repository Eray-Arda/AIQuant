# LPR — live-proposer resilience: the bounded re-ask policy and the `declared_parameters` prompt fix

Status: **design, 2026-10-16** (updated same day with the critic mirror, §2.5, following the
controller's follow-up instruction). Authority: the controller's live-proposer resilience package
brief (2026-10-16) and the first live smoke call's own evidence (below); PD53 (`docs/plan_phase1.md`);
[G p.25] ("Do not overwrite a failed run with a successful retry. A retry links to its predecessor
and declares whether inputs changed"; "Model/version, prompt hash, response, seed, feedback exposed,
retrieval snapshot, elapsed time and cost" are recorded provenance), [G p.27] (the DSL block
example: `portfolio: top_bottom_quintile` is a *source* declaration, the funding cap is the tunable
parameter "declared before evaluation"), [G p.28] (the proposer contract, the card, the pilot
budget) and [G p.32] ("Measure … model cost per campaign"). [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`. This design adds no threshold
and restates no number the frozen spec owns; the one declared number it introduces is the re-ask
cap, specified by the package brief (see §2.3).

Deliverable surface: `src/aiquant/search/proposer/**`, `docs/phase1_llm_proposer.md` (the operator's
delta, section 8), `tests/unit/search/**`. `src/aiquant/phase1/**` is another agent's package and is
not touched; the campaign runner is not touched; `specs/search_spec.yaml` is not touched.

## 1. The two gaps, from the live evidence

The first live smoke call (2026-10-16, DeepSeek, `--dry-run --permit … --allow-live-call`) refused:

```
REFUSED: RESPONSE_MALFORMED: hypotheses[0].variants[0].declared_parameters.portfolio is not an
exact number: Invalid literal for Fraction: 'top_bottom_quintile'
```

Two real gaps, in the order they bite:

1. **The prompt's `declared_parameters` instruction is underspecified.** The wire shape in
   `SYSTEM_PROMPT` (`src/aiquant/search/proposer/prompt.py`) says `[[str, str]]` and nothing more;
   the parser (`variant_from_mapping`) requires each pair's value to parse as an exact
   `Fraction`. The model declared the *block key* `portfolio` with the *category value*
   `top_bottom_quintile` - a structural choice that belongs in the variant's DSL source, exactly as
   [G p.27]'s own example block declares it (`portfolio: top_bottom_quintile` in the source, `cap`
   as the tunable symbol). A model guessing wrong is expected; the prompt must make the semantics
   unmistakable.
2. **No re-ask policy exists.** Nothing in the proposer package, the design doc or `run_campaign`
   (`runner.py:521` calls `proposer.propose(request)` unguarded) reacts to a malformed response, so
   ONE malformed live response kills a campaign. The call-record machinery already supports billed
   refusals (`CallRecord.refusal_code`, tokens and cost recorded as reported), so the design
   anticipated that a call can be refused; the retry policy was simply never specified.

## 2. The re-ask policy

### 2.1 Decision

A live proposer call that completes but whose response the parser refuses with
`RESPONSE_MALFORMED` or one of the four `CARD_*` codes is **re-asked** with the *same prompt* and
the *same seed*, up to the declared cap: one first attempt plus **two re-asks** (3 attempts per
`propose()` request). Every attempt is a billed, completed model call and is recorded as its own
`CallRecord` with its own `refusal_code` and its 1-based `attempt_index`. If every attempt is
refused, the last refusal is re-raised: the proposer **still refuses**, it never fabricates a
proposal set. No other refusal kind is retried (§2.4).

Why this is legitimate under [G p.25]: the guide's rule is *"Do not overwrite a failed run with a
successful retry"*, not "do not retry". Each attempt is appended, nothing is overwritten, the
attempt index links an attempt to its predecessor, and identical `prompt_hash` + identical seed +
identical token-target record that the inputs did not change. The campaign's cost evidence covers
all attempts, so the search's trial-spend history is complete rather than a lower bound.

### 2.2 Mechanics (inside `LlmProposer.propose`, the only changed call path)

```
parse-free prefix (scope, summary, envelope, prompt, prompt_hash)  - unchanged, once per request
attempt_index = 1
loop:
    completion = provider.complete(same CompletionRequest)      # same prompt, same seed
    try: proposals = parse_response(...)
    except ProposerError as refusal:
        record_call(..., refusal_code=refusal.code, attempt_index=attempt_index)
        if refusal.code not in REASK_REFUSALS or attempt_index == MAX_PROPOSER_ATTEMPTS:
            raise                                                # stop: propagate the refusal
        attempt_index += 1
        continue
    record_call(..., refusal_code=None, attempt_index=attempt_index)
    return proposals
```

Consequences, each asserted by a test (§7):

* **the caller and `run_campaign` are unchanged** - the re-ask is invisible to the frozen
  `Proposer` protocol; `run_campaign` still calls `propose` once and either gets proposals or the
  refusal;
* **the scripted proposer and the fake provider are unaffected** - the policy lives in
  `LlmProposer`, not in a provider; `aiquant.campaigns.proposer.ScriptedProposer` has no code path
  into it;
* **a provider transport failure records nothing and is not re-asked** - the provider call happens
  before the try block, exactly as today ([G p.25]: a call that never returned was never answered);
* **records stay inside the open campaign scope** - `call_index` keeps counting in the scope, and
  `start_campaign` clears it as before; attempts of one request are consecutive rows of one
  campaign and never leak into another.

### 2.3 The cap is a declared constant, not a knob

`MAX_PROPOSER_ATTEMPTS: Final = 3` in `llm.py` (one attempt + two re-asks). It is not a
constructor argument, not a CLI flag, not a spec leaf: the live smoke CLI gains no new option, and
every phase-1 caller gets the same policy. The value is specified by the package brief (the
controller's 2026-10-16 instruction); [G] states no retry count, so the number is recorded here as
a **declared policy default of the controller**, not as a [G] threshold. A future change to it is a
new `proposer_policy_version` (PD53).

### 2.4 Which refusals are re-asked, and which are not

`REASK_REFUSALS = {RESPONSE_MALFORMED, CARD_FIELD_MISSING, CARD_FIELD_EMPTY,
CARD_NULL_WITHOUT_REASON, CARD_REASON_WITHOUT_NULL}` - the response-shape and card-contract
refusals, i.e. the model's answer did not honour the declared contract and could honour it on a
fresh draw.

Never re-asked (first refusal propagates immediately, recorded once as today):

| Refusal | Why not |
|---|---|
| `PROVIDER_*` | the call did not return; nothing to re-ask, nothing recorded ([G p.25]) |
| `PROPOSAL_LIMIT_EXCEEDED`, `VARIANT_LIMIT_EXCEEDED` | the response broke a *frozen ceiling*; the brief scopes the policy to `RESPONSE_MALFORMED`/`CARD_*`, and re-asking a deliberate ceiling breach would spend against a refusal the response chose (§8 ruling 1) |
| `PROMPT_*`, `CAMPAIGN_SCOPE_*`, `SPEC_MISMATCH`, `CRITIC_CHECK_UNKNOWN` | pre-call or configuration boundaries: no model call happened (or the refusal is not about the model's output) |
| any other code | not in the declared set; a re-ask requires an explicit policy decision |

For the **critic** the set is §2.5's `CRITIC_REASK_REFUSALS`
(`RESPONSE_MALFORMED`, `CRITIC_CHECK_MISSING`); the same rule applies - only a refusal about the
reviewer's *answer shape* is re-asked, never a verdict and never a boundary.

This scope is a deliberate reading of the brief; §8 records the two codes the brief leaves
adjacent to the boundary (`PROPOSAL_LIMIT_EXCEEDED`/`VARIANT_LIMIT_EXCEEDED`) as flagged, not
silently widened - and the controller's ruling that they stay out (recorded there).

### 2.5 The critic's mirror (2026-10-16 follow-up)

`LlmCritic.review` had the identical exposure - the runner's propose-stage filter calls `review`
unguarded (`runner.py:522`), so one malformed critique killed the campaign - and now carries the
same policy, mechanically identical to §2.2:

* **re-ask iff** `refusal.code in CRITIC_REASK_REFUSALS = {RESPONSE_MALFORMED,
  CRITIC_CHECK_MISSING}` (read off `critic._verdicts`: the parse failures and the omitted-frozen-
  check contract failure) and the attempt is below `MAX_CRITIC_ATTEMPTS = 3`; same prompt, same
  seed, same checks and selection history on every attempt (the prompt is built once per review);
* **a verdict is never re-asked** - a well-formed review stands, accepting or rejecting (PD54: a
  verdict is recorded evidence, not a shape error); `CRITIC_CHECK_UNKNOWN` (the requested check is
  outside the frozen four: a request/configuration boundary, refused by the provider before any
  call row) and every `PROVIDER_*` failure propagate on their first occurrence and record nothing;
* **every attempt is recorded** in the shared `CriticLedger` with its `attempt_index`,
  `refusal_code`, tokens and cost; `CriticLedger.reattempts` (calls with `attempt_index > 1`) is
  published by `to_mapping()` and printed in the dry run's critic row; all attempts malformed ⇒
  the last refusal is re-raised and **no verdict row is recorded**;
* **the cap is the paired constant** `MAX_CRITIC_ATTEMPTS` in `critic.py` (declared in the role's
  own module; the suite pins it equal to `MAX_PROPOSER_ATTEMPTS`, so neither role's policy can
  drift from the other's silently).

**Version decision (recorded as the controller asked).** `LLM_CRITIC_VERSION` stays
`llm-p1-critic-v1`. PD53's version rule is prompt-driven ("a prompt change is a new
`proposer_policy_version`, never a silent edit") and the re-ask changes no prompt text, no check
and no input - it is behavior around an unchanged question; only the proposer's bump was owed,
because its *prompt* changed (its re-ask rode along since the version changed anyway). The
critic's re-ask is nonetheless visible under v1 in its own evidence: every call row carries its
`attempt_index` and refusal code, and each verdict row names the version that produced it.

## 3. Data contracts (the record-shape extension, with its reason)

The existing per-call record already carries `refusal_code`, so a refused attempt was already
recordable; what the policy needs is the *link* from an attempt to its predecessor. Two fields are
added, both with the reason stated here:

| Where | Field | Type | Reason |
|---|---|---|---|
| `CallRecord` | `attempt_index` | `int`, required, `>= 1` (refused otherwise) | [G p.25]'s "a retry links to its predecessor": the 1-based index of this call within its request/review. 1 = a first attempt; a re-ask records 2 or 3 (§2.5). A required field, because a default would let a row silently claim to be a first attempt |
| `ProposerRecording` | `policy_version` | `str` | the proposer policy under which the campaign's calls were billed (PD53); makes the recording self-describing. Defaults to `LLM_PROPOSER_POLICY_VERSION` |
| `ProposerRecording` (derived) | `reattempts` | `int` | the attempt count in the campaign's evidence: how many of the campaign's calls were attempts after a first one (`attempt_index > 1`), i.e. how many extra billed calls this campaign's requests needed. Published by `to_mapping()`; printed by the dry run |
| `CriticLedger` (derived) | `reattempts` | `int` | the same derivation over the reviewer's calls (calls with `attempt_index > 1`): the critic-side re-ask count. Published by `to_mapping()`; printed in the dry run's critic row |
| `ProposalLimits` | `readable_fields` | `tuple[str, ...]`, required, validated (non-empty, unique, each a declared DSL field) | §4.3: the evaluator's decision-panel vocabulary the request publishes; the pipeline refuses anything outside it before evaluation |
| `ProposalLimits` | `window_grid_days` | `tuple[int, ...]`, required, validated (non-empty, strictly ascending positive day counts) | §4.3: the frozen PD43 grid the request publishes; the compiler refuses off-grid windows |

`PromptEnvelope.as_mapping()` publishes the two vocabularies in the new top-level
`available_inputs` section (prompt schema v2); `CallRecord.to_mapping()` gains `attempt_index`;
`ProposerRecording.to_mapping()` gains `policy_version` and `reattempts`; `CriticLedger.to_mapping()`
gains `reattempts`. Everything else is unchanged (`refused_calls`, token/cost totals, the
`prompt_hash` recipe). A campaign that recovered from a re-ask records a `prompt_hash` that is the
digest over the ordered attempt hashes (the existing multi-call recipe), which correctly shows that
two calls carried the same prompt; `reattempts` makes the repetition visible in one number.

### 3.1 The policy-version bump (PD53)

`LLM_PROPOSER_POLICY_VERSION` `llm-p1-proposer-v1` → **`llm-p1-proposer-v2`**. PD53: "a prompt change
is a new `proposer_policy_version`, never a silent edit". The prompt text changed (§4), so the
version changes with its reason recorded in the constant's comment and in
`docs/phase1_llm_proposer.md` section 8. The version reaches every campaign record through the
existing `proposer.policy_version` → `campaign_record(proposer_policy_version=…)` path
(`runner.py:568`) - no record-field change is needed.

`LLM_CRITIC_VERSION` **stays `llm-p1-critic-v1`**: the critic's re-ask changes no prompt, check or
input, and PD53's rule is prompt-driven - the full reasoning is §2.5.

`PROMPT_SCHEMA_VERSION` stays `p1-proposal-request-v1`: it names the *request block* schema
(`PromptEnvelope.as_mapping`), whose wire shape is unchanged. The prompt *text* change is carried by
the policy version, which is what PD53 mandates; changing a schema version that did not change
would be its own silent inaccuracy.

## 4. The prompt change (exact text in §4.2)

### 4.1 What the prompt must now make unmistakable

1. `declared_parameters` entries are `[symbol, value]` where `symbol` is a tunable symbol the
   variant's `source` uses and `value` is an **exact number** (a JSON number like `0.01`, or the
   decimal string `"0.01"`);
2. *block keys* (`strategy`, `score`, `mask`, `portfolio`, `gross_limit`, `decision`, `execution`)
   are never declared parameters, and a descriptive category (a portfolio construction like
   `top_bottom_quintile`, a decision time, an execution rule) is never a parameter value - those
   structural choices are written in `source`, where [G p.27]'s own example block declares them;
3. `declared_windows_days` is a list of whole day counts (`[2, 7]`), never `"2d"` or a word;
4. a minimal **well-formed variant example**, so the shape is shown rather than described.

Wire-shape review of the other instructed fields (the brief's "same improvised-value risk"):

| Field | Reviewed risk | Action |
|---|---|---|
| `declared_windows_days` | a unit-suffixed string (`"2d"`) or a word is refused by the parser; the prose said only "in days" | clarified in the prompt: integer day counts |
| `family` | a made-up family name parses (the parser checks non-empty string, not membership); the prose already says "one family from the declared start list" | restated in the example's own terms; membership is the campaign path's business, unchanged here |
| `declared_parameters` | the live failure: key/category confusion | clarified + example (§4.2) |
| `name`, `source`, card `value`/`null_reason` | all parser-checked as non-empty strings; no improvised-value hazard beyond the stated "text, never a structure" | the example shows all of them as strings |
| window **grid membership** | an integer window off the PD43 grid parses and is refused later by the C2 compiler (`WINDOW_NOT_ON_GRID`); the prompt cites "the frozen window grid" but the envelope never published the grid | **fixed 2026-10-16 (§4.3 / doc §9)**: the grid is now published in the request block (schema v2), together with the readable-field vocabulary - the P1-REAL-0001 evidence showed what the invisibility costs |

The example uses the full [G p.27] seven-line block, because a *bare* expression is refused at
compile time (`MISSING_CROSS_SECTIONAL_UNIVERSE`: verified offline against the real frozen limits)
and a two-line partial block, while accepted, is not the canonical shape the eval pipeline expects.
The example's values are declared ones: the block values are the repo's own frozen
`BLOCK_TEMPLATE` values ([G p.27]'s example) and the cap `0.01` is the declared example value of
`tests/unit/search/proposer_support.py:declared_parameter_proposal`; no number is improvised, and
the prompt text states the values are the model's own declared choices. The example source uses the
repo's day-unit syntax (`days=2d`, `days=7d`).

### 4.2 The exact change

Kept verbatim: the role paragraph, the card paragraph, the first variant paragraph (with its
citation extended from `[G p.29]` to `[G p.27, 29]`), and the closing "Answer with one JSON object
and nothing else" line + skeleton (whose `declared_parameters` leaf now reads
`[[str, number]]`).

Inserted between them (three added lines):

```
`declared_windows_days` is a list of whole day counts, e.g. [2, 7]: never a unit-suffixed string
like "2d" and never a word. `declared_parameters` carries the variant's tunable symbols and
nothing else, each as [symbol, value] with an exact numeric value (a JSON number like 0.01, or a
decimal string like "0.01"); the symbol is one the variant's `source` uses. The block keys
(strategy, score, mask, portfolio, gross_limit, decision, execution) and descriptive categories
(a portfolio name, a decision time, an execution rule) are never declared parameters: those
structural choices are written in `source`, where the protocol declares them ([G p.27]'s example
declares `portfolio: top_bottom_quintile` in the source and the cap as the tunable symbol `cap`).
Example variant:
{"name": "trend_cap", "source": "strategy: trend_v1\nscore: rank(momentum(close, days=2d))\n
mask: eligible AND past_funding_sum(days=7d) < cap\nportfolio: top_bottom_quintile\n
gross_limit: 0.98\ndecision: daily_00_UTC\nexecution: next_hour_with_delay_costs\n",
"declared_windows_days": [2, 7], "declared_parameters": [["cap", 0.01]]}
```

(The single logical lines above are wrapped for this document only; the example JSON inside the
prompt string carries `\n` escapes for the source block, exactly as a JSON response would.)

### 4.3 The input vocabularies (prompt schema v2, 2026-10-16)

**The evidence.** The first real campaign (P1-REAL-0001: 3 proposals, reviewed by the critic,
**zero evaluations**) died at the pipeline's pre-evaluation feasibility screen: every compiled
program reading a field outside `campaigns.pipeline.READABLE_FIELDS` =
`{close, eligible, quote_volume}` is refused with `reliance_on_an_unavailable_input`
([G p.29]). The model could know neither the readable vocabulary nor the window grid.

**The contract.** A new top-level request section (canonical JSON sorts it first):

```json
"available_inputs": {"readable_fields": ["close", "eligible", "quote_volume"],
                     "window_grid_days": [<the spec's dsl_limits.window_grid_days>]}
```

* `readable_fields` ← C3's own decision-panel vocabulary
  (`aiquant.search.eval.features.PANEL_FIELDS`, the columns `build_decision_panel` carries) - the
  search layer's tuple, **never** the campaigns literal (the proposer layer must not import
  `aiquant.campaigns`); tests pin `set(PANEL_FIELDS) == campaigns.pipeline.READABLE_FIELDS`, so the
  published vocabulary is exactly the pipeline's acceptance set, and
  `set(PANEL_FIELDS) < {spec.field_id for spec in dsl.FIELDS}`: the grammar declares eight fields,
  the panel carries three, and the wider set must not be published (it would teach refusals).
* `window_grid_days` ← the spec leaf `dsl_limits.window_grid_days` (PD43), read by
  `ProposalLimits.from_spec` exactly as the C2 compiler reads it; a test pins proposer grid ==
  compiler grid.
* Both are **required fields** on `ProposalLimits` (a limits object that does not declare its
  vocabularies cannot silently render a prompt), validated at construction: non-empty, unique, the
  grid strictly ascending positive day counts, every readable field a declared DSL field
  (`field_spec`), else a typed `SPEC_MISMATCH`.
* The system prompt gains the availability sentence (exact text in doc §9.2) and
  `declared_windows_days` points at the published grid.
* **The example is corrected**: the section-4.2 example's mask read `past_funding_sum`, which is
  outside the panel - the example itself would have been refused at the screen. It now reads
  `mask: eligible AND quote_volume < cap`, and its dependency graph is exactly the panel's three
  fields (measured offline before putting it in the prompt).
* **Versions**: `PROMPT_SCHEMA_VERSION` `p1-proposal-request-v1` → **v2** (the wire shape changed);
  `LLM_PROPOSER_POLICY_VERSION` `llm-p1-proposer-v2` → **v3** (the system prompt text changed,
  PD53). The critic's version is untouched.

## 5. Invariants

* **INV-1 determinism**: the same request, provider and seed produce the same attempt sequence; the
  prompt is byte-identical across attempts (one `build_prompt` per request).
* **INV-2 no overwrite ([G p.25])**: attempts are appended to the campaign scope; nothing is
  replaced or deleted; the successful attempt does not erase the refused ones.
* **INV-3 billed means recorded**: every completed call - refused or parsed - yields exactly one
  `CallRecord`, in call order, in the open scope.
* **INV-4 nothing on a non-returning call**: a provider failure leaves the recording exactly as it
  was and is never re-asked.
* **INV-5 bounded attempts**: a request issues at most `MAX_PROPOSER_ATTEMPTS` calls; the cap is
  reachable only through the declared constant (no CLI/constructor/spec knob).
* **INV-6 refusal is terminal when not re-askable, and after the cap**: all attempts malformed ⇒ the
  last refusal propagates with every attempt recorded; the proposer never fabricates proposals.
* **INV-7 missing is never zero**: token/cost fields keep null-with-reason; `attempt_index` and
  `reattempts` are counted, never extrapolated.
* **INV-8 the frozen protocol is untouched**: `Proposer.propose`'s and `Critic.review`'s
  signatures and the runner's call sites are unchanged; the scripted proposer has no path into the
  new code.
* **INV-9 provenance names the policy**: the recording and the dry run publish
  `llm-p1-proposer-v3` (v2 was the re-ask; v3 is the vocabulary prompt, §4.3), and the campaign
  record carries it through the existing field; `LLM_CRITIC_VERSION` stays `llm-p1-critic-v1` (the
  critic's prompt is unchanged; §2.5), and each verdict row names the version that produced it.
* **INV-10 the critic's judgment is never overwritten**: a well-formed review - accepting or
  rejecting - is recorded once, never re-asked; the policy only ever re-asks a shape refusal.
* **INV-11 the request publishes the declared vocabularies**: every prompt the proposer builds
  carries the evaluator's readable fields and the compiler's window grid (§4.3); a limits object
  cannot be constructed without them, and the published set is pinned to the pipeline's acceptance
  set and the compiler's grid by tests - so "what the model is told it may read" and "what the
  evaluator will read" cannot drift apart silently.

## 6. Failure-mode table

| Situation | Record | Outcome |
|---|---|---|
| attempt parses | 1 row, `refusal_code=None`, `attempt_index=n` | proposals returned / verdict recorded |
| attempt refused, re-askable, attempts remain | 1 row with the code | next attempt, same prompt/seed |
| attempt refused, re-askable, cap reached | 1 row with the code | last refusal re-raised |
| attempt refused, not re-askable | 1 row with the code | refusal re-raised immediately |
| provider raises (`PROVIDER_*`) | none | refusal raised immediately, no re-ask |
| scope missing/mismatch, summary/feedback not redacted | none | refusal before any call |
| every attempt refused | n rows | refusal; `reattempts = n-1`; `refused_calls = n` (proposer) |
| every review attempt refused | n rows, no verdict | refusal; `ledger.reattempts = n-1` |
| a review parses but rejects | 1 row, `refusal_code=None` | the verdict is recorded and stands |

## 7. Acceptance-test mapping (tests/unit/search/test_p1_resilience.py unless noted)

| Brief's acceptance test | Test |
|---|---|
| malformed-then-good recovers, record shows both attempts | `test_a_malformed_first_attempt_is_reasked_and_the_recording_shows_both` (parametrized over a `CARD_*` and a `RESPONSE_MALFORMED` shape) |
| all-malformed refuses with the cap reached, every attempt recorded | `test_all_attempts_malformed_refuses_with_the_cap_reached_and_every_attempt_recorded` |
| the live malformed shapes refuse with the existing typed codes | `test_the_live_malformed_declared_parameters_shapes_refuse_with_response_malformed` (dict form and non-numeric pair, direct `parse_response`), plus the all-malformed proposer test using the live shape |
| cost accounting sums over attempts | `test_the_recorded_cost_sums_every_attempt_not_just_the_last` |
| the policy version appears in the recorded evidence | `test_the_recording_names_the_policy_version` (recording mapping + dry-run row) and `test_the_campaign_record_carries_the_bumped_policy_version` (fixture campaign) |
| the cap is a declared constant, not a knob | `test_the_cap_is_the_declared_constant_and_the_cli_exposes_no_knob` (constant value; `build_parser()` flags contain no attempt/retry knob) |
| non-re-askable refusals are not re-asked | `test_a_ceiling_breach_is_not_reasked` and `test_a_provider_failure_is_not_reasked` |
| the record shape's new invariants | `test_an_attempt_index_below_one_is_refused` (+ the existing call-record invariant test extended with `attempt_index`) |
| **critic mirror: malformed-then-good recovers, ledger shows both** | `test_a_malformed_critique_is_reasked_and_the_ledger_shows_both` (parametrized over `CRITIC_CHECK_MISSING` and `RESPONSE_MALFORMED`) |
| **critic mirror: all-malformed at the cap, no verdict** | `test_all_critique_attempts_malformed_refuses_at_the_cap_with_every_attempt_recorded` |
| **critic mirror: cost sums over attempts** | `test_the_ledger_cost_sums_every_critique_attempt` |
| **critic mirror: behavioral refusals/verdicts never re-asked** | `test_a_rejecting_verdict_is_never_reasked`, `test_an_unknown_requested_check_is_not_reasked_and_records_nothing` |
| **critic mirror: version decision + paired caps** | `test_the_critic_policy_identity_stays_v1_and_the_two_caps_agree` |
| **vocabularies: the request carries them at schema v2** | `test_p1_request_vocabularies.py`: `test_the_request_block_carries_both_vocabularies_at_schema_v2`, `test_the_prompt_renders_the_published_vocabularies` |
| **vocabularies: the authorities are pinned together** | `test_p1_request_vocabularies.py`: `test_the_published_fields_are_the_panels_and_the_pipelines_own_vocabulary`, `test_the_published_grid_is_the_compilers_grid`, `test_the_published_fields_are_declared_dsl_fields_and_a_strict_subset_of_the_grammar` |
| **vocabularies: the example passes parser + compiler + the pipeline's availability check** | `test_p1_request_vocabularies.py`: `test_the_example_passes_the_parser_the_compiler_and_the_availability_check` (real `feasibility_screen` with the pipeline's own `READABLE_FIELDS`, plus the negative control `test_a_non_panel_field_is_refused_by_the_pipelines_availability_check`) |
| **vocabularies: a limits object cannot omit them** | `test_p1_request_vocabularies.py`: `test_limits_refuse_an_empty_or_undeclared_vocabulary` |
| existing suites stay green (never weakened) | `test_p1_card_and_recording.py` (one construction extended with the required field; the critic-refusal fixture re-scripted for the cap), `test_p1_conformance.py` (same adaptation), `test_p1_dry_run_cli.py`, `test_p1_prompt_isolation.py` (its inline `ProposalLimits` constructions now declare the vocabularies), `test_p1_providers.py`, `test_p1_critic_nonoverride.py` |

## 8. Escalations: what was ruled, and what remains

**Ruled by the controller (2026-10-16) and now part of the policy:**

1. **`PROPOSAL_LIMIT_EXCEEDED`/`VARIANT_LIMIT_EXCEEDED` are deliberately not re-asked** (§2.4):
   accepted - a ceiling breach is a behavioral signal, re-asking an over-eager model wastes calls,
   and the refusal is recorded.
2. **The frozen window grid stays out of the request block for P2**: accepted *when ruled*, then
   **reversed by the P1-REAL-0001 evidence** (2026-10-16, the same day): the first real campaign
   ran zero evaluations because the request published neither the readable fields nor the grid. The
   grid (and the readable-field vocabulary) are now published - §4.3, doc §9.
3. **The critic's refusals are re-asked** (§2.5): the follow-up was taken in this package.

**Open / flagged:**

4. **The P2 per-review critic cost bound understates a malformed-review worst case.**
   `aiquant.phase1.campaign._LoggedCritic` prints a per-review bound with `critic_calls=1`; under
   the critic's re-ask a malformed review can consume up to `MAX_CRITIC_ATTEMPTS` calls. The P2
   package is outside this package's touch set - the interaction is recorded in
   `docs/phase1_llm_proposer.md` section 8.5 and reported to the controller.
5. **The `past_funding_interaction` start-list tension** (§4.3 text and doc §9.4): the frozen start
   list names a family whose scripted variants read a field the pipeline's panel does not carry, and
   the scripted critic's `AVAILABLE_TOKENS` accepts it. Not this package's to change; reported with
   the three code references.
6. **No decision-log entry.** `docs/decision_log.md` is outside this package's declared touch set;
   the delta in `docs/phase1_llm_proposer.md` carries the decision text for the controller to
   record or ratify.

## 9. The proposal-width nudge (prompt policy v4, 2026-10-16)

Status: **design, 2026-10-16** (the second same-day delta of this document). Authority: the
controller's package brief for the proposal-width nudge (2026-10-16), the seven real Phase-1
campaigns' own records (`data/reports/phase1/P1-REAL-0001..0007`, read-only) and the controller's
journal of them (`docs/status.md` section 7, the P2 attempt entries). [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`; [G p.28] is the page that
owns the numbers this delta is anchored on. This delta adds **no threshold and no number of its
own**: every ceiling it names is a frozen spec leaf or a [G p.28] sentence.

**Scope.** The system prompt's *text* only: `SYSTEM_PROMPT`
(`src/aiquant/search/proposer/prompt.py`) and the version constant with its reason
(`LLM_PROPOSER_POLICY_VERSION`, `src/aiquant/search/proposer/llm.py`). **The request's wire shape
stays schema v2**, the [G p.28] card contract is untouched, `parse_response` is untouched, the
frozen ceilings, the start list, the critic checks and the pipeline are untouched, and no record
field is added, renamed or re-typed. `specs/search_spec.yaml` is not touched.
`src/aiquant/search/dsl/**` and `src/aiquant/search/eval/**` are another agent's package (the
declared-parameter binding) and are not touched.

### 9.1 The evidence: the search is starved by the draw size, not by the budget

The frozen ceilings are `search.hypotheses_max = 20`, `proposer.variants_per_hypothesis_max = 5`
and `search.unique_evaluations_max = 1000` ([G p.28]: "Use 20 hypothesis proposals, at most five
declared variants each, plus a fixed neighborhood study, with a hard total ceiling of 1,000 unique
evaluations"). Measured from the records (every campaign that left one ran the live proposer under
`proposer_policy_version = llm-p1-proposer-v3` at request schema v2; the live model is the record
provider's `gpt-4.1-mini-2025-04-14` per `docs/decision_log.md` D150 and the package brief - a
record carries the policy version, not a model id):

| campaign | model's draw (critic-reviewed proposals) | distinct families | entered the pipeline | unique evaluations used | ceiling reached |
|---|---|---|---|---|---|
| P1-REAL-0003 | 3 | 1 (`trend`) | 2 | 2 | no |
| P1-REAL-0004 | 3 | 1 (`trend`) | 2 | 2 | no |
| P1-REAL-0005 | 3 | 1 (`trend`) | 3 | 3 | no |
| P1-REAL-0006 | 3 | 1 (`trend`) | 1 | 1 | no |
| P1-REAL-0007 (`rounds=3`) | 9 (3 per round) | 1 (`trend`) | 2 | 2 | no |

* **`budget.hypothesis_proposals`** in a record counts the proposals that entered the pipeline
  (`StageCounts.proposals`, `src/aiquant/campaigns/runner.py`), and `hypothesis_families.count`
  counts the distinct families among them (`campaigns/pipeline.py`): one, `trend`, in every
  campaign. The critic's own board holds the fuller draw (`critic.board`, 3 rows in 0003-0006, 9 in
  0007; the controller's journal states "round 1: 3 proposed" and "the model's draws converge on
  the trend family").
* **P1-REAL-0007 stops on the family rule, not on the budget**: `rounds.per_round[*].proposed` =
  3 / 3 / 3, `stop_reason = stopped_family_all_variants_failed`, `stopped_families` 0 / 2 / 3, with
  2 unique evaluations of 1,000 and 2 proposals entering of 20. The re-proposed families were
  already stopped, so the draws could not open new ground.
* **P1-REAL-0001** (the zero-evaluation campaign, doc §9) and **0002** (an infrastructure crash,
  journal section 7) left no `record.json`; the tally above is the five records that exist.

**The reading.** The model treats "Propose at most the declared number of hypotheses" as a licence
to draw one to three, all inside the single family it reasons about first; the search never gets
near 20 hypotheses, 5 variants per hypothesis or 1,000 evaluations, and the multi-round driver
ends the campaign by its family stop. The starvation is on the model's side of a contract the
budget already permits - which is what this delta addresses, with words rather than a wire change.

### 9.2 The nudge (exact text, doc §10)

The sentence "Propose at most the declared number of hypotheses." is replaced by a paragraph that
(a) anchors the draw on the request's own **declared limits** - the keys `max_hypotheses` and
`max_variants_per_hypothesis`, never a literal - (b) says the budget is there to be used, preferring
several distinct independently reasoned hypotheses to one and encouraging diversity across the
declared start-list families *wherever the published `available_inputs` vocabulary can express
them*, and (c) keeps the [G p.28] quality bar verbatim: the ceilings are "not a target to fill with
duplicates". The full new text is in `docs/phase1_llm_proposer.md` §10.2 and the code constant.

Three properties are part of the design, not the prose:

* **Anchored, not hardcoded.** The fixed system text names the limits *keys*; the numbers and the
  start list reach the model only through the canonical request block, which
  `PromptEnvelope.as_mapping` already publishes. A prompt that baked `20` in would go stale the day
  the spec moves, and would contradict the block it is sent beside.
* **Truthful about the panel.** The funding family is **not expressible** under the published
  vocabulary (the panel carries `close`, `eligible`, `quote_volume`; doc §9.4 and §8 item 5 are the
  standing flag). The nudge therefore does not demand a family spread as such - it asks for it
  "wherever the published `available_inputs` vocabulary can express them", which is the only claim
  the pipeline can honour. The start-list tension remains the controller's ruling to make; this
  delta must not manufacture an unexpressible proposal.
* **No filler.** The nudge carries [G p.28]'s own qualifier and keeps the card/parse contract as the
  bar; the ceilings are a ceiling. A model that draws one very good hypothesis remains compliant.

### 9.3 Versions (the two axes, PD53)

* `LLM_PROPOSER_POLICY_VERSION` **v3 → `llm-p1-proposer-v4`**: the system prompt *text* changed
  (PD53: "a prompt change is a new `proposer_policy_version`, never a silent edit"). The reason is
  recorded in the constant's own comment and in doc §10.3.
* `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`**: the request block's wire shape did not
  change, so naming a new schema would be its own silent inaccuracy. The two versions move
  independently: the schema names the block's shape, the policy names the prompt that interprets
  it.
* `LLM_CRITIC_VERSION` **stays `llm-p1-critic-v1`**: no critic text, check or input changed.

### 9.4 Invariants

* **INV-12 anchored text**: `SYSTEM_PROMPT` names `max_hypotheses`, `max_variants_per_hypothesis`
  and the declared start list as *keys/references*, and carries neither the ceiling's value nor any
  start-list family name; the values reach the model only through the request block. Rendering the
  same envelope with different declared ceilings yields a byte-identical system message and
  different `limits` values in the user message.
* **INV-13 the contract is unchanged**: the card fields, the parse refusals, the ceilings and the
  schema are exactly what they were under v3; an over-draw is still refused
  (`PROPOSAL_LIMIT_EXCEEDED`), never truncated, and is still not re-asked.
* **INV-1..INV-11** (sections 2-4) hold unchanged: determinism, no overwrite, billed-means-recorded,
  bounded attempts, the vocabularies, the critic's record discipline.

### 9.5 Failure modes

| Situation | Record | Outcome |
|---|---|---|
| the model uses the budget (several distinct hypotheses) | `proposed` counts rise; each is reviewed and screened as before | the pipeline's existing rules decide, unchanged |
| the model over-draws (> `max_hypotheses`) | one call row with `PROPOSAL_LIMIT_EXCEEDED` | refusal raised on the first occurrence; no truncation, no re-ask (unchanged) |
| the model declares a family the panel cannot express (e.g. `past_funding_interaction`) with a source reading a non-panel field | one row, then the pipeline's screen records `reliance_on_an_unavailable_input` | refused at the pre-evaluation screen as before; the nudge's "wherever the published `available_inputs` vocabulary can express them" is the prompt-side guard (§9.2) |
| the model pads with near-copies | the critic's `already_represented` and the pipeline's dedup record them; the prompt states [G p.28]'s "not a target to fill with duplicates" | unchanged rules; the failure is visible in the counts |

### 9.6 Acceptance-test mapping

| Brief's acceptance test | Test |
|---|---|
| the prompt-text assertions updated to v4 | `tests/unit/search/test_p1_resilience.py::test_the_recording_names_the_reask_policy_version`, `::test_the_campaign_record_carries_the_bumped_policy_version`, `::test_the_dry_run_session_evidence_names_the_policy_and_the_attempts` (the three v3 pins moved to v4) |
| the version axes: the text moved, the schema did not | `tests/unit/search/test_p1_proposal_width.py::test_the_policy_version_moved_to_v4_and_the_request_schema_did_not` (policy v4, schema v2, critic v1) |
| the conformance leg: the prompt example through parse → compile (→ evaluation when the binding lands) | `tests/unit/search/test_p1_request_vocabularies.py::test_the_example_passes_the_parser_the_compiler_and_the_availability_check` - **compile-only in this base**: the declared-parameter binding (`dsl`/`eval`) has not landed here, so the evaluation leg is the other package's to add; this delta changes no example, no card and no ceiling |
| the nudge is stated and never asks for filler | `test_the_prompt_uses_the_budget_and_keeps_the_quality_bar` (the declared keys, the "preferred" clause, [G p.28]'s "not a target to fill with duplicates", the availability-qualified diversity clause) |
| the nudge is anchored to the declared numbers, not a hardcoded 20 | `test_the_declared_ceiling_is_rendered_into_the_request_not_the_fixed_text` (parametrized over 1/6/20) and `test_one_fixed_text_and_three_different_declared_ceilings` (three declared ceilings ⇒ three different `limits` values in the user block, one byte-identical system message; the spec's `20` absent from the fixed text) |
| the declared ceiling and the start list reach the model through the request | `test_the_declared_ceiling_and_the_start_list_reach_the_model_in_the_request` (the canonical `limits` fragment with the declared value; the frozen list's canonical fragment; no family name in the fixed text) |
| the deterministic dry run still works (the fake provider ignores prompts) | `tests/unit/search/test_p1_dry_run_cli.py`, `tests/unit/search/test_p1_card_and_recording.py`, `tests/unit/phase1/*` - all unchanged and green: `FakeProvider` reads the request block only (`providers.py::_proposals`) |

### 9.7 Escalations

7. **The `past_funding_interaction` tension becomes load-bearing under this nudge** (doc §9.4, §8
   item 5): a model encouraged to diversify families may try to declare the funding family, and the
   published vocabulary cannot express it. The prompt's qualifier is the guard this package can
   honestly ship; whether the frozen start list should keep a family the panel cannot express is the
   controller's ruling.
8. **The draw size is not a recorded field.** A campaign record carries the proposal counts, not the
   number of hypotheses the model drew per round (a hypothesis is variant-level represented by its
   proposals), so this delta's evidence is reconstructed from `critic.board` and
   `rounds.per_round[*].proposed`. If the controller wants the draw size per round as first-class
   evidence, that is a record-shape change for the P2 package, not this one.
9. **No decision-log entry** (`docs/decision_log.md` is outside this package's touch set): the delta
   text in `docs/phase1_llm_proposer.md` §10 is for the controller to record or ratify.

## 10. The scale-aware worked example (prompt policy v5, 2026-10-16)

Status: **design, 2026-10-16** (the third same-day delta of this document: §2-§7 are the re-ask and
the vocabulary package, §9 the width nudge). Authority: the controller's ruling D155 item (4) - the
E4 defect, commissioned as "a **policy-v5** prompt package (a scale-plausible declared value + one
sentence stating `quote_volume` is a per-day USD-notional measure so mask thresholds are chosen on
that scale; no schema change)" - and the panels measured below. [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`. This delta adds **no threshold
of the protocol's own**: the one number it introduces is the worked example's declared value, an
illustration at the panel's measured scale, recorded as a package-declared example default (§10.7).

**Scope.** The system prompt's *text* only: `SYSTEM_PROMPT`
(`src/aiquant/search/proposer/prompt.py`) and the version constant with its reason
(`LLM_PROPOSER_POLICY_VERSION`, `src/aiquant/search/proposer/llm.py`), plus the tests this delta
adapts and adds. **The request's wire shape stays schema v2**, the [G p.28] card contract is
untouched, `parse_response` and its refusals are untouched, the frozen ceilings, the start list, the
critic checks, the pipeline, the runner, `specs/search_spec.yaml` and every record field are
untouched, and the deterministic machinery reads no prompt text (the fake provider reads the request
block only). `src/aiquant/search/dsl/**` and `src/aiquant/search/eval/**` are the binding package's
(landed; this delta consumes it) and are not touched; `src/aiquant/phase1/**` is another agent's and
is not touched.

### 10.1 The evidence: the example teaches a cross-section that cannot trade

The v4 example (and its v3/v2 ancestor) is:

```
mask: eligible AND quote_volume < cap
"declared_parameters": [["cap", 0.01]]
```

`quote_volume` is a per-day USD-notional measure - the Binance daily quote volume the C3 panel
carries (`tests/fixtures/hand/c3/bars_daily.csv`'s column of the same name). Both real-scale panels
put its values many orders of magnitude above 0.01:

| panel | eligible `quote_volume` (measured 2026-10-16) | `< 0.01` admits | `> 10^6` admits |
|---|---|---|---|
| C3 hand fixture (`tests/fixtures/hand/c3`; 5 eligible instruments x 5 decision days) | 12,000,000 (CCC/DDD), 19,200,000 (AAA), 24,000,000 (BBB), 28,800,000 (EEE); the ineligible FFF carries no volume at all | **0 cells on every day** (walk: `per_leg = floor(0/5) = 0`; every rebalance unavailable) | 5 cells on every decision day |
| the real W-RD discovery panel (`data/reports/phase1/cache/3e4677fc…panel.json`, read-only; 1,461 days x 209 instruments, 60,401 eligible cells) | min 0 (18 cells), p1 1.06e7, median 1.30e8, p90 8.61e8 | **at most 1 cell on any day** (18 zero-volume cells in total: LENDUSDT 2020-10, ICPUSDT 2022-06, COCOSUSDT 2023-05/06); `per_leg = 0` on every one of the 1,461 days | 60,383 cells; at least 5 on every campaign decision day from 2020-04-08 |

The fixture row is measured through the real machinery (`compile_source` + `score_rows` over
`build_decision_panel`; the C2 compiler and the C3 evaluator); the real-panel row is read from the
campaign path's panel-cache artefact under `data/reports/phase1/cache/` (read-only; no campaign, no
evaluation). D155 records the panel's central figure as
≈4.7e7; the order-of-magnitude **band the prompt states (10^6-10^9) is the measured p1-p90 range**
of the eligible cells.

**The live copy.** P1-REAL-0007's third attempt declared the example's shape and its symbol failed to
bind (`evaluation_failed:ValueError: panel cannot provide the parameter 'cap'` - `docs/status.md`
section 7; the critic board names A0003's variant `trend_shorter_term_cap`, and the journal records
"the model declared the prompt example's tunable `cap`"). The binding package then fixed the
*mechanism* (a declared value now binds; `specs/c3_design.md` §16), which is exactly why the
example's **values** are load-bearing now: a copied example must be executable *and* select a set
that can trade. With the whole real chain standing at one unique evaluation (§9.1's picture), a
wasted draw is the expensive kind of defect. *Honest limit of this evidence:* a campaign record does
not carry proposal sources, so A0003's literal source text is not re-readable from an artifact; the
journal's refused-value error and the variant's own name are the evidence, and the prompt's example
is the only `cap`-declaring template the model saw.

### 10.2 The fix

1. **The mask becomes a liquidity floor**: `mask: eligible AND quote_volume > floor` with
   `"declared_parameters": [["floor", 1000000]]`, and the variant name follows its mask
   (`trend_cap` -> `trend_floor`). Every other element of the example is byte-for-byte what it was:
   the seven block keys and their declared values, the strategy name, the score line and its
   `days=2d` window (a frozen-grid day), `declared_windows_days: [2]`, the JSON shape. This is a
   value/name/structure fix of the mask, not a rewrite.
2. **The scale is stated** (one sentence, in the availability paragraph; exact text in doc §11.2):

   > `quote_volume` is a per-day USD-notional measure (order 10^6 to 10^9 on this panel): a mask
   > threshold over it is chosen on that scale, and a threshold like 0.01 is off-scale - it admits
   > nothing that trades.

**Why a floor rather than a re-scaled cap.** The instruction was to prefer a floor unless an
existing test pins the cap by name; checked, and nothing does: the prompt example's symbol is pinned
only by the tests this delta updates (`test_p1_request_vocabularies.py`, `test_p1_resilience.py`),
and the `cap`-by-name pins elsewhere (`test_p1_conformance.py`, `test_c3_declared_parameters.py`,
`tests/unit/campaigns/test_critic.py`) belong to **other fixtures** - the critic-conformance
proposal `proposer_support.declared_parameter_proposal` and `test_critic.py`'s own `[G p.27]` block,
both `past_funding_sum(days=7d) < cap` sources - which this delta does not touch. A floor is the direction the panel's data supports: the repo's own
liquidity screen is a floor (`eligibility.median_daily_quote_volume_min`, PB2; [G p.14]'s "above $10
million"), a copied floor variant trades, and a re-scaled *cap* would teach the inverse screen
(exclude the most liquid names) while still inviting an off-scale unit error. The one value the
floor names is recorded in §10.7.

### 10.3 Versions (the two axes, PD53)

* `LLM_PROPOSER_POLICY_VERSION` **v4 -> `llm-p1-proposer-v5`**: the system prompt *text* changed
  (PD53: "a prompt change is a new `proposer_policy_version`, never a silent edit"). The reason is
  recorded in the constant's own comment and in doc §11.
* `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`**: the request block's wire shape did not
  change (no new field, no renamed key, no re-typed value), so naming a new schema would be its own
  silent inaccuracy.
* `LLM_CRITIC_VERSION` **stays `llm-p1-critic-v1`**: no critic text, check or input changed.

### 10.4 Invariants

* **INV-14 the example is executable, bound and non-degenerate**: the worked example, extracted
  verbatim from `SYSTEM_PROMPT`, passes `variant_from_mapping` -> `compile_source` -> **`evaluate`**
  with its declared value (the binding package's full path), and on the C3 fixture panel its mask
  admits a non-empty cross-section on every decision day (measured: the five eligible instruments,
  every day) with every leg available. The v4 shape (`quote_volume < 1/100`) admits none on the same
  panel, and both directions are asserted in one place, so a future example edit cannot pass this
  delta's tests by being degenerate.
* **INV-15 the scale sentence carries no protocol value**: it states a unit and an order of
  magnitude about a *readable field*; it names no request-block ceiling, no start-list family and no
  [G p.28] limit value (INV-12 holds unchanged), and it reports nothing from the validation or
  holdout regions - the panel it describes is the discovery panel (PD55).
* **INV-1..INV-13** hold unchanged: determinism, no overwrite, billed-means-recorded, bounded
  attempts, the published vocabularies, the critic's record discipline, and **the v4 width-nudge
  paragraph byte-for-byte unchanged**.

### 10.5 Failure modes

| Situation | Record | Outcome |
|---|---|---|
| the model copies the example faithfully | the declared `floor` binds (the merged machinery); the mask admits the eligible cross-section | a tradeable candidate enters the pipeline (before: an empty cross-section, every rebalance `leg_rule_yields_zero_names_per_leg`) |
| the model uses a threshold at 0.01 anyway | the sentence names the mistake; the evaluation path records whatever the screens make of an effectively empty cross-section | unchanged machinery; this sentence is the prompt-side guard |
| the model uses a small-but-scaled floor (e.g. 1) | the mask degenerates to `eligible` | non-degenerate and tradeable; a proposal, not a defect |
| the example's declared symbol stops binding (a machinery regression) | the full-path test fails at parse/compile/evaluate | caught offline by this delta's test, never by a live call |

### 10.6 Acceptance-test mapping

| Brief's acceptance test | Test |
|---|---|
| the example block, verbatim from the prompt, through parse -> compile -> evaluate with its declared value | `tests/unit/search/test_p1_request_vocabularies.py::test_the_example_passes_the_parser_the_compiler_and_the_evaluation` (extended: the declared `floor = 1e6` binds; the mask is derived cell-by-cell from the panel's own columns; the walk's legs are available and carry names; the undeclared twin still refuses, typed) |
| the example's threshold is not degenerate at fixture scale | `tests/unit/search/test_p1_request_vocabularies.py::test_the_examples_floor_selects_a_non_empty_cross_section_at_fixture_scale` (non-empty on every fixture decision day; the v4 direction `< 1/100` admits none - both measured from the panel, never from prose) |
| the scale sentence is stated | `tests/unit/search/test_p1_request_vocabularies.py::test_the_prompt_states_the_measure_and_the_scale_of_quote_volume` (the measure, the 10^6-10^9 band, the "0.01 is off-scale" clause) |
| the v4 pins move to v5 without weakening | `tests/unit/search/test_p1_proposal_width.py::test_the_policy_version_moved_to_v6_and_the_request_schema_did_not`; `tests/unit/search/test_p1_resilience.py::test_the_recording_names_the_reask_policy_version`, `::test_the_campaign_record_carries_the_bumped_policy_version`, `::test_the_dry_run_session_evidence_names_the_policy_and_the_attempts`; the nudge-text assertions unchanged **and the v4 nudge paragraph now pinned byte-for-byte** (`test_p1_proposal_width.py::test_the_v4_width_nudge_is_carried_byte_for_byte_into_v6`) |
| the example's own content pins are updated, never dropped | `tests/unit/search/test_p1_resilience.py::test_the_prompt_states_the_declared_parameter_semantics_and_a_well_formed_example` (`(("floor", Fraction(1_000_000)),)`); the availability test's negative control (updated replace string) |
| the deterministic machinery is untouched | `tests/unit/search/test_p1_dry_run_cli.py`, `test_p1_card_and_recording.py`, `test_p1_prompt_isolation.py`, `tests/unit/phase1/*` - unchanged and green (the fake reads the request block only); the dry run's printed prompt hash moves by design and is reported |

### 10.7 Escalations

10. **The example's declared value (10^6) is a package-declared illustration value.** No [G] page
    states a mask floor for `quote_volume` ([G p.27]'s own example declares a funding `cap`), so the
    value cannot be cited to a page. It is chosen as the round power of ten at the bottom of the
    band the same sentence states, and recorded here for the controller to ratify (the pattern the
    re-ask cap's declared default used). Its two anchors are measured: it admits the full eligible
    cross-section at fixture scale and 60,383 of 60,401 eligible real-panel cells. If the controller
    prefers the PB2 leaf's $10^7 ([G p.14]), it is a one-line change plus its pins.
11. **A data-channel observation** (not this package's to change): the real panel carries 18
    eligible cells whose own daily `quote_volume` is exactly 0 (LENDUSDT 2020-10-22..24, ICPUSDT
    2022-06-12..14, COCOSUSDT 2023-05-27..06-07). They are the eligibility *window's* reading (a
    trailing median that still passed after the instrument's tape thinned), and the panel records 0,
    never a missing code. Nothing in this delta depends on them; recorded because the v4 example's
    mask turned on exactly such cells.
12. **No decision-log entry** (`docs/decision_log.md` is outside this package's touch set): the
    delta text in `docs/phase1_llm_proposer.md` §11 is for the controller to record or ratify.

## 11. The critic's check polarity and declared vocabulary (critic v2, 2026-10-16)

Status: **design, 2026-10-16** (the fourth same-day delta of this document: §2-§7 are the re-ask
and the vocabulary package, §9 the width nudge, §10 the scale-aware example). Authority: the
controller's report of the live proposer -> critic smoke of 2026-10-16 (policy v5,
`gpt-4.1-mini`; 8 proposals across all four families, the live critic rejecting 7 of 8 on
`already_represented` with reasons saying the family is **not yet represented**, and accepting a
proposal scoring `past_funding_sum`), [G p.28] ("The critic checks whether the mechanism is
coherent, already represented or dependent on unavailable information"; a proposal "writes a
falsifiable hypothesis") and PD53-PD54 of `docs/plan_phase1.md`. [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`. This delta adds **no
threshold of the protocol's own**: it states one boolean convention, states the four [G p.28]
checks as their pass conditions, and publishes to the reviewer the vocabulary the pipeline already
reads (§9).

**Scope.** `src/aiquant/search/proposer/critic.py` (the fixed text, the request builder, two
optional declared-vocabulary fields with their validation, `LLM_CRITIC_VERSION`, the new
`CRITIQUE_SCHEMA_VERSION`), the package re-export, **two construction sites**
(`src/aiquant/phase1/campaign.py` - the campaign path, another agent's live file, flagged in
§11.7 - and `src/aiquant/search/proposer/cli.py` - the dry run / section-5 smoke path), plus the
tests this delta adapts and adds. **The proposer is untouched** (`SYSTEM_PROMPT`,
`PROMPT_SCHEMA_VERSION`, `LLM_PROPOSER_POLICY_VERSION`, `parse_response`, the card contract); the
response schema `{"checks": {"<name>": {"passed": bool, "reason": str}}}` is untouched; `_verdicts`
and its refusals, the re-ask policy and its caps, the pipeline, the runner, the record and
`specs/search_spec.yaml` are untouched. `data/**` is not read (no campaign, no live call).

### 11.1 The evidence: the recorded polarity is the scripted critic's inverse

The smoke's shape (the controller's report; the campaign artefacts under `data/reports/phase1/`
are read-only and not read here):

| what the model wrote | what was recorded |
|---|---|
| "The declared selection history shows no accepted variants or represented families, so the 'trend' family is **not yet represented** ..." | `already_represented: {"passed": false}`, the proposal refused (`CRITIC_REJECTED`) |
| (the one accepted row) a reason reading the family as represented-in-history | `passed: true` |

The fixed text that produced it read:

```
You review ONE proposal and answer the four frozen checks, in order:
  mechanism_coherence - is the stated mechanism coherent, and is a prediction stated for a declared family?
  already_represented - is the family already represented in the declared selection history?
  dependent_on_unavailable_inputs - does the proposal name any field or operator outside the declared available set?
  falsifiability - does the card state what would refute the hypothesis?
```

Every one of those is a **question**, and the response schema never defines the boolean side of a
yes/no question. The frozen reference does define it: `ScriptedCritic.already_represented` (PD40;
the certified 0C path's critic, and the runner's default) returns True exactly when the family is
**absent** from the history. A reviewer answering the question literally therefore records the
opposite of the reference semantics - a refusal of exactly the families the protocol wants first.

**The mirror-image row.** `dependent_on_unavailable_inputs` passed a proposal scoring
`past_funding_sum` - a field outside the pipeline's readable vocabulary
(`campaigns.pipeline.READABLE_FIELDS` = `{close, eligible, quote_volume}`; §9) - because the review
request published **no vocabulary at all**: the check asked for a judgment against a "declared
available set" that was never declared to the reviewer. Both halves share one cause: the reviewer's
inputs asked for judgments the request did not define. (The check itself is right, and it stayed
right: the v4 ruling that a funding-family draw is refused pre-evaluation by the *pipeline* is
untouched.)

**Honest limit of the evidence.** A campaign record carries verdicts, not prompts and not the
reviewer's request; the smoke's raw rows are the controller's report, and this package re-reads no
artefact. The defect is nonetheless reproducible **offline, from the fixed text alone**: a stub
provider answering the v1 question literally records `accepted=False` where the scripted critic
accepts the identical proposal (pinned by test, §11.6), and the v1 request block's missing
`available_inputs` key is readable from `build_prompt` directly. That offline reproduction is the
evidence this delta ships; the live confirmation is the controller's re-smoke.

### 11.2 The fix

Three changes, all prompt- or input-side, no machinery:

1. **One convention, four PASS conditions** (exact text: doc §12.2; pinned here §11.6):
   `passed` is true exactly when the check's PASS condition holds, and
   * `mechanism_coherence` - PASS when a coherent mechanism is stated and a prediction is given
     for a declared family;
   * `already_represented` - PASS when the family is **NOT** already represented in the declared
     selection history (the check exists to stop duplicates; a new family passes);
   * `dependent_on_unavailable_inputs` - PASS when the proposal names no field or operator outside
     the **declared** available set;
   * `falsifiability` - PASS when the card states what would refute the hypothesis.
   The [G p.28] citation, the RECORDED EVIDENCE sentences and the JSON shape stay byte-for-byte.
2. **The declared vocabulary in the request** (critique request schema v2): an `available_inputs`
   block carrying `limits.readable_fields` and `limits.window_grid_days` - the same values the
   proposer's request already publishes (§9): on `specs/search_spec.yaml`, `["close", "eligible",
   "quote_volume"]` and `[1, 2, 3, 5, 7, 10, 14, 21, 30, 60, 90, 180, 365]` - threaded at the two
   construction sites; the fixed text says the set is closed and that anything outside it fails
   the check.
3. **Not declared, never invented**: with no declared vocabulary, both entries render `null` and
   the user message says so in words; a half-declared request names the missing half. The empty
   tuple is never rendered as an empty list (which reads as "nothing is available") - the
   missing-is-never-zero discipline, applied to a vocabulary.

**Why PASS conditions rather than a polarity note.** The scripted critic is the reference and is
untouched; the response schema cannot change (0C records, the in-process fake and every stored
verdict row use `{"passed": bool}`); a question has no defined boolean, so the sentence that fixes
the polarity has to be the check's own statement.

**Why the critique request gets its own schema constant.** Its wire shape changed (a new top-level
key), which is exactly what a schema version names; `CRITIQUE_SCHEMA_VERSION` is declared beside
the builder rather than reusing `PROMPT_SCHEMA_VERSION`, whose axis is the proposer's request (and
which stayed v2 here). The two moved independently, which is the property §9.3/§10.3 keep stating.

**Validation, in the limits' own style.** `LlmCritic.__post_init__` refuses a non-empty
`readable_fields` that is blank, duplicated, or outside the frozen DSL grammar (`field_spec`), and
a non-empty `window_grid_days` that is not positive whole day counts, strictly ascending - each
`SPEC_MISMATCH`, the code `ProposalLimits` uses for the same mistakes. The empty tuple is the one
legitimate exception: it *is* the "not declared" state.

### 11.3 Versions (the axes, PD53)

* `LLM_CRITIC_VERSION` **v1 -> `llm-p1-critic-v2`**: the reviewer's fixed text *and* request block
  changed (PD53's prompt-driven rule). The re-ask rode under v1 because it changed no prompt,
  check or input (§2.5); it rides under v2 unchanged.
* `CRITIQUE_SCHEMA_VERSION` **new constant**: `p1-critique-request-v1` ->
  **`p1-critique-request-v2`** (the block gained `available_inputs`).
* `LLM_PROPOSER_POLICY_VERSION` **stays `llm-p1-proposer-v5`**; `PROMPT_SCHEMA_VERSION` **stays
  `p1-proposal-request-v2`**: the proposer's text and request shape did not move.
* Every v1 pin is carried, never weakened: `test_p1_proposal_width.py`,
  `test_p1_resilience.py`, `test_p1_dry_run_cli.py`, `tests/unit/phase1/test_p2_campaign.py`,
  `tests/unit/phase1/test_p2_cli.py`; `tests/unit/phase1/test_p2_rounds.py`'s critique-call filter
  reads `CRITIQUE_SCHEMA_VERSION`; `tests/unit/search/test_p1_critic_nonoverride.py` reads the
  constant and needed no edit.

### 11.4 Invariants

* **INV-16 the checks are PASS conditions.** The fixed text contains the convention sentence and
  exactly four check lines, each `"  <name> - PASS when ..."` in the frozen order, with the
  `already_represented` line stating the NOT direction and the duplication rationale; the text
  contains no `?`.
  (`test_p1_resilience.py::test_the_critic_text_states_every_check_as_a_pass_condition`.)
* **INV-17 the reviewer judges against a declared set, or is told there is none.** A request built
  with a declared vocabulary carries both lists in `available_inputs`, a sentence saying they are
  declared, and no value baked into the fixed text; a request without one carries `null`s and the
  "not declared ... never invent one" sentence; a half-declared request names the missing half; the
  recorded prompt hash covers the declaration (two critics differing only in the declared
  vocabulary hash differently).
  (`test_p1_request_vocabularies.py`, the four new tests.)
* **INV-18 the reference polarity is untouched and the record stays literal.** The scripted
  critic's `already_represented` still passes when the family is absent; the conformance suite still
  asserts the fake-mirror equality; and the new end-to-end test pins that `passed: true` with a
  "not yet represented" reason is recorded as an acceptance while the inverted pair is recorded as
  a rejection - the polarity lives in the prompt, the record mirrors the reviewer.
  (`test_p1_resilience.py::test_the_literal_not_represented_answer_is_the_acceptance_it_states`.)
* **INV-19 the recording machinery has no diff.** The verdict/ledger/re-ask paths are untouched:
  `test_p1_card_and_recording.py`, `test_p1_critic_nonoverride.py` and
  `test_p1_conformance.py` pass unchanged.
* **INV-1..INV-15** hold unchanged: determinism, no overwrite, billed-means-recorded, bounded
  attempts, the proposer-side vocabularies, the critic's record discipline, and the v4/v5 text
  pins.

### 11.5 Failure modes

| Situation | Record | Outcome |
|---|---|---|
| a reviewer answers the question literally under v2 | `passed: false` with a "not represented" reason | still recorded as a rejection (the record is literal, INV-18) - but the row now contradicts the PASS condition printed beside it, so the defect is self-evident in the evidence rather than hidden in the prompt |
| a reviewer judges a name against an invented vocabulary | a rejection naming a field outside the declared list | the declared list travels in the same request; the row is checkable against it |
| a caller constructs `LlmCritic` with no vocabulary (tests, hand-built reviews) | `available_inputs` nulls + "not declared" | honest: the reviewer is told the set is unknown, never handed an empty one |
| a caller declares a malformed vocabulary | `SPEC_MISMATCH` at construction, before any call | refused offline, as `ProposalLimits` refuses the same mistakes |
| the campaign path stops threading the vocabularies (a regression) | the request says "not declared" | the new tests pin the threaded values, so the regression fails offline |

### 11.6 Acceptance-test mapping

| Brief's acceptance test | Test |
|---|---|
| each check's PASS-condition phrasing and the `passed` convention sentence | `tests/unit/search/test_p1_resilience.py::test_the_critic_text_states_every_check_as_a_pass_condition` (the four lines in order, the convention, the polarity clause, no `?`, the v1 citation/evidence sentences verbatim, the JSON shape) |
| the rendered prompt carries the declared fields and grid, and says "not declared" when not | `tests/unit/search/test_p1_request_vocabularies.py::test_the_critique_request_declares_the_vocabulary_it_judges_against`, `::test_a_critique_without_a_declared_vocabulary_says_not_declared`, `::test_a_half_declared_vocabulary_names_the_half_that_is_not_declared`, `::test_the_critique_prompt_hash_covers_the_declared_vocabulary` |
| the declared vocabulary is validated like the limits | `tests/unit/search/test_p1_request_vocabularies.py::test_the_critic_refuses_a_malformed_declared_vocabulary` (six refusals, `SPEC_MISMATCH`) |
| the literal-answer polarity, end to end | `tests/unit/search/test_p1_resilience.py::test_the_literal_not_represented_answer_is_the_acceptance_it_states` |
| the scripted-critic semantics stay green | `tests/unit/search/test_p1_conformance.py` (two-critic agreement over four proposals x four histories; the declared-parameter case), `test_p1_card_and_recording.py`, `test_p1_critic_nonoverride.py` - unchanged and green |
| the v1 pins move to v2 without weakening | `test_p1_proposal_width.py::test_the_policy_version_moved_to_v6_and_the_request_schema_did_not`; `test_p1_resilience.py::test_the_critic_policy_identity_moved_to_v2_and_the_two_caps_agree`; `test_p1_dry_run_cli.py` (the printed record line); `tests/unit/phase1/test_p2_campaign.py`, `test_p2_cli.py` |
| the campaign path declares the vocabulary | `tests/unit/phase1/test_p2_campaign.py::test_propose_evaluate_screen_end_to_end` (extended: every critique request the campaign sends carries `limits.readable_fields` / `limits.window_grid_days` in `available_inputs`, and the record's `critic_version` is v2 with a null reason) |
| the smoke path declares the vocabulary too | `tests/unit/search/test_p1_dry_run_cli.py::test_the_dry_runs_reviews_carry_the_vocabularies_the_request_declares` (the dry run's critique requests, captured from a recording fake, carry both declared lists) |

### 11.7 Escalations

13. **The vocabulary is threaded at two construction sites, and one is another agent's live
    file.** The brief named one (`src/aiquant/phase1/campaign.py`); grep found two
    (`src/aiquant/search/proposer/cli.py`, the dry run and the section-5 smoke path). Both pass
    the same `limits.readable_fields` / `limits.window_grid_days`. The `campaign.py` edit is
    reported for the controller's merge resolution; the `cli.py` edit is this package's. Leaving
    the CLI unthreaded was not an option: the section-5 smoke would then send "the vocabulary is
    not declared" to a reviewer whose campaign *does* declare it - a false statement in the prompt
    and a re-smoke that could not exercise the fix.
14. **The `passed` convention and the "never invent one" rule are package-authored prompt text.**
    [G p.28] states the checks' subjects and the card's falsifiability; the boolean side of each
    check is fixed by the scripted critic's implementation (the frozen reference, PD40) and by the
    response schema's `{"passed": bool}` shape - not by a [G] sentence, and no [G] page states
    prompt-honesty prose. This delta introduces no threshold and no new semantics; the sentences
    are recorded here for ratification, and the four PASS lines are the single place to change if
    the controller reads [G p.28] as fixing a different polarity.
15. **The smoke's evidence is the controller's report, with its limit recorded.** The raw live rows
    are not re-readable by this package (verdicts are, prompts and requests are not, and
    `data/reports/phase1/` is read-only); the reproduction shipped here is offline (a stub
    provider's literal answer + the fixed-text diff). No decision-log entry: `docs/decision_log.md`
    is outside this package's touch set, as in §10.7 item 12.

## 12. The card field's either-or rule (prompt policy v6, 2026-10-17)

Status: **design, 2026-10-17** (the fifth delta of this document: §2-§7 are the re-ask and the
vocabulary package, §9 the width nudge, §10 the scale-aware example, §11 the critic's polarity and
declared vocabulary). Authority: the controller's brief for this package and the measured evidence
it carries (P1-REAL-0009's third attempt), [G p.28] ("Require: what is predicted, over what
horizon, why the effect might exist, why it survives costs, which population it applies to, what
would refute it, and which known factor could explain it. A story written after seeing a winning
chart is not a preregistered rationale") and PD53-PD54 of `docs/plan_phase1.md`. [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`. This delta adds **no
threshold of the protocol's own**: it states, once and in the prompt's own voice, the exclusivity
the parser already enforces.

**Scope.** `src/aiquant/search/proposer/prompt.py` (the fixed text, its comment and the module
docstring), `src/aiquant/search/proposer/llm.py` (`LLM_PROPOSER_POLICY_VERSION`), the committed
version pins moved to v6, and one new test module
`tests/unit/search/test_p1_card_either_or.py`. **Nothing else moves.** The request block's schema
(`PROMPT_SCHEMA_VERSION`) stays **`p1-proposal-request-v2`**; the response sketch, `parse_response`
and its refusal codes, `REASK_REFUSALS`, `MAX_PROPOSER_ATTEMPTS`, the `HypothesisCard` contract,
the critic (`LLM_CRITIC_VERSION` stays **`llm-p1-critic-v2`**), the pipeline, the runner and every
campaign-record field are untouched. `data/**` is not read (no campaign, no live call).

### 12.1 The evidence: the parser's either-or rule was never stated to the model

P1-REAL-0009's third attempt refused **in seconds**, before any evaluation:

```
REFUSED: CARD_REASON_WITHOUT_NULL: hypotheses[3].card.what_is_predicted states a value and a
null_reason together
```

with `proposer: calls=3` (the pre-call cost plan's declared attempt cap line). The bounded re-ask
policy (`REASK_REFUSALS` contains `CARD_REASON_WITHOUT_NULL`; three attempts) worked exactly as
declared - the record shows three billed calls, each refused with the same code - so the live
model returned the **same malformed card shape on all three attempts**. The policy then did the
only thing it may do: it re-raised, and the campaign was refused rather than recorded with a
cherry-picked subset.

The cause is in the fixed text. Policy v5's card paragraph read:

> Every card field must be present in your response. A field you cannot state is null WITH a
> non-empty reason string; an omitted field is refused. A story written after seeing a winning
> chart is not a rationale ([G p.28]).

It **never states that exactly one of `value`/`null_reason` may be populated per field**, while
the answer sketch beside it (`{"<card field>": {"value": str|null, "null_reason": str|null}, ...}`)
shows both keys typed and invites filling both. A field that states both is refused by
`card_from_mapping` (`CARD_REASON_WITHOUT_NULL`); a natural reading of the prompt therefore costs
a whole campaign. The failure is sampling-dependent - earlier campaigns parsed fine - so the
defect is a latent prompt ambiguity, not a parser bug: the parser is the recording, and the
recording stays literal.

**Offline reproduction (this repository, no live call, no campaign).** A stub provider answering
the both-populated shape three times drives the v5 prompt to exactly the controller's outcome: one
campaign-scoped recording of three completed calls, `attempt_index` 1/2/3, every call's
`refusal_code` `CARD_REASON_WITHOUT_NULL`, `reattempts == 2`, and the re-raised refusal. The v5
fixed text contains neither "either" nor "never both" nor the exclusive `null_reason` rule - the
new tests pin the same facts against the fixed tree. **Honest limit:** the live rows are the
controller's report; this worktree carries no `data/` tree, so the campaign record itself is not
re-read here, exactly as §10.1 and §11.1 record for their own deltas.

### 12.2 The fix

**One sentence of fixed text changes, and the rule takes its place.** The v5 card paragraph's
package-authored sentence - the one that stated only the null branch and thereby left the
both-populated reading open - is replaced by the explicit either-or rule. Every [G p.28] sentence
stays byte-for-byte (the seven-field list; "A story written after seeing a winning chart is not a
rationale ([G p.28])"); the v4 width-nudge paragraph and the v5 scale sentence are untouched
byte-for-byte.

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
paragraph, its line pieces cut for the source's 100-column limit. The prompt pins this sentence by
test: `test_p1_card_either_or.py::test_the_fixed_text_states_the_either_or_rule`.)

**Why replace rather than append.** The ruling's sentence carries both halves of the old one ("or
omitted" for the value branch; "a non-empty `null_reason`" for the null branch), so appending
would leave the ambiguous sentence standing beside its own correction - two statements of the same
contract, one of them readable as a licence to fill both. Replacing loses nothing (the
null-with-reason option and the omitted-field refusal are both stated, now as the exclusive rule)
and makes the "the old wording is gone" property testable rather than dependent on a reader
applying the later sentence. This is recorded as an interpretation of "the fixed text gains one
explicit sentence" (the paragraph gains the rule; the package-authored sentence it supersedes is
not [G] text).

**What stays exactly as it was.**

* **The response sketch** (`{"value": str|null, "null_reason": str|null}`) is unchanged. It
  declares the two keys' types; the exclusivity is stated in words, and the wire shape (and
  therefore `PROMPT_SCHEMA_VERSION`) does not move.
* **The parser.** `card_from_mapping` still refuses a value beside a reason with the same code
  (`CARD_REASON_WITHOUT_NULL`) and the same message; null without a reason still refuses with
  `CARD_NULL_WITHOUT_REASON`; a value with the `null_reason` key omitted is still accepted (the
  key is read with `.get`). A malformed declaration refuses the **whole response** - there is no
  cherry-picking a subset of hypotheses - and after the re-ask cap the campaign-level refusal
  propagates.
* **The re-ask policy.** `REASK_REFUSALS` and `MAX_PROPOSER_ATTEMPTS` are untouched; the fixed
  text's "refused and re-asked" describes exactly the declared behaviour (both the
  both-populated and the omitted-field codes are in `REASK_REFUSALS`).

### 12.3 Versions (the axes, PD53)

* `LLM_PROPOSER_POLICY_VERSION` **v5 -> `llm-p1-proposer-v6`**: the prompt *text* changed (PD53:
  "a prompt change is a new `proposer_policy_version`, never a silent edit"), with the change list
  in the constant's comment. It reaches every campaign record through the existing
  `proposer.policy_version` -> `proposer_policy_version` field; no record field moves.
* `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`**: the request block's wire shape did
  not change.
* `LLM_CRITIC_VERSION` **stays `llm-p1-critic-v2`**: no critic text, check or input changed.
* Every v5 pin is carried to v6, never weakened: `test_p1_proposal_width.py` (`POLICY_V6`, the
  renamed version-axis test, the renamed v4-nudge pin), `test_p1_resilience.py` (the recording,
  campaign-record and dry-run evidence pins), and the new module's rule pins. The v4 width nudge
  remains pinned **byte-for-byte**, and the v5 scale sentence remains pinned by
  `test_p1_request_vocabularies.py` unchanged. (Earlier sections' statements that the proposer
  policy "stays v5" - §11.3, `docs/phase1_llm_proposer.md` §12.1/§12.3 - record what the *critic*
  delta left unmoved at its own moment; they are history, not current pins, and are not rewritten.)

### 12.4 Invariants

* **INV-20 the either-or rule is stated once, in the fixed text.**
  `SYSTEM_PROMPT` contains the rule sentence verbatim: each field is either a stated value with
  its `null_reason` null or omitted, or `value` null with a non-empty `null_reason`, "never both",
  and both malformed shapes are "refused and re-asked"; the rule precedes the answer sketch; the
  v5 sentence it replaces is absent.
  (`test_p1_card_either_or.py::test_the_fixed_text_states_the_either_or_rule`,
  `::test_the_old_ambiguous_wording_is_gone`, `::test_the_rule_is_stated_before_the_answer_sketch`.)
* **INV-21 the recording stays literal.** The parser's refusals and messages are unchanged
  (`CARD_REASON_WITHOUT_NULL` for a value beside a reason; `CARD_NULL_WITHOUT_REASON` for a null
  with none; a value with the key omitted is accepted), the response sketch is unchanged, and
  `REASK_REFUSALS`/`MAX_PROPOSER_ATTEMPTS` are the same frozenset and the same 3.
  (`test_p1_card_either_or.py::test_a_value_with_a_reason_still_refuses_with_the_same_code`,
  `::test_the_parser_accepts_both_legal_shapes`,
  `::test_the_response_sketch_and_the_reask_sets_are_unchanged`.)
* **INV-22 the re-ask path recovers or refuses exactly as declared, end to end.**
  Malformed twice then valid: the third attempt is accepted, `reattempts == 2`, the first two
  calls carry the refusal code and the third carries none, and all three carry the same prompt
  hash and seed. Malformed three times: the campaign-level call raises
  `CARD_REASON_WITHOUT_NULL`, and the recording names all three refused attempts.
  (`test_p1_card_either_or.py::test_two_malformed_card_attempts_are_reasked_and_the_third_is_accepted`,
  `::test_three_malformed_card_attempts_refuse_the_campaign_and_every_call_is_recorded`.)
* **INV-23 the version axes move independently.** Policy v6; request schema v2; critic v2 - the
  same two-axis property §9.3/§10.3/§11.3 state. The v4 nudge paragraph and the v5 scale sentence
  are byte-for-byte unchanged. (`test_p1_proposal_width.py`,
  `test_p1_request_vocabularies.py` unchanged.)
* **INV-1..INV-19** hold unchanged: determinism, no overwrite, billed-means-recorded, bounded
  attempts, the proposer-side vocabularies, the critic's record discipline and the v4/v5 text pins.

### 12.5 Failure modes

| Situation | Record | Outcome |
|---|---|---|
| the model still states a value and a reason together under v6 | three calls, each `refusal_code=CARD_REASON_WITHOUT_NULL`, `reattempts=2` | the campaign is refused exactly as before - but the row now contradicts an explicit printed rule, so the defect is self-evident in the evidence rather than latent in the prompt |
| the model omits a field under v6 | `CARD_FIELD_MISSING`, re-asked up to the cap | unchanged (the new rule sentence says so in words) |
| a caller reads the response sketch as a licence to fill both | the parser refuses the response whole (`CARD_REASON_WITHOUT_NULL`) | unchanged; the text now states the exclusivity the sketch's types never could |
| a prompt edit drifts from the rule (a regression) | the rule pins fail offline | `test_p1_card_either_or.py` is the guard |
| the dry run / fake provider | unchanged; the printed prompt hash moves by design (the system message is part of the hash) | policy v6 recorded beside it |

### 12.6 Acceptance-test mapping

| Brief's acceptance test | Test |
|---|---|
| the either-or rule is pinned in the fixed text | `tests/unit/search/test_p1_card_either_or.py::test_the_fixed_text_states_the_either_or_rule` (the rule sentence byte-for-byte, "never both", the two refusal clauses) |
| the old ambiguous wording is gone | `::test_the_old_ambiguous_wording_is_gone` (the v5 sentence absent; the rule stated before the answer sketch by `::test_the_rule_is_stated_before_the_answer_sketch`) |
| the parser's behaviour is unchanged (a value beside a reason refuses with the same code) | `::test_a_value_with_a_reason_still_refuses_with_the_same_code` (direct `parse_response`, `CARD_REASON_WITHOUT_NULL`, the same message), `::test_the_parser_accepts_both_legal_shapes`; the existing `test_p1_card_and_recording.py::test_an_empty_value_or_a_reason_beside_a_value_is_refused` stays green unchanged |
| two malformed attempts then a valid response: the third attempt is accepted, `reattempts` records 2 | `::test_two_malformed_card_attempts_are_reasked_and_the_third_is_accepted` |
| three malformed attempts: the campaign-level refusal propagates exactly as recorded | `::test_three_malformed_card_attempts_refuse_the_campaign_and_every_call_is_recorded` (through `run_fixture_campaign`, the C6 runner; the existing `test_p1_resilience.py` re-ask tests cover one re-ask to success and the cap on other codes, not this shape end to end) |
| every v5 pin moves to v6 without weakening | `test_p1_proposal_width.py::test_the_policy_version_moved_to_v6_and_the_request_schema_did_not`, `::test_the_v4_width_nudge_is_carried_byte_for_byte_into_v6`; `test_p1_resilience.py::test_the_recording_names_the_reask_policy_version`, `::test_the_campaign_record_carries_the_bumped_policy_version`, `::test_the_dry_run_session_evidence_names_the_policy_and_the_attempts` |
| the machinery is untouched | `test_p1_card_and_recording.py`, `test_p1_conformance.py`, `test_p1_critic_nonoverride.py`, `test_p1_request_vocabularies.py` - unchanged and green |

### 12.7 Escalations

16. **The either-or sentence is package-authored policy text.** No [G] page states card-field
    exclusivity in those words; its basis is [G p.28]'s card ("Require: what is predicted, ..."),
    the plan's nullable-with-reason discipline (plan ambiguity 9; "missing is never zero") and the
    parser the 0C record already fixes (`CARD_REASON_WITHOUT_NULL`). The sentence is recorded here
    for ratification; the rule has one home (`SYSTEM_PROMPT`), so a controller ruling that phrases
    it differently moves one sentence and one version.
17. **The fix states the rule; it does not guarantee the model obeys it.** Earlier v4/v5 campaigns
    parsed fine, so the malformed shape is sampling-dependent. The cap stays three attempts (no
    retry/sleep or cap change is commissioned, and adding one would itself be a policy change). If
    v6's first live campaign still fails on this code, the refusal is the honest recorded outcome
    and the row now names a contradiction with explicit text - evidence about the model, not a
    silent prompt defect.
18. **The brief's "gains one explicit sentence" is implemented as a replacement of the
    package-authored sentence it supersedes, not as an append.** Rationale in §12.2; every [G p.28]
    sentence and both carried v4/v5 pins are byte-for-byte. No decision-log entry:
    `docs/decision_log.md` is outside this package's touch set, as in §10.7 item 12 and §11.7
    item 15.

## 13. The negation form (prompt policy v7, 2026-10-17)

Status: **design, 2026-10-17** (the sixth delta of this document: §2-§7 are the re-ask and the
vocabulary package, §9 the width nudge, §10 the scale-aware example, §11 the critic's polarity,
§12 the card either-or rule). Authority: D166 (the controller's ruling on P1-REAL-0009's record),
the package brief, [G p.25] (the prompt hash is recorded provenance), [G p.27] (the typed grammar
and the strategy-block example), [G p.28] (the proposer, the card and the four-family start list:
"Start with trend, cross-sectional momentum, reversal with cost limits, and past-funding
interactions") and PD53. [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`.
This delta adds **no threshold and no grammar production**: it teaches, in the prompt's own voice,
the form the frozen language already accepts.

**Scope.** `src/aiquant/search/proposer/prompt.py` (the fixed text, its comment and the module
docstring), `src/aiquant/search/proposer/llm.py` (`LLM_PROPOSER_POLICY_VERSION`), the committed
version pins moved to v7, and one new test module `tests/unit/search/test_p1_negation_form.py`.
**Nothing else moves.** `PROMPT_SCHEMA_VERSION` stays **`p1-proposal-request-v2`**; the critic
stays **`llm-p1-critic-v2`**; the C2 grammar and compiler (`COMPILER_VERSION` **`c2-dsl-1`**), the
parser, `REASK_REFUSALS`, `MAX_PROPOSER_ATTEMPTS`, the pipeline, the runner and every
campaign-record field are untouched. `data/**` is not read (no campaign, no live call).

### 13.1 The evidence: one start-list family is un-compilable as the model writes it

P1-REAL-0009 - the first campaign to complete and reach the primary test (D166, record
`d27c951f…`) - recorded **four compile refusals, all of them the reversal family**, every one with
the same typed code and detail (D160's `compile_refusals` evidence):

```
UNRESTRICTED_CODE_EXECUTION: malformed expression: unexpected token '-'
```

The model wrote the negation the way the language is usually written -
`score: rank(-momentum(close, days=2))` - and the frozen grammar refused it. The grammar has **no
unary minus**: `-` is a binary operator (`FROZEN_OPERATORS` in `src/aiquant/search/dsl/grammar.py`
lists it beside `+`, `*`, `/`; `_parse_additive` consumes it only after a left operand;
`_parse_primary` has no unary production), and a minus attached to a digit is part of a **literal
sign** (`_minus_is_sign`), not a prefix operator. The language already expresses negation three
ways; the model was never told which. The same shape accounts for 4 of 8 proposals in
P1-REAL-0008 and -0009 (D166), so roughly half of every recent draw was wasted on it - and the
reversal family, one of the four [G p.28] start-list families, was systematically un-reachable.

**Offline reproduction (this repository, no live call, no campaign).** Against the real compiler
(`load_limits('specs/search_spec.yaml')` + `compile_source`, a strategy block with each score
line):

| score line | outcome |
|---|---|
| `rank(-momentum(close, days=2))` | refused: `UNRESTRICTED_CODE_EXECUTION`, `malformed expression: unexpected token '-'` |
| `rank(0 - momentum(close, days=2))` | compiles |
| `rank(momentum(close, days=2) * -1)` | compiles |
| `rank(-1 * momentum(close, days=2))` | compiles |

The controller measured the same four rows before commissioning this delta; the new test module
re-derives them from the fixed text and the frozen tree. **Honest limit:** the live rows are the
controller's report; this worktree carries no `data/` tree, so the campaign record itself is not
re-read here, exactly as §10.1, §11.1 and §12.1 record for their own deltas.

### 13.2 The fix

**One sentence is appended; no existing sentence changes.** The variant-source paragraph gains one
sentence, in the prompt's own voice, after the sentence that says no model invents a result:

```diff
 Each variant carries a DSL source built only from the declared primitives, and declares its
 windows (in days, on the frozen window grid) and its parameters BEFORE any evaluation
 ([G p.27, 29]). Proposal text is a declared input to a deterministic evaluator: no model
 invents a result ([G p.28]).
+The DSL has no unary minus: to negate a score, write `0 - X` or multiply by the literal `-1`,
+e.g. `rank(0 - momentum(close, days=2))`.
```

(The diff's lines are wrapped for this document only; the constant carries the paragraph as one
logical line. The new sentences are package-authored policy text, recorded for ratification in
§13.7 item 19. The prompt pins them by test:
`test_p1_negation_form.py::test_the_fixed_text_states_the_negation_form`.)

**Why append rather than replace.** v6 replaced an ambiguous sentence because a second, conflicting
statement of the same contract would have remained beside the rule (§12.2). Here there is no
superseded sentence: the negation form is a rule the fixed text never stated, and appending it
leaves every existing sentence standing byte-for-byte - the [G p.28] text, the v4 width nudge, the
v5 scale sentence and the v6 either-or rule. It sits in the paragraph about what a variant's source
is, immediately before the availability paragraph, so the reader meets it where the source is
discussed and before the worked example and the answer sketch.

**What the sentence teaches, and why each form is legal.**

* **No unary minus** states the grammar fact that produced the refusal. It is the frozen C2 fact
  (§13.1), not a new restriction: the grammar is untouched, and the un-negated form stays refused
  with the same code and detail.
* **`0 - X`** is the binary-subtraction spelling. `0` is a literal and `X` an expression of the same
  type; the frozen parser reads it as `-(0, X)` and the canonical form keeps the subtraction (CR3
  does not reorder `-`).
* **Multiply by the literal `-1`** is the second spelling: `_minus_is_sign` makes the digit-attached
  minus a literal, so `X * -1` and `-1 * X` both parse and canonicalise identically (CR3 sorts the
  commutative `*` operands: both measured rows carry the same canonical hash).
* **The inline example** `rank(0 - momentum(close, days=2))` is one short form in the prompt's own
  voice; its window (`2`, i.e. the grid's `2d`) is on the frozen grid the prompt publishes. The
  brief suggested this exact example; the worked example's `days=2d` and this `days=2` are both
  accepted by the grammar and compile - measured in §13.1 - so the two spellings do not contradict
  each other.

**What stays exactly as it was.** Every existing sentence of the fixed text (the [G p.28]
paragraphs verbatim, the v4 width-nudge paragraph byte-for-byte, the v5 scale sentence, the v6
either-or rule); the request block and its schema; the response sketch; `parse_response` and every
refusal code; the re-ask frozenset and cap; the C2 grammar, compiler and canonicaliser; the
reference library; the pipeline and the runner.

### 13.3 Versions (the axes, PD53)

* `LLM_PROPOSER_POLICY_VERSION` **v6 -> `llm-p1-proposer-v7`**: the prompt *text* changed (PD53:
  "a prompt change is a new `proposer_policy_version`, never a silent edit"), with the change list
  in the constant's comment. It reaches every campaign record through the existing
  `proposer.policy_version` -> `proposer_policy_version` field; no record field moves.
* `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`**: the request block's wire shape did
  not change.
* `LLM_CRITIC_VERSION` **stays `llm-p1-critic-v2`**: no critic text, check or input changed.
* **The grammar/compiler version stays `c2-dsl-1`**: `src/aiquant/search/dsl/` is not edited, and
  the new module pins `COMPILER_VERSION`. Canonical hashes of every existing specification are
  therefore unchanged - no certified fixture can move for this delta.
* Every v6 pin is carried to v7, never weakened: `test_p1_proposal_width.py` (`POLICY_V7`, the
  renamed version-axis test, the v4-nudge byte pin), `test_p1_card_either_or.py` (the v6 rule and
  parser pins; its version assertion moves to v7), `test_p1_resilience.py` (the recording,
  campaign-record and dry-run evidence pins), and the new module's pins. The v4 width nudge remains
  pinned **byte-for-byte**, and the v5 scale sentence remains pinned by
  `test_p1_request_vocabularies.py` unchanged.

### 13.4 Invariants

* **INV-24 the negation rule is stated once, in the fixed text, with one extractable example.**
  `SYSTEM_PROMPT` contains the sentence verbatim: "no unary minus", both taught forms
  (`0 - X`, the literal `-1`) and the inline example `rank(0 - momentum(close, days=2))`; the
  example is extracted from the text itself by the test, not hard-coded beside it.
  (`test_p1_negation_form.py::test_the_fixed_text_states_the_negation_form`,
  `::test_the_negation_example_is_the_prompt_own_text`.)
* **INV-25 the taught form compiles and evaluates through the real machinery.** The extracted
  example is parsed (`parse_expression`), compiled with the **real** limits
  (`load_limits('specs/search_spec.yaml')` + `compile_source`), accepted for evaluation
  (`accept_for_evaluation`) and walked once on the C3 fixture world; the second taught form
  (`X * -1`) yields the identical `series`, `summary` and legs on the same world (the canonical
  hash differs because the source differs).
  (`::test_the_prompt_negation_example_compiles_through_the_real_compiler`,
  `::test_the_prompt_negation_example_evaluates_on_the_fixture_world`,
  `::test_the_taught_forms_are_value_identical_on_the_fixture_world`.)
* **INV-26 the recording stays literal and the grammar is untouched.** `rank(-momentum(close,
  days=2))` still refuses with `UNRESTRICTED_CODE_EXECUTION` and detail
  `malformed expression: unexpected token '-'`; `COMPILER_VERSION` is still `c2-dsl-1`; the frozen
  operator set still carries `-` as a binary operator only.
  (`::test_the_unary_minus_form_is_still_refused_by_the_frozen_grammar`,
  `::test_the_frozen_grammar_is_the_certified_one`.)
* **INV-27 the version axes move independently.** Policy v7; request schema v2; critic v2;
  compiler `c2-dsl-1`; the v4 nudge, v5 scale sentence and v6 either-or rule are byte-for-byte
  unchanged. (`test_p1_proposal_width.py::test_the_policy_version_moved_to_v7_and_the_request_schema_did_not`,
  `::test_the_v4_width_nudge_is_carried_byte_for_byte_into_v7`,
  `test_p1_card_either_or.py`, `test_p1_request_vocabularies.py` unchanged.)
* **INV-1..INV-23** hold unchanged: determinism, no overwrite, billed-means-recorded, bounded
  attempts, the proposer-side vocabularies, the critic's record discipline and the v4/v5/v6 pins.

### 13.5 Failure modes

| Situation | Record | Outcome |
|---|---|---|
| the model still writes `-momentum(...)` under v7 | the DSL refusal is recorded (`compile_refusals`: `UNRESTRICTED_CODE_EXECUTION`, `malformed expression: unexpected token '-'`) | the proposal is refused at compile, exactly as before - but the refusal now contradicts an explicit printed rule, so the defect is self-evident in the evidence rather than latent in the prompt |
| the model writes `0 - momentum(...)` or `momentum(...) * -1` | compiles | the reversal family becomes expressible; evaluation proceeds through the unchanged machinery |
| the model reads `X` in `0 - X` as a literal field name | `X` is not a declared field; the source refuses at parse | the inline example beside it shows the concrete substitution; the rule is stated once, so a clearer placeholder is one sentence and one version |
| a prompt edit drifts from the rule (a regression) | the rule and example pins fail offline | `test_p1_negation_form.py` is the guard |
| the grammar is changed to add a unary production | the version pin (`COMPILER_VERSION`) and the refusal pin fail | the frozen C2 surface is guarded offline; a grammar change needs its own design and certification analysis (D166) |
| the dry run / fake provider | unchanged; the printed prompt hash moves by design (the system message is part of the hash) | policy v7 recorded beside it |

### 13.6 Acceptance-test mapping

| Brief's acceptance test | Test |
|---|---|
| the new sentence is pinned in the fixed text | `tests/unit/search/test_p1_negation_form.py::test_the_fixed_text_states_the_negation_form` (the sentence byte-for-byte, both taught forms, the inline example) |
| the prompt's own negation example, extracted from the fixed text, compiles | `::test_the_negation_example_is_the_prompt_own_text`, `::test_the_prompt_negation_example_compiles_through_the_real_compiler` (`parse_expression` -> `compile_source` with the real limits -> `accept_for_evaluation`) |
| and, if cheap, evaluates | `::test_the_prompt_negation_example_evaluates_on_the_fixture_world`, `::test_the_taught_forms_are_value_identical_on_the_fixture_world` (one fixture-scale walk; identical series/summary/legs across the two taught forms) |
| the un-negated form is still refused by the grammar | `::test_the_unary_minus_form_is_still_refused_by_the_frozen_grammar` (`UNRESTRICTED_CODE_EXECUTION`, `malformed expression: unexpected token '-'`) |
| the old text is unchanged where it must be | `::test_the_carried_text_is_byte_for_byte_unchanged` (the variant-source paragraph before the new sentence, the v4 nudge, the v5 scale sentence and the v6 either-or rule, byte-for-byte) |
| every current pin moves to v7 without weakening | `test_p1_proposal_width.py::test_the_policy_version_moved_to_v7_and_the_request_schema_did_not`, `::test_the_v4_width_nudge_is_carried_byte_for_byte_into_v7`; `test_p1_resilience.py::test_the_recording_names_the_reask_policy_version`, `::test_the_campaign_record_carries_the_bumped_policy_version`, `::test_the_dry_run_session_evidence_names_the_policy_and_the_attempts`; `test_p1_card_either_or.py::test_the_response_sketch_and_the_reask_sets_are_unchanged` |
| the grammar/compiler is untouched | `::test_the_frozen_grammar_is_the_certified_one` (`COMPILER_VERSION`, the frozen operator set) plus the committed-tree diff: no file under `src/aiquant/search/dsl/` changes |

### 13.7 Escalations

19. **The negation sentence is package-authored policy text.** No [G] page states that the DSL has
    no unary minus or how to spell a negation; its basis is the frozen C2 grammar
    (`src/aiquant/search/dsl/grammar.py`; `specs/c2_design.md`) and D166's ruling, which chose the
    prompt over a grammar change precisely because the language already expresses the operation
    three ways. The sentence is recorded here for ratification; it has one home (`SYSTEM_PROMPT`),
    so a controller ruling that phrases it differently moves one sentence and one version.
20. **The fix states the form; it does not guarantee the model obeys it.** If a v7 live campaign
    still writes unary minus, the compile refusal is the honest recorded outcome - and the
    `compile_refusals` row now names a contradiction with explicit printed text, which is evidence
    about the model rather than a silent prompt defect. No retry, sleep or re-ask change is
    commissioned: compile refusals are not re-asked (they happen after the proposer returns).
21. **The inline example uses `days=2`, the worked example uses `days=2d`.** Both are on the
    published grid and both compile (measured, §13.1); the brief's suggested example is reproduced
    verbatim. No existing sentence is edited to align the spelling, because every existing sentence
    must stay byte-for-byte; the test extracts whichever text the fixed sentence carries.
22. **`docs/status.md`'s current-policy bullet still names v6.** It is the controller's journal,
    not this package's file; the controller updates it on the merge (the same note §12.7 item 18
    made for its own predecessors). No decision-log entry: `docs/decision_log.md` is outside this
    package's touch set.

## 14. The expressibility constraint (prompt policy v8, 2026-10-17)

### 14.1 The evidence: one start-list family spends draws and produces zero evaluations

The real chain's last four campaigns (records under `data/reports/phase1/`, read-only) show the
funding family consuming about **2 of every 8** proposals and returning **zero** evaluations:

| Campaign | Policy | Funding proposals drawn | Recorded refusal |
|---|---|---|---|
| P1-REAL-0008 | v5 | 2 of 8 | `pipeline_exits.compile_refused:DslRefusalError: 4` (that record predates per-refusal detail; the funding share is not attributable) |
| P1-REAL-0009 | v6 | 2 of 8 | 2 of the 4 `compile_refusals`: `past_funding_interaction`, `UNRESTRICTED_CODE_EXECUTION`, `'funding_rate_interaction' is not a frozen operator ([G p.27])`; plus 1 feasibility refusal (a trend candidate held on an unpriced day, unrelated) |
| P1-REAL-0010 | v7 | 1 of 7 | `feasibility_refusals[0]`: `past_funding_interaction`, `reliance_on_an_unavailable_input`, `the compiled program reads ['funding_rate'], which the evaluator's decision panel does not carry` |
| P1-REAL-0011 | v7 | 2 of 8 | both `compile_refusals`: `past_funding_interaction`, `UNRESTRICTED_CODE_EXECUTION`, `'funding_rate_average' is not a frozen operator ([G p.27])` |

The measured mechanism is the published vocabulary, not a model whim: the prompt's
`available_inputs.readable_fields` is `close, eligible, quote_volume` (C3's `PANEL_FIELDS`, the
same set the pipeline's `READABLE_FIELDS` accepts), while the DSL grammar declares
`funding_rate` (`src/aiquant/search/dsl/types.py`) and the reference library's
`past_funding_sum` reads it - so a source can be written that the compiler accepts and the
evaluator's panel cannot serve. The pipeline refuses that before evaluation
(`reliance_on_an_unavailable_input`), and an invented operator is refused even earlier, at compile
(`UNRESTRICTED_CODE_EXECUTION`). Either way the proposal spends draw budget for nothing.

D154's ruling stands and is not revisited: the **frozen four-family [G p.28] start list stays
published verbatim** in `limits.start_list_families`. The start list is the protocol's declaration;
the panel's vocabulary is the data's limit, and hiding the latter inside the former would conceal
a data limitation and force a gratuitous protocol-text change. What the model lacks is the
*explanation* of the v4 clause "wherever the published `available_inputs` vocabulary can express
them" - the fixed text never says that an input outside that vocabulary makes a family
unexpressible, or that such a draw is refused before evaluation.

### 14.2 The fix

One factual sentence is **inserted** into the fixed text's `available_inputs` paragraph, between
the availability sentence and the `quote_volume` scale sentence. Every existing sentence is
byte-for-byte; nothing is replaced:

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

The sentence is **informative, not prohibitive**:

* it points at the request's own `available_inputs` block, so it carries no field name, no family
  name and no value that could go stale beside the block it accompanies (the v4 design rule);
* "cannot be turned into a variant here" states an expressibility consequence, not an instruction
  not to propose the family; no family is forbidden, and D154's publication is untouched;
* it *explains* the v4 diversity clause ("encouraged wherever the published `available_inputs`
  vocabulary can express them") rather than replacing it - the v4 paragraph is byte-for-byte;
* "refused before evaluation and spends draw budget for nothing" is the machinery's own outcome:
  a source naming an unavailable input is refused by the pipeline's availability screen, and an
  invented operator is refused at compile; both precede evaluation and neither consumes a unique
  evaluation.

### 14.3 Versions (the axes, PD53)

* `LLM_PROPOSER_POLICY_VERSION` **v7 -> `llm-p1-proposer-v8`**: the prompt *text* changed (PD53:
  "a prompt change is a new `proposer_policy_version`, never a silent edit"), with the change list
  in the constant's comment. It reaches every campaign record through the existing
  `proposer.policy_version` -> `proposer_policy_version` field; no record field moves.
* `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`**: the request block's wire shape and
  content did not change. In particular `limits.start_list_families` still publishes the frozen
  four [G p.28] families verbatim, in the same order (D154).
* `LLM_CRITIC_VERSION` **stays `llm-p1-critic-v2`**: no critic text, check or input changed.
* **The grammar/compiler version stays `c2-dsl-1`**: `src/aiquant/search/dsl/` is not edited, and
  the new module pins `COMPILER_VERSION`. Canonical hashes of every existing specification are
  therefore unchanged - no certified fixture can move for this delta.
* Every v7 pin is carried to v8, never weakened: `test_p1_proposal_width.py` (`POLICY_V8`, the
  renamed version-axis test, the v4-nudge byte pin), `test_p1_negation_form.py` (the v7 sentence
  and compiler pins; its version assertion moves to v8), `test_p1_card_either_or.py` (the v6 rule
  and parser pins; its version assertion moves to v8), `test_p1_resilience.py` (the recording,
  campaign-record and dry-run evidence pins), and the new module's pins. The v4 width nudge and
  the v5 scale sentence remain pinned **byte-for-byte**.

### 14.4 Invariants

* **INV-28 the expressibility constraint is stated once, in the fixed text, beside the
  `available_inputs` paragraph.** `SYSTEM_PROMPT` contains the sentence verbatim: the block is the
  closed vocabulary a variant's `source` may read; a family needing an input outside it cannot be
  turned into a variant; a proposal naming such an input, or inventing an operator, is refused
  before evaluation and spends draw budget for nothing. The sentence sits after the availability
  sentence and before the v5 scale sentence.
  (`test_p1_expressibility.py::test_the_fixed_text_states_the_expressibility_constraint`,
  `::test_the_sentence_sits_beside_the_available_inputs_paragraph`.)
* **INV-29 the start-list publication is untouched (D154).**
  `limits.start_list_families` in every rendered request is the frozen four families in the
  [G p.28] order - `trend`, `cross_sectional_momentum`, `reversal_with_cost_limit`,
  `past_funding_interaction` - and `START_LIST_FAMILIES` is the declared copy. The fixed text
  names no family (the worked example's `trend_floor`/`trend_v1` remains the only occurrence of
  the string `trend`), so the list reaches the model only through the request block.
  (`::test_the_start_list_publication_is_untouched`,
  `::test_the_sentence_informs_and_forbids_no_family`.)
* **INV-30 the sentence's claims are the machinery's own.** A source reading the grammar field
  `funding_rate` compiles and is refused by `feasibility_screen` with
  `reliance_on_an_unavailable_input` (availability precedes evaluation); an invented operator
  `funding_rate_average` refuses at compile with `UNRESTRICTED_CODE_EXECUTION` and detail
  `'funding_rate_average' is not a frozen operator ([G p.27])`. The published vocabulary is
  exactly `PANEL_FIELDS` = the pipeline's `READABLE_FIELDS` = `close, eligible, quote_volume`, and
  `funding_rate` is a declared DSL field outside it.
  (`::test_the_sentence_is_factual_about_the_machinery`.)
* **INV-31 the carried text and the version axes.** Policy v8; request schema v2; critic v2;
  compiler `c2-dsl-1`; the [G p.28] text, the v4 nudge, the v5 scale sentence, the v6 either-or
  rule and the v7 negation sentence are byte-for-byte unchanged.
  (`::test_the_carried_text_is_byte_for_byte_unchanged`,
  `::test_the_version_axes_moved_to_v8_and_the_request_did_not`; the earlier modules' pins.)
* **INV-1..INV-27** hold unchanged: determinism, no overwrite, billed-means-recorded, bounded
  attempts, the proposer-side vocabularies, the critic's record discipline and the
  v4/v5/v6/v7 pins.

### 14.5 Failure modes

| Situation | Record | Outcome |
|---|---|---|
| the model still draws the funding family under v8 | the pre-evaluation refusal is recorded: `compile_refusals` (`UNRESTRICTED_CODE_EXECUTION`) or `feasibility_refusals` (`reliance_on_an_unavailable_input`) | the proposal is refused before evaluation, exactly as before - but now against an explicit printed explanation, so the waste is evidence about the model rather than a latent prompt gap |
| the model reads only the published vocabulary | compiles and screens normally | evaluation proceeds through the unchanged machinery |
| a future panel carries funding | the sentence remains true (the vocabulary is the request's block, not a constant) | a panel change is a data/input change; the prompt needs no edit |
| a prompt edit drifts from the sentence (a regression) | the byte pin and the placement pin fail offline | `test_p1_expressibility.py` is the guard |
| someone removes or reorders the start list to "help" the model | the verbatim publication pin fails | D154's ruling is guarded offline |
| the dry run / fake provider | unchanged; the printed prompt hash moves by design (the system message is part of the hash) | policy v8 recorded beside it |

### 14.6 Acceptance-test mapping

| Brief's acceptance test | Test |
|---|---|
| the new sentence is pinned in the fixed text | `tests/unit/search/test_p1_expressibility.py::test_the_fixed_text_states_the_expressibility_constraint` (the sentence byte-for-byte, the closed vocabulary, the pre-evaluation refusal) |
| it sits beside the `available_inputs` paragraph | `::test_the_sentence_sits_beside_the_available_inputs_paragraph` (after the availability sentence, before the v5 scale sentence, the worked example and the sketch) |
| it informs and forbids no family | `::test_the_sentence_informs_and_forbids_no_family` (the consequence phrasing; no prohibition phrasing; no family name added) |
| the start-list publication is untouched (the frozen four, verbatim) | `::test_the_start_list_publication_is_untouched` (`START_LIST_FAMILIES`, `ProposalLimits`, and the rendered `limits.start_list_families`; schema v2) |
| the sentence is factual (the machinery's own codes) | `::test_the_sentence_is_factual_about_the_machinery` (`funding_rate` compiles then refuses `reliance_on_an_unavailable_input`; `funding_rate_average` refuses `UNRESTRICTED_CODE_EXECUTION` with the recorded detail; the published vocabulary is `PANEL_FIELDS`) |
| the carried text (v5/v6/v7 + [G]) is byte-for-byte unchanged | `::test_the_carried_text_is_byte_for_byte_unchanged` (the [G p.28] paragraphs, the v4 nudge, the v5 scale sentence, the v6 either-or rule, the v7 negation sentence, the variant-source paragraph) |
| every current pin moves to v8 without weakening | `::test_the_version_axes_moved_to_v8_and_the_request_did_not`; `test_p1_proposal_width.py::test_the_policy_version_moved_to_v8_and_the_request_schema_did_not`, `::test_the_v4_width_nudge_is_carried_byte_for_byte_into_v8`; `test_p1_negation_form.py::test_the_version_axes_moved_to_v8_and_the_grammar_did_not`; `test_p1_resilience.py::test_the_recording_names_the_reask_policy_version`, `::test_the_campaign_record_carries_the_bumped_policy_version`, `::test_the_dry_run_session_evidence_names_the_policy_and_the_attempts`; `test_p1_card_either_or.py::test_the_response_sketch_and_the_reask_sets_are_unchanged` |
| the request schema and the start list are untouched | the rendered-block pins above plus the committed-tree diff: `src/aiquant/search/proposer/prompt.py`'s `as_mapping` and `PROMPT_SCHEMA_VERSION` do not change |

### 14.7 Escalations

23. **The expressibility sentence is package-authored prompt text.** No [G] page states that a
    start-list family may be unexpressible under a panel; its basis is the recorded evidence
    (P1-REAL-0008..0011), the published `available_inputs` vocabulary, [G p.29]'s "reliance on an
    unavailable input" rejection and D154's ruling. The sentence is recorded here for
    ratification; it has one home (`SYSTEM_PROMPT`), so a controller ruling that phrases it
    differently moves one sentence and one version.
24. **The fix informs; it does not forbid and does not guarantee obedience.** If a v8 live
    campaign still draws `past_funding_interaction`, the pre-evaluation refusal is the honest
    recorded outcome; no retry, sleep, cap change or family removal is commissioned. The brief
    also requires that no family is forbidden and that D154's diversity clause is explained, not
    replaced - both are pinned by test (`::test_the_sentence_informs_and_forbids_no_family`,
    `::test_the_start_list_publication_is_untouched`).
25. **The evidence row for P1-REAL-0008 is weaker than the brief's summary.** The brief says the
    funding family's proposals "also compiled-refused (4 of 8 in each)"; the record's own
    `pipeline_exits` says `compile_refused:DslRefusalError: 4` for the whole campaign, and that
    record predates the per-refusal list, so the funding share is not attributable. P1-REAL-0009's
    record does attribute them: 2 of 8 funding (plus 2 reversal). The feature is unchanged by this
    correction; the design states only what the records show. No record is edited.
26. **`docs/status.md`'s current-policy bullet still names v7.** It is the controller's journal,
    not this package's file; the controller updates it on the merge (the same note §13.7 item 22
    made for its own predecessor). No decision-log entry: `docs/decision_log.md` is outside this
    package's touch set.

## 15. The at-least-one-variant rule (prompt policy v9, 2026-10-17)

### 15.1 The evidence: the fixed text never stated the parser's minimum

P1-REAL-0014 ran round 1 fully and **refused in round 2**:

```
REFUSED: RESPONSE_MALFORMED: hypotheses[3] declares no variants; a hypothesis declares at least one
```

(RC=3; the campaign's completed round was discarded - a separate fix in flight, outside this
package's files.) The record shows a hypothesis with an **empty `variants` list**. The parser's
variant-list branch in `src/aiquant/search/proposer/prompt.py` refuses exactly that shape:

```python
if not variant_rows:
    raise ProposerError(
        f"{where} declares no variants; a hypothesis declares at least one",
        ProposerRefusal.RESPONSE_MALFORMED,
    )
```

`RESPONSE_MALFORMED` is in `REASK_REFUSALS`, so the campaign's bounded policy re-asked - same
prompt, same seed - and the model, never told that a variant is mandatory, returned the same
malformed shape on every attempt. The fixed text said only "Each hypothesis names one family from
the declared start list, **declares its variants**, and carries the seven-field hypothesis card":
it states the existence of a variants list, never its minimum.

This is another live response-shape gap of the same class as the three below:

| Policy | Live refusal | What the fixed text had never stated |
|---|---|---|
| v6 | `CARD_REASON_WITHOUT_NULL` (P1-REAL-0009) | exactly one of `value`/`null_reason` per card field |
| v7 | `UNRESTRICTED_CODE_EXECUTION: unexpected token '-'` (P1-REAL-0008/0009) | the DSL's negation form (no unary minus) |
| v8 | funding-family draws refused before evaluation (P1-REAL-0008..0011) | the `available_inputs` closed vocabulary's consequence |
| **v9** | **`RESPONSE_MALFORMED: ... declares no variants` (P1-REAL-0014)** | **at least one variant per hypothesis** |

Each recording was correct; each gap was in the prompt. The ruling follows D165 exactly: **fix the
prompt, keep the parser strict**. The parser's refusal is the contract, all-or-nothing after the
bounded re-asks; this delta does not soften it.

**Evidence note.** The P1-REAL-0014 record lives under `data/reports/phase1/` (gitignored; not
present in this worktree). The refusal line and RC=3 above are the controller's report of that
record, not re-read here; no record is edited.

### 15.2 The fix

One sentence is **inserted** into the fixed text's hypothesis-card paragraph, immediately after the
seven-field card list and before "Every card field must be present in your response." Every
existing sentence is byte-for-byte; nothing is replaced:

```diff
 Each hypothesis names one family from the declared start list, declares its variants, and
 carries the seven-field hypothesis card:
   what_is_predicted, over_what_horizon, why_the_effect_might_exist, why_it_survives_costs,
   which_population, what_would_refute_it, which_known_factor_could_explain_it.
+Every hypothesis must declare at least one variant in its `variants` list; a hypothesis that
+declares none is refused and re-asked.
 Every card field must be present in your response. ...
```

The sentence is **the machinery's own rule, stated once**:

* it says **at least one** variant and names the response's own key (`variants`), so the model knows
  both the minimum and where it goes; it names no family, field, value or ceiling that could go
  stale beside the request block (the v4 design rule);
* "refused and re-asked" is `parse_response`'s own outcome: the empty list is `RESPONSE_MALFORMED`,
  and that code is in `REASK_REFUSALS` under the unchanged `MAX_PROPOSER_ATTEMPTS` cap. It is not a
  promise of acceptance: after the cap the refusal stands;
* the request block, the response sketch, `parse_response`, the re-ask sets and the cap are
  untouched; the sentence explains the existing contract, it does not change it.

### 15.3 Versions (the axes, PD53)

* `LLM_PROPOSER_POLICY_VERSION` **v8 -> `llm-p1-proposer-v9`**: the prompt *text* changed (PD53:
  "a prompt change is a new `proposer_policy_version`, never a silent edit"), with the change list
  in the constant's comment. It reaches every campaign record through the existing
  `proposer.policy_version` -> `proposer_policy_version` field; no record field moves.
* `PROMPT_SCHEMA_VERSION` **stays `p1-proposal-request-v2`**: the request block's wire shape and
  content did not change. In particular `limits.start_list_families` is untouched (D154).
* `LLM_CRITIC_VERSION` **stays `llm-p1-critic-v2`**: no critic text, check or input changed.
* **The grammar/compiler version stays `c2-dsl-1`**: `src/aiquant/search/dsl/` is not edited.
  Canonical hashes of every existing specification are therefore unchanged - no certified fixture
  can move for this delta.
* Every v8 pin is carried to v9, never weakened: `test_p1_proposal_width.py` (`POLICY_V9`, the
  renamed version-axis test, the v4-nudge byte pin), `test_p1_negation_form.py` (the v7 sentence
  and compiler pins; its version assertion moves to v9), `test_p1_card_either_or.py` (the v6 rule
  and parser pins; its version assertion moves to v9), `test_p1_expressibility.py` (the v8
  sentence, the start-list publication and the request-shape pins; its version assertion moves to
  v9), `test_p1_resilience.py` (the recording, campaign-record and dry-run evidence pins), and the
  new module's pins. The v4 width nudge, the v5 scale sentence and the v8 expressibility sentence
  remain pinned **byte-for-byte**.

### 15.4 Invariants

* **INV-32 the at-least-one-variant rule is stated once, in the fixed text.**
  `SYSTEM_PROMPT` contains the sentence verbatim: every hypothesis must declare at least one
  variant in its `variants` list, and a hypothesis that declares none is refused and re-asked. It
  sits after the seven-field card list and before "Every card field must be present in your
  response.".
  (`test_p1_at_least_one_variant.py::test_the_fixed_text_states_the_at_least_one_variant_rule`,
  `::test_the_sentence_sits_beside_the_variant_declaration`.)
* **INV-33 the parser is unchanged.** An empty `variants` list still raises
  `ProposerError(RESPONSE_MALFORMED)` with the exact detail
  `hypotheses[<i>] declares no variants; a hypothesis declares at least one`, and the response
  sketch still declares `"variants": [{...}]`.
  (`::test_the_parser_refuses_an_empty_variant_list_with_the_same_code_and_message`,
  `::test_the_response_sketch_and_the_reask_sets_are_unchanged`.)
* **INV-34 the empty-variant shape is re-asked within the unchanged policy.** `RESPONSE_MALFORMED`
  is in `REASK_REFUSALS`, `MAX_PROPOSER_ATTEMPTS` is 3; a stub returning the empty-variant shape
  twice and then a valid response yields proposals, three recorded calls with attempt indexes
  `[1, 2, 3]`, refusal codes `[RESPONSE_MALFORMED, RESPONSE_MALFORMED, None]` and
  `reattempts == 2`.
  (`::test_an_empty_variant_shape_twice_then_a_valid_response_is_accepted`.)
* **INV-35 the carried text and the version axes.** Policy v9; request schema v2; critic v2;
  compiler `c2-dsl-1`; the [G p.28] text, the v4 nudge, the v5 scale sentence, the v6 either-or
  rule, the v7 negation sentence and the v8 expressibility sentence are byte-for-byte unchanged.
  (`::test_the_carried_text_is_byte_for_byte_unchanged`,
  `::test_the_version_axes_moved_to_v9_and_the_request_did_not`; the earlier modules' pins.)
* **INV-1..INV-31** hold unchanged: determinism, no overwrite, billed-means-recorded, bounded
  attempts, the proposer-side vocabularies, the critic's record discipline and the v4-v8 pins.

### 15.5 Failure modes

| Situation | Record | Outcome |
|---|---|---|
| the model returns a hypothesis with no variants under v9 | `RESPONSE_MALFORMED` is recorded on the attempt; the shape is re-asked to the cap | the refusal stands at the cap if every attempt repeats - exactly as before, but now against an explicit printed rule showing the gap is the model's, not the prompt's |
| the model declares one or more variants | the response parses normally | evaluation proceeds through the unchanged machinery |
| a prompt edit drifts from the sentence (a regression) | the byte pin and the placement pin fail offline | `test_p1_at_least_one_variant.py` is the guard |
| someone "fixes" the refusal by accepting `[]` | the parser-refusal pin fails offline | the recording stays literal (D165) |
| someone widens `REASK_REFUSALS` or the cap to hide the shape | `test_p1_resilience.py`'s set/cap pins fail offline | the re-ask policy is unchanged |
| the dry run / fake provider | unchanged; the printed prompt hash moves by design (the system message is part of the hash) | policy v9 recorded beside it |

### 15.6 Acceptance-test mapping

| Brief's acceptance test | Test |
|---|---|
| the new sentence is pinned in the fixed text | `tests/unit/search/test_p1_at_least_one_variant.py::test_the_fixed_text_states_the_at_least_one_variant_rule` (the sentence byte-for-byte; "at least one variant"; "refused and re-asked"; stated once) |
| it sits where the variants are declared | `::test_the_sentence_sits_beside_the_variant_declaration` (after the card list, before "Every card field must be present", the example and the sketch) |
| the parser still refuses an empty variant list with the same code/message | `::test_the_parser_refuses_an_empty_variant_list_with_the_same_code_and_message` (`RESPONSE_MALFORMED`; the exact `hypotheses[0] declares no variants; a hypothesis declares at least one` detail) |
| the empty-variant shape twice then a valid response is accepted with `reattempts == 2` | `::test_an_empty_variant_shape_twice_then_a_valid_response_is_accepted` (three recorded calls, `attempt_index` 1/2/3, refusal codes `RESPONSE_MALFORMED`/`RESPONSE_MALFORMED`/`None`, same prompt and seed, `reattempts == 2`) |
| the response sketch and the re-ask sets are untouched | `::test_the_response_sketch_and_the_reask_sets_are_unchanged` (the sketch; `REASK_REFUSALS` exactly; `MAX_PROPOSER_ATTEMPTS == 3`) |
| the carried text (v4-v8 + [G]) is byte-for-byte unchanged | `::test_the_carried_text_is_byte_for_byte_unchanged` (the [G p.28] paragraphs, the v4 nudge, the v5 scale sentence, the v6 either-or rule, the v7 negation sentence, the v8 expressibility sentence) |
| every current pin moves to v9 without weakening | `::test_the_version_axes_moved_to_v9_and_the_request_did_not`; `test_p1_proposal_width.py::test_the_policy_version_moved_to_v9_and_the_request_schema_did_not`, `::test_the_v4_width_nudge_is_carried_byte_for_byte_into_v9`; `test_p1_negation_form.py::test_the_version_axes_moved_to_v9_and_the_grammar_did_not`; `test_p1_expressibility.py::test_the_version_axes_moved_to_v9_and_the_request_did_not`; `test_p1_resilience.py::test_the_recording_names_the_reask_policy_version`, `::test_the_campaign_record_carries_the_bumped_policy_version`, `::test_the_dry_run_session_evidence_names_the_policy_and_the_attempts`; `test_p1_card_either_or.py::test_the_response_sketch_and_the_reask_sets_are_unchanged` |
| the request schema and the start list are untouched | the rendered-block pins in `test_p1_expressibility.py::test_the_start_list_publication_is_untouched`, `::test_the_request_block_shape_is_untouched`, and the committed-tree diff: `prompt.py`'s `as_mapping` and `PROMPT_SCHEMA_VERSION` do not change |

### 15.7 Escalations

27. **The at-least-one sentence is package-authored prompt text.** [G p.28] states "at most five
    declared variants each" and no minimum; the minimum is the frozen response contract's own
    invariant (`parse_response`'s empty-list refusal, present since the initial P1 build), and the
    sentence merely states it to the model. It is recorded here for ratification; it has one home
    (`SYSTEM_PROMPT`), so a controller ruling that phrases it differently moves one sentence and
    one version.
28. **The fix informs; it does not guarantee obedience.** If a v9 live campaign returns an empty
    `variants` list, the recorded `RESPONSE_MALFORMED` refusal after the bounded re-asks is the
    honest outcome; no retry, sleep, cap change, parser relaxation or family removal is
    commissioned.
29. **The discarded completed round is a separate fix in flight.** P1-REAL-0014's round-1 work was
    discarded by the campaign path; the fix belongs to `src/aiquant/phase1/campaign.py` and
    `src/aiquant/campaigns/**`, which another agent owns. This package changes no campaign path and
    claims no credit for that fix.
30. **`docs/status.md`'s current-policy bullet still names v8.** It is the controller's journal,
    not this package's file; the controller updates it on the merge (the same note §14.7 item 26
    made for its own predecessor). No decision-log entry: `docs/decision_log.md` is outside this
    package's touch set; the controller records the D-number.
31. **The P1-REAL-0014 record is not present in this worktree.** `data/` is gitignored and absent;
    the refusal line and RC=3 are the controller's report. The offline reproduction in this
    package uses the parser directly (an empty `variants` list yields the same code and message),
    so no test reads `data/`.

## 16. The declared-symbol converse rule (prompt policy v10, 2026-10-17)

### 16.1 The evidence: the fixed text states only one direction

Two real campaigns record the same failure class, `evaluation_failed:EvaluationInputError`:

| Campaign | Attempt | Family | Symbol the source read | The declared table |
|---|---|---|---|---|
| P1-REAL-0015 | `P1-REAL-0015-A0008` | `past_funding_interaction` | `funding_rate_30d` | does not declare it |
| P1-REAL-0017 | `P1-REAL-0017-A0008` | `past_funding_interaction` | `funding_rate_lag` | does not declare it |

The recorded details are byte-identical apart from the symbol (P1-REAL-0015's, quoted from
`data/reports/phase1/P1-REAL-0015/record.json`, read read-only in the repository of record):

```
the compiled program reads the declared parameter(s) ['funding_rate_30d'], which this evaluation
does not declare; the funding cap has to be declared before evaluation ([G p.27]) and is never
read from the panel, defaulted or invented
```

The refusal is correct and is the D155 binding guard
(`src/aiquant/search/eval/evaluate.py::_declared_parameters_of`): a bare name outside the declared
field table is a parameter symbol (the parse-stage `parameter_symbols` reading), the declaration is
the only source of its value, and an undeclared one refuses typed - never read from the panel,
defaulted or invented ([G p.27]: "The funding cap has to be declared before evaluation"). The
draw is wasted: the model wrote the symbol it meant and did not declare it.

The fixed text's `declared_parameters` paragraph states only one direction:

> "`declared_parameters` carries the variant's tunable symbols and nothing else, each as [symbol,
> value] with an exact numeric value ...; the symbol is one the variant's `source` uses."

It says what a declared symbol must be (one the source uses); it never says the **converse** -
that every symbol the source reads, outside the declared readable fields and the frozen operator
set, **must** be declared. The model could read "the symbol is one the source uses" as a
permission, not a total. This is the same class as v6-v9 (a prompt gap the recording correctly
refused) and the ruling is D165's: **fix the prompt, keep the recording literal**.

**Evidence note.** The two records live under `data/reports/phase1/` (gitignored; not present in
this worktree). They were read read-only in the repository of record for this design note; no
record is edited, and no test reads `data/`. The evaluated failure is reproduced offline below on
the C3 fixture world.

### 16.2 The fix

One sentence is **inserted** into the `declared_parameters` paragraph, immediately after the
one-directional sentence it completes and before "The block keys ... are never declared
parameters". Every existing sentence is byte-for-byte; nothing is replaced:

```diff
 `declared_parameters` carries the variant's tunable symbols and nothing else, each as [symbol,
 value] with an exact numeric value (a JSON number like 0.01, or a decimal string like "0.01");
-the symbol is one the variant's `source` uses. The block keys ...
+the symbol is one the variant's `source` uses. Every symbol a `source` reads that is not a
+declared readable field or a frozen operator must appear in `declared_parameters` with an exact
+numeric value; a variant whose `source` reads an undeclared symbol is refused before or at
+evaluation, never defaulted or read from the panel. The block keys ...
```

The exact sentence, byte-for-byte as `SYSTEM_PROMPT` carries it:

```
Every symbol a `source` reads that is not a declared readable field or a frozen operator must
appear in `declared_parameters` with an exact numeric value; a variant whose `source` reads an
undeclared symbol is refused before or at evaluation, never defaulted or read from the panel.
```

The sentence is **the binding guard's own rule, stated once**:

* it names the two exempt classes with the request's own vocabulary - a **declared readable
  field** (`available_inputs.readable_fields`) and a **frozen operator** - and nothing else that
  could go stale (no family, field name, value or ceiling is baked in; the v4 design rule);
* "must appear in `declared_parameters` with an exact numeric value" is the response contract's own
  rule (`variant_from_mapping`: `[symbol, value]`, exact rational, no structures, no booleans);
* "refused before or at evaluation" is `evaluate_trial`'s own outcome: the pipeline's availability
  screen refuses an unavailable field/operator **before** evaluation, and the binding guard refuses
  an undeclared symbol **at** evaluation input binding, before any walk computes. It is not a
  promise of acceptance;
* "never defaulted or read from the panel" is the guard's own detail. A future guard that
  defaulted, invented or panel-read the symbol would contradict the printed rule as well as the
  tests;
* the request block, the response sketch, `parse_response`, the re-ask sets and the cap are
  untouched; the sentence explains the existing contract, it does not change it.

### 16.3 Data contracts

* **No record-shape change.** `proposer_policy_version` is the existing PD53 field; this delta
  moves its value to `llm-p1-proposer-v10` and adds no key. `evaluation_failures[].code` stays
  `EvaluationInputError` and its `detail` is unchanged - the two records' bytes stand.
* **No wire-shape change.** `PROMPT_SCHEMA_VERSION` stays `p1-proposal-request-v2`; the request
  block's keys and values are untouched.
* **No parser/compiler/binding change.** `parse_response`, `variant_from_mapping`,
  `_declared_parameters_of`, the DSL grammar and `COMPILER_VERSION` (`c2-dsl-1`) are untouched, so
  no canonical hash, certified digest or fixture moves.
* **Units.** The sentence carries no numeric value or threshold; "exact numeric value" restates
  the response contract, not a new calibration. Nothing requires a `specs/calibration_spec.yaml`
  default.

### 16.4 Invariants

* **INV-36 the declared-symbol converse rule is stated once, in the fixed text.**
  `SYSTEM_PROMPT` contains the sentence verbatim, exactly once.
  (`test_p1_declared_symbols.py::test_the_fixed_text_states_the_undeclared_symbol_rule`.)
* **INV-37 the sentence sits beside the `declared_parameters` paragraph.** It follows the
  one-directional sentence ("...; the symbol is one the variant's `source` uses.") and precedes
  "The block keys ...", the worked example and the answer sketch.
  (`::test_the_sentence_completes_the_declared_parameters_rule`.)
* **INV-38 the binding guard is unchanged and literal.** A compiled program reading an undeclared
  symbol raises `EvaluationInputError` with the exact recorded detail naming the symbol;
  `funding_rate_30d` and `funding_rate_lag` are not panel fields, and a declaration of another
  name does not excuse the symbol.
  (`::test_the_binding_guard_refuses_an_undeclared_symbol_with_the_recorded_message`; the D155
  module `test_c3_declared_parameters.py::test_an_undeclared_symbol_refuses_typed_never_as_a_panel_lookup`
  stays green unchanged.)
* **INV-39 the full path works both ways.** A variant parsed from a model response whose `source`
  reads `funding_rate_30d` and whose `declared_parameters` carries it compiles and evaluates on the
  C3 fixture world; the same source with an empty declaration compiles to the same canonical hash
  and refuses at the walk with `EvaluationInputError`.
  (`::test_a_declared_symbol_evaluates_and_the_undeclared_one_refuses`.)
* **INV-40 the carried text and the version axes.** Policy v10; request schema v2; critic v2;
  compiler `c2-dsl-1`; the [G p.28] text, the v4 nudge, the v5 scale sentence, the v6 either-or
  rule, the v7 negation sentence, the v8 expressibility sentence and the v9 at-least-one-variant
  sentence are byte-for-byte unchanged; the response sketch, `REASK_REFUSALS` and
  `MAX_PROPOSER_ATTEMPTS` are unchanged.
  (`::test_the_carried_text_is_byte_for_byte_unchanged`,
  `::test_the_version_axes_moved_to_v10_and_the_request_did_not`; the earlier modules' pins.)
* **INV-1..INV-35** hold unchanged: determinism, no overwrite, billed-means-recorded, bounded
  attempts, the proposer-side vocabularies, the critic's record discipline and the v4-v9 pins.

### 16.5 Failure modes

| Situation | Record | Outcome |
|---|---|---|
| the model's source reads an undeclared symbol under v10 | the attempt reaches evaluation; `evaluation_failed:EvaluationInputError` is recorded with the recorded detail | the evaluation refuses at the walk - exactly as before, but now against an explicit printed rule showing the gap is the model's, not the prompt's |
| the model declares every symbol its source reads | the response parses, compiles and evaluates | evaluation proceeds through the unchanged machinery |
| a prompt edit drifts from the sentence (a regression) | the byte pin and the placement pin fail offline | `test_p1_declared_symbols.py` is the guard |
| someone "fixes" the refusal by defaulting, inventing or panel-reading the symbol | the exact-detail and full-path pins fail offline | the recording stays literal (D165/D155) |
| someone widens `REASK_REFUSALS` or the cap | `test_p1_resilience.py`'s set/cap pins fail offline | the re-ask policy is unchanged (`EvaluationInputError` was never re-askable) |
| the dry run / fake provider | unchanged; the printed prompt hash moves by design (the system message is part of the hash) | policy v10 recorded beside it |

### 16.6 Acceptance-test mapping

| Brief's acceptance test | Test |
|---|---|
| the new sentence is pinned in the fixed text | `tests/unit/search/test_p1_declared_symbols.py::test_the_fixed_text_states_the_undeclared_symbol_rule` (the sentence byte-for-byte; the two exempt classes; the exact-value clause; stated once) |
| it sits next to the `declared_parameters` paragraph | `::test_the_sentence_completes_the_declared_parameters_rule` (after the one-directional sentence, before the block-keys sentence, the example and the sketch) |
| the binding guard still refuses an undeclared symbol with the same code/message | `::test_the_binding_guard_refuses_an_undeclared_symbol_with_the_recorded_message` (P1-REAL-0015's exact detail; P1-REAL-0017's symbol; a different declaration does not excuse; no panel field by that name); D155's `test_c3_declared_parameters.py::test_an_undeclared_symbol_refuses_typed_never_as_a_panel_lookup` reused unchanged - no gap was real there, so it is not extended |
| a variant with its declaration compiles and evaluates on the fixture world; without it, refuses at the walk with `EvaluationInputError` | `::test_a_declared_symbol_evaluates_and_the_undeclared_one_refuses` (parse -> compile -> `evaluate_trial`; the same canonical hash both ways; the declaration changes the outcome, not the text) |
| every current pin moves to v10 without weakening | `::test_the_version_axes_moved_to_v10_and_the_request_did_not`; `test_p1_proposal_width.py::test_the_policy_version_moved_to_v10_and_the_request_schema_did_not`, `::test_the_v4_width_nudge_is_carried_byte_for_byte_into_v10`; `test_p1_negation_form.py::test_the_version_axes_moved_to_v10_and_the_grammar_did_not`; `test_p1_expressibility.py::test_the_version_axes_moved_to_v10_and_the_request_did_not`; `test_p1_at_least_one_variant.py::test_the_version_axes_moved_to_v10_and_the_request_did_not`; `test_p1_resilience.py::test_the_recording_names_the_reask_policy_version`, `::test_the_campaign_record_carries_the_bumped_policy_version`, `::test_the_dry_run_session_evidence_names_the_policy_and_the_attempts`; `test_p1_card_either_or.py::test_the_response_sketch_and_the_reask_sets_are_unchanged` |
| the request schema, the start list and the re-ask sets are untouched | the rendered-block pins in `test_p1_expressibility.py::test_the_start_list_publication_is_untouched`, `::test_the_request_block_shape_is_untouched`, `test_p1_declared_symbols.py::test_the_response_sketch_and_the_reask_sets_are_unchanged`, and the committed-tree diff: `prompt.py`'s `as_mapping`, `PROMPT_SCHEMA_VERSION`, `REASK_REFUSALS` and `MAX_PROPOSER_ATTEMPTS` do not change |

### 16.7 Escalations

32. **The converse sentence is package-authored prompt text.** [G p.27] states "The funding cap
    has to be declared before evaluation"; the converse - every symbol read must be declared - is
    the D155 binding guard's own invariant, present since the binding fix. The sentence merely
    states it to the model. It is recorded here for ratification; it has one home
    (`SYSTEM_PROMPT`), so a controller ruling that phrases it differently moves one sentence and
    one version.
33. **The fix informs; it does not guarantee obedience.** If a v10 live campaign reads an
    undeclared symbol, the recorded `evaluation_failed:EvaluationInputError` after the attempt is
    the honest outcome; no retry, sleep, cap change, default, panel read or guard relaxation is
    commissioned (`EvaluationInputError` is not in `REASK_REFUSALS` and stays there).
34. **The records are v9 evidence and are not rewritten.** Both failures were recorded under
    `llm-p1-proposer-v9`; this delta changes no record byte. The records are read read-only in the
    repository of record; `data/` is gitignored and absent from this worktree, and no test reads
    it.
35. **`docs/status.md`'s current-policy bullet still names v9.** It is the controller's journal,
    not this package's file; the controller updates it on the merge (the same note §15.7 item 30
    made for its own predecessor). No decision-log entry: `docs/decision_log.md` is outside this
    package's touch set; the controller records the D-number.

## 17. The windowed-field form and the closed operator set (prompt policy v11, 2026-10-17)

### 17.1 The evidence: three compile refusals of six proposals

P1-REAL-0022's re-run is the first campaign whose request publishes the widened funding
vocabulary (`funding_rate`, `ret_1d`, `past_funding_sum`, `volatility`). It recorded three
compile refusals in round 1:

| Attempt | Family | Refusal code | Recorded detail |
|---|---|---|---|
| `P1-REAL-0022-A0004` | `cross_sectional_momentum` | `UNRESTRICTED_CODE_EXECUTION` | `'sum' is not a frozen operator ([G p.27])` |
| `P1-REAL-0022-A0005` | `reversal_with_cost_limit` | `UNRESTRICTED_CODE_EXECUTION` | `'sum' is not a frozen operator ([G p.27])` |
| `P1-REAL-0022-A0006` | `past_funding_interaction` | `WINDOW_UNIT_NOT_EXPLICIT` | `past_funding_sum is a field carrying a trailing window (R13); write past_funding_sum(days=<n>) so the window is explicit` |

The refusals are correct: `sum` is not in `grammar.FROZEN_OPERATORS`, and `past_funding_sum` is a
`WINDOWED_FIELDS` member whose window must be explicit (`check_structure`, R13). The draw is
wasted all the same: the fixed text never taught either rule. `available_inputs` publishes the
field **names** and the window grid, not a calling convention and not the operator tuple.

### 17.2 What changed, and what did not

The system prompt's text changed; **nothing else did**. One paragraph is inserted after the
`quote_volume` scale sentence and before the `declared_windows_days` paragraph. It states the
calling convention of the two windowed fields (each read only with an explicit grid day count; a
bare mention is refused before evaluation) and enumerates the frozen operator set, naming
`past_funding_sum(days=<n>)` the only summing primitive. The request block stays schema v2; the
response sketch, the parser and its refusals, `REASK_REFUSALS`, `MAX_PROPOSER_ATTEMPTS`, the
grammar, the compiler (`c2-dsl-1`), the binding guard, the critic checks, the pipeline, the runner
and the campaign record are untouched. The [G p.28] paragraphs and the v4-v10 sentences are
carried byte-for-byte.

### 17.3 The exact change

```diff
 `quote_volume` is a per-day USD-notional measure (order 10^6 to 10^9 on this panel): ...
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

### 17.4 The version axes

`LLM_PROPOSER_POLICY_VERSION` moves `llm-p1-proposer-v10` -> `llm-p1-proposer-v11` (PD53). The
request schema (`p1-proposal-request-v2`), the critic (`llm-p1-critic-v2`) and the compiler
(`c2-dsl-1`) do not move.

### 17.5 The factual claims, and their sources

* `past_funding_sum(days=w)` sums `funding_rate` over the last w completed days;
  `volatility(days=w)` is the sample standard deviation of `ret_1d` - `eval/library.py`'s
  `_window_rows` (the same operations in the same order).
* The operator set is `grammar.FROZEN_OPERATORS`; `momentum` is `OPERATOR_ALIASES`' alias for
  `delta`; the windowed fields are `grammar.WINDOWED_FIELDS`.
* A bare windowed field refuses `WINDOW_UNIT_NOT_EXPLICIT`; `sum(...)` refuses
  `UNRESTRICTED_CODE_EXECUTION` - `grammar.check_structure`, re-derived by the new test module.

### 17.6 The tests

`tests/unit/search/test_p1_windowed_field_form.py` (new) pins the paragraph byte-for-byte, its
placement, both machinery claims through `compile_source`, the operator tuple identity, the
carried text and the version axes. The seven existing policy test modules move their current-pin
from v10 to v11. Nothing is skipped or weakened.

### 17.7 What the search now expects

A v11 campaign's funding proposals are written in the grammar's own form, so a refusal is evidence
about the model's obedience, not about a printed-rule gap. No retry, default, window guess or
grammar relaxation is commissioned; `WINDOW_UNIT_NOT_EXPLICIT` and
`UNRESTRICTED_CODE_EXECUTION` stay hard compile refusals.

### 17.8 Escalations

36. **The paragraph is package-authored prompt text.** The calling convention is R13's and
    `check_structure`'s; the operator tuple is `FROZEN_OPERATORS`. The paragraph states the
    machinery's own rules to the model; it is recorded here for ratification and has one home
    (`SYSTEM_PROMPT`).
37. **The fix informs; it does not guarantee obedience.** A v11 campaign that still writes a bare
    windowed field or an invented operator records the same honest refusal; no guard changes.
38. **P1-REAL-0022's record is v10 evidence and is not rewritten.** The record (`71c91612…`) was
    drawn under `llm-p1-proposer-v10`; this delta changes no record byte. `data/` is gitignored
    and no test reads it.
39. **`docs/status.md` is the controller's journal** and is updated on the merge; the decision-log
    row is the controller's (D178).


## 18. The rolling operators' calling conventions (prompt policy v12, 2026-10-18)

### 18.1 The evidence: ten refusals of one shape

P1-REAL-0026's compile refusals (`record.json`, `compile_refusals[]`) are ten rows, all
`UNRESTRICTED_CODE_EXECUTION` with the detail `lag needs a non-negative integer shift, got None`:
`A0005`-`A0012` and `A0015`-`A0016`, spanning cross_sectional_momentum, reversal_with_cost_limit and
past_funding_interaction. The recorded source of `A0005` (the registry's `trial_specification`
row, the first campaign recorded live) is:

```
score: rank(lag(close, days=2) / lag(close, days=30) - 1)
```

`lag_shift` reads the keyword `n` (or positional index 1); `days=2` is a declared keyword of the
rolling *operators*, but `lag` takes `n`. The model generalized v11's windowed-field convention
across the operator set. The refusal is correct; the draw is wasted ten times in one campaign.

### 18.2 What changed, and what did not

One sentence after the v11 operator-set paragraph states the four rolling signatures
(`lag` with `n=`; `trailing_mean`/`trailing_sd`/`delta` with `days=`), and the refusal consequence.
`LLM_PROPOSER_POLICY_VERSION` v11 -> v12. The request schema stays v2, the critic stays v3, the
compiler `c2-dsl-1`, and the grammar, compiler, binding guard, response sketch and re-ask sets are
untouched.

### 18.3 The tests

`tests/unit/search/test_p1_lag_signature.py`: the sentence pin, its placement, the machinery facts
through `compile_source`, the carried v11 sentence and the version axes. The eight policy test
modules move their current-pin from v11 to v12. Nothing is skipped or weakened.

### 18.4 What the search expects

A v12 campaign's momentum-shaped variants are written `lag(x, n=<int>)`; a refusal of that shape is
then evidence about the model's obedience, not a printed-rule gap. No grammar change, no retry, no
default.

### 18.5 Escalations

40. The sentence is package-authored prompt text stating `grammar.check_structure`'s own rule; it
    is recorded here for ratification and has one home (`SYSTEM_PROMPT`).
41. P1-REAL-0026's record is v11 evidence and is not rewritten; `data/` stays gitignored.
42. The decision-log row is the controller's (D186).

## 19. The gross-limit literal rule (prompt policy v13, 2026-10-18)

### 19.1 The evidence: sixteen refusals of one shape

P1-REAL-0027's `compile_refusals[]` are sixteen rows, all `UNRESTRICTED_CODE_EXECUTION` with the
detail `gross_limit must be a decimal literal, got 'cap'`. The recorded source of `A0001` (registry
`trial_specification`) declares `cap: 49/50` and writes `gross_limit: cap`; `_check_declaration`
refuses a symbol in any block key (C2's reading; `specs/c2_design.md` FR-6). The refusal is
correct; the draw is wasted sixteen times in one campaign, and the campaign evaluated nothing.

### 19.2 What changed, and what did not

One sentence after the v12 rolling-signatures sentence states the literal rule and where a tunable
belongs (the mask or the score). `LLM_PROPOSER_POLICY_VERSION` v12 -> v13. The request schema,
critic, compiler version and every declaration-position refusal are untouched.

### 19.3 The tests

`tests/unit/search/test_p1_gross_limit_literal.py`: the sentence pin, placement, the machinery facts
through `compile_source`, the carried v12 sentence and the version axes. The nine policy test
modules move their current-pin from v12 to v13.

### 19.4 What the search expects

A v13 campaign writes `gross_limit: 0.98` (or another literal) and declares its tunables in the
mask/score; a symbol there is then evidence about the model's obedience, not a printed-rule gap.

### 19.5 Escalations

43. The sentence states `_check_declaration`'s own rule; recorded here for ratification.
44. P1-REAL-0027's record is v12 evidence and is not rewritten.
45. The decision-log rows are the controller's (D186 for v12, D187 for 0027 and v13).

## 20. The expression-depth limit (prompt policy v14, 2026-10-18)

### 20.1 The evidence: fourteen depth refusals

P1-REAL-0028's `compile_refusals[]` carry fourteen `EXPRESSION_DEPTH_EXCEEDED` rows (depth 5 or 6 >
4). The recorded details name the paths, e.g. `depth 5 > 4 along AND -> == -> sign ->
trailing_mean -> ret_1d` and `depth 5 > 4 along rank -> / -> * -> trailing_mean -> quote_volume`.
Depth is `_path_depth` = the number of nodes on a root-to-leaf path, leaf included; the frozen
spec (`search.expression_depth_max`) fixes 4. The fixed text never stated the value or the rule.

### 20.2 What changed, and what did not

One sentence after the v13 gross-limit sentence states the limit, the counting rule, two boundary
examples (depth 3 / depth 4 compile; the depth-5 mask path refuses) and the rewrite guidance.
`LLM_PROPOSER_POLICY_VERSION` v13 -> v14. The compiler, its limit check and the request schema are
untouched.

### 20.3 The tests

`tests/unit/search/test_p1_expression_depth.py`: the sentence pin, the spec-tie (the stated number
equals `load_limits().expression_depth_max`), placement, the machinery facts through
`compile_source`, the carried v13 sentence and the version axes. Ten policy modules move their
current-pin v13 -> v14.

### 20.4 Escalations

46. The sentence states `_max_depth`'s rule and the frozen spec's value; recorded here for
    ratification. A test ties the number to the spec.
47. P1-REAL-0028's record is v13 evidence and is not rewritten.
48. The decision-log rows are the controller's (D189 for 0028, D190 for v14).

## 21. The exact-surd boundary (prompt policy v15, 2026-10-18)

### 21.1 The evidence: three arithmetic-on-a-surd failures

P1-REAL-0029's `evaluation_failures[]` are three rows, all `ValueError` with the detail
`arithmetic on an exact surd is not used by the reference library`: `A0004`-`A0006`, all
cross_sectional_momentum, sources of the shape `trailing_mean(ret_1d, days=7) / volatility(days=7)`.
The library's exact representation (`ExactRoot`) is orderable after D193 and deliberately not
arithmetically combinable; the fixed text said neither.

### 21.2 What changed, and what did not

One sentence after the v14 depth sentence states the boundary (rank/compare allowed; arithmetic
refused; rank the raw series instead). `LLM_PROPOSER_POLICY_VERSION` v14 -> v15. The library,
its ordering semantics and its arithmetic refusal are untouched.

### 21.3 The tests

`tests/unit/search/test_p1_surd_boundary.py`: the sentence pin, placement, the two machinery facts
(a surd rank evaluates; the division refuses with the recorded message), the carried v14 sentence
and the version axes. Eleven policy modules move their current-pin v14 -> v15.

### 21.4 What the search expects

Risk-scaled variants re-enter as ranks of raw series or ratio-free scores; a written division by a
surd is then evidence about obedience, not a printed-rule gap. The ordering fix (D193) is what makes
`rank(volatility)` and `rank(zscore)` valid; the arithmetic refusal is the boundary.

### 21.5 Escalations

49. The sentence states the library's own boundary; recorded here for ratification.
50. P1-REAL-0029's record is v14 evidence and is not rewritten.
51. The decision-log rows are the controller's (D193 for the ordering fix, D194 for v15).

## 22. The operand-type rule (prompt policy v16, 2026-10-18)

### 22.1 The evidence: two type refusals

P1-REAL-0032's `compile_refusals[]` are two rows, both `TYPE_INCOMPATIBLE_ADDITIVE` with the
detail `- requires identical operand types (T2): return vs dimensionless_score` (`A0015`-`A0016`,
past_funding_interaction). The type system's rule (T2/T3, `types.check_node`) is unchanged and
correct; the fixed text never stated it.

### 22.2 What changed, and what did not

One sentence after the v15 surd sentence states the same-unit rule (return with return; a funding
rate with neither; rank/zscore/sign scores with scores) and the rank-each-side rewrite.
`LLM_PROPOSER_POLICY_VERSION` v15 -> v16. The compiler and its type walk are untouched.

### 22.3 The tests

`tests/unit/search/test_p1_operand_types.py`: the sentence pin, placement, the machinery facts
(the two refusals and the two allowed forms), the carried v15 sentence and the version axes.
Twelve policy modules move their current-pin v15 -> v16.

### 22.4 What the search expects

Funding-return combinations re-enter as `rank(...) - rank(...)`; a raw rate-minus-return is then
evidence about obedience, not a printed-rule gap.

### 22.5 Escalations

52. The sentence states `types.check_node`'s own rule; recorded here for ratification.
53. P1-REAL-0032's record is v15 evidence and is not rewritten.
54. The decision-log rows are the controller's (D200 for 0032, D201 for v16).

## 23. The PD52 neighborhood budget (prompt policy v17, 2026-10-18)

### 23.1 The evidence: a 9-slot neighborhood at the end of a campaign

P1-REAL-0035 (0 registry rows) ran 13 evaluations, the cost screens and all neighborhood batches,
then refused with `CAMPAIGN_COUNT_MISMATCH: the neighborhood declares 9 slots, above PD52's cap 8`.
The construction (`screen.neighborhood_slots`) is deterministic: each declared interior window
contributes its two grid neighbours, each parameter two exact steps, plus one universe variant. Two
windows (7, 30) and two parameters therefore construct 9. The model could not know the budget.

### 23.2 What changed, and what did not

One sentence after the v16 operand-type sentence states the construction and the maxima.
`LLM_PROPOSER_POLICY_VERSION` v16 -> v17. The construction, the cap and the late count check are
untouched.

### 23.3 The tests

`tests/unit/search/test_p1_neighborhood_budget.py`: the sentence pin, the spec-tie, the
construction counts (9 and 7), the carried v16 sentence and the axes.

### 23.4 What the search expects

Candidates declare at most 3 windows with no parameters, 2 with one, 1 with two. Once the
admission-time refusal lands (D204's fix), an oversized declaration costs one candidate, not the
campaign.

### 23.5 Escalations

55. The sentence states `neighborhood_slots`' own arithmetic; recorded here for ratification.
56. P1-REAL-0035 is an infrastructure event, not a search draw; its id is reusable.
57. The decision-log rows are the controller's (D204 for 0035/D205 for v17).
