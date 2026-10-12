# Phase 1 — Controlled search and the first defensible discovery (plan, DRAFT until Gate C)

Status: **DRAFT** (controller-authored under the AFK mandate, 2026-10-12; frozen at Gate C, before
any real search). [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` takes
precedence over [O] = `docs/sources/AI Quant.pdf`. Numeric leaves live in the **frozen**
`specs/search_spec.yaml` (FROZEN_v1) and the **Gate C record** — this plan references them and
never restates a number that the spec owns.

## 0. Purpose and the one hard rule

Phase 1 is the **only** phase in which real discovery performance is viewed [G p.32]. The hard
rule that makes a discovery defensible: **the search runs at the certified budget, under the
frozen decision function, and the historical holdout is touched exactly once** — by the frozen
shortlist's declared primary test alone [G p.21, 25, 31]. If the search cannot run at the
certified budget, the response is recertification (0C), never a smaller certificate with a larger
search [G p.25]; and insufficient evidence is never converted into a positive result [G p.2].

Entry conditions (all must hold before the first real proposal):

1. Gate A closed (D131/D132/D134) and Gate B closed (PB6 record) with their exceptions carried.
2. **Gate C passed**: the C1 leakage row and the C2 error/power row satisfied; the certified
   budget published; every open exception on the record's page one and appendix.
3. `specs/search_spec.yaml` at **FROZEN_v1** (C0b filled `partition`, `merne`, the seed-manifest
   identity leaves; C5 filled the generator parameters) — the loader refuses any other status.
4. The registry (C1) live, the sealed boundary enforced, the evaluator/statistics (C3/C4) and the
   campaign runner (C6) at the merged tip that Gate C certified (`code_commit` recorded).

## 1. The pipeline (P1–P6) and its gates

| WP | Deliverable | Gate / evidence |
|---|---|---|
| P1 | **LLM proposer + critic** behind the [G p.28] process contract (the 0C scripted proposer's interface): requests carry discovery-only summaries and the recorded feedback payload; responses carry the [G p.28] hypothesis card (prediction, horizon, why the effect may exist, why it survives costs, population, what would refute it, which known factor could explain it). `prompt_hash`, model id/version, `proposer_seed` recorded per campaign ([G p.25] model randomness) — the fields the 0C record leaves null-with-reason become live | proposer/critic fixtures; a recorded campaign whose prompt hashes regenerate; the card fields non-null |
| P2 | **The bounded search campaign** at the certified budget: ≤ the spec's hypothesis/evaluation/depth/parameter maxima, the frozen decision function stage by stage, the PD52 neighborhood study, the stopping rules; **matched null budget** (`real_search_budget_must_match_null: true` [G p.35]) | the registry's full trial record (every evaluation, unique-evaluation count = the headline N, PD36); budget accounting published |
| P3 | **Shortlist freeze** (≤3 families or one predetermined ensemble, per the frozen decision function) — frozen, hashed, and registered **before** the holdout receipt | the freeze record; the sealed boundary's authorization reservation (C1) |
| P4 | **The single holdout use**: the frozen shortlist's declared primary test reads the holdout exactly once, through the sealed path, with the one-time receipt | the receipt; the primary-test output; the audit trail (no other read exists — C1's tests) |
| P5 | **Prospective region + handoff** [G p.31]: paper evaluation of the frozen shortlist on the prospective region; event-ledger replay of finalists; the [G p.31] handoff packet | the prospective-region record; the replay's decomposition and residuals stated |
| P6 | **The Phase 1 record** (Gate 1A/1B per the programme table): what was searched (full trial record), what survived, what the holdout said, every exception, the [G p.36] enduring rule verbatim, sign-off roles per [G p.34] (unsigned with the D134 marker convention; reserved for the user) | content assertions, not bit-identity alone; the record regenerates from committed artifacts |

## 2. Phase-1 defaults (PD53+, controller-frozen here; user review pending)

- **PD53 — the proposer is an LLM, and only the interface stays frozen.** The 0C scripted
  proposer and Phase 1's LLM proposer sit behind the same request/response contract; swapping in
  the LLM changes no downstream code path. Model choice and prompts are recorded per campaign
  ([G p.25]); a prompt change is a new `proposer_policy_version`, never a silent edit.
- **PD54 — the critic is an LLM mirror** of the scripted critic. Its verdicts are recorded
  evidence; the frozen decision function (screens, freeze rule, primary test) remains the only
  thing that promotes [G p.35]. A critic veto cannot override a frozen-rule promotion, and a
  critic approval cannot promote.
- **PD55 — feedback discipline.** The proposer sees only discovery-region summaries and the
  recorded feedback payload (the [G p.28] contract); `validation_feedback_to_proposer: forbidden`
  (the spec's own leaf) is enforced by the region-named access paths (C3).
- **PD56 — the search budget is the certified realized budget**: per campaign the spec's
  `hypotheses_max`, `unique_evaluations_max`, `expression_depth_max`, `tunable_parameters_max`;
  the family count and neighborhood size exactly as certified (PD41/PD52). Recertification is the
  only path to more [G p.25].
- **PD57 — the neighborhood study is the certified PD52 grid, identically constructed** in null
  campaigns, calibration, certification and Phase 1 — one construction, never a Phase-1 variant.
- **PD58 — the holdout is used once, by the primary test, and the seal's cost is stated.** A
  validation region used for redesign becomes development data with the expanded selection history
  recorded [G p.21]; the historical holdout has no such path — one use, one receipt [G p.21, 31].
- **PD59 — labels.** Verdicts are `VENUE ADAPTATION` with venue, sample and spec version [G p.15];
  diagnostics (DSR, PBO, CPCV, bootstrap) are complementary evidence, not thresholds beyond the
  frozen gates [G p.3, 22, 23]; no "total crypto market return" and no "LTW size factor" labels
  (the equal-weight venue benchmark and the liquidity sort keep their own names) [G p.15].
- **PD60 — independent review before strong claims.** [G p.34]'s "should seek an independent
  review before presenting strong performance claims" is a Phase-1 obligation recorded as such in
  the record; the sign-off rows remain the user's ([G p.34] "agent output is not a sign-off").
- **PD61 — the UI is a read-only view over committed artifacts** (registry, campaign records,
  evaluation packets, the Gate C record, the holdout receipt, PNL after paper trading). It invents
  no number and recalculates no statistic; every panel cites the artifact + digest it renders.
- **PD62 — paper trading (optional, post-discovery)** runs the frozen shortlist's rules through a
  paper adapter (no live keys), and the PNL visualisation is the UI's panel over its record. It is
  a benchmark of the discovered candidate, not new evidence for the discovery itself.

## 3. Budget, runtime and cost discipline [G pp.25, 32, 33]

- The certified budget is a **ceiling**; exceeding it requires recertification, never a footnote.
- Measure before committing: evaluation seconds, memory peak, failed-job rate and per-campaign
  cost on a slice before the full run [G p.32]; cache shared primitives by versioned keys; store
  daily strategy returns for screening and materialize full packets only for screened candidates.
- Publish runtime and cost beside the error/power estimates in the Phase-1 record [G p.25]; the
  [G p.33] literal estimate is extrapolated to the certified campaign count, never to 100.
- If the full search cannot complete at the certified budget, apply PD41 (recertify smaller,
  uniformly, published with the reason) — never certify small and search large [G p.25].

## 4. Testing and evidence

- Reuse the 0C layers unchanged (fixtures, PIT/leakage, region access, engine parity,
  reproducibility). Phase-1-specific: the proposer/critic contract fixtures; a run whose registry
  accounting equals the runner's own counts; the single-use receipt under a second-read attempt
  (fails safely); the record's content assertions; two-run byte-identical regeneration of every
  Phase-1 artifact; the UI's read-only property (no writes reach the registry/holdout paths).
- The discovery's evidence chain: every reported return connects to a known data version, a
  permitted decision, an actual simulated holding and a recorded selection history [G p.36].

## 5. Sequencing (after Gate C)

1. Merge the certified tip; record the entry-conditions check (Gate A/B/C references).
2. P1 build (LLM proposer/critic) → fixtures → review.
3. P2 first real campaign at the certified budget (the discovery run) → registry record.
4. P3 shortlist freeze → **P4 the single holdout read** (the discovery decision).
5. P5 prospective paper evaluation + replay; P6 the Phase-1 record + the independent-review
   obligation; then **P7 the UI** (fullstack skills) and optionally paper trading + PNL.
6. Discovery discipline: a null result is a legitimate outcome and is recorded as such [G p.2];
   the first *defensible* discovery is the first candidate that survives the frozen gates, the
   neighborhood study and the single holdout read — nothing less is called a discovery.

## 6. Out of scope

- Live trading, exchange keys, order routing; options, tick data, multi-venue routing,
  reinforcement learning [G p.32]; changes to the frozen decision function or budget without
  recertification; any holdout read outside P4's frozen shortlist test.
