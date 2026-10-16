# The campaign proposal-rounds driver (E-P2-9): the loop, its stops, its record, the certified default

Status: **design, 2026-10-16**. Authority: `specs/p2_design.md` §14 (the ratified driver delta,
commit `26909d4`; E-P2-9), its cross-references — `specs/c6_design.md` C6-R15 (the round semantics:
"a round is one proposer call", the critic's state advancing at the round boundary), the P2 row of
`docs/plan_phase1.md`, and the [G] pages below. [G] =
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`.

Deliverable surface: `src/aiquant/campaigns/rounds.py` (new), `runner.py`, `pipeline.py` (one new
reported field), `errors.py` (one new refusal code), `src/aiquant/phase1/campaign.py` (the entry's
`campaign_rounds` and the per-round cost line), `src/aiquant/phase1/cli.py` (`--rounds`),
`tests/unit/campaigns/test_c6_rounds.py` and `tests/unit/phase1/test_p2_rounds.py`. Not touched:
`specs/search_spec.yaml`, `tests/fixtures/hand/**`, `data/**`, `reports/**`, `specs/p2_design.md`.

## 0. What this package does, and what it must not

The finding (E-P2-9): C6-R15's ratified reading is "a round is one proposer call", `run_campaign`
executes exactly one round, and every real campaign so far therefore proposed once (1–3 hypotheses)
against a certified budget of 20 hypotheses / 1,000 unique evaluations. This package adds **the
loop**: `run_campaign(..., rounds=1)` proposes, reviews, executes and screens **rounds** times
inside one campaign — one registry row, one receipt, one budget authority, one set of counters.

Two properties are non-negotiable and are proved by tests (§8):

1. **`rounds=1` is the existing code path, byte for byte.** Every certified caller (the phases'
   calibration/certification/power runs, `run_power`, every fixture C6 test, the P2 dry run) passes
   no round count and must produce the same record bytes it produced before this package.
2. **No number is invented.** Every ceiling, cap and check below cites [G] or the frozen spec; the
   two driver defaults this package declares (the no-progress K, and the shape of the pre-round
   budget guard) are named as such and recorded per campaign.

## 1. The [G] pages this package discharges

| page | what it fixes here |
|---|---|
| [G p.28] | "Stop the campaign at its fixed budget or on an infrastructure/data defect. Stop a family if all fixed variants fail the cost or feasibility screen; do not spend its remaining budget searching ever narrower exceptions. Reopening the family is a new campaign with inherited selection history, not a fresh clean slate." Also: "Use 20 hypothesis proposals, at most five declared variants each, plus a fixed neighborhood study, with a hard total ceiling of 1,000 unique evaluations", "The scheduler refuses further evaluations when the budget is exhausted", and "Feedback frequency and content are part of the search algorithm" |
| [G p.28] | the critic's role ("coherent, already represented or dependent on unavailable information") — C6-R15's propose-stage filter, unchanged, now threaded across rounds |
| [G p.25] | "model randomness recorded" — every round's call is recorded with its own prompt hash, attempt index and cost (PD53) |
| [G p.26] | "every proposal gets an attempt_id before compilation"; a duplicate reuses its cached evaluation and consumes no new unique evaluation (PD36's headline N) |
| [G p.29] | the licence-to-spend pattern: the plan is **printed before it is spent** — here, before *each* round's proposer call |
| [G p.32] | the workers actually used and why, and `model_cost_per_campaign` (the campaign's own spend, rounds included) |
| [G p.35] | `search.hypotheses_max` (20) and `search.unique_evaluations_max` (1,000): the two ceilings the budget stop reads from the frozen spec, never from a runtime argument |

## 2. The loop, as implemented

One **round** is exactly [G p.28]'s propose → critique → evaluate cycle, unchanged in its parts:

```
round k (k = 1..rounds):
 0. the pre-round budget guard (§3.1) — round 1 is always authorized
 1. propose     : proposer.propose(request)            # the SAME request every round
 2. critique    : review_proposals(critic_k, proposed) # the round-start instance; all of the round
 3. family stop : driver refusal of a stopped family's accepted proposals (§3.2)
 4. execute     : execute_campaign(proposals=entering, ...)  # the frozen pipeline, unchanged
 5. close       : critic_{k+1} = review.critic (the selection history accumulates)
                  the round's own counts are recorded; the stop rules are re-evaluated (§3)
```

* **One proposer call per round, the same `ProposerRequest`** ([G p.28]: the feedback is fixed per
  campaign and fires only after the budget is exhausted; PD55). The round-to-round variation is the
  model's own sampling (D150: both measured endpoints are seed-non-reproducible), so every call is
  recorded — `attempt_index`, `prompt_hash`, response hash, tokens, cost (PD53, [G p.25]) — and the
  campaign's recorded `prompt_hash` is the proposer's own digest over its ordered calls, exactly the
  shape a re-asked single round already had.
* **Cross-round attempt identity.** The parser numbers each response from `A0001`
  ([G p.26]'s identity scheme), so two rounds of one campaign would collide — in the critic's board,
  in `evaluation_failures` and in the registry's `trial_attempt` primary key. The driver therefore
  numbers the campaign's attempts **over the campaign**: round 1 keeps the proposer's own ids (the
  certified path is untouched, byte for byte) and every later round's proposals are re-identified as
  `f"{campaign_id}-A{n:04d}"` counted from the campaign's emitted total. Nothing else about a
  proposal changes.
* **One pipeline call per round.** `execute_campaign` is called once per round with that round's
  accepted-and-entering proposals and the same `CampaignRequest` fields (world, days, baseline,
  limits, portfolio, parameters, panel, workers); the frozen decision function, the screens, the
  neighborhood and the parent/worker machinery are untouched (§13.15). The round's own
  `CampaignExecution` is the raw material of its per-round counts and of the campaign totals (§4).

## 3. The stop rules

The frozen leaves are `proposer.stopping_rules` (`specs/search_spec.yaml`, [G p.28]'s own wording).
The driver implements them as four stop reasons, each a constant in
`aiquant.campaigns.rounds` and each recorded in `record["rounds"]["stop_reason"]`:

| # | stop reason | fires when | authority |
|---|---|---|---|
| 1 | `requested_rounds_completed` | the loop ran the declared `rounds` count without another rule firing (the `rounds=1` default's own reason) | the caller's declaration |
| 2 | `fixed_budget_reached` | before a round: the campaign has already reached `search.hypotheses_max` proposals or `search.unique_evaluations_max` unique evaluations — it never authorizes a round it cannot pay for | [G p.28] "Stop the campaign at its fixed budget"; [G p.35] |
| 3 | `stopped_family_all_variants_failed` | the campaign's families have all failed the screens and the model's rounds have nothing left to offer them (§3.2, §3.3) | [G p.28] "Stop a family if all fixed variants fail the cost or feasibility screen"; §14's own name for the code |
| 4 | `no_progress_two_empty_rounds` | **K = 2** consecutive rounds with zero accepted-and-evaluable proposals that are not explained by the family stop (§3.3) | the controller-ratified driver default (2026-10-16; §14 proposed it; the frozen spec carries no no-progress leaf) |
| — | *(raise)* | an infrastructure/data defect: every runner refusal of `specs/c6_design.md` §6 (a refused world/manifest/registry state, an exhausted budget authority) stops the campaign by raising, exactly as today | [G p.28] "or on an infrastructure/data defect" |

### 3.1 The budget stop (pre-round guard)

Checked **before** authorizing a round, on the campaign's realized totals: round 1 is always
authorized (a fresh campaign has spent nothing), and the loop stops when a ceiling is already
reached — the **admitted** proposals `>= search.hypotheses_max` or `unique_evaluations_used >=
search.unique_evaluations_max`. The budget authority remains the hard backstop: an evaluation the
ledger cannot pay for still refuses with `BUDGET_CEILING_REACHED` inside the round.

**The ceiling is hard — SUPERSEDED by `specs/p2_design.md` §16.1 (the controller's E4 ruling,
2026-10-16).** This section first recorded the escalated reading (E4 below): the guard stopped only
when a ceiling was already reached, so a round's draw could push the campaign's proposal count past
`search.hypotheses_max` — 24 proposals against a maximum of 20 in the C6 fixture suite. The
controller ruled the stricter reading this section invited: a campaign never exceeds the declared
ceiling, a round admits only the first `remaining` proposals of the model's declared order, and the
refused tail is recorded (`refused_by_ceiling`, the `hypothesis_ceiling_reached` code in the round's
`rejected_per_check`, the campaign's exits) and never evaluated. What stands unchanged: the response
is still **parsed in full** ([G p.28]'s "refused, never truncated" is the parser's rule; the
campaign's refusal is the driver's, typed and counted), the guard is still pre-round, and the
evaluation ceiling is still the budget authority's own — §16.1 adds no second check for it. The
per-round block's new keys and the budget block's conditional ones are §16.1's and §16.3's; the
certified records are byte-identical (the fixture draws 12 < 20).

### 3.2 The family stop (a family's fixed variants all failed the screens)

* **When a family is stopped.** A family is stopped once the campaign has seen at least one of its
  variants *judged by a screen* and **no variant of it has ever passed the cost screen**: i.e. some
  candidate of the family carries a refused feasibility screen or a refused cost screen, and none
  carries `cost.passed`. The criterion is [G p.28]'s own ("all fixed variants fail the cost or
  feasibility screen"), and it is evaluated over the whole campaign, not one round.
* **What the stop does.** From the next round on, any proposal of a stopped family is **refused by
  the driver before the pipeline** (it is never evaluated and never authorized) and counted in that
  round's `stopped_families`; the family is never re-evaluated in that campaign.
* **Recorded reading (escalated, §10 E2).** §14's parenthetical "(or the critic's checks)" is read
  as covering a *variant* the critic refused (it cannot be screened, so it never re-enters the
  pipeline) — not as a second stop criterion. Reading it as a criterion would make any family whose
  proposals the critic refused a "stopped" family, which would label nearly every stuck campaign as
  a family stop and leave `no_progress_two_empty_rounds` unreachable. The critic already refuses a
  re-proposed family by `already_represented` (C6-R15's selection history), so the two mechanisms
  overlap by design; the driver's refusal is the defence in depth §14 asks for.
* **Reachability, measured.** With a critic present the critic refuses a re-proposed *represented*
  family first, so the driver's own refusal fires when the critic accepts a stopped family's
  proposal (a critic verdict that misses `already_represented`, or the no-critic path). The stop
  *reason* (3) is the more common face of the same finding: a round whose every proposal belongs to
  an already-stopped family cannot progress, and the model keeps offering them. Measured at fixture
  scale (the planted C6 world, the tests' own scenario): round 1 leaves two of the four families
  alive, so the scripted proposer's identical re-draw of all four is empty but **not** family-caused
  (its reason is the no-progress one, and the critic's `already_represented` refusals are the
  evidence); a draw of only the two dead families is family-caused and names the family stop — with
  the critic refusing them and, in the no-critic path, with the driver refusing them
  (`stopped_families` 6 per round, nothing authorized).

### 3.3 The no-progress stop (K = 2, ratified) and how a stop is named

* A round is **empty** when zero accepted-and-evaluable proposals entered the pipeline
  (`entering == 0`): either the critic refused every proposal, or the driver's family stop did, or
  the proposer returned none (which the parser already refuses for the LLM proposer).
* **K = 2 consecutive empty rounds** end the campaign. A round with any entering proposal resets the
  streak. K is a **driver default** (the frozen spec carries no such leaf): it is a constant
  (`rounds.NO_PROGRESS_ROUNDS_K = 2`), the record names the reason it produced, and the controller
  ratified the value on 2026-10-16.
* **Which rule is named.** The reason distinguishes *why* the streak was empty: if every empty round
  of the final streak proposed only families that were already stopped (at the round's start), the
  campaign stopped because **the family stop** left it nothing to work on and the reason is
  `stopped_family_all_variants_failed`; otherwise the reason is `no_progress_two_empty_rounds` (the
  model's own draws failed the same gates twice, [G p.28]'s fixed request being identical every
  round). The campaign always stops at the same K; only the recorded cause differs, and a campaign
  that still makes progress is never cut (§14's own rationale).

## 4. The record

`record["rounds"]` is written by `run_campaign` **when the campaign declares more than one round**
(`rounds > 1`) — the loop's evidence exists exactly when the loop is a loop — with exactly §14's
three keys (the example is a campaign that declared more than one round and stopped after the
first, which is what `count < rounds` means):

```json
"rounds": {
  "count": 1,
  "stop_reason": "fixed_budget_reached",
  "per_round": [
    {"index": 1, "proposed": 12, "reviewed": 12, "accepted": 12, "refused": 0,
     "rejected_per_check": {}, "evaluated": 9, "failed": 0, "screened": 8, "kept": 4,
     "repeated_specifications": 0, "stopped_families": 0}
  ]
}
```

**The per-round keys** (each is the round's own count, from the round's execution and review):

| key | reading |
|---|---|
| `index` | the round's 1-based index within the campaign (the same 1-based convention the attempt ids and `attempt_index` use) |
| `proposed` | the proposals the round's one proposer call emitted |
| `reviewed` | the proposals the critic reviewed (all of them); `null` with the critic block's own reason when no critic was passed |
| `accepted` | the critic's accepted count (`CriticReview.accepted`) |
| `refused` | the critic's refusals (`reviewed - accepted`) |
| `rejected_per_check` | the critic's per-check refusal counts (`CriticReview.refused_per_check()`) |
| `evaluated` | the round's `StageCounts.evaluations_completed` |
| `failed` | the round's `StageCounts.evaluations_failed` (a failed evaluation is attempted-and-failed wherever it ran, C6-R3) |
| `screened` | the candidates the round's screens refused: `feasibility_rejected + cost_rejected + (neighborhood_rejected or 0)` |
| `kept` | the round's `StageCounts.frozen_for_validation` (the freeze rule's own keeps) |
| `repeated_specifications` | the round's `StageCounts.duplicate_attempts` (a proposal repeating a specification the round already queued/evaluated) |
| `stopped_families` | the proposals the **driver's** family stop refused in this round (§3.2) |

A `rounds=1` campaign's record carries **no** `rounds` key: it is the certified record byte for
byte (§8), which is what §14's scope guarantee promises. The declared count is not lost — the
phase-1 CLI prints it beside the record (`rounds: declared=1 ...`), and the key appears on every
record whose campaign could have proposed more than once, the case in which a stop rule has
something to say.

**The campaign totals.** `record["budget"]`, `record["stages"]`,
`record["candidate_level_pass_rates"]`, `record["promotion"]`, `record["reached_primary_test"]`,
`record["critic"]`, `record["pipeline_exits"]`, `record["evaluation_failures"]` and
`record["workers"]` read the campaign as a whole (§14), derived once from the rounds:

| count | rule | why |
|---|---|---|
| `proposals`, `attempts_logged`, `duplicate_attempts`, `evaluations_*`, `feasibility_*`, `cost_*`, `neighborhood_reaching`, `neighborhood_evaluations`, `primary_*`, `frozen_for_validation`, `shortlist_reaching` | sum | the design's own "the per-round `StageCounts` summed" |
| `unique_evaluations_used` | the **union** of the rounds' evaluated canonical hashes | [G p.26]/PD36: the headline N is the count of *distinct* specifications that ran, and [G p.28]'s 1,000-evaluation ceiling counts the same thing; a per-round split can evaluate one hash in two rounds (the authority charges a duplicate nothing) |
| `distinct_specifications` | sum | §14's "summed"; equals the one-round value exactly |
| `failure_reasons` | the sorted union | the record publishes the classes, not a per-round split |
| `failures_reason` | `None` when any round recorded a failure, else `no_failure_in_this_campaign` | the pipeline's own rule |
| `neighborhood_variant_slots`, `neighborhood_rejected`, `primary_not_rejected` | sum of the non-null values; `None` when every round is null | missing is never zero |
| `hypothesis_families`, `frozen_families`, `held_for_shortlist_cap` | the size of the union over the campaign's candidates | a family is a campaign-level object ([G p.25] "number of hypothesis families") |
| `declared_variants_per_family` | the maximum over the rounds | the pipeline's own rule is a maximum |

The campaign's `promotion.R_b` is therefore the *sum* of the per-round freeze decisions and
`candidate_level_pass_rates` is recomputed once from the totals — §14's "the derived rates
recomputed once". The frozen decision function still decides every one of them, per round, from the
round's own family (PD54): the driver re-derives no statistic and re-runs no test. **Recorded
reading (escalated, §10 E3):** the campaign-level multiplicity across rounds is therefore not
re-corrected; re-correcting it would mean re-running the frozen decision function in the driver.

The aggregate `CampaignExecution` the record and the phase-1 entry read carries the rounds'
candidates, neighborhood trials, frozen/held families and notes concatenated in round order, the
totals above, the merge of the worker reports, and the campaign's evaluated hashes. Its `primary`
report is the single round's when there is exactly one round; with several rounds it is `None`, with
a note naming why (the [G p.23]/[G p.35] primary test ran **per round** over that round's family,
and its counts are the totals' — there is no single report object, and the driver does not fabricate
one).

## 5. Data contracts

```python
# aiquant/campaigns/runner.py (the frozen entry; the loop is a new option)
run_campaign(..., rounds: int = 1) -> CampaignOutcome
    # raises CampaignError(CAMPAIGN_ROUNDS_INVALID) when rounds < 1

# aiquant/campaigns/rounds.py (new; the loop's own types and pure functions)
CampaignRound(index, proposed, entering, critic, stopped_families, execution)
CampaignRound.to_mapping() -> dict[object]          # §14's per_round row
campaign_critic_block(rounds) -> Mapping            # the campaign-level critic block (C6-R15)
campaign_totals(rounds) -> StageCounts              # the table of §4
campaign_execution(rounds, *, campaign_id) -> CampaignExecution   # the aggregate
stopped_families(executions) -> frozenset[str]      # §3.2's criterion
round_numbering(proposals, *, campaign_id, emitted_before) -> tuple[Proposal, ...]
budget_reached(rounds, *, max_hypotheses, unique_evaluations_max) -> bool
stop_after(rounds) -> str | None                    # §3.3's post-round rule
ROUNDS_EXHAUSTED / FIXED_BUDGET_REACHED / STOPPED_FAMILY_ALL_VARIANTS_FAILED /
NO_PROGRESS_TWO_EMPTY_ROUNDS / STOP_REASONS / NO_PROGRESS_ROUNDS_K / MULTI_ROUND_PRIMARY_NOTE

# aiquant/campaigns/runner.py (the loop; the certified symbols keep their names and paths)
run_campaign(..., rounds: int = 1) -> CampaignOutcome
_round_review(critic, proposed) -> CriticReview | None    # the loop's own call site

# aiquant/campaigns/pipeline.py (one new reported field; no decision changes)
CampaignExecution.evaluated_hashes: tuple[str, ...]   # the ledger's own attempted hashes

# aiquant/phase1/campaign.py (the entry)
run_p2_campaign(..., campaign_rounds: int = 1)        # passes rounds= to the runner
_LoggedProposer                                       # prints the priced plan before EACH round

# aiquant/phase1/cli.py
--rounds INT (default DEFAULT_ROUNDS = 1)             # both branches; the operator declares the shape
```

## 6. Invariants

1. `rounds=1` reproduces the pre-loop record **exactly** — the same bytes, no added key — for the
   default and for an explicit `rounds=1` (§10 E7: the `rounds` block exists when the campaign
   declares more than one round).
2. `record["rounds"]["count"] == len(record["rounds"]["per_round"])` and the per-round indexes are
   `1..count`.
3. `record["rounds"]["count"] <= rounds` — the loop stops early only at a stop rule.
4. `sum(per_round[i]["proposed"]) >= sum(per_round[i]["accepted"]) >= sum(per_round[i]["evaluated"])`
   and `sum(per_round[i]["proposed"]) >= record["budget"]["hypothesis_proposals"]`; each round's
   `drawn == admitted + refused_by_ceiling`, and the campaign's admitted total never exceeds
   `search.hypotheses_max` (`specs/p2_design.md` §16.1/§16.3).
5. The campaign's `unique_evaluations_used` never exceeds `search.unique_evaluations_max` (the
   authority refuses past it) and equals the registry's `unique_evaluated_specifications` on a
   recorded campaign (PD36's like-for-like check, now over several rounds).
6. A stopped family is never evaluated again in its campaign: the union of the rounds' evaluated
   hashes carries no candidate of a stopped family after the round that stopped it.
7. Every round is one proposer call and one review per proposal; the critic instance threaded into
   round k+1 is exactly the successor round k's review returned (nothing cloned silently).
8. Determinism: same inputs and the same scripted draws → byte-identical records, serial and pooled
   alike (`record_sha256`, `PhaseResult.digest()`); no clock, no RNG outside the declared seeds.
   *(Amended by `specs/p2_design.md` §16.4: the phase-1 entry measures the runtime/cost actuals with
   a **declared clock** — an explicit argument of `run_p2_campaign`, not a hidden global — so "the
   same inputs" now includes that clock; the certified runner still takes no clock and writes
   `runtime_cost: null`, and the pins re-verify byte for byte.)*

## 7. Failure modes

| mode | response |
|---|---|
| `rounds < 1` | refuse (`CAMPAIGN_ROUNDS_INVALID`), before any call |
| the declared baseline does not align with the campaign's grid | refuse (`BASELINE_MISSING`), now **before** the first round's call rather than after it: the series is resolved once, ahead of the loop, so an unpayable campaign is refused before any spend (the record and the refusal are otherwise identical) |
| a round's proposer call raises (a transport failure, a refused response past its cap) | propagate exactly as today: the campaign stops by raising, the completed rounds are not recorded (the campaign has no record until it finishes; the calls are in the proposer's own recording) |
| an evaluation raises inside a round | recorded, candidate-level, exactly as today (§13.12; the round carries on) |
| a round's proposal is for a stopped family | the driver refuses it before the pipeline, counted in `stopped_families`, no authorization, no evaluation |
| a round's proposals are all critic-refused | the round is empty; K = 2 consecutive empty rounds stop the campaign (§3.3) |
| an empty round with `proposed == 0` | possible only for a foreign proposer (the parser refuses an empty response): it counts as empty |
| the budget cannot pay for the next round | stop before authorizing it (`fixed_budget_reached`) |
| two rounds emit the same canonical hash | the second is evaluated by the round's own ledger (the pipeline is unchanged) and the budget authority charges it nothing ([G p.26]); the campaign's `unique_evaluations_used` is the union, so PD36 still reconciles — see §10 E1 |

## 8. The certified default and the byte-identity proof

Three independent guards, all in the test suite:

1. **The default is pinned**: `signature(run_campaign).parameters["rounds"].default == 1`; a call
   without `rounds` and a call with `rounds=1` produce byte-identical records; `rounds=1` records
   carry no `rounds` key at all.
2. **The pre-loop bytes are pinned**. `tests/unit/campaigns/test_c6_rounds.py` carries two constants
   captured from the tree **before** this package (commit `1cb195a`), each the SHA-256 of the
   canonical JSON of the certified record with only the environment-dependent `world_root` (a
   temporary directory) removed — every other key, the whole record, must hash to it:
   * the C6 fixture campaign (`planted_edge`, 12 proposals, `ScriptedProposer`/`ScriptedCritic`):
     `41beacce85088ac73bdb46c4d7e55a52e1de70053da30f3efd243d1bebb3d6a6`
   * the fixture certification phase's two records (`run_phase`, `workers=1`):
     `ebdfb193871cdcda2bd1a35f514cb2bd2727e591cd5ae6f3c42a11a96ace9196`
   A future intentional change to the certified record path updates the constant **deliberately**
   (the repo's fixture-binding pattern), never as a side effect.
3. **No test and no oracle moves**: the whole certified suite and the hand-fixture oracles run
   unchanged (`make check`); anything that moves is a stop-and-report, never an adaptation. This is
   the strongest of the three: it is what distinguishes this reading of §14's record sentence from
   the unconditional one (§10 E7).

## 9. Acceptance-test mapping

| acceptance (plan / §14) | named test |
|---|---|
| the loop runs several rounds; the budget stop ends it | `test_the_budget_stop_never_authorizes_a_round_it_cannot_pay_for` (campaigns), `test_the_entry_runs_the_declared_rounds_and_names_the_family_stop` (phase 1) |
| the family stop; a dead family is refused and never re-evaluated | `test_the_family_stop_refuses_a_dead_family_and_never_reevaluates_it`, `test_a_round_of_stopped_families_names_the_family_stop` |
| the no-progress stop at K = 2 | `test_the_no_progress_stop_fires_at_two_empty_rounds` |
| the represented-family refusal across rounds | `test_the_represented_families_are_refused_in_later_rounds` |
| the campaign totals are the rounds' totals | `test_the_campaign_totals_are_the_rounds_totals`, `test_one_pipeline_call_per_round_and_the_critic_threads_across` |
| cross-round attempt identity ([G p.26]) | `test_the_attempt_ids_are_unique_across_rounds` |
| the same request every round, no mid-campaign feedback | `test_every_round_carries_the_same_request` |
| one campaign: one registry row, PD36 across rounds | `test_a_campaign_that_runs_its_rounds_is_still_one_recorded_campaign` |
| the certified default and the pre-loop bytes | `test_the_default_is_one_round_and_its_record_is_the_certified_one`, `test_the_certified_fixture_record_hashes_to_the_pre_loop_value`, `test_the_certified_phase_records_hash_to_the_pre_loop_value`, `test_the_default_rounds_is_one_and_the_record_is_the_certified_one` |
| serial == parallel across rounds | `test_serial_and_parallel_runs_agree_across_rounds` |
| the printed plan precedes each round's call | `test_the_printed_plan_precedes_each_rounds_call`, `test_the_cli_rounds_flag_reaches_the_entry` |
| `rounds < 1` | `test_a_round_count_below_one_refuses` |

The fixture-scale arithmetic every expectation above rests on (measured, not assumed; the planted
``planted_edge`` world of the C6 suite, seed 200000): round 1 proposes twelve candidates, six fail
the feasibility screen, two fail the cost screen, four reach the primary test and are frozen, and
the two families whose variants all failed the screens (``past_funding_interaction``,
``reversal_with_cost_limit``) are the ones the family stop is about; the fixture-scale entry path
(the ``drawn_site`` zero-edge world with the fake provider) has no survivor past the feasibility
screen at all, so all four of its families are stopped after round 1.

## 10. Escalations and recorded readings (nothing here is guessed; each is a decision for the controller)

* **E1 — a cross-round repeat of one specification is evaluated twice.** The driver hands each
  round's critic-accepted proposals to the existing pipeline unchanged (§14), so the round's own
  ledger cannot see an earlier round's evaluations; the budget authority charges the duplicate
  nothing ([G p.26]), and the campaign's `unique_evaluations_used` is the union, so PD36 and the
  1,000-evaluation ceiling stay exact. The cost is a re-walk of the same specification. A
  campaign-wide dedup in the driver (refusing a hash already evaluated) is a new rule §14 does not
  name; a ruling is invited.
* **E2 — §14's "(or the critic's checks)" is read as a variant-level note, not a stop criterion**
  (§3.2), because the broad reading would make `no_progress_two_empty_rounds` unreachable and would
  mislabel ordinary critic refusals as a family stop.
* **E3 — the campaign-level multiplicity across rounds is not re-corrected** (§4): the per-round
  Holm/freeze decisions stand as the frozen decision function produced them and their counts sum.
  Re-correcting would re-run the frozen decision function in the driver (PD54).
* **E4 — the pre-round budget guard cannot prevent a mid-round overshoot of `hypotheses_max`**
  (§3.1): a round's response is the model's own draw and is never truncated. The record publishes
  the totals beside the ceilings. A stricter ruling (truncate-to-the-remaining-ceiling, with a
  recorded refusal count) would need a new per-round key. **RESOLVED (the controller's ruling,
  2026-10-16): the stricter reading was ruled — see `specs/p2_design.md` §16.1.**
* **E5 — the CLI's `--rounds` default is 1.** The round count is the campaign's shape, and the
  campaign branch requires its other declarations (`--seed`, `--expected-block`, `--world-id`,
  `--design`) rather than inventing them; a larger default would multiply the printed bound of a
  three-hour run by a number the operator never declared. The default is visible on every surface
  (`--rounds 1` in the parser, the `rounds` line the CLI prints), and the controller launches with
  an explicit value.
* **E6 — `stopped_families` counts the driver's refusals in that round**, not the families newly
  stopped by it (§4): the per-round block is the round's own evidence, and §14 attaches the code to
  the refusal ("the driver refuses any later proposal of that family with the recorded code"). The
  campaign's own reason for stopping carries the rule's name.
* **E7 — the `rounds` block is written when the campaign declares more than one round** (§4): a
  `rounds=1` campaign's record is byte-identical to the pre-loop record, which is what §14's scope
  guarantee says ("every certified caller ... is byte-identical"). The unconditional reading — the
  block on every record — is not available together with that guarantee, because a record's
  per-round row carries the critic's own counts (`reviewed`/`accepted`/`refused`/`rejected_per_check`,
  §14's key list) and the certified suite pins the property that a critic's presence changes **no**
  non-critic key: `tests/unit/campaigns/test_c6_critic_filter.py::test_a_critic_that_accepts_everything_changes_no_campaign_number`
  compares a no-critic record with a criticised one across every key but `critic` (it failed under
  the unconditional reading, the only existing test this package's first draft moved). The
  controller may rule the other way; the cost is that one assertion plus the byte-identity of every
  certified record.
