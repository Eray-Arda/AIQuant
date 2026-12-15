# AIQuant

[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](pyproject.toml)
[![Node >= 22.5](https://img.shields.io/badge/node-%3E%3D22.5-green.svg)](ui/package.json)
[![Code license: MIT](https://img.shields.io/badge/code%20license-MIT-yellow.svg)](LICENSE)
[![Data artifacts: CC BY-NC-SA 4.0](https://img.shields.io/badge/data%20artifacts-CC%20BY--NC--SA%204.0-orange.svg)](THIRD_PARTY_DATA_NOTICES.md)

**Validation-first quantitative research infrastructure.** AIQuant turns market data into
reproducible, auditable evidence: point-in-time datasets, deterministic equity and crypto engines,
independent fixture oracles, explicit gate records, null-calibrated search, and a read-only
operations console.

The project is built around one rule: *insufficient evidence is never converted into a positive
result.* An LLM may propose hypotheses, but a deterministic evaluator, frozen decision rules and a
single-use holdout decide what counts as a discovery. A null result is a legitimate outcome.

> **Not investment advice.** This is research and verification software. It makes no alpha or
> performance claim, includes no live trading or exchange keys, and does not route orders.

## Contents

- [What is here](#what-is-here)
- [Design principles](#design-principles)
- [Architecture](#architecture)
- [Repository layout](#repository-layout)
- [Quick start](#quick-start)
- [Configuration and secrets](#configuration-and-secrets)
- [Common commands](#common-commands)
- [Read-only admin console](#read-only-admin-console)
- [Testing and determinism](#testing-and-determinism)
- [Current status](#current-status)
- [Documentation](#documentation)
- [Licensing and third-party data](#licensing-and-third-party-data)

## What is here

| Layer | What it does |
|---|---|
| **Market data adapters** | Immutable, provenance-recorded snapshots for SimFin, SEC EDGAR, Kenneth French, OSAP, JKP, Binance Vision/REST and Kraken (only sources actually acquired are used). |
| **Point-in-time data model** | Versioned releases, availability timestamps, restatements, explicit missing-value reasons (`pre_listing`, `no_trade`, `outage`, `terminated`, ...), and a SQLite trial/evidence registry. |
| **Deterministic engines** | Equity factor recipes, portfolio/account runner, corporate-action handling, and a slow reference + fast crypto perpetual ledger with funding, mark-price, fees, rounding and parity checks. |
| **Audits and gates** | Acquisition, entitlement, survivorship, split, universe and reconciliation audits that end in machine-readable, schema-validated gate records with explicit exceptions (E1–E5). |
| **Search and false-discovery control** | Typed strategy DSL and compiler, scripted and LLM proposer/critic interfaces, null worlds, planted-signal and leakage tests, power curves, frozen budgets, and a sealed single-use holdout. |
| **LLM proposer/critic** | OpenAI-compatible providers for hypothesis generation behind a frozen request/response contract; prompt/response hashes, model identity, tokens and cost are recorded. The proposer never computes statistics. |
| **Paper-trading harness** | Replays frozen rules through the crypto ledger over a validation window, with PNL books, reconciliation against baseline artifacts and `never_used` holdout enforcement. |
| **Admin console** | React/Vite read-only console over committed reports, campaign records and the live registry. Loopback-only, GET/HEAD only, no shell execution, no writes. |

### Programme phases

| Phase | Question | Deliverable |
|---|---|---|
| **0A — Equity validation** | Can the implementation reconstruct known equity signals? | Fixed factor recipes, audited data, reconciliation report, Gate A |
| **0B — Crypto mechanics** | Does the engine account correctly for the target crypto market? | Historical universe, funding/mark/fee ledger, frozen baselines, Gate B |
| **0C — Reject noise** | Does the entire search process reject false discoveries? | Repeated null campaigns, power curve, leakage tests, Gate C |
| **1 — Controlled search** | Does a bounded search produce a defensible new candidate? | Frozen-budget LLM-proposed campaigns, full trial record, holdout decision, Phase 1 record |
| **UI / Paper** | Can the evidence be inspected and replayed? | Read-only admin console and paper-trading replay harness |

## Design principles

- **Evidence before performance.** Pre-registered recipes, thresholds and budgets are frozen before
  results are viewed; every change needs a new version and a written reason.
- **No look-ahead by construction.** Availability-based point-in-time joins, future-perturbation
  tests and region-gated access paths separate discovery, validation and holdout.
- **Determinism is a requirement.** Any nondeterminism is treated as a defect. Committed outputs
  regenerate byte-identically, and any nondeterministic test is a bug — never a retry.
- **Two independent implementations.** Slow event-reference simulators and fast production engines
  are reconciled against hand-derived, manifest-locked fixtures and independent oracles.
- **Missing is not zero.** Every unavailable value has a typed reason code; absent artifacts say
  why they are absent.
- **AI proposes, deterministic code decides.** LLM output is proposal text only; every statistic
  comes from the evaluator, and critic verdicts cannot promote or veto a frozen-rule outcome.

## Architecture

```mermaid
flowchart LR
    A["Sources<br/>SimFin · SEC EDGAR · Binance · French · JKP"] --> B["Immutable snapshots<br/>+ SQLite registry"]
    B --> C["Point-in-time normalization<br/>availability · versions · reasons"]
    C --> D["Deterministic engines<br/>equity factors · crypto ledger"]
    D --> E["Audits, reconciliation<br/>and gate records"]
    E --> F["Bounded discovery<br/>DSL · nulls · LLM proposer · holdout seal"]
    F --> G["Committed evidence<br/>reports/"]
    G --> H["Read-only admin console<br/>ui/"]
    F --> I["Paper-trading harness"]
```

## Repository layout

```text
aiquant/
├── src/aiquant/
│   ├── adapters/       vendor/public-source clients and snapshot provenance
│   ├── storage/        immutable snapshots, releases, catalogs and reason codes
│   ├── pit/            point-in-time availability, statement versions, hindsight tests
│   ├── registry/       SQLite registry, lifecycle events and trial accounting
│   ├── engine/         reference simulator, vector engine, ledger and canonical hashing
│   ├── equity/         calendars, identifiers, returns, corporate actions, universe rules
│   ├── factors/        value, profitability, investment, momentum, low-vol, portfolios
│   ├── crypto/         instruments, eligibility, specs, universe audit, ledger, baselines
│   ├── audit/          acquisition, entitlement, splits, survivorship, universe counts
│   ├── gates/          Gate A/B records, checks and schema validation
│   ├── recon/          benchmark comparison and discrepancy attribution
│   ├── campaigns/      search campaign runner, budget ledger, calibration and Gate C
│   ├── search/         typed DSL, frozen search spec, proposer/critic providers, MERNE
│   ├── nulls/          null worlds, planted traps, leakage/friction generators
│   ├── holdout/        sealed single-use holdout boundary
│   ├── phase1/         real-campaign driver, Phase 1 record, paper-trading harness
│   └── runs/           equity runner reports and accounting-factor pipelines
├── specs/              frozen specs and per-work-package design documents
├── docs/               charters, plans, decision log, status journal, licence register
├── reports/            committed machine-readable gate records and aggregate reports
├── tests/              unit, integration, property, PIT, fixture oracles and repro tests
├── scripts/            reproducibility and shared-gate helpers
├── ui/                 React/Vite admin console and read-only Node data service
├── Makefile            reproducible workflows and the local gate (`make check`)
├── LICENSE             MIT licence for original code and documentation
├── LICENSES/           full texts and references for third-party data licences
└── THIRD_PARTY_DATA_NOTICES.md
```

## Quick start

### Requirements

- Python **3.11** with [`uv`](https://docs.astral.sh/uv/)
- `make`
- Node.js **>= 22.5** and npm (only for the UI/console)
- Local market data under `data/` is **not** included; the checks and fixture-based workflows run
  without network access or API keys.

### Install and run the local gate

```bash
git clone https://github.com/Eray-Arda/AIQuant.git
cd AIQuant
uv sync --frozen
make check
```

`make check` runs Ruff lint and format checks, `mypy --strict src`, the manifest-locked hand-fixture
oracles, and the pytest suite.

Build and explore the UI:

```bash
make ui                       # npm install + type-check + production build into ui/dist
make console                  # build and serve the read-only console at http://127.0.0.1:5174
```

For UI development:

```bash
cd ui
npm install
npm run index                 # refresh the artifact digest index
npm run dev                   # http://127.0.0.1:5173 (app + console data layer)
```

## Configuration and secrets

All credentials are read from the environment (or a gitignored `.env`); none are committed.
`data/` is gitignored and must never contain raw vendor data in version control.

| Variable | Purpose |
|---|---|
| `SIMFIN_API_KEY` | SimFin FREE-tier equity export acquisition |
| `SEC_USER_AGENT` | Identifying User-Agent for SEC EDGAR access (required by the adapter) |
| `AIQUANT_USER_AGENT` | Identifying User-Agent for SimFin, benchmark and exchange archive adapters |
| `OPENAI_API_KEY` | Optional live OpenAI-compatible proposer/critic calls |
| `DEEPSEEK_API_KEY` | Optional live DeepSeek proposer/critic calls |

Live LLM calls are opt-in (`--allow-live-call`); offline dry runs use the in-process fake provider
and need no key. Never put credentials in files, logs, notebooks or commits.

## Common commands

The `Makefile` documents the exact command behind each workflow. Commonly used targets:

| Command | Purpose |
|---|---|
| `make check` | Full local gate: lint, format check, strict typing, oracles, tests |
| `make fixtures` | Rebuild and verify deterministic engine fixture evidence |
| `make oracles` | Verify hand-fixture SHA-256 manifests and independent derivation oracles |
| `make search-spec` | Validate `specs/search_spec.yaml` and print its canonical SHA-256 |
| `make crypto-ledger` | Replay PB3/PB4 fixture ledgers through slow and fast engines |
| `make ui` | Install npm dependencies and build the static UI bundle |
| `make console` | Build and serve the read-only admin console on loopback |

Targets that acquire or process real data (for example `acquire-simfin`, `acquire-benchmarks`,
`acquire-sec`, `crypto-baselines`, `runner-*`, `paper`, `p2`) require the gitignored `data/` tree,
the relevant API credentials/User-Agent, and the frozen specs. Their comments in the `Makefile` and
the corresponding plans in `docs/` give exact arguments and prerequisites.

## Read-only admin console

The console in `ui/` is a viewer, not a second source of truth. It invents no number and
recalculates no statistic; every panel cites the artifact and digest it renders.

- **Activity:** what is running now, from `data/runs/jobs.json` (process liveness, log tails).
- **Trials / Findings:** every candidate and promotion state from a read-only copy of the registry.
- **Campaigns:** search campaign records and Gate C certification evidence.
- **Artifacts:** Gate B/C records, frozen baselines, Phase 1 record and paper-trading results.

The standalone service answers `GET` and `HEAD` only, binds to `127.0.0.1`, never executes a shell,
never writes to the repository, and serves only a closed allow-list of artifact paths. See
[`docs/ui.md`](docs/ui.md) for the full contract and tests.

## Testing and determinism

```text
tests/
├── unit/          per-module behaviour, API contracts and security invariants
├── integration/   fixture-replayed end-to-end pipelines and byte-identity checks
├── property/      Hypothesis-based invariants
├── pit/           point-in-time and future-information isolation tests
├── repro/         reproducibility and regression reproductions
└── fixtures/      hand-derived manifest-locked fixtures + synthetic and recorded samples
```

Highlights:

- Independent hand fixtures with `MANIFEST.sha256` locks and stdlib-only verification oracles.
- Two-engine parity (slow reference vs fast engine) with declared rounding tolerances and residual
  decomposition.
- Two-run byte-identical artifact checks; no retries or "flaky" exceptions.
- Leakage, region-access, holdout-seal and read-only-console invariants asserted by tests.

## Current status

The programme has completed equity validation (0A), crypto mechanics (0B), false-discovery
certification (0C) and a bounded Phase-1 search. The Phase-1 record is a **measured null discovery**:
no candidate survived the frozen gates, the shortlist is empty, and no promotion is claimed. The
paper harness demonstrates the frozen baseline rules only; the historical holdout remains
`never_used`.

Some early SimFin-, JKP- and French-derived reports and the original reference PDFs were removed
from this public repository before release because their redistribution terms were unverified; see
[Licensing and third-party data](#licensing-and-third-party-data). Gate B, Gate C, PB1/PB2/PB5,
Phase 1 and paper-run records remain under `reports/`.

What this repository is **not**: a live trading system, order router, brokerage integration, or a
claim of profitability. Live trading and exchange keys are explicitly out of scope.

## Documentation

| Document | Contents |
|---|---|
| [`docs/charter.md`](docs/charter.md) | Phase 0A charter, ground rules and gate definitions |
| [`docs/charter_phase0b.md`](docs/charter_phase0b.md) | Phase 0B crypto mechanics charter |
| [`docs/charter_phase0c.md`](docs/charter_phase0c.md) | Phase 0C false-discovery charter |
| [`docs/plan_phase1.md`](docs/plan_phase1.md) | Frozen Phase 1 search plan and holdout discipline |
| [`docs/status.md`](docs/status.md) | Controller journal / current programme record |
| [`docs/decision_log.md`](docs/decision_log.md) | Decision log with reasons and consequences |
| [`docs/exceptions.md`](docs/exceptions.md) | Exceptions register E1–E5 |
| [`docs/search_protocol.md`](docs/search_protocol.md) | Frozen search protocol and proposer/critic contract |
| [`docs/phase1_llm_proposer.md`](docs/phase1_llm_proposer.md) | LLM proposer/critic operator guide |
| [`docs/ui.md`](docs/ui.md) | Admin console architecture and read-only guarantees |
| [`docs/data_license_register.md`](docs/data_license_register.md) | Data-source licence verification register |
| [`specs/`](specs/) | Frozen calibration/crypto/search specs and design documents |
| [`reports/`](reports/) | Committed gate records, frozen baselines and paper-run evidence |

The original planning documents referred to as `[G]` and `[O]` in the plans and decision log are
not redistributed here; their citations are retained as part of the audit trail.

## Licensing and third-party data

Original project code, scripts, specs, tests and documentation are licensed under the **MIT
License** — see [`LICENSE`](LICENSE) (Copyright 2026 Arda Eray Başparmak).

Third-party data and data-derived artifacts are **not** covered by the MIT License:

- Binance Vision-derived artifacts under `reports/` and `tests/fixtures/synthetic/pb1/recorded/`
  are provided under **CC BY-NC-SA 4.0** (attribution, non-commercial, ShareAlike).
- The hand-copied French Data Library rows in `tests/fixtures/hand/wp5/french_rows.yaml` retain the
  copyright notice recorded there.
- Raw vendor data (including SimFin data) and reports with unverified or restricted redistribution
  terms were removed before public release.

This repository is therefore **not a pure permissive-licence distribution**: some committed
data-derived artifacts are non-commercial. See [`THIRD_PARTY_DATA_NOTICES.md`](THIRD_PARTY_DATA_NOTICES.md)
for attribution and affected paths, [`LICENSES/`](LICENSES/README.md) for licence texts and
references, and [`docs/data_license_register.md`](docs/data_license_register.md) for the audit
register.
