# PB3 crypto-perpetual-ledger hand-fixture schema (`schema_version: 1`)

Purpose: hand-calculated expected values for the **PB3 perpetual ledger** (slow event reference + fast engine, [G p.17, 19])
in a small but complete synthetic crypto world on the **REAL UTC calendar** (24/7, no exchange sessions). Expected values
are stored **before** any PB3 production code exists ([G p.8]: "Calculate the answers by hand and store them
independently of the production implementation"); every event carries position, cash/collateral, realized P&L,
unrealized P&L, fees, funding, equity and traded notional, plus the [G p.17] ledger identity.
Source of truth: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, pages 8, 9, 16, 17, 18, 19
read in full (plus p.7 for the reason codes and p.27 for prefix invariance); `docs/plan_phase0b.md` (frozen, D82) PB3,
PB4 and PD9, PD10, PD13, PD16, PD20, PD21, PD24, PD27; `docs/decision_log.md` D83–D88 and the coordinator correction of
2026-10-11 (the PB1 slice settlement-mark verification; D98 pending); `specs/crypto_spec.yaml` (authored against
DRAFT_v1; now FROZEN_v3 -- the cited leaves are unchanged by the D105 freeze and the v2 + v3 additive amendments); the house style
of `tests/fixtures/hand/runner/`, `tests/fixtures/hand/d79/` and `tests/fixtures/hand/runner_account/`.
All instruments are **fictional**, all prices are **synthetic**, all instants are real UTC. No vendor data; the fixture
author read no file under `src/`.

Files (SHA-256 of every file except the manifest itself is in `MANIFEST.sha256`):

| file | content |
|---|---|
| `SCHEMA.md` | this file: conventions, design intent, the role of every instrument and event, the readings and the escalation list |
| `bars.csv` | the input trade bars: 7 × 744 hourly bars (6 perpetuals + 1 spot series), `instrument, open_time, close_time, open, high, low, close, volume, quote_volume`; `close_time` = the **last millisecond** of the hour (D86) |
| `marks.csv` | the separate hourly mark series (`markPriceKlines`, [G p.13, 17]): `instrument, open_time, close_time, mark_open, mark_close`; every bar is flat (open = close), so the venue settlement mark is the settlement hour's value |
| `spot_bars.csv` | the spot leg series (carry only), same shape without marks |
| `funding.csv` | actual settlement events: `instrument, calc_time, funding_interval_hours, rate` (decimal rates; 8h at 00/08/16, 4h at 00/04/08/12/16/20); one row carries the real 1 ms `fundingTime` artefact |
| `instruments.yaml` | the 7 metadata rows (multiplier 1, lot step, tick, min notional, funding interval, venue, contract type, `instrument_id = <venue>:<SYMBOL>` per PD5) |
| `00_inputs.yaml` | the world description and anchors: timeline, price/mark paths, hourly volumes and the participation medians with their multisets, the funding schedule/overrides/artefact, the zero-volume windows, every parameter used with its source, the **scenario programs** (the exact event streams a second implementation must reproduce), the readings and the design intent |
| `01_fixed_quantity.yaml` | (1) the fixed-quantity long book, (2) the fixed-quantity short book, (9) the PD20 fill instant against the zero-latency alternative; the identity at every event |
| `02_funding_signs.yaml` | (3) the [G p.16] always-short funding-sign fixture (positive and negative rates, 8h and 4h intervals), the settlement-mark convention (venue primary + the labelled alternative), the controller's real funding reference rows |
| `03_rebalance_rounding.yaml` | (4) the rebalance: lot rounding, min-notional drop, participation cap, cancelled remainder; (5) the participation-capped partial fill with fees on filled notional only; the 1x/2x/3x cost scenarios; the untradeable-asset window |
| `04_orderings.yaml` | (6) the class-(i) same-timestamp funding/execution fixture with BOTH orderings and their equity difference; the class-(ii) settlement-mark sensitivity; class (iii) is not fixtured (escalation E-1) |
| `05_carry.yaml` | (8) the two-leg carry day: matched base quantities, 1.15E committed capital (PD16 v2/D84), no netting, a basis change, a failed hedge closing through the ledger, the 30% adverse-move stress |
| `06_boundary_prefix.yaml` | (10) the D86 decision-instant boundary as a nested pair differing by one millisecond; (11) the prefix-versus-full probe the verifier executes |
| `07_parity_ledger.yaml` | the parity-shaped ledger (one instrument, two days, one rebalance, one funding settlement) with the PD13 v2 (D85) per-event bound, the 1 bp materiality cap and the applied tolerance |
| `verify_oracle.py` | INDEPENDENT re-derivation (stdlib + PyYAML + fractions + decimal; imports no project code and nothing from the generator): replays every declared program from the raw CSVs, redoes the sizing, executes the boundary pair and the prefix probe, checks every number and derivation. `python3 verify_oracle.py` (exit 0 = ALL AGREE) |
| `build_fixture.py` | the generator that wrote the CSV files and 00–07 with exact `Fraction` arithmetic. A SEPARATE implementation (classes and object state there, plain dicts here); the two agree on every number |

Run `sha256sum -c MANIFEST.sha256` inside this directory. Fixtures are generated once and never edited by hand to make a
test pass; a suspected defect goes to `quant-fixture-author` for a documented re-derivation (a note in `docs/decision_log.md`).

## 1. Encoding rules

- UTF-8 YAML, safe subset. Instants are quoted strings `"YYYY-MM-DDTHH:MM:SS.mmmZ"` (UTC, milliseconds). Never let a
  loader build datetime objects.
- **Numbers.** Every computed value is `{fraction, decimal, decimal_is_exact, derivation}`: `fraction` is the EXACT
  reduced fraction (`"21/20"`, integers as `"8"`); load with `Fraction(text)` and compare on the exact fraction.
  `decimal` is a display string, exact when `decimal_is_exact`, else rounded to 15 significant digits. A number whose
  exact fraction is longer than 200 characters is written as `{decimal, decimal_is_exact: false, fraction_digest:
  "sha256:...", fraction_chars: N, derivation}` (the `specs/runner_design.md` §4.3 rule; the verifier recomputes the
  digest). Prices carried from the CSVs and instrument metadata stay plain decimal STRINGS (inputs, not computed
  numbers).
- **Derivations.** Every number carries a `derivation:` string with the arithmetic step by step, so a human can
  recheck it with a calculator; the verifier asserts that every published number sits under a derivation.
- **Missing is never zero.** The [G p.7] reason codes (`pre_listing`, `no_trade`, `outage`, `late_publication`,
  `schema_error`, `terminated`, `unknown`) are the only vocabulary for a missing/blocked value; a dropped order, a
  blocked order and a zero position are distinct facts.

## 2. The world

### 2.1 Timeline and the two calendars in play

- 31 UTC days, 2026-07-31T00:00:00.000Z .. 2026-08-30T23:59:59.999Z = **744 hourly bars per instrument**. (The brief
  said ~720 bars per instrument; the extra day exists so that the **PD27 30-completed-day (720-hour) participation
  window** is complete at the 2026-08-30T00:00:00.000Z decision AND that decision still has a fill day — recorded as
  reading R-11.)
- Bar `h` = `[open(h), open(h) + 3,600,000 ms)`; `close_time` = `open(h) + 3,599,999 ms` = the **last millisecond**
  (D86, the real Binance convention). A bar is **available** at instant `t` iff `close_time < t`; an equal-to-`t`
  `close_time` is NOT available (it does not occur with this convention; the inequality is asserted anyway). A derived
  UTC daily bar needs a complete 24/24-hour set (PD2) and carries its last hourly bar's `close_time`.
- The funding settlement instant is the archived `fundingTime` **floored to the hour** (the PB1 slice verification; some
  real values sit 1 ms off the hour — this world contains one such row, `DDDUSDT 2026-08-09T08:00:00.001Z`).
- The settlement **mark** is the VENUE value: the OPEN of the hourly `markPriceKlines` bar whose `open_time` equals the
  settlement time floored to the hour (PB1 slice verification 2026-10-11: 75/93 and 77/93 exact matches against the
  venue's published mark; the D86 sentence "the close of the 23:00–24:00 mark bar" matched only 14/93 and 22/93 and is
  published as a labelled ALTERNATIVE on every funding event and is the B reading of the class-(ii) fixture). Every
  event still publishes both numbers where they differ. See escalation E-3. In this world each mark bar is flat, so the
  venue value equals the settlement hour's mark and the alternative is the previous hour's mark.

### 2.2 Instruments and why each exists

| symbol | role |
|---|---|
| `AAAUSDT` | 8h-funding workhorse: the fixed-quantity long and short books, the always-short funding-sign book, the mark/trade **dislocation day** (2026-08-08: trade 41,000.00, mark 42,500.00), the `42310.00` mark (the controller's reference number) and the venue-vs-alternative settlement-mark steps |
| `BBBUSDT` | the fixed-quantity short book, the negative rate `-0.00015`, the **class-(ii)** venue-vs-alternative settlement-mark step (mark 1,800.00 → 1,810.00 at the settlement boundary) and the min-notional drop |
| `CCCUSDT` | flat price 120.00: the **participation-capped partial fill** (the cap binds: 24,000.00 of a desired 50,000.00 are filled and the remainder is cancelled) |
| `DDDUSDT` | cheap coin (2.00, lot step 1): the lot-rounding remainder, the min-notional drop, the **untradeable window** (2026-08-09T00:00 .. 05:59.999Z, six zero-volume hours) and the 1 ms `fundingTime` artefact |
| `EEEUSDT` | 4h funding interval; the **PD13 v2 $0.01 tolerance branch** (2 × lot-step notional = 0.005 < $0.01); the parity ledger |
| `FFFUSDC` | USDC-margined variant (PD28): the quote-currency convention at par 1 USDC = 1 USDT, disclosed |
| `AAAUSDT_SPOT` | the spot leg of the carry book (its own trade series; no funding, no mark series) |

### 2.3 Reference rows from the real venue (documented, not produced by this world)

The controller's published check (**relabelled** after the PB1 verification): BTCUSDT 2024-01-01T00:00Z, f = 0.00037409,
q = +1 — the **venue** settlement mark 42,313.90 → the long pays **15.8292068510**; the close-of-previous-bar reading
42,310.00 → 15.8277479 (= the published `$15.827748` at 6 decimals). Both are carried in `02_funding_signs.yaml`
`controller_reference_row`, with the other verified settlements (BTC 08:00Z mark 42,525.11019858 → 11.5723582383395754;
ETH 08:00Z mark 2,286.35660167 → 0.7109654488553032) and the 1 ms flooring example (1704412800001 → 1704412800000).

### 2.4 The ledger conventions this fixture assumes (readings, not spec law; the same list is in `00_inputs.yaml`)

- **R-1 Wallet convention.** A perpetual is an unfunded derivative contract: entering does not move the collateral
  wallet; realized P&L, fees and funding do. `equity = collateral wallet + Σ q × (mark − entry)`, which makes the
  [G p.17] identity `Δequity = Σ(cash flows) + Δ(unrealized P&L)` hold literally at every event; fees and funding are
  the cash flows and are reported signed (positive = paid away). The spot leg of the carry uses the spot convention
  (cash pays the notional; `equity = cash + q × last close`). Every event publishes `fees_cum`, `funding_charged_cum`,
  `realized_pnl_cum`, `unrealized_pnl`, `traded_notional_cum`, `equity` and the identity residual, which is exactly 0.
- **R-2 Opening states** of the ordering fixtures are declared inputs (q, entry, wallet) with the wallet derived from
  the earlier entry fee, so that the ordering question is isolated from the sizing question.
- **R-3 Marks are flat within the hour** (`mark_open = mark_close`): fills happen at the trade bar's open, marks at the
  hour's value, and `bars.csv` / `marks.csv` are independent series so mark and trade prices can differ.
- **R-4 Sizing reference price.** `desired dq = (w × E − q_now × P) / P` with `P` = the PD20 fill-bar open and `E` =
  the equity at the fill instant ([G p.17] "desired quantities from current equity, target weights, reference prices
  and multipliers" does not fix the reference price). Under the signal-price alternative no filled quantity changes
  (only the DDD order's remainder moves); a test must pick one reading explicitly.
- **R-5 Carry leg sizing.** Each leg is sized from 0.5E with the 10 bp cost reserve and lot-rounded toward zero, then
  **matched at the smaller quantity** ([G p.16] "Match base-asset quantities"); PD16's "each leg = 50% of starting
  equity" and matched quantities cannot both hold to the cent when spot and perp prices differ — escalation E-2.
- **R-6 Participation window** = PD27's 30 completed days (720 hours); its median is taken from the hourly quote
  volumes ending at the decision instant and `00_inputs.yaml` publishes each median AND its ordered multiset with
  position ranges (e.g. AAAUSDT: 24 h at 102,500,000; 48 h at 103,750,000; 24 h at 104,000,000; 456 h at 105,000,000;
  168 h at 105,775,000 → positions 360/361 both 105,000,000 → median 105,000,000, cap 105,000.00).
- **R-7 Event-program fixture.** The ordering fixtures supply the timestamps directly (a 07:00 decision filling at
  08:00) to force a same-timestamp collision. Baseline decisions are daily 00:00 UTC and under PD20 cannot collide
  with 00/08/16 settlements, so these fixtures exercise the engine's within-timestamp rule, not a baseline schedule.
- **R-8 Not exercised:** `pre_listing`, `outage`, `late_publication`, `schema_error`, `terminated` (no instrument ever
  terminates) and `no_trade` on daily bars; the untradeable window is the only capacity-zero case (escalation E-5).
- **R-9 Settlement mark = the VENUE value** (the open of the hourly mark bar whose `open_time` equals the settlement
  time floored to the hour; PB1 slice verification 2026-10-11). The D86 close-of-previous-bar sentence is published as
  a labelled ALTERNATIVE on every funding event and is the B reading of class (ii). See escalation E-3.
- **R-10 The 1 ms `fundingTime` artefact is floored** to the hour before the settlement and mark lookups (one such row
  exists in the world: `DDDUSDT 2026-08-09T08:00:00.001Z`), which is what the venue does.
- **R-11 31 days instead of 30** (see 2.1): the PD27 window must be complete at the day the scenarios trade.
- **R-12 Margin.** No margin call, liquidation or collateral transfer is modelled in the ledger (PB4 owns `risk.py`);
  the carry file reports exposures and the 30% adverse-move arithmetic for information only, labelled
  "liquidation realism limited" (PD8); escalation E-6.

## 3. The scenarios and what a PB3 test must assert

| # | fixture | assertion |
|---|---|---|
| 1 | `01` `s1_long` | price P&L = `q × (P_new − P_old)` verified event by event; the fill fee = 10 bp × filled notional; the identity residual is 0 at every event |
| 2 | `01` `s2_short` | the same reversed: the short's equity gains 2,500.00 when the mark falls 50.00 on q = −50, and funding flows reverse per rate sign |
| 3 | `02` | the always-short books RECEIVE on positive rates and PAY on negative rates; every funding event satisfies `charged = q × M × f` exactly; the venue and alternative settlement marks differ at the dislocation steps and both are published |
| 4 | `03` `s4_rebalance` | CCC capped at 24,000.00 (200.0 CCC of a desired 416.667); DDD lot-rounded to 16,666 (33,332.00, remainder 1.00); BBB dropped (18.00 < min notional 50.00); the remainders are cancelled (PD24) and the illustrative next rebalance starts from the REALIZED holdings |
| 5 | `03` `fees_on_filled_notional_only` | the CCC fee is 24.00 on the filled notional; the counterfactual on the intended 50,000.00 would be 50.00; the cancelled 26.00 pays nothing; 2x/3x scale the execution cost to 139.464 / 209.196 |
| 6 | `04` `class_i` | both orderings computed; equity(A settle-then-trade) − equity(B trade-then-settle) = +2.10 = `|dq| × M × f`; the flat-book variant shows 0 vs 2.10 (the no-costless-pre-funding property of [G p.17]) |
| 6b | `04` `class_ii` | venue mark (1,810.00) vs previous bar close (1,800.00): the funding charged differs by `q × (M_venue − M_prev) × f` = 0.075 and the equities differ; class (iii) is not fixtured (E-1) |
| 7 | every file | the identity `Δequity = [Δ(realized) + Δ(unrealized)] − fees − funding` with residual exactly 0 at every event (the verifier recomputes it independently) |
| 8 | `05` | matched quantity 1.189 on both legs; committed capital 1.15E stated once; the basis change (42,000.00 → 42,050.00) and the failed hedge (B: the perp close blocked by the untradeable hour; C: the perp entry blocked) flow through the ledger; the residual position is reported; no netting between the accounts; the +30% stress leaves the short leg with positive collateral and NONE of it comes from the spot account |
| 9 | `01` `zero_latency_alternative` | the PD20 fill at the 2026-08-01T01:00 open (41,600.00, notional 20,800.00) against the forbidden signal-price fill (42,000.00, notional 21,000.00): the difference is 200.00 of notional |
| 10 | `06` `case_a` / `case_b` | the 2026-08-29 daily bar (close 42,000.00) is available at the 2026-08-30T00:00:00.000Z decision; under a +1 ms `close_time` it is NOT (the newest usable day drops to 2026-08-28, close 41,500.00); the venue settlement mark is robust to the shift while the close-of-previous-bar alternative is not |
| 11 | `06` `prefix_probe` | the verifier executes the read on the full inputs, on the inputs truncated at the instant and on the inputs with every bar strictly after the instant replaced by extreme values (price × 100, volume × 1000, mark × 100): all three must be IDENTICAL ([G p.27]) |
| — | `07` | the parity ledger's four events are the exact event stream; the PD13 v2 tolerance: bound 0.01/event (EEEUSDT's 2 × lot-step notional = 0.005 < $0.01), Σ = 0.04, cap = 1 bp × mean equity = 9.9984500001395, applied = 0.04; the per-instrument regime table shows both branches (AAAUSDT 84.00 … EEEUSDT 0.01) |

## 4. Independence and how the files were verified

The generator and `verify_oracle.py` are two separate implementations written by the fixture author (no `src/` read, no
project import). The verifier re-derives: the world from the CSV files (bars, marks, spot bars, funding), the venue vs
alternative settlement marks, the participation medians from the 720-hour multisets, the sizing (its own
`Decimal(ROUND_DOWN)` lot rounding against the generator's `Fraction` floor), every ledger event and identity, the
carry variants under patched inputs (zero-volume hours), the boundary pair under a +1 ms `close_time` shift, the prefix
probe under truncation and extreme-value perturbation, the PD13 v2 bounds and the controller's reference rows. It also
walks every published number for a derivation and checks `MANIFEST.sha256` when it exists. `python3 verify_oracle.py`
prints `PB3 oracle: N checks, M failures` and `RESULT: ALL AGREE` / `RESULT: DIFFER` (non-zero exit on DIFFER).

## 5. Readings requiring confirmation (nothing here is silently decided as research policy)

- R-1 … R-11 of section 2.4 above.
- The fee basis, the min-notional test after rounding and the participation cap follow PD9/PD24 and [G p.18] exactly;
  the cost scenarios are the declared PD10 scenario (5 + 2 + 3 bp), labelled as such, never a venue fee quote.
- The funding sign, the `-q × M × f` cash flow and "charged on the position actually held at settlement" are [G p.17]
  verbatim; the fixture only chooses WHERE in the event stream the settlement sits (the spec's `event_order`).
- The rebalance's gross is 0.93763 ≤ 0.98 (PD21); the 2% cash buffer is respected (the CCC leg's cash outlay is
  24,000.00 + fees and the wallet starts at 100,000.00).

## 6. Escalations and UNRESOLVED items (nothing below is decided by this fixture)

- **E-1 (BLOCKING for the class-(iii) acceptance).** `docs/plan_phase0b.md` PB3 requires the enumerated within-timestamp
  classes (i), (ii) and (iii), "at least one case per class whose equity DIFFERS". Class (iii) — a same-hour liquidation
  check on a position whose target changes — needs a **numeric** margin/liquidation model: `specs/crypto_spec.yaml`
  carries only `risk.margin_rules: effective_margin_rules_and_mark_prices_where_reconstructable_otherwise_conservative_buffers`
  and PD8's "conservative buffers" with no number, and PB4 (`crypto/ledger/risk.py`) owns the model. The fixture does
  NOT invent a margin rule and does not fixture class (iii); options for the controller: (a) freeze conservative margin
  parameters in `crypto_spec.yaml` before PB3 (e.g. initial margin fraction and a maintenance threshold) and ask for a
  follow-up fixture; (b) move class (iii) into PB4's fixture set (the class needs the risk module the serial order puts
  after PB3); (c) accept classes (i) and (ii) as PB3's fixture evidence and record the deviation on the Gate B record.
- **E-2 (PD16 v2 vs [G p.16]).** "Each leg = 50% of the strategy's starting equity" (PD16) and "Match base-asset
  quantities" ([G p.16]) cannot both hold to the cent when the spot and perp prices differ. The fixture sizes each leg
  from 0.5E including the cost reserve, lot-rounds toward zero and matches at the smaller quantity (R-5), which leaves
  the perp short at 49,938.00 rather than 50,000.00. Options: (a) keep the matching rule (this fixture); (b) size each
  leg to 0.5E and accept an unmatched residual of up to one lot per leg with the basis exposure disclosed;
  (c) define the perp notional as the spot leg's filled notional (the fixture's reading is equivalent to this).
- **E-3 (settlement mark; D86 vs the PB1 verification).** The coordinator's 2026-10-11 correction (PB1 slice verified
  against the venue's own published mark; D98 pending) supersedes D86's sentence "the 00:00 funding settlement uses the
  mark close of the 23:00–24:00 hourly mark bar". This fixture uses the **venue convention** (the open of the bar whose
  `open_time` equals the settlement time floored to the hour) as the primary value and publishes the D86 sentence as a
  labelled alternative, with the class-(ii) fixture quantifying the difference. It does NOT edit D86, the spec or the
  plan; when D98 lands, the alternative label should be updated (or dropped) and the affected derivations re-checked —
  the numbers do not change because both readings are already published per event.
- **E-4 (the sizing reference price, R-4).** [G p.17] does not say whether the desired quantity uses the fill price, the
  decision price or a mark; the fixture uses the PD20 fill-bar open and shows no filled quantity changes under the
  alternative. Confirm the reading (or freeze it in `crypto_spec.yaml` `accounting`).
- **E-5 (reason codes for capacity).** The world has no `outage`/`terminated`/`late_publication` case, so PB3's outage
  and collateral handling ([G p.14, 19]) is NOT fixtured here; PB4 owns the outage/stress fixtures per the plan and a
  follow-up PB3 fixture set may be needed for the ledger identity under an outage.
- **E-6 (gross exposure, margin)**: the ledger does not enforce `gross ≤ 1.0` or the instrument/concentration caps;
  reading R-9 says PB4 owns them. If PB3's engine is expected to refuse an over-gross book, a fixture must say so.
