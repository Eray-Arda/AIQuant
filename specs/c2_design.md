# C2 design notes (Phase 0C: the DSL — typed grammar and compiler)

Work package: C2 (`docs/plan_phase0c.md` §6 C2, §6.0 rows S24–S26/S28, §7). This document freezes the
readings the code implements — the controller-ratified readings and canonicalisation rules **verbatim**
— records the [G] pages read, the data contracts of the compiled object, the invariants, the refusal
stages/codes, and the mapping from every acceptance clause to a named test. Five items where the
fixtures and the authorities do not agree are escalated in section 10 (ES-1…ES-5); nothing was bent
silently.

Authority order: `docs/plan_phase0c.md` §6.0/§6 C2/§7, [G] pp. 26–27, and the fixture SCHEMA's
ratified readings (controller, this landing). The fixture values in `tests/fixtures/hand/c2/` are
authoritative; `verify_oracle.py` (independent, imports no project code) reproduces them: **1,510
checks, ALL AGREE**, and the ten recorded mutation probes are detected.

## 1. Scope built

| Deliverable | File |
|---|---|
| Refusal envelope, closed code list, missing-reason/marker sets | `src/aiquant/search/dsl/errors.py` |
| Tokenizer, parser, AST, block/fragment units, parse-time reject surfaces | `src/aiquant/search/dsl/grammar.py` |
| Six-type set, units, field table, availability rules, operators, typed-node check (T1–T8), parameter inference | `src/aiquant/search/dsl/types.py` |
| Canonicaliser (CR1–CR9) and the canonical hash | `src/aiquant/search/dsl/canonical.py` |
| Staged compiler → `CompiledProgram` (typed nodes, dependency graph, cache keys, lookback, parameters, validation report) | `src/aiquant/search/dsl/compiler.py` |
| `DslLimits` + the only file-IO entry point (`load_limits` from the frozen spec) | `src/aiquant/search/dsl/limits.py` |
| The reference library: versioned expressions + the exact-rational evaluation engine (every fixture array re-derived) | `src/aiquant/search/dsl/library.py` |
| Public API of the sub-package | `src/aiquant/search/dsl/__init__.py` |

Tests: `tests/unit/search/test_dsl_*.py` (grammar, canonical, compiler, types/availability, library,
structural refusal) and `tests/integration/test_c2_fixtures.py` (all six fixture files).
`make oracles` gains the c2 manifest and oracle lines (D46 house pattern).

Out of scope (plan §6 C2/§11): the evaluator and scored output (C3), the registry and the seal (C1),
statistics (C4), null worlds (C5), campaigns and the Gate C record (C6), and any real market data —
C2 is offline against the frozen documents and never touches `data/`.

## 2. [G] pages read

Read in full from `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (page numbers
= printed footer "NN / 39", the plan's convention): **pp. 26 and 27**, cross-read against the fixture
SCHEMA's extraction.

| Page | Provision used by C2 |
|---|---|
| 26 (footer 26/39) | Trial-registry context the compiled object feeds: `trial_specification` carries "canonical DSL, parameters, …, compiler version" [G p.26]; canonicalisation sentence — "Canonicalization should normalize commutative operations where safe and resolve constants/units" — used for CR1–CR9; dedup by canonical hash; the record-group fields the validation report mirrors |
| 27 (footer 27/39) | "A small typed grammar": the field list (lagged returns, volatility, volume, past realized funding, eligibility), the operator list (lag, trailing mean/std, delta, rank, zscore, sign, clip), "Cross-sectional operators must use the time-specific eligible universe", the explicit window grid, "restrict … expression depth to four", "at most two tunable economic parameters", the **strategy-block example** (`strategy, score, mask, portfolio, gross_limit, decision, execution`), "Assign every node a type (price, return, volume, rate, Boolean mask or dimensionless score), a required history window and an availability rule", the reject list, "Make future dependence testable" (prefix evaluation, injected extremes, later-listed asset, learned scaler per fold), "Rolling windows distinguish calendar duration from row count … Specify warm-up, minimum observations and gap tolerance", "Division by zero yields invalid output, not infinity promoted into an extreme rank", "Compilation output" (canonical expression, dependency graph, feature cache keys, maximum lookback, parameter-count summary, validation report; "The evaluator accepts only this compiled object and the frozen portfolio specification"), and the reference-library obligation |

The example block sits on physical page 27 (footer "27 / 39"); `docs/plan_phase0c.md` §6 C2 cites it
as `[G p.26]` while the §6.0 S24 row cites the same page's typed-grammar provisions as `[G p.27]`.
The physical-page convention is used throughout (fixture ambiguity C2-A6, section 10 ES-4).

Conventions C2's nodes inherit, with the pages/rows that fix them: PD43 window grid and limits
(plan §5; `specs/search_spec.yaml dsl_limits`), PD44 missing-score rule (`missing_score`), 0B PD3
(complete feature windows), PD5 (deterministic rank tie-break), PD6/D86 (bar availability,
`close_time` strictly before the decision), PD19 (funding settlements strictly before the decision),
PD20/D83 (the one-hour execution delay, reported separately), PD22 (warm-up skips), PD23 (usable
daily bar and the stale rule), PB2 §2.7 (the `universe_member` ledger), PD51/`docs/search_protocol.md`
§(h) (region-named reads; C2 records each node's source table so C3 can name the region).

## 3. Ratified readings, frozen verbatim

Quoted from `tests/fixtures/hand/c2/SCHEMA.md` §7 as ratified by the controller for this landing.
They are the contract; the tests assert them.

| # | Reading (verbatim) |
|---|---|
| R8 | `AND`/`OR`/`NOT` use Kleene three-valued logic: a missing operand is `unknown`; `AND` is false if either operand is false, `OR` is true if either is true, and `NOT unknown` is `unknown`. |
| R11 | Cross-sectional universe resolution: a **strategy block** binds the time-specific eligible universe, so an omitted `universe=` resolves to `eligible` and is recorded in the validation report; a **bare fragment** compiled with no strategy block has no binding and refuses (`MISSING_CROSS_SECTIONAL_UNIVERSE`). |
| R12 | `momentum(x, days=w)` is a declared alias of `delta(x, days=w)`. |
| R13 | `past_funding_sum(days=w)` is the [G p.27] **field** "past realized funding" carrying a trailing-sum window, not an operator. |
| R17 | An instrument absent from the eligible universe at a decision carries the marker `not_in_eligible_universe` rather than a [G p.7] missing-data code, because it is a **scope** condition, not a missing observation (PD44 distinguishes "skip" from "universe exclusion"); the authoritative exclusion codes live in the PB2 `universe_member` row and C2 does not invent a mapping. |
| R18 | Expression depth = the number of nodes on the longest root-to-leaf path, **leaves (field references and literals) included**. |
| R19 | Maximum lookback = the largest sum of window/lag arguments along a root-to-leaf path, in completed days. The one-hour execution delay (PD20/D83) is an execution-convention key and is reported separately, not folded into lookback. |

Remaining readings implemented as authored (fixture SCHEMA §7, `needs ratification` not raised for
this landing): R1 panel shape; R2 windows are completed days; R3 a window whose slots begin before
the panel's first row is `pre_listing`, and every slot of a frozen window must be present (PD3);
R4 `lag(x, n)`, `n` an integer ≥ 0; R5 `delta(x, days=w) = x(t) − x(t−w)`; R6 `trailing_mean` over
`t−w+1..t`; R7 `trailing_sd` with the sample divisor `w−1`; R9 `zscore` divisor `N−1`, `N < 2` or
zero sd invalid; R10 `rank = (position−1)/(N−1)` ascending, ties by instrument id ascending (PD5),
`N = 1` → 0, a missing operand skips the instrument carrying **the operand's reason code** (PD44);
R14 numeric literals are unit-polymorphic; R15 later-listed-asset invariance through the
time-specific universe; R16/T1–T8 the typing rules; R20 a tunable parameter is a declared named
symbol (windows and block-key values are not parameters); the [G p.7] reason codes
`pre_listing, no_trade, outage, late_publication, schema_error, terminated, unknown`, with missing
never zero, plus the two named markers `not_in_eligible_universe` and `division_by_zero` that are
**not** missing-data codes (R17; ambiguity C2-A3).

### 3.1 The alias table (explicit; no further aliases)

| Source identifier | Resolution | Rule |
|---|---|---|
| `momentum(x, days=w)` | `delta(x, days=w)` | R12; alias resolution happens **before** canonicalisation (CR1); the canonical form carries `delta`; the resolution is recorded in `ValidationReport.identifier_notes` |
| `past_funding_sum(days=w)` | the field **"past realized funding"** ([G p.27]) carrying a trailing-sum window — a declared field-with-window, a leaf on the dependency graph, **not** an operator | R13; the canonical form carries `past_funding_sum(days=wd)` |

No other alias exists. `dollar_volume` is a declared **field id** (the guide's own phrase, [G p.27]
"adding dollar volume to a return"), not an alias — escalation ES-2.

### 3.2 Readings recorded at the C2 fixer landing (review findings 5–8)

The adversarial review of this tree (findings 5–8) landed the four readings below. None changes a
fixture value: `verify_oracle.py` still reports **1,510 checks, ALL AGREE**, `MANIFEST.sha256`
verifies, every fixture test stays green, and the pinned example hash
`sha256:06bc1f45…` is byte-identical. Where a reading refines a SCHEMA sentence the fixture author
marked `needs ratification` (CR3's operator list, T6/T8's scope), the refinement is recorded here
AND was carried into the fixture channel by the fixture author (commit f72d123: SCHEMA §4/§5/§6 +
the `## 10. Ratified amendments` note; the manifest's SCHEMA line updated, no value changed) —
the design doc and the fixture directory agree as of that commit.

| # | Reading |
|---|---|
| FR-1 | **A Boolean mask is typed, and its rolling window is true (finding 5).** T8 ("boolean_mask never participates in arithmetic") is read as covering the binary arithmetic operators (`+ - * /` — its fixture instances are TP05/TP10/TP14/TP17/TP19) **and** the operators whose value is an arithmetic transform of the operand series: `delta` (a subtraction, R5), `trailing_mean` (an arithmetic mean, R6) and `trailing_sd` (a standard deviation, R7). Those three refuse a mask operand with `TYPE_INCOMPATIBLE_ADDITIVE` at `type_check`; their result could not be a Boolean. T6's "preserve the operand type" then applies to the operators that genuinely map a mask to a mask: `lag` (a shift, R4) and `clip` (a clamp). A lag over `eligible` reads the membership row of an **earlier** decision instant, so its node declares that true window ("the membership row at the decision instant n decisions back (t-n)"; available at that instant, strictly before the current decision instant) instead of "the decision instant itself" — the window PD31's purge audit and C3's region reads consumed as current. `clip` reads its operand at the decision instant, so its window is unchanged. |
| FR-2 | **R4's lag shift has one canonical spelling (finding 6).** The shift is the second **positional** argument in the canonical tree and text (`lag(close, 1)`); `n=` is accepted as source syntax and normalised away, so `lag(close, 1)` and `lag(close, n=1)` compile to one node set, one dependency graph, one validation report and one canonical hash — one trial identity and one evaluation [G p.26], not two. A shift declared both positionally and as `n=` refuses at parse (`UNRESTRICTED_CODE_EXECUTION`, the ES-5 malformed-expression code), because a declaration is never silently dropped or doubled. |
| FR-3 | **CR3 extended to `*` and associativity flattened (finding 7; controller-ratified).** [G p.26]: "Canonicalization should normalize commutative operations where safe and resolve constants/units." The controller ratified extending CR3 (whose fixture text lists `AND`, `OR`, `+`) to `*` and flattening associativity for `AND`/`OR`/`+`/`*`: the canonical tree collects a chain's operands across nested same-operator nodes (parentheses do not survive), sorts them by canonical string (byte order) and rebuilds them left-nested binary, then folds literals (CR4). Exact rational arithmetic makes the reorderings value-preserving. One stated consequence: parameter symbols anchor in the canonical operand order, so an anchoring that depended on source order (`cap_a + ret_1d + cap_b`) is judged on the canonical order — the two spellings now agree (both refuse, loudly) instead of one compiling and the other refusing. `-` and `/` are not commutative and keep their source order. |
| FR-4 | **The evaluator accepts only the compiled object (finding 8).** [G p.27]: "The evaluator accepts only this compiled object and the frozen portfolio specification." `compiler.accept_for_evaluation(candidate)` is that acceptance guard: it returns a `CompiledProgram` unchanged and raises `UncompiledExpressionError` (stable code `UNCOMPILED_EXPRESSION` — an API-contract code, **not** a member of the closed 18-code refusal list, which governs compilation refusals) for a raw string, a parsed `Expr` AST or any other object. `library.evaluate` remains the reference library's exact-rational engine over an already-parsed tree and is documented as an internal path, not the evaluator interface. |
| FR-5 | **A declared parameter symbol's value is the caller's declaration (R20; P1-REAL-0007's defect).** [G p.27]: "The funding cap has to be declared before evaluation." `library.evaluate`/`evaluate_all` therefore take an optional keyword-only `parameters: Mapping[str, Fraction]` — the declared parameter table — and a reference the declared field table does not carry resolves from it as its **exact rational**, never from the panel (a field reference never consults it). No table, or a name outside it, keeps the engine's existing `ValueError`; the evaluator's own typed refusal for a unit whose symbols are undeclared is C3's (`specs/c3_design.md` §16). The compiler's `parameters` table (section 5.1) carries the symbols with their inferred types and no values: the declaration belongs to the *evaluation*, and CR4 keeps the symbol in the canonical text (the value is never folded in), so the canonical hash is unchanged by a value — the identity consequences are recorded in `specs/c6_design.md` C6-R17. `parameter_symbols` (the parse-stage symbol walk `types._collect_symbols`) is exported beside `unit_inputs`, the critic's own reading of what a source references. |
| FR-6 | **Every typed operand position is visited, and `clip`'s two bounds are operands (the fixing reading D155 commissioned; the gap C3 reported).** The type walk (`types.check_node`) visits the operands of `+ - * /`, the five comparisons, `AND`/`OR`/`NOT`, `sign`/`rank`/`zscore`, the series argument of `lag`/`delta`/`trailing_mean`/`trailing_sd`/`clip` — **and `clip`'s two bounds**. A bound is an operand, not a declaration: T6 preserves the operand type, and the fixture's own reading of the clamp (`01_reference_library.yaml`: "the literals adopt the operand type") puts a bound in the operand's unit — the same sibling relation T7 resolves for a binary operator whose other operand is typed. So a bound follows the file's existing rules and nothing new is invented for it: a **literal** bound stays the T7 unit-polymorphic literal (`_LITERAL`; the graph reports it as a dimensionless score), an untyped **symbol** bound is anchored to the clamped series' type by the same `_anchor` helper the binary operators use (R20, "a symbol keeps the type of its first anchoring use"), and a symbol no typed operand ever pairs with stays a dimensionless score (T7's literal rule by analogy). The positions the walk does **not** visit are declarations, never operands: a window argument (`days=`/`n=` — an integer literal the parse stage validates, `lag`'s positional shift included) and a block key (CR7). The parse stage refuses a symbol in every one of them (`WINDOW_UNIT_NOT_EXPLICIT`, `UNRESTRICTED_CODE_EXECUTION`, `CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE`), so no name can leave the walk through a declaration position — the audit of every operator branch is in `tests/unit/search/test_dsl_compiler.py::test_every_operand_position_of_every_operator_reaches_the_parameter_table`. **The finding:** the `clip` branch checked `args[0]` only, so `clip(close, x, 3)` compiled with `parameter_count: 0` and an empty declared table while `parameter_symbols`/`unit_inputs` read `x` — the compiled object's own [G p.27] parameter-count summary and [G p.26] trial identity undercounted a tunable (C3 reported it and stayed fail-closed against it at evaluation: `specs/c3_design.md` §16, `evaluation._declared_parameters_of`). **The [G p.35] budget was not escapable, and this fix does not claim it was:** `compiler._check_parameter_count` reads `parameter_symbols` — its own complete walk over every argument — so a third tunable written in a bound has always refused `TOO_MANY_TUNABLE_PARAMETERS`; the fix restores the *table*, and the budget's teeth are pinned as they already were. **No canonical byte moves:** CR9 hashes the canonical text, which the parse stage builds, and the type walk adds nothing to it — the pinned digests of a symbol-bound, a two-symbol-bound and a literal-bound `clip` are byte-identical before and after (`test_a_clips_bounds_do_not_move_the_canonical_bytes`). |

## 4. Canonicalisation rules, frozen verbatim

Quoted from `tests/fixtures/hand/c2/SCHEMA.md` §4 (the author's reading of [G p.26]
"Canonicalization should normalize commutative operations where safe and resolve constants/units",
ratified for this landing). CR3's operator list is extended to `*` with flattened associativity by
controller ratification at the C2 fixer landing (reading FR-3, section 3.2); the fixture's SCHEMA
sentence is left unedited and the refinement is recorded in section 3.2.

| Rule | Content |
|---|---|
| CR1 | Declared aliases are resolved before canonicalisation (`momentum` → `delta`). |
| CR2 | Named arguments follow positional arguments and are sorted by argument name, byte order. |
| CR3 | Operands of a commutative operator (`AND`, `OR`, `+`) are sorted by their own canonical string, byte order. Non-commutative operators preserve source order. |
| CR4 | Constant folding: literal arithmetic between literals collapses to one literal. Tunable parameters are **not** folded — they are symbols bound in the declared parameter table and are part of the trial identity ([G p.26]). |
| CR5 | Unit resolution: every window argument is written with its resolved unit (`days=30` → `days=30d`, completed days); every field reference is written with its declared id; numeric literals are unit-polymorphic (T7). |
| CR6 | Spacing: no space before `(`, `", "` between arguments, `" < "`, `" <= "`, `" > "`, `" >= "`, `" == "`, `" AND "`, `" OR "`, `"NOT "` elsewhere. |
| CR7 | A strategy block emits its keys in the fixed canonical order `strategy, score, mask, portfolio, gross_limit, decision, execution` (the [G p.27] example's own order). Absent keys are omitted, never defaulted. |
| CR8 | Every cross-sectional node carries an explicit `universe=` argument in the canonical form (see reading R11). |
| CR9 | `canonical_hash = "sha256:" + sha256(canonical_text)` where `canonical_text` is the canonical lines joined with `LF`, UTF-8, **no trailing newline**. |

Implemented details frozen by this document (each visible in the pinned example or a test):

1. AND/OR/NOT render in the **functional prefix form** — `AND(a, b)`, `OR(a, b)`, `NOT(a)` — which is
   what the pinned canonical mask (`AND(eligible, past_funding_sum(days=7d) < cap)`) and the
   fixture's own expressions (`AND(...)`, `NOT(...)`) use; the infix source forms are accepted and
   rendered into it, and CR6's `" AND "`/`" OR "`/`"NOT "` entries describe the **source** spacing.
2. `+` and `*` render infix with their two (CR3-sorted) operands; `/` and `-` preserve source
   order; associativity is flattened for `AND`/`OR`/`+`/`*` (section 3.2 FR-3, controller-ratified).
3. Block-key values other than `score`/`mask` are **declarations**, emitted verbatim after whitespace
   trimming (`gross_limit: 1.0`, `decision: daily_00_UTC`); CR4 folds expressions, not declarations.
4. CR4 folding is applied to `+ − * /` nodes whose operands are both numeric literals; folding that
   would divide by zero is not performed (division by zero is an **evaluation** outcome: invalid
   output, PD44), so `1/0` survives to evaluation as invalid output.
5. CR9's text is the canonical lines' join; a fragment's canonical text is the single canonical line.
6. CR7 orders the emitted keys as well as their content: a block whose source lists the keys in
   another order canonicalises to the fixed order (`test_cr7_...`).
7. A literal's canonical text comes from its value, not its source spelling, so `1.0` and `1` are one
   node and the canonical text is a fixed point: a resolved window unit (`days=30d`) parses back, and
   `compile_source(canonical_text)` equals `compile_source(source)` on every field except the
   source-specific spellings and the alias note (fixture 02's round trip; the test asserts the
   canonical-form-invariant projection).
8. The centring keyword is refused rather than folded away: `center=`/`centered=` on a rolling
   operator is a declared centring intent (CENTERED_ROLLING_WINDOW), because the frozen operators
   declare no centring argument and a declaration is never silently dropped.
9. The PD43 grid is a grid of **completed days**, so it governs `days=` window arguments
   (`delta`, `trailing_mean`, `trailing_sd`, the windowed fields). `lag(x, n)`'s argument counts
   decisions (R4), not days: it is a shift, not a window, and it is not a grid member (its own
   refusal surface is `NEGATIVE_SHIFT` and the non-integer case). The execution delay is not a
   window at all and is reported separately (R19).
10. The lag shift is **positional** in the canonical form (`lag(close, 1)`); the `n=` spelling
    normalises into it, so both spellings are one compiled object (section 3.2 FR-2).
11. A mask-valued `lag` node's availability window names the earlier decision instant it reads;
    `delta`/`trailing_mean`/`trailing_sd` over a mask refuse `TYPE_INCOMPATIBLE_ADDITIVE` and
    `lag`/`clip` keep the mask type (section 3.2 FR-1).
12. `compiler.accept_for_evaluation` is the evaluator's acceptance guard; `library.evaluate` is the
    reference library's internal engine, not the evaluator interface (section 3.2 FR-4).

**Pinned example.** The [G p.27] block canonicalises to

```
strategy: mom_funding_filter_v1
score: rank(delta(close, days=30d), universe=eligible)
mask: AND(eligible, past_funding_sum(days=7d) < cap)
portfolio: top_bottom_quintile
gross_limit: 1.0
decision: daily_00_UTC
execution: next_hour_with_delay_costs
```

with `canonical_hash = sha256:06bc1f459f952f399766ab5ce0aa9199732a8df2c574096c5a069d4dd5ee6fc5`, depth
**3**, maximum lookback **30 completed days**, **1** tunable parameter (`cap`, type `rate`), both
windows on the PD43 grid, `round_trip` a fixed point, and two compilations byte-identical
(`tests/integration/test_c2_fixtures.py::test_c2_02_example_dsl_*`).

## 5. Data contracts

### 5.1 The compiled object (the only thing the evaluator accepts)

`CompiledProgram` is a frozen, hashable dataclass; `compile_source` returns it, and nothing else is
accepted by the C3 evaluator: `compiler.accept_for_evaluation` passes a compiled object through and
refuses a raw string, a parsed AST or any other object with the stable code
`UNCOMPILED_EXPRESSION` (section 3.2 FR-4).

| Field | Contract |
|---|---|
| `compiler_version` | `"c2-dsl-1"`; recorded per trial in the registry's `trial_specification.compiler_version` [G p.26] |
| `canonical_text`, `canonical_hash` | CR1–CR9; the hash is the trial's dedup key [G p.26] |
| `block` / `None` | for a strategy block: `strategy, score, mask, portfolio, gross_limit, decision, execution` (absent keys omitted, never defaulted — CR7); `None` for a bare fragment |
| `nodes` | one `TypedNode` per compiled node, in canonical pre-order: `node_id` (= its canonical text, so identical subtrees share a node and a cache key), `canonical`, `node_type` (the six-type closed set), `unit`, `operator`, `field_id`, `parameter_id`, `window_days`, `universe`, `depth`, `lookback_days`, `required_history_window_days`, `available_at` (the 0B D86/PD19/PB2 rule text), `exact_time_window` (the window the node reads, in its inputs' own terms), `source_table`, `children`, `cache_key` |
| `dependency_graph` | nodes, parent→child edges, roots, the field-id set, the source-table set (so C3 fires a region-named read per store and PD31's purge audit can read the feature dependencies), the universe set |
| `max_lookback_days` | R19 over the whole unit; the execution delay is **not** folded in |
| `parameter_count`, `parameters` | declared tunable parameters with their inferred type (R20) |
| `validation_report` | depth (value, limit, per-path), maximum lookback (value, counting rule, per-path, execution delay reported separately), parameter count (value, limit, declared, not-parameters), windows used (argument, node, on-grid), fields resolved (field, role, type, availability rule, exact time window), cross-sectional resolution (node, resolved universe, rule), identifier notes (alias resolutions), verdict; `as_dict()` is the registry-ready form |
| `folds` | `FoldBinding` entries (fold id, training-segment interval, fitted parameters); **empty in 0C** because no frozen operator fits a parameter — the structure is the [G p.27] compile-time obligation so C4's CPCV wiring attaches per-fold fits without a schema change |
| `limits` | the `DslLimits` used (window grid, depth, parameter count, their spec sources, the spec SHA-256) so a receipt resolves its own limits |

### 5.2 Refusals

The envelope is `{code, class, detail, node, refused_at}` (fixture 03). Every refusal carries
**exactly one** code from the closed 18-code list of SCHEMA §5, the class string of that table, a
machine-readable `detail`, the offending sub-expression as `node`, and `refused_at ∈ {parse,
type_check, limit_check}`. `DslRefusalError.refusal` carries it; `try_compile_source` returns the
`Refusal` instead of raising (the C6 runner records rejection reasons). No partial compiled object is
produced and nothing is cached. The list is closed for compilation refusals; the evaluator's
acceptance guard carries its own API-contract code `UNCOMPILED_EXPRESSION`
(`UncompiledExpressionError`), which is not a refusal and not a member of the list (FR-4).

### 5.3 The field table and availability

Every field carries `field_id`, the [G p.27] guide name, node type, unit, source table, definition,
availability rule, required history window and role. Availability kinds: `BAR_CLOSE_STRICTLY_BEFORE`
(D86: a derived UTC daily bar of day `d` is available at `t` iff `close_time` = `dT23:59:59.999Z` <
`t`; for a 00:00 UTC decision the newest usable bar is day `d−1`), `SETTLEMENT_STRICTLY_BEFORE`
(PD19: only settlements with `calc_time` strictly before `t` count) and `MEMBERSHIP_AT_DECISION`
(PB2: the `universe_member` row for `t`, the only field observable **at** `t`).
`classify_availability(observed_at_utc, decision_utc)` yields `STRICTLY_BEFORE | AT_INSTANT | AFTER`;
an `AFTER` instant refuses `AVAILABILITY_AFTER_DECISION`, an `AT_INSTANT` instant refuses
`AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION`, and the field table is structurally validated (exactly
one `MEMBERSHIP_AT_DECISION` field). The warm-up / minimum-observations / gap-tolerance policy is
0B PD3's complete-window rule with PD22 warm-up skips; C2 fixes **no new number** for them.

## 6. Invariants

1. **Purity.** `compile_source` is a pure function of `(text, limits)`; no global state, no clock, no
   randomness (the DSL has no random operator and no seed), no file I/O, no network. Two compilations
   of the same text are byte-identical (dataclass equality, canonical bytes, hash).
2. **No host access, structurally.** The grammar has no production for code execution, filesystem or
   network access; identifiers outside the closed vocabulary (frozen operators, declared fields,
   declared parameters) are refused at parse time, classified by a closed reject-surface table. The
   compile path never calls `eval`/`exec`/`__import__`/`open`, and no module of the sub-package
   imports `os`, `socket`, `subprocess`, `urllib`, `http`, `requests` or `importlib`; the **only**
   file-reading entry point is `limits.load_limits` (reads the frozen spec, nothing else), which is
   outside the compile path. This is a static property of the source tree, asserted by
   `tests/unit/search/test_dsl_structural.py` (AST scan), not a runtime sandbox.
3. **Closed vocabularies.** Six node types; the 18 refusal codes; the seven [G p.7] reason codes plus
   two markers; the seven block keys; the 20 operators (lag, trailing_mean, trailing_sd, delta,
   rank, zscore, sign, clip, `+ − * /`, `< <= > >= ==`, AND/OR/NOT). Adding a member is a schema bump.
4. **Missing is never zero.** Every missing value is `Missing(reason)` with a [G p.7] code or one of
   the two markers; missing operands propagate, cross-sectional operators skip the instrument (PD44)
   and never promote a missing value into a rank; division by zero is invalid output.
5. **Limits come from the spec.** Depth ≤ 4, ≤ 2 parameters and the 13-day window grid are read from
   `specs/search_spec.yaml` (`search.expression_depth_max`, `search.tunable_parameters_max`,
   `dsl_limits.window_grid_days`) with their own `source` strings; the compiler hard-codes no limit
   and no number of its own.
6. **Determinism of the reference library.** Exact rational arithmetic (`fractions.Fraction`), exact
   detection of rational squares, and the fixture's decimal encoding rule; no floating point in any
   compared value.
7. **One code path.** The same compiled object serves the reference library, the tests and C3; a
   prose rationale never changes the code path [G p.27].

## 7. Refusal stages (failure modes)

Checks run in a fixed order; the first failure is reported with its code and its stage. Ordering is
part of the design: limit checks precede typing so that the [G p.35] limits are reported for a unit
that also has a type error (fixture 03 R09), and the parse/structural surfaces precede everything.

| Stage | Checks | Codes |
|---|---|---|
| parse | tokenize; host-language surfaces; string literals; unknown identifiers; malformed constructs; joins; negative shift; centred window; window without an explicit unit | `UNRESTRICTED_CODE_EXECUTION`, `FILESYSTEM_OR_NETWORK_ACCESS`, `FUTURE_DEPENDENT_JOIN`, `NEGATIVE_SHIFT`, `CENTERED_ROLLING_WINDOW`, `WINDOW_UNIT_NOT_EXPLICIT` |
| limit_check | depth > 4; window off the PD43 grid; > 2 declared parameters | `EXPRESSION_DEPTH_EXCEEDED`, `WINDOW_NOT_ON_GRID`, `TOO_MANY_TUNABLE_PARAMETERS` |
| type_check | the specification unit rule; T1–T8 typing; cross-sectional universe resolution; availability | `INVALID_ARITHMETIC_UNIT_MISMATCH` (see ES-1), `TYPE_INCOMPATIBLE_ADDITIVE`, `TYPE_INCOMPATIBLE_COMPARISON`, `TYPE_SQUARED_UNIT_NOT_IN_SET`, `TYPE_REQUIRES_BOOLEAN_MASK`, `MISSING_CROSS_SECTIONAL_UNIVERSE`, `CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE`, `AVAILABILITY_AFTER_DECISION`, `AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION` |

Two closed-list gaps are recorded rather than papered over (ES-5): a **malformed expression**
(e.g. a dangling operator, an unbalanced parenthesis, a bare string literal) has no dedicated code
and is refused as `UNRESTRICTED_CODE_EXECUTION` with `refused_at = parse` and a detail naming the
token; a **non-integer window** is refused as `WINDOW_UNIT_NOT_EXPLICIT` with a detail saying a
window is a whole number of completed days. Both are candidates for a code in a future schema
version.

## 8. Acceptance mapping

Test files: `tests/integration/test_c2_fixtures.py` (the six fixture files; named per file below) and
`tests/unit/search/test_dsl_{grammar,canonical,compiler,library,structural}.py`.

| Acceptance (plan §6 C2 unless noted) | Test |
|---|---|
| one fixture per rejection class, each refused with a typed error and a code (13 rows, 12 codes) | `test_c2_03_rejections_every_row_refused_with_its_code`, `test_c2_03_coverage_map_names_every_guide_sentence` |
| the [G p.27] example parses, compiles and round-trips to a stable hash | `test_c2_02_example_dsl_verbatim_and_canonical` (verbatim, canonical text, pinned hash, fixed point) |
| two compilations of the same text are byte-identical | `test_c2_02_example_dsl_verbatim_and_canonical`, `test_dsl_compiler.py::test_two_compilations_are_byte_identical` |
| depth 5 / window 45 / third parameter each refuse (with their accepted boundaries) | `test_c2_03_rejection_boundaries_and_counterparts`, `test_dsl_compiler.py::test_depth_boundary`, `::test_window_boundary`, `::test_parameter_boundary` |
| a cross-sectional node without a universe argument refuses | `test_c2_03_bare_fragment_refuses_while_the_block_compiles`, `test_dsl_compiler.py::test_a_block_compiles_the_cross_sectional_node_a_bare_fragment_refuses` |
| prefix equality on a hand fixture | `test_c2_04_prefix_equals_full` |
| later-listed asset invariance on a hand fixture | `test_c2_04_later_listed_asset_invariance` |
| injected extremes after the decision | `test_c2_04_extreme_injection_changes_no_earlier_row` |
| the learned-scaler fold obligation [G p.27] | `test_c2_04_fold_obligation_is_carried` |
| the reference library re-derives every stored array | `test_c2_01_reference_library_re_derives_every_array` (19 expressions), `test_c2_01_panel_declared_returns_are_re_derived_from_close`, `test_c2_01_strategy_block_worked` |
| the compiler counts depth, parameters and lookback and rejects beyond | `test_c2_02_example_dsl_validation_report`, `test_dsl_compiler.py::test_the_compiled_object_carries_the_g007_compilation_output`, `::test_required_history_windows_follow_the_field_table_and_the_windows` |
| the compiler shows the exact time window and `available_at` cutoff for each field | `test_c2_06_field_rows_availability_and_history`, `::test_c2_06_field_rules_reach_the_validation_report` |
| the six-type set, T1–T8, one row per ordered pair (21) | `test_c2_05_typing_pairs`, `test_c2_05_typing_rules_are_the_closed_set` |
| §6.0 S24 typed grammar / fields / operators / universe / grid / depth / parameters / reject list | sections 3–7 above; `test_dsl_grammar.py`, `test_dsl_canonical.py` |
| §6.0 S25 prefix equality, later-listed asset, scaler per fold, calendar duration vs row count, warm-up/min-obs/gap, div-by-zero invalid, missing rule | `test_c2_04_*`, `test_dsl_library.py` (surds, Kleene, PD44 skip, division by zero), `test_dsl_grammar.py::test_window_unit_must_be_explicit` |
| §6.0 S26 compilation output; evaluator accepts only the compiled object; the reference library | `test_dsl_compiler.py::test_the_evaluator_interface_is_the_compiled_object` (a raw string, a parsed AST or any other object refuses `UNCOMPILED_EXPRESSION`), `test_c2_01_reference_library_re_derives_every_array` |
| §6.0 S28 registry-backed DSL operator tests (the fixture-backed operator suite C3/C6 reuse) | `test_c2_01_reference_library_re_derives_every_array` + `test_c2_05_typing_pairs` (19 operators, 21 typed pairs) |
| finding 5: a mask-valued lag declares the earlier decision instant it reads; a mask never enters an arithmetic series | `test_dsl_compiler.py::test_fr1_a_lag_over_a_mask_declares_the_earlier_decision_instant`, `::test_fr1_a_mask_never_participates_in_an_arithmetic_series` |
| finding 6: R4's shift has one canonical identity | `test_dsl_compiler.py::test_r4_the_lag_spellings_are_one_canonical_identity`, `test_dsl_canonical.py::test_r4_the_lag_shift_has_one_canonical_spelling` |
| finding 7: CR3's ratified `*`/associativity extension | `test_dsl_compiler.py::test_cr3_product_and_associativity_spellings_compile_identically`, `test_dsl_canonical.py::test_cr3_associativity_is_flattened_for_the_commutative_operators` |
| the alias table expands exactly (two entries) | `test_c2_aliases_are_exactly_the_ratified_two` |
| rejections are recorded, never raised as crashes | `test_dsl_compiler.py::test_try_compile_returns_the_refusal_envelope` |
| no host access in the compile path (structural) | `test_dsl_structural.py` (AST scan + `open`/socket disabled during a compile) |
| the ES-1 reading is isolated and explicit | `test_dsl_compiler.py::test_specification_unit_rule_applies_to_block_lines_only` |
| availability refusals (FA01/FA02) with their exact codes | `test_c2_06_both_availability_refusals`; the panel availability table: `test_c2_06_panel_availability_table` |
| `make oracles` covers the c2 manifest and oracle | `Makefile` `oracles` recipe (manifest guard + `verify_oracle.py`, 1,510 checks) |

Additional frozen details asserted by unit tests: the centring keyword (`center=`/`centered=`) is
refused as a centred rolling window regardless of its value, because the frozen operators declare no
centring argument and a declared centring intent cannot be silently dropped
(`test_dsl_grammar.py::test_centered_rolling_window_refuses`); a reference to a windowed field
(`past_funding_sum`, `volatility`) without its `days=` window refuses as `WINDOW_UNIT_NOT_EXPLICIT`;
feature cache keys are versioned by the operator set, the resolved universe, the required history and
the spec hash, and the data-release version is combined by C3 at run time ([G p.7];
`test_dsl_compiler.py::test_feature_cache_keys_are_versioned_and_shared`).

## 9. Determinism and reproducibility notes

* The canonical hash is the only identity of a specification; the compiler emits it before any
  evaluation, so dedup happens on text [G p.26]. Two spellings that the canonical tree normalises
  away (a commutative reordering, an associativity shape, R4's `n=` shift) are **one** text and one
  hash (FR-2/FR-3), so they reuse one cached evaluation and consume one trial id.
* `load_limits` reads the spec through `aiquant.search.spec` (canonical-JSON SHA-256), and the hash
  travels in `CompiledProgram.limits` so a receipt resolves the limits that produced a hash. A DRAFT
  spec is accepted at compile time (C2 ships before the freeze) — campaign use requires `FROZEN_v1`
  via `aiquant.search.spec.require_frozen`, which C6 owns.
* No test loosens a tolerance, skips or xfails; every fixture value is compared exactly (Fractions,
  exact surds, booleans, `Missing` with its reason).

## 10. Escalations (reported, not resolved silently)

**ES-1 — fixture-internal code conflict for one construct (needs controller ratification).**
Fixture 03 R01 refuses `dollar_volume + ret_1d` with `INVALID_ARITHMETIC_UNIT_MISMATCH` ("arithmetic
between incompatible units"), while fixture 05 TP08 refuses the same pair in the other order
(`ret_1d + quote_volume`) with `TYPE_INCOMPATIBLE_ADDITIVE` ("`+`/`-` across types", T2) — and TP02
(`close + ret_1d`), TP04 (`close + funding_rate`) and TP09 (`ret_1d + funding_rate`) likewise. No
type-symmetric or unit-symmetric rule can produce both codes for the same operand pair: the fixtures
themselves disagree, and `verify_oracle.py` machine-checks the 05 rows (which it reproduces with its
own type inferencer) but only substring-checks R01. Implemented reading (a **stated** reading, not a
silent bend): the [G p.27] sentence — "Reject invalid arithmetic such as adding dollar volume to a
return unless a valid normalization produces compatible units" — is applied as the
**specification-level** unit check to a declared strategy-block line, i.e. a `score:`/`mask:` line
whose `+`/`-` operands differ in **unit dimension** is refused `INVALID_ARITHMETIC_UNIT_MISMATCH`
(03 R01's shape), while a bare fragment's type failure keeps the typed code (05's 21 rows, all of
which are fragments). This reproduces **every** fixture row — 03's 12 codes and 05's 21 pairs — and
is the only reading found that does. Alternatives, if the controller prefers: (a) unit-dimension
mismatch wins in both contexts (then TP02/TP04/TP08/TP09 change code to R01's); (b) the typed codes
win in both contexts (then R01 changes code and `INVALID_ARITHMETIC_UNIT_MISMATCH` becomes
unreachable from any fixture source). Reading (b) fails the acceptance clause "one fixture per
rejection class (the fixture's 12 codes with their exact codes)"; reading (a) fails the fixture's own
machine-checked 05 rows. The chosen reading is isolated in one function
(`types.specification_unit_code`) so a ratification can flip it in one place.

**ES-2 — `dollar_volume` is a declared field id, not an alias.** Fixture 03 R01 requires
`dollar_volume` to resolve as type `volume` (unit USD) and its accepted counterpart
`zscore(dollar_volume, universe=eligible) + zscore(ret_1d, universe=eligible)` to type-check, while
the ratified alias table admits exactly two entries (R12/R13, "no further aliases"). C2 therefore
declares `dollar_volume` as its **own field id** (the [G p.27] phrase "dollar volume") over source
column `crypto_bar.quote_volume`, the same column the 0B-named id `quote_volume` declares; no alias
mechanism is added (CR5 keeps each reference as its declared id), and both ids resolve
independently. Ratification requested: keep the duplicated field id, or drop `dollar_volume` and
accept R01's code as unreproducible.

**ES-3 — fixture decimal strings: the encoding rule is not "25 significant digits".** SCHEMA §3
says an irrational cell's `decimal` is "the square root to 25 significant digits computed with Python
`decimal` at context precision 40 and `ROUND_HALF_EVEN`". The stored strings are in fact the
**default-context (prec 28) rendering of the prec-40 square root** (`str(+v)` with `v` computed in a
prec-40 context and rendered outside it): the trailing-sd cells carry 25 significant digits, the
z-score cells in 04 case C carry 28, and all 17 stored decimals reproduce exactly under the
default-context rule (`library.ExactRoot.decimal_string`). The fixture's own oracle compares only
`exact_square` and `sign`, so no pinned array changes; the C2 library implements the rule that
reproduces the stored strings and the tests compare the decimals bit-exactly. Documentation-only
inconsistency in SCHEMA §3.

**ES-4 — citation convention.** `docs/plan_phase0c.md` §6 C2 cites the example block as `[G p.26]`
and the same physical page's typed-grammar provisions as `[G p.27]` (§6.0 S24). C2 uses the
physical-page convention (footer "27 / 39" → `[G p.27]`) throughout, matching the fixture SCHEMA and
its recorded ambiguity C2-A6; a one-line plan correction can follow in the controller's own edit.

**ES-5 — two closed-list gaps** (section 7): a malformed expression and a non-integer window have no
dedicated refusal code; C2 refuses them as `UNRESTRICTED_CODE_EXECUTION` (parse) and
`WINDOW_UNIT_NOT_EXPLICIT` (parse) respectively, with details naming the offending construct. Both
are candidates for the next schema version; no fixture row depends on either.

## 11. Exact surd ordering (the ordering/arithmetic boundary)

The exact value set has two shapes: a `Fraction` and an `ExactRoot` (`sign * sqrt(radicand)`, the
representation a trailing standard deviation or a cross-sectional z-score takes when its variance is
not a perfect square; section 6 invariant 6). The measured defect (2026-10-18): the operators that
**order** values could not consume the second shape -- `rank(volatility(days=w))` and
`rank(zscore(x))` raised `TypeError` from the rational-only accessor, a mask comparison against a
rational literal failed the same way, and `rank(trailing_mean(...) / volatility(...))` raised the
arithmetic refusal. The strategy family that ranks a risk scale was therefore unusable.

**Ordering gained exact support; arithmetic did not.** The order is total and exact, implemented
once (`library._compare_exact`, exposed as `library.ComparableKey`):

* two non-negative values order by their squares (`a <= b` iff `a**2 <= b**2`); for two non-negative
  surds this is exactly the radicand order (`sqrt` is strictly increasing);
* a negative surd is below every non-negative value; two negative surds order by the radicand
  **reversed**; a zero radicand is the value zero;
* a `Fraction` against a surd compares `Fraction**2` with the radicand in exact `Fraction`
  arithmetic -- never a float, and no decimal beyond `ExactRoot.decimal_string`'s rendering;
* `==` holds between exactly equal surds (same sign and radicand); a surd equals a `Fraction` only
  at a perfect-square radicand (the engine reduces every rational square to a `Fraction`, so an
  engine-produced surd is never equal to a rational).

`ComparableKey` is the exact total-order key; its negation (`-key`) is the descending key the
evaluator's ranking needs, so the PD5 sort `(-value, instrument_id)` works unchanged for both
shapes. It is used by block comparisons (`< <= > >= ==`, including a mask against a rational
literal), `rank`'s cross-section ordering and `zscore`'s entry ordering, and by
`aiquant.search.eval.scores.ranked_cross_section` / `ScoreCell.order_key` (a `rank(x)` score orders
by a surd `x`). Rational-only programs sort exactly as they did before: the certified campaign and
fixture record pins do not move.

The arithmetic boundary is unchanged and fail-closed: every arithmetic node (`+ - * /`, `delta`,
`trailing_mean`, `trailing_sd`, and `sign`/`clip`'s rational read) receiving a surd keeps the
`ValueError` "arithmetic on an exact surd is not used by the reference library". `zscore` over a
cross-section that carries a surd keeps the same refusal, because its mean and sample sd are
arithmetic with no exact rational representation here; a z-score whose **inputs were rational** may
itself return surds, and `rank`/comparisons over those outputs are ordering and stay supported.
Ordering a surd never multiplies, divides, adds or subtracts it.

Tests: `tests/unit/search/test_dsl_surd_order.py` (the sign/radicand cases, rational-vs-surd
squaring, negative surds, mask comparisons, `rank(volatility(days=7))` and `rank(zscore(close))` on
the W-ZE fixture world, the evaluator ranking path, the arithmetic refusal, determinism, and one
real P1-REAL-0009 decision day compared with an independent exact sort of the radicands). The
certified byte-identity pins are `tests/unit/campaigns/test_c6_rounds.py` and
`tests/unit/phase1/test_phase1_record.py`.
