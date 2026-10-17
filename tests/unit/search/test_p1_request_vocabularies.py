"""The request publishes its input vocabularies (prompt schema v2; the P1-REAL-0001 evidence).

The first real campaign (P1-REAL-0001: 3 proposals, reviewed by the critic, **zero evaluations**)
died at the pipeline's pre-evaluation feasibility screen: a compiled program reading any field
outside `campaigns.pipeline.READABLE_FIELDS` is refused with `reliance_on_an_unavailable_input`
([G p.29]), and the model knew neither that vocabulary nor the window grid. The request block
(schema v2) now publishes both, and these tests pin them to their authorities:

* `readable_fields` is C3's own decision-panel vocabulary
  (`aiquant.search.eval.features.PANEL_FIELDS`), equal to the set the pipeline accepts, and a strict
  subset of the DSL grammar's wider field table (the one unpublished field is `dollar_volume`, which
  the panel does not carry);
* `window_grid_days` is the spec leaf `dsl_limits.window_grid_days`, the same grid the C2 compiler
  enforces;
* the prompt's worked example passes the parser, the compiler **and** the pipeline's own
  `feasibility_screen` with its own vocabulary - with a grammar field outside the vocabulary
  (`dollar_volume`) as the negative control (the old control, `past_funding_sum`, is now readable:
  `specs/funding_panel_design.md` §2.4);
* since policy v5 the example is also **scale-plausible**: `quote_volume` is a per-day USD-notional
  measure (order 10^6 to 10^9 on this panel), the example's mask is a liquidity floor
  (`> floor`, `floor = 1,000,000`), and its full path - parse, compile, **evaluate** with the
  declared value bound - selects a non-empty cross-section at fixture scale, where the v4 shape
  (`quote_volume < cap`, `cap = 0.01`) selected none (`specs/lpr_design.md` section 10);
* the **critic's** review request publishes the same vocabularies (critique request schema v2,
  section 11): the closed set `dependent_on_unavailable_inputs` is judged against - and a review
  that declares none says so in words, because an absent list must never read as an empty one.

No test here makes a live call, reads `data/` or runs a campaign.
"""

from __future__ import annotations

import json
from fractions import Fraction
from typing import Any

import pytest
from proposer_support import (
    REPO,
    SEED,
    WINDOW_GRID_DAYS,
    StubProvider,
    bare_variant_proposal,
    discovery_summary,
    frozen_fixture_spec,
    limits_for,
    limits_from_spec,
    proposal_limits,
    propose_for_campaign,
    proposer_request,
)

from aiquant.campaigns.pipeline import READABLE_FIELDS as PIPELINE_READABLE_FIELDS
from aiquant.campaigns.screen import feasibility_screen
from aiquant.search.dsl import FIELDS, compile_source, field_spec, load_limits
from aiquant.search.eval.features import PANEL_FIELDS
from aiquant.search.proposer import (
    CRITIC_CHECKS_DECLARED,
    CRITIC_SYSTEM_PROMPT,
    CRITIQUE_SCHEMA_VERSION,
    FakeProvider,
    LlmCritic,
    LlmProposer,
    ProposalLimits,
)
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.prompt import (
    PROMPT_SCHEMA_VERSION,
    REQUEST_CLOSE,
    REQUEST_OPEN,
    SYSTEM_PROMPT,
    PromptEnvelope,
    build_prompt,
    variant_from_mapping,
)
from aiquant.search.spec import load_search_spec

#: The request block's own schema version, pinned so a silent shape change fails here.
REQUEST_SCHEMA_V2 = "p1-proposal-request-v2"


def _block(prompt_text: str) -> dict[str, Any]:
    """The canonical request block of a rendered prompt, decoded."""
    start = prompt_text.find(REQUEST_OPEN)
    end = prompt_text.find(REQUEST_CLOSE)
    assert start != -1
    assert end > start
    decoded = json.loads(prompt_text[start + len(REQUEST_OPEN) : end].strip())
    assert isinstance(decoded, dict)
    return decoded


def _example_variant() -> dict[str, Any]:
    """The prompt's worked example variant, extracted from `SYSTEM_PROMPT` itself."""
    marker = "Example variant:\n"
    start = SYSTEM_PROMPT.index(marker) + len(marker)
    end = SYSTEM_PROMPT.index("\n", start)
    example = json.loads(SYSTEM_PROMPT[start:end])
    assert isinstance(example, dict)
    return example


def _screen_outcome(program: Any) -> Any:
    """The pipeline's own `feasibility_screen`, run so its **availability step** is decisive.

    The screen checks the lookback first (satisfied by passing the program's own lookback as the
    available history), then the program's dependency-graph fields against the caller's
    ``available_fields`` - the check that refused P1-REAL-0001. The remaining arguments are only
    read after that step, so the outcome's code says which rule refused: `impossible_orders` (the
    empty legs) means the availability step was passed; `reliance_on_an_unavailable_input` names
    the refusing check.
    """
    return feasibility_screen(
        candidate=program.canonical_hash,
        program=program,
        legs=(),
        summary=None,  # read only after the availability and legs steps (never reached here)
        day_records=(),
        world=None,  # read only after the legs step
        portfolio=None,  # read only after the legs step
        history_days_available=program.max_lookback_days,
        available_fields=PIPELINE_READABLE_FIELDS,
    )


# ------------------------------------------------------------------- the request carries them
def test_the_request_block_carries_both_vocabularies_at_schema_v2() -> None:
    """The rendered request's shape: schema v2 and the `available_inputs` section."""
    limits = proposal_limits()
    request = proposer_request(limits=limits)
    block = _block(
        build_prompt(
            PromptEnvelope.for_request(request, limits=limits, summary=discovery_summary())
        ).user
    )
    assert PROMPT_SCHEMA_VERSION == REQUEST_SCHEMA_V2
    assert block["schema_version"] == REQUEST_SCHEMA_V2
    assert block["available_inputs"] == {
        "readable_fields": list(PANEL_FIELDS),
        "window_grid_days": list(WINDOW_GRID_DAYS),
    }


def test_the_live_proposer_sends_the_v2_request_with_the_vocabularies() -> None:
    """What the provider actually receives (the sent prompt) carries the vocabularies too."""
    provider = FakeProvider()
    limits = limits_from_spec()
    llm = LlmProposer(provider, limits, seed=SEED, summary=discovery_summary())
    propose_for_campaign(llm, proposer_request(limits=limits))
    block = _block(provider.calls[0].user)
    assert block["schema_version"] == REQUEST_SCHEMA_V2
    assert block["available_inputs"]["readable_fields"] == list(PANEL_FIELDS)
    assert block["available_inputs"]["window_grid_days"] == list(limits.window_grid_days)


def test_the_prompt_renders_the_published_vocabularies() -> None:
    """The system prompt states the availability rule; the user message carries the values."""
    assert "`available_inputs`" in SYSTEM_PROMPT
    assert "readable fields" in SYSTEM_PROMPT
    limits = proposal_limits()
    prompt = build_prompt(
        PromptEnvelope.for_request(
            proposer_request(limits=limits), limits=limits, summary=discovery_summary()
        )
    )
    assert '"available_inputs":{"readable_fields":[' in prompt.user
    assert '"window_grid_days":[' in prompt.user


# ------------------------------------------------------------------------- the authorities
def test_the_published_fields_are_the_panels_and_the_pipelines_own_vocabulary() -> None:
    """The three-way pin: `from_spec` == the panel == the set the pipeline's screen accepts."""
    limits = ProposalLimits.from_spec(frozen_fixture_spec())
    assert tuple(limits.readable_fields) == PANEL_FIELDS
    assert set(PANEL_FIELDS) == PIPELINE_READABLE_FIELDS, (
        "the prompt publishes exactly the fields the pipeline's pre-evaluation screen accepts"
    )


def test_the_published_fields_are_declared_dsl_fields_and_a_strict_subset_of_the_grammar() -> None:
    """The grammar declares one field the panel does not carry; only the panel's are published."""
    grammar_fields = {spec.field_id for spec in FIELDS}
    assert set(PANEL_FIELDS) < grammar_fields, (
        "the grammar declares `dollar_volume`, which the decision panel does not carry; it is "
        "exactly the field that must not be published (the pipeline refuses it before evaluation)"
    )
    assert grammar_fields - set(PANEL_FIELDS) == {"dollar_volume"}
    for name in PANEL_FIELDS:
        assert field_spec(name) is not None, f"{name} is published but not a declared DSL field"


def test_the_published_grid_is_the_compilers_grid() -> None:
    """The published grid is the leaf the C2 compiler reads: the fixture's and the real spec's."""
    fixture = ProposalLimits.from_spec(frozen_fixture_spec())
    assert tuple(fixture.window_grid_days) == limits_for(frozen_fixture_spec()).window_grid_days
    real_path = REPO / "specs" / "search_spec.yaml"
    real = ProposalLimits.from_spec(load_search_spec(real_path))
    assert tuple(real.window_grid_days) == load_limits(real_path).window_grid_days


# ---------------------------------------- the example is executable under the vocabulary
def test_the_example_passes_the_parser_the_compiler_and_the_availability_check() -> None:
    """The example the prompt teaches survives every stage that refused P1-REAL-0001."""
    variant = variant_from_mapping(_example_variant(), family="trend", where="the prompt example")
    program = compile_source(variant.source, limits=limits_for(frozen_fixture_spec()))
    unavailable = sorted(set(program.dependency_graph.field_ids) - PIPELINE_READABLE_FIELDS)
    assert unavailable == [], (
        f"the prompt example reads {unavailable}, which the pipeline's decision panel cannot read"
    )
    outcome = _screen_outcome(program)
    assert outcome.code == "impossible_orders", (
        "the example must clear the pipeline's availability step; the next rule (the empty legs "
        f"of this probe) is what refuses it here, not {outcome.code!r}"
    )


def test_the_example_passes_the_parser_the_compiler_and_the_evaluation() -> None:
    """The example's full path: parse → ``compile_source`` → **evaluate**, with its ``floor`` bound.

    The compile-stage leg above is not enough, and P1-REAL-0007 proved it: the example declares a
    tunable (``declared_parameters: [["floor", 1000000]]``) whose symbol its mask reads, and the
    walk once died with ``ValueError: panel cannot provide the parameter 'cap'`` because no path
    bound the proposal's declared value ([G p.27]: "The funding cap has to be declared before
    evaluation"). The mechanism is merged, so the example's *selection* is load-bearing too: its
    mask is asserted cell by cell against the fixture panel's own columns, and every decision's legs
    must be **available** and carry names - the v4 example's cross-section was empty and every
    rebalance was ``leg_rule_yields_zero_names_per_leg``. The same program without its declaration
    must still refuse, so the check is not vacuous.
    """
    from eval_support import DAYS, fixture_build, fixture_world, walk

    from aiquant.search.eval import EvaluationInputError
    from aiquant.search.eval.scores import score_rows

    variant = variant_from_mapping(_example_variant(), family="trend", where="the prompt example")
    declared = dict(variant.declared_parameters)
    assert declared == {"floor": Fraction(1_000_000)}, "the example's declaration moved"
    program = compile_source(variant.source, limits=limits_for(frozen_fixture_spec()))
    assert [name for name, _ in program.parameters] == ["floor"]

    world = fixture_world()
    build = fixture_build(world)
    rows = score_rows(
        program.expression("score"),
        build,
        mask=program.expression("mask"),
        parameters=declared,
    )
    assert rows.mask is not None
    for day_index, row in enumerate(rows.mask):
        eligible = build.panel.column("eligible", day_index)
        volume = build.panel.column("quote_volume", day_index)
        for index, cell in enumerate(row):
            expected = (
                bool(eligible[index])
                and isinstance(volume[index], Fraction)
                and volume[index] > declared["floor"]
            )
            assert cell is expected, (day_index, index)

    outcome = walk(program, world, declared=variant.declared_parameters)
    assert len(outcome.legs) == len(DAYS)  # one leg record per decision day of the walk
    assert all(leg.available for leg in outcome.legs), (
        "the example's mask must leave a tradeable cross-section on every decision day; the v4 "
        "example left every rebalance unavailable"
    )
    assert all(leg.long_leg and leg.short_leg for leg in outcome.legs)
    # the undeclared twin: without the declaration the symbol has no value and the walk refuses
    with pytest.raises(EvaluationInputError) as excinfo:
        walk(program, world)
    assert "floor" in str(excinfo.value)


def test_the_examples_floor_selects_a_non_empty_cross_section_at_fixture_scale() -> None:
    """Policy v5's example value admits names at fixture scale; policy v4's admitted none.

    The check is panel-derived: the admitted set is read off the fixture's own ``eligible`` and
    ``quote_volume`` columns and through the real evaluator, never from the prompt's prose, and the
    v4 direction is measured on the same columns as a negative control. The fixture's five eligible
    instruments carry 12,000,000..28,800,000 USD of daily notional, so ``> 1,000,000`` admits all
    five on every decision day while ``< 1/100`` admits none - the two directions cannot both hold
    by accident, so a future example edit cannot pass this test by being degenerate.
    """
    from eval_support import DAYS, fixture_build, fixture_world

    from aiquant.search.eval.scores import score_rows

    variant = variant_from_mapping(_example_variant(), family="trend", where="the prompt example")
    program = compile_source(variant.source, limits=limits_for(frozen_fixture_spec()))
    build = fixture_build(fixture_world())
    rows = score_rows(
        program.expression("score"),
        build,
        mask=program.expression("mask"),
        parameters=dict(variant.declared_parameters),
    )
    assert rows.mask is not None
    decision_indexes = [list(build.days).index(day) for day in DAYS]
    admitted = [sum(1 for cell in rows.mask[index] if cell) for index in decision_indexes]
    assert min(admitted) > 0, (
        "the example must select a non-empty cross-section on every fixture decision day, got "
        f"{admitted}"
    )
    v4_direction = [
        sum(
            1
            for index, volume in enumerate(build.panel.column("quote_volume", day_index))
            if bool(build.panel.column("eligible", day_index)[index])
            and isinstance(volume, Fraction)
            and volume < Fraction(1, 100)
        )
        for day_index in decision_indexes
    ]
    assert max(v4_direction) == 0, (
        "the v4 example's direction (quote_volume < 1/100) is the degenerate one this delta fixes"
    )


def test_the_prompt_states_the_measure_and_the_scale_of_quote_volume() -> None:
    """The policy-v5 sentence: the unit, its order of magnitude, and 0.01 named as off-scale.

    The defect was an *unstated unit*: the model had no way to know ``quote_volume`` is USD notional
    per day - orders of magnitude above the v4 example's ``0.01``. The sentence is a unit
    declaration about a readable field, not a result: it carries no discovery value and nothing from
    the validation or holdout regions (PD55). The v4 mask itself must be gone, so the fix cannot be
    additive.
    """
    assert (
        "`quote_volume` is a per-day USD-notional measure (order 10^6 to 10^9 on this panel): a "
        "mask threshold over it is chosen on that scale, and a threshold like 0.01 is off-scale - "
        "it admits nothing that trades."
    ) in SYSTEM_PROMPT
    assert "quote_volume < cap" not in SYSTEM_PROMPT, "the v4 mask must be gone, not kept beside"
    assert '[["cap", 0.01]]' not in SYSTEM_PROMPT


def test_a_non_panel_field_is_refused_by_the_pipelines_availability_check() -> None:
    """The negative control: a grammar field the panel does not carry is refused by the screen.

    ``dollar_volume`` is the one declared DSL field outside the readable vocabulary (the panel
    carries its source column as ``quote_volume``; ``specs/funding_panel_design.md`` §2.4), so a
    program reading it proves the availability step is decisive rather than vacuous - the shape
    every P1-REAL-0001 proposal was pre-rejected in. The funding family, which used to be the
    control (`past_funding_sum`), is now **inside** the vocabulary and clears this step.
    """
    variant = variant_from_mapping(_example_variant(), family="trend", where="the prompt example")
    old_source = variant.source.replace(
        "mask: eligible AND quote_volume > floor",
        "mask: eligible AND dollar_volume > floor",
    )
    assert old_source != variant.source, "the example's mask moved: update this control"
    program = compile_source(old_source, limits=limits_for(frozen_fixture_spec()))
    outcome = _screen_outcome(program)
    assert outcome.code == "reliance_on_an_unavailable_input"
    assert "dollar_volume" in outcome.detail


# ---------------------------------------- the critic judges against a declared vocabulary
def _critique_body() -> str:
    """A well-formed review: the four frozen checks, each with a boolean and a reason."""
    return json.dumps(
        {
            "checks": {
                name: {"passed": True, "reason": f"{name} holds"} for name in CRITIC_CHECKS_DECLARED
            }
        },
        sort_keys=True,
    )


def _critique_user(*, readable: tuple[str, ...] = (), grid: tuple[int, ...] = ()) -> str:
    """The user message one review actually sends, with the critic's declared vocabularies."""
    provider = StubProvider([_critique_body()])
    critic = LlmCritic(provider, readable_fields=readable, window_grid_days=grid)
    assert critic.review(bare_variant_proposal()).accepted is True
    return provider.calls[0].user


def test_the_critique_request_declares_the_vocabulary_it_judges_against() -> None:
    """The review request (schema v2) publishes the declared set, and only a declared one."""
    sent = _critique_user(readable=PANEL_FIELDS, grid=WINDOW_GRID_DAYS)
    block = _block(sent)
    assert CRITIQUE_SCHEMA_VERSION == "p1-critique-request-v2"
    assert block["schema_version"] == "p1-critique-request-v2"
    assert block["available_inputs"] == {
        "readable_fields": list(PANEL_FIELDS),
        "window_grid_days": list(WINDOW_GRID_DAYS),
    }
    assert f'"readable_fields":{json.dumps(list(PANEL_FIELDS), separators=(",", ":"))}' in sent
    assert f'"window_grid_days":{json.dumps(list(WINDOW_GRID_DAYS), separators=(",", ":"))}' in sent
    assert "The request declares its available-input vocabulary" in sent
    assert "not declared" not in sent
    # the fixed text carries the closed-set rule and none of the values (as JSON would spell them)
    assert "a source that uses those operators does not fail" in CRITIC_SYSTEM_PROMPT
    assert "only a data field or window outside the declared set does" in CRITIC_SYSTEM_PROMPT
    for name in PANEL_FIELDS:
        assert f'"{name}"' not in CRITIC_SYSTEM_PROMPT
    assert json.dumps(list(PANEL_FIELDS), separators=(",", ":")) not in CRITIC_SYSTEM_PROMPT
    assert json.dumps(list(WINDOW_GRID_DAYS), separators=(",", ":")) not in CRITIC_SYSTEM_PROMPT


def test_a_critique_without_a_declared_vocabulary_says_not_declared() -> None:
    """An undeclared vocabulary reads as *not declared* - never as an empty or invented set."""
    sent = _critique_user()
    block = _block(sent)
    assert block["available_inputs"] == {"readable_fields": None, "window_grid_days": None}
    assert "The available-input vocabulary is not declared" in sent
    assert "a reviewer must never invent one" in sent


def test_a_half_declared_vocabulary_names_the_half_that_is_not_declared() -> None:
    """Declaring one set never silently promotes the other: the message names the missing one."""
    sent = _critique_user(readable=PANEL_FIELDS)
    assert _block(sent)["available_inputs"] == {
        "readable_fields": list(PANEL_FIELDS),
        "window_grid_days": None,
    }
    assert "The window grid is not declared in this request" in sent
    sent = _critique_user(grid=WINDOW_GRID_DAYS)
    assert _block(sent)["available_inputs"] == {
        "readable_fields": None,
        "window_grid_days": list(WINDOW_GRID_DAYS),
    }
    assert "The readable-field vocabulary is not declared in this request" in sent


def test_the_critique_prompt_hash_covers_the_declared_vocabulary() -> None:
    """Non-vacuity: the recorded prompt hash moves when the declared vocabulary moves."""
    proposal = bare_variant_proposal()
    bare = LlmCritic(StubProvider([_critique_body()]))
    bare.review(proposal)
    declared = LlmCritic(
        StubProvider([_critique_body()]),
        readable_fields=PANEL_FIELDS,
        window_grid_days=WINDOW_GRID_DAYS,
    )
    declared.review(proposal)
    assert bare.ledger.prompt_hash is not None
    assert declared.ledger.prompt_hash is not None
    assert bare.ledger.prompt_hash != declared.ledger.prompt_hash


@pytest.mark.parametrize(
    ("readable", "grid", "marker"),
    [
        (("close", "close"), WINDOW_GRID_DAYS, "names a field twice"),
        (("close", "not_a_field"), WINDOW_GRID_DAYS, "not declared by the frozen DSL grammar"),
        (("close", ""), WINDOW_GRID_DAYS, "blank name"),
        (PANEL_FIELDS, (0,), "positive whole day counts"),
        (PANEL_FIELDS, (2, 1), "strictly ascending"),
        (PANEL_FIELDS, (2, 2), "strictly ascending"),
    ],
    ids=[
        "duplicate_field",
        "undeclared_field",
        "blank_field",
        "non_positive_grid_day",
        "unsorted_grid",
        "duplicate_grid_day",
    ],
)
def test_the_critic_refuses_a_malformed_declared_vocabulary(
    readable: tuple[str, ...], grid: tuple[int, ...], marker: str
) -> None:
    """A non-empty vocabulary is canonical or refused, exactly as ``ProposalLimits`` refuses one."""
    with pytest.raises(ProposerError) as excinfo:
        LlmCritic(
            StubProvider([_critique_body()]),
            readable_fields=readable,
            window_grid_days=grid,
        )
    assert excinfo.value.code is ProposerRefusal.SPEC_MISMATCH
    assert marker in str(excinfo.value)


# ----------------------------------------------------------------- the limits contract
@pytest.mark.parametrize(
    ("readable", "grid", "marker"),
    [
        ((), WINDOW_GRID_DAYS, "non-empty readable-field"),
        (("close", "close"), WINDOW_GRID_DAYS, "names a field twice"),
        (("close", "not_a_field"), WINDOW_GRID_DAYS, "not declared by the frozen DSL grammar"),
        (PANEL_FIELDS, (), "positive whole day counts"),
        (PANEL_FIELDS, (2, 1), "strictly ascending"),
        (PANEL_FIELDS, (2, 2), "strictly ascending"),
    ],
    ids=[
        "empty_fields",
        "duplicate_field",
        "undeclared_field",
        "empty_grid",
        "unsorted_grid",
        "duplicate_grid_day",
    ],
)
def test_limits_refuse_an_invalid_vocabulary(
    readable: tuple[str, ...], grid: tuple[int, ...], marker: str
) -> None:
    """A limits object cannot publish an empty, undeclared or malformed vocabulary."""
    with pytest.raises(ProposerError) as excinfo:
        ProposalLimits(
            max_hypotheses=20,
            max_variants_per_hypothesis=5,
            unique_evaluations_max=1000,
            readable_fields=readable,
            window_grid_days=grid,
        )
    assert excinfo.value.code is ProposerRefusal.SPEC_MISMATCH
    assert marker in str(excinfo.value)


def test_a_limits_object_cannot_omit_the_vocabularies() -> None:
    """They are required fields: a limits object without a vocabulary is not constructible."""
    with pytest.raises(TypeError):
        ProposalLimits(  # type: ignore[call-arg]
            max_hypotheses=20, max_variants_per_hypothesis=5, unique_evaluations_max=1000
        )
