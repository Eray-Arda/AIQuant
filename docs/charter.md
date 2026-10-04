# AI Quant Phase 0A Charter

Status: WP0 deliverable, dated 2026-10-04. Scope: **Phase 0A only** (equity validation through Gate A).

Sources: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (39 pp., v1.0, 4 Oct 2026). **[O]** = the original report *AI Quant.pdf* (27 pp.). The approved plan is `docs/plan_phase0a.md`. Where a fact is not in [G], this document says "not specified in [G]". Page numbers are PDF page numbers (they equal the printed footer "NN / 39").

## 1. Phase 0A question and required product [G p.2]

| Phase | Question | Required product |
|---|---|---|
| 0A | Can the implementation reconstruct known equity signals? | Fixed factor recipes, audited data, reconciliation report |

Following [G p.32], the "Foundation and adapters" work package (source manifests, schemas, calendars, tiny ledger fixtures) is part of this plan. Phase 0A cannot exist without it, and it becomes the shared engine for Phase 0B.

Recommended starting configuration for 0A [G p.2]: daily US equities and monthly equity portfolios. Build with Python, Parquet, DuckDB or Polars, a small vectorized engine and SQLite for registry metadata [G p.2]. These are recommended project choices, not vendor requirements [G p.2].

Phase 0A is **not an alpha search**. It uses no LLM, runs no strategy search and makes no performance claims. "The deliverable is a reconciliation report, not a claim of equity alpha" [G p.12]. "A fixed known factor can lose money in the observed period. Phase 0A does not fail because its recent Sharpe is negative. It fails when the holdings, temporal logic or arithmetic cannot be justified, or when a material benchmark discrepancy remains unexplained" [G p.10].

## 2. What counts as success [G p.2]

Quoted from [G p.2]:

> Phase 0 establishes implementation credibility within documented data limits. [...] Insufficient independent evidence must not be converted into a positive result by relaxing a threshold.
>
> Each phase ends with a signed gate record containing the source snapshot, code version, checks performed, exceptions, decision, and next permitted work. The same person may fill every role, but the artifacts should allow another researcher to reproduce the decision.

("A valid final decision can be PASS TO PAPER, REJECT, or INCONCLUSIVE" is stated in [G p.2] for Phase 1; it is not a Phase 0A outcome.)

For 0A the gate record is produced by WP13 in `reports/gate_a/` (plan section 5).

## 3. Gate A: three independent conclusions [G p.12]

Gate A reports three conclusions. They are independent: one cannot compensate for another.

1. **ENGINE PASS.** "Requires every deterministic fixture to match the reference within a specified tolerance, zero future-dependent decisions, reproducible output hashes, and reconciliation of all ledger cash flows. Use absolute return tolerance 1e-10 for small Float64 fixtures; investigate larger production rounding differences at their actual cash scale." [G p.12]
2. **BENCHMARK STATUS.** "MATCHED, APPROXIMATE or UNRESOLVED per factor. Under identical data and methodology, unexplained differences are a defect. Under SimFin substitutions, preregister investigation alerts such as correlation below 0.7 or volatility ratio outside 0.5-2.0; these are triage rules, not universal academic acceptance thresholds. Investigate alerts even if performance is attractive." [G p.12]
3. **DATA STATUS.** "SUFFICIENT or LIMITED for each task. Unresolved vintage coverage cannot pass a full PIT claim. Permit crypto work after the shared engine passes and limitations are documented, provided no unverified equity data or learned equity parameters determine crypto search settings." [G p.12]

Gate ledger rows relevant to 0A [G p.34]:

| Gate | Required evidence | Decision if missing |
|---|---|---|
| A1: arithmetic | Cash/holdings fixtures, corporate actions, drifted turnover, repeatable outputs | Stop shared-engine work until corrected. |
| A2: information | Versioned filings, as-of joins, future-perturbation tests | Limit or exclude fundamental-factor claims. |
| A3: comparison | Fixed recipes, common-date plots, discrepancy attribution | Mark the relevant factor unresolved; do not tune it to fit. |

Preserve the original failed results, subsequent repairs and changed data versions in the registry [G p.12].

## 4. Evidence-label rule [G p.3, bottom box]

> Evidence labels: bracketed references support factual or research claims. Uncited recipes, numerical cutoffs, schedules, and budgets are proposed project defaults. Freeze them before viewing candidate results.

Consequences for this project:
- Every number in code or specs cites a [G] page or is listed as a "proposed default" in `specs/calibration_spec.yaml` and in the threshold table of `docs/traceability.md`.
- Proposed defaults are frozen and signed off before any performance is viewed [G p.3, 9].
- [G p.37] adds: "The recipes and thresholds in this guide are proposed implementation choices unless attributed explicitly," and that no performance results, candidate discoveries or completed gate certifications are asserted.

## 5. Ground rules (copied from plan section 1; apply to every agent and work package)

1. **Precedence:** [G] over [O]. Where they conflict, [G] wins and the conflict is logged in `docs/traceability.md`. Known instances:
   - The >0.9 correlation gate [O p.25] is replaced by decomposition plus triage alerts [G p.3, 12].
   - Quarterly holdout batches are replaced by one historical holdout use [G p.3].
2. **No invented numbers.** Every threshold in code must cite a [G] page, or be listed as a *proposed project default* in `calibration_spec.yaml`. Proposed defaults are frozen and signed off before any performance is viewed [G p.3, 9].
3. **Do not assume coverage.** Coverage is a measured output [G p.13]. If a case cannot be found in the export, record the gap; never substitute a current survivor [G p.5].
4. **Missing is not zero.** Every missing value carries a reason code: `pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown` [G p.7].
5. **Immutability.** A refreshed vendor file is a new snapshot, and old evidence is never overwritten [G p.5]. Corrections produce new versions [G p.7]. Failed results are preserved [G p.12].
6. **No tuning toward a benchmark.** A recipe change needs a new spec version plus a written reason, never "to improve a disappointing correlation" [G p.9, 10, 34].
7. **Determinism.** Any nondeterminism is a defect, never a "flaky test". This overrides test-master's "add retry logic" advice.
8. **Licensing.** SimFin raw data and any restricted data never enter git. The JKP license (CC BY-NC 4.0 data) and the SimFin retention terms go into `docs/data_license_register.md` [G p.4, 38].

Page anchors for rule 6: [G p.9] ("it is not a way to improve a disappointing correlation"), [G p.10] ("Never select the version that happens to correlate best and call it the preregistered reconstruction") and [G p.34] (A3: "do not tune it to fit").

### Conventions pinned by WP0 (plan section 5 WP0)

- Storage timestamps are UTC [G p.7, 35 `clock: UTC`], with explicit units in names.
- Returns are stored as decimals, with percent-to-decimal conversion applied exactly once [G p.12].
- Float64 for returns and statistics; the final ledger uses Decimal or checked precision [G p.7].
- Execution: signal at the last close of month m, targets frozen, execution at the next session's open with costs; a separate gross close-to-close academic-comparison path is labelled [G p.8].

## 6. Roles and who signs what [G p.34]

Quoted from [G p.34]:

> The data reviewer signs snapshots and mappings; the implementation reviewer signs deterministic fixtures; the statistical reviewer signs split, null and inference code; the final reviewer signs holdout access and disposition. A solo developer can perform these reviews at different times using fresh checklists, but should seek an independent review before presenting strong performance claims.

| [G p.34] role | Signs | Relevance to Phase 0A |
|---|---|---|
| Data reviewer | Snapshots and mappings | Source snapshots, identifier map, entitlement audit (WP1, WP4, WP5) |
| Implementation reviewer | Deterministic fixtures | Hand fixtures and engine parity, Gate A1 (WP3) |
| Statistical reviewer | Split, null and inference code | Not specified in [G] for 0A. Phase 0A has no split/null/inference code. Metric functions in WP12 are checked against hand values by tests. Whether this reviewer signs them: not specified in [G]. |
| Final reviewer | Holdout access and disposition | Not applicable to 0A: there is no holdout partition (no performance search). |

Named individuals for each role: not specified in [G]; each Gate A record names who signed which role and when. The same person may fill every role [G p.2, 34]. Plan section 2.1 maps automated agents (fixture-author, builder, tester, fixer, reviewer) onto this model; agent output is verified by the main session and signed off by the user, and does not by itself constitute a sign-off.

Sign-offs the user must give before any performance is computed are listed (UNRESOLVED) in `docs/traceability.md`, section 3.2.

## 7. Next permitted work after Gate A [G p.12]

Crypto work (Phase 0B) is permitted after the shared engine passes and limitations are documented, provided no unverified equity data or learned equity parameters determine crypto search settings [G p.12]. The equity evidence must retain its limitations [G p.4].

## 8. Out of scope (plan section 9)

Phase 0B, Phase 0C and Phase 1, and any crypto acquisition. No LLM or agentic search, no DSL, no null campaigns, no quarterly fundamentals, no paper or live trading, and none of [O]'s Turkey legal/tax items (not refreshed per [G p.13]).

## 9. Related documents

- `docs/plan_phase0a.md` (approved plan)
- `docs/traceability.md` (provision-to-module-to-test map, [G]-vs-[O] conflicts, threshold register, sign-off items)
- `docs/data_license_register.md`
- `docs/decision_log.md`
- `docs/exceptions.md`
- `docs/future_info_access_policy.md`
