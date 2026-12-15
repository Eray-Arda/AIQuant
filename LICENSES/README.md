# License texts and references

The project's own code is licensed under the MIT License in the root [`LICENSE`](../LICENSE).
Third-party data and data-derived artifacts are covered by the upstream terms recorded in
[`THIRD_PARTY_DATA_NOTICES.md`](../THIRD_PARTY_DATA_NOTICES.md) and
[`docs/data_license_register.md`](../docs/data_license_register.md). This directory holds the
license texts that can be included verbatim and canonical references for terms that are linked
or were not published by the upstream source.

| File / source | License / terms | Local copy or canonical reference |
|---|---|---|
| Project source code | MIT License (Copyright 2026 Arda Eray Başparmak) | [`../LICENSE`](../LICENSE) |
| Binance Vision datasets | Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International (CC BY-NC-SA 4.0); Binance Vision Dataset Terms v1.0 (last updated 26 August 2026) | [`CC-BY-NC-SA-4.0.txt`](CC-BY-NC-SA-4.0.txt); https://creativecommons.org/licenses/by-nc-sa/4.0/ ; dataset terms: https://github.com/binance/binance-public-data/blob/master/TERMS_AND_CONDITIONS.md |
| Binance REST APIs (USD-M and Spot) | Binance Terms of Use (not retrievable from this host at PB0/PB5; re-read at acquisition) | https://www.binance.com/en/about-legal/terms ; API docs: https://developers.binance.com/docs/ |
| JKP Global Factor Data | Data: Creative Commons Attribution-NonCommercial 4.0 International (CC BY-NC 4.0); analysis code: MIT (per jkpfactors.com/data) | [`CC-BY-NC-4.0.txt`](CC-BY-NC-4.0.txt); https://creativecommons.org/licenses/by-nc/4.0/ ; https://jkpfactors.com/data |
| Kenneth R. French Data Library | No usage, citation or redistribution terms were found on the pages or in the files checked on 2026-10-04; files carry "Copyright 2026 Eugene F. Fama and Kenneth R. French" | https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html ; fixture: [`../tests/fixtures/hand/wp5/french_rows.yaml`](../tests/fixtures/hand/wp5/french_rows.yaml) |
| SimFin (FREE tier) | Terms to be verified at acquisition; raw data not redistributed; redistribution terms not specified in [G] | https://www.simfin.com/en/prices/ ; field definitions: https://github.com/SimFin/simfin/blob/master/simfin/names.py |
| SEC EDGAR | U.S. government public filings (public domain as referenced); access guidance requires an identifying User-Agent and rate-limited requests | https://www.sec.gov/search-filings/edgar-application-programming-interfaces ; https://www.sec.gov/about/developer-resources |
| Open Source Asset Pricing (OSAP) | Data license not stated on the data page; code repository and `openassetpricing` package are GPLv2 (per project register); no OSAP snapshot was acquired | https://www.openassetpricing.com/data/ |
| Kraken public OHLCVT archive / REST API | Terms not verified; no Kraken data was acquired | https://support.kraken.com/articles/360047124832-downloadable-historical-ohlcvt-open-high-low-close-volume-trades-data ; https://www.kraken.com/legal |
| Vendored Claude skills (`.claude/skills/`) | MIT License (third-party) | [`../.claude/skills/LICENSE-claude-skills`](../.claude/skills/LICENSE-claude-skills) ; [`../.claude/skills/SOURCE.md`](../.claude/skills/SOURCE.md) |
