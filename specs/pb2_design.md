# PB2 design: crypto instrument master and the frozen starter eligibility ledger (Gate B1)

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective:
N/A (no UI). Backend and Security perspectives apply; the applicable security-checklist rows are
"Input" (every input validated, nothing guessed or defaulted), "Output" (no secret or credential is
ever read, printed or written; D15 screens stay in force) and "Logging" (every rejection is
recorded with its reason code rather than dropped).

Sources: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, read at
pp.13-14 (acquisition + universe), p.7 (`instrument`/`crypto_bar`/`funding_event`/`universe_member`
contracts, reason vocabulary, "missing is not zero", "available_at no earlier than the documented
information event"), p.8 (per-event convention), p.27 (prefix invariance, later-listed instruments
must not change earlier ranks), p.33 (Days 9-10, runtime estimate), p.34 (B1 row), p.35 (starter
manifest field list); the frozen plan `docs/plan_phase0b.md` (PB2 section; PD1-PD29; ambient facts
table; ambiguities 2, 4, 9, 10); the frozen decisions D82-D88, D95, D98, D99 (and D46, D14, D15,
D24, D25, D27 carried over); the DRAFT spec `specs/crypto_spec.yaml`; and the accepted hand fixtures
`tests/fixtures/hand/pb2/` (SCHEMA.md + files 00-06, oracle 71,465 checks) as the frozen expected
values. `specs/pb1_design.md` and `src/aiquant/adapters/binance_archive.py` are consumed read-only.

**No research threshold is introduced by this work package.** Every numeric parameter is a
`specs/crypto_spec.yaml` value (a [G p.35] number, a PD-frozen default or a D-entry); the two PD7
lists are finalised here from measured archive evidence (section 6) and written back into the DRAFT
spec's `unresolved` slots. Nothing here alters a [G] number.

## 1. Scope

In scope (plan PB2, [G p.14, 34]; Days 9-10 [G p.33]):

1. `src/aiquant/crypto/instruments.py`: instrument identity rows (venue, venue symbol, contract
   type, base, quote, settlement currency, multiplier, tick/lot/min-notional, status, onboard time,
   evidence pointer), effective-dated mappings, PD25 archive-family classification, the PD7
   stablecoin/leveraged-token classification and the metadata-validity rule with its confidence
   flags (first archived bar is observed history, not the listing time; last bar is not an
   announced delisting; current specs applied to history, PD8).
2. `src/aiquant/crypto/eligibility.py`: the frozen starter rule at each 00:00 UTC decision over
   data strictly before it (PD6/D86), the frozen attribution order, the PD5 ranking and the
   top-50 cut, the PD22 warm-up skips, the PD17 entry stops, PD14 v2 excluded notional with the
   reason-coded not-computable series, PD15 rank turnover, the min-20 suspension with the existing
   book marked separately, and the PD9 `universe_member` row content (eligibility, lagged rank,
   exclusions, supporting information cutoff).
3. `src/aiquant/crypto/universe_audit.py` + the `crypto-audit` CLI: `reports/pb2/universe.{json,md}`
   (committed aggregates) and the gitignored detail (the per-decision membership log: one row per
   screened instrument with eligibility, lagged rank, observed days, the median and every failing
   reason), deterministic and byte-identical across two runs.
4. Offline tests: `tests/integration/test_pb2_fixtures.py` (every value of the hand fixtures driven
   through the production API) and `tests/unit/crypto/test_pb2_*.py` (every rejection path,
   invariance, two-run hash).

Out of scope: acquisition (PB1); the funding/mark/fee ledger (PB3); costs, capacity and risk (PB4);
the baselines (PB5); the Gate B record (PB6); any live or trading decision.

## 2. Data contracts

### 2.1 Identity ([G p.7] `instrument` row, [G p.14])

```text
InstrumentRecord
  instrument_id        str    "binance_usdm:<SYMBOL>" (PD5 instrument id scheme, code-point stable)
  symbol               str    the venue's symbol, verbatim (the archive directory name)
  venue                str    "binance_usdm"
  base_asset           str | None
  quote_asset          str | None
  settlement_currency  str | None
  contract_type        str | None   "PERPETUAL" for the in-scope family
  margin               str | None   "linear" (inverse contracts are out of scope, [G p.17])
  multiplier           int          the 1000X denomination rule (section 2.4); 1 when no prefix
  tick_size            Fraction|None   from the exchangeInfo snapshot (PD8: current specs applied
  lot_step             Fraction|None   to all history, flagged current_spec_applied_to_history)
  min_notional         Fraction|None
  status               str | None   TRADING / CLOSED / UNKNOWN ...
  onboard_date_utc     datetime|None
  effective_interval   (from, to)  effective-dated mapping; `from` = onboard date, `to` = None;
                                   mappings never overlap [G p.14]
  archive_family       str          perpetual | dated_delivery | settled_artifact (PD25)
  archive_family_reason str | None  the exclusion code of a non-perpetual family, else None
  evidence_pointer     str          archive listing + exchangeInfo snapshot row, flagged current_only
  metadata_confidence  MetadataConfidence(source, first_archived_bar_is_observed_history_not_listing_time,
                                          last_archived_bar_is_not_an_announced_delisting,
                                          current_spec_applied_to_history,
                                          derived_spec_defaults, derived_spec_note)
                       source: current_exchange_info | archive_derived (two-tier model, section 2.8)
```

The first archived bar defines observed history; it is never used as the listing time, and the last
archived bar is never treated as an announced delisting ([G p.14]) - both facts are flags, not
values, so a later PB cannot silently reinterpret them.

### 2.2 PD25 archive-family classification (D87, [G p.14])

```text
classify_archive_family(symbol) ->
  settled_artifact    iff symbol ends in "SETTLED" or "SETTLEDSETTLED"   -> archive_settled_artifact
  dated_delivery      iff ^[A-Z0-9]+(USDT|USDC|BUSD|BUSD?)-\d{6}$ style  -> not_perpetual_dated_delivery
                      (frozen regex ^[A-Z0-9]+(USDT|USDC|BUSD)_\d{6}$)
  perpetual           otherwise                                          -> no code
```

An empty or whitespace-only symbol, or a symbol that matches both families, raises
`InstrumentsInputError`: unclassified symbols fail closed (they are never defaulted to perpetual).
`*SETTLED*` directories are separate instrument ids and are **never** concatenated with their plain
symbol ([G p.14], PD25): identity is the directory, and a merge would double-count the shared days
(fixture file 06 asserts 93 + 93 shared rows).

### 2.2b Contract-type families (crypto spec v2)

The venue's ``exchangeInfo`` ``contractType`` is a MEASURED input (current-only, PD8) and is
classified, never assumed (``classify_contract_type``):

```text
PERPETUAL           -> crypto_perpetual   (the in-scope family; the eligible path is unchanged)
TRADIFI_PERPETUAL   -> tradifi_perpetual  (excluded, reason non_crypto_contract_type)
CURRENT_QUARTER     -> quarterly          (excluded, reason not_perpetual_dated_delivery)
NEXT_QUARTER        -> quarterly          (excluded, reason not_perpetual_dated_delivery)
any other string    -> unknown            (excluded, invalid_or_missing_metadata, the observed
                                           type recorded as unknown_contract_type:<TYPE>)
absent              -> unknown            (excluded, the missing contract_type field named)
```

[G p.14] defines the universe as linear stablecoin-margined crypto perpetuals, so the TradFi family
is out of scope and the quarterlies are the dated-delivery family. The contract-family code is
emitted by the archive-family stage of the frozen attribution order (the stage that decides scope),
**after** the PD25 directory-family code, so a dated or ``*SETTLED*`` directory keeps its own code
and no code is duplicated. Measured 2026-10-11 on the live snapshot ``binance-920ed47417d1094b``
(924 symbols: 703 PERPETUAL, 217 TRADIFI_PERPETUAL, 2 CURRENT_QUARTER, 2 NEXT_QUARTER) joined
against the PB1 archive kline directories (1,051): **696 crypto perpetual, 213 TradFi, 2 quarterly
(BTCUSDT_261225, BTCUSDT_270326, ETHUSDT_261225, ETHUSDT_270326) and 138 directories absent from
the snapshot** (delisted; the archive-derived metadata tier retains them). The counts are published
in ``reports/pb2/universe.json`` as ``contract_family_counts``.

The spec moves v1 -> v2 for this classification (``metadata.status = FROZEN_v2``,
``metadata.version_2_change_reason`` records the written reason; a data-integrity fix, not tuning)
and the loader :data:`aiquant.crypto.spec.FROZEN_STATUS` follows; the reason-code vocabulary gains
``non_crypto_contract_type``. No other value changed.

### 2.3 Base/quote split

For an instrument the base asset is taken **from the metadata record when present** (exchangeInfo's
`baseAsset`/`quoteAsset` are authoritative for current listings) and otherwise derived from the
symbol: strip the family decoration (`_YYMMDD`, `SETTLED[SETTLED]`) and then the longest matching
quote suffix (`USDT`, `USDC`, `BUSD`). Symbols with no resolvable quote (e.g. `BTCU`, `ETHBTC`'s
quote is BTC) keep `quote_asset` as measured and are handled by the metadata stage (section 5.5).

### 2.4 The 1000X denomination rule (PD7, [G p.14])

`scale_multiplier(base_asset)` = the integer value of a leading `1` followed by a **multiple of
three zeroes** (`1000`, `1000000`, ...) that is itself followed by a non-digit: `1000SHIB` -> 1000,
`1000000BOB` -> 1000000, `1000X` -> 1000 (underlying `X`), while `1INCH`, `10SET` and `100ABC` ->
1. The three-zero rule is the measured venue convention (the 2026-10-10 archive carries exactly the
`1000`- and `1000000`-prefixed bases: 13 + 2 directories), and it keeps a genuine asset whose ticker
merely starts with digits (`10SET`) at multiplier 1 - a plain "leading 1 followed by zeros" rule
would mis-scale it. The multiplier converts the quoted price/volume to per-token units **exactly
once** (plan rule 6); a leading `1000X` prefix is denomination scaling and is **never** a leveraged
token (the unconditionally frozen `thousand_x_prefix_rule`).

### 2.5 PD7 exclusion classification

```text
classify_pd7(base_asset, symbol, *, stablecoin_list, leveraged_patterns)
  thousand_x_prefix   bool      the 1000X rule matched
  multiplier          int
  stablecoin_underlying bool    base_asset in stablecoin_list
  leveraged_token     bool      not thousand_x_prefix AND symbol matches one of the frozen patterns
                                (fnmatch; "*UPUSDT" -> base suffix "UP")
```

Patterns starting with `!` are **exemptions** (a carve-out for a symbol that matches a pattern but
is a genuine asset; section 6.2). Evidence per instrument is recorded in the audit report.

### 2.6 Daily bars and availability ([G p.7, 17], PD2/PD23, D86)

`CryptoBar(day, close, quote_volume, hours, stale_reason)`. A derived UTC daily bar is **usable** iff
`hours == 24` and `close > 0` (PD23); a usable bar with `quote_volume == 0` is stale with reason
`no_trade` and still counts as a window slot contributing exactly 0 (the 0A D64 reading carried into
crypto by PD23). A day with no row has no bar; a day with 1..23 hours is unusable and is a gap (PD3).
Availability is the D86 rule, encoded once:

```text
is_available(close_time_ms, decision_ms) = close_time_ms < decision_ms     (strict)
day_of_decision(cutoff) = the last UTC day whose derived bar satisfies it
                        = decision_day - 1 for a 00:00 UTC decision
```

A derived daily bar carries its last hourly bar's `close_time` (= `day`T23:59:59.999Z), so the
strict inequality admits the previous day and refuses an equal-to-`t` close (which the venue's
last-millisecond convention never produces; both directions are asserted, the equal case through
the fixture's declared hypothetical probe).

### 2.7 Static inputs of one decision (the eligibility contract)

```text
InstrumentEligibilityInput            one instrument at one decision
  instrument_id, symbol
  archive_family, archive_family_reason
  metadata_valid: bool, missing_metadata_fields: tuple[str, ...]
  coverage: Coverage(klines, marks, funding)      PD26 source-by-instrument matrix flags
  stablecoin_underlying: bool, leveraged_token: bool
  bar_state: BarWindow                            the streaming window (section 3.1)

WindowFacts                            produced by BarWindow.at_decision(cutoff_day)
  first_day, last_day: date            the 30 UTC days ending at the cutoff (PD3)
  slots_required: 30 (spec eligibility.liquidity_window_days)
  usable_slots: int, complete: bool
  median: Fraction | None              PD4: mean of the two middle ordered values (even count);
                                       None when any slot is unusable ("missing is never zero")
  passes: bool | None                  median >= 10,000,000 inclusive (spec
                                       eligibility.liquidity_threshold_boundary)
```

### 2.8 Two-tier metadata (PB2 follow-up; D-row pending)

```text
tier = current_exchange_info   the symbol has an exchangeInfo row: identity and specs as published,
                               PD8 flagged "current specifications applied to history"
tier = archive_derived         the symbol is ABSENT from the snapshot (a delisted contract) and
                               passes the PD25 perpetual classification:
                                 base, quote   from the symbol (PD25 decoration stripped)
                                 contract_type PERPETUAL (the PD25 classification is the evidence)
                                 settlement    the measured quote->marginAsset mapping of the
                                               current same-quote instruments (unique, else None)
                                 multiplier    the frozen 1000X rule
                                 onboard_date  the FIRST ARCHIVED BAR, flagged observed history,
                                               not the listing time ([G p.14])
                                 tick/lot/min_notional  conservative derived defaults: the MAXIMA
                                               (coarsest tick, coarsest lot step, largest minimum
                                               notional) over the CURRENT instruments sharing the
                                               quote, flagged derived_spec_defaults + the frozen
                                               basis note; absent when no current same-quote
                                               instrument publishes them (fail closed with the
                                               marker derived_defaults_unavailable)
```

The derived values are **execution-conservative in direction**: a coarser tick/lot and a larger
minimum notional can only make a simulated order smaller or be dropped, never larger than the venue
allowed. They are not the instrument's historical values, and every record carries the flag and the
note (PD8's "current specs applied to history, flagged" extended). The never-concatenate rule,
the family rules and the identity model are untouched by this tier.

## 3. The frozen starter rule

### 3.1 Streaming engine (no look-ahead by construction)

`BarWindow` is fed bars in ascending day order and never receives a bar after the decision's cutoff,
so a decision cannot see the future ([G p.27] prefix invariance; the fixture's look-ahead test
perturbs every bar at or after the cutoff and nothing changes). It keeps at most 30 entries (each
calendar day from `cutoff-29` to `cutoff`, with `None` for a day without a usable bar), the
observed-usable-day count, and per-reason absent-day counters for the gap classification.

```text
EligibilityEngine(parameters)            # spec-derived, frozen at construction
  observe(day, instrument_id, bar)       # ascending day order, all instruments interleaved
  decide(decision_ms) -> DecisionLedger  # strips a copy of the current state (above cutoff
                                         # nothing exists yet), applies the rule, keeps history
```

The engine is pure: no clock, no randomness, no global state, and every value is exact
(`Fraction`/`int`). Missing is never zero: an unusable or absent window slot makes the median
`None`, never 0.

### 3.2 The attribution order (FROZEN HERE)

The plan and [G p.14] list the conditions in one order; with no `base_exclusion_attribution_order`
analogue in the crypto spec, **PB2 freezes the plan-text order** (the fixture's
`attribution_order_proposed_plan_text_order`, SCHEMA.md U-B2-1):

```text
1 archive_family     not_perpetual_dated_delivery | archive_settled_artifact
2 observed_history   below_min_observed_days
3 liquidity_median   below_median_daily_quote_volume
4 feature_window     incomplete_feature_window
5 instrument_metadata invalid_or_missing_metadata
6 coverage           mark_or_funding_coverage_missing
7 stablecoin         stablecoin_underlying
8 leveraged_token    leveraged_token
9 top_50_cut         outside_top_50
```

The **first** failing stage is the primary reason; **every** failing stage is listed, in this order
(`failing_reasons`), with the order-independent `failing_reasons_set` published beside it. The
fixture's `order_sensitive` list (11 instruments at D1, 10 at D2/D3) is exactly the set that fails
more than one stage; a unit test re-runs the pipeline under an alternative order and asserts that
only those primaries move and that every eligible set is unchanged.

Stage semantics (all definitions over data strictly before the decision instant, PD6/D86):

- **1 archive_family**: the code of the two PD25 directory families, then (v2) the code of the
  contract-type family (TradFi -> ``non_crypto_contract_type``, quarterly ->
  ``not_perpetual_dated_delivery``); a crypto perpetual with no family code passes. An unlisted
  contract type emits nothing here: the metadata stage records it and fails closed.
- **2 observed_history**: `len(usable days with day <= cutoff) >= 90` (spec
  `eligibility.min_observed_days`, `observed_history_unit = complete_daily_bars`, PD22/PD23). Days
  before the first bar are `pre_listing`, not a gap.
- **3 liquidity_median**: the 30-day trailing window of usable daily quote volumes ending at the
  cutoff; PD4 median; `>= 10,000,000` (inclusive, plan ambiguity 2).
- **4 feature_window**: all 30 window slots present and usable (PD3). A day with 1..23 hours is a
  gap; an absent day is a gap. (Reading fixed by the fixture: `feature_window.complete` is the
  30-slot test; the observed-history condition is stage 2.)
- **5 instrument_metadata**: every field of `eligibility.valid_instrument_metadata_fields`
  recoverable (`base`, `quote`, `settlement_currency`, `contract_type_perpetual`, `multiplier`,
  `tick_size`, `lot_step`) plus `onboard_date < decision`; a missing field is named in
  `missing_fields` and excludes - never defaulted ([G p.14], `missing_metadata_field_action`).
  The quote asset must additionally be in the frozen stablecoin list (the in-scope family is
  *linear stablecoin-margined*); a quote outside it is recorded as
  `quote_asset_not_stablecoin_margined` (section 8.3, escalation E-PB2-1).
  **Two tiers satisfy this condition** (section 2.8, PB2 follow-up): `current_exchange_info` (an
  `exchangeInfo` row, PD8) and `archive_derived` (a delisted contract whose identity and
  conservative derived specs come from archive evidence, each flagged). The metadata code
  `invalid_or_missing_metadata` therefore applies only to an instrument that fails the family
  classification, the in-scope quote test, the multiplier derivation, or has no derivable
  defaults (`derived_defaults_unavailable`).
- **6 coverage**: mark-price AND funding coverage exist over the decision and holding window
  (PD26); the flags come from the measured source-by-instrument matrix, never assumed.
- **7 stablecoin**: the base asset is in the frozen stablecoin list (PD7).
- **8 leveraged_token**: the symbol matches a frozen pattern and is not exempt; a `1000X` name is
  never a leveraged token.
- **9 top_50_cut**: PD5 - 30-day median daily quote volume descending, then instrument id ascending
  by **code point**; the cut is applied **after** the tie-break. Only instruments that passed
  stages 1-8 are ranked (`lagged_liquidity_rank`, published only for them), at most 50 survive.

### 3.3 Derived quantities

- **Excluded notional (PD14 v2)** = the sum over instruments that fail the starter rule of their
  30-day median daily quote volume. An instrument whose median cannot be computed, **or** whose
  archive family is not perpetual (even if a median could be computed on the directory's rows), is
  a separate reason-coded **not-computable** count and series, never zero-filled (fixture
  U-B2-7: computing the excluded families' medians would report 402,697,999.99 instead of
  323,697,999.99 at D1). Instruments cut by the top-50 rule **do** contribute (they fail the
  starter rule and have a median; fixture U-B2-8).
- **Rank turnover (PD15)** = `|M_t △ M_{t-1}| / |M_t ∪ M_{t-1}|` over consecutive decisions of the
  same calendar, exact, `0` when both sets are empty.
- **PD22 warm-up**: an eligible instrument with fewer than 91 usable daily bars is **skipped** for
  the trend signal (90 returns need 91 closes) and fewer than 31 closes for xsmom; it is never
  excluded, stays in the eligible set and in the benchmark membership.
- **PD17 entry stop**: at the first decision of the sequence where a previously eligible instrument
  fails the PD3 completeness rule (`incomplete_feature_window`), new entries stop for it. There is
  no notice feed, so this is the earliest observable point; the report states that it is
  conservative relative to a notice-based rule (entries stop no later than a notice rule allows).
- **Min-20 suspension**: when the eligible count at a decision is `< 20` (spec
  `eligibility.min_qualifying_contracts`), the cross-sectional benchmark is **suspended** for that
  decision (`fewer_than_min_qualifying_contracts`), single-instrument trend tests continue, and the
  existing book is reported **separately** with its marks, cash and equity (marked at the last
  usable close strictly before the decision, PD6/D86). Whether the trend book trades and what
  happens to existing holdings is **not decided** (SCHEMA.md U-B2-5): the report publishes the
  separation and the marked book only, and says so.

## 4. The universe audit ([G p.14], [G p.33] Days 9-10)

`reports/pb2/universe.json` (committed, deterministic, sorted keys, no wall-clock) holds:

- `header`: schema, spec path/status/SHA-256, every input path with its SHA-256 (klines/mark/funding
  archive manifests, exchangeInfo payload, registry), the measured dataset dates, the code commit,
  and the frozen parameters with their spec paths;
- `per_decision`: for every decision: decision time, cutoff day, counts (screened, eligible,
  excluded, pre-cut, cut, per-primary-reason breakdown, failing-reason incidence, the eligible split
  by metadata source), the membership **count** and its histogram over the PD5 lagged-rank bands
  1-10/11-20/21-30/31-40/41-50, the benchmark state, the bias-diagnostic counts, the PD14 total
  with the not-computable counts, the PD15 turnover with entrants/exits, the PD17 stops and the PD22
  skips. The per-instrument per-decision rows (eligible ids with their lagged rank and the
  supporting information cutoff, the excluded instruments with their failing reasons) are the
  gitignored **membership log**, which answers "why was this exact instrument tradable on this exact
  date?"; the committed summary carries the counts. The per-decision rows ARE the series (eligible
  counts, excluded notional, turnover, suspensions, stops) - no duplicate `series` block;
- `bias_diagnostic`: per decision, the current-survivor eligible count (instruments whose
  exchangeInfo `status` is TRADING, i.e. alive at snapshot time) against the reconstructed eligible
  count, **labelled a diagnostic only**, with `headline_universe: reconstructed`, the explicit
  sentence that it is never an alternative to select by Sharpe [G p.14], the two-tier
  `metadata_tiers` description, and the per-decision line
  `delisted_with_archive_metadata_retained` (how many eligible instruments are in the
  archive-derived tier, i.e. delisted contracts the survivor view would drop); the per-decision
  `counts.eligible_by_metadata_source` publishes the current/archive split;
- `coverage`: per instrument, the klines/mark/funding file counts and first/last periods from the
  PB1 manifests, the usable/absent day counts and the absent reasons, and the PD26 booleans;
- `runtime`: the measured seconds of one eligibility decision (mean/median/max over the run) and of
  the full sample, and the 100-campaign extrapolation (section 7) - a published planning number,
  explicitly not a threshold;
- `limitations`: the disclosed readings of section 8.

**Size discipline (2026-10-11 follow-ups).** The first real run produced a 276 MB
`universe.json` (2,376 decisions; GitHub rejects files over 100 MB), so the committed artefact is
SUMMARY-first: the static prose lives once in a top-level `definitions` block; per decision the
report keeps the counts (incl. the per-primary-reason breakdown, the failing-reason incidence,
`order_sensitive_count` and the eligible split by metadata source), the membership count with its
rank-band histogram, the benchmark state, the bias-diagnostic counts, the PD14 total with the
not-computable counts, the turnover, the PD22 skips and the PD17 stops. The first split (276 MB ->
**11,911,698 B = 11.36 MiB** committed, measured) still exceeded the `tests/unit/test_repo_hygiene.py`
10 MiB data budget, so the per-decision eligible-id lists (`membership_ids_by_rank`) now live in the
gitignored membership log too: re-serialising the committed real dataset with the current shape
(the committed file round-trips byte-exactly through the CLI's encoder, so the projection is exact
for unchanged inputs) gives **7,269,092 B = 6.93 MiB** for `universe.json`; `universe.md` is
unchanged (it never carried the ids). Residual: the per-decision counts/not-computable/turnover
blocks, the instrument master (0.95 MB) and the coverage rows (0.40 MB). The fixture-scale bound is
asserted in `test_pb2_universe_audit_edges.py::test_summary_report_size_stays_small_at_real_scale`
(per-decision block bound and membership-count/band consistency).

The moved detail lives in the gitignored membership log
(`--detail-dir`, default `data/reports/pb2/membership_log.jsonl.gz`; gzip with `mtime=0`, so the
bytes are deterministic): one row per (decision, screened instrument) with eligibility, lagged
rank, observed usable days, the 30-day median, every failing reason, the order-sensitive flag and
the not-computable flag/reason - i.e. the eligible set in lagged-rank order (position = rank), the
excluded-notional contributors and the order-sensitive set are all recoverable from it. The report
header names the file, its SHA-256 and its row count
(`header.dataset.membership_log`; the file NAME, not the `--detail-dir` path, so the committed
pair stays byte-identical for any detail directory). Two runs on the same inputs produce byte-identical
`universe.json`/`universe.md`; the CLI prints both SHA-256 values. The **measured timings** of the
run (seconds per decision, the full sample, the [G p.33] extrapolation) go to the separate
`reports/pb2/universe_runtime.json`: a wall-clock measurement cannot be part of a pair that must be
byte-identical, the same split PB1 uses for its `entries` hash vs its `measurement` block. The
committed report still carries the planning frame (campaign count, the one-universe-build-per-
campaign assumption and the method); the numbers are printed on stdout and stored in the runtime
file.

Marks: the suspension book is marked at the last usable close strictly before the decision
(PD6/D86). Because the streaming engine cannot answer "the last usable close at decision *t*" after
the stream has advanced, an engine built with `capture_marks=True` snapshots the marks at every
decision (`UniverseResult.marks_by_decision`); the real CLI needs no marks (PB2 takes no trading
decision and invents no policy, SCHEMA U-B2-5).

`tests/fixtures/hand/pb2/**` and every other package stay untouched (file ownership).

## 5. Inputs of the real-data path

| Input | Source | Use |
|---|---|---|
| `data/reports/pb1/klines/archive_manifest.json` (and the mark/funding manifests when PB1 finishes) | PB1 | per-symbol klines/mark/funding coverage (PD26), file counts, first/last periods, and the klines entries to read |
| the raw zone: `raw_root/<provider>/<snapshot_id>/...zip` (WP1's `SnapshotStore` layout; `binance` for every PB1 snapshot, every provider otherwise) | PB1 | hourly rows -> derived daily bars (`binance_archive.parse_kline_csv` + `derive_daily_bars`; PD2/PD23/D86) |
| the exchangeInfo payload (snapshot id or a JSON file) | PB1 REST | identity metadata, status, onboardDate, tick/lot/min-notional, PD8 flag |
| `data/registry.sqlite` | shared | resolving the exchangeInfo snapshot id -> raw file (read-only queries, parameterized) |
| `specs/crypto_spec.yaml` | PB0 | every parameter (FROZEN_v2 required for a real run: `load_frozen_crypto_spec`) |

Absent inputs fail loudly: a missing exchangeInfo payload raises before any decision is computed
(metadata cannot be proven, and the run must not silently produce a metadata-empty universe). The
payload is passed as `--exchange-info <json>` or resolved from the registry with
`--exchange-info-snapshot <snapshot-id>` (`--registry`, `--raw-root`; the registry is read
read-only). `--raw-root` is the raw-zone BASE (`data/raw`), not a provider directory: the
provider segment of a snapshot's directory is taken from the record (the registry row, or the
PB1 manifest's `provider`; the snapshot id's prefix must agree) and joined as
`<raw-root>/<provider>/<snapshot_id>`, exactly as ``SnapshotStore.snapshot_dir`` writes it; a
disagreement or a provider directory passed as the base raises. The per-feed manifests default to `<archive-root>/<klines|mark|funding>/
archive_manifest.json` and can be overridden individually with `--klines-manifest`,
`--mark-manifest`, `--funding-manifest` (PB1's directory names are its own decision). Defaults for
the decision span are measured, not invented: the first decision is
`min(first archived bar day) + min_observed_days` and the last is `max(last archived bar day) + 1`;
both are overridable with `--start-day`/`--end-day` and the resolved span is published. The fixture
path (tests) uses `load_crypto_spec` and asserts every parameter it reads equals the spec's value.

## 6. The PD7 lists FINALISED HERE (per-instrument archive evidence)

Measured 2026-10-11 from the PB1 klines archive manifest and matrix (24,412 files, 1,051 symbol
directories, manifest sha256 `6ebd7094...`, matrix sha256 `32ee71cd...`; the run id below is that
manifest) - the count facts D87 recorded (52 dated-delivery directories, 17 `*SETTLED*` artifacts,
the doubled `AERGOUSDTSETTLEDSETTLED`) reproduce exactly.

### 6.1 Stablecoin list

`unresolved.stablecoin_underlying_list` -> `["USDT","USDC","BUSD","DAI","TUSD","FDUSD","USDP"]`
(the seven tokens PD7 names; no token is added on judgement alone). Per-instrument archive
evidence: the only measured base in the UM archive that is in the list is **USDC**
(`USDCUSDT`, quoted in USDT); no `TUSDUSDT`, `DAIUSDT`, `BUSDUSDT`, `FDUSDUSDT` or `USDPUSDT`
directory exists in the measured archive. The measured quote assets are USDT (895 directories),
BUSD (41), USDC (40), USD1 (3), BTC (1, `ETHBTC`) and 5 directories with no resolvable quote
(`BTCU`, `ETHU`, `USDBRL`, `USDC`, plus one `SETTLED`-suffixed directory counted elsewhere).

### 6.2 Leveraged-token pattern list

`unresolved.leveraged_token_pattern_list` ->
`["*UPUSDT","*DOWNUSDT","*BULLUSDT","*BEARUSDT","!JUPUSDT","!SYRUPUSDT"]`.

- The four patterns are PD7's own examples and are matched against the symbol; the base-asset
  suffix is what they encode (`*UPUSDT` -> base suffix `UP`).
- Entries starting with `!` are **exemptions**, evidenced per instrument: `JUPUSDT` (first archived
  bar 2024-01-31, 23,358 rows, 33 monthly files) and `SYRUPUSDT` (2025-05-07, 12,280 rows, 17 files)
  are the **only** two directories in the 1,051-symbol UM archive whose symbols match the raw suffix
  patterns; both are ordinary perpetuals (klines + funding + marks, `onboardDate` before the first
  bar) whose bases JUP and SYRUP are independent assets, not `*UP`/`*DOWN` products. Without the
  exemptions a naive suffix match would exclude two genuine instruments - a defect the fixture world
  cannot show but the real archive contains. The exemption rule is part of the frozen value, not of
  the code.
- The venue's leveraged-token (BLVT) family is a **spot** product family: no UM perpetual directory
  matches it in the measured archive. The pattern list therefore binds in the fixture world
  (`BTCUPUSDT`, `ETHDOWNUSDT`, `ADADOWNUSDT`) and is vacuous on the measured real archive except for
  the two exemptions; both facts are published.

Both values are written back into `specs/crypto_spec.yaml`'s `unresolved` slots as parameter nodes
`{value, source, note}`; `source` keeps the `PD7` citation (the spec loader requires a [G]/PD/D/E
citation) and names the evidence run id; `note` carries the evidence basis above. Every other leaf
of the spec is byte-identical.

## 7. Runtime estimate ([G p.33] Days 9-10; a planning number, not a threshold)

The CLI times every eligibility decision (`decide()` = the full rule at one 00:00 UTC instant over
all instruments) and publishes mean/median/max, the full-sample total, and the extrapolation to the
certification scale: **400 campaigns** (0C's four designs x 100 certification campaigns, D91/D94),
assuming **one universe build per campaign, reused across the campaign's evaluations**. The
extrapolation is a planning number for the search budget; it is labelled as such in the report and
in the decision log entry, and it is never a threshold or a gate.

## 8. Disclosed readings, ambiguities and escalations

1. **Attribution order frozen** (section 3.2) - the fixture's `order_sensitive` list bounds what a
   later order change can move; only primaries of multiply-failing instruments change, never an
   eligible set or a notional sum. Recorded for the controller.
2. **`feature_window.complete` = the 30-slot window test** (the fixture's generated values; the
   SCHEMA prose of U-B2-3 is looser than the values and the values win). The observed-history
   condition is evaluated separately at stage 2 (U-B2-6's gap-free reading).
3. **The in-scope quote set** (escalation **E-PB2-1**): the frozen rule says "linear
   stablecoin-margined perpetual" and PD28 names USDC and USDT; the measured archive also carries
   BUSD- (41) and USD1- (3) quoted perpetuals. Reading used: the quote asset must be in the frozen
   stablecoin list (so USDT, USDC and BUSD are in scope; USD1 and ETHBTC's BTC are not), recorded
   as `invalid_or_missing_metadata` with the field name `quote_asset_not_stablecoin_margined`
   because the frozen vocabulary's ten v1 codes (of the current
   eleven; v2 added `non_crypto_contract_type`) have no dedicated code for it. Reported for the controller
   (options: extend PD28 with BUSD/USD1 + a par convention, or add a code in a new spec version).
4. **Metadata for delisted instruments** (escalation **E-PB2-2**, RESOLVED by the two-tier model,
   section 2.8): exchangeInfo proves only the current universe ([G p.14]), so excluding every
   instrument without a snapshot row would bias the reconstructed universe toward survivors -
   exactly what [G p.14] forbids ("do not exclude an instrument retrospectively if it later
   failed"). A delisted plain perpetual whose quote is a stablecoin keeps archive-derived metadata
   with flagged, execution-conservative derived specs and is RETAINED; an instrument that cannot be
   classified, quoted or defaulted still fails closed with `invalid_or_missing_metadata`. The
   per-decision eligible split by metadata source and the bias-diagnostic line
   `delisted_with_archive_metadata_retained` are published, and the `limitations` list states the
   derived-spec direction and that the values are not per-instrument historical values.
5. **Bias diagnostic is a diagnostic**: the headline universe is the reconstructed one; the
   survivor comparison is published with the [G p.14] "never an alternative to select by Sharpe"
   sentence.
6. **The suspension book** ([G p.14], SCHEMA U-B2-5): the report publishes the marked book and the
   separation of the two questions; it does not invent a trading policy.
7. **No retroactive exclusion** ([G p.14]): an instrument that fails later is never removed from
   earlier decisions; the engine evaluates each decision from the data before it only.
8. **Real-data gap classification** ([G p.14], implemented in the CLI's per-symbol stream): a day
   before the first archived bar is `pre_listing` (not emitted); after the last archived bar
   `terminated` (whatever month it falls in - the archive's observed end, unverified, PD17);
   between the two, a day whose UTC month has no archive file is `outage` (a broken archive), and a
   row-less day of a month that does have files is `no_trade` (the venue omits hours without
   trades). A day whose hourly set is present but incomplete (1..23 hours) arrives as an unusable
   bar, not as an absence. Every code is from the [G p.7] vocabulary and the counts are published
   per instrument in the coverage section.
9. **Float conversion** (real path only): the PB1 parser reads decimal literals into float64; the
   exact path converts with `Fraction(Decimal(repr(x)))` (the 0A D53 rule), so no float decides a
   threshold. The fixture path parses the CSV decimal strings directly into `Fraction`.

## 9. Security checklist (fullstack-guardian, adapted)

| Check | Application |
|---|---|
| Input validation | every constructor validates its inputs (types, ranges, vocabulary); a malformed symbol, an unknown reason code, a duplicate instrument id, a non-ascending day or a window-before-history all raise typed errors; no value is guessed or defaulted |
| Output filtering | the report contains only aggregates and archive/venue facts; no secret or `.env` value is read anywhere in PB2; the D15 URL screen stays in `SnapshotStore` for PB1 (PB2 reads no network) |
| Injection | the only SQL is a read-only, parameterized `SELECT` against `data/registry.sqlite`; no string-interpolated SQL |
| Rate limiting / auth | N/A (no network, no service, no credentials; public archives only) |
| Audit logging | every rejection carries a reason code from the frozen vocabulary; the CLI prints the report hashes; failures raise with the offending path/value named |

## 10. Invariants

I1. Determinism: no clock, no randomness, no dict-order dependence; every list sorted; two runs give
byte-identical outputs (test asserts equal SHA-256).
I2. Exactness: every threshold decision is made on `Fraction`/`int`; no float decides a comparison.
I3. Missing is never zero: an absent/unusable window slot makes the median `None`; a not-computable
instrument is in the reason-coded series, never in the sum.
I4. No look-ahead: `BarWindow` never receives a bar after the cutoff; the availability rule is the
strict D86 inequality, encoded once.
I5. Identity is the directory: `*SETTLED*` and dated-delivery directories are separate instruments
and are never concatenated with a plain symbol.
I6. The order of failures is the frozen attribution order; `failing_reasons[0]` is the primary.
I7. An instrument that is ineligible at a decision is never silently dropped from the record set;
every screened instrument appears in the detail log.
I8. Errors are loud: a malformed input, an unknown reason code, a missing mandatory input or an
inconsistent duplicate raises; nothing is approximated.

## 11. Failure modes

| Situation | Behaviour |
|---|---|
| empty / whitespace symbol, symbol matching two families | `InstrumentsInputError` |
| unknown reason code / vocabulary violation | `EligibilityInputError` |
| duplicate instrument id at a decision | `EligibilityInputError` |
| bar added out of day order, or after the decision cutoff | `EligibilityInputError` (the streaming order is a checked precondition) |
| window slots not exactly 30 (config) | `EligibilityInputError` |
| median window with an unusable slot | `median = None`, `passes = None`, code `incomplete_feature_window` (never 0) |
| `zero close` day | unusable (PD23); never a price |
| metadata field missing | field named in `missing_fields`, code `invalid_or_missing_metadata`, never defaulted |
| quote asset outside the frozen stablecoin list | `invalid_or_missing_metadata`, field `quote_asset_not_stablecoin_margined` (E-PB2-1) |
| no mark or funding coverage | `mark_or_funding_coverage_missing` (PD26) |
| > 50 pass stages 1-8 | ranks 51+ carry `outside_top_50`; the tie-break is applied before the cut |
| eligible count < 20 | benchmark suspended for that decision, trend continues, book reported separately |
| crypto spec not `FROZEN_v2` (real CLI) | `CryptoSpecNotFrozenError` before any input is read |
| a venue `contractType` this spec does not classify | the instrument is excluded `invalid_or_missing_metadata` with `unknown_contract_type:<TYPE>` recorded; never a bare exception (v2) |
| a `TRADIFI_PERPETUAL` / quarterly venue row | excluded at the archive-family stage with `non_crypto_contract_type` / `not_perpetual_dated_delivery` |
| exchangeInfo payload missing/absent (real CLI) | explicit error naming the missing snapshot/file (no metadata-empty universe) |
| crossing a report that exists | the file is rewritten atomically; the SHA-256 is printed for the two-run check |

## 12. Acceptance map (plan PB2 "Acceptance" -> tests)

| Plan acceptance item | Where satisfied |
|---|---|
| Hand fixtures for the eligibility rule (each condition pass/fail and the top-50 cut) and every gap-classification case | `tests/integration/test_pb2_fixtures.py` files 01-06; `tests/unit/crypto/test_pb2_eligibility.py` (per-stage rejection paths) |
| Symbol-family fixtures: dated delivery + `*SETTLED*` (incl. doubled) classified and never concatenated; counts match | `test_pb2_fixtures.py::test_families_and_coverage` + `tests/unit/crypto/test_pb2_instruments.py` |
| Min-20 suspension fixture (benchmark suspended, trend continues, holdings separate) | `test_pb2_fixtures.py::test_suspension_scenario` |
| Coverage fixture (klines without marks etc.) | `test_pb2_fixtures.py::test_families_and_coverage` (哈基米/NOMARK/NOFUND/NOKLINE) |
| Deterministic tie-break (PD5) and permutation invariance; a later-listed instrument does not change earlier ranks [G p.27] | `test_pb2_fixtures.py::test_top50_and_ties` (file 02 probes), `test_pb2_eligibility.py::test_rank_invariance_under_permutation_and_a_later_listing`, `test_pb2_fixtures.py::test_rank_invariance_with_a_later_listed_instrument` |
| Look-ahead test incl. the PD6/D86 boundary both ways | `test_pb2_fixtures.py::test_look_ahead_and_boundaries` + unit tests |
| Bias-diagnostic output exists, labelled, headline = reconstructed universe | `test_pb2_universe_audit.py` |
| Membership log reproduces a decision from its recorded inputs | `test_pb2_universe_audit.py::test_membership_log_reproduces_a_decision` |
| Two runs byte-identical | `test_pb2_universe_audit.py::test_two_runs_byte_identical` (+ CLI test) |
| [G p.33] runtime estimate of one decision extrapolated to the certification scale | `universe_audit.runtime_estimate` + CLI test |
| Excluded notional / not-computable series / turnover (PD14 v2, PD15) | `test_pb2_fixtures.py::test_exclusions_notional_turnover` |
| PD22 warm-up skips, PD17 entry stops | `test_pb2_fixtures.py::test_pd22_and_pd17` |
| Contract families (v2): PERPETUAL eligible, TRADIFI excluded with `non_crypto_contract_type`, quarterly with `not_perpetual_dated_delivery`, an unlisted type fails closed with the type recorded; counts published | `tests/unit/crypto/test_pb2_contract_families.py` (21 tests incl. the report counts) + the three CLI cases in `test_pb2_universe_audit_edges.py` |
| Two-tier metadata: a delisted instrument with archive-derived metadata is retained, flagged, with the same-quote conservative maxima; the family/never-concatenate rules unchanged | `tests/unit/crypto/test_pb2_archive_metadata.py` (15 tests), `test_pb2_universe_audit_edges.py::test_cli_retains_a_delisted_instrument_with_archive_metadata` + `test_cli_archive_tier_is_deterministic` + `test_cli_fails_closed_when_no_derived_defaults_exist` |
| PD7 lists finalised with evidence; no 1000X name is a leveraged token | spec edit + `test_pb2_instruments.py::test_pd7_frozen_lists_bind_the_fixture` + `test_pb2_fixtures.py::test_families_and_coverage` |
| `universe_member` row content (eligibility, lagged rank, exclusions, cutoff) | `DecisionLedger.membership_rows()`; asserted in the fixture and audit tests |
