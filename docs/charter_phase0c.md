# AI Quant Phase 0C Charter

Status: **C0a deliverable, dated 2026-10-11 — DRAFT.** Scope: **Phase 0C only** (reject noise: null
certification and the search skeleton, through Gate C). Two measured items are reserved for **C0b**
and carry the marker **`C0B-MEASURED`**: the partition lock's coverage evidence from PB1's
source-by-instrument matrix, and MERNE from the PB5 baseline report (`docs/plan_phase0c.md` C0;
see section 9). This charter, `docs/search_protocol.md` and `specs/search_spec.yaml` are **not
valid for campaign use** while the spec's status is `DRAFT_v1`; the mechanical refusal is
`aiquant.search.spec.require_frozen` (campaigns must load with `load_frozen_search_spec`), and the
loader refuses every status other than `FROZEN_v1`.

Sources: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (39 pp.,
v1.0, 4 Oct 2026). **[O]** = the original report *AI Quant.pdf*, applicable only where [G] is
silent. The authority for this phase is the frozen plan `docs/plan_phase0c.md` (D89–D94); the 0A
documents (`docs/charter.md`, `docs/plan_phase0a.md`, `specs/calibration_spec.yaml`) and the 0B
documents (`docs/charter_phase0b.md`, `docs/plan_phase0b.md`, `specs/crypto_spec.yaml`) are not
modified by Phase 0C. Where a fact is not in [G], this document says "not specified in [G]". Page
numbers are PDF pages (= printed footer "NN / 39").

## 1. Phase 0C question and required product [G p.2]

| Phase | Question | Required product |
|---|---|---|
| 0C | Does the entire search process reject false discoveries? | Repeated null campaigns, power curve, leakage tests |

Phase 0C is **not an alpha search** [G p.2]. No real discovery performance may be viewed: "Null
testing needs the actual search skeleton, so implement a minimal proposer/compiler loop before null
certification, **without exposing it to real discovery performance**" [G p.32]. The LLM proposer is
Phase 1 [G p.28]; 0C uses a scripted proposer behind the same interface. The search runs on the 0B
crypto data and the 0B cost/portfolio conventions; DSR, PBO, CPCV and the block bootstrap are
**complementary diagnostics** [G p.3] to implement and null-test, never acceptance thresholds beyond
the frozen gates [G p.22, 23].

## 2. What counts as success [G p.2]

Quoted from [G p.2]:

> Each phase ends with a signed gate record containing the source snapshot, code version, checks
> performed, exceptions, decision, and next permitted work. The same person may fill every role, but
> the artifacts should allow another researcher to reproduce the decision.

and, binding on every verdict [G p.2]:

> Insufficient independent evidence must not be converted into a positive result by relaxing a
> threshold.

A phase can legitimately end REJECT or INCONCLUSIVE; a clean account of why the search found nothing
is a complete outcome [G p.28, 31, 34]. For 0C the gate record is produced by C6 in
`reports/gate_c/` (layout and schema fixed by C0a; `reports/gate_c/record_schema.json`).

## 3. Gate C: the two sub-gates [G p.34]

The gate ledger rows for Phase 0C, quoted verbatim from [G p.34]:

| Gate | Required evidence | Decision if missing |
|---|---|---|
| C1: leakage | Forbidden operators and sealed-path access fail safely | Block all real search. |
| C2: errors/power | Fresh-seed campaign bounds, planted-signal recovery | Repair or retain a smaller certified budget. |

The two rows are independent conclusions: C1 is structural (the mandatory [G p.24] traps and the
sealed boundary fail safely), C2 is statistical (fresh-seed campaign error bounds and measured
planted-signal recovery). Neither compensates for the other. A missing C1 **blocks all real search**;
a missing C2 results in repairing the procedure or retaining a **smaller certified budget**, never a
larger claimed one. Gate C is decided **per principal null design**; a pooled bound is reported for
information only and cannot rescue a failing design (PD38). On failure: "freeze real search,
diagnose the earliest incorrect gate, repair it and recertify with untouched seeds" [G p.25].

## 4. Who signs what [G p.34]

Quoted from [G p.34]:

> The data reviewer signs snapshots and mappings; the implementation reviewer signs deterministic
> fixtures; the statistical reviewer signs split, null and inference code; the final reviewer signs
> holdout access and disposition. A solo developer can perform these reviews at different times
> using fresh checklists, but should seek an independent review before presenting strong performance
> claims.

| [G p.34] role | Signs | Application in Phase 0C |
|---|---|---|
| Data reviewer | Snapshots and mappings | The partition lock's coverage evidence (PB1 matrix digest; C0b), the locked 0B releases and the eligibility ledger used by the evaluator |
| Implementation reviewer | Deterministic fixtures | The 0C hand fixtures (`tests/fixtures/hand/c*/`), the campaign runner's determinism and the Gate C record's bit-identical regeneration |
| Statistical reviewer | Split, null and inference code | The C4 statistics, the C5 world generators and the C6 certification/power runs — exercised **before** the certification campaigns (a fresh checklist pass; plan section 2) |
| Final reviewer | Holdout access and disposition | The seal, the one-time receipt and the access-control suite; in 0C the real holdout is never read (the seal is exercised on synthetic holdouts) [G p.24] |

Named individuals for each role: not specified in [G]. Recorded reading (plan ambiguity 11): the
same person may fill every role **at different times with fresh checklists**, and the Gate C record
states that **no independent review is claimed**; "should seek an independent review before
presenting strong performance claims" [G p.34] is a **Phase 1 obligation**, not a 0C claim. Agent
output is verified by the main session and signed off by the user; it is not a sign-off [G p.34].

## 5. Evidence-label rule [G p.3]

Quoted from the boxed rule on [G p.3]:

> Evidence labels: bracketed references support factual or research claims. Uncited recipes,
> numerical cutoffs, schedules, and budgets are proposed project defaults. Freeze them before
> viewing candidate results.

Consequences for Phase 0C:

- Every 0C number cites a [G] page or is one of the PD30–PD52 defaults frozen by the controller on
  2026-10-11 under the user's AFK mandate, each carrying "user review pending", carried in
  `specs/search_spec.yaml` and registered in `docs/traceability.md` (H91+). A rule that plan section
  5 leaves open is labelled `proposed default — frozen by controller, user review pending (C0a)`.
- The spec is frozen (`DRAFT_v1` → `FROZEN_v1`) **before the first calibration campaign and before
  any result is viewed** [G p.3, 25], with MERNE evidence (C0b) and the generator parameters (C5)
  filled; nothing changes afterwards without a new version and a written reason [G p.9].
- The ten [G p.35] `search`/`certification` manifest values are transcribed **verbatim** and diff
  clean against the PDF once (C0 acceptance); the values and the C0B-MEASURED placeholders are
  asserted by `tests/unit/search/test_search_spec.py`.
- [G p.37] adds that the guide's recipes and thresholds are proposed implementation choices unless
  attributed explicitly, and that no performance results or completed gate certifications are
  asserted.

## 6. The prospective region [G p.21]

Quoted verbatim from [G p.21]:

> Future observations after the final freeze form the prospective region. A modern LLM may know
> historical events despite date/ticker masking. Consequently, a sealed historical test controls
> project access but cannot establish that the model had no prior knowledge; prospective paper
> evaluation remains distinct evidence.

Consequences for Phase 0C: the prospective region is **defined and never populated** in 0C (paper
evaluation is Phase 1, [G p.31]; plan section 11); the sealed historical holdout is never read in
0C; and the limitation above is stated on the Gate C record's first page (C1/C2 evidence
[G p.34]) — a pass of C1 means "project access was structurally controlled", never "the model had no
prior knowledge".

## 7. The null is generated, not shuffled [G p.24]

Binding on every 0C generator (the one recorded conflict of the plan's Context section):

> Independently shuffling every cell destroys cross-sectional dependence and gives unrealistically
> easy statistical tests.

and, for funding:

> A dataset with deterministic positive carry contains an exploitable structure and is not a clean
> no-edge test. Keep a separate economic-friction stress world for that case.

0C regenerates coherent prices, features, volume and funding from the simulated return path (shared
market shocks; a martingale built from properly mean-adjusted log innovations); permutation is used
only inside the cross-sectional null, within date and comparable liquidity/risk groups, preserving
eligibility [G p.24]. Synthetic holdouts are used to exercise the freeze/seal path; the real sealed
market holdout is never consumed to debug tests [G p.24].

## 8. Out of scope (plan section 11)

- The LLM proposer and any real discovery search: Phase 1 [G p.28]; 0C's scripted proposer exists
  only to make the pipeline runnable and certifiable, and no real discovery performance is viewed
  [G p.32].
- The sealed holdout's **single real use**: Phase 1's final freeze [G p.21, 31]; 0C implements the
  seal, the receipt and the access-control tests without ever reading the real holdout.
- The prospective region's evaluation (paper evaluation and the [G p.31] handoff) and the
  event-ledger replay of finalists: Phase 1; 0C defines the prospective region but populates
  nothing.
- Text/news, on-chain data, open-interest features and complex machine learning: deferred
  [G p.28, 32].
- Live and paper trading, exchange keys, venue eligibility, UI: unchanged from 0B's out-of-scope
  list.
- Any second venue or inverse contracts (0B's scope boundary stands).
- Independent external review before strong performance claims [G p.34]: an obligation recorded for
  Phase 1, not performed in 0C.
- Real-data search, budget scale-up beyond the certified budget, and any use of equity data (0C
  consumes 0B artefacts only) [G p.32].

## 9. C0a/C0b split and the C0B-MEASURED placeholders

C0 is split by the plan: **C0a** (charter, protocol, spec DRAFT, registers — completable before the
measured inputs) and **C0b** (after PB1/PB5). The two measured blocks below carry the greppable
marker `C0B-MEASURED` in the spec, the protocol and the traceability register, and carry **no
value** until C0b fills them (missing is never zero [G p.7]):

1. **The partition lock's coverage evidence** — the digest of PB1's source-by-instrument matrix
   restricted to the partition evidence, the market-data cutoff (the last date meeting the coverage
   rules) and the first discovery date [G p.21] / PD30.
2. **MERNE** — the measured discovery-region daily cost drag of the frozen 0B cross-sectional
   momentum baseline at 1x costs, from the PB5 baseline report, and the MERNE value derived from it
   (2×) [G p.25] / PD46.

While these are unfilled the spec's status is `DRAFT_v1` and no campaign may run on it; C0b
completes the lock, fills both rows and freezes nothing by itself — the freeze is a controller act
after Gate B (plan section 9).

## 10. Related documents

- `docs/plan_phase0c.md` (frozen plan, D89–D94); `docs/plan_phase0a.md` §2/§6 (operating model and
  test layers)
- `docs/search_protocol.md` (the [G p.35] SEARCH PROTOCOL record; the frozen decision function)
- `specs/search_spec.yaml` (v1, DRAFT_v1) and `specs/c0_design.md`
- `docs/traceability.md` (0C provision rows T140+, threshold register H91+)
- `docs/future_info_access_policy.md` (§5–§7 extended by the protocol's access rules)
- `docs/exceptions.md` (the register continues at E6; no exception is opened at drafting),
  `docs/decision_log.md` (the D-log stood at D114 when this charter was drafted; the controller's
  subsequent acceptance rows (D115–D121: 0B/0A checkpoints) are 0B-side decisions, so the first 0C
  decision takes the next free row as of that moment — PD48's re-read discipline, recorded in
  `specs/c0_design.md` C0a-12, applies exactly as for T140/H91)
- `reports/gate_c/README.md` and `record_schema.json` (the C6 record contract)
