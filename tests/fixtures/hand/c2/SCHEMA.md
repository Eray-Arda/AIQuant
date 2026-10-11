# C2 hand-fixture schema — the 0C DSL: typed grammar and compiler

`schema_version: 1`. Status: **fixtures authored by the independent fixture author (`quant-fixture-author`, [G p.34] role table); every reading below marked `needs ratification` is the author's stated reading of an under-specified point and must be ratified by the builder's review before code freezes.**

Purpose: a builder, tester or reviewer can read every expected value in this directory, recheck it with a calculator, and know exactly which rule produced it — without reading any production code, and without guessing.

## 1. Source of truth

| Authority | What it fixes here |
|---|---|
| [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`, **physical pages 26 and 27** (footer marker "N / 39") | the typed-grammar paragraph, the field list, the operator list, the reject list, the example DSL, the future-dependence paragraph, the compilation-output paragraph and the reference-library obligation; the canonicalisation sentence ("normalize commutative operations where safe and resolve constants/units") is on physical page 26 |
| `docs/plan_phase0c.md` §6.0 (rows S24–S26, S28), **§6 C2**, §7 | the frozen operator set including the comparison/Boolean operators and the strategy-block keys, the limits, the acceptance list, the fixture-layer obligations |
| `specs/search_spec.yaml` `search.*`, `certification.*`, `dsl_limits` (PD43), `missing_score` (PD44) | `expression_depth_max: 4`, `tunable_parameters_max: 2`, `hypotheses_max: 20`, `unique_evaluations_max: 1000`, the window grid `{1,2,3,5,7,10,14,21,30,60,90,180,365}` completed days, the missing-score rule |
| `docs/search_protocol.md` | the region-scoping and missing-data framing C2's nodes inherit |
| 0B frozen conventions cited where C2 touches them | PD3 (complete feature windows), PD5 (deterministic tie-break), PD6/D86 (bar availability, strict `close_time < t`), PD19 (funding settlements strictly before the decision), PD20/D83 (the one-hour execution delay), PD22 (warm-up skips), PD23 (usable daily bar), PB2 §2.7 (the `universe_member` ledger) |

`[O]` (the original report) is not used. No number in this directory is invented: every one is either derived from the fixture's own inputs by the arithmetic shown in its `derivations` entry, or is a frozen value quoted with its source.

## 2. Files

| file | shows |
|---|---|
| `01_reference_library.yaml` | the input panel (5 decisions × 3 instruments) and 19 worked expressions covering every operator of the frozen set, each with the expected output array, its reason codes and a per-cell derivation. Plus a strategy block exercising all six `[G p.27]` block keys. |
| `02_example_dsl.yaml` | the `[G p.27]` example DSL transcribed character for character, its canonical form and hash, and the validation report (depth 3, max lookback 30 days, 1 parameter, both windows on the grid). |
| `03_rejections.yaml` | 12 refusal rows covering 12 distinct codes: the `[G p.27]` reject list, the three `[G p.35]` limits, the cross-sectional universe rule, and the plan's calendar-duration-versus-row-count rejection. |
| `04_future_dependence.yaml` | prefix-vs-full equality, later-listed-asset invariance, injected extremes after the decision, and the learned-scaler fold obligation (stated, not arrayed). |
| `05_typing.yaml` | the six-type set, rules T1–T8, and one row for each of the 21 ordered type pairs with its pass case and its typed refusal. |
| `06_availability.yaml` | every field's `available_at` rule as expected rows, the panel's per-decision availability table, and two availability refusals. |
| `verify_oracle.py` | independent re-derivation of everything above: stdlib + PyYAML + `fractions`/`decimal` only, imports no project code, exits non-zero on any disagreement. |
| `MANIFEST.sha256` | SHA-256 of every file in this directory except the manifest itself. |

Run: `python3 tests/fixtures/hand/c2/verify_oracle.py` (exit 0 = ALL AGREE) and, inside this directory, `sha256sum -c MANIFEST.sha256`.

`make oracles` wiring for `c2/` is **not** added by this work package: the C2 fixture brief reserves `Makefile` for the orchestrator. `docs/plan_phase0c.md` §8 anticipates the `c*/` manifest and oracle lines when the first 0C fixtures land; this directory is ready for them.

## 3. Encoding rules

- UTF-8 YAML, safe subset. Dates and instants are quoted strings; no loader builds date objects.
- **Arrays.** A shape `5 × 3` array is indexed `[decision][asset]`, decisions `t0..t4` in order and assets `[A, B, C]` in listing order. Order is significant.
- **Numbers.** An integral value is a quoted integer string (`"105"`). A non-integral rational is its **exact reduced fraction** as a string (`"315/2"`, `"-1/3"`). Compare on the fraction, never on a float.
  An irrational cell is a mapping: `{exact_square, decimal, decimal_is_exact: false, decimal_significant_digits: 25}` — `exact_square` is the exact rational whose square root is the value (for a trailing std this is the exact variance, so a calculator can recheck it), and `decimal` is the square root to 25 significant digits computed with Python `decimal` at context precision 40 and `ROUND_HALF_EVEN`. A signed irrational adds `sign: positive | negative`.
- **Booleans** are `true`/`false`. **Missing** is `null`, and the parallel `expected_reason_codes` array carries the reason at the same index. Missing is never zero.
- **Derivations.** Every expected value array is accompanied by a `derivations` array of the same shape whose entry is the arithmetic step by step, with `[bracketed]` labels naming the earlier quantity each number came from. The oracle asserts that every non-null expected value sits at an index with a non-empty derivation.
- **Reason codes.** `pre_listing`, `no_trade`, `outage`, `late_publication`, `schema_error`, `terminated`, `unknown` are the [G p.7] missing-data codes. Two further markers are **not** missing-data codes and are named separately (`not_in_eligible_universe`, `division_by_zero`) — see reading R17 and ambiguity C2-A3.
- Every file's expected values depend on the readings in section 7. A test built on these fixtures proves conformance to those readings; it does not by itself prove the readings.

## 4. Canonicalisation rules (CR1–CR9)

Reading of [G p.26]: *"Canonicalization should normalize commutative operations where safe and resolve constants/units."* The rules are the author's reading (`needs ratification`, ambiguity C2-A5; **CR3's operator list and associativity flattening are controller-ratified** — commit `5d1bff5`, section 10) and are the ones applied in `02_example_dsl.yaml`.

| Rule | Content |
|---|---|
| CR1 | Declared aliases are resolved before canonicalisation (`momentum` → `delta`). |
| CR2 | Named arguments follow positional arguments and are sorted by argument name, byte order. |
| CR3 | As controller-ratified at the C2 fixer landing (commit `5d1bff5`, review finding 7, D124 lineage — section 10), per [G p.26] *"normalize commutative operations where safe"*: commutativity normalisation is extended to **`*`**, and associativity is flattened for **`AND`/`OR`/`+`/`*`** — the operands of a chain of nested same-operator nodes are collected across the nesting (parentheses do not survive), sorted by their own canonical string (byte order), rebuilt left-nested binary and then folded (CR4): **flatten → sort → left-nest → fold**. Non-commutative operators (`-`, `/`) preserve source order. The fixture's pinned examples are unaffected (verified): the only commutative node they pin is a two-operand `AND` (sorted already), no fixture pins a canonical `*` node or a nested commutative chain, and `verify_oracle.py` — which canonicalises with the pre-extension rule — still agrees. |
| CR4 | Constant folding: literal arithmetic between literals collapses to one literal. Tunable parameters are **not** folded — they are symbols bound in the declared parameter table and are part of the trial identity ([G p.26]). |
| CR5 | Unit resolution: every window argument is written with its resolved unit (`days=30` → `days=30d`, completed days); every field reference is written with its declared id; numeric literals are unit-polymorphic (T7). |
| CR6 | Spacing: no space before `(`, `", "` between arguments, `" < "`, `" <= "`, `" > "`, `" >= "`, `" == "`, `" AND "`, `" OR "`, `"NOT "` elsewhere. |
| CR7 | A strategy block emits its keys in the fixed canonical order `strategy, score, mask, portfolio, gross_limit, decision, execution` (the [G p.27] example's own order). Absent keys are omitted, never defaulted. |
| CR8 | Every cross-sectional node carries an explicit `universe=` argument in the canonical form (see reading R11). |
| CR9 | `canonical_hash = "sha256:" + sha256(canonical_text)` where `canonical_text` is the canonical lines joined with `LF`, UTF-8, **no trailing newline**. |

## 5. Closed refusal-code list

Every refusal carries exactly one code. The list is closed; adding a code is a schema version bump.

| Code | Class | Authority |
|---|---|---|
| `INVALID_ARITHMETIC_UNIT_MISMATCH` | arithmetic between incompatible units | [G p.27] |
| `NEGATIVE_SHIFT` | a shift that reads the future | [G p.27] |
| `CENTERED_ROLLING_WINDOW` | a window centred on the decision | [G p.27] |
| `UNRESTRICTED_CODE_EXECUTION` | host-language constructs | [G p.27] |
| `FILESYSTEM_OR_NETWORK_ACCESS` | filesystem or network surfaces | [G p.27] |
| `FUTURE_DEPENDENT_JOIN` | a forward / as-of-next join | [G p.27] |
| `EXPRESSION_DEPTH_EXCEEDED` | depth > 4 | [G p.27], [G p.35] |
| `WINDOW_NOT_ON_GRID` | a window off the PD43 grid | [G p.27], PD43 |
| `TOO_MANY_TUNABLE_PARAMETERS` | more than 2 declared parameters | [G p.27], [G p.35] |
| `MISSING_CROSS_SECTIONAL_UNIVERSE` | no universe binding in scope | [G p.27] |
| `CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE` | a universe that is not the time-specific eligible set | [G p.27] |
| `WINDOW_UNIT_NOT_EXPLICIT` | calendar duration would silently become a row count | [G p.27], plan §6 C2 |
| `AVAILABILITY_AFTER_DECISION` | a field observable only after the decision instant | [G p.27], PD6/D86 |
| `AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION` | a field observable exactly at the decision instant | PD6/D86, PD19 |
| `TYPE_INCOMPATIBLE_ADDITIVE` | `+`/`-` across types, or arithmetic on a mask: a mask operand to a binary arithmetic operator (`+`, `-`, `*`, `/`) or to `delta`/`trailing_mean`/`trailing_sd` refuses; `lag`/`clip` keep the mask type (ratified T8 read — section 10) | [G p.27], rules T2/T8 |
| `TYPE_INCOMPATIBLE_COMPARISON` | a comparison across types | [G p.27], rule T4 |
| `TYPE_SQUARED_UNIT_NOT_IN_SET` | `*` of two same-type numerics | [G p.27], rule T3 |
| `TYPE_REQUIRES_BOOLEAN_MASK` | `AND`/`OR`/`NOT` on a non-mask | [G p.27], rule T5 |

The refusal envelope is `{code, class, detail, node, refused_at ∈ {parse, type_check, limit_check}}`; no partial compiled object is produced and nothing is cached.

## 6. Typing rules (T1–T8)

Stated in `05_typing.yaml` `rules` and reproduced here for reference. The six-type closed set is [G p.27] verbatim; T2–T8 are the author's reading of the same sentence (`needs ratification`, ambiguity C2-A6) and are the minimum needed to decide every ordered pair. One row exists for each of the 21 pairs (15 mixed + 6 same-type), each with its pass case (or `null`) and one refusal case carrying its typed error.

**T6/T8 scope, as controller-ratified at the C2 fixer landing (commit `5d1bff5`, review finding 5, D124 lineage — section 10).** T8 ("boolean_mask never participates in arithmetic") covers the binary arithmetic operators (`+`, `-`, `*`, `/` — its fixture instances are TP05/TP10/TP14/TP17/TP19) **and** the arithmetic-valued series operators, whose value is an arithmetic transform of the operand series: `delta` (a subtraction, R5), `trailing_mean` (an arithmetic mean, R6) and `trailing_sd` (a standard deviation, R7). Those three refuse a mask operand with `TYPE_INCOMPATIBLE_ADDITIVE` at `type_check`; their result could not be a Boolean. T6's "preserve the operand type" then applies to the operators that genuinely map a mask to a mask: `lag` (a shift, R4) and `clip` (a clamp), which keep the mask operand. A `lag` over a mask reads an **earlier** decision instant, so its node declares the true earlier-decision window — "the membership row at the decision instant n decisions back (t-n)", available at that instant, strictly before the current decision instant — not "the decision instant itself"; `clip` reads its operand at the decision instant, so its window is unchanged. No fixture value changes: the fixtures' mask instances are binary refusals (TP05/TP10/TP14/TP17/TP19) and `AND` passes, and no fixture applies `lag`/`clip`/`delta`/`trailing_mean`/`trailing_sd` to a mask.

## 7. Readings applied (each is either [G]-cited or marked)

| # | Reading | Status |
|---|---|---|
| R1 | The panel is 5 decisions × 3 listed instruments; arrays index `[decision][asset]` in listing order. | fixture construction |
| R2 | A window argument is a count of **completed days**, never observed rows. | PD43 `window_units: completed_days` |
| R3 | A window whose slots begin before the panel's first row produces `null` with reason `pre_listing`; every slot of a frozen window must be present (0B PD3) else the node is missing. | PD3 + R2 |
| R4 | `lag(x, n)` = the value of `x` at decision `t-n`; `n` is an integer ≥ 0. | [G p.27] operator list |
| R5 | `delta(x, days=w)` = `x(t) - x(t-w)` — the absolute change, not a ratio. | [G p.27] operator list; `needs ratification` |
| R6 | `trailing_mean(x, days=w)` = the arithmetic mean of the `w` values at `t-w+1..t`. | [G p.27] |
| R7 | `trailing_sd(x, days=w)` = the **sample** standard deviation, divisor `w-1`. | [G p.27] says "trailing mean/std" without a divisor; `needs ratification` (the population divisor and the √-factors are not applied) |
| R8 | `AND`/`OR`/`NOT` use Kleene three-valued logic: a missing operand is `unknown`; `AND` is false if either operand is false, `OR` is true if either is true, and `NOT unknown` is `unknown`. | `needs ratification` |
| R9 | `zscore(x, universe=…)` = `(x - cross-sectional mean) / cross-sectional sample sd` (divisor `N-1`) over the universe at that decision; `N < 2` or a zero sd yields invalid output, never an extreme rank. | [G p.27] division-by-zero sentence; `needs ratification` on the divisor |
| R10 | `rank(x, universe=…)` = `(position - 1)/(N - 1)` ascending by `x`, ties broken by instrument id ascending (0B PD5); `N = 1` yields 0; a missing `x` skips the instrument from that cross-section (PD44) carrying the operand's reason code. | [G p.27], PD5, PD44; `needs ratification` on the normalisation |
| R11 | Cross-sectional universe resolution: a **strategy block** binds the time-specific eligible universe, so an omitted `universe=` resolves to `eligible` and is recorded in the validation report; a **bare fragment** compiled with no strategy block has no binding and refuses (`MISSING_CROSS_SECTIONAL_UNIVERSE`). | `needs ratification` — see ambiguity C2-A2 |
| R12 | `momentum(x, days=w)` is a declared alias of `delta(x, days=w)`. | `needs ratification` — see ambiguity C2-A1 |
| R13 | `past_funding_sum(days=w)` is the [G p.27] **field** "past realized funding" carrying a trailing-sum window, not an operator. | `needs ratification` — see ambiguity C2-A1 |
| R14 | Numeric literals are unit-polymorphic: a literal adopts the other operand's type during unit resolution (T7), which is what makes `ret_1d < 0` and `quote_volume > 1500` type-check. | [G p.26] "resolve constants/units"; `needs ratification` |
| R15 | Later-listed-asset invariance is realised through the time-specific universe: an instrument listed after decision `t` is not a member of `t`'s cross-section. | [G p.27]; PB2 §2.7 |
| R16 | The eight typing rules T2–T8 of section 6. | `needs ratification`; the T6/T8 scope is controller-ratified (section 10) |
| R17 | An instrument absent from the eligible universe at a decision carries the marker `not_in_eligible_universe` rather than a [G p.7] missing-data code, because it is a **scope** condition, not a missing observation (PD44 distinguishes "skip" from "universe exclusion"); the authoritative exclusion codes live in the PB2 `universe_member` row and C2 does not invent a mapping. | `needs ratification` — ambiguity C2-A3 |
| R18 | Expression depth = the number of nodes on the longest root-to-leaf path, **leaves (field references and literals) included**. | `needs ratification` — [G p.27] fixes the limit, not the counting rule; ambiguity C2-A4 |
| R19 | Maximum lookback = the largest sum of window/lag arguments along a root-to-leaf path, in completed days. The one-hour execution delay (PD20/D83) is an execution-convention key and is reported separately, not folded into lookback. | `needs ratification` — see R18; ambiguity C2-A4 |
| R20 | A tunable economic parameter is a **declared, named symbol**; window arguments and block-key values are not parameters. | [G p.27] "The funding cap has to be declared before evaluation"; plan Context ambiguity 8 |

## 8. Ambiguities found while authoring (reported, not resolved silently)

| # | Ambiguity | Reading applied | Needs |
|---|---|---|---|
| C2-A1 | The [G p.27] example uses `momentum` and `past_funding_sum`, neither of which is in the frozen operator set, yet C2 requires the example to compile "with exactly this set". | R12/R13: `momentum` is an alias of `delta`; `past_funding_sum` is the [G p.27] field "past realized funding" with a window, not an operator. | controller ratification, or an explicit alias table in the C2 design doc |
| C2-A2 | C2's acceptance says "a cross-sectional node without a universe argument refuses", but the [G p.27] example's `rank(...)` carries no universe argument and C2 also says the example must compile. | R11: strategy-block binding vs bare fragment; the canonical form always carries `universe=eligible` (CR8). | controller ratification — the two acceptance clauses cannot both hold under a single unconditional reading |
| C2-A3 | A per-decision universe exclusion has no [G p.7] missing-data code, and PD44 distinguishes "skip" from "universe exclusion" without naming either code. | R17: a separate marker; C2 does not invent a [G p.7] mapping. | C1/C3 to name the convention; the PB2 `universe_member.exclusions` row is the authority |
| C2-A4 | [G p.27] fixes depth four and "maximum lookback" without a counting rule; the execution delay's status in lookback is unstated. | R18/R19. | ratification; the boundary fixtures (depth 4 pass, depth 5 refuse) are only meaningful once it is fixed |
| C2-A5 | [G p.26] says canonicalisation should "normalize commutative operations where safe and resolve constants/units" without defining the canonical text. | CR1–CR9 as written; the canonical text and its hash are pinned in `02_example_dsl.yaml` so a later change is visible. | ratification before the canonical hash is written into any registry row |
| C2-A6 | Citation page: `docs/plan_phase0c.md` §6 C2 cites the example block as `[G p.26]`, while the same page's typed-grammar provisions are cited `[G p.27]` in the §6.0 S24 row. The block sits on physical PDF page 27 (footer "27 / 39", top-left label "26"). | physical-page convention throughout this directory; the block is recorded as `[G p.27]`. | a one-line correction in the plan, or a stated citation convention |
| C2-A7 | [G p.27] does not state how a missing operand behaves inside `AND`/`OR`/`NOT`. | R8 Kleene logic. | ratification |

## 9. Which C2 acceptance tests these fixtures make derivable

| C2 acceptance clause (plan §6 C2) | Fixture |
|---|---|
| one fixture per rejection class, each refused with a typed error and a code | `03_rejections.yaml` (12 codes) |
| the [G p.27] example DSL parses, compiles and round-trips to a stable hash | `02_example_dsl.yaml` |
| two compilations of the same text are byte-identical | `02_example_dsl.yaml` `canonical_form.two_compilations_byte_identical` and `round_trip` |
| depth 5 / window 45 / third parameter each refuse | `03_rejections.yaml` R07 / R08 / R09, each with its accepted boundary counterpart |
| a cross-sectional node without a universe argument refuses | `03_rejections.yaml` R10, with R11 as the non-eligible-universe variant |
| prefix equality on a hand fixture | `04_future_dependence.yaml` case A |
| later-listed asset invariance on a hand fixture | `04_future_dependence.yaml` case B |
| the reference library re-derives every stored array | `01_reference_library.yaml` + `verify_oracle.py` |
| the compiler counts depth, parameters and lookback and rejects beyond | `02_example_dsl.yaml` `validation_report` (hand-counted: 3 / 1 / 30 days) |
| the compiler shows the exact time window and `available_at` cutoff for each field | `02_example_dsl.yaml` `validation_report.fields_resolved` + `06_availability.yaml` |

## 10. Ratified amendments

CR3 (commutativity extended to `*`; associativity flattened for `AND`/`OR`/`+`/`*`, flatten → sort → left-nest → fold) and the T6/T8 scope (a mask operand is refused by `delta`/`trailing_mean`/`trailing_sd`; `lag`/`clip` keep a mask, `lag` declaring the earlier-decision window) are controller-ratified readings landed at the C2 fixer commit `5d1bff5` — decision context D124 (`docs/decision_log.md`, C2 accepted into review) plus the adversarial review's findings 5 and 7, recorded in `specs/c2_design.md` §3.2 FR-1/FR-3 — and are now written into sections 4, 5, 6 and 7 above (the two later sections renumber to 11 and 12). **No fixture value or pinned hash changed**: `verify_oracle.py` prints ALL AGREE (1,510 checks, output identical — it reads this file only to confirm the 18 refusal codes are listed), the pinned example hash is still `sha256:06bc1f45…`, and `MANIFEST.sha256` was regenerated for this file's digest alone.

## 11. Mutation probes (evidence that the oracle has teeth)

`verify_oracle.py` exits non-zero on any disagreement. Ten deliberate one-line mutations were applied to a throwaway copy of this directory and each was detected (exit 1), with the unmutated copy agreeing (exit 0) in the same run:

| probe | mutation | detected |
|---|---|---|
| baseline | none | `exit=0 RESULT: ALL AGREE` |
| `close_t2_A` | input close t2 A `132` → `133` | yes |
| `ret_panel` | declared `ret_1d` t1 A `1/10` → `1/9` (the column is re-derived from `close`, so the edit is caught) | yes |
| `rank_row` | a stored rank cell `0` → `1/4` | yes |
| `depth` | `02` validation depth `3` → `2` | yes |
| `canon` | canonical score universe `eligible` → `all_panel` | yes |
| `lookback` | `02` maximum lookback `30` → `31` | yes |
| `rej_code` | a rejection code → an unknown code | yes |
| `typing` | `05` TP01 refusal code → the wrong typed error | yes |
| `avail` | the eligible field's instant moved after the decision | yes |
| `prefix` | `04` case A `rows_equal` third entry `true` → `false` | yes |

The probe driver is a throwaway script kept outside the repository; the mutations are recorded here so a reviewer can re-apply them.

## 12. Not in scope of these fixtures

The evaluator and any scored output (C3); the registry schema and the seal (C1); family statistics (C4); the null worlds (C5); the campaign runner and the Gate C record (C6); real market data (C2 is authored offline against the frozen documents, and none of these fixtures touches `data/`). Portfolio-construction arithmetic behind `portfolio: top_bottom_quintile` is PB2/PB4's; C2 compiles the identifier and checks that the evaluator accepts only the frozen specification.
