# Third-Party Data Notices

This file records attribution and license notices for third-party data and data-derived artifacts
committed to this repository. It is an engineering notice, not a legal review; the underlying
verification record is [`docs/data_license_register.md`](docs/data_license_register.md), and the
Binance publication decision context is D95 in [`docs/decision_log.md`](docs/decision_log.md).

The project's own source code, scripts, specs, tests and documentation are licensed under the MIT
License in [`LICENSE`](LICENSE) (Copyright 2026 Arda Eray Başparmak). **The MIT License does not
apply to third-party data or data-derived artifacts.** Those remain under their upstream terms or
are included only as noted below. Because some data-derived artifacts are non-commercial and/or
ShareAlike, **this repository is not a pure permissive-license distribution**. Where a file mixes
project code with third-party data, the upstream terms apply to the data and data-derived portions.

Raw vendor data lives under the gitignored `data/` directory and is **not** included in this
repository. Committed artifacts are manifests, aggregates, summaries and small fixtures as listed
below. Canonical license texts and references are in [`LICENSES/`](LICENSES/README.md).

## Summary

| Source | Terms applicable to committed artifacts | Repo status |
|---|---|---|
| Binance Vision (public data archive) and Binance REST APIs | CC BY-NC-SA 4.0: attribution to Binance Vision, non-commercial only, ShareAlike on redistributed derivative works; Binance REST Terms of Use not retrievable at PB0/PB5 | Derived reports, aggregates and small recorded fixtures are committed |
| JKP Global Factor Data | CC BY-NC 4.0 for data (MIT for analysis code); attribution and non-commercial | No JKP data or JKP-derived artifacts are redistributed |
| Kenneth R. French Data Library | Only the files' copyright notice ("Copyright 2026 Eugene F. Fama and Kenneth R. French"); no usage/redistribution terms found | ~8 hand-copied rows are committed with attribution; dataset is not redistributed |
| SimFin (FREE tier) | Terms not verified beyond [G]; raw data must not be republished; project record says no redistribution | Raw data and SimFin-derived reports are not redistributed |
| SEC EDGAR | U.S. government public filings (public domain as referenced); identifying User-Agent and rate limits required for access | Derived verification records and accession references only; no raw filings committed |
| Open Source Asset Pricing (OSAP) | Data license not stated on data page; no snapshot acquired | None redistributed |
| Kraken | Terms not verified; no data acquired | None redistributed |

## Binance Vision (public data archive)

**Attribution:** Binance Vision — public market data archive, https://data.binance.vision/ .
**Source terms:** Binance Vision Dataset Terms, Version 1.0, last updated 26 August 2026,
https://github.com/binance/binance-public-data/blob/master/TERMS_AND_CONDITIONS.md (see also
https://github.com/binance/binance-public-data).
**License:** Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International
(CC BY-NC-SA 4.0), https://creativecommons.org/licenses/by-nc-sa/4.0/ ; full text in
[`LICENSES/CC-BY-NC-SA-4.0.txt`](LICENSES/CC-BY-NC-SA-4.0.txt).

Terms recorded in `docs/data_license_register.md` (checked 2026-10-11):

- "Datasets are provided to You under the Creative Commons
  Attribution-NonCommercial-ShareAlike 4.0 International Public License (\"CC BY-NC-SA 4.0\"),
  incorporated herein by reference, except where specifically designated otherwise."
- "Commercial licensing is strictly excluded under this agreement; any commercial utilization
  requires a separate, written enterprise data license agreement executed with Binance."
- Permitted use is described as non-commercial purposes: academic research, non-monetized open
  educational projects, algorithmic historical backtesting for purely personal non-production
  research, and non-commercial open-source data science evaluations.
- Clause 4.5 requires attribution to Binance Vision and identical `CC BY-NC-SA 4.0` terms for
  "any redistributed derivative work based on the Datasets". The terms are supplemental to the
  Binance Terms of Use.

The following committed paths contain data derived from Binance Vision archives, Binance USD-M
REST API data and/or Binance Spot REST API metadata. They are provided under **CC BY-NC-SA 4.0**
(attribution, non-commercial, ShareAlike). If you redistribute or adapt them, you must credit
Binance Vision, link to the license, indicate changes, and distribute your contribution under the
same license.

| Path | Content / provenance |
|---|---|
| `reports/pb1/` | `archive_manifest.json` (Binance Vision archive entries, hashes, URLs), `source_by_instrument.{json,md}` (coverage matrix from Binance USD-M/Spot archives and `exchangeInfo`) |
| `reports/pb2/` | `universe.{json,md}`, `universe_runtime.json` (eligibility/universe audit built from Binance archives and `exchangeInfo`) |
| `reports/pb5/` | `baseline_freeze.json`, `baselines.{json,md}` (crypto baseline report and freeze manifest built from the Binance-derived tape) |
| `reports/paper/` | `paper_run.{json,md}`, `manifest.json`, `README.md` (paper run over the Binance-derived crypto tape) |
| `reports/gate_b/` | `gate_b.{json,md}`, `README.md`, `record_schema.json` (Gate B record built from the Binance-derived crypto artifacts) |
| `reports/gate_c/` | Binance-derived blocks and reports: `c0b/partition_lock.{json,md}`, `c0b/merne.{json,md}`, `c5_fit/fit_report.{json,md}`, and the partition-lock block in `gate_c.{json,md}` (including `previous_v1/` copies) |
| `reports/phase1/` | `phase1_record.{json,md}`, `shortlist_freeze.json`, `manifest.json`, `README.md` (Phase-1 record of the search over the Binance-derived crypto tape) |
| `tests/fixtures/synthetic/pb1/recorded/` | Eleven small recorded excerpts taken 2026-10-11 from `data.binance.vision` (klines, mark-price klines, funding rate, spot klines, S3 listing XML); source URLs are documented in `tests/fixtures/synthetic/pb1/README.md` |

Any other report, doc or fixture that quotes numbers from these files is derived from the same
data and carries the same attribution and non-commercial/ShareAlike obligations.

**Binance REST APIs:** The USD-M and Spot REST API Terms of Use (the same Binance Terms of Use
linked from the Vision Dataset Terms: https://www.binance.com/en/about-legal/terms) could not be
retrieved from this host at PB0/PB5 (bot protection), so their terms are recorded as unverified in
`docs/data_license_register.md`. The Binance REST excerpt was removed from this repository before
public release; no Binance REST response data is redistributed. No Binance API key or account data
is present.

## JKP Global Factor Data

**Attribution:** Jensen, Kelly and Pedersen (JKP), *Global Factor Data*,
https://jkpfactors.com/data . The data used here is the JKP `low_risk` theme
(`[usa]_[low_risk]_[monthly]_[vw_cap]`), snapshot `jkp-93e5404230f02341`.
**License:** data is licensed under Creative Commons Attribution-NonCommercial 4.0 International
(CC BY-NC 4.0), https://creativecommons.org/licenses/by-nc/4.0/ ; full text in
[`LICENSES/CC-BY-NC-4.0.txt`](LICENSES/CC-BY-NC-4.0.txt). Analysis code is MIT (per
jkpfactors.com/data). No raw JKP data files are committed (`data/` is gitignored); stock-level
characteristics are WRDS-only and are not part of this repository.

The JKP-derived comparison reports (`reports/wp12/packet.{json,md}` and
`reports/gate_a/gate_a.{json,md}`) were removed from this repository before public release because
the project register recorded JKP redistribution as "not assumed" and to be confirmed against
CC BY-NC 4.0. **No JKP data or JKP-derived artifact is redistributed in this repository.**

## Kenneth R. French Data Library

**Source:** Kenneth R. French Data Library,
https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html ; momentum detail
https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_mom_factor.html ;
five-factor description
https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_5_factors_2x3.html .
**Copyright notice in the files:** `Copyright 2026 Eugene F. Fama and Kenneth R. French`
(release `"202608 CRSP database"`).

Source URLs recorded in `tests/fixtures/hand/wp5/french_rows.yaml`:

- `F-F_Momentum_Factor_CSV.zip` — https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Momentum_Factor_CSV.zip
- `F-F_Research_Data_Factors_CSV.zip` — https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip
- `F-F_Research_Data_5_Factors_2x3_CSV.zip` — https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_5_Factors_2x3_CSV.zip
- `6_Portfolios_ME_Prior_12_2_CSV.zip` — https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/6_Portfolios_ME_Prior_12_2_CSV.zip

Terms recorded in `docs/data_license_register.md` (checked 2026-10-04): the library page and the
four CSV files carry only the copyright notice above; **no usage, citation or redistribution
terms were found** on the pages or in the files. Under the user's decision of 2026-10-04,
eight rows are quoted verbatim as a verification fixture with attribution, and the dataset
itself is not redistributed.

French-derived material in this repository:

| Path | Content |
|---|---|
| `tests/fixtures/hand/wp5/french_rows.yaml` | Eight hand-copied rows from four French Data Library files (202608 release) with the copyright notice, source URLs, release identifier and "not for redistribution of the dataset" usage note; quoted for verification under the 2026-10-04 user decision |
| `tests/fixtures/hand/wp5/MANIFEST.sha256` | SHA-256 manifest for the fixture |
| `tests/unit/adapters/test_french_hand_rows.py` | Test code that reads and checks the quoted fixture rows (project code under MIT; the quoted values retain the French copyright notice) |

French-derived comparison reports (`reports/wp12/packet.{json,md}` and
`reports/gate_a/gate_a.{json,md}`) were removed from this repository before public release. The
quoted fixture rows are **not** MIT-licensed and must not be presented as such. Because the French
Data Library publishes no usage or redistribution terms, the redistribution status of the quoted
rows should be reviewed by the user before any public release; it is flagged in the release review.

## SimFin (FREE tier)

**Source:** https://www.simfin.com/en/prices/ ; field definitions
https://github.com/SimFin/simfin/blob/master/simfin/names.py .
**Terms recorded in `docs/data_license_register.md`:** pricing FAQ states downloaded data must be
deleted when subscription validity ends; API key terms, rate limits, redistribution terms and
whether the deletion rule applies to FREE-tier accounts were **not specified in [G]** and are
recorded as **to be verified at acquisition**. `reports/wp4/entitlement_audit.json` records
`permitted_use` as "Research use inside this project only; raw archives stay in the gitignored raw
zone; committed outputs are aggregates, counts, dates, identifiers and hashes; no redistribution"
and notes terms were not verified beyond what [G] quotes.

**Raw SimFin data is not included or redistributed in this repository** (`data/` is gitignored;
raw snapshots are never committed). The SimFin-derived reports (`reports/wp4/`, `reports/wp8/`,
`reports/wp11/`, `reports/runner/`, `reports/gate_a/` and `reports/wp12/`) were removed from this
repository before public release because SimFin's redistribution terms are unverified and the
project record does not assume redistribution is permitted. Only the following structure-only and
fictional fixtures remain:

| Path | Content |
|---|---|
| `tests/fixtures/synthetic/wp4/real_headers.json` | Column names and order of the real SimFin FREE export measured 2026-10-04 — **structure only, no data values** |
| `tests/fixtures/synthetic/wp4/*.csv` and `synthetic_simfin.py` | Fictional values generated deterministically by `synthetic_simfin.py`; not SimFin data |

No SimFin raw price, volume, share-count or statement value and no SimFin-derived report is
redistributed in this repository.

## SEC EDGAR (submissions and XBRL APIs)

**Source:** https://www.sec.gov/search-filings/edgar-application-programming-interfaces and
https://www.sec.gov/about/developer-resources (see `docs/data_license_register.md`, pending
acquisition entry for terms verification). SEC EDGAR is a U.S. government public-filings system;
public SEC filings are U.S. government public-domain material as referenced. SEC access guidance
requires an identifying User-Agent (`SEC_USER_AGENT`, environment only) and rate-limited,
retry/backoff requests; the adapter refuses to run without it.

No raw SEC filings or bulk filing extracts are committed. The SEC-derived verification and audit
reports that were under `reports/wp4/`, `reports/wp8/`, `reports/runner/`, `reports/gate_a/` and
`reports/wp12/` were removed from this repository before public release. The SEC fixtures under
`tests/fixtures/synthetic/wp6/` use fictional entities/data.

## Open Source Asset Pricing (OSAP)

Open Source Asset Pricing (Chen and Zimmermann), https://www.openassetpricing.com/data/ , was
pinned for acquisition but **no OSAP snapshot was acquired** (the request failed twice with
Google Drive "Quota exceeded"; see `docs/status.md` and exception `L-OSAP`). Therefore **no OSAP
data or OSAP-derived artifact is redistributed in this repository**. The data page states no data
license and asks users to cite the paper; its code repository (`OpenSourceAP/CrossSection`) and
`openassetpricing==0.0.2` package are GPLv2 per the register (the package is declared in
`pyproject.toml` but not imported by the adapter; no package code is vendored here).

## Kraken

No Kraken data was acquired; the Kraken public OHLCVT archive/REST terms could not be verified and
the spot fallback was not triggered. **No Kraken data or Kraken-derived artifact is present in
this repository.** See `docs/data_license_register.md` for the recorded URLs and unverified
status.

## Other third-party material

- **Vendored Claude skills:** `.claude/skills/` contains third-party skills from
  https://github.com/jeffallan/claude-skills pinned at commit
  `1be15d8064f88fc25216442406d40add8fd23b53` (v0.4.18), licensed under MIT. See
  `.claude/skills/LICENSE-claude-skills` and `.claude/skills/SOURCE.md`. They are not covered by
  the root MIT notice's copyright line, and their own MIT license applies.
- **Source documents:** The reference PDFs formerly under `docs/sources/` and `Project Documents/`
  ([O] and [G]) were removed from this repository before public release because their
  authorship/redistribution terms are not recorded in `docs/data_license_register.md`. Citations
  to [O] and [G] remain in the project documentation.
- **Software dependencies:** Python and npm dependencies pinned in `pyproject.toml`, `uv.lock`,
  `ui/package.json` and `ui/package-lock.json` retain their own licenses; their code is not
  relicensed by the root MIT file. The vendored `.claude/skills/` license is noted above.
