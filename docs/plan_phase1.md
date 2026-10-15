# Phase 1 — Controlled search and the first defensible discovery (plan, FROZEN at Gate C)

Status: **FROZEN (D147, 2026-10-15)** — controller-authored under the AFK mandate 2026-10-12; frozen
at Gate C (D146) before any real search, carrying the certified-budget reading (PD56, revised) and
the matched-budget obligation. [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` takes
precedence over [O] = `docs/sources/AI Quant.pdf`. Numeric leaves live in the **frozen**
`specs/search_spec.yaml` (**FROZEN_v4**, canonical `00dde96a…`) and the **Gate C record** — this
plan references them and never restates a number that the spec owns.

## 0. Purpose and the one hard rule

Phase 1 is the **only** phase in which real discovery performance is viewed [G p.32]. The hard
rule that makes a discovery defensible: **the search runs at the certified budget, under the
frozen decision function, the matched-budget null check at the realized operating point clears
before any promotion claim (D146), and the historical holdout is touched exactly once** — by the
frozen shortlist's declared primary test alone [G p.21, 25, 31]. If the search cannot run at the
certified budget, the response is recertification (0C), never a smaller certificate with a larger
search [G p.25]; and insufficient evidence is never converted into a positive result [G p.2].

Entry conditions (all must hold before the first real proposal — **status 2026-10-15**):

1. Gate A closed (D131/D132/D134) and Gate B closed (D140 record) with their exceptions carried;
   both records unsigned per the user's ruling (D143) — the sign-off rows stay reserved.
2. **Gate C PASSED (D146)**: the C1 leakage row and the C2 error/power row satisfied — 400 null
   campaigns, 0 failures, per-design 95% upper bound 2.95% ≤ 5%; the power curve 1.00 at 0.5×–4×
   MERNE (CI lower 0.9705 at 1×); the certified budget published; every open exception (E1–E5) on
   the record's page one and appendix.
3. `specs/search_spec.yaml` at **FROZEN_v4** (C0b filled `partition`, `merne`, the seed-manifest
   identity leaves and the draw procedure; the C5 fit landed the generator vector; the shape
   completion and the E8 sign-mix landed all ten PD45 rows within) — the loader refuses any other
   status.
4. The registry (C1) live, the sealed boundary enforced, the evaluator/statistics (C3/C4) and the
   campaign runner (C6) at the merged tip that Gate C certified (`code_commit` recorded in the
   record's manifest).

## 1. The pipeline (P1–P6) and its gates

| WP | Deliverable | Gate / evidence |
|---|---|---|
| P1 | **LLM proposer + critic** behind the [G p.28] process contract (the 0C scripted proposer's interface): requests carry discovery-only summaries and the recorded feedback payload; responses carry the [G p.28] hypothesis card (prediction, horizon, why the effect may exist, why it survives costs, population, what would refute it, which known factor could explain it). `prompt_hash`, model id/version, `proposer_seed` recorded per campaign ([G p.25] model randomness) — the fields the 0C record leaves null-with-reason become live | proposer/critic fixtures; a recorded campaign whose prompt hashes regenerate; the card fields non-null |
| P2 | **The bounded search campaign** at the certified budget (PD56 revised): ≤ the spec's hypothesis/evaluation/depth/parameter maxima, the frozen decision function stage by stage, the PD52 neighborhood study, the stopping rules; **matched null budget** (`real_search_budget_must_match_null: true` [G p.35]) and **the D146 matched-budget null check at the realized operating point before any promotion claim** | the registry's full trial record (every evaluation, unique-evaluation count = the headline N, PD36); budget accounting published; the matched-budget check's record |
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
- **PD56 — the search budget (REVISED at the freeze; D146 ruling (1))**. The search runs the frozen
  procedures **under the spec's pilot maxima per campaign** (`hypotheses_max`,
  `unique_evaluations_max`, `expression_depth_max`, `tunable_parameters_max`) — the ceilings the
  certification's procedures were parameterized by — with the PD52 neighborhood construction
  identical to the certified one (PD57). The certification's REALIZED usage (9 unique evaluations,
  4 families, 0 neighborhood per campaign — the deterministic footprint of the 0C scripted
  proposer, published in the Gate C record) is **recorded evidence**, not a literal per-term cap:
  the frozen decision function's Holm multiplicity correction is the mechanism that makes the bound
  robust to family size, and capping the LLM proposer at the scripted proposer's realized 9 would
  certify nothing about it. **THE BINDING OBLIGATION THAT FOLLOWS**: **before ANY Phase-1 promotion
  claim** (P3's shortlist freeze onward), the **matched-budget null check at Phase 1's realized
  operating point** must run — the four null designs re-run at Phase 1's realized per-campaign
  effort, its per-design bound computed (≈5 minutes; the certification measured 4 m 36 s of phases)
  — satisfying [G p.32]'s "increase the trial budget only when … matched-budget null controls have
  all been demonstrated". If that check's bound exceeds 0.05 on any design, repair per [G p.34] C2
  (recertify smaller) — never certify small and search large [G p.25].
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

1. Merge the certified tip; record the entry-conditions check (Gate A/B/C references — the status
   block above is that record). **DONE 2026-10-15: Gate C passed (D146), tip `936c80a`.**
2. P1 build (LLM proposer/critic) → fixtures → review. **The P1 base and the scripted-critic fixes
   are merged; the dry run exists (`make p1-dry-run`, fixture scale, fake provider).**
3. P2 first real campaign at the certified budget (the discovery run) → registry record.
4. **The D146 matched-budget null check** at P2's realized operating point → its bound recorded
   **before** P3.
5. P3 shortlist freeze → **P4 the single holdout read** (the discovery decision).
6. P5 prospective paper evaluation + replay; P6 the Phase-1 record + the independent-review
   obligation; then **P7 the UI** (fullstack skills) and optionally paper trading + PNL.
7. Discovery discipline: a null result is a legitimate outcome and is recorded as such [G p.2];
   the first *defensible* discovery is the first candidate that survives the frozen gates, the
   neighborhood study, the matched-budget check and the single holdout read — nothing less is
   called a discovery.

## 6. Out of scope

- Live trading, exchange keys, order routing; options, tick data, multi-venue routing,
  reinforcement learning [G p.32]; changes to the frozen decision function or budget without
  recertification; any holdout read outside P4's frozen shortlist test.
