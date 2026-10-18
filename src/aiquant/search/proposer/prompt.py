"""The [G p.28] proposal prompt: discovery-only summaries and the recorded feedback payload only.

Authority: [G p.28] (the proposer's request and the hypothesis card: "The proposer may see discovery
diagnostics: missingness, exposure, costs, a fixed scorecard and reasons for rejection"), PD53-PD55
(``docs/plan_phase1.md``) and the [G p.28] process contract frozen in ``docs/search_protocol.md``
section 9. [G p.21]: "It receives no validation ranking or holdout metrics"; PD55 and the spec leaf
``search.validation_feedback_to_proposer: forbidden`` fix that as a rule.

**Isolation is typed, not conventional.** :func:`build_prompt` accepts exactly two content inputs:

* :class:`aiquant.holdout.seal.ProposerContext` - C1's PD51 proposer context, whose closed field set
  and recursive redaction (every mapping key, sequence element and string) make a validation or
  holdout *value* unrepresentable: there is no key it could be assigned to, and
  :func:`aiquant.holdout.seal.build_proposer_context` refuses a payload that names one. The envelope
  re-checks the runtime type, so a raw mapping cannot be passed in place of the redacted context
  (``PROMPT_CONTEXT_NOT_REDACTED``);
* :class:`aiquant.campaigns.interfaces.FeedbackPayload` - the campaign's **recorded** feedback
  payload ([G p.28]: frequency and content are part of the search algorithm and are recorded per
  campaign, PD40).

Nothing else reaches the builder, and the rendered request embeds the summary as canonical JSON, so
the discovery block of the prompt is exactly the redacted summary and cannot carry a second channel.

The request block (schema v2) also publishes the **input vocabularies** the model cannot otherwise
know: the evaluator's readable fields and the compiler's frozen window grid
(:attr:`ProposalLimits.readable_fields` / :attr:`ProposalLimits.window_grid_days`), so a declared
source can be executable under the pipeline's pre-evaluation availability check
(``docs/phase1_llm_proposer.md`` section 9; P1-REAL-0001 ran zero evaluations without them). The
same block is what the fixed text's budget paragraph points at: the draw ceilings are named as the
request's ``limits`` keys, and their values and the start list reach the model only through
``limits`` - no ceiling, and no family name, is baked into the policy text
(``docs/phase1_llm_proposer.md`` section 10; ``specs/lpr_design.md`` section 9).

The response contract is the [G p.28] hypothesis card. Every one of the seven card fields must be
**present** in a proposal; a field may be null only with a non-empty reason (the 0C record's
nullable-with-reason discipline, plan ambiguity 9). An omitted field is a typed refusal
(:class:`aiquant.search.proposer.errors.ProposerRefusal`), never a silent default.

**Each field is either-or, never both.** A card field is either a stated value (its
``null_reason`` null or omitted) or ``value: null`` with a non-empty ``null_reason``; a field that
carries a value and a reason together is refused (``CARD_REASON_WITHOUT_NULL``). The fixed text
states that rule explicitly (policy v6, 2026-10-17): P1-REAL-0009's third attempt refused after
three identical malformed card shapes because the prompt never said it, while the answer sketch
beside it showed both keys (``docs/phase1_llm_proposer.md`` section 13; ``specs/lpr_design.md``
section 12). The parser is the recording and is unchanged.

**The grammar's negation form is stated in the fixed text.** The DSL has no unary minus: ``-`` is a
binary operator, and a minus attached to a digit is a literal sign, so ``rank(-momentum(...))`` is
refused while ``rank(0 - momentum(...))`` and ``rank(momentum(...) * -1)`` compile. P1-REAL-0009's
record carried four compile refusals - all the reversal family, all this shape - so one of the four
[G p.28] start-list families was systematically un-compilable as the model naturally wrote it
(policy v7, 2026-10-17). The fixed text now appends one sentence teaching both accepted forms and an
inline example (``docs/phase1_llm_proposer.md`` section 14; ``specs/lpr_design.md`` section 13).
The grammar, the compiler and the parser are untouched: the un-negated form still refuses with the
same code and detail.

**The expressibility constraint is stated in the fixed text.** The panel's readable vocabulary is
``close``/``eligible``/``quote_volume``, and no variant can read the funding fields the DSL grammar
declares; the last four real campaigns (P1-REAL-0008..0011) drew the funding family ~2 of every 8
proposals and evaluated none of them - invented operators refused at compile (0011's
``funding_rate_average``) or an unavailable input refused by the pipeline's screen (0010's
``funding_rate``). D154 keeps the frozen four-family [G p.28] start list published **verbatim** in
the request, so the fixed text now **explains** the v4 clause "wherever the published
``available_inputs`` vocabulary can express them": the block is the closed vocabulary, a family
needing an input outside it cannot become a variant, and such a proposal - or one inventing an
operator - is refused before evaluation and spends draw budget for nothing (policy v8, 2026-10-17;
``docs/phase1_llm_proposer.md`` section 15; ``specs/lpr_design.md`` section 14). The sentence names
no family and forbids none; the request block and the start-list publication are untouched.

**The at-least-one-variant rule is stated in the fixed text.** P1-REAL-0014 ran round 1 fully and
then refused in round 2 with ``RESPONSE_MALFORMED: hypotheses[3] declares no variants; a hypothesis
declares at least one`` (RC=3): the fixed text said a hypothesis "declares its variants" but never
stated the minimum, the parser has always refused an empty ``variants`` list, and
``RESPONSE_MALFORMED`` is re-askable - so the model returned the same shape on every attempt. One
sentence now follows the seven-field card list: every hypothesis must declare at least one variant
in its ``variants`` list, and a hypothesis that declares none is refused and re-asked (policy v9,
2026-10-17; ``docs/phase1_llm_proposer.md`` section 16; ``specs/lpr_design.md`` section 15). The
parser, the response sketch, ``REASK_REFUSALS`` and the attempt cap are untouched.

**The declared-symbol converse rule is stated in the fixed text.** P1-REAL-0015 (A0008) and
P1-REAL-0017 (A0008) each recorded ``evaluation_failed:EvaluationInputError``: the compiled
program read a symbol (``funding_rate_30d`` / ``funding_rate_lag``) that the variant never
declared in ``declared_parameters``, and the D155 binding guard refused it at the walk - correctly,
and the draw was wasted ([G p.27]: "The funding cap has to be declared before evaluation"). The
fixed text's ``declared_parameters`` paragraph was one-directional: it said a declared symbol must
be one the source uses, never that every symbol the source reads outside the declared readable
fields and the frozen operator set must be declared. One sentence now completes the rule: such a
symbol must appear in ``declared_parameters`` with an exact numeric value, and a variant whose
``source`` reads an undeclared symbol is refused before or at evaluation, never defaulted or read
from the panel (policy v10, 2026-10-17; ``docs/phase1_llm_proposer.md`` section 17;
``specs/lpr_design.md`` section 16). The parser, the compiler, the binding guard, the response
sketch, ``REASK_REFUSALS`` and the attempt cap are untouched.

**The windowed-field form and the closed operator set are stated in the fixed text.** P1-REAL-0022's
re-run drew the funding family and was compile-refused three times of six: twice the model wrote
``sum(...)`` - which is not in the frozen operator set - and once it wrote a bare
``past_funding_sum``, whose window the grammar requires explicitly
(``WINDOW_UNIT_NOT_EXPLICIT``: "write ``past_funding_sum(days=<n>)``"). The request publishes the
readable-field *names* and the window grid but nowhere publishes the calling convention of the two
windowed fields or the closed operator set, so the model could not know either fact. One paragraph
now states both: ``past_funding_sum(days=<n>)`` is the exact sum of ``funding_rate`` over the last
n completed days and ``volatility(days=<n>)`` the trailing sample standard deviation of ``ret_1d``,
each read only with a grid day count; and the frozen operator set is enumerated with
``past_funding_sum`` named the only summing primitive (policy v11, 2026-10-17;
``docs/phase1_llm_proposer.md`` section 18; ``specs/lpr_design.md`` section 17). The grammar, the
compiler, the binding guard, the response sketch, ``REASK_REFUSALS`` and the attempt cap are
untouched.

**The rolling operators' calling conventions are stated in the fixed text.** P1-REAL-0026 (the first
campaign on gpt-6.1-sol) recorded ten compile refusals of one shape: the model wrote
``lag(close, days=2)``, generalizing the v11 paragraph's ``days=`` from the windowed fields to
``lag``, which takes its shift as ``n=`` (the grammar's refusal: "lag needs a non-negative integer
shift, got None"). One sentence now states the four rolling signatures - ``lag(x, n=<integer>)``,
``trailing_mean(x, days=<n>)``, ``trailing_sd(x, days=<n>)``, ``delta(x, days=<n>)`` - and that a
rolling call without its window or with the wrong argument name is refused before evaluation
(policy v12, 2026-10-18; ``docs/phase1_llm_proposer.md`` section 19; ``specs/lpr_design.md``
section 18). The grammar, the compiler, the binding guard, the response sketch,
``REASK_REFUSALS`` and the attempt cap are untouched.

**The gross-limit literal rule is stated in the fixed text.** P1-REAL-0027 (v12's campaign) recorded
sixteen compile refusals of one shape: ``gross_limit must be a decimal literal, got 'cap'``. The
model declared ``cap: 49/50`` and wrote ``gross_limit: cap``; the parse stage (C2's deliberate
reading, ``specs/c2_design.md`` FR-6) refuses a symbol in any block key, and the draw was wasted.
One sentence now states that ``gross_limit`` is a decimal literal written in the source, never a
declared symbol, and that a tunable threshold belongs in the mask or the score (policy v13,
2026-10-18; ``docs/phase1_llm_proposer.md`` section 20; ``specs/lpr_design.md`` section 19). The
grammar, the compiler, the binding guard, the response sketch, ``REASK_REFUSALS`` and the attempt
cap are untouched.

**The expression-depth limit is stated in the fixed text.** P1-REAL-0028 recorded fourteen
``EXPRESSION_DEPTH_EXCEEDED`` refusals (depth 5 or 6 > 4) - nested masks such as
``AND -> == -> sign -> trailing_mean -> ret_1d`` and scores such as ``rank -> / -> * ->
trailing_mean -> quote_volume``. The depth is counted as nodes on any root-to-leaf path (leaf
included) and the frozen protocol fixes it at 4; the fixed text never said either. One sentence now
states the limit, the counting rule and two boundary examples (policy v14, 2026-10-18;
``docs/phase1_llm_proposer.md`` section 21; ``specs/lpr_design.md`` section 20). The grammar, the
compiler, the binding guard, the response sketch, ``REASK_REFUSALS`` and the attempt cap are
untouched.

**The exact-surd boundary is stated in the fixed text.** P1-REAL-0029 recorded three
``arithmetic on an exact surd`` evaluation failures (``trailing_mean(...) / volatility(...)``), and
the library's own rule - surds order exactly but never combine arithmetically - was stated nowhere.
One sentence now says it: ``volatility(days=<n>)``, ``trailing_sd(x, days=<n>)`` and ``zscore(x)``
are exact values that may be irrational; rank them or compare them to a literal, but never use them
inside arithmetic (policy v15, 2026-10-18; ``docs/phase1_llm_proposer.md`` section 22;
``specs/lpr_design.md`` section 21). The library, the grammar, the response sketch,
``REASK_REFUSALS`` and the attempt cap are untouched.

**The operand-type rule is stated in the fixed text.** P1-REAL-0032 recorded two
``TYPE_INCOMPATIBLE_ADDITIVE`` refusals (``- requires identical operand types (T2): return vs
dimensionless_score``): the model subtracted a dimensionless score from a raw return. The type
system has always required identical units in arithmetic (a return combines only with a return; a
funding rate combines with neither, and ``rank``/``zscore``/``sign`` yield dimensionless scores),
but the fixed text never said so. One sentence now states the rule and the rank-each-side rewrite
(policy v16, 2026-10-18; ``docs/phase1_llm_proposer.md`` section 23; ``specs/lpr_design.md``
section 22). The grammar, the compiler, the binding guard, the response sketch,
``REASK_REFUSALS`` and the attempt cap are untouched.

**The PD52 neighborhood budget is stated in the fixed text.** P1-REAL-0035 refused at the end of a
75-minute campaign because one candidate's declared windows and parameters construct 9 slots
against PD52's cap of 8 (2 interior windows x 2 + 2 parameters x 2 + 1 universe variant) - the
model could not know the budget. One sentence now states the construction (each declared window up
to 2 slots, each parameter 2, plus one universe variant) and the practical maxima (3 windows with no
parameters, 2 with one, 1 with two); policy v17, 2026-10-18 (``docs/phase1_llm_proposer.md``
section 24; ``specs/lpr_design.md`` section 23). The construction and the cap are untouched.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Final, cast

from aiquant.campaigns.interfaces import (
    FeedbackPayload,
    HypothesisCard,
    Proposal,
    ProposerRequest,
    Variant,
)
from aiquant.holdout.seal import ProposerContext, SealedAccessError, build_proposer_context
from aiquant.search.dsl import field_spec
from aiquant.search.eval.features import PANEL_FIELDS
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.spec import SearchSpec, canonical_json

__all__ = [
    "CARD_FIELDS",
    "CRITIC_CHECKS_DECLARED",
    "PROMPT_SCHEMA_VERSION",
    "REQUEST_CLOSE",
    "REQUEST_OPEN",
    "START_LIST_FAMILIES",
    "SYSTEM_PROMPT",
    "Prompt",
    "PromptEnvelope",
    "ProposalLimits",
    "build_prompt",
    "canonical_prompt_hash",
    "card_from_mapping",
    "parse_response",
    "redacted_feedback",
    "variant_from_mapping",
]

#: The prompt schema version: the wire shape of the request block (and therefore of every prompt
#: hash). **v2 (2026-10-16)** adds the top-level ``available_inputs`` section (the readable-field
#: vocabulary and the frozen window grid); v1 was the initial P1 request. A schema change versions
#: the *shape*; a change to the prompt text is a new ``proposer_policy_version`` ([G p.25], PD53) -
#: the two move independently.
PROMPT_SCHEMA_VERSION: Final = "p1-proposal-request-v2"

#: The delimiters of the machine-readable request inside the user message. The in-process fake
#: provider reads this block; a real provider sees it as part of the prompt.
REQUEST_OPEN: Final = "<proposal_request>"
REQUEST_CLOSE: Final = "</proposal_request>"

#: The seven [G p.28] card fields in the frozen ``proposer.hypothesis_card_fields`` order. The
#: constant is a declared copy of the spec leaf; :meth:`ProposalLimits.from_spec` refuses drift.
CARD_FIELDS: Final[tuple[str, ...]] = (
    "what_is_predicted",
    "over_what_horizon",
    "why_the_effect_might_exist",
    "why_it_survives_costs",
    "which_population",
    "what_would_refute_it",
    "which_known_factor_could_explain_it",
)

#: The four frozen critic checks ([G p.28]; ``proposer.critic_checks``), in the spec's order. The
#: declared copy is cross-checked against the spec leaf and the scripted critic by the test suite.
CRITIC_CHECKS_DECLARED: Final[tuple[str, ...]] = (
    "mechanism_coherence",
    "already_represented",
    "dependent_on_unavailable_inputs",
    "falsifiability",
)

#: The [G p.28] start list: "Start with trend, cross-sectional momentum, reversal with cost limits,
#: and past-funding interactions." The prompt declares it as the permitted opening families; the
#: test suite asserts it agrees with the scripted proposer's own list.
START_LIST_FAMILIES: Final[tuple[str, ...]] = (
    "trend",
    "cross_sectional_momentum",
    "reversal_with_cost_limit",
    "past_funding_interaction",
)

#: The system prompt: fixed, versioned policy text. Changing it changes every prompt hash, so it is
#: a new proposer policy version ([G p.25], PD53). The `declared_parameters` paragraph and the
#: worked variant example are the 2026-10-16 clarification: a live model declared the block key
#: `portfolio` with the category value `top_bottom_quintile` where a tunable symbol with an exact
#: numeric value belongs, so the semantics are now stated and shown (docs/phase1_llm_proposer.md
#: section 8; specs/lpr_design.md). The `available_inputs` paragraph and the example's
#: `quote_volume` mask are the same day's second fix: the first real campaign ran zero evaluations
#: because the model could not know the readable-field vocabulary or the window grid, and the
#: example itself read `past_funding_sum`, which the pipeline's panel does not carry
#: (docs/phase1_llm_proposer.md section 9).
#:
#: **The budget paragraph is the third same-day fix (policy v4).** The seven real campaigns drew 3
#: proposals per round in a single family against `search.hypotheses_max = 20`, and P1-REAL-0007
#: ended on `stopped_family_all_variants_failed` with 2 unique evaluations of 1,000: "Propose at
#: most the declared number of hypotheses" read as a licence to draw small. The paragraph now names
#: the **request's own** `limits` keys - never a literal, so no ceiling is baked into fixed text and
#: no stale 20 can contradict the block beside it - says the budget is there to be used, qualifies
#: family diversity by what the published `available_inputs` vocabulary can express (at v4 the
#: funding family was not expressible in the panel; since the funding panel landed, 2026-10-17, it
#: is - `specs/funding_panel_design.md`), and carries [G p.28]'s own quality bar: "not a target to
#: fill with duplicates" (docs/phase1_llm_proposer.md section 10; specs/lpr_design.md section 9).
#:
#: **The scale-aware example is the fourth same-day fix (policy v5).** The example's mask read
#: `quote_volume < cap` with `declared_parameters: [["cap", 0.01]]`, and the prompt never stated
#: `quote_volume`'s scale: the C3 fixture's eligible volumes run 12,000,000..28,800,000 (so the
#: example admits **nothing** there and every rebalance is `per_leg = 0`), the real panel's run from
#: ~1.06e7 (p1) to ~8.61e8 (p90), and a live model copied the shape (P1-REAL-0007's A0003 declared
#: exactly this `cap` and refused at the then-unbound symbol). With the binding machinery merged the
#: example's *values* are load-bearing, so the example is now a liquidity **floor**
#: (`mask: eligible AND quote_volume > floor`, `declared_parameters: [["floor", 1000000]]`, named
#: `trend_floor`) and the availability paragraph states the measure: "`quote_volume` is a per-day
#: USD-notional measure (order 10^6 to 10^9 on this panel): a mask threshold over it is chosen on
#: that scale, and a threshold like 0.01 is off-scale - it admits nothing that trades." Everything
#: else of the example is byte-for-byte unchanged; the floor's value is a package-declared
#: illustration value, recorded for ratification (docs/phase1_llm_proposer.md section 11;
#: specs/lpr_design.md section 10).
#:
#: **The card field's either-or rule is the fifth fix (policy v6, 2026-10-17).** P1-REAL-0009's
#: third attempt refused in seconds with ``CARD_REASON_WITHOUT_NULL``
#: (``hypotheses[3].card.what_is_predicted states a value and a null_reason together``) after the
#: bounded re-ask policy had spent three attempts: the live model returned the same malformed card
#: shape every time. The fixed text never stated that exactly one of ``value``/``null_reason`` may
#: be populated per field, while the answer sketch beside it showed both keys and invited filling
#: both. The v5 sentence that stated only the null branch ("A field you cannot state is null WITH a
#: non-empty reason string; an omitted field is refused.") is replaced by one explicit either-or
#: sentence that carries both halves - a stated value with its ``null_reason`` null or omitted, or
#: ``value`` null with a non-empty ``null_reason``, never both, each malformed shape refused and
#: re-asked - and the parser, the response sketch, ``REASK_REFUSALS`` and the attempt cap are
#: untouched (docs/phase1_llm_proposer.md section 13; specs/lpr_design.md section 12).
#:
#: **The negation form is the sixth fix (policy v7, 2026-10-17).** P1-REAL-0009's record (D166)
#: carried four compile refusals, all the reversal family, every one ``UNRESTRICTED_CODE_EXECUTION:
#: malformed expression: unexpected token '-'``: the live model writes ``rank(-momentum(close,
#: days=2))`` and the frozen grammar has no unary minus (``-`` is a binary operator; a minus
#: attached to a digit is a literal sign), so one of the four [G p.28] start-list families was
#: systematically un-compilable as the model naturally writes it (the same shape accounts for 4 of
#: 8 proposals in P1-REAL-0008 and -0009). The ruling (D166, the D165 precedent) teaches the form
#: in the fixed text and leaves the frozen C2 grammar/compiler untouched. One sentence is appended
#: after the variant-source paragraph's own sentences: the language already accepts ``0 - X`` and
#: ``X * -1``, and the inline example ``rank(0 - momentum(close, days=2))`` compiles through the
#: real compiler and evaluates on the C3 fixture world
#: (tests/unit/search/test_p1_negation_form.py). Every existing sentence stays byte-for-byte: the
#: [G p.28] text, the v4 nudge, the v5 scale sentence and the v6 either-or rule
#: (docs/phase1_llm_proposer.md section 14; specs/lpr_design.md section 13).
#:
#: **The expressibility constraint is the seventh fix (policy v8, 2026-10-17).** The last four real
#: campaigns drew the funding family ~2 of every 8 proposals and evaluated none of them:
#: P1-REAL-0011 recorded two compile refusals, both ``past_funding_interaction`` inventing
#: ``funding_rate_average``; P1-REAL-0010 recorded one feasibility refusal reading ``funding_rate``
#: (the decision panel carries only ``close``/``eligible``/``quote_volume``); P1-REAL-0009 recorded
#: two funding compile refusals (of four; the other two were the v7 unary minus), and P1-REAL-0008's
#: ``pipeline_exits`` recorded four compile refusals of eight without attributing them. D154 keeps
#: the frozen four-family [G p.28] start list published **verbatim** in the request, so the fixed
#: text gains one factual sentence beside the ``available_inputs`` paragraph: the block is the
#: closed vocabulary a variant's ``source`` may read, a family whose mechanism requires an input
#: outside that set cannot be turned into a variant here, and a proposal naming such an input (or
#: inventing an operator) is refused before evaluation and spends draw budget for nothing. It names
#: no family, forbids none, and explains (never replaces) the v4 diversity clause; the request
#: schema, its content and the start-list publication are untouched
#: (docs/phase1_llm_proposer.md section 15; specs/lpr_design.md section 14). **The funding panel
#: (2026-10-17) closes the data half of that evidence without touching the fixed text**: the
#: decision panel now carries ``funding_rate``/``ret_1d`` and publishes ``past_funding_sum``/
#: ``volatility`` with them, so the family's canonical expression is inside the closed set the v8
#: sentence describes; the sentence stays true (an input outside the set is still refused) and the
#: policy version stays v10 (specs/funding_panel_design.md; the acceptance test is
#: tests/unit/search/test_p1_expressibility.py::test_the_sentence_is_factual_about_the_machinery).
#:
#: **The PD52 neighborhood budget is the sixteenth fix (policy v17, 2026-10-18).** P1-REAL-0035
#: refused at the end of a 75-minute campaign: one candidate's declared windows and parameters
#: construct 9 slots against the cap of 8 (2 interior windows x 2 + 2 parameters x 2 + 1 universe
#: variant). The construction and the cap are the protocol's; the fixed text never stated the
#: budget. One sentence now states it, with the practical maxima (3 windows with no parameters, 2
#: with one, 1 with two). Placed after the type sentence. The construction, the cap and the
#: compiler are untouched; every earlier sentence stays byte-for-byte
#: (docs/phase1_llm_proposer.md section 24; specs/lpr_design.md section 23).
#:
#: **The operand-type rule is the fifteenth fix (policy v16, 2026-10-18).** P1-REAL-0032 recorded
#: two ``TYPE_INCOMPATIBLE_ADDITIVE`` refusals ("- requires identical operand types (T2): return vs
#: dimensionless_score"): a raw return combined with a dimensionless score. The type system has
#: always required identical units (a return combines only with a return; a funding rate combines
#: with neither; rank/zscore/sign yield dimensionless scores); the fixed text never said so. One
#: sentence now states the rule and the rank-each-side rewrite. Placed after the surd sentence. The
#: grammar, the compiler, the binding guard, the response sketch, ``REASK_REFUSALS`` and the
#: attempt cap are untouched; every earlier sentence stays byte-for-byte
#: (docs/phase1_llm_proposer.md section 23; specs/lpr_design.md section 22).
#:
#: **The exact-surd boundary is the fourteenth fix (policy v15, 2026-10-18).** P1-REAL-0029
#: recorded three ``arithmetic on an exact surd`` evaluation failures; the library orders surds
#: exactly (D193's fix) but refuses arithmetic on them, and the fixed text said neither. One
#: sentence now states the boundary: ``volatility``/``trailing_sd``/``zscore`` may be ranked or
#: compared to a literal, never used inside arithmetic. Placed after the depth sentence. The
#: library, the grammar, the response sketch, ``REASK_REFUSALS`` and the attempt cap are
#: untouched; every earlier sentence stays byte-for-byte
#: (docs/phase1_llm_proposer.md section 22; specs/lpr_design.md section 21).
#:
#: **The expression-depth limit is the thirteenth fix (policy v14, 2026-10-18).** P1-REAL-0028
#: recorded fourteen ``EXPRESSION_DEPTH_EXCEEDED`` refusals (depth 5 or 6 > 4). The depth is the
#: number of nodes on any root-to-leaf path, leaf included (``_max_depth``); the frozen spec fixes
#: it at 4; the fixed text said neither. One sentence now states the limit, the counting rule and
#: two boundary examples (depth-3 and depth-4 compile; a depth-5 mask path is the recorded refusal
#: shape). Placed after the gross-limit sentence. The grammar, the compiler, the binding guard,
#: the response sketch, ``REASK_REFUSALS`` and the attempt cap are untouched; every earlier
#: sentence stays byte-for-byte (docs/phase1_llm_proposer.md section 21; specs/lpr_design.md
#: section 20).
#:
#: **The gross-limit literal rule is the twelfth fix (policy v13, 2026-10-18).** P1-REAL-0027
#: recorded sixteen compile refusals of one shape: ``gross_limit must be a decimal literal, got
#: 'cap'``. The model declared ``cap: 49/50`` and wrote ``gross_limit: cap``; a block key is a
#: structural declaration (``specs/c2_design.md`` FR-6: the parse stage refuses a symbol in every
#: declaration position), and the draw was wasted. One sentence now states that ``gross_limit`` is
#: a decimal literal written in the source - never a declared symbol - and that a tunable threshold
#: belongs in the mask or the score. Placed after the rolling-signatures sentence. The grammar, the
#: compiler, the binding guard, the response sketch, ``REASK_REFUSALS`` and the attempt cap are
#: untouched; every earlier sentence stays byte-for-byte
#: (docs/phase1_llm_proposer.md section 20; specs/lpr_design.md section 19).
#:
#: **The rolling operators' calling conventions are the eleventh fix (policy v12, 2026-10-18).**
#: P1-REAL-0026's ten compile refusals are one shape: ``lag(close, days=2)`` - the model
#: generalized v11's ``days=`` from the windowed fields to ``lag``, which takes ``n=``
#: (``lag needs a non-negative integer shift, got None``). One sentence now states the four rolling
#: signatures - ``lag(x, n=<integer>)``, ``trailing_mean(x, days=<n>)``, ``trailing_sd(x,
#: days=<n>)``, ``delta(x, days=<n>)`` - and that a rolling call without its window or with the
#: wrong argument name is refused before evaluation. Placed after the v11 operator-set paragraph.
#: The grammar, the compiler, the binding guard, the response sketch, ``REASK_REFUSALS`` and the
#: attempt cap are untouched; every earlier sentence stays byte-for-byte
#: (docs/phase1_llm_proposer.md section 19; specs/lpr_design.md section 18).
#:
#: **The windowed-field form and the closed operator set are the tenth fix (policy v11,
#: 2026-10-17).** P1-REAL-0022's re-run drew the funding family and was compile-refused three times
#: of six: twice ``'sum' is not a frozen operator`` (cross_sectional_momentum,
#: reversal_with_cost_limit) and once a bare ``past_funding_sum`` ->
#: ``WINDOW_UNIT_NOT_EXPLICIT`` ("write ``past_funding_sum(days=<n>)`` so the window is explicit").
#: The request's ``available_inputs`` published the field names and the grid only; the calling
#: convention of the windowed fields and the operator set were stated nowhere in the fixed text.
#: One paragraph now states both, placed after the ``quote_volume`` scale sentence and before the
#: ``declared_windows_days`` paragraph: the two windowed fields are written with an explicit grid
#: window (``past_funding_sum`` = the exact sum of ``funding_rate``, ``volatility`` = the trailing
#: sample standard deviation of ``ret_1d``) and a bare mention is refused; the frozen operator set
#: (``lag``, ``trailing_mean``, ``trailing_sd``, ``delta``/``momentum``, ``rank``, ``zscore``,
#: ``sign``, ``clip``, the arithmetic, comparison and boolean operators) is closed, ``sum`` and
#: every other name is not an operator, and ``past_funding_sum(days=<n>)`` is the only summing
#: primitive. The grammar, the compiler, the binding guard, the response sketch,
#: ``REASK_REFUSALS`` and the attempt cap are untouched; the [G p.28] text, the v4 nudge, the v5
#: scale sentence, the v6 either-or rule, the v7 negation sentence, the v8 expressibility
#: sentence, the v9 at-least-one-variant sentence and the v10 declared-symbol sentence stay
#: byte-for-byte (docs/phase1_llm_proposer.md section 18; specs/lpr_design.md section 17).
#:
#: **The declared-symbol converse rule is the ninth fix (policy v10, 2026-10-17).** P1-REAL-0015
#: (A0008) and P1-REAL-0017 (A0008) each recorded ``evaluation_failed:EvaluationInputError``: the
#: compiled program read a symbol (``funding_rate_30d`` / ``funding_rate_lag``) the variant never
#: declared, and the D155 binding guard refused it at the walk - correctly, and the draw was
#: wasted. The ``declared_parameters`` paragraph was one-directional (a declared symbol must be one
#: the source uses); it never stated the converse - every symbol a ``source`` reads outside the
#: declared readable fields and the frozen operator set must be declared with an exact value, and
#: an undeclared one is refused before or at evaluation, never defaulted or read from the panel.
#: One sentence now completes the rule, placed after the one-directional sentence and before the
#: block-keys sentence. The parser, the compiler, the binding guard, the response sketch,
#: ``REASK_REFUSALS`` and the attempt cap are untouched; the [G p.28] text, the v4 nudge, the v5
#: scale sentence, the v6 either-or rule, the v7 negation sentence, the v8 expressibility sentence
#: and the v9 at-least-one-variant sentence stay byte-for-byte
#: (docs/phase1_llm_proposer.md section 17; specs/lpr_design.md section 16).
#:
#: **The at-least-one-variant rule is the eighth fix (policy v9, 2026-10-17).** P1-REAL-0014 ran
#: round 1 fully and then refused in round 2 with ``RESPONSE_MALFORMED: hypotheses[3] declares no
#: variants; a hypothesis declares at least one`` (RC=3). The fixed text said only "declares its
#: variants" - never the minimum - while ``parse_response`` has always refused an empty
#: ``variants`` list and ``RESPONSE_MALFORMED`` is in ``REASK_REFUSALS``, so every re-ask returned
#: the same malformed shape. One sentence now follows the seven-field card list: every hypothesis
#: must declare at least one variant in its ``variants`` list, and a hypothesis that declares none
#: is refused and re-asked. The parser, the response sketch, ``REASK_REFUSALS``, the attempt cap
#: and the request block are untouched; the [G p.28] text, the v4 nudge, the v5 scale sentence,
#: the v6 either-or rule, the v7 negation sentence and the v8 expressibility sentence stay
#: byte-for-byte (docs/phase1_llm_proposer.md section 16; specs/lpr_design.md section 15).
SYSTEM_PROMPT: Final = (
    "You are the hypothesis proposer of a preregistered quantitative research protocol "
    "([G p.28]). You see only the discovery-region summary and the recorded feedback payload in "
    "the request, and you must not assume any other information exists.\n"
    "The request's `limits` declare this request's budget: up to `max_hypotheses` distinct "
    "hypotheses, each with up to `max_variants_per_hypothesis` declared variants (the [G p.28] "
    "pilot ceilings). Use that budget: proposing several distinct, independently reasoned "
    "hypotheses is preferred to one, and diversity across the declared start-list families is "
    "encouraged wherever the published `available_inputs` vocabulary can express them. Those "
    "ceilings are a suggested pilot ceiling, not a target to fill with duplicates ([G p.28]): "
    "every hypothesis still carries its own reasoning.\n"
    "Each hypothesis names one family from the declared start list, declares its variants, and "
    "carries the seven-field hypothesis card:\n"
    "  what_is_predicted, over_what_horizon, why_the_effect_might_exist, why_it_survives_costs, "
    "which_population, what_would_refute_it, which_known_factor_could_explain_it.\n"
    "Every hypothesis must declare at least one variant in its `variants` list; a hypothesis that "
    "declares none is refused and re-asked.\n"
    "Every card field must be present in your response. Each card field is either a stated value "
    "with its `null_reason` null or omitted, or `value` null with a non-empty `null_reason` - "
    "never both; a field that carries a value and a `null_reason` together is refused and "
    "re-asked, and so is an omitted field. A story written after seeing a winning chart is not a "
    "rationale ([G p.28]).\n"
    "Each variant carries a DSL source built only from the declared primitives, and declares its "
    "windows (in days, on the frozen window grid) and its parameters BEFORE any evaluation "
    "([G p.27, 29]). Proposal text is a declared input to a deterministic evaluator: no model "
    "invents a result ([G p.28]). The DSL has no unary minus: to negate a score, write `0 - X` or "
    "multiply by the literal `-1`, e.g. `rank(0 - momentum(close, days=2))`.\n"
    "The request's `available_inputs` declares the readable fields and the frozen window grid: a "
    "`source` may read only those fields, and every window it declares must be a grid day count - "
    "anything else is refused before evaluation ([G p.27, 29]). The request's `available_inputs` "
    "block is the closed vocabulary a variant's `source` may read: a start-list family whose "
    "mechanism requires an input outside that set cannot be turned into a variant here, and a "
    "proposal that names such an input - or invents an operator - is refused before evaluation "
    "and spends draw budget for nothing. `quote_volume` is a per-day "
    "USD-notional measure (order 10^6 to 10^9 on this panel): a mask threshold over it is chosen "
    "on that scale, and a threshold like 0.01 is off-scale - it admits nothing that trades.\n"
    "Two published fields carry a trailing window and are written with it explicitly: "
    "`past_funding_sum(days=<n>)` is the exact sum of `funding_rate` over the n completed days "
    "before the decision, and `volatility(days=<n>)` is the trailing sample standard deviation of "
    "`ret_1d` over that window; both are read only with a grid day count, and a bare mention of "
    "either is refused before evaluation because the window would be implicit. The frozen operator "
    "set is closed: `lag`, `trailing_mean`, `trailing_sd`, `delta` (also written `momentum`), "
    "`rank`, `zscore`, `sign`, `clip`, the arithmetic operators + - * /, the comparisons "
    "< <= > >= ==, and AND, OR, NOT; a call to any other name - `sum`, `mean`, `std`, `min`, `max` "
    "included - is not an operator and is refused, and `past_funding_sum(days=<n>)` is the only "
    "summing primitive.\n"
    "The rolling operators take their arguments explicitly: `lag(x, n=<integer>)` shifts a series "
    "by a whole number of decisions (its argument is `n`, never `days`), and "
    "`trailing_mean(x, days=<n>)`, `trailing_sd(x, days=<n>)` and `delta(x, days=<n>)` take a grid "
    "window as `days`; a rolling call without its window or with the wrong argument name is "
    "refused before evaluation.\n"
    "`gross_limit` is written as a decimal literal in the source itself (for example "
    "`gross_limit: 0.98`), never as a declared symbol: a block key is a structural declaration, a "
    "symbol there is refused before evaluation, and a tunable threshold belongs in the mask or the "
    "score (for example `mask: eligible AND quote_volume > floor` with `floor` declared).\n"
    "Every source expression stays within the frozen depth limit: at most 4 nodes on any "
    "root-to-leaf path, counting the leaf. `rank(trailing_mean(ret_1d, days=7))` is depth 3 and "
    "`rank(0 - lag(close, n=2))` is depth 4; `AND -> == -> sign -> trailing_mean -> ret_1d` is "
    "depth 5 and is refused - split a deep condition into separate conjuncts or drop a wrapper.\n"
    "`volatility(days=<n>)`, `trailing_sd(x, days=<n>)` and `zscore(x)` are exact values that may "
    "be irrational: rank them or compare them to a literal (their ordering is exact), but never "
    "use them inside arithmetic (+ - * /) - `trailing_mean(...) / volatility(...)` is refused at "
    "evaluation; rank the raw series instead.\n"
    "Arithmetic requires operands of the same unit: a return combines only with a return (a "
    "funding rate is neither), and `rank`, `zscore` and `sign` produce dimensionless scores that "
    "combine only with other scores. To combine a funding rate with a return, rank each side "
    "separately - `rank(0 - past_funding_sum(days=7)) - rank(ret_1d)` - never add a raw funding "
    "rate to a return.\n"
    "The PD52 neighborhood must stay within 8 slots: each declared window contributes up to 2 "
    "slots (its grid neighbours), each declared parameter 2, and one universe variant is added - "
    "so declare at most 3 windows with no parameters, 2 with one parameter, and 1 with two; a "
    "declaration that constructs more than 8 slots is refused before evaluation.\n"
    "`declared_windows_days` is a list of whole day counts drawn from the request's window grid, "
    'e.g. [2, 7]: never a unit-suffixed string like "2d" and never a word. `declared_parameters` '
    "carries the variant's tunable symbols and nothing else, each as [symbol, value] with an exact "
    'numeric value (a JSON number like 0.01, or a decimal string like "0.01"); the symbol is one '
    "the variant's `source` uses. Every symbol a `source` reads that is not a declared readable "
    "field or a frozen operator must appear in `declared_parameters` with an exact numeric value; "
    "a variant whose `source` reads an undeclared symbol is refused before or at evaluation, never "
    "defaulted or read from the panel. "
    "The block keys (strategy, score, mask, portfolio, gross_limit, "
    "decision, execution) and descriptive categories (a portfolio name, a decision time, an "
    "execution rule) are never declared parameters: those structural choices are written in "
    "`source`, where the protocol declares them ([G p.27]'s example declares "
    "`portfolio: top_bottom_quintile` in the source and the cap as the tunable symbol `cap`). "
    "Example variant:\n"
    '{"name": "trend_floor", "source": "strategy: trend_v1\\n'
    "score: rank(momentum(close, days=2d))\\n"
    "mask: eligible AND quote_volume > floor\\n"
    "portfolio: top_bottom_quintile\\ngross_limit: 0.98\\ndecision: daily_00_UTC\\n"
    'execution: next_hour_with_delay_costs\\n", "declared_windows_days": [2], '
    '"declared_parameters": [["floor", 1000000]]}\n'
    "Answer with one JSON object and nothing else:\n"
    '{"hypotheses": [{"family": str, "card": {<card field>: {"value": str|null, '
    '"null_reason": str|null}, ...}, "variants": [{"name": str, "source": str, '
    '"declared_windows_days": [int], "declared_parameters": [[str, number]]}]}]}'
)


@dataclass(frozen=True, slots=True)
class ProposalLimits:
    """The frozen ceilings a proposal set must respect (read from ``specs/search_spec.yaml``).

    The counts are the [G p.28] pilot budget leaves the campaign path already reads
    (``search.hypotheses_max``, ``proposer.variants_per_hypothesis_max``,
    ``proposer.hard_ceiling_unique_evaluations``); the card and check lists are the frozen
    ``proposer.*`` leaves. :meth:`from_spec` refuses a spec whose card list disagrees with
    :data:`CARD_FIELDS`, so a spec edit cannot silently change the prompt contract.

    ``readable_fields`` and ``window_grid_days`` are the **input vocabularies the request
    publishes** (prompt schema v2): the fields a variant's ``source`` may read - C3's own
    decision-panel vocabulary, :data:`aiquant.search.eval.features.PANEL_FIELDS` - and the frozen
    PD43 window grid (the spec's ``dsl_limits.window_grid_days``, the leaf the C2 compiler reads).
    They are required fields with no defaults: a limits object that does not declare its
    vocabularies cannot silently render a prompt. The P1-REAL-0001 campaign ran zero evaluations
    because the model knew neither; ``docs/phase1_llm_proposer.md`` section 9 is the record.
    """

    max_hypotheses: int
    max_variants_per_hypothesis: int
    unique_evaluations_max: int
    #: The fields the evaluator's decision panel carries (``PANEL_FIELDS``); the pipeline refuses
    #: a compiled program reading anything outside this set (``reliance_on_an_unavailable_input``).
    readable_fields: tuple[str, ...]
    #: The frozen window grid in days (the spec leaf ``dsl_limits.window_grid_days``, PD43).
    window_grid_days: tuple[int, ...]
    card_fields: tuple[str, ...] = CARD_FIELDS
    critic_checks: tuple[str, ...] = CRITIC_CHECKS_DECLARED
    start_list_families: tuple[str, ...] = START_LIST_FAMILIES

    def __post_init__(self) -> None:
        if self.max_hypotheses < 1:
            raise ProposerError(
                f"a prompt declares at least one hypothesis, got {self.max_hypotheses}",
                ProposerRefusal.PROPOSAL_LIMIT_EXCEEDED,
            )
        if self.max_variants_per_hypothesis < 1:
            raise ProposerError(
                "a prompt declares at least one variant per hypothesis, got "
                f"{self.max_variants_per_hypothesis}",
                ProposerRefusal.VARIANT_LIMIT_EXCEEDED,
            )
        if len(set(self.card_fields)) != len(CARD_FIELDS):
            raise ProposerError(
                f"the card field list {self.card_fields!r} is not the frozen seven-field card "
                f"({CARD_FIELDS!r})",
                ProposerRefusal.SPEC_MISMATCH,
            )
        if not self.readable_fields or any(not name.strip() for name in self.readable_fields):
            raise ProposerError(
                f"a prompt publishes a non-empty readable-field vocabulary, got "
                f"{self.readable_fields!r}: a request that declares no readable field teaches "
                "nothing and is refused",
                ProposerRefusal.SPEC_MISMATCH,
            )
        if len(set(self.readable_fields)) != len(self.readable_fields):
            raise ProposerError(
                f"the readable-field vocabulary {self.readable_fields!r} names a field twice",
                ProposerRefusal.SPEC_MISMATCH,
            )
        undeclared = sorted(name for name in self.readable_fields if field_spec(name) is None)
        if undeclared:
            raise ProposerError(
                f"the readable fields {undeclared} are not declared by the frozen DSL grammar; "
                "publishing them would teach a source the parser refuses",
                ProposerRefusal.SPEC_MISMATCH,
            )
        if not self.window_grid_days or any(
            isinstance(day, bool) or not isinstance(day, int) or day < 1
            for day in self.window_grid_days
        ):
            raise ProposerError(
                f"a prompt publishes a non-empty grid of positive whole day counts, got "
                f"{self.window_grid_days!r}",
                ProposerRefusal.SPEC_MISMATCH,
            )
        if list(self.window_grid_days) != sorted(set(self.window_grid_days)):
            raise ProposerError(
                f"the window grid {self.window_grid_days!r} is not strictly ascending: the "
                "published grid is a canonical block, never a reordered copy",
                ProposerRefusal.SPEC_MISMATCH,
            )

    @classmethod
    def from_spec(cls, spec: SearchSpec) -> ProposalLimits:
        """Read the frozen limits from a validated spec tree.

        Raises:
            ProposerError: a leaf disagrees with the frozen card list (``SPEC_MISMATCH``), the
                spec names a critic check this package cannot answer (``CRITIC_CHECK_UNKNOWN``), or
                the window grid is malformed (``SPEC_MISMATCH``) - a spec typo is refused at load
                time, never surfaced as a ``KeyError`` mid-review.
        """
        card_fields = tuple(
            str(field)
            for field in cast(Sequence[object], spec.value("proposer.hypothesis_card_fields"))
        )
        if card_fields != CARD_FIELDS:
            raise ProposerError(
                f"the spec's proposer.hypothesis_card_fields {card_fields!r} differ from the "
                f"frozen card {CARD_FIELDS!r}, so a prompt built from the spec would ask for a "
                "different card than the 0C record stores",
                ProposerRefusal.SPEC_MISMATCH,
            )
        critic_checks = tuple(
            str(check) for check in cast(Sequence[object], spec.value("proposer.critic_checks"))
        )
        unknown = sorted(set(critic_checks) - set(CRITIC_CHECKS_DECLARED))
        if unknown:
            raise ProposerError(
                f"the spec's proposer.critic_checks name {unknown}, which this package has no "
                f"reviewer for; the checks it can answer are {list(CRITIC_CHECKS_DECLARED)}",
                ProposerRefusal.CRITIC_CHECK_UNKNOWN,
            )
        grid: list[int] = []
        for day in cast(Sequence[object], spec.value("dsl_limits.window_grid_days")):
            if isinstance(day, bool) or not isinstance(day, int):
                raise ProposerError(
                    f"the spec's dsl_limits.window_grid_days carries {day!r}, not a whole number "
                    "of days; the prompt publishes the grid the compiler reads, never a coerced "
                    "value",
                    ProposerRefusal.SPEC_MISMATCH,
                )
            grid.append(day)
        return cls(
            max_hypotheses=int(spec.value("search.hypotheses_max")),
            max_variants_per_hypothesis=int(spec.value("proposer.variants_per_hypothesis_max")),
            unique_evaluations_max=int(spec.value("proposer.hard_ceiling_unique_evaluations")),
            readable_fields=PANEL_FIELDS,
            window_grid_days=tuple(grid),
            card_fields=card_fields,
            critic_checks=critic_checks,
        )


def _json_safe(value: object) -> object:
    """The canonical-JSON projection of a summary value (mappings, sequences, scalars).

    A value that is none of those (a ``Fraction`` from a declared cost, say) is rendered as its
    ``str``: the summary is a declared, human-authored block, and the rendering is deterministic
    and part of the prompt hash. Numbers stay numbers so a reader of the prompt sees them exactly.
    """
    if isinstance(value, Mapping):
        return {str(key): _json_safe(child) for key, child in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(child) for child in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def redacted_feedback(feedback: FeedbackPayload) -> FeedbackPayload:
    """Validate the recorded feedback payload through C1's recursive redaction.

    The summary is redacted by *type* (C1's :class:`~aiquant.holdout.seal.ProposerContext`); the
    feedback payload is free text, so it is redacted by the same **machinery**: every string of the
    payload is scanned with C1's recursive rule (mapping keys, sequence elements and text, at every
    depth), and a payload that names validation/holdout information is refused. That closes the one
    free-text channel into the prompt, so "not a convention the caller is trusted to keep" holds
    symmetrically for both inputs ([G p.21]: "It receives no validation ranking or holdout
    metrics"; PD55).

    Raises:
        ProposerError: with ``PROMPT_FEEDBACK_NOT_REDACTED``, chained to C1's own
            :class:`~aiquant.holdout.seal.SealedAccessError`.
    """
    guarded: dict[str, object] = {
        "scorecard": {
            "recorded_feedback_frequency": feedback.frequency,
            "recorded_feedback_content": list(feedback.content),
            "recorded_feedback_rule": feedback.validation_feedback_to_proposer,
        }
    }
    try:
        build_proposer_context(guarded)
    except SealedAccessError as exc:
        raise ProposerError(
            f"the recorded feedback payload names validation/holdout information: {exc}; the "
            "prompt's second input is redacted exactly like the discovery summary",
            ProposerRefusal.PROMPT_FEEDBACK_NOT_REDACTED,
        ) from exc
    return feedback


@dataclass(frozen=True, slots=True)
class PromptEnvelope:
    """One request to the proposer, as the prompt builder consumes it.

    The typed fields are the guarantee: ``summary`` is C1's redacted
    :class:`~aiquant.holdout.seal.ProposerContext` (not a mapping) and ``feedback`` is the recorded
    :class:`~aiquant.campaigns.interfaces.FeedbackPayload`, validated through C1's redaction rule by
    :func:`redacted_feedback`. The constructor re-checks both runtime types and the feedback's
    content, so neither input can smuggle an unredacted payload into the prompt.
    """

    campaign_id: str
    world_id: str
    seed: int
    limits: ProposalLimits
    summary: ProposerContext
    feedback: FeedbackPayload | None = None
    schema_version: str = PROMPT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.summary, ProposerContext):
            raise ProposerError(
                "the prompt's discovery input must be a ProposerContext built by "
                "aiquant.holdout.seal.build_proposer_context (typed redaction); got "
                f"{type(self.summary).__name__}",
                ProposerRefusal.PROMPT_CONTEXT_NOT_REDACTED,
            )
        if self.feedback is not None and not isinstance(self.feedback, FeedbackPayload):
            raise ProposerError(
                "the prompt's feedback input must be the campaign's recorded FeedbackPayload; got "
                f"{type(self.feedback).__name__}",
                ProposerRefusal.PROMPT_CONTEXT_NOT_REDACTED,
            )
        if self.feedback is not None:
            redacted_feedback(self.feedback)

    @classmethod
    def for_request(
        cls,
        request: ProposerRequest,
        *,
        limits: ProposalLimits,
        summary: ProposerContext,
    ) -> PromptEnvelope:
        """The envelope of one :class:`~aiquant.campaigns.interfaces.ProposerRequest`."""
        return cls(
            campaign_id=request.campaign_id,
            world_id=request.world_id,
            seed=request.seed,
            limits=limits,
            summary=summary,
            feedback=request.feedback,
        )

    def as_mapping(self) -> dict[str, object]:
        """The envelope as the canonical JSON object the prompt embeds.

        Schema v2 publishes the input vocabularies in ``available_inputs``: the fields a variant's
        ``source`` may read (the evaluator's decision panel) and the frozen window grid. They are
        the declared rule the model cannot otherwise know, and the pipeline refuses a program
        outside them before evaluation ([G p.29]).
        """
        feedback: dict[str, object] | None = None
        if self.feedback is not None:
            feedback = {
                "frequency": self.feedback.frequency,
                "content": list(self.feedback.content),
                "validation_feedback_to_proposer": self.feedback.validation_feedback_to_proposer,
            }
        return {
            "schema_version": self.schema_version,
            "campaign": {
                "campaign_id": self.campaign_id,
                "world_id": self.world_id,
                "seed": self.seed,
            },
            "limits": {
                "max_hypotheses": self.limits.max_hypotheses,
                "max_variants_per_hypothesis": self.limits.max_variants_per_hypothesis,
                "unique_evaluations_max": self.limits.unique_evaluations_max,
                "card_fields": list(self.limits.card_fields),
                "start_list_families": list(self.limits.start_list_families),
            },
            "available_inputs": {
                "readable_fields": list(self.limits.readable_fields),
                "window_grid_days": list(self.limits.window_grid_days),
            },
            "discovery_summary": {
                "missingness": _json_safe(dict(self.summary.missingness)),
                "exposure": _json_safe(dict(self.summary.exposure)),
                "costs": _json_safe(dict(self.summary.costs)),
                "scorecard": _json_safe(dict(self.summary.scorecard)),
                "rejection_reasons": list(self.summary.rejection_reasons),
                "holdout_access_status": (
                    None
                    if self.summary.holdout_access_status is None
                    else self.summary.holdout_access_status.value
                ),
            },
            "feedback": feedback,
        }


@dataclass(frozen=True, slots=True)
class Prompt:
    """The two messages of one model call (the exact text whose hash is recorded)."""

    system: str
    user: str


def build_prompt(envelope: PromptEnvelope) -> Prompt:
    """Render the prompt: fixed system policy + the canonical request block.

    The user message is prose plus the canonical JSON of :meth:`PromptEnvelope.as_mapping`, so the
    model sees exactly the redacted summary and the recorded feedback payload and nothing else.
    """
    block = canonical_json(cast(Mapping[str, object], envelope.as_mapping()))
    user = (
        "One proposal request follows. Propose the declared hypotheses for this campaign.\n"
        f"{REQUEST_OPEN}\n{block}\n{REQUEST_CLOSE}\n"
    )
    return Prompt(system=SYSTEM_PROMPT, user=user)


def canonical_prompt_hash(prompt: Prompt) -> str:
    """SHA-256 over the canonical JSON of the two messages (the recorded ``prompt_hash``).

    The recipe is the repo's canonical one (:func:`aiquant.search.spec.canonical_json`): sorted
    keys, no whitespace, ASCII. Two runs on identical inputs must produce the same hash, which is
    what makes the record's ``prompt_hash`` regenerate ([G p.25]; plan P1).
    """
    return hashlib.sha256(
        canonical_json({"system": prompt.system, "user": prompt.user}).encode("ascii")
    ).hexdigest()


def _response_object(text: str) -> Mapping[str, object]:
    """The first JSON object in a model response, or a typed refusal.

    A response wrapped in prose or a markdown fence is accepted by taking the outermost braces; a
    response with no JSON object at all refuses (``RESPONSE_MALFORMED``).
    """
    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            parsed: object = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, Mapping):
            return cast(Mapping[str, object], parsed)
    raise ProposerError(
        "the model response carries no JSON object; a response is never parsed by guesswork",
        ProposerRefusal.RESPONSE_MALFORMED,
    )


def _required(mapping: Mapping[str, object], key: str, *, where: str) -> object:
    if key not in mapping:
        raise ProposerError(
            f"{where} omits the required key {key!r}; a missing field is a refusal, never a "
            "silent default",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    return mapping[key]


def card_from_mapping(raw: object, *, where: str) -> HypothesisCard:
    """Build the [G p.28] card, refusing an omitted field, an empty value or a null without reason.

    Raises:
        ProposerError: ``CARD_FIELD_MISSING`` (field not present), ``CARD_FIELD_EMPTY`` (a stated
            value is empty), ``CARD_NULL_WITHOUT_REASON`` (null with no reason),
            ``CARD_REASON_WITHOUT_NULL`` (a reason beside a stated value).
    """
    if not isinstance(raw, Mapping):
        raise ProposerError(
            f"{where} is not a mapping of card fields, got {type(raw).__name__}",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    card = cast(Mapping[str, object], raw)
    for field in CARD_FIELDS:
        if field not in card:
            raise ProposerError(
                f"{where} omits the [G p.28] card field {field!r}; every one of the seven fields "
                "must be present, as a value or as null with a reason",
                ProposerRefusal.CARD_FIELD_MISSING,
            )
    extra = sorted(str(key) for key in card if key not in CARD_FIELDS)
    if extra:
        raise ProposerError(
            f"{where} carries fields outside the frozen card: {extra}",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    fields: list[tuple[str, str | None]] = []
    reasons: list[tuple[str, str]] = []
    for field in CARD_FIELDS:
        entry = card[field]
        if not isinstance(entry, Mapping):
            raise ProposerError(
                f"{where}.{field} must be an object with 'value' and 'null_reason', got "
                f"{type(entry).__name__}",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        entry_mapping = cast(Mapping[str, object], entry)
        value = entry_mapping.get("value")
        reason = entry_mapping.get("null_reason")
        if reason is not None and not isinstance(reason, str):
            raise ProposerError(
                f"{where}.{field}.null_reason must be a string or null",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        if value is None:
            if reason is None or not reason.strip():
                raise ProposerError(
                    f"{where}.{field} is null without a reason; a null card field records why it "
                    "has no value (missing is never zero, and never silent)",
                    ProposerRefusal.CARD_NULL_WITHOUT_REASON,
                )
            fields.append((field, None))
            reasons.append((field, reason))
            continue
        if not isinstance(value, str):
            raise ProposerError(
                f"{where}.{field}.value must be a string or null",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        if not value.strip():
            raise ProposerError(
                f"{where}.{field} states an empty value; state the field or make it null with a "
                "reason",
                ProposerRefusal.CARD_FIELD_EMPTY,
            )
        if reason is not None:
            raise ProposerError(
                f"{where}.{field} states a value and a null_reason together",
                ProposerRefusal.CARD_REASON_WITHOUT_NULL,
            )
        fields.append((field, value))
    return HypothesisCard(fields=tuple(fields), null_reasons=tuple(reasons))


def variant_from_mapping(raw: object, *, family: str, where: str) -> Variant:
    """One declared variant: name, DSL source, declared windows and declared parameters."""
    if not isinstance(raw, Mapping):
        raise ProposerError(
            f"{where} is not a variant object, got {type(raw).__name__}",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    variant = cast(Mapping[str, object], raw)
    name = _required(variant, "name", where=where)
    source = _required(variant, "source", where=where)
    windows = _required(variant, "declared_windows_days", where=where)
    parameters = _required(variant, "declared_parameters", where=where)
    if not isinstance(name, str) or not name.strip():
        raise ProposerError(
            f"{where}.name must be a non-empty string", ProposerRefusal.RESPONSE_MALFORMED
        )
    if not isinstance(source, str) or not source.strip():
        raise ProposerError(
            f"{where}.source must be a non-empty string", ProposerRefusal.RESPONSE_MALFORMED
        )
    if not isinstance(windows, Sequence) or isinstance(windows, (str, bytes)):
        raise ProposerError(
            f"{where}.declared_windows_days must be a list of integer days",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    declared_windows: list[int] = []
    for window in cast(Sequence[object], windows):
        if isinstance(window, bool) or not isinstance(window, int):
            raise ProposerError(
                f"{where}.declared_windows_days carries {window!r}, not an integer day",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        declared_windows.append(window)
    if not isinstance(parameters, Sequence) or isinstance(parameters, (str, bytes)):
        raise ProposerError(
            f"{where}.declared_parameters must be a list of [name, value] pairs",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    declared_parameters: list[tuple[str, Fraction]] = []
    for pair in cast(Sequence[object], parameters):
        if not isinstance(pair, Sequence) or isinstance(pair, (str, bytes)) or len(pair) != 2:
            raise ProposerError(
                f"{where}.declared_parameters carries {pair!r}, not a [name, value] pair",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        parameter, raw_value = cast(Sequence[object], pair)
        if not isinstance(parameter, str) or not parameter.strip():
            raise ProposerError(
                f"{where}.declared_parameters carries the empty name {parameter!r}",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        if isinstance(raw_value, bool) or not isinstance(raw_value, (str, int, float)):
            raise ProposerError(
                f"{where}.declared_parameters.{parameter} carries {raw_value!r}; a declared "
                "parameter is exact (a string or a number), never a structure",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        try:
            value = Fraction(str(raw_value))
        except (ValueError, ZeroDivisionError) as exc:
            raise ProposerError(
                f"{where}.declared_parameters.{parameter} is not an exact number: {exc}",
                ProposerRefusal.RESPONSE_MALFORMED,
            ) from None
        declared_parameters.append((parameter, value))
    return Variant(
        family=family,
        name=name,
        source=source,
        declared_windows_days=tuple(declared_windows),
        declared_parameters=tuple(declared_parameters),
    )


def parse_response(
    text: str, *, request: ProposerRequest, limits: ProposalLimits
) -> tuple[Proposal, ...]:
    """Parse a model response into proposals, refusing anything that is not the declared contract.

    The attempt ids are ``f"{campaign_id}-A{n:04d}"`` counted from 1 - the same identity scheme the
    scripted proposer uses, so the campaign path cannot tell the two implementations apart by shape
    ([G p.26]: "every proposal gets an attempt_id before compilation").

    Raises:
        ProposerError: ``PROPOSAL_LIMIT_EXCEEDED``/``VARIANT_LIMIT_EXCEEDED`` (the response exceeds
            a frozen ceiling), ``CARD_*`` (the hypothesis card contract) or ``RESPONSE_MALFORMED``.
    """
    document = _response_object(text)
    hypotheses = _required(document, "hypotheses", where="the response")
    if not isinstance(hypotheses, Sequence) or isinstance(hypotheses, (str, bytes)):
        raise ProposerError(
            "the response's `hypotheses` must be a list",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    hypothesis_rows = cast(Sequence[object], hypotheses)
    if len(hypothesis_rows) > limits.max_hypotheses:
        raise ProposerError(
            f"the response proposes {len(hypothesis_rows)} hypotheses but the frozen ceiling is "
            f"{limits.max_hypotheses} ([G p.28]); a response is refused, never truncated",
            ProposerRefusal.PROPOSAL_LIMIT_EXCEEDED,
        )
    proposals: list[Proposal] = []
    for index, raw in enumerate(hypothesis_rows, start=1):
        where = f"hypotheses[{index - 1}]"
        if not isinstance(raw, Mapping):
            raise ProposerError(f"{where} is not an object", ProposerRefusal.RESPONSE_MALFORMED)
        hypothesis = cast(Mapping[str, object], raw)
        family = _required(hypothesis, "family", where=where)
        if not isinstance(family, str) or not family.strip():
            raise ProposerError(
                f"{where}.family must be a non-empty string", ProposerRefusal.RESPONSE_MALFORMED
            )
        card = card_from_mapping(_required(hypothesis, "card", where=where), where=f"{where}.card")
        variants = _required(hypothesis, "variants", where=where)
        if not isinstance(variants, Sequence) or isinstance(variants, (str, bytes)):
            raise ProposerError(
                f"{where}.variants must be a list", ProposerRefusal.RESPONSE_MALFORMED
            )
        variant_rows = cast(Sequence[object], variants)
        if not variant_rows:
            raise ProposerError(
                f"{where} declares no variants; a hypothesis declares at least one",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        if len(variant_rows) > limits.max_variants_per_hypothesis:
            raise ProposerError(
                f"{where} declares {len(variant_rows)} variants but the frozen ceiling is "
                f"{limits.max_variants_per_hypothesis} ([G p.28])",
                ProposerRefusal.VARIANT_LIMIT_EXCEEDED,
            )
        for variant_index, variant_row in enumerate(variant_rows, start=1):
            variant = variant_from_mapping(
                variant_row, family=family, where=f"{where}.variants[{variant_index - 1}]"
            )
            proposals.append(
                Proposal(
                    attempt_id=f"{request.campaign_id}-A{len(proposals) + 1:04d}",
                    family=family,
                    variant=variant,
                    card=card,
                )
            )
    if not proposals:
        raise ProposerError(
            "the response proposes nothing; an empty response is a refusal, never an empty set of "
            "proposals for a campaign",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    return tuple(proposals)
