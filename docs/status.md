# AIQuant — Status

This page is the public status summary for the programme. Detailed decision provenance lives in
[`docs/decision_log.md`](decision_log.md); open limitations live in
[`docs/exceptions.md`](exceptions.md).

## Current milestone

- **Phase 0A (equity validation): complete with documented limitations.** The fixed factor recipes,
  point-in-time data model and deterministic engines were verified against manifest-locked
  fixtures and independent oracles.
- **Phase 0B (crypto mechanics): complete with documented limitations.** The perpetual universe,
  funding/mark/fee ledger, frozen baselines and slow-reference/fast-engine parity were verified.
- **Phase 0C (false-discovery control): complete.** Null worlds, power calibration, leakage tests,
  the typed DSL, campaign runner and sealed holdout boundary passed Gate C.
- **Phase 1 (controlled search): closed as a measured null discovery.** No candidate survived the
  frozen gates; the shortlist is empty and the historical holdout remains `never_used`.
- **Paper trading and UI:** the paper-trading harness is operational over the frozen PB5 baseline
  rules, and the read-only admin console renders the committed evidence and live registry state.

No live trading, brokerage integration, exchange keys or order routing are part of this project.

## Gate status

| Gate | Status | Evidence |
|---|---|---|
| **Gate A — equity validation** | `accept_gate_a_with_documented_limitations`; A1 and A2 satisfied, A3 partially satisfied with exception | Early equity reports were removed from the public repository for data-licensing reasons; the decision and exceptions are recorded in the decision log and `docs/exceptions.md` |
| **Gate B — crypto mechanics** | `accept_gate_b_with_documented_limitations`; B1 satisfied, B2 partially satisfied with exception | [`reports/gate_b/gate_b.md`](../reports/gate_b/gate_b.md) |
| **Gate C — reject noise** | `proceed_to_phase_1_at_certified_budget`; recertified after the funding-panel vocabulary update | [`reports/gate_c/gate_c.md`](../reports/gate_c/gate_c.md) |
| **Phase 1 — controlled search** | `null_discovery`; empty shortlist; holdout `never_used` | [`reports/phase1/phase1_record.md`](../reports/phase1/phase1_record.md) |
| **Paper run** | Harness demonstration over the frozen PB5 baseline rule set (not evidence for a discovery) | [`reports/paper/paper_run.md`](../reports/paper/paper_run.md) |

Gate records are written unsigned with explicit `CONTROLLER-SIGNOFF-REQUIRED` markers; sign-off
rows remain reserved.

## Evidence in this repository

- [`reports/gate_b/`](../reports/gate_b/) — Gate B record, schema and supporting checks.
- [`reports/gate_c/`](../reports/gate_c/) — Gate C record, evidence files, recertification and
  frozen search-fit evidence.
- [`reports/pb1/`](../reports/pb1/), [`reports/pb2/`](../reports/pb2/),
  [`reports/pb5/`](../reports/pb5/) — Binance-derived archive manifests, universe audit and frozen
  baseline reports.
- [`reports/phase1/`](../reports/phase1/) — Phase 1 record, shortlist freeze and manifest.
- [`reports/paper/`](../reports/paper/) — paper-run record and manifest.
- [`specs/`](../specs/) — frozen calibration, crypto and search specifications plus design docs.
- [`docs/decision_log.md`](decision_log.md), [`docs/exceptions.md`](exceptions.md) — decision
  provenance and the open exceptions E1–E5.

Raw vendor data and the original planning PDFs are not included. Early equity reports derived from
SimFin, JKP and Kenneth French data, plus a small Binance REST fixture and additional records with
unverified redistribution terms, were removed before public release. See
[`THIRD_PARTY_DATA_NOTICES.md`](../THIRD_PARTY_DATA_NOTICES.md) and
[`docs/data_license_register.md`](data_license_register.md).

## Known limitations

- **E1 — original-vintage fundamentals:** SimFin FREE exports contain latest-restated rows rather
  than as-first-reported vintages, so a full point-in-time fundamental claim is not made.
- **E2 — raw equity prices:** split-adjusted prices reconstruct raw closes within a rounding band;
  ambiguous or unsupported split cases are flagged.
- **E3 — historical market equity:** reliable historical share counts are unavailable, so value
  and size-weighted factor conclusions are limited.
- **E4 — crypto size replication:** no trustworthy point-in-time market-capitalisation panel is
  available; crypto baselines are labelled `VENUE ADAPTATION`.
- **E5 — finer execution data:** no sub-hourly bars are acquired; execution realism is limited to
  the declared hourly-bar delay stress.

See [`docs/exceptions.md`](exceptions.md) for the narrow statement of each exception, what claim it
prevents and its closure condition.

## Reproducibility

All reproducible checks, fixture oracles and local validation run with:

```bash
uv sync --frozen
make check
```

Committed records are designed to regenerate deterministically; see [`docs/plan_phase1.md`](plan_phase1.md)
and [`docs/verification_log.md`](verification_log.md) for the evidence discipline and verification
record.
