# AI Quant Phase 0C Charter

Status: **C0a deliverable, dated 2026-10-11; completed by C0b's measured freeze, 2026-10-15.** Scope:
**Phase 0C only** (reject noise: null certification and the search skeleton, through Gate C). The two
measured items reserved for **C0b** — the partition lock's coverage evidence from PB1's
source-by-instrument matrix, and MERNE from the PB5 baseline report (`docs/plan_phase0c.md` C0; see
section 9) — **are measured and bound into the spec**: `specs/search_spec.yaml` is **`FROZEN_v1`**
(canonical hash `93b9348c33d730a332240d8e01bc9d8bbae20069cfba46c3cc028660b939272a`), carrying
`partition.first_discovery_date = 2020-01-01`, `partition.market_data_cutoff = 2026-09-30`,
`partition.coverage_digest = a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165`, the
MERNE leaves (section 9), the C6-A3 draw procedure and the pinned certification-manifest identity;
the measured evidence is `reports/gate_c/c0b/` (section 9). The `C0B-MEASURED` marker is retired from
the spec, this charter and the protocol by that fill (it survives only as history in the traceability
register and `specs/c0_design.md`). **Campaign use is still gated mechanically**: the spec must load
as `FROZEN_v1` (`aiquant.search.spec.require_frozen`; campaigns load through
`load_frozen_search_spec`), the partition must be locked (`require_locked_partition`) and C5 must
fill the one leaf still `unresolved`, `generator.fitted_vector` (C5's, not C0b's —
`specs/c0_design.md` ambiguity 3).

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
  filled; nothing changes afterwards without a new version and a written reason [G p.9]. **Landed:**
  C0b's phase-2 freeze (2026-10-15) *is* the `DRAFT_v1` → `FROZEN_v1` transition, carrying the
  partition lock, MERNE and the pinned certification-manifest identity; `generator.fitted_vector` is
  still `unresolved` (C5 fills the generator parameters, `specs/c0_design.md` ambiguity 3), so the
  campaign gate remains `require_frozen` + `require_locked_partition` + C5's own fill.
- The ten [G p.35] `search`/`certification` manifest values are transcribed **verbatim** and diff
  clean against the PDF once (C0 acceptance); the values and the measured C0b blocks are asserted by
  `tests/unit/search/test_search_spec.py`.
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

## 9. C0a/C0b split and the measured C0b blocks

C0 is split by the plan: **C0a** (charter, protocol, spec DRAFT, registers — completable before the
measured inputs) and **C0b** (after PB1/PB5). The two blocks below were reserved in C0a with the
greppable marker `C0B-MEASURED`, carrying **no value** while unfilled (missing is never zero
[G p.7]); C0b measured them on 2026-10-15 and bound them into `specs/search_spec.yaml` with the
`DRAFT_v1` → `FROZEN_v1` transition. The measured record:

1. **The partition lock's coverage evidence** ([G p.21] / PD30) — measured from the committed PB1
   matrix (`reports/pb1/source_by_instrument.json`, whole-file SHA-256
   `a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165`, evidence-projection digest
   `f0fdd88519801f3b051c73f22c7c13477461145a2c54fe6201c4fb4ae66e1d45`; the digest leaf carries the
   whole-file hash): `partition.first_discovery_date = 2020-01-01`,
   `partition.market_data_cutoff = 2026-09-30` (the PD30 target date itself),
   `partition.coverage_digest = a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165`.
   The measured panel is 81 contiguous months (2020-01 … 2026-09) over all three required feeds; the
   discovery region 2020-01-01..2023-12-31 supports 8 non-overlapping six-month blocks (PD32's
   floor of 4 holds).
2. **MERNE** ([G p.25] / PD46) — the measured discovery-region (2020-01-01..2023-12-31, 1461
   calendar days; 1371 covered decision days) daily cost drag of the frozen 0B cross-sectional
   momentum baseline at 1x costs, from the frozen PB5 report (`reports/pb5/baselines.json`, SHA-256
   `2b12b896d61fe794e63d4d5d4df87a1e0db3e5af7d045ab123ea2ba9d64c9df5`, with
   `reports/pb5/baseline_freeze.json`, SHA-256
   `47742c946830825be51a577f1b7edf02e7194ce1db54a03e6ad407feb406cee7`), and the MERNE value derived
   from it (2×). Both leaves are exact fractions:
   `merne.measured_daily_cost_drag = 28588998051557201893224980295145112346904678601676784471707180660864753338501871551742112611525822527/75951715099784972047723289047360730105939598018206024188724243429635333117610791395840000000000000000000`
   (≈ 0.000376410170777541) and
   `merne.merne_value = 28588998051557201893224980295145112346904678601676784471707180660864753338501871551742112611525822527/37975857549892486023861644523680365052969799009103012094362121714817666558805395697920000000000000000000`
   (≈ 0.000752820341555082; the `≈` renderings are 18-significant-digit readings of the exact
   fractions, never the source). Every contributing item was read as published; the drag's precision
   provenance (128 exact and 1243 rounded readings in the 1371-item `daily_net_account_returns`
   series, per-series counts in `reports/gate_c/c0b/merne.json`) is recorded in the leaf's `note`.

The certification-manifest identity is pinned in the same fill (C6-R13): `SEED-0C-CERT-0001`,
frozen 2026-10-15T12:20:00Z, canonical SHA-256
`8027ad779d548eb89e046171ae9d4e1290babec2b675064c9b1fd92161747b4d`. The evidence set is
`reports/gate_c/c0b/` (`partition_lock.json`, `partition_lock.md`, `merne.json`, `merne.md`,
`manifest.json`). The freeze was performed by C0b at the controller's instruction through the
repository's own `c0b_cli` (`--phase freeze`), and the frozen spec is reproducible from the flip's
input of record: `tests/unit/search/test_c0b_manifest_and_freeze.py` replays the flip on
`tests/unit/search/c0b_spec_draft_v1.yaml` (whose raw and canonical hashes are the manifest's
`spec.sha256_before`/`sha256_before_canonical`) and byte-compares the result with the committed
`specs/search_spec.yaml` and every committed artifact.

## 10. Related documents

- `docs/plan_phase0c.md` (frozen plan, D89–D94); `docs/plan_phase0a.md` §2/§6 (operating model and
  test layers)
- `docs/search_protocol.md` (the [G p.35] SEARCH PROTOCOL record; the frozen decision function)
- `specs/search_spec.yaml` (v1, FROZEN_v1) and `specs/c0_design.md`
- `docs/traceability.md` (0C provision rows T140+, threshold register H91+)
- `reports/gate_c/c0b/` (the C0b measured record: the lock, MERNE and the pinned manifest)
- `docs/future_info_access_policy.md` (§5–§7 extended by the protocol's access rules)
- `docs/exceptions.md` (the register continues at E6; no exception is opened at drafting),
  `docs/decision_log.md` (the D-log stood at D114 when this charter was drafted; the controller's
  subsequent acceptance rows (D115–D121: 0B/0A checkpoints) are 0B-side decisions, so the first 0C
  decision takes the next free row as of that moment — PD48's re-read discipline, recorded in
  `specs/c0_design.md` C0a-12, applies exactly as for T140/H91)
- `reports/gate_c/README.md` and `record_schema.json` (the C6 record contract)
