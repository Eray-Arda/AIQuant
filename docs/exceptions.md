# Exceptions Register (Phase 0A and Phase 0B)

Status: WP0 template, dated 2026-10-04; E1–E3 opened 2026-10-05 (Phase 0A); E4–E5 opened 2026-10-11 by PB0 for Phase 0B (`docs/plan_phase0b.md` PB6). Rows are never deleted or rewritten; a superseded row is closed or superseded by a new one.

## Rule ([G p.34], "Exceptions must be narrow")

> A limitation can permit unrelated progress. Missing historical equity market capitalization need not prevent testing crypto funding arithmetic. It does prevent claiming that the size/value-weighted equity construction is verified. Missing mark prices might allow a descriptive unlevered return comparison; they do not establish realistic liquidation modeling.
>
> For each exception write the missing evidence, the claim it prevents, the work still permitted, the chosen fallback and the condition for closure. Put that exception on the report's first-page summary as well as in the technical appendix. An exception that affects a finalist's net return or tradability cannot be hidden in a footnote.

Also [G p.6]: "A data limitation is different from an engine failure and should appear in the 0A gate decision." And [G p.12]: preserve the original failed results, subsequent repairs and changed data versions in the registry.

## How to use

1. Open an exception by appending a row with the next ID (X1, X2, ...). Never delete or rewrite a row; close it by filling `closed_on` and `closure_evidence`, or supersede it with a new row.
2. Keep each exception as narrow as the evidence allows: name the single claim it prevents and the work that remains permitted.
3. Every open exception appears on the first-page summary of the reconciliation report and in the Gate A record (plan WP13).
4. Record the decision in `docs/decision_log.md` when an exception is opened or closed.

## Register

| ID | opened_on | missing evidence | claim prevented | work still permitted | fallback | closure condition | gate / WP | closed_on | closure_evidence |
|---|---|---|---|---|---|---|---|---|---|
| E1 | 2026-10-05 | Original-vintage (as-first-reported) SimFin statements: the FREE export holds only latest-vendor rows (94.8% with Restated Date != Publish Date, no accession/form); as-reported datasets return "Premium dataset ... upgrade to at least a BASIC subscription" (reports/wp4/entitlement_audit.json) | A point-in-time (PIT) certified value / profitability / investment factor reconstruction from SimFin [G p.6, p.11] | Price-factor validation (momentum, low volatility); engine and as-of join validation on the WP7 oracle and the bounded WP6 SEC sample; accounting factors on the exploratory panel | Exploratory accounting panel, every row `restated_unknown_vintage`, flagged `exclude_from_PIT_claim`; results labelled "fundamental-panel evidence LIMITED" [G p.11] | Original-vintage statements obtained (e.g. BASIC as-reported after a sample test, or a verified original-vintage dataset) and re-audited | A2, A3 / WP4, WP7, WP11 | |
| E2 | 2026-10-05 | Exact contemporaneous raw prices: SimFin prices are split-adjusted with no split column; splits are recoverable from adjusted-volume divisibility (D41) but rebuilt raw closes carry a cent-rounding band of 0.005 x factor, and reverse splits are not recoverable this way | An exact raw-close screen for names whose band straddles $5 or that have unsupported (reverse/ambiguous) splits | The $5 screen on the rebuilt raw close (D41); the $1M dollar-volume screen | Names inside the band or with unsupported splits are flagged and reported; if SEC verification of detected factors fails, D40 (drop the $5 screen) applies | Detected split factors verified against SEC for the audit split names, and a reverse-split method or evidence | A3 / WP4, WP8 | |
| E3 | 2026-10-05 | Reliable historical market equity: SimFin daily `Shares Outstanding` is split-adjusted, undated beyond price date, null on 7.05% of rows, with 1,710 factor-of-two jumps; statement shares are weighted averages [G p.8] | Value factor (book equity / December market equity), value-weighted portfolios, size breakpoints and the French 2x3 layout | Equal-weight diagnostic portfolios; momentum and low-volatility equal-weight spreads | Equal weights only; value factor marked UNRESOLVED / LIMITED; size/value-weight comparisons labelled incomplete [G p.8, p.9] | Market equity verified on the audit names against SEC filings and a reliable shares series for the universe | A3 / WP4, WP11, WP12 | |
| E4 | 2026-10-11 | Exact Liu–Tsyvinski–Wu replication inputs: no trustworthy point-in-time market-capitalisation panel (historical circulating supply with credible availability metadata) and no author data/code are available in 0B [G p.15] | Exact LTW size/momentum replication (the original requirement completed exactly); any claim that a crypto size factor was reconstructed [G p.15] | The venue adaptation to the actual perpetual universe: the starter eligibility universe, the three fixed deterministic baselines and the funding ledger, all labelled `VENUE ADAPTATION` with venue, sample and spec version; a low-volume-minus-high-volume portfolio is studied as a **liquidity sort** | `VENUE ADAPTATION` labels on every verdict; the LTW paper is kept as an economic reference and the definition sheet records exactly what prevents replication; true size replication reported unavailable [G p.15] | A trustworthy PIT market-cap panel (or the authors' data/code) is acquired and the definition sheet's inputs and dates are satisfiable, then the numerical reconstruction is attempted | B1 / PB2, PB5, PB6 | | |
| E5 | 2026-10-11 | Realistic delayed/finer-data execution replay: no sub-hourly (minute/tick) bars are acquired in 0B, so the [G p.19] replay against the coarse simulator cannot run on finer data | Fine-grained fill and delay realism: any claim that execution timing, partial fills or slippage were validated on sub-hourly data [G p.19] | Bar-level baselines on hourly bars (PB5) and the PD20 bar-level delay and adverse-price stress (baseline fill at the open of the bar opening 1 h after the decision; stress variant +1 bar) [G p.17]; the engine-agreement decomposition still runs on identical bars and fills [G p.19] | PD20 stress: fills only at a declared delayed bar open, never at the signal price, with the cost model's half-spread and impact as the adverse allowance; the price/funding/fee reconciliation and the slow-reference-versus-fast-engine parity stand | Sub-hourly data is acquired and the realistic delayed/finer-data replay is run and decomposed against the coarse simulator | B2 / PB3, PB4, PB6 | | |

## Field definitions

| Field | Meaning |
|---|---|
| ID | Sequential identifier, never reused |
| opened_on | Date opened (YYYY-MM-DD) |
| missing evidence | Exactly what evidence is absent (for example "original-vintage statements for the audit names") |
| claim prevented | The specific claim that cannot be made while the evidence is missing |
| work still permitted | Unrelated or descriptive work that may proceed |
| fallback | The chosen substitute (for example "exploratory accounting panel, flagged `exclude_from_PIT_claim`") |
| closure condition | The observable condition that closes the exception |
| gate / WP | Gate (A1, A2, A3 for Phase 0A; B1, B2 for Phase 0B) and work package affected |
| closed_on / closure_evidence | Filled on closure, with a pointer to the evidence |
