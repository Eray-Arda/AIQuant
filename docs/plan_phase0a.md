# AI Quant — Phase 0A Implementation Plan (Equity validation → Gate A)

## Context

The repo `eray-arda/aiquant` is empty (only `.gitattributes`). Two design inputs were supplied:

- **[G]** *AI Quant Phase 0A → Phase 1 Implementation Guide* (39 pp., v1.0, 4 Oct 2026). **This guide takes precedence.**
- **[O]** *AI Quant.pdf* (27 pp.): general background. It applies only where [G] is silent.

Phase 0A answers one question: **can the implementation reconstruct known equity signals?** [G p.2]. The required product is fixed factor recipes, audited data and a reconciliation report. It ends in a signed **Gate A** record [G p.2, 12, 34]. Phase 0A is not an alpha search: it uses no LLM, runs no strategy search and makes no performance claims [G p.12]. Following [G p.32], the "Foundation and adapters" work package is part of this plan. Phase 0A cannot exist without it, and it becomes the shared engine for 0B.

Decisions confirmed with the user:
- SimFin path is **FREE FIRST** [G p.4].
- The SEC User-Agent comes from a user-set secret `SEC_USER_AGENT`.
- Skills come from **github.com/jeffallan/claude-skills**. It is MIT-licensed, pinned at commit `1be15d8064f88fc25216442406d40add8fd23b53` (v0.4.18). The "fullstack" skill there is `fullstack-guardian`.
- All building, testing and fixing is done by **Sonnet 5.5 subagents at high effort**.

### Facts verified while planning (not assumed)
| Check | Result | Consequence |
|---|---|---|
| Network reach from container | French library, data.sec.gov, simfin.com, openassetpricing.com, jkpfactors.com, PyPI: all reachable. SimFin backend returns 401 without a key. | Acquisition can run here once secrets exist. |
| French files | `F-F_Momentum_Factor_CSV.zip`, `F-F_Research_Data_5_Factors_2x3_CSV.zip`, `F-F_Research_Data_Factors_CSV.zip`, `6_Portfolios_ME_Prior_12_2_CSV.zip` all return 200. | These are the benchmark answer keys [G p.5]. |
| SimFin `names.py` (simfin 1.0.2) | `Close`/`Open`/`High`/`Low` are **split-adjusted, not dividend-adjusted**. `Adj. Close` is split- and dividend-adjusted. `Shares (Basic/Diluted)` are **weighted averages**. `Publish Date` uses 10-K/10-Q dates, not 8-K. `Restated Date` reflects the latest restatement. | **Conflict with [G p.8]**: the dollar-price filter needs contemporaneous *raw* prices, and market equity needs period-end shares, not weighted averages. Both become explicit audit items (WP4, WP8). Neither may be silently assumed away. |
| OSAP | `openassetpricing` 0.0.2 on PyPI | Usable for OSAP portfolio downloads; pin the version. |
| Python | 3.11.15, `uv` present | Stack: Python 3.11 + uv lockfile. |

---

## 1. Ground rules (apply to every agent and every work package)

1. **Precedence:** [G] over [O]. Where they conflict, [G] wins and the conflict is logged in `docs/traceability.md`. Known instances:
   - The >0.9 correlation gate [O p.25] is replaced by decomposition plus triage alerts [G p.3, 12].
   - Quarterly holdout batches are replaced by one historical holdout use [G p.3].
2. **No invented numbers.** Every threshold in code must cite a [G] page, or be listed as a *proposed project default* in `calibration_spec.yaml`. Proposed defaults are frozen and signed off before any performance is viewed [G p.3, 9].
3. **Do not assume coverage.** Coverage is a measured output [G p.13]. If a case cannot be found in the export, record the gap; never substitute a current survivor [G p.5].
4. **Missing ≠ zero.** Every missing value carries a reason code: `pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown` [G p.7].
5. **Immutability.** A refreshed vendor file is a new snapshot, and old evidence is never overwritten [G p.5]. Corrections produce new versions [G p.7]. Failed results are preserved [G p.12].
6. **No tuning toward a benchmark.** A recipe change needs a new spec version plus a written reason, never "to improve a disappointing correlation" [G p.9, 10, 34].
7. **Determinism.** Any nondeterminism is a defect, never a "flaky test". This overrides test-master's "add retry logic" advice.
8. **Licensing.** SimFin raw data and any restricted data never enter git. The JKP license (CC BY-NC 4.0 data) and the SimFin retention terms go into `docs/data_license_register.md` [G p.4, 38].

---

## 2. Agent operating model (Sonnet 5.5, high effort)

### 2.1 Agent definitions — `.claude/agents/*.md`
Every definition carries `model: claude-sonnet-5-5` and `effort: high` in its frontmatter. As a fallback, the orchestrator also passes `model: "sonnet"` on every Agent call. The first agent run verifies the effective model.

| Agent | Role (mirrors "who signs what" [G p.34]) | Skills it loads | Hard constraints |
|---|---|---|---|
| `quant-fixture-author` | Derives **hand-calculated expected values** from [G] and the spec only, *before* production code exists for that WP [G p.8 "store them independently"]. | test-master | May read only `docs/`, `specs/`, `tests/fixtures/`. Never reads `src/`. Every number carries a written derivation. |
| `quant-builder` | Implements one WP against its spec and design doc. | fullstack-guardian (design-doc + security-checklist + deliverables-checklist workflow; frontend parts N/A), python-pro, pandas-pro (dataframe/time-series patterns, applied to Polars), sql-pro (DuckDB/SQLite) | May not edit `tests/fixtures/hand/`. Writes `specs/<wp>_design.md` before coding (fullstack-guardian step 3). |
| `quant-tester` | Writes and runs the pytest harness: unit, property, invariant, PIT-perturbation, regression and reproducibility tests. Reports coverage. | test-master, python-pro | May not change hand-fixture expected values. Must include negative tests (each rejection path). |
| `quant-fixer` | Diagnoses failures and fixes the root cause. | debugging-wizard, python-pro | Must classify each failure as **code defect**, **fixture defect** or **spec ambiguity**. Fixture defect: re-derived by `quant-fixture-author`, with a note in `docs/decision_log.md`. Spec ambiguity: escalate to the user. Never weakens a tolerance or a test. |
| `quant-reviewer` | Adversarial review after each WP. | code-reviewer, security-reviewer (for the SEC/SimFin/HTTP adapters), secure-code-guardian (secret handling) | Read-only. Also runs built-in `/code-review high`. Findings go to the fixer. |

### 2.2 Skills installation (first commit)
- Vendor the needed skills into `.claude/skills/` from the pinned commit, with `LICENSE` and a `SOURCE.md` (URL + commit hash): `fullstack-guardian`, `python-pro`, `test-master`, `pandas-pro`, `sql-pro`, `debugging-wizard`, `code-reviewer`, `security-reviewer`, `secure-code-guardian`.
- Vendoring makes the skills available to every cloud session and to subagents. A plugin install would be per-machine.

### 2.3 Per-WP loop (orchestrated by the main session)
```
fixture-author (expected values, from guide) ─┐
builder (design doc → code)  ─────────────────┼─► tester (harness + run) ─► pass? ─► reviewer ─► fixer (if findings) ─► tester re-run
                                              └── on fail: fixer (≤3 rounds) ─► else escalate to user with diagnosis
```
- The main session checks every agent claim by re-running the tests itself. It reads each diff adversarially, then commits and pushes to `claude/gallant-dirac-ntxixz`.
- Agents run sequentially when a WP depends on another, and in parallel only for independent WPs: WP5 alongside WP4, and WP9 alongside WP10.

---

## 3. Prerequisites the user must provide
1. `SIMFIN_API_KEY`: a FREE account key, set as an environment secret. It is never committed.
2. `SEC_USER_AGENT`: e.g. `"Name email@domain"`. The SEC adapter refuses to start without it.
3. **Persistence note:** this container is ephemeral. The raw zone (`data/`) is gitignored and lost when the container is reclaimed. Re-downloading creates *new* snapshot IDs, which is honest per [G p.5]. To keep the exact Gate A snapshots, copy `data/raw/` to your own storage.

---

## 4. Repository layout
```
pyproject.toml, uv.lock, Makefile, .gitignore (data/, .env), ruff/mypy(strict) config
.claude/agents/*.md, .claude/skills/<vendored>/
docs/  charter.md, traceability.md, data_license_register.md, decision_log.md,
       exceptions.md, future_info_access_policy.md
specs/ calibration_spec.yaml (versioned), factor_mapping_sheet.csv, <wp>_design.md
src/aiquant/
  storage/   snapshot.py (raw zone, SHA-256, manifest), catalog.py (DuckDB views), release.py
  registry/  sqlite_events.py (append-only)
  calendar/  nyse.py (sessions, holidays, DST→UTC)
  clocks.py  (event_time / published_at / available_at / ingested_at)
  adapters/  simfin.py, french.py, osap.py, jkp.py, sec_edgar.py, http.py (rate limit, retry/backoff)
  audit/     acquisition_audit.py, survivorship.py, coverage.py, invariants.py
  pit/       statement_versions.py (as-of join)
  equity/    returns.py, corporate_actions.py, identifiers.py, universe.py
  engine/    ref_simulator.py (slow, transparent), vector_engine.py, ledger.py, costs.py
  factors/   momentum.py, lowvol.py, value.py, profitability.py, investment.py, portfolios.py
  recon/     compare.py, attribution.py, packet.py
  gates/     gate_a.py
tests/ unit/ property/ fixtures/hand/ (YAML + derivations) regression/ integration/ pit/ repro/
reports/ (permitted outputs only)  data/ (gitignored: raw/, normalized/, features/, runs/)
```

---

## 5. Work packages

Each WP lists its guide basis, deliverables and **acceptance tests**. A WP is done only when all of its tests pass, the reviewer's findings are closed and the main session has verified the results.

### WP0 — Charter, conventions, decisions (guide Days 1–2 [G p.33])
- `docs/charter.md` scope: Phase 0A only, the "Gate A: three independent conclusions" statement and the evidence labels [G p.3].
- `docs/traceability.md` maps every [G] provision used to a module and test. It also logs [G]-vs-[O] conflicts.
- `docs/data_license_register.md`: SimFin tier and retention [S1], French, OSAP, JKP (CC BY-NC 4.0 [S8]) and SEC terms.
- `docs/future_info_access_policy.md`: how future observations are made inaccessible *before* any LLM exists [G p.33].
- Pin the conventions: UTC storage, return units as decimals (converted exactly once [G p.12]), and Float64 for returns/statistics. The final ledger uses Decimal or checked precision [G p.7].
- **Acceptance:** documents exist, and every threshold in the later WPs appears in `traceability.md` with a page reference or the label "proposed default".

### WP1 — Storage contract & registry [G p.5, 7, 26]
- Raw zone `raw/source/snapshot/`. The `source_snapshot` row holds snapshot_id, provider, URL, fetched_at, SHA-256, byte size, row count, schema_version, license note, coverage and adapter commit.
- Normalized releases are published only after schema checks, duplicate reconciliation and a coverage report [G p.7].
- Every run resolves logical table names to exact snapshot IDs. Cache keys include data, operator, universe and split versions, and a stale cache must **fail visibly** [G p.7].
- SQLite append-only event registry with state transitions [G p.26]. Updates and deletes are blocked by triggers.
- **Tests:**
  - Overwrite attempts raise.
  - A SHA-256 mismatch is detected.
  - A refreshed file yields a new snapshot_id.
  - The registry rejects UPDATE/DELETE.
  - A cache-key change invalidates the cache.
  - A release is blocked when the coverage report is missing.

### WP2 — Calendar and the four clocks [G p.6]
- NYSE session calendar via `exchange_calendars` (pinned) covering holidays, early closes and DST → UTC.
- Clocks: `event_time`, `published_at`, `available_at` and `ingested_at` (ingested_at is provenance only).
- Availability rules:
  - Filing date only: usable after the end of that local day **plus one trading session**.
  - Precise acceptance timestamp: a fixed operational delay (frozen in the spec), then the next scheduled decision [G p.6].
- **Tests:**
  - Known holidays and early closes for several years, checked against the published NYSE calendar.
  - DST transition dates.
  - A filing on a Friday or before a holiday maps to the correct session.
  - available_at is never before the information event (invariant [G p.7]).

### WP3 — Tiny transparent accounting simulator + hand fixtures (Gate A1) [G p.8, 33]
- **Fixture-author first.** It writes hand-calculated scenarios with expected holdings, cash, traded notional and equity *at every event* [G p.8]:
  - cash only
  - one asset
  - two assets plus a rebalance
  - a split
  - a cash dividend, with total return (P_end + D)/P_start − 1 when the share count is unchanged
  - a missing quote
  - a terminal event
  - a drifted-weight rebalance, where pre-trade weights are w_i(1+r_i)/equity and turnover is charged against the *drifted* weights [G p.8]
  - a funded portfolio (+0.5/−0.5) and an economic spread (unit long − unit short) [G p.9]
  - a short with a borrow-cost accrual at the declared daily rate, labelled "cost scenario" [G p.8]
- `ref_simulator.py` is a slow per-event loop. `vector_engine.py` is the fast path. Both must match the fixtures.
- Execution convention: the signal is computed at the last close of month m, targets are frozen, and execution happens at the next session's open with costs [G p.8]. A separate gross academic-comparison path is labelled close-to-close.
- **Tests:**
  - Absolute tolerance **1e-10** on Float64 fixtures [G p.12].
  - Both engines agree event by event.
  - The double-counted-dividend trap: an adjusted series plus a dividend must be rejected or flagged.
  - A split changes the share count, not equity.
  - Cash left by an unfilled trade stays cash, with no renormalization [G p.9].
  - Ledger identity: change in equity = cash flows + change in unrealized P&L.
  - `make fixtures` rebuilds everything with one command, and the output hashes are stable across two runs [G p.33].

### WP4 — SimFin acquisition & first audit (Days 3–4) [G p.5, 33]
- Adapter: `simfin` pinned at 1.0.2. Download company metadata, daily share prices, annual balance sheets and annual income statements. **No quarterly data** until annual-factor validation works [G p.5].
- Record the tier, entitlement screen, acquisition date, URLs, dataset variant, currency, requested dates and permitted use. Output: `entitlement_audit`.
- Normalize without losing source columns. Keep the SimFin ID, the security mapping and currency/date semantics. **Reject mixed units** until an explicit conversion is applied [G p.5].
- **Acquisition audit**, one row per table [G p.5]:
  - earliest/latest usable date
  - distinct instruments
  - missingness by year
  - duplicate keys
  - restated rows (Restated Date ≠ Publish Date)
  - rows with no usable availability timestamp
- A second report compares survivors with names that disappear. A missing terminal observation is an *unresolved risk*, not a zero return [G p.5].
- **Ten audit companies chosen from the export** (not assumed): ordinary operations, financial-sector statements, multiple share classes, a split, a restatement and a terminated listing. If one of these cannot be found, record the gap [G p.5].
- **Explicit audit items** (from the verified SimFin semantics):
  1. **Raw vs split-adjusted price.** SimFin `Close` is split-adjusted, but [G p.8] requires contemporaneous raw prices for the $5 filter. Test whether the export carries split events or factors that allow exact un-adjustment. If yes, reconstruct the raw close and verify it on the audit names. If no, the dollar-price screen is a documented exception (WP8) and is never silently applied to adjusted levels.
  2. **Total-return methodology.** Check `Adj. Close` against a Close + Dividend reconstruction on the audit names before using it as a total-return series [G p.8 "vendor total-return series whose methodology has been verified"].
  3. **Shares basis.** `Shares (Basic)` is a weighted average and is *not* period-end shares outstanding [G p.8]. Audit whether the export includes a usable shares-outstanding field and its dates. If not, market equity is unavailable from SimFin.
  4. **Vintage.** Determine whether the FREE export holds original vintages or only the latest restatements. A restated value paired with the original Publish Date is a leak [G p.6].
- `identifier_map`: time-bounded CIK/ticker mappings. Company ID ≠ share class; an ambiguous security is excluded with a reason code. Today's ticker list is never used as the historical universe [G p.5].
- **Tests:**
  - Schema contract per table.
  - Domain invariants: high ≥ open/close ≥ low, nonnegative volume, unique timestamps, monotonic effective intervals, no overlapping security mappings [G p.7].
  - A unit-mismatch rejection test.
  - The adapter is tested offline on recorded responses, so CI needs no key.
  - The audit is reproducible from the snapshot hash.

### WP5 — Frozen public benchmarks (parallel with WP4) [G p.5, 12]
- Download one fixed release of each source:
  - French: momentum, F-F 3-factor (for RF), 5-factor 2×3 and `6_Portfolios_ME_Prior_12_2`
  - OSAP: definitions and the selected portfolios (pinned package plus a release id; [G S7] states v2.0.0)
  - JKP: the US factor portfolios for the relevant themes
- Preserve the downloaded metadata and the sign/weight conventions.
- Parse the French CSV sections exactly: monthly vs annual blocks, and the −99.99/−999 missing codes. Percent values are converted to decimals once. A long-short factor is never RF-subtracted again [G p.12].
- Document the French FIZ→CIZ change and the revision behaviour [G p.12, S4].
- **Tests:**
  - Parser round-trip on known rows hand-copied from the file (fixture-author).
  - Section boundaries.
  - Missing-code handling.
  - The decimal conversion happens exactly once (property test).
  - The snapshot hash is frozen.

### WP6 — Bounded SEC repair workflow [G p.5, S3]
- For each selected audit item:
  1. Fetch the submissions record and find the accession and acceptance time.
  2. Inspect the XBRL/companyfacts context.
  3. Store accession, tag, unit, period start/end, form, value and acceptance timestamp.
  4. Select the value from a filing **available by the simulated decision**, not the latest value [G p.5].
- HTTP layer:
  - Uses the identifying `SEC_USER_AGENT`.
  - The rate limit is configurable, with a conservative default. The current SEC fair-access limit is read from SEC guidance and recorded in the manifest, not hard-assumed.
  - Retry and backoff on 429/5xx.
- Deliverable: `filing_audit`, a narrow verification sample. It is not a rebuilt fundamentals database [G p.5].
- **Tests:**
  - Rate limiter timing.
  - The backoff schedule.
  - The adapter refuses to run without a User-Agent.
  - Recorded-response parsing.
  - Amendment selection: the as-of rule picks the original vs the 10-K/A correctly.
  - Reviewer security pass: no secrets in logs, URLs built safely.

### WP7 — PIT statement-version join (Gate A2) [G p.6]
- `statement_version(entity, period, concept, version)` holds value, units, form, accession, published_at, available_at, fiscal period and vintage status [G p.7].
- The join at decision d, in this order:
  1. Filter to `available_at ≤ d`.
  2. Within each company × fiscal period × concept, take the most recent version.
  3. Then choose the fiscal period the factor requires.
- **Never** select the latest fiscal period globally and lag it afterwards [G p.6].
- Missing original value: choose one of the three explicit paths [G p.6]. With FREE FIRST, the default is that observations without verified vintages go to the *exploratory accounting panel* only, flagged `exclude_from_PIT_claim` [G p.35].
- **Tests:**
  - The worked example: a 31 Dec FYE, 100 accepted 20 Feb and 80 accepted 15 Aug. The June decision gets 100 and the September decision gets 80. A June query with only the revised value present must not return 80 [G p.6].
  - **Invariant 1:** changing data first published after d leaves all decisions through d unchanged.
  - **Invariant 2:** appending later versions doesn't alter an earlier replay unless the snapshot ID changes.
  - These cases are archived as regression fixtures [G p.6].
  - The prefix-vs-full-dataset equality check runs on the whole factor pipeline [G p.27].

### WP8 — Universe and `calibration_spec` freeze [G p.9]
- Universe: US ordinary common shares with unambiguous IDs and USD statements. Exclude ETFs, preferreds, funds and unresolved multi-class mappings.
- No current-index requirement.
- Banks and insurers are excluded from the accounting recipes but allowed in price-only diagnostics. Exclusions are recorded.
- Screen: prior **raw** close ≥ $5 and trailing 60-session median dollar volume ≥ $1M, completed sessions only.
- History requirements: 12 months for momentum, 252 sessions for low-vol.
- Publish the eligible count and the fraction excluded each month [G p.9].
- Portfolios:
  - Rank by signal, with tie-break on stable security ID.
  - Bottom/top 20% with a documented integer allocation rule.
  - At least 100 names total and at least 20 per leg, else the rebalance is unavailable. The sample is never back-filled with later-listed names.
  - Equal weights first. Value weights only where historical market cap passes the audit (WP4 item 3). Otherwise size/value-weight comparisons are labelled *incomplete* [G p.8, 9].
- **`calibration_spec.yaml` v1** carries all signal signs, dates, breakpoints, weights, holding periods, return definitions, exclusions, cost scenarios and missing-data actions [G p.9].
- **User sign-off required before any performance is computed** on items [G] leaves as project choices:
  - (a) the integer allocation rule for quintiles
  - (b) the low-vol "specified maximum gap" [G p.10]
  - (c) the operational delay for timestamped filings [G p.6]
  - (d) the equity cost scenarios (no numbers given in [G] for equities)
  - (e) the meaning of "12 months of valid history" (proposed: all 11 returns t−12..t−2 valid)
  - (f) the action if raw prices cannot be reconstructed (WP4 item 1)
- **Tests:**
  - Each exclusion rule.
  - Back-adjusted levels never determine eligibility [G p.8].
  - Deterministic tie-breaking.
  - The minimum-count rule triggers "unavailable".
  - Survivor names are not substituted.
  - The spec hash is stored in every run.

### WP9 — Momentum (Days 5–6) [G p.10, 33]
- Signal = ∏(1+r_{i,k}) for k = t−12..t−2, minus 1 (eleven returns, skip t−1). Test the identity `TR_(t-2)/TR_(t-13) − 1` directly [G p.10].
- Implementation order [G p.10]:
  1. The 11-return signal plus hand-checked rankings for two dates.
  2. The simple diagnostic portfolio (equal-weight quintile spread).
  3. The 2×3 French layout only if reliable exchange flags, market equity and breakpoint inputs exist.
- Retain both outputs. Never pick the better-correlating version.
- Then add next-session execution and costs as a separate account simulation [G p.33].
- **Tests:**
  - The off-by-one identity on hand-selected months.
  - Skipped-month inclusion.
  - Missing-price handling.
  - Split dates.
  - Winner/loser sign.
  - Two manually inspected portfolios.
  - Signal distributions and eligible counts are plotted *before* any performance plot [G p.10].
  - A discrepancy log.

### WP10 — Low volatility [G p.10]
- vol = sample stdev of daily total returns over the trailing 252 sessions ending at the formation close, × √252.
- At least 240 valid observations, no unresolved terminal event, and the max gap per the frozen spec.
- Rank −vol, so low risk is the long leg. Monthly rebalance with the same eligibility and execution rules.
- External comparator: the closest definition (OSAP/JKP). Differences are documented. This is a mechanism check, not a forced 1:1 match [G p.10].
- **Tests:**
  - Annualization factor.
  - Zero-return stretches.
  - Illiquid stale prices.
  - A **forward-vol leakage trap**: future returns injected after the formation date must not change the signal.
  - Exactly the 240-observation boundary.

### WP11 — Value, profitability, investment [G p.11]
- `factor_mapping_sheet.csv` records concept, vendor field, units, consolidation basis, fiscal period, publication rule, preferred-equity treatment and missing-value policy. Expenses are normalized to positive. Each mapping is reviewed against filings (WP6 sample).
- Recipes (exactly as [G p.11]):
  - Value = positive common book equity / December market equity.
  - OP proxy = (Revenue − COGS − SG&A − interest expense) / positive book equity.
  - Investment = Assets_{y−1}/Assets_{y−2} − 1, with low growth long.
  - Optional GP = (Revenue − COGS)/total assets, kept as a separate benchmark.
- June formation, held July–June:
  - Use the latest eligible annual FY ending in year y−1, available by the decision.
  - Off-calendar FYs use their actual end.
  - Maximum age of 18 months.
  - December ME is used only if the mapping is supported at both dates.
  - Company-level accounting is reconciled against security-level ME, with no double-counted share classes.
- No winsorization unless preregistered, and the original value is retained [G p.11].
- **Free-data boundary.** If only latest-restated values exist, issue two results [G p.11]:
  - "price-factor validation completed"
  - "fundamental-panel evidence LIMITED"
- If market equity is unavailable (WP4 item 3), value is **UNRESOLVED / LIMITED**, not approximated.
- **Tests:**
  - Each recipe on hand fixtures.
  - Fiscal-year-end selection (calendar vs off-calendar).
  - The 18-month staleness exclusion.
  - Delayed-filing exclusion.
  - Missing inputs are excluded, never set to zero.
  - Comparable fiscal durations for asset growth.
  - The "OP proxy" label is enforced unless the definitions match.

### WP12 — Reconciliation packet (Gate A3) [G p.12, 36]
- Definition table first, one row per factor: dates, universe, exclusions, weighting, breakpoints, formation calendar, currency, sign and normalization.
- Compare overlapping dates only and preserve missing months. Gross for methodology comparison, net in a separate panel.
- Packet contents:
  - scatter plus rolling correlation
  - mean and volatility ratios
  - regression β and α with uncertainty
  - cumulative spread difference
  - constituent overlap where available
  - the 10 largest disagreement months
- Outlier attribution in a **fixed order**: data availability → universe → corporate action/terminal return → signal → rank/breakpoint → weight → execution date → cost [G p.12]. Then re-run a matched-input small universe in the slow reference implementation.
- Triage alerts are preregistered: correlation < 0.7 or vol ratio outside 0.5–2.0. These are *investigation triggers, not acceptance thresholds* [G p.12].
- Two portfolio conventions are always labelled separately: the ECONOMIC FACTOR SPREAD (gross exposure 2) and the FUNDED RESEARCH PORTFOLIO (gross 1, denominator consistent across Sharpe, drawdown and turnover) [G p.9].
- **Tests:**
  - Metric functions against hand values.
  - Common-date alignment.
  - Single percent→decimal conversion.
  - The attribution order is enforced.
  - The packet is regenerated bit-identically from the manifest.

### WP13 — Gate A record [G p.2, 12, 34]
`reports/gate_a/` contains a signed (role-attributed) machine-readable record with:
- source snapshot IDs, code commit and lockfile hash, checks performed, exceptions, decision and next permitted work
- **ENGINE PASS**: all fixtures within 1e-10, zero future-dependent decisions, reproducible hashes, all ledger cash flows reconciled
- **BENCHMARK STATUS** per factor: MATCHED / APPROXIMATE / UNRESOLVED
- **DATA STATUS** per task: SUFFICIENT / LIMITED

The sub-gate ledger: A1 arithmetic, A2 information and A3 comparison, each with its "decision if missing" [G p.34]. Every exception records the missing evidence, the claim it prevents, the work still permitted, the fallback and the closure condition. Exceptions also go in the first-page summary [G p.34]. A negative Sharpe does not fail 0A [G p.10]. The deliverable is the reconciliation report, not an alpha claim [G p.12].

---

## 6. Testing strategy (cross-cutting)
| Layer | What | Tooling |
|---|---|---|
| Hand fixtures | Independent expected values with derivations (fixture-author, before code) | YAML + pytest param |
| Unit | Every function, including each rejection/exception path | pytest, ≥95% branch coverage on `engine/`, `pit/`, `factors/`, `storage/` |
| Property-based | Ledger identity, split invariance of equity, single unit conversion, permutation invariance of ranks under ID-stable ties | hypothesis (fixed seed / derandomize) |
| Domain invariants | OHLC ordering, volume ≥ 0, unique keys, non-overlapping mappings, available_at ≥ event | `audit/invariants.py`, run on every normalized release |
| Leakage / PIT | Future perturbation, prefix-vs-full equality, append-later-version, forward-vol trap, negative-shift rejection [G p.24, 27] | `tests/pit/` |
| Engine parity | Slow reference vs vector engine, event by event | `tests/integration/` |
| Regression | Archived join outcomes, audit-company results, frozen French rows | `tests/regression/` |
| Reproducibility | Run twice → identical output hashes; manifest resolves all snapshot IDs | `tests/repro/` |
| Adapters | Offline recorded responses; rate-limit/backoff timing; secret-absent refusal | `tests/unit/adapters/` |
| Static | ruff, mypy --strict | pre-commit + `make check` |

CI is out of scope for this repo now. `make check` runs everything locally, and the main session runs it before every push.

---

## 7. Sequencing (maps to [G p.32–33]; estimates are [G]'s planning judgments)
1. **Commit 1:** skills vendoring, agent definitions, WP0.
2. WP1 → WP2 → WP3 (Gate A1 achievable here, with no external data).
3. WP4 ∥ WP5 → WP6 → WP7 (A2).
4. WP8 → **user sign-off on calibration_spec v1** → WP9 ∥ WP10 → WP11.
5. WP12 → WP13 (A3 + Gate A).

Each WP ends with a commit on `claude/gallant-dirac-ntxixz`. No PR unless you ask.

## 8. Verification (end-to-end)
- `uv sync --frozen && make check`: lint, typecheck and the full test suite pass.
- `make fixtures`: rebuilds the hand fixtures, and both engines match within 1e-10.
- `make acquire SNAPSHOT=...`, then `make audit`: produces source_manifest, entitlement_audit, coverage_report, identifier_map and filing_audit.
- `make gate-a`: regenerates the reconciliation packet and Gate A record from the manifest. Run it twice and confirm the output hashes are identical.
- The main session independently spot-checks:
  - three hand-fixture values recomputed by hand
  - one SEC accession compared against the live filing
  - one French row compared against the raw CSV
  - the [G p.6] worked example

## 9. Explicitly out of scope
Phase 0B/0C/1 and any crypto acquisition. No LLM or agentic search, DSL, null campaigns, quarterly fundamentals, paper or live trading, or [O]'s Turkey legal/tax items (not refreshed per [G p.13]).

## Status at the first merge to main (2026-10-06)

Done and verified (see docs/verification_log.md): WP0-WP10, WP3 v1.3 (continuous account with segment tags), calibration_spec.yaml v1 FROZEN (D66, sha 3b5a3385...), runner end-to-end hand oracle. Decisions D1-D78 in docs/decision_log.md.

Open: runner phase 1 (real-data counts and signal distributions before any performance, [G p.10]) and phase 2 (academic and account performance); WP11 (value / profitability / investment, LIMITED under E1-E3); WP12 reconciliation packet (incl. U21 segment aggregation, U-R8 terminal-exposure months in comparisons); WP13 Gate A record. Unresolved items carried: U23, U-L2, E1-E3.
