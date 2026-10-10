# AI Quant Phase 0B Charter

Status: PB0 deliverable, dated 2026-10-11. Scope: **Phase 0B only** (crypto mechanics validation
through Gate B).

Sources: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (39 pp.,
v1.0, 4 Oct 2026). **[O]** = the original report *AI Quant.pdf*. The authority for this phase is the
frozen plan `docs/plan_phase0b.md` (D82–D88); the equity side keeps `docs/charter.md`,
`docs/plan_phase0a.md` and `specs/calibration_spec.yaml`, which Phase 0B does not modify. Where a
fact is not in [G], this document says "not specified in [G]". Page numbers are PDF page numbers.

## 1. Phase 0B question and required product [G p.2]

| Phase | Question | Required product |
|---|---|---|
| 0B | Does the engine account correctly for the target crypto market? | Historical universe, crypto baselines, event ledger |

The recommended starting configuration for 0B [G p.2]: "use one venue, linear stablecoin-margined
perpetuals, hourly source bars, and daily decisions at first. Aim for at most 50 eligible contracts;
allow fewer in early history. Retain spot only where it supports an explicit spot benchmark or a
fully funded two-leg carry simulation. Do not substitute spot prices into a perpetual return
series." Build with Python, Parquet, DuckDB or Polars, a small vectorized engine and SQLite, and
"add an independent event replay before promoting candidates" [G p.2]. These are recommended project
choices, not vendor requirements [G p.2].

Phase 0B is **not an alpha search**: no LLM, no strategy search, no learned parameters. Its three
baselines are fixed, deterministic rules whose purpose is "to validate mechanics and provide a
target-market baseline" [G p.15, 16]; "no numerical correlation with the published factor is
required when the samples and instruments differ" [G p.15]. Crypto work is permitted "after the
shared engine passes and limitations are documented, provided no unverified equity data or learned
equity parameters determine crypto search settings" [G p.12] — Gate A1 evidence, WP3 v1.3 and the
runner oracle are the 0A engine evidence, E1–E3 are the documented limitations, and every 0B
setting comes from `specs/crypto_spec.yaml` alone.

## 2. What counts as success [G p.2]

Quoted from [G p.2]:

> Each phase ends with a signed gate record containing the source snapshot, code version, checks
> performed, exceptions, decision, and next permitted work. The same person may fill every role, but
> the artifacts should allow another researcher to reproduce the decision.

and, binding on every verdict:

> Insufficient independent evidence must not be converted into a positive result by relaxing a
> threshold.

For 0B the gate record is produced by PB6 in `reports/gate_b/`.

## 3. Gate B: the two sub-gates [G p.34]

The gate ledger rows for Phase 0B, quoted verbatim from [G p.34]:

| Gate | Required evidence | Decision if missing |
|---|---|---|
| B1: market data | Historical symbols, eligibility ledger, gap classification | Restrict the sample or market branch explicitly. |
| B2: mechanics | Funding/mark/fee ledger, contract rounding, independent replay | Block crypto strategy promotion. |

The two rows are independent conclusions, as Gate A1/A2/A3 are: B1 answers "was this exact
instrument tradable on this exact date?" [G p.14], B2 answers "does the accounting reconcile?"
[G p.17, 19]. Neither compensates for the other, and a missing B1 restricts the sample or the market
branch **explicitly** rather than silently; a missing B2 blocks crypto strategy promotion.

## 4. Gate-B acceptance list (condensed from plan PB6)

The Gate B record passes only when all nine hold:

1. The record regenerates bit-identically from its manifest — and that alone is **not** sufficient.
2. The B1 and B2 rows appear with their `[G p.34]` "decision if missing" text.
3. The parity tolerance actually applied is stated, with the largest observed per-event residual and
   the materiality-cap check (PD13).
4. The engine-agreement difference decomposition reports a verdict per component — timing, fills,
   rounding, costs, margin events — and states that unexplained residuals block promotion [G p.19].
5. The LTW-LIMITED exception and every open exception appear on page one **and** in the appendix in
   the `[G p.34]` narrow form: missing evidence, claim prevented, work still permitted, fallback,
   closure condition.
6. Sign-off roles, names and dates are recorded per the `[G p.34]` model (section 5).
7. Every baseline verdict traces to frozen artefacts: spec hash, code commit, snapshot ids [G p.16].
8. The `[G p.36]` enduring rule is quoted verbatim in the record: "every reported return must connect
   to a known data version, a permitted decision, an actual simulated holding and a recorded
   selection history."
9. Verdicts are labelled `VENUE ADAPTATION` with venue, sample and specification version [G p.15];
   "Gate B can pass the venue engine while marking exact LTW replication LIMITED" [G p.15].

## 5. Who signs what [G p.34]

Quoted from [G p.34]:

> The data reviewer signs snapshots and mappings; the implementation reviewer signs deterministic
> fixtures; the statistical reviewer signs split, null and inference code; the final reviewer signs
> holdout access and disposition. A solo developer can perform these reviews at different times
> using fresh checklists, but should seek an independent review before presenting strong
> performance claims.

| [G p.34] role | Signs | Relevance to Phase 0B |
|---|---|---|
| Data reviewer | Snapshots and mappings | Binance archive/REST snapshots, the instrument master, the source-by-instrument coverage matrix (PB1, PB2) |
| Implementation reviewer | Deterministic fixtures | Crypto hand fixtures, the ledger parity and the engine-agreement decomposition (PB3, PB4, PB6) |
| Statistical reviewer | Split, null and inference code | Not specified in [G] for 0B. 0B has no split, null or inference code: the three baselines are fixed rules and the 0B numbers are descriptive. Metric functions are checked by tests; whether this reviewer signs them: not specified in [G]. |
| Final reviewer | Holdout access and disposition | Not applicable to 0B: there is no holdout partition (the crypto split is locked in 0C). |

Named individuals for each role: not specified in [G]. The same person may fill every role **at
different times, using fresh checklists** [G p.2, 34]. Plan section 2.1 maps automated agents onto
this model; **agent output is verified by the main session and signed off by the user, and does not
by itself constitute a sign-off** [G p.34]. The PB6 record names who signed what and when.

## 6. Evidence-label rule [G p.3]

Quoted from the boxed rule on [G p.3]:

> Evidence labels: bracketed references support factual or research claims. Uncited recipes,
> numerical cutoffs, schedules, and budgets are proposed project defaults. Freeze them before
> viewing candidate results.

Consequences for Phase 0B:

- Every crypto number cites a [G] page or is one of the PD1–PD29 proposed defaults frozen by the
  controller on 2026-10-11 under the user's AFK mandate, each carrying "user review pending" and
  recorded in `specs/crypto_spec.yaml` and `docs/decision_log.md` (D82).
- The spec is frozen **after PB1's coverage audit and before any baseline number is viewed** [G p.3,
  16, 35]; nothing changes afterwards without a new version and a written reason [G p.9].
- [G p.37] adds that "the recipes and thresholds in this guide are proposed implementation choices
  unless attributed explicitly", and that no performance results or completed gate certifications
  are asserted.

## 7. Cash-and-carry is not a guaranteed funding yield (C4) [G p.3]

Quoted from [G p.3]:

> Fourth, cash-and-carry is not a guaranteed funding yield. Funding can change sign, schedules vary,
> basis can move, and separate accounts can liquidate despite a market-neutral aggregate position.
> This guide records actual funding events and capital committed to both legs.

For 0B: the carry baseline records actual funding settlements and the capital committed to both legs
(PD16: 0.5E spot + 0.65E separate collateral = 1.15E committed, no borrowed capital), reports
returns on that committed capital ([G p.9] denominator rule), and is framed as financing and limits
to arbitrage, not a constant yield [G p.16]. The conflict row is C4 in `docs/traceability.md`.

## 8. Out of scope (plan section 11)

- Phase 0C–1: LLM or agentic search, the strategy DSL, null campaigns, power curves, candidate
  promotion [G p.2, 32].
- Paper and live trading: the handoff only; "live deployment requires a separate current eligibility
  review" [G p.13, 31]. The [G p.13] Turkey legal/tax discussion is not refreshed.
- Inverse contracts ([G p.17] different payoff formula) and any second venue (one venue, one
  contract convention, [G p.13]).
- Historical open interest as a required feature (the documented endpoint exposes only the latest
  month) [G p.13].
- The spot-only branch except on its frozen measurable trigger, and then only as a labelled spot
  long/cash study that leaves the perpetual branch unvalidated [G p.13, 16].
- Minute/tick histories, options, order-book reconstruction, multi-venue routing, reinforcement
  learning and a full filings warehouse [G p.32]; the [G p.19] realistic delayed/finer-data replay
  cannot run on sub-hourly data and is carried as the narrow exception E5.
- Numerical LTW replication, any "total crypto market return" label and any "size factor" label for
  a volume sort [G p.15].
- Crypto live P&L, exchange keys and any authenticated trading API: 0B uses public archive and REST
  data only.

## 9. Related documents

- `docs/plan_phase0b.md` (frozen plan, D82–D88)
- `specs/crypto_spec.yaml` (v1, DRAFT_v1) and `specs/pb0_design.md`
- `docs/traceability.md` (0B provision rows T75+, threshold register H36+, C4)
- `docs/exceptions.md` (E4, E5), `docs/data_license_register.md` (Binance, Kraken rows)
- `docs/decision_log.md` (D82–D88), `docs/status.md` (controller journal)
