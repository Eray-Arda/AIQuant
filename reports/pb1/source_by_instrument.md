# PB1 source-by-instrument matrix — Binance USD-M archive (full-universe run, 2026-10-11)

Machine-readable companion: `reports/pb1/source_by_instrument.json`
(sha256 `a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165`), merged from the five
per-feed matrix reports under `/Users/arda/Documents/GitHub/AIQuant/data/reports/pb1/<feed>/`.
Counts and dates only; no market values. Coverage is a MEASURED output [G p.13].

Adapter commit of the matrix: the merge ran from a clean tree; every per-feed snapshot records
`adapter_commit` individually (klines/mark/funding = `feaea63…`, daily = `feaea63…`, spot =
`e2830ff…`, `exchangeInfo` = `e2830ff…`, each with the run's own SHA on the snapshot row).

## 1. What was acquired

| Feed | Symbols | Files | Bytes | Data rows | Period covered |
|---|---|---|---|---|---|
| `um_klines` (1h monthly + daily of the incomplete month) | 1051 | 32,627 | 721,139,277 | 17,597,263 | 2020-01 … 2026-09 monthly; 2026-10-01 … 2026-10-09 daily |
| `um_mark_price_klines` (1h monthly) | 1039 | 25,015 | 385,935,197 | 17,815,808 | 2020-01 … 2026-09 |
| `um_funding_rate` (monthly) | 983 | 22,961 | 23,258,830 | 2,939,769 | 2020-01 … 2026-09 |
| `spot_klines` (BTCUSDT, ETHUSDT, 1h monthly; the [G p.13] carry legs) | 2 | 186 | 7,749,357 | 135,868 | 2018-03 … 2026-09 |
| **total** | | **80,789** | **1,138,082,661** | **38,488,708** | |

Plus one `current_only` metadata snapshot: `exchangeInfo` `binance-920ed47417d1094b`
(1,147,714 bytes, 924 symbols, 703 `PERPETUAL`, schema
`binance-um-exchangeinfo-json-current_only-v1`; "today's exchange-info cannot prove the historical
universe" [G p.14]) and the two REST `fundingRate` pages of the BTC/ETH slice.

Every file passed its `.CHECKSUM` (a mismatch is refused, never accepted), and every file's schema
was DETECTED per file ([D88]/PD1), never assumed per feed. Labels recorded over the run
(file-labels, so a symbol whose history spans the transition contributes to both):

| Detected label | Files |
|---|---|
| `binance-um-klines-1h-headered-12col-ms-v1` | 30,575 |
| `binance-um-klines-1h-headerless-12col-ms-v1` | 2,056 |
| `binance-um-mark-price-klines-1h-headered-12col-ms-v1` | 22,455 |
| `binance-um-mark-price-klines-1h-headerless-12col-ms-v1` | 2,560 |
| `binance-um-funding-rate-headered-3col-ms-v1` | 22,961 |
| `binance-spot-klines-1h-headerless-12col-ms-v1` (ms) / `…-us-v1` | 144 / 42 (2 symbols; the switch is at 2025-01) |
| `binance-um-klines-1d-1d-headered-12col-ms-v1` (slice only) | 8 |
| `…-unparsed-v1` (refused, `row_count` null) | 35 |

Counts are per FILE, as the registry groups them (`source_snapshot.schema_version`); a symbol
whose history spans the transition is counted once per file, never once per row.

**Measured refinement of the facts table**: the headerless→headered transition is not limited to
the kline tree. 2,560 mark-price files are the headerless variant of the same 12-column layout
(zero `volume`/`quote_volume`/taker fields, `count = 3600`) and 22,455 are headered. The blanket
statement "markPriceKlines is headered" (verified on 2024-01 samples) holds for the recent months
only; the per-file detector handled both variants without an assumption, as PD1 requires.

## 2. Coverage and conflicts

* Klines without a mark file: **13**, all of them `*SETTLED*` archive artifacts
  (`AERGOUSDTSETTLED`, `AERGOUSDTSETTLEDSETTLED`, `AIAUSDTSETTLED`, `BDXNUSDTSETTLED`,
  `BNXUSDTSETTLED`, `BTCSTUSDTSETTLED`, `CTKUSDTSETTLED`, `CVXUSDTSETTLED`, `LITUSDTSETTLED`,
  `MAVIAUSDTSETTLED`, `MINAUSDTSETTLED`, `SLPUSDTSETTLED`, `SXPUSDTSETTLED`) — the PD25 family that
  PB2 excludes from the perpetual universe with reason `archive_settled_artifact`.
* Marks without klines: **1** (`GAIBUSDT`) — reproduces the verified probe; PB2's PD26 condition
  `mark_or_funding_coverage_missing` applies.
* Klines without funding: **69**. Funding without klines: **1**.
* Observed month gaps between an instrument's first and last present month (7 rows):
  * `um_klines/BNXUSDTSETTLED/monthly` — 5 months (2022-09 … 2023-01), `*SETTLED*` artifact;
  * `um_klines/TLMUSDTSETTLED/monthly` — 6 months (2022-03, 2022-09 … 2023-01), `*SETTLED*` artifact;
  * `spot_klines/BTCUSDT/monthly` and `spot_klines/ETHUSDT/monthly` — 10 months each
    (2018-07, 2019-06, 2020-02, 2020-03, 2020-12, 2021-02, 2021-04, 2021-08, 2021-12, 2023-03),
    all of them months whose file the detector REFUSED (section 3);
  * `um_funding_rate/BNTUSDT/monthly` — 27 months (2021-05 … 2023-07);
  * `um_funding_rate/LITUSDT/monthly` — 5 months (2025-07 … 2025-11);
  * `um_funding_rate/BTCSTUSDT/monthly` — 1 month (2022-01).
  The `um_klines` monthly histories of every perpetual instrument are gap-free across
  first..last; the gaps above are the archive's own, published rather than filled.
* Archive vs API: the BTC/ETH slice reconciled the monthly `fundingRate` archive with
  `GET /fapi/v1/fundingRate` on 93/93 settlements per symbol, exactly.
* The daily pass requested 2026-10-01 … 2026-10-10 for every `um_klines` directory: 8,216 files
  exist. `2026-10-10` is absent because that UTC day had not closed when the run started
  (2026-10-10T23:5x UTC), and delisted directories have no October files at all. The per-file
  `missing per (feed, symbol, day)` list is recorded in the daily run's manifest.

## 3. Refused files (35, all preserved as evidence with `schema_error`)

1. **`um_klines/BTCUSDT_210326/2021-02`** (dated delivery contract, PD25 family): row 0 carries
   `open=36054.1, high=35999.4, close=39550.0` — the vendor's own high is below open and close.
   One file in 24,412; not a schema family, a defective row. No other future file failed.
2. **`spot_klines/{BTCUSDT,ETHUSDT}/2017-08 … 2017-12`** (10 files): the twelfth column
   (`ignore`, always `0` from 2018 on) holds a FLOAT in the earliest spot files
   (`7887.63551305`), so the file matches no known layout.
3. **`spot_klines/{BTCUSDT,ETHUSDT}` on 12 months** (24 files: 2018-01, 2018-02, 2018-07,
   2019-06, 2020-02, 2020-03, 2020-12, 2021-02, 2021-04, 2021-08, 2021-12, 2023-03): the file
   contains a bar whose `close_time` is mid-hour, e.g. ETHUSDT 2023-03 row 564
   `1679659200000, 1789.52, 1789.52, 1789.52, 1789.52, 0, 1679661583061, 0, 0, 0, 0, 0` — a
   zero-volume stub that ends at 13:19:43 and is followed by the 14:00 bar.

All three are recorded, not worked around: [D88] forbids parsing an unknown shape best-effort, and
relaxing the interval-endpoint or column-type check needs a decision. Consequence to carry: the
BTC/ETH SPOT history (the carry-leg input) has holes at the months in item 3 and starts at
2018-03 in this archive view; the perpetual feeds are unaffected.

## 4. Outstanding ambiguities

* **D98** (recorded 2026-10-11): the venue settles on the mark price at the settlement instant,
  read as the OPEN of the `markPriceKlines` bar whose `open_time` is floor-to-hour(T); the frozen
  D86 bar (close of the bar ending at T) is not the venue value.
* Some archived funding times are off the hour by a millisecond (e.g. `1704412800001`); the REST
  `markPrice` is authoritative for those instants.
* The plan's facts table lists eleven names for its twelve-column kline layout; the detector
  follows the downloaded bytes (volume is column 6, close_time column 7).
* The facts table also records markPriceKlines as "headered"; 2,560 files of the full run are the
  headerless variant of the same feed (section 1). Handled by detection, reported here.
* `missing_periods` spans an instrument's first..last retained file, so months refused *before*
  the first retained file (spot 2017-08 … 2018-02) appear in the failures list, not in the gap
  map.
