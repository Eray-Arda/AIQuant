# The measured partition lock (C0b; PD30; [G p.21])

Matrix: `reports/pb1/source_by_instrument.json` — sha256 `a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165`
Evidence projection sha256: `f0fdd88519801f3b051c73f22c7c13477461145a2c54fe6201c4fb4ae66e1d45`

- First discovery date: **2020-01-01**
- Market-data cutoff: **2026-09-30** (the PD30 target)
- Panel months: 81; discovery supports 8 non-overlapping six-month blocks (PD32 floor: the spec's walk_forward leaves)

| Region | Start | End | Days | Months | Panel months | Joint instruments min/median/max |
|---|---|---|---|---|---|---|
| discovery | 2020-01-01 | 2023-12-31 | 1461 | 48 | 48 | 11 / 144 / 292 |
| validation | 2024-01-01 | 2025-03-31 | 456 | 15 | 15 | 267 / 325 / 455 |
| holdout | 2025-04-01 | 2026-09-30 | 548 | 18 | 18 | 476 / 1183/2 / 779 |

The coverage rules are PB1's measured coverage as read in `specs/c0b_design.md` C0b-2: a date meets the rules iff its month is covered by every required feed (`um_klines`, `um_mark_price_klines`, `um_funding_rate`) and at least one instrument is jointly covered in it. The unclosed trailing month's daily slice never extends the cutoff.
