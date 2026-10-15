# LPR — live-proposer resilience: the bounded re-ask policy and the `declared_parameters` prompt fix

Status: **design, 2026-10-16.** Authority: the controller's live-proposer resilience package brief
(2026-10-16) and the first live smoke call's own evidence (below); PD53 (`docs/plan_phase1.md`);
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
| `PROPOSAL_LIMIT_EXCEEDED`, `VARIANT_LIMIT_EXCEEDED` | the response broke a *frozen ceiling*; the brief scopes the policy to `RESPONSE_MALFORMED`/`CARD_*`, and re-asking a deliberate ceiling breach would spend against a refusal the response chose |
| `PROMPT_*`, `CAMPAIGN_SCOPE_*`, `SPEC_MISMATCH`, `CRITIC_CHECK_*` | pre-call or configuration boundaries: no model call happened (or the refusal is not about the model's output) |
| any other code | not in the declared set; a re-ask requires an explicit policy decision |

This scope is a deliberate reading of the brief; §8 records the two codes the brief leaves
adjacent to the boundary (`PROPOSAL_LIMIT_EXCEEDED`/`VARIANT_LIMIT_EXCEEDED`) as flagged, not
silently widened.

## 3. Data contracts (the record-shape extension, with its reason)

The existing per-call record already carries `refusal_code`, so a refused attempt was already
recordable; what the policy needs is the *link* from an attempt to its predecessor. Two fields are
added, both with the reason stated here:

| Where | Field | Type | Reason |
|---|---|---|---|
| `CallRecord` | `attempt_index` | `int`, required, `>= 1` (refused otherwise) | [G p.25]'s "a retry links to its predecessor": the 1-based index of this call within its request. 1 = a first attempt (also every critic call: the critic has no re-ask policy, so its rows declare attempt 1 explicitly). A required field, because a default would let a proposer row silently claim to be a first attempt |
| `ProposerRecording` | `policy_version` | `str` | the proposer policy under which the campaign's calls were billed (PD53); makes the recording self-describing. Defaults to `LLM_PROPOSER_POLICY_VERSION` |
| `ProposerRecording` (derived) | `reattempts` | `int` | the attempt count in the campaign's evidence: how many of the campaign's calls were attempts after a first one (`attempt_index > 1`), i.e. how many extra billed calls this campaign's requests needed. Published by `to_mapping()`; printed by the dry run |

`CallRecord.to_mapping()` gains `attempt_index`; `ProposerRecording.to_mapping()` gains
`policy_version` and `reattempts`. Everything else is unchanged (`refused_calls`, token/cost totals,
the `prompt_hash` recipe). A campaign that recovered from a re-ask records a `prompt_hash` that is
the digest over the ordered attempt hashes (the existing multi-call recipe), which correctly shows
that two calls carried the same prompt; `reattempts` makes the repetition visible in one number.

### 3.1 The policy-version bump (PD53)

`LLM_PROPOSER_POLICY_VERSION` `llm-p1-proposer-v1` → **`llm-p1-proposer-v2`**. PD53: "a prompt change
is a new `proposer_policy_version`, never a silent edit". The prompt text changed (§4), so the
version changes with its reason recorded in the constant's comment and in
`docs/phase1_llm_proposer.md` section 8. The version reaches every campaign record through the
existing `proposer.policy_version` → `campaign_record(proposer_policy_version=…)` path
(`runner.py:568`) - no record-field change is needed. `LLM_CRITIC_VERSION` is untouched: the critic's
policy did not change (and its refusals are not re-asked; §8).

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
| window **grid membership** | an integer window off the PD43 grid parses and is refused later by the C2 compiler (`WINDOW_NOT_ON_GRID`); the prompt cites "the frozen window grid" but the envelope never publishes the grid | **out of scope** (it would change the request-block schema); recorded as an escalation in §8 |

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
* **INV-8 the frozen protocol is untouched**: `Proposer.propose`'s signature and the runner's call
  site are unchanged; the scripted proposer has no path into the new code.
* **INV-9 provenance names the policy**: the recording and the dry run publish
  `llm-p1-proposer-v2`, and the campaign record carries it through the existing field.

## 6. Failure-mode table

| Situation | Record | Outcome |
|---|---|---|
| attempt parses | 1 row, `refusal_code=None`, `attempt_index=n` | proposals returned |
| attempt refused, re-askable, attempts remain | 1 row with the code | next attempt, same prompt/seed |
| attempt refused, re-askable, cap reached | 1 row with the code | last refusal re-raised |
| attempt refused, not re-askable | 1 row with the code | refusal re-raised immediately |
| provider raises (`PROVIDER_*`) | none | refusal raised immediately, no re-ask |
| scope missing/mismatch, summary/feedback not redacted | none | refusal before any call |
| every attempt refused | n rows | refusal; `reattempts = n-1`; `refused_calls = n` |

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
| existing suites stay green (never weakened) | `test_p1_card_and_recording.py` (one construction extended with the required field), `test_p1_conformance.py`, `test_p1_dry_run_cli.py`, `test_p1_prompt_isolation.py`, `test_p1_providers.py`, `test_p1_critic_nonoverride.py` |

## 8. Out of scope, flagged for the controller

1. **The critic's refusals are not re-asked.** `LlmCritic.review` has the same one-malformed-
   response-kills-the-round exposure; the brief scopes this package to the *proposer* call, so the
   critic is left as-is and this is flagged. (The runner only calls the critic when a critic is
   wired in; the campaign path takes no critic today, PD54.)
2. **The window grid is not visible in the prompt.** A model can name an off-grid window in its
   source; the C2 compiler refuses it later (`WINDOW_NOT_ON_GRID`), which is a campaign-level
   failure the prompt cannot currently prevent. Publishing the PD43 grid into the request block is a
   schema change beyond this package's scope.
3. **`PROPOSAL_LIMIT_EXCEEDED`/`VARIANT_LIMIT_EXCEEDED` are not re-asked** (§2.4). If the
   controller wants a ceiling breach to be re-asked too, that is one line in `REASK_REFUSALS` and
   one new test - but it widens the policy the brief specified, so it is not taken here.
4. **No decision-log entry.** `docs/decision_log.md` is outside this package's declared touch set;
   the delta in `docs/phase1_llm_proposer.md` carries the decision text for the controller to
   record or ratify.
