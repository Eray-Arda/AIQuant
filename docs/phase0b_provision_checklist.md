# Phase 0B provision checklist (orchestrator's reading of [G], for plan review and Gate B evidence)

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`. This is the
orchestrator's structured reading of every Phase 0B provision; reviewers verify it against the
PDF, and the final Gate B record states, per item, where the plan/code/tests satisfy it. Item
numbers are for review reference only (they are not [G] numbering). Where [G] says "proposed" or
"starter", the plan must carry the value as a frozen default with a written reason, never as an
optimality claim.

## A. Crypto acquisition ([G p.13])

A1 Binance USD-M linear perpetual archives are the research adapter; venue choice separate from
   live-trading eligibility (live deployment needs a separate current eligibility review).
A2 Completed months from monthly hourly klines; daily files for the incomplete month; overlaps
   reconciled.
A3 Funding history, mark-price data and contract specifications for the same instruments.
A4 Spot bars only where they support the two-leg carry experiment.
A5 Checksums verified; replacement/corrected file versions handled; the spot archive's switch to
   microsecond timestamps (from Jan 2025) must be handled by detection, never one assumed unit.
A6 Acquisition sequence: validate BTC and ETH over a short interval containing at least one funding
   settlement and a day boundary; check rows against the documented schema; convert timestamps;
   derive daily bars from hourly.
A7 Enumerate archive symbols INCLUDING inactive ones; coverage summaries BEFORE downloading a
   larger universe.
A8 REST only for gaps/recent with explicit pagination, retry/backoff, rate limits; record query
   bounds and last returned timestamp; dedupe at the event key.
A9 Open-interest statistics (last-month-only endpoint) are NOT a required feature absent a
   separate archive-audit establishing coverage.
A10 Funding records and funding-information have distinct endpoints; a finalized funding rate is a
   settlement outcome, not a forecast; historical forecasts stored separately; if unavailable, use
   only past realized settlements.
A11 Kraken downloadable spot OHLCVT is the documented fallback for spot trend checks only; it is
   not a perpetual substitute; if perpetual history is inadequate, complete a clearly labelled
   spot long/cash study and leave the perpetual branch unvalidated.
A12 Deliverable: source-by-instrument matrix — first/last bar, funding coverage, mark coverage,
   metadata evidence, observed gaps, archive/API conflicts, outstanding ambiguities. Coverage is a
   MEASURED output; no assumption that every advertised file exists for every contract-year.

## B. Historical crypto universe ([G p.14])

B1 Instrument identity: venue, contract type, base, quote, settlement currency, multiplier.
   Token renames, symbol reuse, migrations: effective-dated mappings with conversion evidence;
   never concatenate similarly named histories without proving continuity and adjusting quantities.
B2 Symbols enumerated from historical archive contents and listing/delisting notices where
   available; today's exchange-info cannot prove the past universe; first archived bar is evidence
   of observed history, not the exact listing time; last-bar time is not necessarily an announced
   delisting; metadata confidence flags preserve these distinctions.
B3 Frozen starter eligibility at each 00:00 UTC daily decision, using data ending before the
   decision: linear stablecoin-margined perpetual; ≥90 days observed history; 30-day trailing
   median daily quote volume ≥ $10M; complete required feature windows; valid instrument metadata;
   select at most the top 50 by lagged liquidity. (Proposed operational defaults.)
B4 Exclude stablecoin-underlying and leveraged-token products from the initial risk universe; do
   not exclude an instrument retrospectively because it later failed.
B5 If fewer than 20 contracts qualify: suspend the cross-sectional benchmark for that decision
   (single-instrument trend tests may continue); existing holdings vs new positions decided
   separately.
B6 Gaps/outages/disappearing contracts: classify from source evidence; a stale valuation may be
   carried with a flag; NO forward-filled executable prices or nonzero capacity; freeze new orders
   during unresolved outages, retain and stress existing exposure.
B7 Known delisting: entries stop only after the notice would have been public; exits simulated
   with contemporaneously available execution. Unexplained terminal gap: exposure stays in the
   risk report; investigate settlement/recovery; show a conservative alternative loss path;
   material unresolved exposures make the affected candidate inconclusive.
B8 Universe audit output: eligible counts, entrants/exits, rank turnover, excluded notional over
   time; a current-survivor universe compared against the reconstructed one as a bias diagnostic
   (never as an alternative to select by Sharpe); per-membership decision log with its source
   cutoff answering "why was this exact instrument tradable on this exact date?".

## C. Crypto benchmark replication ([G p.15])

C1 Literature anchor: Liu, Tsyvinski and Wu (JF 2022) — an asset-level study; preserve that
   distinction from a modern single-venue perpetual universe.
C2 Two separate deliverables: LITERATURE REPLICATION NOTE (pin paper version + available data/
   code; transcribe sample, price filters, market-cap inputs, return interval, sorting timing,
   breakpoints, weights, missing-value rules into a definition sheet; attempt numerical
   reconstruction ONLY if those inputs and dates are available; otherwise state exactly which
   inputs prevent replication and keep the paper as an economic reference) and VENUE ADAPTATION
   (deterministic benchmarks on the actual perpetual universe + funding ledger, labelled with
   venue, sample and specification version; no numerical correlation with the published factor is
   required when samples and instruments differ).
C3 Size requires size data: coin market cap needs historical circulating supply and price with
   credible availability metadata; exchange quote volume, open interest and circulating supply are
   different quantities; without a trustworthy PIT market-cap panel, do NOT call a
   low-volume-minus-high-volume portfolio the LTW size factor — name it a liquidity sort and
   report true size replication as unavailable.
C4 Venue return benchmark: equal-weighted across eligible instruments with lagged membership (or
   another declared implementable rule); must not be called the total crypto market return unless
   weighting inputs and coverage justify the label; BTC buy-and-hold and cash as additional simple
   comparators.
C5 Implementation checks independent of expected alpha: a one-contract long reproduces that
   contract's price P&L before fees and funding; a short reverses P&L and funding direction,
   subject to fees; equal-weight portfolio contributions sum to the reported account change;
   turnover includes entrants and exits; both a quiet interval and a disrupted interval exercised.
C6 Gate B may pass the venue engine while marking exact LTW replication LIMITED; the exception
   stays prominent in the final gate packet.

## D. The three fixed baselines ([G p.16])

D1 Trend (time-series): at the daily decision, trailing 90 completed daily close-to-close returns
   through the preceding UTC day; long when cumulative positive, short when negative, flat at
   exactly zero; size inversely to trailing 30-day daily-return volatility, normalized under the
   [G p.19] portfolio caps; execute on the following hourly bar under the latency/cost convention;
   no lookback selection. Spot-only fallback: long/cash instead of short with identical signal
   timing and a reported changed payoff. A negative trend result in a range-bound sample is not
   evidence of an engine bug.
D2 Cross-sectional momentum: cumulative return over the last 30 completed UTC days; rank the
   eligible perpetual universe; +0.5 top quintile, −0.5 bottom quintile, equal weights within
   legs, deterministic tie-breaking; at least 4 instruments per leg; rebalance once daily; deduct
   realized fees AND funding; retain a no-cost output for arithmetic comparison. A project
   adaptation, not a claim of exact LTW replication.
D3 Funding carry: start with an always-short fixed-quantity perpetual fixture to test funding
   signs; then a matched long-spot/short-perpetual position in BTC and ETH where both histories
   and contract specs exist — matched base-asset quantities, spot purchase funded, separate
   derivative collateral reserved, both execution legs charged; positive funding normally credits
   the short; settlement timing and venue rules determine the amount. The discretionary-free
   carry benchmark opens the two-leg position ONLY when the trailing 7-day realized funding sum is
   positive, using only settlements already observed; notional and buffer rules stay fixed;
   closing, failed hedges and basis changes flow through the ledger; the trailing condition does
   not forecast a guaranteed future payment.
D4 Baseline report, per rule: daily net account returns, gross P&L, funding, trading costs,
   exposure, turnover, drawdown, missing-data decisions, eligible count; evaluate 1x/2x/3x
   execution-cost scenarios WITHOUT selecting the most flattering window; freeze every baseline
   before any agent search; later comparisons use the exact frozen versions.

## E. Event ordering and the perpetual ledger ([G p.17])

E1 Bars as [open_time, close_time); define when finalised bars become available; only completed,
   available observations enter the feature graph at a decision; the next hourly open is a coarse
   research execution proxy, not a guaranteed fill for zero-latency computation; add a fixed delay
   and adverse-price allowance; replay finalists on finer data where available.
E2 Within a timestamp, specify exchange ordering among funding, mark updates, liquidation checks
   and trades; where the public data cannot reveal it, compute BOTH plausible orderings and report
   sensitivity; no costless opportunity of opening just before funding while using a rate learned
   afterwards.
E3 Linear contract accounting: q = signed base quantity after the multiplier; price P&L
   q·(P_new − P_old); funding cash flow = −q·M·f with the venue's sign convention (positive f
   means longs pay); use the position actually held at settlement, not the next target; inverse
   contracts out of starter scope.
E4 Keep cash/collateral, positions, average entry/cost basis, realized P&L, unrealized P&L, fees,
   funding and equity SEPARATE; mark-to-market account change equals the sum of all cash flows
   plus the change in unrealized P&L; reconciliation holds at every event within rounding
   tolerance.
E5 Rebalance sizing: desired quantities from current equity, target weights, reference prices and
   multipliers; round to the effective lot size; test minimum notional; cap the order against
   liquidity; fees on FILLED notional; a rejected or partial order changes realized holdings and
   is NOT replaced with intended weights in the next return calculation.
E6 Event order: observe available data → settle due events on existing positions per venue rules →
   mark equity → compute targets at scheduled decisions → apply risk limits → create orders →
   simulate fills after the defined delay → book fees → mark again; persist the event sequence so
   it can be replayed exactly.
E7 Deliver a worked ledger spanning at least two rebalances, a positive and a negative funding
   event, an unfilled trade and an outage; test long and short books separately before combining.

## F. Cost model and capacity ([G p.18])

F1 Charge fee + half-spread + slippage/impact as fractions of fill notional; funding is a separate
   realized cash flow; portfolio turnover = sum(abs(target_weight − pretrade_weight)) (a move
   from +10% to −10% trades 20% of equity).
F2 Taker execution; historical fee schedules where available and the account tier that could
   actually apply; if unavailable, a conservative fixed scenario; never today's discounted maker
   fee across history; bar data cannot establish queue position or passive fills (a high/low
   touching a limit is not evidence of a fill).
F3 Worked arithmetic reproduced: $10,000 account trading $4,000 notional/day; 5 bp fee + 2 bp
   half-spread + 3 bp slippage = 10 bp → $4 = 4 bp of equity; gross 6 bp → 2 bp net before
   funding; $2,000 long at a 0.01% settlement → $0.20 funding debit (short receives it); multiple
   settlements in a day use their actual rates and notionals; no imposed eight-hour schedule.
F4 Capacity: participation in lagged traded volume as an explicit constraint; starter cap each
   order ≤ 0.1% of trailing median hourly quote volume; secondary sensitivity impact fraction
   = Y · daily volatility · sqrt(order_notional / daily_volume), Y ∈ {0.5, 1, 2} as scenario
   coefficients (not estimates).
F5 OHLC bars cannot identify true spread or stressed depth; calibrate against observed quotes or
   paper fills where possible; stress execution at 1x/2x/3x, delay by one extra bar, cut
   available volume, outage during a rebalance; adverse funding is a SEPARATE scenario (never
   multiply signed funding mechanically by two).

## G. Risk constraints and engine agreement ([G p.19])

G1 Total absolute exposure ≤ 1.0× equity to begin; the cross-sectional long-short targets 0.5 per
   side and near-zero net (do not confuse neutrality with beta neutrality); cap any instrument at
   10% of equity; cap each individual order at the participation limit; unallocated weight stays
   cash.
G2 Trend may target 10% annualized portfolio volatility from a LAGGED covariance estimate; apply
   exposure and concentration caps after scaling; report realized exposure; a volatility target is
   a risk convention, not a promised outcome.
G3 Keep collateral and settlement currency explicit; a stablecoin-denominated return is not
   automatically a USD return during a depeg (report both where reliable conversion data exist, or
   state the currency limitation); no Treasury yield on collateral by default; spot holdings,
   derivative collateral and borrowed capital keep separate balance-sheet treatment.
G4 Margin and liquidation: effective margin rules and mark prices for event simulation; gross
   ≤1 reduces but does not eliminate liquidation risk with isolated or fragmented collateral; if
   historical margin tiers cannot be reconstructed, keep conservative buffers and label
   liquidation realism limited; the two-leg carry short-leg collateral is simulated under a large
   adverse price move WITHOUT assuming instantaneous transfers from the spot account.
G5 Stress fixtures: a 30% overnight move, a mark/trade-price dislocation, a negative funding
   spike, an untradeable held asset and a collateral depeg — project stress scenarios, not
   frequency claims; loss and failed execution must flow into equity, never disappear from the
   record.
G6 GATE B agreement: run the fixed baselines on identical bars and fills in a slow event reference
   AND the fast engine; under identical assumptions, position changes, funding and fees reconcile
   EXACTLY apart from declared rounding; small fixture: $0.01 cash tolerance; larger ledgers:
   tolerance defined from rounding units and event count. Only then compare a realistic
   delayed/finer-data replay with the coarse simulator and DECOMPOSE the difference into timing,
   fills, rounding, costs and margin events. Broad Sharpe agreement is not enough — offsetting
   accounting errors can produce similar Sharpe ratios; unexplained P&L residuals block promotion.

## H. Gate ledger, manifest, milestones ([G pp.33–35])

H1 B1 (market data): historical symbols, eligibility ledger, gap classification — if missing,
   restrict the sample or market branch explicitly.
H2 B2 (mechanics): funding/mark/fee ledger, contract rounding, independent replay — if missing,
   block crypto strategy promotion.
H3 Day 7–8 completion evidence: price/funding/fee reconciliation and parity between the slow
   reference and the initial fast calculation; confirm a finalized future funding event cannot be
   used as a predictive feature.
H4 Day 9–10: expand the instrument coverage audit; implement the historical eligibility table;
   estimate runtime for matched-budget certification campaigns before committing to a search
   budget (prepares 0C).
H5 Starter manifest crypto block ([G p.35]): venue_adapter binance_usdm_linear; source_bars 1h;
   decision daily_00_UTC; max_contracts 50; min_observed_days 90; liquidity_window_days 30;
   median_daily_quote_volume_min 10000000; gross_exposure_max 1.0; instrument_weight_max 0.10;
   hourly_volume_participation_max 0.001; fees versioned_schedule_or_declared_scenario; funding
   actual_settlement_events. Dataset dates and the eligible sample resolved from the acquisition
   audit before preregistration ([G p.35]).
H6 Exceptions narrow, on page one and in the appendix; an exception affecting a finalist's net
   return or tradability cannot be hidden in a footnote ([G p.34]).
H7 Every reported number connects to a known data version, a permitted decision, an actual
   simulated holding and a recorded selection history ([G p.36]).

## I. Cross-phase invariants that 0B inherits

I1 [G p.7] missing is never zero; reason codes; immutable snapshots; every run resolves logical
   tables to exact snapshot ids; a stale cache fails visibly.
I2 [G p.12] a published long-short factor is never RF-subtracted twice; percent→decimal exactly
   once.
I3 Determinism: successive runs produce identical hashes; nondeterminism is a defect.
I4 [G p.4] restricted raw data never enters git; lawful manifests and permitted outputs only.
