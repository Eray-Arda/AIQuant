# C5 REAL FIT — the PD45 measured panel and the fitted generator vector

- schema: `c5_moment_fit_report_v2`
- spec: `specs/search_spec.yaml` (FROZEN_v2, canonical sha256 `03832ecfb8753b3d6959bb40cf3c0186eeb3a6512d07bbb62d0e5af602ba3cc0`)
- region: 2020-01-01 .. 2023-12-31 (1371 decision days, 1370 transitions)
- self-digest: `139a567c06eca26f6d9ef035bd472d6cdec229a6120237c15fe2879097e8afef`

## Inputs (re-hashed before use)

| role | path | sha256 | bytes |
|---|---|---|---|
| `pb2_universe_json` | `reports/pb2/universe.json` | `ea417ba86fbab1d19a7fb3bf7d306569e505d7ea3bd2dbee67f42954c21c0cc7` | 7269092 |
| `pb2_membership_log` | `data/reports/pb2/membership_log.jsonl.gz` | `e3fbe2a26791efd21127338db66696cb16ac24251b341b983e45524bd52d034a` | 32730134 |
| `pb5_klines_manifest` | `data/reports/pb5/inputs/klines_manifest.json` | `4bc5cee3136b917129a328802715c7739376eb0a08c1d907cb63486c9b78464c` | 24651478 |

## The ten rows (measured / fitted / tolerance / within)

| moment | units | measured | fitted | tolerance | within |
|---|---|---|---|---|---|
| `daily_return_sd` | milli (1e-3 of a simple return) | `67.97281296913570685045629` (root) | `67.97281296913570685045629` (root) | `0.195663759993310865213648599966` | True |
| `skew` | dimensionless | `1.223818588658494793857751` | `1.566523829010294544976726` | `0.210099872057799333941471414115` | False |
| `kurtosis` | dimensionless | `21.87627485360524197044396` | `17.80066441568958835159060` | `4.49858945422756964605484969004` | True |
| `ar1_of_squared_returns` | dimensionless | `0.01616809420434710716495005` | `0.05645515597694929818456612` | `0.103813702417727137038476987677` | True |
| `average_pairwise_correlation` | dimensionless | `0.5193978466323319250234251` | `0.5193978466323319250234251` | `0.00922638014431604197898398839491` | True |
| `cross_sectional_dispersion` | milli (1e-3 of a simple return) | `16.73045025295773168165500` | `16.77940078168784069406160` | `0.920980975137780824207808463833` | True |
| `eligible_count_path` | instruments | vector[1371] sha256 `8dd4250e957c17c2051a4ab6ae68d0d0ae29b56abb88ad8e9918332d37ef8be7` | vector[1371] sha256 `8dd4250e957c17c2051a4ab6ae68d0d0ae29b56abb88ad8e9918332d37ef8be7` | `0` | True |
| `entry_exit_rate` | dimensionless | `1517/1370` | `1517/1370` | `0` | True |
| `liquidity_dispersion` | USD | vector[166] sha256 `555b86598b222a9f21c47a5b9dbe9cf1c36fbed35bc0e1b9c313ad984c38683b` | vector[166] sha256 `555b86598b222a9f21c47a5b9dbe9cf1c36fbed35bc0e1b9c313ad984c38683b` | `0` | True |
| `zero_conditional_mean` | dimensionless | null (not_a_panel_statistic_zero_conditional_mean_is_enforced_by_construction) | `0` | `0` | True |

## The fitted vector

- `instrument_count_fitted` = `164`
- `window_days_fitted` = `1371`
- `return_variance_milli2` = `4620.303302937103347690373`
- `return_scale_milli` = `65.86922659591956092857760`
- `factor_load_scale` = `0.3392955886856744766019336`
- `idio_load_scale` = `1.000000000000000000000000`
- `factor_channel_sign` = `positive`
- `shape_period_days` = `8`
- `scale_amplitude` = `6.000000000000000000000000`
- `scale_occupancy` = `0.02000000000000000000000000`
- `scale_run_days` = `3`
- `scale_phase` = `7`
- `per_instrument_scale_sha256` = `6548d710856d24938ebdcdc5a50243725e96f7d6760a4fc073a10e6394db1f83`
- `eligible_count_path_sha256` = `8dd4250e957c17c2051a4ab6ae68d0d0ae29b56abb88ad8e9918332d37ef8be7`
- `liquidity_dispersion_sha256` = `555b86598b222a9f21c47a5b9dbe9cf1c36fbed35bc0e1b9c313ad984c38683b`
- `entry_exit_rate` = `1517/1370`
- `zero_conditional_mean` = `enforced_exactly`
- `fit_report_sha256` = `139a567c06eca26f6d9ef035bd472d6cdec229a6120237c15fe2879097e8afef`

## Gaps (published, not bent)

- `skew`: fitted - measured = 0.3427052403517997511189754 vs tolerance 0.2100998720577993339414714 (escalation E5)

## Limits and escalations

- **the_declared_construction_carries_the_fixtures_shape** — the fitted generator is the declared W-ZE construction (specs/c5_design.md §4): its shape moments (skew magnitude, kurtosis, ar1-of-squares) are those of the fixture's 8-day channels tiled to the fitted window. The fit solves the overall return scale (the measured pooled variance, exactly), the factor-load scale (bisection on the measured average pairwise correlation) and the declared factor-channel sign (the measured skew's sign); the per-instrument scales are the measured ones. It fits no new shape.
- **shape_moment_gaps_are_published_not_bent** — a row whose realized value does not reach the measured one inside the estimator band is published `within: false` with its gap and escalation E5; the production shape fitting ([G p.24] fat tails and clustered volatility; fixture C5-A1) is a recorded follow-up.
- **the_skew_kurtosis_trade_off_is_published** — the declared grid's achievable set does not contain a member with BOTH the skew and the kurtosis inside their block-resampled bands: the score-optimal member matches the kurtosis (17.80 vs 21.88 +- 4.50) and the clustering but misses the skew (1.567 vs 1.224 +- 0.210), while a grid member matching the skew almost exactly (1.226) misses the kurtosis by twice its band (12.95). The grid's head is published in diagnostics.fit_grid.best, so the trade-off is visible in the artifact itself; a further mechanism (e.g. a fitted sign-mix on the active days) is recorded as escalation E8, and no tolerance was widened to hide it.
- **the_ledger_rows_are_identities** — eligible_count_path, entry_exit_rate and liquidity_dispersion are the PB2 gate's own ledger statistics (design R3): the world consumes the gate's ledger verbatim, so their tolerance is the exact 0.
- **no_campaign_and_no_campaign_result_was_read** — the fit measures the frozen releases only; it never runs a campaign, never reads a campaign result and never touches the sealed holdout (docs/plan_phase0c.md §1 rule 3).
- **E1** — the per-moment tolerance rule is a PROPOSED DEFAULT (frozen by the controller 2026-10-11, user review pending): no [G] page names a tolerance; the design defines it as the estimator's standard error at the measured sample size, computed from the measured value (tolerance_bound_to_measured_value). The 0C home for a newly proposed default is specs/search_spec.yaml + docs/traceability.md; the equity specs/calibration_spec.yaml is an independent spec and is not written.
- **E2** — min_pair_overlap_days = 30 is a proposed default for the average_pairwise_correlation row (about one month of common eligible days; it removes degenerate two-point pairs). The contributing and dropped pair counts are published so the sensitivity is visible.
- **E3** — the liquidity_dispersion reading: the scored moment is the pooled sd across eligible instrument-days of the PB2 gate's lagged median quote volume; the fixture's own row shape (a per-decision vector) is published beside it (per instrument and per day) so either reading can be re-scored without a re-run.
- **E4** — cross_sectional_dispersion is the dispersion of per-instrument SCALES (the fixture's labelled alternative), not of per-instrument means: a generator with an enforced zero conditional mean has a mean dispersion of exactly 0, so the scale dispersion is the statistic a zero-edge generator can and must match. Both are published.
- **E5** — the declared W-ZE construction carries the fixture's 8-day shape, whose achievable pooled kurtosis range is about [1.96, 4.46] (measured on the tiled construction across factor/idio mixes) while the panel's pooled kurtosis is far higher; the shape rows (skew magnitude, kurtosis, ar1-of-squares) are therefore published with their gaps and within=false. The production generator's shape fitting ([G p.24] fat tails and clustered volatility; fixture C5-A1's own reading) is C5's recorded follow-up; no tolerance is bent.
- **E6** — D141 is a controller ruling recorded outside this repository (docs/decision_log.md carries no D141 row); this landing implements ruling (1) — the header refresh — and reports that the decision row itself is the controller's to append.

No float appears in this report; every number is an exact fraction, a declared-precision decimal or a count (design §6).
