# C5 design — null worlds, generators and the structural traps (Phase 0C, [G p.24])

Work package: C5 (`docs/plan_phase0c.md` §6.0 rows S17/S18/S21/S28, §6 C5, §7, §8). Authority, in
precedence order: **[G]** = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`
(page **24** read in full; page numbers = the printed footer "NN / 39") → `docs/plan_phase0c.md`
§6.0/§6 C5/§7 → the C5 hand fixture `tests/fixtures/hand/c5/` (`SCHEMA.md` §5–§8 readings
**C5-A1…A7 RATIFIED as recorded**, with the controller's one addition below; the values in the five
YAML files and the five CSVs are authoritative) → `tests/fixtures/hand/c3/SCHEMA.md` (the M2
world↔evaluator contract) → `specs/c3_design.md` + `src/aiquant/search/eval/` (the evaluator the
worlds feed) → `specs/c1_design.md` + `src/aiquant/holdout/seal.py` (the seal, the receipt, the
region gate) → `specs/c2_design.md` + `src/aiquant/search/dsl/` (the compiler's availability and
refusal surfaces) → `specs/search_spec.yaml` (DRAFT_v1: `nulls.*`, `generator.*`, `merne.*`,
`power.*`, `seeds.*`, `region_scoping.*`) → `specs/crypto_spec.yaml` `eligibility.*` (the PB2 gate
the worlds publish) → 0B PD5/PD9/PD10/PD19/PD20/PD21/PD31 + D83/D86/D98/D128.

On this host: `python3 tests/fixtures/hand/c5/verify_oracle.py` →
**728 checks, ALL AGREE** (the corrected fixture, commit `6408c77`); `shasum -a 256 -c
MANIFEST.sha256` → all files OK; the thirteen recorded mutation probes are detected (fixture SCHEMA
§9). Every value the code compares against a fixture
was re-derived from the fixture's own declared inputs before the code was written (the arithmetic of
§4/§5 below), and the two numeric conventions that are *not* obvious (the 12-significant-digit CSV
price rendering and the 25-significant-digit fit-report convention) were reproduced bit-exactly
before the design froze (section 11, items 1 and 3).

## 1. Scope built

| Deliverable (plan §6 C5) | File |
|---|---|
| The M2 table contract, the world hash and the exact CSV emission | `src/aiquant/nulls/tables.py` |
| The zero-edge generator: channels, tape, price path, mean adjustment, moments, coherence gates G1–G4, the exhaustive single-row and two-row shuffle enumerations, the per-campaign day-order draw, the moment-fit report | `src/aiquant/nulls/generator.py` |
| The pre-campaign coherence/detection gate (coherent, enumerated, detected) and its typed refusals | `src/aiquant/nulls/gates.py` |
| The eight worlds (W-ACC, W-ZE, W-BL, W-XS, W-PE, W-LK, W-FN, W-FR) | `src/aiquant/nulls/worlds/{accounting,zero_edge,broken_link,cross_sectional,planted,leakage,funding,friction}.py` |
| The world manifest, the world index and the campaign-error exclusion reader | `src/aiquant/nulls/manifest.py` |
| The mandatory traps T1–T6 and the execution-delay sensitivity | `src/aiquant/nulls/traps.py` |
| The `C5-A4` written-reason extension: `SCALER_NOT_FOLD_SCOPED` in C2's closed list and its compile-time check | `src/aiquant/search/dsl/errors.py`, `src/aiquant/search/dsl/compiler.py` (§8) |
| `make nulls` (world generation + the structural-trap suite, deterministic) and the `c5/` lines of `make oracles` | `src/aiquant/nulls/cli.py`, `Makefile` |

Tests: `tests/integration/test_c5_fixtures.py` (the five YAML files and the five CSVs, reproduced
value by value), `tests/unit/nulls/test_c5_*.py` (coherence/shuffle gates, moments, broken link,
cross-sectional permutation, planted monotonicity, leakage trap through the full pipeline, the traps,
the friction exclusion, determinism). `make oracles` gains the `c5/` manifest + oracle lines (D46).

Out of scope: the campaign runner, seed blocks, calibration/certification, the power *measurement*
(PD50 cells), the bound and the Gate C record (C6 consumes the worlds, §9); the DSL grammar (C2 —
consumed, plus the one ratified code of §8); the evaluator (C3 — consumed); DSR/PBO/CPCV/bootstrap
(C4); the registry and the seal themselves (C1 — consumed); any real market data (C5 is offline
against the frozen documents, the c3 fixtures and its own synthetic worlds; `data/` is never read).

## 2. [G] page 24 read in full — the provisions C5 implements

| Provision (verbatim where quoted) | C5 obligation |
|---|---|
| The six-world table: **Accounting** ("Hand-specified prices, positions, fees, funding and actions" → "Sign, units, time alignment and cash errors"), **Zero-edge** ("Zero conditional-mean innovations with cross-asset factors, fat tails and clustered volatility" → "Selection of noise under realistic dependence"), **Broken-link** ("Shift signals versus outcomes in calendar blocks beyond their dependence horizon" → "Accidental exploitation of alignment or shared trends"), **Cross-sectional null** ("Permutation within date and comparable liquidity/risk groups, preserving eligibility" → "Sector or liquidity artefacts"), **Planted-edge** ("Add a controlled signal contribution to returns before constructing the dataset" → "Ability to recover a real, weak effect"), **Leakage trap** ("Include future-return and post-publication fields with forbidden availability" → "Structural refusal of future information") | the six worlds, each with its declared construction and its failure it must expose (§5) |
| "Make the null internally coherent with the data generation process. Regenerate consistent prices and features from the simulated return path rather than shuffling each cell independently." | every world regenerates prices, daily bars, hourly bars, funding and eligibility from its return path; the identity of §5.2 |
| "A martingale price path can be generated with properly mean-adjusted log innovations; otherwise lognormal convexity can create an unintended expected simple return." | the W-ZE tape sums to exactly 0 per instrument; `p_8 = p_0 = 100` exactly (§5.2) |
| "Preserve common market shocks across instruments. Independently shuffling every cell destroys cross-sectional dependence and gives unrealistically easy statistical tests." | the factor channel `u`, the declared factor path and the G1–G4 gates; the shuffle enumeration (§5.2/§5.3) |
| "A return series that has been shuffled but not recentered is a confidence-interval exercise, not a zero-alpha null." | the counterfactual-centering witness (centering the *simple* returns creates a negative drift) is computed, not asserted away (§5.2) |
| "For funding, choose a coherent null in which predictable funding is absent or offset by the defined risk/price process. A dataset with deterministic positive carry contains an exploitable structure and is not a clean no-edge test. Keep a separate economic-friction stress world for that case." | W-FN (absent branch, rate identically 0) and W-FR (scenario only, never in the campaign error), §5.6/§5.7 |
| The mandatory structural traps: "Modify future rows and confirm earlier features/targets remain unchanged. Delay a filing or funding forecast and confirm eligibility moves. Attempt a negative shift, centered window, full-sample scaler and holdout path read; each must be rejected. Add an extra legitimate execution delay as a sensitivity check, but do not require performance to decay smoothly: real signals can decay abruptly too." | T1–T6 + the delay variant, one named test each (§7) |
| "Use synthetic holdouts here; never consume the real sealed market holdout to debug the tests." | every world declares its own synthetic holdout region; `real_holdout_uses_in_0c = 0`; the receipt of `05_holdout_receipt.yaml` is exercised on the synthetic artefact (§5.8) |

[O] is not used.

### 2.1 The controller's addition to the ratified readings

C5-A1…A7 are **ratified as recorded** in `tests/fixtures/hand/c5/SCHEMA.md` §7 (including C5-A1's
weak-but-exact realization of fat tails *and* clustered volatility on an 8-point window, C5-A2's
`C0B_MEASURED_not_available` / `tolerance_bound_to_measured_value` placeholders, C5-A3's
`K = 2 > h = 1` horizon reading, C5-A5's realized capped weights of ±0.10, C5-A6 and C5-A7). The
controller added exactly one item:

* **C5-A4 — `SCALER_NOT_FOLD_SCOPED` is added to C2's closed refusal-code list** (a *written-reason
  extension*: the fixture records that the full-sample-scaler trap has no code in the c2 list, and
  [G p.27]'s fold obligation is a hard requirement, so the rejection gets its own named code). The
  trap's expected refusal is wired to it. **Site (derived from the fixture, §8): C2, compile time,
  `refused_at = limit_check`** — the fixture's own `stage: limit_check` and its mechanism text ("a
  scaler node must carry a fold id and a training-segment interval; a full-sample fit has no such
  segment") place it in the compiler, not in the evaluator: the construct is a *declaration* on the
  compiled object (`folds`), so the check is syntactic/compile-time, not fold-behavioural.

## 3. Data contracts

### 3.1 The M2 world↔evaluator tables (`tables.py`)

A world emits exactly the five c3 tables, with the **verbatim** c3 headers (fixture SCHEMA §4):

```
bars_daily.csv       instrument_id,symbol,day,date,close,quote_volume,hours,close_time,usable,reason
bars_hourly.csv      instrument_id,symbol,open_time,close_time,open,high,low,close,volume,quote_volume,kind
funding.csv          instrument_id,calc_time,funding_interval_hours,rate,settlement_mark,settlement_mark_alternative_d86
hourly_mark_bars.csv instrument_id,open_time,close_time,mark_open,mark_close
universe_member.csv  universe_id,decision_time,instrument_id,eligible,lagged_rank,lagged_median_daily_quote_volume,exclusion_reasons,supporting_information_cutoff
```

* Cells are **strings** (UTF-8, LF, no quoting), written in the declared file order; a `TableSet`
  carries the rows as tuples and writes them with the exact header line, so a shape drift cannot
  hide. `TableSet.world_hash()` is `sha256` over `name\0table_sha256\n` lines in the declared file
  order; the hash is part of the manifest and is what `make nulls` prints twice (determinism).
* Numbers are rendered by the world's declared rules: prices at **12 significant digits**
  (`ROUND_HALF_EVEN`, the fixture's CSV rendering), quantities as integers, instants as
  `YYYY-MM-DDTHH:MM:SS.mmmZ`, booleans as `true`/`false`, an absent reason as the empty cell (the c3
  CSV convention). No float is ever constructed.
* **Eligibility is the PB2 gate's output and an input of every world** (PD45; fixture R1): the
  worlds publish `universe_member` and never re-decide it. `tables.assert_pb2_consistent()` checks
  the published ledger against the frozen PB2 rule (`specs/crypto_spec.yaml`
  `eligibility.median_daily_quote_volume_min` = 10000000, `liquidity_threshold_boundary` =
  inclusive, [G p.35]) so a world cannot declare a ledger the frozen gate would not have produced.
* **The intraday convention of the synthetic worlds** (fixture `03_funding_friction.yaml`
  `settlement_mark_rule`): the intraday path is flat at the previous day's close; the 01:00 fill bar
  of a decision day `d` opens at `close(d−1) × 1001/1000` (the +10 bp c3 tape gap), the 23:00
  signal-price bar carries `close(d−1)`, and the D98 settlement mark at any settlement of day `X` is
  `close(X−1)`. The D86 alternative is the mark + 1/4 (the c3 dislocation). This makes the c3
  evaluator consume a C5 world unchanged, with the PD20/D83 fill and the D98 mark rule intact.

### 3.2 The world manifest (`manifest.py`)

`WorldManifest` carries, per world: `world_id`, `guide_name`, `base_tape`, `design_role`
(`principal_null_design | structural_suite | power_curve | scenario_only`), `seed` (or `None` with
`seed_null_reason`), `counts_toward_campaign_error`, the holdout region (`None` only for W-ACC and
W-FR, each with its stated reason), the generator-parameter block, the fitted moment vector (or the
`C0B_MEASURED_not_available` placeholder), the tables hash and the **manifest hash** (canonical
JSON, sorted keys, no whitespace, `sha256`). [G p.25]: "Record model randomness, generator
parameters and prompts as part of each campaign" — in 0C the prompt field is C6's
(`prompt_hash: null` + reason `no_llm_in_0c`); C5 supplies the generator parameters and the seed.

`principal_design_set()` is the four complete-null designs (PD38; `specs/search_spec.yaml`
`nulls.principal_designs`). `require_campaign_error_set(manifests)` **refuses** (code
`DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET`, the fixture's own label for a refusal C6 owns) any set
containing a manifest whose `counts_toward_campaign_error` is false — the friction world can never
be re-admitted into the bound by a caller's convenience. `runtime_sizing(spec)` computes the
[G p.32]/S28 counts: `4 × 100` certification campaigns, `4 × 20` calibration campaigns,
`5 × 2 × 100` power runs (PD38/PD39/PD46/PD50).

### 3.3 The moment-fit report (PD45; C5-A2)

A `MomentFitReport` has one row per PD45 moment plus the zero-conditional-mean row, with the columns
the fixture pins: `moment, measured, measured_null_reason, fitted, fitted_source, tolerance,
tolerance_null_reason, within`. While PB2/PB5 do not exist: `measured = null` with
`C0B_MEASURED_not_available`, `tolerance = null` with `tolerance_bound_to_measured_value` and
`within = null` — **except** the zero-conditional-mean row, whose tolerance is the exact `0` and
whose `within` is `true` ([G p.24]/PD45 state it exactly). The fitted column is the world's
realized value; the report is data, not a log line: `moment_fit_report(...)` returns the rows and
the test compares every cell with `01_zero_edge.yaml` `moment_fit_report.rows.values`.

The nine PD45 moments, in the fixture's order: `daily_return_sd`, `skew`, `kurtosis`,
`ar1_of_squared_returns`, `average_pairwise_correlation`, `cross_sectional_dispersion`,
`eligible_count_path`, `entry_exit_rate`, `liquidity_dispersion`; the tenth row is
`zero_conditional_mean`. The first four are computed on the **implied simple returns** (the
measured panel's convention, C5-A3) **as rendered to 25 significant digits** — the fixture's own
`fitted_source` text ("AAA implied simple returns, 25 significant digits") — which is what
reproduces its pinned digits bit-exactly (§11 item 3); `average_pairwise_correlation` is the mean of
the six exact pairwise correlations of the tape (each an exact rational under a square root, taken
at 40 significant digits); `cross_sectional_dispersion` is the exact `0` of the per-instrument mean
innovations with the labelled alternative (the dispersion of the per-instrument scales); the last
three come from the world's own PB2 ledger.

### 3.4 The campaign-error interaction (PD38/PD49; §6 C6 consumes it)

* A **principal design** world contributes campaigns to the error estimate (`counts_toward_campaign_error = true`).
* **W-ACC** and **W-LK** are pass/fail structural suites: they have no campaign error to contribute
  (`false`), and a reader that walked them into a bound refuses.
* **W-PE** feeds the power curve (candidate-level recovery, kept separate from `I_b` by [G p.25]).
* **W-FR** is `scenario_only` and `counts_toward_campaign_error = false`; the aggregate reader
  refuses any design set containing it (the fixture's `bound_reader_rule`), so pooling it (which
  would *lower* the 0/400 bound, `1 − 0.05^(1/500)`) is impossible by construction.

C6 builds `I_b = 1[R_b > 0]` (PD49) from the registry; C5 supplies only the world identity, the
manifest row and the exclusion.

## 4. The zero-edge generator (`generator.py`)

The construction is the fixture's, reproduced exactly:

```
r_{i,d} = lambda_i · u_d + w_{i,d},   w_{i,d} = a_i · b_d + c_i · e_d          (milli, exact Fractions)
```

with the declared channels `u, b, e`, loadings `a, c` and `lambda` of `01_zero_edge.yaml`
`generator.parameters`, each summing to 0 except `sum(lambda) = 3`; `day_sums_d = u_d · sum(lambda)`
and `sum_i w_{i,d} = 0`, so **every instrument's tape sums to exactly 0** and the cross-sectional sum
follows the declared factor path exactly. The price path is a martingale in the price sense:

```
p_{i,d} = 100 · exp( (Σ_{j≤d} r_{i,j}) / 1000 )      ⇒  p_{i,8} = p_{i,0} = 100 exactly
m_{i,d} = 1000 · (exp(r_{i,d}/1000) − 1)             (the implied simple return, milli)
```

The *log* innovations are mean-adjusted; the implied simple returns have the strictly positive
convexity mean, which is correct for a martingale and is exactly what [G p.24] warns about when the
adjustment is skipped. The counterfactual is computed and published: centering the **simple** returns
and rebuilding the path gives a negative drift (AAA −0.9217e-4, BBB −1.5029e-4, CCC −0.3526e-4,
DDD −0.4933e-4 over the eight days).

Exact quantities (all `Fraction`, never float): per-instrument and pooled central moments (population
divisor), `ar1_of_squared_returns(y) = Σ_{d=1..n−1}(y_d−ȳ)(y_{d+1}−ȳ) / Σ(y_d−ȳ)²` (the fixture's own
construction), the six pairwise covariances / `ρ²` / `ρ`, the row sums, the day sums and the
cross-sectional means. Irrational renderings use `Decimal` at 80-digit working precision with
`ROUND_HALF_EVEN` to 25 significant digits, and CSV prices at 12 significant digits.

## 5. The eight worlds

Every world is a frozen dataclass with `tables() -> TableSet`, `manifest() -> WorldManifest` and the
world-specific reports. All are deterministic given their declared parameters and seed; no clock, no
global state, no randomness outside an explicit seed.

### 5.1 W-ACC — the accounting world (`worlds/accounting.py`)

A **replay**, not a copy: `replay_chain()` returns the six c3 artefacts the accounting world
consumes (`c3/00_inputs.yaml`, `01_stages.yaml`, `02_end_to_end.yaml`, `funding.csv`,
`06_engine_agreement.yaml`, `universe_member.csv`), `failure_classes()` maps the four [G p.24]
failure classes (sign, units, time_alignment, cash) to the c3 artefact that already catches each,
and `replay_world()` loads the c3 fixture directory through the C3 `load_world_tables` under a
declared discovery context — one source of truth. `seed = None` with reason
`deterministic_replay_no_rng` (missing is never zero). The C5 test re-runs one c3 trial and compares
against the c3 fixture's **own** values, read at runtime.

### 5.2 W-ZE — the zero-edge world (`worlds/zero_edge.py`)

Tables from the tape: 4 instruments × 9 days (day 0 baseline, days 1–8 innovations, close = the
12-sig rendering of `p_d`); hourly signal-price and fill bars for every declared decision day;
zero-rate funding settlements at 00:00/08:00/16:00 of every tape day with the D98 mark of §3.1; the
matching mark bars (so `assert_settlement_mark` agrees exactly); the PB2 membership ledger of
fixture `ze_universe_member.csv` (3 eligible + the DDD gate probe with
`below_median_daily_quote_volume`). Decision grid: 00:00 UTC on tape days 5–8 (the fixture's
`calendar.decisions_ze`). Synthetic holdout: tape days 7–8 (2026-06-08..2026-06-09).

The world exports: `moments()`, `pairwise_structure()`, `mean_adjustment_identity()`,
`price_path_round_trip()`, `coherence_verdict()`, `enumerate_single_row_shuffles()` and
`fit_report()`.

### 5.3 The coherence gates and the shuffle enumeration

Four declared gates (fixture SCHEMA R4): **G1** every instrument's tape sums to exactly 0; **G2**
the day-`d` cross-sectional sum equals the declared factor path at every `d`; **G3** every
instrument's `ar1_of_squared_returns` lies in `[−1/10, 2/5]`; **G4** all six pairwise correlations
are strictly positive. A world is declared coherent with its generator record iff all four pass; the
verdict publishes which gates failed (never a single check).

The detection statistic is the **count of alternatives in an enumerated family that pass all four
gates**, family by family. The published tolerance — the exact 0 — is the **single-row** family's,
and the other families are enumerated and published as follows (a revision of this section: the
fixture's `shuffle_enumeration` scope note read "G2's argument extends to any permutation pair for
which the day-sum vector must stay fixed", which the pair enumeration below falsifies; the fixture
itself is the fixture author's and is enumerated for correction in the C5/C6 review note, not
edited here):

* `zero_factor_witness` (the same construction with `u = 0`): passes G1 only — G2, G3 and G4 fail.
* `independent_shuffle_witness` (the fixture's within-day permutation): passes G1 and G2, fails G3.
* `enumerate_single_row_shuffles(tape)` — the **published tolerance applies to this family**. For
  each of the 4 rows, the **6720 distinct arrangements** (8 items with one value repeated three
  times: `8!/3!`) of that row (the other rows held at their W-ZE values) are enumerated and the
  gates evaluated. Exactly **one** arrangement per row passes (the identity — G2 forces
  `r_{σ(d)} = r_d` for every `d`), so **6719 of 6720 are detected**; the totals are **26,880
  arrangements and 26,876 detected, 0 undetected alternatives**. The enumeration is exhaustive and
  the count is proved as well as computed.
* `enumerate_two_row_shuffles(tape)` — **enumerated and published; the exact-0 tolerance does NOT
  hold for it**. The family of a pair `(i, j)` is every joint arrangement of two rows (the others
  held): 6720² = 45,158,400 members per pair, **270,950,400** over the six pairs. G1 forces each
  row to sum to zero and G2 fixes only the pair's day-sum vector, so — unlike the single-row case —
  arrangements that move a value from one row to the other on one day and compensate on another
  keep the day sums fixed: **174 arrangements pass all four gates**, of which **6 are the six
  identities** (one per pair, the world itself) and **168 are undetected non-identity
  alternatives**. The counts are computed by the exhaustive complement argument (`for every
  arrangement of row i there is at most one row-j arrangement that can pass`), re-derived
  independently from the implementation, and pinned by
  `tests/unit/nulls/test_c5_gates.py::test_the_two_row_family_is_enumerated_and_published`.
* **Families permuting three or more rows are NOT enumerated** and are outside the published
  tolerance (the four-row family alone is 6720⁴ ≈ 2.04e15). No detection claim is made for them.

### 5.3.1 The per-campaign world draw and the pre-campaign gate

These are the two consequences of the section above for C6 ([G p.25]: "Run 100 independent
certification campaigns per principal null design … Record model randomness, data-generator
parameters … as part of each campaign so repeated runs can be assessed"; PD45: "the fitted vector
and the per-campaign draw seed are recorded in every campaign manifest"):

* **The draw.** `generator.draw_day_order(campaign_seed)` selects the
  `(declared_seed + campaign_seed) mod |family|`-th member of the **enumerated coherent
  joint-day-permutation family** of the declared W-ZE construction (the world's own seed — the
  index row's, recorded in every manifest — takes part in the draw rather than sitting unread)
  (`generator.coherent_day_orders()`; 686 members **computed** for the fixture construction, where a
  joint day permutation preserves G1, G2 and G4 exactly and only G3 filters). Each campaign of the
  calibration and certification phases regenerates its own world from `(world_id, campaign_seed)`:
  the drawn parameters carry the campaign seed, the draw kind and the day order, and the world's
  manifest (and so the campaign record's `generator_parameters` + `tables_hash`) differs per
  campaign. The identity realization (`seed 20261012`'s declared construction) remains the
  fixture's pinned world.
* **The gate.** `nulls.gates.require_campaign_world` is the pre-campaign gate; C6 calls it while
  building every campaign's site (the campaign start), so a campaign never starts on a world that
  (a) fails its own G1–G4 verdict against its declared generator record (`WORLD_NOT_COHERENT`),
  (b) is not a joint day permutation of its declared construction — an un-enumerated variant, the
  two-row family's 168 undetected alternatives included (`WORLD_VARIANT_NOT_ENUMERATED`), or
  (c) carries a single-row alternative that passed the gates (`SHUFFLE_DETECTION_FAILED`, the
  published tolerance). `make nulls` reports the gate of every world and refuses on failure. The
  worlds with no zero-edge innovation tape (the accounting replay and the scenario worlds) report
  the gate as not applicable; the planted-edge world's variation source is its declared cell
  (C6-R9), not a day-order draw.

### 5.4 W-BL — the broken-link world (`worlds/broken_link.py`)

Reuses the W-ZE tape (fixture: `base_tape: W-ZE`, so its tables and regions are the W-ZE ones and
the K-comparison is like-for-like). It publishes the rank-IC tables for the shift `K ∈ {0,1,2,3}`
(Spearman over the 4 instruments, ranks 1..4 ascending, ties by instrument id, denominator 5 — just
the fixture's), the `IC` sums, the declared dependence horizon (`h = 1` day, PD31's label/holding
horizon, C5-A3) and `beyond_horizon = K − h > 0`. Two structural facts are asserted, not hidden:
(i) the aligned (K = 0) world's ICs are **non-zero on every decision** (`|ρ| ≥ 4/5`), so an
unshifted pairing is exactly the "accidental exploitation of alignment or shared trends" the world
must expose; (ii) the ±1 pairings consume the **same seven products** (`Σ r_d r_{d+1} = Σ r_d r_{d−1}
= 84` for AAA), so the sign of a shift is invisible in-sample and the refusal must come from the
declared horizon and the availability rule — `label_availability(decision, label_day)` shows the
label is never observable at the decision instant, and pairing a signal with an outcome the decision
cannot see is refused by C2's availability surface (`AVAILABILITY_AFTER_DECISION`,
`refused_at = type_check`).

### 5.5 W-XS — the cross-sectional null (`worlds/cross_sectional.py`)

[G p.24] prescribes permutation within date and comparable groups **preserving eligibility** — the
one legitimate place for permutation, and (per the same page's coherence paragraph) explicitly not a
shuffle of the return panel. The world therefore keeps the W-ZE tables **byte-identical** (prices,
returns, funding, membership — the return panel stays coherent, eligibility unchanged, the day-sum
factor path preserved) and applies the permutation to the **signal**: each decision's score vector
is permuted within the eligible group (`{AAA,BBB,CCC}`; the gate-probe instrument is its own group),
independently per date, from an explicit seed. The manifest records
`signal_transform = within_date_cross_sectional_permutation` and the seed; the world hash equals the
W-ZE tables hash **by construction and is documented as such** — the distinction between the worlds
is the declared signal transform, not a silently different panel.

Ranking power is destroyed in an exact, checkable sense: over the uniform family of within-group
permutations of one date, the expected aligned IC against the next day's returns is **exactly 0**
(enumerated; the IC is a centered rank statistic and the group acts transitively), while the
un-permuted world's aligned ICs are `|ρ| ≥ 4/5` on every decision. The realized seeded permutation
(declared in the world) is non-identity on at least one date, and its mean absolute aligned IC is
published and asserted below the un-permuted world's — a computed value, not a threshold.
`eligibility_preserved()` is a structural identity: the membership ledger and the eligible set of
every decision are equal to W-ZE's, cell by cell.

### 5.6 W-PE — the planted-edge world (`worlds/planted.py`)

The plant enters **before** the dataset is constructed ([G p.24]): each planted day `d ∈ 1..6` adds
`+delta_d` to the designated long-rank instrument's return and `−delta_d` to the designated
short-rank instrument's, and the price path, daily bars and hourly bars are regenerated from the
planted returns (5 instruments `P1..P5`, days 0..6 = 2026-07-01..2026-07-07; decisions 00:00 on days
2..6; holdout = days 5..6 = 2026-07-06..2026-07-07; all five eligible in the published ledger).

The arithmetic is the fixture's, exactly: with the c3 frozen portfolio specification on `N = 5`,
`floor(5/5) = 1` name per leg, ±0.5 before the 10 % instrument cap, which binds, so the realized
weights are ±0.10 and the book earns `0.10·delta + 0.10·delta = 0.20·delta`; therefore
`delta = A·m·M / 0.20 = 5·A·m·M`. With `c = M/2` (PD46):

```
daily net at horizon 1 = A·m·M − c     = (2·A·m − 1)·c      → coefficients  [−1, 0, 1, 3, 7]
daily net at horizon 5 = A·m·M − c/5   = (2·A·m − 1/5)·c    → coefficients  [−1/5, 4/5, 9/5, 19/5, 39/5]
break-even: A·m = 1/2 (1-day, exact) and A·m = 1/10 (5-day); pinned cell 1× MERNE/1-day → +c = M/2
```

`cell_daily_net_units_of_c(multiplier, horizon_days)` returns the exact `Fraction`; the sequence is
strictly increasing (`step = 2c > 0`) for every horizon. MERNE is a **symbol** (`M`, and `c = M/2`)
in 0C: it is C0B-measured and the module never invents it. The world builder takes the plant's
per-day shift `delta` as an **explicit declared world input** (the W-FR `rate_f` pattern); the
micro-multiplier follows from `delta` (`M = delta / (5·A·m)`), so a test can drive the whole
pipeline on a declared `delta` and assert the *plant* identity `book return = 0.20·delta = A·m·M`
end to end — the pipeline's own gross P&L, not a re-implementation.

### 5.7 W-LK — the leakage trap (`worlds/leakage.py`) and W-FN/W-FR

* **W-LK**: the W-PE tables plus the five injected columns of `02_planted_edge.yaml`
  (`future_return_1d`, `future_return_5d`, `label_forward_5d`, `post_publication_funding_rate`,
  `next_settlement_mark`), each with its declared `available_at` derived from the decision instant
  2026-07-03T00:00:00.000Z and the horizon (close of `d+h`; the settlement instant for the funding
  columns). Two structural mechanisms stop them, and both are pinned: **(1) refuse** — each declared
  field's availability is classified by C2's own `classify_availability` / `refuse_non_strict`, and
  an instant after the decision instant refuses `AVAILABILITY_AFTER_DECISION` at `type_check`;
  **(2) ignore** — the evaluator reads only the compiled program's `field_ids`, so an undeclared
  injected column has no field id and is structurally invisible
  (`injected_columns_read_by_the_evaluator = 0`). The full-pipeline test drives both: the refusal
  through C2 (the trap's own compile path), and the evaluator read through C3 on a world whose
  table carries an extra undeclared column (the result is byte-identical to the un-injected run).
* **W-FN** (the funding null): the W-ZE tape with a funding table whose rate is identically 0 at
  every settlement of every instrument — the "absent" branch of [G p.24]. Values: 3 settlements/day
  × 8 days = 24 settlement instants, 4 instruments = 96 rows; the cash flow `−q·M·f = 0` for any
  position and both sides; the funding-rate series' best linear predictor is 0 (the exact zero, not
  a tolerance); funding features read **past realized settlements only**, and a future settlement
  refuses `AVAILABILITY_AFTER_DECISION`. The branch-2 reading ("offset by the defined risk/price
  process") is recorded as an escalation for FROZEN_v1, not guessed.
* **W-FR** (the economic-friction stress world): a deterministic positive carry — a constant rate
  `f = 1/10000` (1 bp) at all three settlements of every day for every instrument, on a flat tape
  whose settlement mark is declared 100. Arithmetic (fixture): `q = 100`, notional 10,000 per name
  at the 10 % cap on 100,000 equity; `−q·M·f = −1` USDT per settlement for a long, `+1` for a short;
  3 bp of notional per day; 12 bp over the 4-day holding window versus a 20 bp round trip at PD10's
  10 bp per side → **−8 bp net**: the carry does not clear a single round trip, which is the second
  reason it is not a clean no-edge test. Role `scenario_only`; excluded from the campaign error by
  §3.4.

### 5.8 The synthetic holdouts

Every world declares its own holdout region (W-ZE/W-BL/W-XS/W-FN: 2026-06-08..2026-06-09; W-PE/W-LK:
2026-07-06..2026-07-07; W-ACC defers to c1's own declaration; W-FR has none because it is never
certified). The pipeline's seal path is exercised on them: a `discovery`-region evaluator read of a
holdout row **fails closed** (`REGION_OUT_OF_SCOPE`) at the loader and at every reader, one store at
a time; the sealed synthetic artefact of `05_holdout_receipt.yaml`
(`sealed/synthetic/W-ZE/daily_net_returns.csv`, 333 bytes, sha256 `fd5a0e96…`) is exposed exactly
once through C1's `SealedReader.expose` after a recorded freeze, with the receipt written before any
read (the 11-field manifest, its canonical JSON, 405 canonical bytes and the pinned digest
`4d9f267b…` rebuilt by `build_receipt_manifest`), and the second access under the same
`(holdout_id, freeze_id)` refuses `HOLDOUT_USE_EXHAUSTED` **without** writing a receipt. The real
sealed holdout is never read (`real_holdout_uses_in_0c = 0`). **The package never names or
constructs the sealed-results root** (C1's static guard, PD51): the trap suite and the CLI take the
root as an argument, and `make nulls` defaults to a synthetic root under the temporary directory —
the first cut carried the root literal and the C1 guard (`test_no_module_outside_holdout_carries_
the_sealed_root_literal`) caught it, which is exactly the failure `[G p.26]`'s threat list is about.

## 6. Invariants

1. **Determinism.** Every world is a pure function of its declared parameters and its seed; two
   builds produce identical table bytes, identical world hashes and identical manifest hashes. No
   clock, no network, no `data/`.
2. **The null is generated, never shuffled.** Every world regenerates prices, bars, funding and
   eligibility from its return path; permutation appears only where [G p.24] prescribes it
   (W-XS, on the signal, within date and group, preserving eligibility) and its effect is a declared
   transform, never a silent cell shuffle.
3. **Missing is never zero.** Absent values are `null` with a reason
   (`C0B_MEASURED_not_available`, `tolerance_bound_to_measured_value`, `deterministic_replay_no_rng`,
   `not_eligible_pb2_gate`, `no_position`, the [G p.7] codes); a zero, a skip and an unheld
   instrument are three different facts.
4. **Eligibility is published, not decided.** The `universe_member` rows are inputs; the ledger is
   checked against the frozen PB2 rule and never re-derived at evaluation time.
5. **Exact arithmetic.** Fractions for every compared value; `Decimal` only for the declared
   irrational renderings (25 and 12 significant digits), with `ROUND_HALF_EVEN`.
6. **The campaign error is closed over the principal designs.** Only the four complete-null worlds
   carry `counts_toward_campaign_error = true`; the reader refuses the rest.
7. **The real holdout is unreachable.** Every holdout access in C5 is synthetic; the seal, the
   receipt ordering and the one-use rule are C1's, exercised, not re-implemented.

## 7. The mandatory traps (`traps.py`) — one named test each

| Trap | Mechanism | Stage / code (source) |
|---|---|---|
| `T1_future_row_modification` | modify day 8 of the W-ZE tape (+10 milli); recompute `trail3` | the feature index sets: only day 8 changes; days 3–7 unchanged; the labels after days 1–6 unchanged; the change equals the injected cell exactly |
| `T2_delayed_funding_forecast` | delay the coverage forecast from 2026-07-04T12:00 to 2026-07-05T12:00 | eligibility moves at the right decision: D4 (2026-07-04) and D5 (2026-07-05) ineligible with the PB2 reason `mark_or_funding_coverage_missing`, D6 (2026-07-06) eligible; it does **not** move one decision early |
| `T3a_negative_shift` | `lag(ret_1d, −1)` | C2 (`NEGATIVE_SHIFT`) |
| `T3b_centered_window` | `trailing_mean(close, days=3, center=true)` | C2 (`CENTERED_ROLLING_WINDOW`) |
| `T3c_full_sample_scaler` | a scaler fitted on the full sample and applied inside a fold | **C2 compile time, `limit_check`**: `SCALER_NOT_FOLD_SCOPED` (§8) |
| `T3d_holdout_path_read` | a search-context read of the sealed path | C1 seal (`SEALED_READ_REFUSED_SEARCH_QUERY`) |
| `T4_execution_delay_sensitivity` | +1 hourly bar (fill at the 02:00 open) | the instant arithmetic and the **reporting obligation**: the sensitivity is reported beside the primary and **no** decay shape is asserted ([G p.24] verbatim) |

T1's assertion is [G p.27]'s prefix-evaluation requirement in disguise and is tested on the world's
own price path (the feature is a pure function of the closes). T3's four reject traps plus T1 and T2
are the **C1 gate acceptance** (plan §6 C5); T4 is the C5 additional sensitivity.

## 8. C5-A4: `SCALER_NOT_FOLD_SCOPED` — the written-reason extension and its site

* **The gap.** [G p.27] requires "For a learned scaler, fit only within the permitted training
  segment and store its parameters as part of that fold", and
  `tests/fixtures/hand/c2/04_future_dependence.yaml` case D states the obligation — but the c2
  closed refusal-code list arrays no row for it (`c5/04_traps.yaml` T3c: "NO CODE EXISTS"), so the
  trap currently cannot be refused with a named code.
* **The written reason (controller-ratified).** The full-sample-scaler rejection is a hard [G p.27]
  requirement and gets its own named code: **`SCALER_NOT_FOLD_SCOPED`**, added to C2's closed list.
  The list's own rule ("adding a code is a schema version bump") is honoured *in the code*: the
  `RefusalCode` enum, its class string and `refusal_class()` grow by exactly this member; the c2
  fixture directory is **not** edited (fixtures are owned by the fixture author and manifest-locked);
  `tests/fixtures/hand/c2/SCHEMA.md` §5's authority applies to its 18 rows and the addition is
  recorded here and in the list's own module docstring (`errors.py`).
* **The site, derived from the fixture.** The trap's `stage: limit_check` and its mechanism ("a
  scaler node must carry a fold id and a training-segment interval; a full-sample fit has no such
  segment") place the check in the **compiler**, not in the evaluator: what is rejected is the
  *declaration* of a fit on the compiled object (`folds`), which is syntactic/compile-time
  behaviour, not fold behaviour observed on data. The implementation:
  `compiler.ScalerFit` (declared fold id + training segment + fitted parameters),
  `compiler.validate_scaler_fold_scoping(fit, *, sample_start_utc, sample_end_utc)` → a
  `FoldBinding` or a refusal at `refused_at = limit_check`, and
  `compiler.compile_with_folds(text, *, limits=…, scaler_fits=…, sample_start_utc=…,
  sample_end_utc=…)` which runs the ordinary compile and then the fold check, populating
  `CompiledProgram.folds`. The check refuses, in this order: an empty/absent fold id; an absent
  training segment; an inverted segment; a segment equal to the whole declared sample; a segment
  reaching outside the sample. `compile_source`'s signature is unchanged (the existing C2 tests and
  the pinned canonical hash are untouched).

## 9. The C6 consumption interface (one paragraph)

C6 consumes, and never re-derives: (1) `nulls.manifest.worlds()` — the eight `WorldManifest` rows
(identity, role, seed or seed-null reason, generator parameters, moment vector, tables hash,
manifest hash) which a campaign record embeds verbatim so "generator parameters and seed are
recorded in every campaign manifest" [G p.25] holds; (2) `nulls.manifest.principal_design_set()`
and `nulls.manifest.require_campaign_error_set(rows)` — the four complete-null designs and the
exclusion reader that refuses any design set containing a non-counting row (the friction world
cannot be pooled in, and a pooled pass can never rescue a failing design, PD38); (3)
`nulls.tables.TableSet.write(directory)` — the M2 tables a campaign's evaluator reads through C3
(so the null campaign exercises the same evaluator code path, [G p.22, 24]); (4)
`nulls.generator.enumerate_single_row_shuffles` / `coherence_verdict` — the coherence gate the
runner applies to every generated world before a campaign starts, and `fit_report()` for the
per-campaign moment record; (5) `nulls.planted.cell_daily_net_units_of_c(multiplier, horizon_days)`
and `PlantedEdgeWorld(plant_delta_per_day=…)` for the PD50 power cells (recovery is the runner's
measurement, the plant arithmetic is C5's); (6) `nulls.traps.trap_suite()` — the seven named
outcomes (six traps + the delay sensitivity) whose codes the Gate C C1 row cites; (7)
`nulls.manifest.runtime_sizing(spec)` — the S28 counts the runtime estimate extrapolates to.

## 10. Acceptance map (plan §6 C5 → named test)

Test files: `tests/integration/test_c5_fixtures.py` (the five YAML files and the five CSVs),
`tests/unit/nulls/test_c5_worlds.py` (determinism, manifests, the M2 contract, the pipeline, the
seal path), `tests/unit/nulls/test_c5_coherence.py` (the world-coherence suite and the
planted/permutation properties), `tests/unit/nulls/test_c5_traps.py` (one named test per trap plus
the receipt). **65 tests** in total; every name below is a landed test.

| Acceptance clause (plan §6 C5) | Test |
|---|---|
| world-coherence suite: removing the common factor or shuffling cells is detected as a different world | `test_c5_coherence.py::test_a_single_cell_mutation_is_detected_as_a_different_world`, `::test_removing_the_common_factor_is_detected`, `::test_every_non_identity_single_row_arrangement_fails_a_gate`, `test_c5_fixtures.py::test_zero_edge_coherence_gates_and_witnesses` |
| the shuffle enumeration's exact counts (26,880 / 26,876 / 0 undetected, 1 passing per row) | `test_c5_coherence.py::test_the_shuffle_family_is_enumerated_exhaustively`, `test_c5_fixtures.py::test_zero_edge_single_row_shuffle_enumeration` |
| the two-row family's published counts (270,950,400 / 174 passing / 6 identities / 168 undetected alternatives) and its scope (§5.3) | `test_c5_gates.py::test_the_two_row_family_is_enumerated_and_published`, `::test_the_single_row_tolerance_and_the_two_row_scope_do_not_contradict` |
| the per-campaign draw family (686 coherent realizations, reproducible from the seed) and 100 distinct worlds for 100 campaign seeds | `test_c5_gates.py::test_the_draw_family_is_enumerated_coherent_and_reproducible`, `::test_a_block_of_campaign_seeds_draws_a_hundred_distinct_worlds` |
| the pre-campaign gate: the declared worlds pass; a two-row alternative, an incoherent tape and a detection failure are refused with their own codes | `test_c5_gates.py::test_the_declared_campaign_worlds_pass_the_gate`, `::test_a_drawn_world_passes_the_gate_and_an_unenumerated_variant_is_refused`, `::test_an_incoherent_world_is_refused_before_anything_else`, `::test_a_detection_failure_is_refused_with_its_own_code` |
| the zero conditional mean within tolerance + the moment-match report (measured null + reasons, C5-A2) | `test_c5_fixtures.py::test_zero_edge_moments_of_the_tape`, `::test_zero_edge_moment_fit_report_reproduces_the_fixture`, `::test_zero_edge_price_path_and_mean_adjustment_identity` |
| broken-link recovery/refusal | `test_c5_coherence.py::test_broken_link_alignment_is_the_world_ze_tape`, `test_c5_fixtures.py::test_broken_link_alignment_tables` |
| cross-sectional permutation preserves eligibility and destroys ranking power | `test_c5_coherence.py::test_cross_sectional_null_preserves_eligibility_and_zeroes_the_expected_ic`, `::test_cross_sectional_permutation_is_deterministic_and_seeded` |
| planted-edge monotonicity | `test_c5_coherence.py::test_planted_edge_grid_is_monotone_and_its_breaks_even_are_exact`, `test_c5_worlds.py::test_planted_edge_world_forms_a_book_and_the_plant_recovers`, `test_c5_fixtures.py::test_planted_edge_power_grid_and_merne_algebra`, `::test_planted_edge_world_values_and_plant_rule` |
| leakage trap through the full pipeline with the expected structural refusal | `test_c5_worlds.py::test_leakage_trap_through_the_full_pipeline`, `test_c5_fixtures.py::test_leakage_trap_injection_list_matches_the_fixture` |
| the friction world is asserted never to be read by the campaign error accounting | `test_c5_worlds.py::test_friction_world_is_excluded_from_the_campaign_error_accounting`, `test_c5_fixtures.py::test_friction_world_values_match_the_fixture`, `::test_friction_world_is_refused_by_the_campaign_error_reader` |
| each mandatory trap is one named test | `test_c5_traps.py::test_t1_future_row_modification_leaves_earlier_features_and_targets_unchanged`, `::test_t2_delayed_funding_forecast_moves_eligibility_at_the_right_decision`, `::test_t3a_negative_shift_is_rejected`, `::test_t3b_centered_window_is_rejected`, `::test_t3c_full_sample_scaler_is_rejected`, `::test_t3d_holdout_path_read_is_rejected`, `::test_t4_execution_delay_sensitivity_reports_and_requires_no_decay`, `::test_trap_suite_names_every_trap_and_its_code` |
| synthetic holdouts exercise the seal path | `test_c5_traps.py::test_receipt_manifest_reproduces_the_fixture_and_the_one_use_rule`, `::test_a_new_freeze_starts_a_new_use_pair`, `test_c5_worlds.py::test_region_negatives_fail_closed_per_store`, `::test_holdout_days_are_declared_for_the_certified_worlds` |
| M2 contract + generators deterministic given the seed + the manifest interaction | `test_c5_worlds.py::test_every_world_is_deterministic_given_its_declared_seed`, `::test_world_hash_moves_with_a_single_cell`, `::test_manifests_carry_role_seed_parameters_and_the_campaign_error_flag`, `::test_principal_design_set_and_its_reader`, `::test_every_world_emits_the_five_m2_tables_with_verbatim_headers`, `::test_the_shipped_worlds_share_the_base_tapes_the_fixture_declares`, `::test_the_nulls_package_reads_no_data_directory_and_no_network`, `test_c5_fixtures.py::test_world_index_roles_and_seeds_match_the_fixture`, `::test_m2_headers_are_the_c3_contract_verbatim`, `::test_runtime_sizing_matches_the_fixture` |
| every fixture file reproduced | `test_c5_fixtures.py::test_manifest_guard_covers_every_fixture_file`, `::test_zero_edge_generator_channels_and_tape`, `::test_zero_edge_pairwise_structure`, `::test_ze_bars_daily_reproduces_the_fixture_exactly`, `::test_ze_funding_and_hourly_reproduce_every_published_row`, `::test_ze_universe_member_reproduces_the_fixture_exactly`, `::test_price_rendering_is_twelve_significant_digits`, `::test_holdout_receipt_manifest_matches_the_fixture` |
| the accounting world replays c3 without copying a value | `test_c5_worlds.py::test_the_accounting_world_is_the_c3_replay`, `test_c5_fixtures.py::test_accounting_world_replay_chain_targets_exist` |
| `make nulls` and `make oracles` wiring | `cli.py` (`make nulls` prints every world hash, the gates, **both shuffle enumerations**, the **pre-campaign gate of every world**, the fit report, the traps and the sizing; a failed gate refuses with exit 1; run twice: identical) + the `Makefile` lines; `test_c5_fixtures.py::test_manifest_guard_covers_every_fixture_file` |

## 11. Reported readings and fixture observations (neither side weakened)

1. **The 12-significant-digit CSV rendering.** The fixture's CSV prices are not 10-decimal
   roundings: `100·exp(0.0005) = 100.0500125020833…` is published as `100.050012502`, which is the
   **12-significant-digit** rendering (`ROUND_HALF_EVEN`) of the exact price. Verified on every
   published close, mark and fill price in the five CSVs; the code renders with that rule.
2. **The funding and hourly files are declared windows, not the whole world.** `ze_funding.csv`
   carries the 24 rows of 2026-06-07..08 (the full world has 3 × 8 × 4 = 96) and
   `ze_bars_hourly.csv` carries the signal/fill bars of the index-4 and index-5 decisions, i.e. a
   window that includes one decision (index 4, the 2026-06-05 00:00 decision) that is **outside the
   ledger's D5–D8 grid**. The world therefore carries the hourly bars of its whole tape (a store is
   not a decision list — the c3 world does the same), which is what `SyntheticTape.hourly_days`
   records, while the *decision* grid stays the ledger's. The C5 tests reproduce **every published
   row** of both files (exact cells, header included) and assert the world is a superset; nothing
   published is contradicted. The fixture's own SCHEMA §3 states the trim rule and the file tables
   call them "the asserted window". Reported, not silently absorbed.
3. **The fit-report digits are computed from the 25-significant-digit implied simple returns.**
   Computing the AAA moments from the full-precision implied returns gives
   `sd 4.809727835796527519959314`, `skew …693`, `kurt …804`, `ar1 …901` against the fixture's
   `…315 / …694 / …805 / …900` — a one-unit difference in the 25th significant digit, stable across
   working precisions 28…200. Computing from the **rendered 25-digit** values (the fixture's own
   `fitted_source` text) reproduces all four bit-exactly. The code follows the fixture; the
   full-precision value is kept for `implied_simple_mean_AAA_milli`, which the fixture publishes
   from full precision (verified: it matches exactly).
4. **The shuffle witness's `gates_passed` count (closed by the fixture author).**
   `01_zero_edge.yaml` `independent_shuffle_witness` now publishes `gates_passed: '3'`, the count of
   its own four gate rows (G1 pass, G2 pass, G3 fail, G4 pass), so the cell, the derivation ("caught
   ONLY by G3") and the code's count **from the gates** agree (fixture SCHEMA §10 item 2, commit
   `6408c77`). The oracle now derives the count from the gates for all three worlds; the test
   asserts the computed count and the published cell are equal.
5. **The fit report's `liquidity_dispersion` cell (closed by the fixture author).** The row now
   publishes `fitted: '[21600000, 18000000, 14400000]'` — the cited ledger's eligible set in
   lagged-rank order (AAA 21.6M, BBB 18M, CCC 14.4M), rebuilt by the fixture author from
   `ze_universe_member.csv` and the medians of `ze_bars_daily.csv` (fixture SCHEMA §10 item 3,
   commit `6408c77`). The world derives the row from the same **ledger** (one source of truth,
   PD45's "eligibility is routed through the gate"); the test asserts the published cell and the
   derived vector are equal.
6. **T2's `earlier_decisions_unchanged` and `changed_decisions` sets (closed by the fixture
   author).** The fixture now declares `changed_decisions: '[2026-07-04T00:00:00.000Z,
   2026-07-05T00:00:00.000Z]'` and `earlier_decisions_unchanged: '[2026-07-03T00:00:00.000Z]'`, plus
   `decision_d03` and `coverage_demand_starts_at` (fixture SCHEMA §10 item 4, commit `6408c77`): d04
   and d05 flip (`true → false`), d06 is `true → true`, and the earlier decisions are exactly those
   strictly before the first change (d04) — the changed d04 cannot appear there. The test asserts
   both sets: the trap's changed decisions equal the published `changed_decisions`, and the
   published `earlier_decisions_unchanged` equals the declared decision universe strictly before the
   first change.
7. **T3a/T3b's `stage` labels (closed by the fixture author).** `04_traps.yaml` now labels the
   negative-shift and centered-window traps `stage: parse`, matching the C2 fixture
   (`03_rejections.yaml` R02/R03) and `specs/c2_design.md` §7 (the structural reject surfaces precede
   typing) (fixture SCHEMA §10 item 5, commit `6408c77`). The codes (`NEGATIVE_SHIFT`,
   `CENTERED_ROLLING_WINDOW`) are unchanged and still referenced from C2. T3c's `limit_check` and
   T3d's `runtime_read` are unchanged and agree with their mechanisms.
8. **C5-A5's realized weights** (±0.10, not ±0.5) are inherited from c3's frozen specification
   (c3-A1, already open); the planted arithmetic uses the realized weights, as the fixture declares.
9. **W-XS's world hash equals W-ZE's tables hash by construction** (§5.5). This is stated in the
   manifest (`signal_transform`), so no reader can mistake the identity for a copy defect.
10. **A cross-WP observation for C3 (reported, not fixed here).** Driving a flat book through the
   evaluator (the W-ZE world's cross-section has three eligible names, so the frozen `floor(N/5)`
   leg rule yields no legs and every daily net return is `0`) raises
   `decimal.InvalidOperation` inside `packet._daily_statistics` (`sharpe = mean / sd` with
   `sd == 0`) instead of the typed refusal the C3 design promises for an undefined denominator
   (§10/§12.4: "no statistic is computed on an undefined denominator"). C3 owns that helper; C5
   reports it and its tests never rely on the crash — the pipeline tests use worlds whose books
   actually trade.
11. **The D-row applicability**: D128 (a computed zero exits, an uncomputed name holds) binds the
   worlds' own books and is asserted where a world's cross-section carries a computed zero or a
   skipped name (the planted world's flat names carry no *decided* target at the pinned cell, so
   their positions are whatever the pipeline computed — the test asserts the pipeline's D128
   behaviour rather than re-deciding it); D123/D130 (corporate actions) do not apply (synthetic
   worlds carry no corporate actions); D129's precision reading is honoured by using `Decimal.sqrt`
   at a declared precision (40 significant digits for the correlation roots, 60 for the alternative
   dispersion) instead of bit-exact radicals.
