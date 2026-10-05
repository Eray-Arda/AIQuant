# Future-Information Access Policy

Status: WP0 deliverable, dated 2026-10-04. Proposed project policy, to be confirmed by the user at sign-off.

[G p.33] (Days 1-2): "Decide how a future observation is made inaccessible before adding an LLM to the system." This document records that decision. Statements marked [G] are the guide's. Statements marked **policy** are this project's proposed implementation of them and are not [G] provisions.

## 1. Scope

**Phase 0A has no LLM.** It runs no agentic search, no strategy proposer and no hypothesis generation (plan section 9; [G p.12]). Nothing in Phase 0A may call an LLM or feed data to one. The controls below are written now so they exist before any LLM is introduced; they bind Phase 0A code today and bind any later LLM or search component as preconditions.

## 2. The four clocks [G p.6]

| Clock | Meaning ([G p.6]) |
|---|---|
| event_time | what the observation describes |
| published_at | when it became public |
| available_at | when the simulated process could use it |
| ingested_at | when this project downloaded it |

"A present-day download can describe a past public observation; ingested_at is provenance, not automatically the historical trading timestamp." If publication latency is unknown, use a disclosed conservative lag and classify the result as a reconstruction ([G p.6]).

**Policy:** `ingested_at` is never used to decide what a simulated decision may see. Only `available_at` governs access.

## 3. Rule: `available_at <= d`

At simulated decision time d, a decision may read an observation only if `available_at <= d` ([G p.6]).

- Statement versions: filter to `available_at <= d`, then take the most recent version within each company, fiscal period and concept, then choose the fiscal period the factor requires. Never select the latest fiscal period globally and lag it afterwards ([G p.6]).
- Filing date only: usable after the end of that local calendar day plus one trading session. Precise accepted timestamp: a fixed operational delay, then the next scheduled decision; the project rule (D50, D60) makes this the same D9 availability of the New York acceptance date, with no numeric delay, the join then using the first decision at or after it. Holidays and daylight saving time are handled before conversion to UTC ([G p.6]). The operational delay value is not specified in [G] and is sign-off item (c) (`docs/traceability.md`, H19).
- Domain invariant: `available_at` is never earlier than the documented information event ([G p.7]).
- Missing original value: one of three explicit paths (bounded SEC sample, verified original-vintage dataset, exploratory accounting panel); the exploratory path must not certify a PIT fundamental factor ([G p.6]). Under FREE FIRST the default is `exclude_from_PIT_claim` ([G p.35]).
- Vendor caution: SimFin's Restated Date can describe the latest revision, so a current restated value paired with its original publication date can leak future information ([G p.6]).

**Policy (structural, not by convention):** the data-access layer for decisions takes the decision time d as a required argument and returns only rows with `available_at <= d`. There is no unfiltered read path for decision code. Raw and normalized stores may be read unfiltered only by audit and acquisition code, never by factor, engine or reconciliation code.

## 4. Tests that make a leak fail (planned, `tests/pit/`)

- Invariant 1: changing data first published after d leaves all decisions through d unchanged ([G p.6]).
- Invariant 2: appending later statement versions does not alter an earlier replay unless the snapshot identifier deliberately changes ([G p.6]).
- Prefix-versus-full-dataset equality on the whole factor pipeline; extreme values injected after the decision must not change earlier outputs ([G p.27]).
- Structural traps that must be rejected: negative shift, centered window, full-sample scaler, holdout path read; modifying future rows leaves earlier features and targets unchanged ([G p.24]).
- Forward-volatility trap for low volatility: future returns injected after the formation date must not change the signal (plan WP10).

## 5. Holdout storage boundary [G p.7, p.21]

- [G p.7]: "Give holdout files a separate storage boundary unavailable to the search worker."
- [G p.21]: the holdout evaluator reads a manifest and does not choose parameters; "Store a one-time access receipt when results are exposed. Access-control tests should verify that search queries, report generators and caches cannot fetch sealed returns."
- **Phase 0A has no holdout partition.** It is not a search and views no sealed region. This section therefore creates no 0A obligation beyond the policy: if any holdout, validation or sealed region is ever created, it is stored outside the directories read by factor, report and cache code, and access creates a receipt. Details are specified in the Phase 1 plan; not specified in [G] for 0A.

## 6. Role-based access [G p.26]

[G p.26]: "Limit access by role even in a solo project: the proposer reads permitted discovery summaries; the evaluator reads declared data; the final reviewer can inspect sealed results only after freeze. The registry may display holdout access status to the proposer, but not holdout performance. Hidden screenshots, notebooks and cached plots can leak as readily as a database query."

**Policy:** reports, plots and caches are treated as data under the same rules. A cached plot or intermediate table that embeds information after d is subject to the same `available_at` rule as the data it was built from. Cache keys include data, operator, universe and split versions, and a stale cache fails visibly ([G p.7]).

## 7. LLM-specific caveat [G p.21]

[G p.21]: "A modern LLM may know historical events despite date/ticker masking. Consequently, a sealed historical test controls project access but cannot establish that the model had no prior knowledge; prospective paper evaluation remains distinct evidence."

**Policy (preconditions before any LLM is added in a later phase):** (1) the structural access layer in section 3 is implemented and its leak tests in section 4 pass; (2) role-based access in section 6 is enforced in code; (3) this document is reviewed and updated for the LLM's data, prompts and retrieval snapshots ([G p.26] lists model/version, prompt hash, response, seed, feedback exposed and retrieval snapshot as search-provenance fields); (4) the limitation that historical masking cannot prove absence of prior knowledge is stated in the gate record. None of these gates is a Phase 0A deliverable beyond writing this policy.

## 8. Responsibilities

The data reviewer signs snapshots and mappings; the implementation reviewer signs deterministic fixtures ([G p.34]). The final reviewer's holdout role is not exercised in Phase 0A. Any breach of this policy (a decision path that read data with `available_at > d`) is a defect, recorded in the registry, and blocks Gate A2 ([G p.34]: "Limit or exclude fundamental-factor claims").
