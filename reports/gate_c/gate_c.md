# Gate C record (Phase 0C)

status: **proceed_to_phase_1_at_certified_budget**

The record is written unsigned: every sign-off row carries the `CONTROLLER-SIGNOFF-REQUIRED` marker with a null name and date (G13-4; [G p.34]). Agent output is not a sign-off.

## Page one

| gate | required evidence | verdict | decision if missing |
|---|---|---|---|
| C1 | Forbidden operators and sealed-path access fail safely | pass | Block all real search. |
| C2 | Fresh-seed campaign bounds, planted-signal recovery | pass | Repair or retain a smaller certified budget. |

### Open exceptions ([G p.34]: narrow form, page one and appendix)

| id | missing evidence | claim prevented | work still permitted | fallback | closure condition |
|---|---|---|---|---|---|
| E1 | Original-vintage (as-first-reported) SimFin statements: the FREE export holds only latest-vendor rows (94.8% with Restated Date != Publish Date, no accession/form); as-reported datasets return "Premium dataset ... upgrade to at least a BASIC subscription" (reports/wp4/entitlement_audit.json) | A point-in-time (PIT) certified value / profitability / investment factor reconstruction from SimFin [G p.6, p.11] | Price-factor validation (momentum, low volatility); engine and as-of join validation on the WP7 oracle and the bounded WP6 SEC sample; accounting factors on the exploratory panel | Exploratory accounting panel, every row `restated_unknown_vintage`, flagged `exclude_from_PIT_claim`; results labelled "fundamental-panel evidence LIMITED" [G p.11] | Original-vintage statements obtained (e.g. BASIC as-reported after a sample test, or a verified original-vintage dataset) and re-audited |
| E2 | Exact contemporaneous raw prices: SimFin prices are split-adjusted with no split column; splits are recoverable from adjusted-volume divisibility (D41) but rebuilt raw closes carry a cent-rounding band of 0.005 x factor, and reverse splits are not recoverable this way | An exact raw-close screen for names whose band straddles $5 or that have unsupported (reverse/ambiguous) splits | The $5 screen on the rebuilt raw close (D41); the $1M dollar-volume screen | Names inside the band or with unsupported splits are flagged and reported; if SEC verification of detected factors fails, D40 (drop the $5 screen) applies | Detected split factors verified against SEC for the audit split names, and a reverse-split method or evidence |
| E3 | Reliable historical market equity: SimFin daily `Shares Outstanding` is split-adjusted, undated beyond price date, null on 7.05% of rows, with 1,710 factor-of-two jumps; statement shares are weighted averages [G p.8] | Value factor (book equity / December market equity), value-weighted portfolios, size breakpoints and the French 2x3 layout | Equal-weight diagnostic portfolios; momentum and low-volatility equal-weight spreads | Equal weights only; value factor marked UNRESOLVED / LIMITED; size/value-weight comparisons labelled incomplete [G p.8, p.9] | Market equity verified on the audit names against SEC filings and a reliable shares series for the universe |
| E4 | Exact Liu–Tsyvinski–Wu replication inputs: no trustworthy point-in-time market-capitalisation panel (historical circulating supply with credible availability metadata) and no author data/code are available in 0B [G p.15] | Exact LTW size/momentum replication (the original requirement completed exactly); any claim that a crypto size factor was reconstructed [G p.15] | The venue adaptation to the actual perpetual universe: the starter eligibility universe, the three fixed deterministic baselines and the funding ledger, all labelled `VENUE ADAPTATION` with venue, sample and spec version; a low-volume-minus-high-volume portfolio is studied as a **liquidity sort** | `VENUE ADAPTATION` labels on every verdict; the LTW paper is kept as an economic reference and the definition sheet records exactly what prevents replication; true size replication reported unavailable [G p.15] | A trustworthy PIT market-cap panel (or the authors' data/code) is acquired and the definition sheet's inputs and dates are satisfiable, then the numerical reconstruction is attempted |
| E5 | Realistic delayed/finer-data execution replay: no sub-hourly (minute/tick) bars are acquired in 0B, so the [G p.19] replay against the coarse simulator cannot run on finer data | Fine-grained fill and delay realism: any claim that execution timing, partial fills or slippage were validated on sub-hourly data [G p.19] | Bar-level baselines on hourly bars (PB5) and the PD20 bar-level delay and adverse-price stress (baseline fill at the open of the bar opening 1 h after the decision; stress variant +1 bar) [G p.17]; the engine-agreement decomposition still runs on identical bars and fills [G p.19] | PD20 stress: fills only at a declared delayed bar open, never at the signal price, with the cost model's half-spread and impact as the adverse allowance; the price/funding/fee reconciliation and the slow-reference-versus-fast-engine parity stand | Sub-hourly data is acquired and the realistic delayed/finer-data replay is run and decomposed against the coarse simulator |

### Certification bound, decided per design ([G p.25]; PD38)

| design | campaigns | failures | bound (upper 95%) | passes |
|---|---|---|---|---|
| zero_edge | 100 | 0 | 0.0295130496070399 | True |
| broken_link | 100 | 0 | 0.0295130496070399 | True |
| cross_sectional | 100 | 0 | 0.0295130496070399 | True |
| funding | 100 | 0 | 0.0295130496070399 | True |
| pooled (information only) | 400 | 0 | 0.0074613555287996 | - |

campaigns that actually reached the primary test: **0**

### Power at 1x MERNE (PD50; C6-A2: the point estimate is the test)

| planted multiple of MERNE | horizon (days) | runs | recovery | CI | rule applies |
|---|---|---|---|---|---|
| 0 | 1 | 100 | 0.00 | [0.00, 0.0295130496070399] | False |
| 0 | 5 | 100 | 0.00 | [0.00, 0.0295130496070399] | False |
| 0.5 | 1 | 100 | 1.00 | [0.9704869503929601, 1.00] | False |
| 0.5 | 5 | 100 | 1.00 | [0.9704869503929601, 1.00] | False |
| 1 | 1 | 100 | 1.00 | [0.9704869503929601, 1.00] | True |
| 1 | 5 | 100 | 1.00 | [0.9704869503929601, 1.00] | True |
| 2 | 1 | 100 | 1.00 | [0.9704869503929601, 1.00] | False |
| 2 | 5 | 100 | 1.00 | [0.9704869503929601, 1.00] | False |
| 4 | 1 | 100 | 1.00 | [0.9704869503929601, 1.00] | False |
| 4 | 5 | 100 | 1.00 | [0.9704869503929601, 1.00] | False |

accounting fixtures: **pass**; structural traps: **pass**

### Certified budget (PD41)

{
  "hypothesis_family_count": 4,
  "neighborhood_size": 0,
  "phase_1_relation": "real_search_budget_must_match_null",
  "unique_evaluations_max": 12
}

### Runtime and cost ([G p.25, 32, 33])

runtime_hours: 19.7333333333

the total covers the 400 certification campaigns + the 80 calibration campaigns + the 1000 planted power runs; compute only, because the model cost is null with reason no_llm_in_0c; runtime_hours is the [G p.33] Days-9-10 declared estimate extrapolated to the certified counts, not a measured wall; the measured wall of the certification runs is published in docs/verification_log.md (2026-10-15 row: the phases ran in 4 m 36 s per full pass), and a measured duration is deliberately excluded from this byte-reproducible record

## Appendix

### Sign-offs ([G p.34] who signs what)

| role | signature_status | name | date | checklist |
|---|---|---|---|---|
| data_reviewer | CONTROLLER-SIGNOFF-REQUIRED | None | None | snapshots and mappings: the crypto releases, the eligibility ledger and the partition coverage evidence |
| implementation_reviewer | CONTROLLER-SIGNOFF-REQUIRED | None | None | deterministic fixtures: the hand oracles and the runner's bit-identical regeneration |
| statistical_reviewer | CONTROLLER-SIGNOFF-REQUIRED | None | None | split, null and inference code: C4's split/null machinery and the C6 campaign bound and power rules |
| final_reviewer | CONTROLLER-SIGNOFF-REQUIRED | None | None | holdout access and disposition: the sealed boundary, the one-use receipt and the 0C disposition (real holdout uses in 0C = 0) |

### Limitations

- a sealed historical test controls project access but cannot establish that the model had no prior knowledge ([G p.21])
- independent review claimed: False ([G p.34]: 'should seek an independent review before presenting strong performance claims' is a Phase 1 obligation)
- enduring rule: every reported return must connect to a known data version, a permitted decision, an actual simulated holding and a recorded selection history ([G p.36])

### Per-S-item evidence (plan §6.0)

| item | status | pointer |
|---|---|---|
| S1 | satisfied | C3 packet-completeness fixture |
| S2 | satisfied | C3 report-header test (sample length, autocorrelation, frequency) |
| S3 | satisfied | C3 IC fixture + overlap-flag test |
| S4 | satisfied | C4 bootstrap fixtures + seed/operation separation test |
| S5 | satisfied | C0 partition-lock test against the PB1 matrix |
| S6 | satisfied | C0 spec row + lock evidence |
| S7 | satisfied | C1 access-control suite (queries, report generators, caches) |
| S8 | satisfied | C1/C0 purge and embargo fixtures |
| S9 | satisfied | docs/charter_phase0c.md prospective-region statement + limitations block |
| S10 | satisfied | C6 runner config test (expanding training, >= 4 six-month blocks) |
| S11 | satisfied | C4 CPCV fixtures + arrangement-freeze test |
| S12 | satisfied | C4 PBO fixtures + matrix-completeness test |
| S13 | satisfied | C4 formula fixtures (c4/01_psr_dsr.yaml) |
| S14 | satisfied | C4 rejection suite (undefined cases raise) |
| S15 | satisfied | C1 counts + C4 DSR sensitivity report |
| S16 | satisfied | C4 primary-test fixtures + rule-freeze test |
| S17 | satisfied | C5 world-coherence suite |
| S18 | satisfied | C5 structural-trap suite = the C1 gate acceptance |
| S19 | satisfied | C6 campaign-report fixtures (I_b, candidate-level rates, FDR) |
| S20 | satisfied | C6 seed-manifest and bound tests |
| S21 | satisfied | C6 power fixtures (the cell grid and the pass rule) |
| S22 | satisfied | C6 gate-record content assertions + the runtime/cost discipline |
| S23 | satisfied | C1 registry suite (six record groups, append-only transitions, counts) |
| S24 | satisfied | C2 DSL rejection suite |
| S25 | satisfied | C2/C3 prefix, extreme-injection and later-listed-asset suites |
| S26 | satisfied | C2 compiler fixtures + reference-library test |
| S27 | satisfied | C6 budget + feedback tests (20 x <=5 variants + neighborhood) |
| S28 | satisfied | C6 published runtime/cost estimate |
| S29 | satisfied | this record: both gate rows with the [G p.34] decision texts |
| S30 | satisfied | docs/charter_phase0c.md role table + this record's sign-off rows |
| S31 | satisfied | C0 verbatim transcription test of the [G p.35] manifest values |
| S32 | satisfied | C0 protocol-completeness test |
| S33 | satisfied | C1/C6 enduring-rule content assertion |

### Determinism

{
  "bit_identical": true,
  "content_assertions_passed": true,
  "manifest_sha256": "6999abc2d2cd1348215745867a02483c0b5e2a438b73df8c3a8e2df0e4142ef6",
  "regeneration_hash": "e4a69684eb4f65a4ae0e967b737fc41484ea2d734efb94df635ee7448071c6fa"
}

### Open exceptions (appendix, repeated in full)

**E1** - missing evidence: Original-vintage (as-first-reported) SimFin statements: the FREE export holds only latest-vendor rows (94.8% with Restated Date != Publish Date, no accession/form); as-reported datasets return "Premium dataset ... upgrade to at least a BASIC subscription" (reports/wp4/entitlement_audit.json)

- claim prevented: A point-in-time (PIT) certified value / profitability / investment factor reconstruction from SimFin [G p.6, p.11]
- work still permitted: Price-factor validation (momentum, low volatility); engine and as-of join validation on the WP7 oracle and the bounded WP6 SEC sample; accounting factors on the exploratory panel
- fallback: Exploratory accounting panel, every row `restated_unknown_vintage`, flagged `exclude_from_PIT_claim`; results labelled "fundamental-panel evidence LIMITED" [G p.11]
- closure condition: Original-vintage statements obtained (e.g. BASIC as-reported after a sample test, or a verified original-vintage dataset) and re-audited

**E2** - missing evidence: Exact contemporaneous raw prices: SimFin prices are split-adjusted with no split column; splits are recoverable from adjusted-volume divisibility (D41) but rebuilt raw closes carry a cent-rounding band of 0.005 x factor, and reverse splits are not recoverable this way

- claim prevented: An exact raw-close screen for names whose band straddles $5 or that have unsupported (reverse/ambiguous) splits
- work still permitted: The $5 screen on the rebuilt raw close (D41); the $1M dollar-volume screen
- fallback: Names inside the band or with unsupported splits are flagged and reported; if SEC verification of detected factors fails, D40 (drop the $5 screen) applies
- closure condition: Detected split factors verified against SEC for the audit split names, and a reverse-split method or evidence

**E3** - missing evidence: Reliable historical market equity: SimFin daily `Shares Outstanding` is split-adjusted, undated beyond price date, null on 7.05% of rows, with 1,710 factor-of-two jumps; statement shares are weighted averages [G p.8]

- claim prevented: Value factor (book equity / December market equity), value-weighted portfolios, size breakpoints and the French 2x3 layout
- work still permitted: Equal-weight diagnostic portfolios; momentum and low-volatility equal-weight spreads
- fallback: Equal weights only; value factor marked UNRESOLVED / LIMITED; size/value-weight comparisons labelled incomplete [G p.8, p.9]
- closure condition: Market equity verified on the audit names against SEC filings and a reliable shares series for the universe

**E4** - missing evidence: Exact Liu–Tsyvinski–Wu replication inputs: no trustworthy point-in-time market-capitalisation panel (historical circulating supply with credible availability metadata) and no author data/code are available in 0B [G p.15]

- claim prevented: Exact LTW size/momentum replication (the original requirement completed exactly); any claim that a crypto size factor was reconstructed [G p.15]
- work still permitted: The venue adaptation to the actual perpetual universe: the starter eligibility universe, the three fixed deterministic baselines and the funding ledger, all labelled `VENUE ADAPTATION` with venue, sample and spec version; a low-volume-minus-high-volume portfolio is studied as a **liquidity sort**
- fallback: `VENUE ADAPTATION` labels on every verdict; the LTW paper is kept as an economic reference and the definition sheet records exactly what prevents replication; true size replication reported unavailable [G p.15]
- closure condition: A trustworthy PIT market-cap panel (or the authors' data/code) is acquired and the definition sheet's inputs and dates are satisfiable, then the numerical reconstruction is attempted

**E5** - missing evidence: Realistic delayed/finer-data execution replay: no sub-hourly (minute/tick) bars are acquired in 0B, so the [G p.19] replay against the coarse simulator cannot run on finer data

- claim prevented: Fine-grained fill and delay realism: any claim that execution timing, partial fills or slippage were validated on sub-hourly data [G p.19]
- work still permitted: Bar-level baselines on hourly bars (PB5) and the PD20 bar-level delay and adverse-price stress (baseline fill at the open of the bar opening 1 h after the decision; stress variant +1 bar) [G p.17]; the engine-agreement decomposition still runs on identical bars and fills [G p.19]
- fallback: PD20 stress: fills only at a declared delayed bar open, never at the signal price, with the cost model's half-spread and impact as the adverse allowance; the price/funding/fee reconciliation and the slow-reference-versus-fast-engine parity stand
- closure condition: Sub-hourly data is acquired and the realistic delayed/finer-data replay is run and decomposed against the coarse simulator

