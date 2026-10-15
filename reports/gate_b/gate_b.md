# Gate B record — Phase 0B (crypto mechanics)

Record status: `awaiting_controller_signature` — filled by the builder, **not signed**: [G p.2] requires a *signed* gate record and [G p.34] assigns the signature to the controller (D4/D134: agent output is not a sign-off). Every signature row carries the marker `CONTROLLER-SIGNOFF-REQUIRED` with a null name and date.

- Decision: `accept_gate_b_with_documented_limitations` — derived from the B rows: b1=satisfied, b2=partially_satisfied_with_exception. No [G p.34] decision-if-missing rule is triggered (neither row is `not_satisfied`); the open exceptions are documented, which is what [G p.15, 34] require for a gate that passes the venue engine while marking exact LTW replication LIMITED
- Phase question ([G p.2]): Does the engine account correctly for the target crypto market?; required product: Historical universe, crypto baselines, event ledger
- Code commit (this record): `83b77538d36cbb3268f14c0d6361123d1e9569e6`; frozen baselines commit: `76fcb87`; spec `FROZEN_v3` `2a750ba9302705f8...`
- Checks performed: 7 independent, manifest-verified checks (appendix B)
- Authoritative machine-readable form: `gate_b.json`, schema `reports/gate_b/record_schema.json`

## Page one

### The B1/B2 ledger ([G p.34])

| row | required evidence | decision if missing | verdict | decision-if-missing triggered |
|---|---|---|---|---|
| **B1: market data** | Historical symbols, eligibility ledger, gap classification | Restrict the sample or market branch explicitly. | **satisfied** | False |
| **B2: mechanics** | Funding/mark/fee ledger, contract rounding, independent replay | Block crypto strategy promotion. | **partially_satisfied_with_exception** | False |

### Engine agreement between two implementations ([G p.19])

- Requirement: Run the fixed baselines on identical bars and fills in a slow event reference and the fast engine. Under identical assumptions, position changes, funding and fees should reconcile exactly apart from declared rounding. For a small fixture use $0.01 cash tolerance; for larger ledgers define tolerance from rounding units and event count.
- Applied tolerance: small fixture `0.01`, bound `max(0.01_usd, 2_x_lot_step_notional_at_that_events_price)`, total `sum_of_per_event_bounds_additionally_capped_at_the_materiality_cap`, materiality cap `1` bp of mean account equity (specs/crypto_spec.yaml tolerance rows ([G p.19]; PD13 v2/D85, docs/decision_log.md D85/D102))
- **Largest observed per-event residual**: `0.00000000005937181413173675537109375` (program `s1_long`, event 13); inside its applied tolerance: True
- Materiality cap check figures ([G p.19]; the pb4 report's own published block): sum of per-event bounds `84.01`, cap `10`, applied `10`
- Applied tolerances across the 15 replay programs: min `0.02`, max `0.17`
- Materiality cap check: every figure is the pb4 report's own published reading (no value is re-derived here): the applied total tolerance is min(sum of per-event bounds, 1 bp x mean account equity) — verified at build time — and the materiality cap is the smaller (or equal) side, so it is the binding side of that min; the pb4 fixture world exercises the passing, cap-exceeding and unexplained-blocking streams, which the pb4 report oracle verifies
- **The difference decomposition, verdict per component** — section verdict `verified`; unexplained residuals block promotion: `True`

| component | measured max abs | verdict | basis |
|---|---|---|---|
| `timing` | `0` | **no_measured_difference** | the component is exactly zero in every replay program: the two implementations produced identical quantities for it |
| `fills` | `0.0000000000116415321826934814453125` | **within_the_applied_tolerance** | non-zero but inside every program's applied tolerance; the declared cause of the difference is the fast engine's NumPy float64 arithmetic (specs/pb3_design.md: 'All money/quantity fields are exact Fraction in the reference and float64 in the fast engine'), well below the $0.01 small-fixture tolerance; the parity check's own rule is the operative bound |
| `rounding` | `0.000000000027008354663848876953125` | **within_the_applied_tolerance** | non-zero but inside every program's applied tolerance; the declared cause of the difference is the fast engine's NumPy float64 arithmetic (specs/pb3_design.md: 'All money/quantity fields are exact Fraction in the reference and float64 in the fast engine'), well below the $0.01 small-fixture tolerance; the parity check's own rule is the operative bound |
| `costs` | `0.00000000000001909938873723149299621582031` | **within_the_applied_tolerance** | non-zero but inside every program's applied tolerance; the declared cause of the difference is the fast engine's NumPy float64 arithmetic (specs/pb3_design.md: 'All money/quantity fields are exact Fraction in the reference and float64 in the fast engine'), well below the $0.01 small-fixture tolerance; the parity check's own rule is the operative bound |
| `margin_events` | `0` | **no_measured_difference** | the component is exactly zero in every replay program: the two implementations produced identical quantities for it |
| `unexplained` | `0.00000000005936257707617187406867742538` | **within_the_applied_tolerance** | non-zero but inside every program's applied tolerance; the declared cause of the difference is the fast engine's NumPy float64 arithmetic (specs/pb3_design.md: 'All money/quantity fields are exact Fraction in the reference and float64 in the fast engine'), well below the $0.01 small-fixture tolerance; the parity check's own rule is the operative bound |

- The reading applied ([G p.19], PB6-11 status `recorded_for_ratification`): the [G p.19] agreement between two implementations for the FIXED BASELINES is satisfied by the PB3/PB4 ledger pair: the baselines run on the ledger's single exact path, and the two implementations compared are the slow event reference and the fast engine, replayed here over the committed fixture worlds — 15 pb3 programs replayed through both engines with every program PASSing its parity check, plus the pb4 PD13 v2 application and the pb4 tolerance-block read-out; the finer-data replay of the same [G p.19] section remains the open exception E5
- Finer-data replay ([G p.19], second comparison): `unavailable` — no sub-hourly (minute/tick) bars are acquired in 0B, so the [G p.19] realistic delayed/finer-data replay against the coarse simulator cannot run; fallback: the PD20 bar-level delay and adverse-price stress (fill at the open of the bar opening 1 h after the decision; stress variant +1 bar) and the engine-agreement decomposition on identical bars and fills (exception `E5`)

### Verdict labels ([G p.15]): VENUE ADAPTATION with venue, sample and spec version

- Venue: binance_usdm (linear stablecoin-margined perpetuals; [G p.13]); sample: 2020-03-31 .. 2026-10-01; spec version: `FROZEN_v2` `d58e347592fde121...`; baselines code commit `76fcb8789438`; frozen before search: True

| baseline | label | denominator | trace (spec / commit / snapshots) |
|---|---|---|---|
| `carry` | the funding-carry baseline ([G p.16]): financing and limits to arbitrage, not a constant yield | `115000` (the committed capital 1.15E (PD16 v2/D84); the deployed figure is reported beside it (D99 E-2)) | `d58e347592fd...` / `76fcb8789438` / 81738 snapshot ids (sha `87091a7779c7...`) |
| `trend` | the time-series trend baseline ([G p.16]); a volatility target is a convention, not a promise ([G p.19]) | `100000` (1.0 starting equity with the PD21 cash buffer disclosed) | `d58e347592fd...` / `76fcb8789438` / 81738 snapshot ids (sha `87091a7779c7...`) |
| `venue_benchmark` | the equal-weight venue return benchmark with one-decision-lagged membership (PD18, [G p.15]): the market-wide label does not apply to it | `1` (1.0 (a return-space comparator; [G p.15])) | `d58e347592fd...` / `76fcb8789438` / 81738 snapshot ids (sha `87091a7779c7...`) |
| `xsmom` | the cross-sectional momentum baseline ([G p.16]): a project adaptation, not an exact Liu-Tsyvinski-Wu claim | `100000` (1.0 starting equity ([G p.16])) | `d58e347592fd...` / `76fcb8789438` / 81738 snapshot ids (sha `87091a7779c7...`) |

- A venue return benchmark can be equal-weighted across eligible instruments using lagged membership, or weighted by another declared implementable rule. It must not be called the total crypto market return unless its weighting inputs and coverage justify that label. Keep BTC buy-and-hold and cash as additional simple comparators.

### Exact LTW replication: LIMITED ([G p.15], exception E4)

- Liu, Tsyvinski and Wu identify cryptocurrency market, size and momentum factors. Their asset-level crypto study is not a backtest of a modern single-venue perpetual universe. [S13] Preserve that distinction when carrying the original report's replication requirement into a free-data project.
- Gate B can pass the venue engine while marking exact LTW replication LIMITED. It cannot claim the original requirement was completed exactly when market-cap or author-sample data are missing. Keep this exception prominent in the final gate packet.
- Coin market capitalization needs historical circulating supply and price with credible availability metadata. Exchange quote volume, contract open interest and today's circulating supply are different quantities. If a trustworthy PIT market-cap panel is unavailable, do not call a low-volume-minus-high-volume portfolio the LTW size factor. Name it a liquidity sort and report the true size replication as unavailable.
- What prevents replication: no trustworthy point-in-time market-capitalisation panel (historical circulating supply with credible availability metadata) is available in 0B; no author data or author code are available in 0B; no author portfolio series is available to compare against on a common sample; the definition sheet's fields are not stated in the sources available in 0B, so the inputs and dates [G p.15] requires before an attempt are not satisfiable.

### Exceptions (open, [G p.34] narrow form)

Every open exception appears here and again in appendix D. Rows with `register_row = false` are record-local limitations; the exceptions register (`docs/exceptions.md`) is not edited by this work package and owns the `E<n>` rows.

| id | gate | missing evidence | claim prevented | work still permitted | fallback | closure condition |
|---|---|---|---|---|---|---|
| `E1` | A2, A3 / WP4, WP7, WP11 | Original-vintage (as-first-reported) SimFin statements: the FREE export holds only latest-vendor rows (94.8% with Restated Date != Publish Date, no accession/form); as-reported datasets return "Premium dataset ... upgrade to at least a BASIC subscription" (reports/wp4/entitlement_audit.json) | A point-in-time (PIT) certified value / profitability / investment factor reconstruction from SimFin [G p.6, p.11] | Price-factor validation (momentum, low volatility); engine and as-of join validation on the WP7 oracle and the bounded WP6 SEC sample; accounting factors on the exploratory panel | Exploratory accounting panel, every row `restated_unknown_vintage`, flagged `exclude_from_PIT_claim`; results labelled "fundamental-panel evidence LIMITED" [G p.11] | Original-vintage statements obtained (e.g. BASIC as-reported after a sample test, or a verified original-vintage dataset) and re-audited |
| `E2` | A3 / WP4, WP8 | Exact contemporaneous raw prices: SimFin prices are split-adjusted with no split column; splits are recoverable from adjusted-volume divisibility (D41) but rebuilt raw closes carry a cent-rounding band of 0.005 x factor, and reverse splits are not recoverable this way | An exact raw-close screen for names whose band straddles $5 or that have unsupported (reverse/ambiguous) splits | The $5 screen on the rebuilt raw close (D41); the $1M dollar-volume screen | Names inside the band or with unsupported splits are flagged and reported; if SEC verification of detected factors fails, D40 (drop the $5 screen) applies | Detected split factors verified against SEC for the audit split names, and a reverse-split method or evidence |
| `E3` | A3 / WP4, WP11, WP12 | Reliable historical market equity: SimFin daily `Shares Outstanding` is split-adjusted, undated beyond price date, null on 7.05% of rows, with 1,710 factor-of-two jumps; statement shares are weighted averages [G p.8] | Value factor (book equity / December market equity), value-weighted portfolios, size breakpoints and the French 2x3 layout | Equal-weight diagnostic portfolios; momentum and low-volatility equal-weight spreads | Equal weights only; value factor marked UNRESOLVED / LIMITED; size/value-weight comparisons labelled incomplete [G p.8, p.9] | Market equity verified on the audit names against SEC filings and a reliable shares series for the universe |
| `E4` | B1 / PB2, PB5, PB6 | Exact Liu–Tsyvinski–Wu replication inputs: no trustworthy point-in-time market-capitalisation panel (historical circulating supply with credible availability metadata) and no author data/code are available in 0B [G p.15] | Exact LTW size/momentum replication (the original requirement completed exactly); any claim that a crypto size factor was reconstructed [G p.15] | The venue adaptation to the actual perpetual universe: the starter eligibility universe, the three fixed deterministic baselines and the funding ledger, all labelled `VENUE ADAPTATION` with venue, sample and spec version; a low-volume-minus-high-volume portfolio is studied as a **liquidity sort** | `VENUE ADAPTATION` labels on every verdict; the LTW paper is kept as an economic reference and the definition sheet records exactly what prevents replication; true size replication reported unavailable [G p.15] | A trustworthy PIT market-cap panel (or the authors' data/code) is acquired and the definition sheet's inputs and dates are satisfiable, then the numerical reconstruction is attempted |
| `E5` | B2 / PB3, PB4, PB6 | Realistic delayed/finer-data execution replay: no sub-hourly (minute/tick) bars are acquired in 0B, so the [G p.19] replay against the coarse simulator cannot run on finer data | Fine-grained fill and delay realism: any claim that execution timing, partial fills or slippage were validated on sub-hourly data [G p.19] | Bar-level baselines on hourly bars (PB5) and the PD20 bar-level delay and adverse-price stress (baseline fill at the open of the bar opening 1 h after the decision; stress variant +1 bar) [G p.17]; the engine-agreement decomposition still runs on identical bars and fills [G p.19] | PD20 stress: fills only at a declared delayed bar open, never at the signal price, with the cost model's half-spread and impact as the adverse allowance; the price/funding/fee reconciliation and the slow-reference-versus-fast-engine parity stand | Sub-hourly data is acquired and the realistic delayed/finer-data replay is run and decomposed against the coarse simulator |
| `L-PB5-MANIFEST-FORM` (closed 2026-10-12) | B2 / PB5, PB6 | A `records.manifest_form` section in specs/crypto_spec.yaml: the pb5 fixture cited one (`05_manifest_and_report.yaml`'s plan_refs) and the spec carried none, so the crypto report's manifest key set was the fixture's own `required_keys` contract plus the additive `data_snapshots`/`comparators` blocks rather than a frozen spec row. CLOSED by the v3 addendum: the section exists and this record reads it from the live spec (source_manifest.crypto_spec.records_manifest_form) | That the crypto baseline manifest's FORM was fixed by the frozen spec rather than by the pb5 fixture's required-keys contract (closed: it is now fixed by the spec) | The freeze, the report and this record: the required key set this record checks comes from the spec's own `records.manifest_form` row, and every key it publishes is read from the written artifact | None needed while the section exists: the record publishes the spec's key list and the additive blocks. The closure re-ran nothing: the frozen pair's provenance stays its own freeze manifest, which records the FROZEN_v2 canonical hash it ran under | A crypto spec version that carries the section (a new version with a written reason, [G p.9]) |
| `L-LTW-DEFINITION-SHEET` | B1 / PB6 | The paper's own methodology tables: the sources available in 0B are the [G p.15] anchor paragraph and the [S13] citation ([G p.39]); the Liu-Tsyvinski-Wu paper itself is not in the repository and no author data or code were acquired, so the definition sheet's fields are recorded as not stated in the available sources rather than filled from elsewhere | That the definition sheet is a faithful transcription of the paper's own sample, filters, market-cap inputs, return interval, sort timing, breakpoints, weights and missing-value rules | The venue-adapted baselines and the paper as an economic reference; every definition-sheet field the available sources do state is transcribed with its source | The sheet carries `not_stated_in_the_available_sources` for those fields with the reason, and the record states that numerical reconstruction is not attempted | The paper's inputs (or the authors' data/code) are available and the definition sheet's sample and dates become satisfiable (E4's closure condition) |
| `L-0C-CAMPAIGN-GATE` | B2 / PB6 | The controller's signature on this record: [G p.2] requires a signed gate record, [G p.34] assigns the signature, and D4/D134 keep the four sign-off rows reserved for the user, so this builder's record is `awaiting_controller_signature` by construction | That an unsigned record completes Gate B: docs/plan_phase0c.md section 9.1 requires Gate B signed before any certification campaign | Every 0C build activity that does not consume real discovery performance; the record itself is the artefact the controller signs | The controller's decision D-row for Gate B (the D134 pattern for Gate A), taken under the AFK mandate with user review pending | The controller records the Gate B decision and the user's signature fills the four sign-off rows |

### Signature

Each row is `CONTROLLER-SIGNOFF-REQUIRED` with a `null` name and date: the controller signs ([G p.34], D4/D134). [G p.34]: The data reviewer signs snapshots and mappings; the implementation reviewer signs deterministic fixtures; the statistical reviewer signs split, null and inference code; the final reviewer signs holdout access and disposition.

| role | scope | status | signed by | signed on |
|---|---|---|---|---|
| `data_reviewer` | snapshots and mappings: the acquired Binance archive snapshots and their checksums, the instrument master and the PB2 universe mappings | `CONTROLLER-SIGNOFF-REQUIRED` | None | None |
| `implementation_reviewer` | deterministic fixtures: the pb2-pb5 oracles and the two ledger replays, including the slow-reference-versus-fast-engine parity | `CONTROLLER-SIGNOFF-REQUIRED` | None | None |
| `statistical_reviewer` | split, null and inference code: in Phase 0B no split, null or inference code exists (that is Phase 0C's subject, docs/plan_phase0c.md); the Phase 0B object of this role is the baseline metric code (src/aiquant/crypto/baselines/) and the PD13 v2 tolerance application | `CONTROLLER-SIGNOFF-REQUIRED` | None | None |
| `final_reviewer` | holdout access and disposition: Phase 0B uses no holdout (the sealed holdout is a Phase 0C construct), and the Phase 0B disposition is the Gate B record itself | `CONTROLLER-SIGNOFF-REQUIRED` | None | None |

### Limitations and must-nots (page-one summary; the full text is in the appendix)

- **Not an alpha claim, not a promotion.** Insufficient independent evidence must not be converted into a positive result by relaxing a threshold.
- **Exact LTW replication LIMITED.** exact LTW replication LIMITED ([G p.15]): the LTW paper is kept as an economic reference, a low-volume-minus-high-volume portfolio would be a liquidity sort and never the LTW size factor, and true size replication is reported unavailable (E4)
- **Labels.** every baseline verdict is labelled VENUE ADAPTATION with venue, sample and specification version; the report's forbidden-label flag is True
- **Bounded readings ([G p.16]; D137).** the frozen baseline report's cross-day aggregates are BOUNDED readings where its own `aggregation` record says so (mode=bounded): they are never presented as exact values, while every aggregate without such a record is exact and the per-day records and digests are untouched (D137). This record publishes no aggregate of its own from them; it publishes identities, denominators and the report's own statements
- **Funding coverage ([G p.7]; D135).** the frozen report's `funding_coverage` block is published: a settlement whose mark the venue's tape does not carry is skipped and recorded (found/expected per baseline), never valued at a guessed number ([G p.7]; the class-13 decision, D135)
- **Independent review.** Claimed: `False`. A solo developer can perform these reviews at different times using fresh checklists, but should seek an independent review before presenting strong performance claims.
- **Must-nots (appendix H, 14 in full).** `Q1` Claim an exact Liu-Tsyvinski-Wu replication, or that a crypto size factor was reconstructed. `Q2` Call the equal-weight venue benchmark the total crypto market return. `Q4` Claim fine-grained fill or delay realism validated on sub-hourly data. `Q12` Claim crypto strategy promotion, or proceed to Phase 1, from this record: it is unsigned, and promotion needs Gate B signed plus Gate C and one holdout decision.
- **The enduring rule ([G p.36], appendix K).** The enduring project rule is simple: every reported return must connect to a known data version, a permitted decision, an actual simulated holding and a recorded selection history.

## Appendix

### A. Source manifest ([G p.2] source snapshot, code version)

- code commit `83b77538d36cbb3268f14c0d6361123d1e9569e6`; code source digest `5199ddadc0284b43...`; Python `3.11.6`; package `0.0.1`
- lockfile `uv.lock` sha256 `47712107ec13442f3b4dff7b0219c34dc6f9d373763758fa039cfda026610203`
- crypto spec `specs/crypto_spec.yaml` `FROZEN_v3`: canonical `2a750ba9302705f823c5b6263a612702e68f4f57ae324f93bbf2a972d04d5ce4`, file `60f831df36b41193f0a43ef1f419f542f1220fbe98219e3a2e0dcb2d92a1e385`; the PB2 audit recorded `d58e347592fde1213bde411282e6788e5e65fbc84b16c9a10cb0efb157475b45` (matches: False)
- frozen baselines: commit `76fcb878943891fe45c17d2c0be80295c694d91b` (`2026-10-15T08:24:16.548Z`, frozen before search: True); spec as recorded `FROZEN_v2` `d58e347592fde121...`; note: the crypto loader's spec digest IS the canonical-JSON digest, so the freeze records the same value under `spec_file_sha256` and `spec_canonical_json_sha256`; this record's `crypto_spec.file_sha256` publishes the byte digest of the spec file separately (PB6 design section 9, escalation 4). This is the version the PUBLISHED numbers were produced under: the spec's own `records.manifest_prior_version_provenance` row records that the pair is not rebased when the live spec gains an additive version

| baseline module | canonical hash |
|---|---|
| `src/aiquant/crypto/baselines/carry.py` | `40ed0b1871b10b5a08310405d1738be93a1077b86a993a39c54beaaf6103d9c1` |
| `src/aiquant/crypto/baselines/trend.py` | `edbf6e5ce380986d67d07f04f1b28ad7e2342b3c08d8226e258c2e8e36047728` |
| `src/aiquant/crypto/baselines/venue_benchmark.py` | `150468ba98e101f247bb4236a2b5713066a65f21e3d67bd84a8f4465a802d487` |
| `src/aiquant/crypto/baselines/xsmom.py` | `56141cef20db50aae0d9379d30ff594c71d0ebeba8e6f041e0560a7316cb619b` |

Market data (B1 evidence):

- `reports/pb1/source_by_instrument.json` `pb1_source_by_instrument_v1`, provider `binance`, adapter commit `006caa37d099b4d536d1622e03dffe64987a8c7e`, generated 2026-10-11T00:06:31.307405Z; 3988 instrument rows, 35 recorded failures, 3 ambiguities

| feed | symbols | files | rows |
|---|---|---|---|
| `spot_klines` | 2 | 186 | 135868 |
| `um_funding_rate` | 983 | 22961 | 2939769 |
| `um_klines` | 1051 | 32627 | 17597263 |
| `um_mark_price_klines` | 1039 | 25015 | 17815808 |

- coverage lists: `funding_without_klines` 1, `klines_without_funding` 69, `klines_without_mark` 13, `mark_without_klines` 1, `um_funding_rate_symbols` 983, `um_klines_symbols` 1051, `um_mark_price_klines_symbols` 1039
- archive versus API: fundingRate: the monthly archive and GET /fapi/v1/fundingRate agreed on every settlement compared in the BTC/ETH slice (93/93 per symbol, 2026-10-11)
- `reports/pb2/universe.json` `pb2_universe_audit_v1`: 2376 decisions, 1051 instruments, 2020-03-31..2026-10-01; membership log `membership_log.jsonl.gz` 2497176 rows sha256 `e3fbe2a26791efd2...`
- gap classification: absent days by reason `no_trade` 16156, `outage` 337, `terminated` 136883; unusable days 1178; instruments with complete coverage 982 of 1051
- shared engine (equity account pair, D131): commit `df25dc38f892`, 36 of 36 runs complete, 72 segments (36 flat), 0 recorded engine raises

| artifact | sha256 | recorded in |
|---|---|---|
| `reports/pb1/archive_manifest.json` | `8255bf5151ea2a48073abaa650931521caf1fbbfdf89d80723ed93e3b0f0ec61` | the PB1 acceptance artifact itself |
| `reports/pb1/source_by_instrument.json` | `a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165` | the PB1 acceptance artifact itself (no two-run pair was recorded for the PB1 reports; the record pins the bytes its verdicts were read from) |
| `reports/pb1/source_by_instrument.md` | `58578295e0ed0c69f6c1922208564282a134e45dfb0f2ff1604a61e7c4bb8c20` | the PB1 acceptance artifact itself |
| `reports/pb2/universe.json` | `ea417ba86fbab1d19a7fb3bf7d306569e505d7ea3bd2dbee67f42954c21c0cc7` | docs/decision_log.md D116 (the definitive trimmed audit pair) |
| `reports/pb2/universe.md` | `b1d9eca268c0a6deb5e1f4aa73511253713c2e9f09e7ff05694b561ec678f64d` | docs/decision_log.md D116 |
| `reports/pb5/baseline_freeze.json` | `47742c946830825be51a577f1b7edf02e7194ce1db54a03e6ad407feb406cee7` | docs/decision_log.md D138 (docs/verification_log.md 2026-10-15 row) |
| `reports/pb5/baselines.json` | `2b12b896d61fe794e63d4d5d4df87a1e0db3e5af7d045ab123ea2ba9d64c9df5` | docs/decision_log.md D138 (the accepted concurrent pair, byte-identical; docs/verification_log.md 2026-10-15 row) |
| `reports/pb5/baselines.md` | `e50560b51c8295448ae7f97faa29d94986698b006003eecc1d5a317e9dac3ab1` | docs/decision_log.md D138 (docs/verification_log.md 2026-10-15 row) |
| `reports/runner/account_performance.json` | `8b7eed17481cc8d00ceab8f268c1acbaf1ff00def2ea74053983683f0bc8b568` | docs/decision_log.md D131 (the concurrent account pair) |
| `reports/runner/account_performance.md` | `665e2a9da80c87b6ada6f329c416378e97cc88d413cf8fbacef5ad9740a09560` | docs/decision_log.md D131 |

Documents recorded (not pinned): recorded, not pinned: these documents grow by design (a new decision row must not break make gate-b); the exception register is parsed live from the file it pins

| document | sha256 |
|---|---|
| `docs/decision_log.md` | `3deea6d8afba6cd8c9abfb12f73d9b6d80abb6498b912e9395e3c9f7f8ea24de` |
| `docs/exceptions.md` | `48e72b0b5cf24a5e4f071671fe584ad860b1621b157aee09ad5979db91cdadb1` |
| `docs/plan_phase0b.md` | `30085ffac70846497a6de3597c94660afdb0a20c1992a204aa34a8e873355e74` |
| `docs/status.md` | `6c7d279e732466b654065cea03aec32a6de47a98ba1167244367a9f5b4cd7efd` |
| `docs/traceability.md` | `c6a7f17f5746ad0794c003bf408772fa8a8af7678719ba9223e291427a34681a` |
| `docs/verification_log.md` | `5d3c2a9408d8b454a4e3fb49f5e7efcd83ed7d1dab59edd4f3d117399948e562` |

### B. Checks performed ([G p.2]; run by this target, manifest-verified first)

| check | command | checks | marker | stdout sha256 |
|---|---|---|---|---|
| `pb2_universe_fixtures` | `python tests/fixtures/hand/pb2/verify_oracle.py` | 71465 | `ALL AGREE` | `52e4a49dad194886...` |
| `pb3_ledger_fixtures` | `python tests/fixtures/hand/pb3/verify_oracle.py` | 9930 | `RESULT: ALL AGREE` | `da68706458fbb1bb...` |
| `pb4_report_fixtures` | `python tests/fixtures/hand/pb4/verify_oracle.py` | 648 | `RESULT: ALL AGREE` | `68fd3ead0406729b...` |
| `pb5_baseline_fixtures` | `python tests/fixtures/hand/pb5/verify_oracle.py` | 8766 | `RESULT: ALL AGREE` | `4e9ac00ca5d00229...` |
| `pb3_ledger_replay` | `python -m aiquant.crypto.ledger_cli --fixture pb3` | — | `OVERALL` | `a3d6bb7a45ee661d...` |
| `pb4_tolerance_block` | `python -m aiquant.gates.tolerance_readout` | — | `PB4_TOLERANCE_READOUT` | `a4715f0ef3fa566b...` |
| `pb4_tolerance_replay` | `python -m aiquant.crypto.ledger_cli --fixture pb4` | — | `verdict PASS` | `69fbf0ba14bedee4...` |

Test suites cited (collected here; `make check` runs them):

| suite | tests collected | role |
|---|---|---|
| `tests/unit/crypto` | 520 | the crypto modules' unit suites (plan PB1-PB5; every rejection path) |
| `tests/integration` | 997 | the fixture-driven integration suites (pb2-pb5 oracles replayed) |
| `tests/property` | 30 | ledger identity, funding-sign and rounding properties ([G p.8]) |
| `tests/pit` | 760 | leakage and point-in-time tests (cutoff perturbation, prefix equality; [G p.27]) |
| `tests/repro` | 12 | two-run reproducibility and manifest resolution ([G p.2]) |
| `tests/unit/gates` | 105 | this record's own content assertions (plan PB6 acceptance) |

### C. Engine agreement in detail ([G p.19])

- [G p.19]: 'Unexplained P&L residuals block promotion.' The parity check enforces it: a residual above its per-event bound at an event that is not a declared rounding event blocks regardless of the totals, and so does a total residual above the applied tolerance (PD13 v2/D85). A blocking parity exits the replay non-zero, which stops this record from being written at all.
- The original's broad Sharpe agreement rule is not enough: offsetting accounting errors can produce similar Sharpe ratios. Unexplained P&L residuals block promotion.
- position changes, funding and fees: 15 pb3 programs on identical bars and fills: every program PASSes its parity check with a largest single-event residual of 51/858993459200 or less against an applied tolerance of 7/50 or more; the residual magnitudes are the fast engine's float64 representation
- two-implementation independence: the import/AST scan test in tests/unit/crypto/test_pb3_ledger.py; the replay command exercises both implementations

| program | digest | largest residual | event | total | applied tolerance | verdict |
|---|---|---|---|---|---|---|
| `o1_same_hour_funding_and_fill` | `353a2ebb637d82d3...` | `0.00000000000582076609134674072265625` | 1 | `0.0000000000116415321826934814453125` | `0.03` | PASS |
| `o2_same_hour_funding_and_mark` | `7c790140e9293d3c...` | `0.000000000002910383045673370361328125` | 0 | `0.00000000000582076609134674072265625` | `0.02` | PASS |
| `p7_parity` | `0b6568057d9c845c...` | `0.000000000003595790332155957003124058247` | 2 | `0.000000000008161729639368786592967808247` | `0.04` | PASS |
| `s1_long` | `df779ab350c6fec0...` | `0.00000000005937181413173675537109375` | 13 | `0.0000000003399325265718289301730692387` | `0.14` | PASS |
| `s2_short` | `6d86d774a39c648f...` | `0.000000000008731149137020111083984375` | 8 | `0.00000000002331717041670344769954681396` | `0.09` | PASS |
| `s3_short` | `c26dab3c658be0e6...` | `0.00000000002910383045673370361328125` | 16 | `0.000000000224099494516849517822265625` | `0.17` | PASS |
| `s3b_short_4h` | `90fbf923ca15bd0c...` | `0.00000000004074536263942718505859375` | 9 | `0.0000000002130403942146585904993116856` | `0.1` | PASS |
| `s4_rebalance` | `610f4af58d97c72a...` | `0.00000000001094304025173187255859375` | 3 | `0.00000000008496044543448988406453281641` | `0.14` | PASS |
| `s4_untradeable` | `d66f6276d579a199...` | `0.000000000005820788295807233225787058473` | 4 | `0.00000000001164155438715397394844330847` | `0.06` | PASS |
| `s5_carry_perp_A` | `10b5cd560bcd8f6e...` | `0.0000000000074370764195919036865234375` | 5 | `0.0000000000260961242020130157470703125` | `0.07` | PASS |
| `s5_carry_perp_B` | `12008febec1bb840...` | `0.000000000005516223609447479248046875` | 4 | `0.0000000000222544185817241668701171875` | `0.07` | PASS |
| `s5_carry_perp_C` | `28a9540272a8d8bf...` | `0` | None | `0` | `0.04` | PASS |
| `s5_carry_spot_A` | `11d0bade18839cf7...` | `0.0000000000116415321826934814453125` | 3 | `0.000000000015483237802982330322265625` | `0.04` | PASS |
| `s5_carry_spot_B` | `11d0bade18839cf7...` | `0.0000000000116415321826934814453125` | 3 | `0.000000000015483237802982330322265625` | `0.04` | PASS |
| `s5_carry_spot_C` | `11d0bade18839cf7...` | `0.0000000000116415321826934814453125` | 3 | `0.000000000015483237802982330322265625` | `0.04` | PASS |

Decompositions (parsed from the replay's own output):

| program | timing | fills | rounding | costs | margin_events | unexplained | total |
|---|---|---|---|---|---|---|---|
| `o1_same_hour_funding_and_fill` | `0` | `0` | `0` | `0` | `0` | `0.00000000000582076609134674072265625` | `0.00000000000582076609134674072265625` |
| `o2_same_hour_funding_and_mark` | `0` | `0` | `0` | `0` | `0` | `0.000000000002910383045673370361328125` | `0.000000000002910383045673370361328125` |
| `p7_parity` | `0` | `0.00000000000181607902050018310546875` | `0.000000000000845827162265777587890625` | `0.00000000000001150206117017660290002822876` | `0` | `0.00000000000007645204277650918811559677124` | `0.000000000002749860286712646484375` |
| `s1_long` | `0` | `0` | `0` | `0.000000000000009237055564881302416324615479` | `0` | `0.00000000005936257707617187406867742538` | `0.00000000005937181413173675537109375` |
| `s2_short` | `0` | `0` | `0` | `0` | `0` | `0.000000000008731149137020111083984375` | `0.000000000008731149137020111083984375` |
| `s3_short` | `0` | `0` | `0` | `0` | `0` | `0.00000000002910383045673370361328125` | `0.00000000002910383045673370361328125` |
| `s3b_short_4h` | `0` | `0` | `0` | `0.000000000000003197442310920450836420059204` | `0` | `0.00000000004074216519711626460775732994` | `0.00000000004074536263942718505859375` |
| `s4_rebalance` | `0` | `0` | `0.000000000027008354663848876953125` | `0.000000000000008242295734817162156105041504` | `0` | `-0.00000000002114926473950617946684360504` | `0.0000000000058673322200775146484375` |
| `s4_untradeable` | `0` | `0` | `0` | `0` | `0` | `0.00000000000582076609134674072265625` | `0.00000000000582076609134674072265625` |
| `s5_carry_perp_A` | `0` | `0` | `0` | `0.00000000000001909938873723149299621582031` | `0` | `0.00000000000741797703085467219352722168` | `0.0000000000074370764195919036865234375` |
| `s5_carry_perp_B` | `0` | `0` | `0` | `0.00000000000001432454155292361974716186523` | `0` | `0.000000000002009439413086511194705963135` | `0.000000000002023763954639434814453125` |
| `s5_carry_perp_C` | `0` | `0` | `0` | `0` | `0` | `0` | `0` |
| `s5_carry_spot_A` | `0` | `0.0000000000116415321826934814453125` | `0` | `0.000000000000007776179700158536434173583984` | `0` | `-0.00000000001152125150838401168584823608` | `0.0000000000001280568540096282958984375` |
| `s5_carry_spot_B` | `0` | `0.0000000000116415321826934814453125` | `0` | `0.000000000000007776179700158536434173583984` | `0` | `-0.00000000001152125150838401168584823608` | `0.0000000000001280568540096282958984375` |
| `s5_carry_spot_C` | `0` | `0.0000000000116415321826934814453125` | `0` | `0.000000000000007776179700158536434173583984` | `0` | `-0.00000000001152125150838401168584823608` | `0.0000000000001280568540096282958984375` |

Larger-ledger application (`python -m aiquant.gates.tolerance_readout (the pb4 report's own published tolerance block; manifest-verified before it runs)`, `3` events): applied total tolerance `10`, verdict `PASS`; every figure is the pb4 report's own published reading (no value is re-derived here): the applied total tolerance is min(sum of per-event bounds, 1 bp x mean account equity) — verified at build time — and the materiality cap is the smaller (or equal) side, so it is the binding side of that min; the pb4 fixture world exercises the passing, cap-exceeding and unexplained-blocking streams, which the pb4 report oracle verifies

Shared engine: the crypto ledger runs on the same shared engine whose equity-side identity this record publishes ([G p.12]); the agreement measured here is the crypto pair's own

### D. Exceptions (the same rows as page one, in the [G p.34] narrow form)

| id | gate | missing evidence | claim prevented | work still permitted | fallback | closure condition |
|---|---|---|---|---|---|---|
| `E1` | A2, A3 / WP4, WP7, WP11 | Original-vintage (as-first-reported) SimFin statements: the FREE export holds only latest-vendor rows (94.8% with Restated Date != Publish Date, no accession/form); as-reported datasets return "Premium dataset ... upgrade to at least a BASIC subscription" (reports/wp4/entitlement_audit.json) | A point-in-time (PIT) certified value / profitability / investment factor reconstruction from SimFin [G p.6, p.11] | Price-factor validation (momentum, low volatility); engine and as-of join validation on the WP7 oracle and the bounded WP6 SEC sample; accounting factors on the exploratory panel | Exploratory accounting panel, every row `restated_unknown_vintage`, flagged `exclude_from_PIT_claim`; results labelled "fundamental-panel evidence LIMITED" [G p.11] | Original-vintage statements obtained (e.g. BASIC as-reported after a sample test, or a verified original-vintage dataset) and re-audited |
| `E2` | A3 / WP4, WP8 | Exact contemporaneous raw prices: SimFin prices are split-adjusted with no split column; splits are recoverable from adjusted-volume divisibility (D41) but rebuilt raw closes carry a cent-rounding band of 0.005 x factor, and reverse splits are not recoverable this way | An exact raw-close screen for names whose band straddles $5 or that have unsupported (reverse/ambiguous) splits | The $5 screen on the rebuilt raw close (D41); the $1M dollar-volume screen | Names inside the band or with unsupported splits are flagged and reported; if SEC verification of detected factors fails, D40 (drop the $5 screen) applies | Detected split factors verified against SEC for the audit split names, and a reverse-split method or evidence |
| `E3` | A3 / WP4, WP11, WP12 | Reliable historical market equity: SimFin daily `Shares Outstanding` is split-adjusted, undated beyond price date, null on 7.05% of rows, with 1,710 factor-of-two jumps; statement shares are weighted averages [G p.8] | Value factor (book equity / December market equity), value-weighted portfolios, size breakpoints and the French 2x3 layout | Equal-weight diagnostic portfolios; momentum and low-volatility equal-weight spreads | Equal weights only; value factor marked UNRESOLVED / LIMITED; size/value-weight comparisons labelled incomplete [G p.8, p.9] | Market equity verified on the audit names against SEC filings and a reliable shares series for the universe |
| `E4` | B1 / PB2, PB5, PB6 | Exact Liu–Tsyvinski–Wu replication inputs: no trustworthy point-in-time market-capitalisation panel (historical circulating supply with credible availability metadata) and no author data/code are available in 0B [G p.15] | Exact LTW size/momentum replication (the original requirement completed exactly); any claim that a crypto size factor was reconstructed [G p.15] | The venue adaptation to the actual perpetual universe: the starter eligibility universe, the three fixed deterministic baselines and the funding ledger, all labelled `VENUE ADAPTATION` with venue, sample and spec version; a low-volume-minus-high-volume portfolio is studied as a **liquidity sort** | `VENUE ADAPTATION` labels on every verdict; the LTW paper is kept as an economic reference and the definition sheet records exactly what prevents replication; true size replication reported unavailable [G p.15] | A trustworthy PIT market-cap panel (or the authors' data/code) is acquired and the definition sheet's inputs and dates are satisfiable, then the numerical reconstruction is attempted |
| `E5` | B2 / PB3, PB4, PB6 | Realistic delayed/finer-data execution replay: no sub-hourly (minute/tick) bars are acquired in 0B, so the [G p.19] replay against the coarse simulator cannot run on finer data | Fine-grained fill and delay realism: any claim that execution timing, partial fills or slippage were validated on sub-hourly data [G p.19] | Bar-level baselines on hourly bars (PB5) and the PD20 bar-level delay and adverse-price stress (baseline fill at the open of the bar opening 1 h after the decision; stress variant +1 bar) [G p.17]; the engine-agreement decomposition still runs on identical bars and fills [G p.19] | PD20 stress: fills only at a declared delayed bar open, never at the signal price, with the cost model's half-spread and impact as the adverse allowance; the price/funding/fee reconciliation and the slow-reference-versus-fast-engine parity stand | Sub-hourly data is acquired and the realistic delayed/finer-data replay is run and decomposed against the coarse simulator |
| `L-PB5-MANIFEST-FORM` (closed 2026-10-12) | B2 / PB5, PB6 | A `records.manifest_form` section in specs/crypto_spec.yaml: the pb5 fixture cited one (`05_manifest_and_report.yaml`'s plan_refs) and the spec carried none, so the crypto report's manifest key set was the fixture's own `required_keys` contract plus the additive `data_snapshots`/`comparators` blocks rather than a frozen spec row. CLOSED by the v3 addendum: the section exists and this record reads it from the live spec (source_manifest.crypto_spec.records_manifest_form) | That the crypto baseline manifest's FORM was fixed by the frozen spec rather than by the pb5 fixture's required-keys contract (closed: it is now fixed by the spec) | The freeze, the report and this record: the required key set this record checks comes from the spec's own `records.manifest_form` row, and every key it publishes is read from the written artifact | None needed while the section exists: the record publishes the spec's key list and the additive blocks. The closure re-ran nothing: the frozen pair's provenance stays its own freeze manifest, which records the FROZEN_v2 canonical hash it ran under | A crypto spec version that carries the section (a new version with a written reason, [G p.9]) |
| `L-LTW-DEFINITION-SHEET` | B1 / PB6 | The paper's own methodology tables: the sources available in 0B are the [G p.15] anchor paragraph and the [S13] citation ([G p.39]); the Liu-Tsyvinski-Wu paper itself is not in the repository and no author data or code were acquired, so the definition sheet's fields are recorded as not stated in the available sources rather than filled from elsewhere | That the definition sheet is a faithful transcription of the paper's own sample, filters, market-cap inputs, return interval, sort timing, breakpoints, weights and missing-value rules | The venue-adapted baselines and the paper as an economic reference; every definition-sheet field the available sources do state is transcribed with its source | The sheet carries `not_stated_in_the_available_sources` for those fields with the reason, and the record states that numerical reconstruction is not attempted | The paper's inputs (or the authors' data/code) are available and the definition sheet's sample and dates become satisfiable (E4's closure condition) |
| `L-0C-CAMPAIGN-GATE` | B2 / PB6 | The controller's signature on this record: [G p.2] requires a signed gate record, [G p.34] assigns the signature, and D4/D134 keep the four sign-off rows reserved for the user, so this builder's record is `awaiting_controller_signature` by construction | That an unsigned record completes Gate B: docs/plan_phase0c.md section 9.1 requires Gate B signed before any certification campaign | Every 0C build activity that does not consume real discovery performance; the record itself is the artefact the controller signs | The controller's decision D-row for Gate B (the D134 pattern for Gate A), taken under the AFK mandate with user review pending | The controller records the Gate B decision and the user's signature fills the four sign-off rows |

**`E1`** (source: docs/exceptions.md; opened 2026-10-05; register row: True; gate/WP: A2, A3 / WP4, WP7, WP11)

- missing evidence: Original-vintage (as-first-reported) SimFin statements: the FREE export holds only latest-vendor rows (94.8% with Restated Date != Publish Date, no accession/form); as-reported datasets return "Premium dataset ... upgrade to at least a BASIC subscription" (reports/wp4/entitlement_audit.json)
- claim prevented: A point-in-time (PIT) certified value / profitability / investment factor reconstruction from SimFin [G p.6, p.11]
- work still permitted: Price-factor validation (momentum, low volatility); engine and as-of join validation on the WP7 oracle and the bounded WP6 SEC sample; accounting factors on the exploratory panel
- fallback: Exploratory accounting panel, every row `restated_unknown_vintage`, flagged `exclude_from_PIT_claim`; results labelled "fundamental-panel evidence LIMITED" [G p.11]
- closure condition: Original-vintage statements obtained (e.g. BASIC as-reported after a sample test, or a verified original-vintage dataset) and re-audited

**`E2`** (source: docs/exceptions.md; opened 2026-10-05; register row: True; gate/WP: A3 / WP4, WP8)

- missing evidence: Exact contemporaneous raw prices: SimFin prices are split-adjusted with no split column; splits are recoverable from adjusted-volume divisibility (D41) but rebuilt raw closes carry a cent-rounding band of 0.005 x factor, and reverse splits are not recoverable this way
- claim prevented: An exact raw-close screen for names whose band straddles $5 or that have unsupported (reverse/ambiguous) splits
- work still permitted: The $5 screen on the rebuilt raw close (D41); the $1M dollar-volume screen
- fallback: Names inside the band or with unsupported splits are flagged and reported; if SEC verification of detected factors fails, D40 (drop the $5 screen) applies
- closure condition: Detected split factors verified against SEC for the audit split names, and a reverse-split method or evidence

**`E3`** (source: docs/exceptions.md; opened 2026-10-05; register row: True; gate/WP: A3 / WP4, WP11, WP12)

- missing evidence: Reliable historical market equity: SimFin daily `Shares Outstanding` is split-adjusted, undated beyond price date, null on 7.05% of rows, with 1,710 factor-of-two jumps; statement shares are weighted averages [G p.8]
- claim prevented: Value factor (book equity / December market equity), value-weighted portfolios, size breakpoints and the French 2x3 layout
- work still permitted: Equal-weight diagnostic portfolios; momentum and low-volatility equal-weight spreads
- fallback: Equal weights only; value factor marked UNRESOLVED / LIMITED; size/value-weight comparisons labelled incomplete [G p.8, p.9]
- closure condition: Market equity verified on the audit names against SEC filings and a reliable shares series for the universe

**`E4`** (source: docs/exceptions.md; opened 2026-10-11; register row: True; gate/WP: B1 / PB2, PB5, PB6)

- missing evidence: Exact Liu–Tsyvinski–Wu replication inputs: no trustworthy point-in-time market-capitalisation panel (historical circulating supply with credible availability metadata) and no author data/code are available in 0B [G p.15]
- claim prevented: Exact LTW size/momentum replication (the original requirement completed exactly); any claim that a crypto size factor was reconstructed [G p.15]
- work still permitted: The venue adaptation to the actual perpetual universe: the starter eligibility universe, the three fixed deterministic baselines and the funding ledger, all labelled `VENUE ADAPTATION` with venue, sample and spec version; a low-volume-minus-high-volume portfolio is studied as a **liquidity sort**
- fallback: `VENUE ADAPTATION` labels on every verdict; the LTW paper is kept as an economic reference and the definition sheet records exactly what prevents replication; true size replication reported unavailable [G p.15]
- closure condition: A trustworthy PIT market-cap panel (or the authors' data/code) is acquired and the definition sheet's inputs and dates are satisfiable, then the numerical reconstruction is attempted

**`E5`** (source: docs/exceptions.md; opened 2026-10-11; register row: True; gate/WP: B2 / PB3, PB4, PB6)

- missing evidence: Realistic delayed/finer-data execution replay: no sub-hourly (minute/tick) bars are acquired in 0B, so the [G p.19] replay against the coarse simulator cannot run on finer data
- claim prevented: Fine-grained fill and delay realism: any claim that execution timing, partial fills or slippage were validated on sub-hourly data [G p.19]
- work still permitted: Bar-level baselines on hourly bars (PB5) and the PD20 bar-level delay and adverse-price stress (baseline fill at the open of the bar opening 1 h after the decision; stress variant +1 bar) [G p.17]; the engine-agreement decomposition still runs on identical bars and fills [G p.19]
- fallback: PD20 stress: fills only at a declared delayed bar open, never at the signal price, with the cost model's half-spread and impact as the adverse allowance; the price/funding/fee reconciliation and the slow-reference-versus-fast-engine parity stand
- closure condition: Sub-hourly data is acquired and the realistic delayed/finer-data replay is run and decomposed against the coarse simulator

**`L-PB5-MANIFEST-FORM`** (source: specs/pb5_design.md section 8.7 (the PK5 escalation E7); docs/status.md section 5; opened 2026-10-12; register row: False; gate/WP: B2 / PB5, PB6)

- missing evidence: A `records.manifest_form` section in specs/crypto_spec.yaml: the pb5 fixture cited one (`05_manifest_and_report.yaml`'s plan_refs) and the spec carried none, so the crypto report's manifest key set was the fixture's own `required_keys` contract plus the additive `data_snapshots`/`comparators` blocks rather than a frozen spec row. CLOSED by the v3 addendum: the section exists and this record reads it from the live spec (source_manifest.crypto_spec.records_manifest_form)
- claim prevented: That the crypto baseline manifest's FORM was fixed by the frozen spec rather than by the pb5 fixture's required-keys contract (closed: it is now fixed by the spec)
- work still permitted: The freeze, the report and this record: the required key set this record checks comes from the spec's own `records.manifest_form` row, and every key it publishes is read from the written artifact
- fallback: None needed while the section exists: the record publishes the spec's key list and the additive blocks. The closure re-ran nothing: the frozen pair's provenance stays its own freeze manifest, which records the FROZEN_v2 canonical hash it ran under
- closure condition: A crypto spec version that carries the section (a new version with a written reason, [G p.9])
- closed on 2026-10-12 — closure evidence: specs/crypto_spec.yaml v3 (FROZEN_v3): the `records` section carries `manifest_form`, `manifest_file`, `manifest_additive_blocks`, `manifest_baseline_hashes` and `manifest_prior_version_provenance`; the written reason is metadata.version_3_change_reason and the loader requires the new status (src/aiquant/crypto/spec.py). This record's source_manifest.crypto_spec.records_manifest_form publishes the section it read. The controller's E7 decision of 2026-10-12; the addendum is additive, so no frozen run was rebased and no fixture re-derivation was needed

**`L-LTW-DEFINITION-SHEET`** (source: specs/pb6_design.md PB6-7; [G p.15]; docs/exceptions.md E4; opened 2026-10-12; register row: False; gate/WP: B1 / PB6)

- missing evidence: The paper's own methodology tables: the sources available in 0B are the [G p.15] anchor paragraph and the [S13] citation ([G p.39]); the Liu-Tsyvinski-Wu paper itself is not in the repository and no author data or code were acquired, so the definition sheet's fields are recorded as not stated in the available sources rather than filled from elsewhere
- claim prevented: That the definition sheet is a faithful transcription of the paper's own sample, filters, market-cap inputs, return interval, sort timing, breakpoints, weights and missing-value rules
- work still permitted: The venue-adapted baselines and the paper as an economic reference; every definition-sheet field the available sources do state is transcribed with its source
- fallback: The sheet carries `not_stated_in_the_available_sources` for those fields with the reason, and the record states that numerical reconstruction is not attempted
- closure condition: The paper's inputs (or the authors' data/code) are available and the definition sheet's sample and dates become satisfiable (E4's closure condition)

**`L-0C-CAMPAIGN-GATE`** (source: docs/plan_phase0c.md section 9.1; [G p.2, 34]; opened 2026-10-12; register row: False; gate/WP: B2 / PB6)

- missing evidence: The controller's signature on this record: [G p.2] requires a signed gate record, [G p.34] assigns the signature, and D4/D134 keep the four sign-off rows reserved for the user, so this builder's record is `awaiting_controller_signature` by construction
- claim prevented: That an unsigned record completes Gate B: docs/plan_phase0c.md section 9.1 requires Gate B signed before any certification campaign
- work still permitted: Every 0C build activity that does not consume real discovery performance; the record itself is the artefact the controller signs
- fallback: The controller's decision D-row for Gate B (the D134 pattern for Gate A), taken under the AFK mandate with user review pending
- closure condition: The controller records the Gate B decision and the user's signature fills the four sign-off rows

### E. The B1/B2 evidence

**B1: market data — verdict `satisfied`.** every item of the required evidence exists and is published, derived from BOTH sides and required before the row is written: the PB1 matrix carries 3988 instrument rows over 4 feeds with 7 coverage lists (an empty matrix refuses), and the PB2 eligibility ledger carries 1051 instruments over 2376 decisions (2497176 membership rows, 1051 coverage rows) with a gap classification whose absent days carry [G p.7] reason codes. E4 is carried against this row, but [G p.15] states that Gate B can pass the venue engine while marking exact LTW replication LIMITED

- required evidence: Historical symbols, eligibility ledger, gap classification
- decision if missing: Restrict the sample or market branch explicitly. (triggered: False)
- narrow exceptions: `E4`, `L-LTW-DEFINITION-SHEET`
- (artifact) `reports/pb2/universe.json` — the eligible counts, entrants/exits, rank turnover, excluded notional and the per-decision membership log identity (the B1 eligibility ledger) (sha256 ea417ba86fbab1d1...)
- (artifact) `reports/pb1/source_by_instrument.json` — the source-by-instrument coverage matrix: per-feed file/row/symbol counts, the coverage lists, the archive-versus-API reconciliation and the recorded ambiguities (sha256 a961e63bc76ef4b4...)
- (artifact) `reports/pb1/archive_manifest.json` — the BTC/ETH validation slice's own acquisition manifest (checksums verified per file, the detected schema per file) (sha256 8255bf5151ea2a48...)
- (check) `pb2_universe_fixtures` — 71465 checks; marker 'ALL AGREE' (manifest-verified, stdout sha256 52e4a49dad194886...)
- (decision) `docs/decision_log.md#D116` — the definitive trimmed PB2 audit pair (the committed universe.json/.md the record pins)
- (decision) `docs/decision_log.md#D98` — the settlement-mark boundary; the audit's own recorded ambiguities carry it
- (exception) `E4` — carried in this record's exceptions block (page one and appendix)

**B2: mechanics — verdict `partially_satisfied_with_exception`.** the funding/mark/fee ledger, the contract rounding and the independent replay all exist and reproduce (the pb3/pb4 replays, the pb3-pb5 oracles and a verified decomposition); the frozen report's own readings are published with their limits stated: its `aggregation` record (mode=bounded, see baseline_verdicts.aggregation) marks the cross-day aggregates whose operands exceeded the exact-aggregation digit limit as BOUNDED readings, never exact, and its `funding_coverage` block states the settlements the run could value (found/expected per baseline, the residual holes recorded, never guessed); the [G p.19] second comparison — a realistic delayed/finer-data replay against the coarse simulator — cannot run in 0B because no sub-hourly bars are acquired, which is the open exception E5. The decision-if-missing text is NOT operative: the required evidence exists

- required evidence: Funding/mark/fee ledger, contract rounding, independent replay
- decision if missing: Block crypto strategy promotion. (triggered: False)
- narrow exceptions: `E5`, `L-0C-CAMPAIGN-GATE`
- (check) `pb3_ledger_fixtures` — 9930 checks; marker 'RESULT: ALL AGREE' (manifest-verified, stdout sha256 da68706458fbb1bb...)
- (check) `pb4_report_fixtures` — 648 checks; marker 'RESULT: ALL AGREE' (manifest-verified, stdout sha256 68fd3ead0406729b...)
- (check) `pb5_baseline_fixtures` — 8766 checks; marker 'RESULT: ALL AGREE' (manifest-verified, stdout sha256 4e9ac00ca5d00229...)
- (check) `pb3_ledger_replay` — OVERALL; pins {'overall_sha256': '8707a61990479bc462f29fc393746977353c34411eba7d82f86b42cecf45ed98'} (manifest-verified, stdout sha256 a3d6bb7a45ee661d...)
- (check) `pb4_tolerance_replay` — verdict PASS; pins {'report_digest': 'ef92f4260ab442092f41c46119f3ddf80fd0a96148d6bc1d367c08f464d86d4f'} (manifest-verified, stdout sha256 69fbf0ba14bedee4...)
- (decision) `docs/decision_log.md#D102` — the PB4 tolerance and cap decision the replays apply
- (decision) `docs/decision_log.md#D108/D121` — the ledger acceptance readings, including the stable OVERALL digests the replays reprint
- (test_suite) `tests/unit/crypto` — 520 tests collected; run by make check
- (test_suite) `tests/property` — 30 tests collected; run by make check
- (exception) `E5` — carried in this record's exceptions block (page one and appendix)


### F. Baseline verdicts in detail ([G p.15, p.16])

- For each rule show daily net account returns, gross price P&L, funding, trading costs, exposure, turnover, drawdown, missing-data decisions and eligible count. Evaluate 1x/2x/3x execution-cost scenarios without selecting the most flattering window. Save these fixed baselines before agent search; all later comparisons use their exact frozen versions.

| baseline | module | canonical hash | cost scenarios | denominator (freeze) |
|---|---|---|---|---|
| `carry` | `src/aiquant/crypto/baselines/carry.py` | `40ed0b1871b10b5a08310405d1738be93a1077b86a993a39c54beaaf6103d9c1` | `x1`, `x2`, `x3` | the committed capital 1.15E (PD16 v2/D84); the deployed figure is reported beside it (D99 E-2) |
| `trend` | `src/aiquant/crypto/baselines/trend.py` | `edbf6e5ce380986d67d07f04f1b28ad7e2342b3c08d8226e258c2e8e36047728` | `x1`, `x2`, `x3` | 1.0 starting equity with the PD21 cash buffer disclosed |
| `venue_benchmark` | `src/aiquant/crypto/baselines/venue_benchmark.py` | `150468ba98e101f247bb4236a2b5713066a65f21e3d67bd84a8f4465a802d487` | `x1`, `x2`, `x3` | 1.0 (a return-space comparator; [G p.15]) |
| `xsmom` | `src/aiquant/crypto/baselines/xsmom.py` | `56141cef20db50aae0d9379d30ff594c71d0ebeba8e6f041e0560a7316cb619b` | `x1`, `x2`, `x3` | 1.0 starting equity ([G p.16]) |

Labels (read from `reports/pb5/baselines.json`):

- `benchmark`: equal-weight venue return benchmark with one-decision-lagged membership (PD18); the [G p.15] market-wide label does not apply to it
- `carry`: financing and limits to arbitrage, not a constant yield ([G p.16])
- `cost_scenario`: declared conservative cost scenario ([G p.18]; PD10)
- `currency`: stablecoin-denominated returns with a stated currency limitation ([G p.19])
- `liquidation`: liquidation realism limited ([G p.19]; PD8)
- `ltw_replication`: exact LTW replication LIMITED ([G p.15])
- `size_or_liquidity`: a liquidity sort, never the LTW size factor; true size replication reported unavailable ([G p.15])
- `verdict`: VENUE ADAPTATION (venue, sample and specification version stated; [G p.15])
- `volatility_target`: a convention, not a promised risk outcome ([G p.19])
- `xsmom`: a project adaptation, not an exact Liu-Tsyvinski-Wu claim ([G p.16])

The report's own reading limits:

- aggregation: mode=`bounded`, precision `30`, exact-aggregation digit limit `2000` — every aggregate carrying an aggregation record is a BOUNDED reading at that precision, never an exact value; every aggregate without one is exact, and the per-day records and their digests are untouched
- funding coverage (settlements found/expected): `carry` `112204/112577`, `trend` `608523/611426`, `venue_benchmark` `0/0`, `xsmom` `0/0` — a settlement with no published mark is skipped and recorded, never valued at a guessed number ([G p.7], the class-13 decision); the per-day holes live in the gitignored provenance sidecar

Forbidden label absent: `True`; comparators: `btc_buy_and_hold`, `cash`

### G. The [G p.15]/[S13] literature anchor and definition sheet

- Citation ([G p.39] [S13]): Liu, Y., Tsyvinski, A., and Wu, X. (2022). Common Risk Factors in Cryptocurrency. Journal of Finance, 77(2), 1133-1177. NBER working-paper landing page provides the public research anchor and published-version citation. Supports market, size and momentum as literature benchmarks; the venue-specific rules in this guide are explicitly adaptations.
- pin the paper version and any available author data/code. Transcribe its sample, price filters, market-cap inputs, return interval, sort timing, breakpoints, weights and missing-value rules into a definition sheet. Attempt numerical reconstruction only if those inputs and dates are available. Compare against the authors' portfolios on a common sample. If not, state which inputs prevent replication and retain the paper as an economic reference.
- Numerical reconstruction attempted: `False`; [G p.15]: 'If not, state which inputs prevent replication and retain the paper as an economic reference.'

| definition-sheet field | status | note |
|---|---|---|
| `sample` | `unavailable_in_0b` | not_stated_in_the_available_sources: [G p.15] names the field for transcription and [S13] ([G p.39]) carries the citation only; the paper itself and any author data or code are not available in 0B (E4), and a figure from elsewhere would be an invented number |
| `price_filters` | `unavailable_in_0b` | not_stated_in_the_available_sources: [G p.15] names the field for transcription and [S13] ([G p.39]) carries the citation only; the paper itself and any author data or code are not available in 0B (E4), and a figure from elsewhere would be an invented number |
| `market_cap_inputs` | `unavailable_in_0b` | not_stated_in_the_available_sources: [G p.15] names the field for transcription and [S13] ([G p.39]) carries the citation only; the paper itself and any author data or code are not available in 0B (E4), and a figure from elsewhere would be an invented number |
| `return_interval` | `unavailable_in_0b` | not_stated_in_the_available_sources: [G p.15] names the field for transcription and [S13] ([G p.39]) carries the citation only; the paper itself and any author data or code are not available in 0B (E4), and a figure from elsewhere would be an invented number |
| `sort_timing` | `unavailable_in_0b` | not_stated_in_the_available_sources: [G p.15] names the field for transcription and [S13] ([G p.39]) carries the citation only; the paper itself and any author data or code are not available in 0B (E4), and a figure from elsewhere would be an invented number |
| `breakpoints` | `unavailable_in_0b` | not_stated_in_the_available_sources: [G p.15] names the field for transcription and [S13] ([G p.39]) carries the citation only; the paper itself and any author data or code are not available in 0B (E4), and a figure from elsewhere would be an invented number |
| `weights` | `unavailable_in_0b` | not_stated_in_the_available_sources: [G p.15] names the field for transcription and [S13] ([G p.39]) carries the citation only; the paper itself and any author data or code are not available in 0B (E4), and a figure from elsewhere would be an invented number |
| `missing_value_rules` | `unavailable_in_0b` | not_stated_in_the_available_sources: [G p.15] names the field for transcription and [S13] ([G p.39]) carries the citation only; the paper itself and any author data or code are not available in 0B (E4), and a figure from elsewhere would be an invented number |

What prevents replication:

- no trustworthy point-in-time market-capitalisation panel (historical circulating supply with credible availability metadata) is available in 0B
- no author data or author code are available in 0B
- no author portfolio series is available to compare against on a common sample
- the definition sheet's fields are not stated in the sources available in 0B, so the inputs and dates [G p.15] requires before an attempt are not satisfiable

Prohibited labels: total crypto market return (without the weighting inputs and coverage that would justify it, [G p.15]); LTW size factor (for a low-volume-minus-high-volume portfolio, [G p.15]).

### H. Prohibited claims (the 0B must-nots)

- **Q1** — Claim an exact Liu-Tsyvinski-Wu replication, or that a crypto size factor was reconstructed. Authority: [G p.15] ('It cannot claim the original requirement was completed exactly when market-cap or author-sample data are missing'); exception E4
- **Q2** — Call the equal-weight venue benchmark the total crypto market return. Authority: [G p.15] ('It must not be called the total crypto market return unless its weighting inputs and coverage justify that label'); PD18
- **Q3** — Call a low-volume-minus-high-volume portfolio the LTW size factor. Authority: [G p.15] ('do not call a low-volume-minus-high-volume portfolio the LTW size factor. Name it a liquidity sort'); exception E4
- **Q4** — Claim fine-grained fill or delay realism validated on sub-hourly data. Authority: [G p.19] (the realistic delayed/finer-data replay); exception E5
- **Q5** — Treat the volatility target as a promised risk outcome. Authority: [G p.19] ('Treat that volatility target as a risk convention, not a promised risk outcome'); PD11
- **Q6** — Claim realistic liquidation modelling. Authority: [G p.19] ('retain conservative buffers and label liquidation realism limited'); PD8
- **Q7** — Confuse dollar neutrality with beta neutrality. Authority: [G p.19] ('do not confuse dollar neutrality with beta neutrality')
- **Q8** — Present a stablecoin-denominated return as a USD return during a depeg. Authority: [G p.19] ('A stablecoin-denominated return is not automatically a USD return during a depeg'); PD12
- **Q9** — Select a headline among the 1x/2x/3x cost scenarios, or present one as the return. Authority: [G p.16] ('without selecting the most flattering window'); reports/pb5/baselines.json
- **Q10** — Present the declared cost scenario as a venue fee quote, or as a historical fee schedule. Authority: [G p.18] ('bar data cannot establish queue position or passive fills'); PD10
- **Q11** — Present a spot long/cash study while leaving the perpetual branch validated, or fire the spot fallback outside its frozen trigger. Authority: [G p.13] (the spot branch fires only on inadequate perpetual data); PD29
- **Q12** — Claim crypto strategy promotion, or proceed to Phase 1, from this record: it is unsigned, and promotion needs Gate B signed plus Gate C and one holdout decision. Authority: [G p.2] (the phase products and the PASS TO PAPER / REJECT / INCONCLUSIVE decision); [G p.34] ('Block crypto strategy promotion.'); docs/plan_phase0c.md section 9.1
- **Q13** — Substitute zero for a missing value, or forward-fill a stale valuation into an executable price or nonzero capacity. Authority: [G p.7] ('Do not encode missing values as zero'); [G p.14]; plan ground rule 4
- **Q14** — Let unverified equity data or learned equity parameters determine crypto search settings. Authority: [G p.12]; PD1-PD29 (the crypto settings come from the crypto spec only)

### I. Next permitted work ([G p.2])

- **frozen_baseline_reuse** (PERMITTED) — the frozen baselines and the venue benchmark may be used as the target-market baseline in later comparisons, always labelled VENUE ADAPTATION with venue, sample and specification version; all later comparisons use these exact frozen versions
  - authority: [G p.15, p.16] ('all later comparisons use their exact frozen versions')
  - condition: the report is cited at the freeze's recorded code commit and spec digest
  - condition: the label stays VENUE ADAPTATION; the benchmark is never the total crypto market return
- **phase_0c_build** (PERMITTED) — Phase 0C's build activity may continue, but no certification campaign may run until Gate B is SIGNED and the record's B2 row is untriggered
  - authority: docs/plan_phase0c.md section 9.1; this record's exception L-0C-CAMPAIGN-GATE
  - condition: the controller records the Gate B decision and the user signs the four rows
  - condition: specs/search_spec.yaml reaches its frozen version (C0b)
- **crypto_strategy_promotion** (NOT PERMITTED) — [G p.34]: 'Block crypto strategy promotion.' While the B2 row is partially satisfied (E5) and this record is unsigned, no crypto strategy promotion may be claimed
  - authority: [G p.34]; docs/exceptions.md E5; this record's decision block
- **phase_1_promotion** (NOT PERMITTED) — Gate B does not authorise Phase 1: a frozen candidate needs Gate B and Gate C (their own signed records) and one holdout decision
  - authority: [G p.2] (the phase products); docs/plan_phase0b.md; docs/plan_phase0c.md
- **ltw_numerical_replication** (NOT PERMITTED) — no numerical Liu-Tsyvinski-Wu reconstruction may be attempted or claimed while the market-cap panel and author data are missing
  - authority: [G p.15]; exception E4
- **fine_grained_execution_replay** (NOT PERMITTED) — no fine-grained fill or delay realism may be claimed: the [G p.19] finer-data replay cannot run in 0B
  - authority: [G p.19]; exception E5
- **paper_or_live_trading** (NOT PERMITTED) — Phase 0B authorises no paper or live trading: live deployment requires a separate current eligibility review
  - authority: [G p.13, p.31]; docs/plan_phase0b.md section 11

### J. Evidence map (docs/traceability.md rows whose work package includes PB6)

| id | provision | page | work package | status | where satisfied |
|---|---|---|---|---|---|
| `T95` | A known delisting stops entries only after the notice would have been public, with exits simulated on contemporaneously available execution; an unexplained terminal gap keeps the exposure in the risk report with a conservative alternative loss path, and a material unresolved exposure makes the candidate inconclusive | 14 | PB2, PB4, PB6 | satisfied | this record's gate_ledger.b1 row (the eligibility ledger and its gap classification) and its sources: reports/pb2/universe.json and docs/exceptions.md E5's neighbouring entries; the delisting/terminal-gap statement is carried by the PB2 report's limitations |
| `T97` | LTW literature anchor: pin the paper version and any available author data/code; transcribe the definition sheet; attempt numerical reconstruction only if those inputs and dates are available, otherwise state exactly what prevents replication and keep the paper as an economic reference | 15 | PB6 | satisfied | this record's literature_anchor.definition_sheet and its exception E4 |
| `T98` | VENUE ADAPTATION deliverable: deterministic benchmarks on the actual perpetual universe and funding ledger, labelled with venue, sample and specification version | 15 | PB5, PB6 | satisfied | this record's baseline_verdicts block (venue, sample, specification version per baseline) and reports/pb5/baselines.json labels |
| `T99` | Coin market capitalisation needs historical circulating supply with credible availability metadata; without a trustworthy PIT market-cap panel a low-volume-minus-high-volume portfolio is a liquidity sort, never the LTW size factor, and true size replication is reported unavailable (E4) | 15 | PB5, PB6 | satisfied | this record's literature_anchor.liquidity_sort_rule, its prohibited claim Q3 and E4; reports/pb5/baselines.json labels.size_or_liquidity |
| `T102` | Gate B can pass the venue engine while marking exact LTW replication LIMITED; the exception stays prominent on the report's first page and in the appendix | 15 | PB6 | satisfied | this record's literature_anchor.venue_adaptation (`exact LTW replication LIMITED`), E4 on page one and in the appendix |
| `T127` | Only then compare a realistic delayed/finer-data replay with the coarse simulator and decompose the difference into timing, fills, rounding, costs and margin events; a broad Sharpe agreement rule is not enough; unexplained P&L residuals block promotion | 19 | PB3, PB6 | satisfied | this record's engine_agreement block: the applied tolerance, the largest observed per-event residual, the materiality cap check and the per-component decomposition verdicts |
| `T133` | Gate ledger rows B1 (historical symbols, eligibility ledger, gap classification; if missing, restrict the sample or market branch explicitly) and B2 (funding/mark/fee ledger, contract rounding, independent replay; if missing, block crypto strategy promotion) | 34 | PB6 | satisfied | this record's gate_ledger block (the B1/B2 rows with their [G p.34] texts) |
| `T134` | Exceptions must be narrow: missing evidence, claim prevented, work still permitted, fallback and closure condition; the exception appears on the report's first-page summary and in the appendix; one affecting a finalist's net return or tradability cannot be hidden in a footnote | 34 | PB0, PB6 | satisfied | this record's exceptions block, rendered on page one and in the appendix |
| `T135` | Who signs what (data reviewer: snapshots and mappings; implementation reviewer: deterministic fixtures; statistical reviewer: split, null and inference code; final reviewer: holdout access and disposition); a solo developer performs the reviews at different times with fresh checklists and seeks independent review before strong performance claims; agent output is not a sign-off | 34 | PB0, PB6 | satisfied | this record's sign_offs block (four roles, unsigned) |
| `T136` | The research claim to publish: precise scope (for example a venue-specific perpetual benchmark), gross spreads distinguished from funded returns, negative findings and data restrictions published | 34 | PB6 | satisfied | this record's limitations.research_claim and prohibited_claims; reports/pb5/baselines.json (a venue-specific perpetual benchmark) |
| `T139` | Enduring rule: every reported return must connect to a known data version, a permitted decision, an actual simulated holding and a recorded selection history | 36 | PB6 | satisfied | this record's enduring_rule and determinism blocks |

### K. Limitations

- `bounded_aggregation`: the frozen baseline report's cross-day aggregates are BOUNDED readings where its own `aggregation` record says so (mode=bounded): they are never presented as exact values, while every aggregate without such a record is exact and the per-day records and digests are untouched (D137). This record publishes no aggregate of its own from them; it publishes identities, denominators and the report's own statements
- `exception_form`: For each exception write the missing evidence, the claim it prevents, the work still permitted, the chosen fallback and the condition for closure. Put that exception on the report's first-page summary as well as in the technical appendix. An exception that affects a finalist's net return or tradability cannot be hidden in a footnote.
- `exception_rule`: A limitation can permit unrelated progress. Missing historical equity market capitalization need not prevent testing crypto funding arithmetic. It does prevent claiming that the size/value-weighted equity construction is verified. Missing mark prices might allow a descriptive unlevered return comparison; they do not establish realistic liquidation modeling.
- `finer_data_unavailable`: [G p.19]'s realistic delayed/finer-data replay cannot run on 0B data (E5); the bar-level PD20 delay stress and the identical-bars agreement stand in its place
- `funding_coverage_stated`: the frozen report's `funding_coverage` block is published: a settlement whose mark the venue's tape does not carry is skipped and recorded (found/expected per baseline), never valued at a guessed number ([G p.7]; the class-13 decision, D135)
- `independent_review_claimed`: False
- `insufficiency_rule`: Insufficient independent evidence must not be converted into a positive result by relaxing a threshold.
- `labels_are_load_bearing`: every baseline verdict is labelled VENUE ADAPTATION with venue, sample and specification version; the report's forbidden-label flag is True
- `ltw_limited`: exact LTW replication LIMITED ([G p.15]): the LTW paper is kept as an economic reference, a low-volume-minus-high-volume portfolio would be a liquidity sort and never the LTW size factor, and true size replication is reported unavailable (E4)
- `missing_is_never_zero`: [G p.7]: 'Do not encode missing values as zero.' The eligibility ledger's absent days carry reason codes and the baseline report publishes its missing-data decisions per instrument
- `not_pinned_documents`: docs/exceptions.md, docs/decision_log.md, docs/verification_log.md, docs/plan_phase0b.md, docs/status.md and docs/traceability.md are recorded with their digests but are not pinned inputs: they grow by design, and pinning them would break make gate-b on every future decision row
- `record_requirement`: Each phase ends with a signed gate record containing the source snapshot, code version, checks performed, exceptions, decision, and next permitted work.
- `research_claim`: Use precise scope: an approximate SimFin factor reconstruction, a venue-specific perpetual benchmark, or a frozen candidate evaluated under the stated assumptions. Distinguish gross spreads from funded returns and historical evidence from prospective outcomes. Publish the negative findings and data restrictions. A clean account of why the search found nothing is more informative than a selectively chosen equity curve.
- `signoff_rule`: The data reviewer signs snapshots and mappings; the implementation reviewer signs deterministic fixtures; the statistical reviewer signs split, null and inference code; the final reviewer signs holdout access and disposition.
- `solo_developer_note`: A solo developer can perform these reviews at different times using fresh checklists, but should seek an independent review before presenting strong performance claims.
- `spec_frozen_before_results`: specs/crypto_spec.yaml was frozen before any baseline number was viewed, and the freeze records frozen_before_search: True at code commit 76fcb87, under spec version FROZEN_v2; the live spec may carry a later ADDITIVE version (the records-section addendum that closed E7), which does not rebase the frozen pair and re-runs nothing ([G p.9, 16])
- `unsigned_by_construction`: the gate decision is the controller's D-row ([G p.34], D4/D134); the four sign-off rows stay reserved for the user's explicit signature, so this record is an artefact awaiting signature, never a sign-off

### L. Determinism and the enduring rule

- `regeneration_sha256`: `0e1ff7d34e69a59354372415ac9d64ec395e6037eccb3b89e52f07e22d35405a`
- `bit_identical`: True; `content_assertions_passed`: True
- regeneration_sha256 covers the canonical text of this record WITHOUT the determinism block (non-circular); bit_identical compares two independent in-process builds; content_assertions_passed is declared here and verified by tests/unit/gates/test_gate_b.py, which re-reads the committed record, re-hashes every pinned input and asserts the plan's PB6 acceptance list (the B1/B2 texts, the parity tolerance and residual, the per-component decomposition, the page-one exceptions, the unsigned signature rule). A bit-identical regeneration alone is NOT the acceptance (docs/plan_phase0c.md section 6 C6; the D122 lesson).

**The enduring rule ([G p.36], verbatim):** The enduring project rule is simple: every reported return must connect to a known data version, a permitted decision, an actual simulated holding and a recorded selection history.

