# PB1 fixtures: Binance USD-M archive (`tests/fixtures/synthetic/pb1/`)

Owned by the PB1 builder. `synthetic_data.py` builds the invented, deterministic payloads used by
the rejection tests (wrong column counts, ambiguous timestamp units, checksum mismatches, ZIP
bombs, pagination pages) and the aggregation helpers.

`recorded/` holds tiny **real** samples taken from the live sources on **2026-10-11**, so the
per-file schema facts are pinned against the bytes the vendor actually serves rather than against a
recollection of them. Each file is at most three lines (a header plus one or two rows) or one small
page; no bulk market data is committed, and the raw zone stays gitignored ([G p.4]).

| Fixture | Source URL | What it pins |
|---|---|---|
| `klines_um_1h_2021_12_tail.csv` | `data/futures/um/monthly/klines/BTCUSDT/1h/BTCUSDT-1h-2021-12.zip` (last two rows) | headerless futures month, 12 columns, ms |
| `klines_um_1h_2022_01_head.csv` | `…/BTCUSDT-1h-2022-01.zip` (header + two rows) | the header appears at 2022-01; continuity across the 2021-12 → 2022-01 boundary |
| `klines_um_1h_2024_01_head.csv` | `…/BTCUSDT-1h-2024-01.zip` | headered 12-column layout; `close_time` = open + 3,599,999 ms |
| `klines_um_1d_2024_01_head.csv` | `…/klines/BTCUSDT/1d/BTCUSDT-1d-2024-01.zip` | the 1d layout, `close_time` = 23:59:59.999 |
| `klines_um_1h_2026_10_03_head.csv` | `data/futures/um/daily/klines/BTCUSDT/1h/BTCUSDT-1h-2026-10-03.zip` | the daily-archive file shape |
| `markprice_um_1h_2024_01_head.csv` | `…/markPriceKlines/BTCUSDT/1h/BTCUSDT-1h-2024-01.zip` | headered 12 columns, zero volume fields, `count` = 3600 |
| `fundingrate_um_2024_01_head.csv` | `…/fundingRate/BTCUSDT/BTCUSDT-fundingRate-2024-01.zip` | headered `calc_time,funding_interval_hours,last_funding_rate` |
| `klines_spot_1h_2024_01_head.csv` | `data/spot/monthly/klines/BTCUSDT/1h/BTCUSDT-1h-2024-01.zip` | spot klines are headerless, milliseconds |
| `klines_spot_1h_2025_02_head_us.csv` | `data/spot/monthly/klines/BTCUSDT/1h/BTCUSDT-1h-2025-02.zip` | spot switched to **microseconds**; the conversion happens once |
| `rest_fundingrate_btcusdt_2024_01_page1.json` | `fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT&startTime=1704067200000&endTime=1704153600000&limit=1000` | the REST funding record shape (`fundingTime`/`fundingRate`/`markPrice`/`rateType`) and the venue's settlement mark price |
| `s3_listing_symbols_truncated.xml` | `s3-ap-northeast-1.amazonaws.com/data.binance.vision?prefix=data/futures/um/monthly/klines/&delimiter=/&max-keys=6` | the `NextMarker` pagination shape |
| `s3_listing_objects_truncated.xml` | `…?prefix=data/futures/um/monthly/klines/BTCUSDT/1h/&max-keys=8` | `Contents` with `Size`, and paging by the last key when no delimiter was sent |

`make_handler(routes, seen=...)` returns a request handler for the `make_client` fixture of
`tests/unit/adapters/conftest.py`; `seen` records every requested URL so a test can prove that the
measure pass downloaded nothing and that a resumed run issued no request at all.

The hand fixtures of `tests/fixtures/hand/pb1/` belong to `quant-fixture-author` and are not
touched here.
