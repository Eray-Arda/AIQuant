"""Exact ordering of ``ExactRoot`` values: the ordering/arithmetic boundary.

The measured defect (2026-10-18): ``volatility(days=w)`` and ``trailing_sd``/``zscore`` return the
designed exact representation ``sign * sqrt(radicand)`` when the trailing standard deviation is
irrational, but the rest of the reference library could not consume it -- ``rank`` and mask
comparisons raised ``TypeError`` and ``rank(trailing_mean(...) / volatility(...))`` raised the
arithmetic refusal. Ordering is an exact operation over the two exact shapes (a rational, an exact
surd); arithmetic stays refused. These tests pin the semantics (``specs/c2_design.md`` section 11)
and the boundary. The certified campaign/fixture pins live in
``tests/unit/campaigns/test_c6_rounds.py`` and ``tests/unit/phase1/test_phase1_record.py``; they
must not move.
"""

from __future__ import annotations

import bisect
import csv
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.holdout.seal import AccessContext, Region
from aiquant.nulls.worlds.common import synthetic_calendar
from aiquant.nulls.worlds.zero_edge import zero_edge_world
from aiquant.search.dsl import (
    ComparableKey,
    ExactRoot,
    Missing,
    MissingMarker,
    MissingReason,
    Panel,
    compile_source,
    evaluate_all,
    load_limits,
    parse_expression,
)
from aiquant.search.eval import (
    EvaluationRequest,
    decision_scores_from_rows,
    evaluate_trial,
    evaluation_cost_model,
    frozen_portfolio_specification,
    ranked_cross_section,
    score_rows,
)
from aiquant.search.eval.features import PanelBuild, build_decision_panel
from aiquant.search.eval.world import load_world_tables

REPO = Path(__file__).resolve().parents[3]

#: The measured real world of campaign ``P1-REAL-0009`` (read-only; gitignored data directory).
REAL_WORLD = REPO / "data" / "reports" / "phase1" / "P1-REAL-0009" / "world"
#: One decision day of the campaign's daily grid with a complete seven-day return window.
REAL_DECISION_DAY = "2021-06-01"

CLOSE = (
    (Fraction(100), Fraction(150), Fraction(200)),
    (Fraction(110), Fraction(165), Fraction(220)),
    (Fraction(132), Fraction(165), Fraction(198)),
    (Fraction(198), Fraction(165), Fraction(132)),
    (Fraction(264), Fraction(165), Fraction(66)),
)
VOLUME = (
    (Fraction(1000), Fraction(2000), Fraction(500)),
    (Fraction(2000), Fraction(2000), Fraction(1500)),
    (Fraction(3000), Fraction(1000), Fraction(1500)),
    (Fraction(1500), Fraction(2500), Fraction(500)),
    (Fraction(2500), Fraction(500), Fraction(1000)),
)
FUNDING = (
    (Fraction(1, 10000), Fraction(1, 5000), Fraction(-1, 10000)),
    (Fraction(1, 5000), Fraction(-1, 10000), Fraction(3, 10000)),
    (Fraction(-1, 10000), Fraction(3, 10000), Fraction(1, 5000)),
    (Fraction(3, 10000), Fraction(1, 10000), Fraction(-1, 5000)),
    (Fraction(1, 10000), Fraction(-1, 5000), Fraction(1, 10000)),
)


def _panel() -> Panel:
    """The 5x3 fixture-shaped panel (every instrument eligible every decision)."""
    membership = tuple(tuple(True for _ in range(3)) for _ in range(5))
    return Panel(
        decisions=("d0", "d1", "d2", "d3", "d4"),
        assets=("A", "B", "C"),
        columns=(
            ("close", CLOSE),
            ("quote_volume", VOLUME),
            ("funding_rate", FUNDING),
            ("eligible", membership),
        ),
    )


def _block(score: str) -> str:
    """One compileable strategy block around a score expression."""
    return (
        "strategy: surd_order_probe\n"
        f"score: {score}\n"
        "mask: eligible\n"
        "portfolio: top_bottom_quintile\n"
        "gross_limit: 0.98\n"
        "decision: daily_00_UTC\n"
        "execution: next_hour_with_delay_costs\n"
    )


def _exact_radicand(value: Fraction | ExactRoot) -> Fraction:
    """The exact radicand of a non-negative exact value (``a**2`` for a rational)."""
    return value.radicand if isinstance(value, ExactRoot) else value * value


# ------------------------------------------------------- the exact total order (ComparableKey)
def test_a_surd_orders_by_sign_and_radicand_exactly() -> None:
    """Non-negative surds order as their radicands; negative surds below zero, reversed."""
    root_two = ExactRoot(Fraction(2))
    root_three = ExactRoot(Fraction(3))
    negative_two = ExactRoot(Fraction(2), negative=True)
    negative_three = ExactRoot(Fraction(3), negative=True)
    assert ComparableKey(root_two) < ComparableKey(root_three)
    assert ComparableKey(negative_three) < ComparableKey(negative_two)
    assert ComparableKey(negative_two) < ComparableKey(Fraction(0))
    assert ComparableKey(Fraction(0)) < ComparableKey(root_two)
    assert ComparableKey(root_two) == ComparableKey(ExactRoot(Fraction(2)))
    assert ComparableKey(root_two) != ComparableKey(root_three)
    assert ComparableKey(negative_two) != ComparableKey(root_two)
    # one sort of a mixed list is the exact total order (never a decimal rendering)
    values: list[Fraction | ExactRoot] = [
        root_three,
        Fraction(-1),
        negative_two,
        Fraction(0),
        root_two,
        Fraction(3, 2),
    ]
    assert sorted(values, key=ComparableKey) == [
        negative_two,
        Fraction(-1),
        Fraction(0),
        root_two,
        Fraction(3, 2),
        root_three,
    ]


def test_a_rational_and_a_surd_compare_by_exact_squaring() -> None:
    """``value <=> sqrt(radicand)`` reduces to ``value**2 <=> radicand`` (Fractions only)."""
    root_two = ExactRoot(Fraction(2))
    negative_two = ExactRoot(Fraction(2), negative=True)
    assert ComparableKey(Fraction(1, 2)) < ComparableKey(root_two)
    assert ComparableKey(Fraction(3, 2)) > ComparableKey(root_two)
    assert ComparableKey(root_two) < ComparableKey(Fraction(3, 2))
    assert ComparableKey(Fraction(-3, 2)) < ComparableKey(negative_two)
    assert ComparableKey(Fraction(-1)) > ComparableKey(negative_two)
    # equality with a rational only at a perfect-square radicand; the engine reduces those to
    # Fractions, so an engine-produced surd is never equal to a rational
    assert ComparableKey(root_two) != ComparableKey(Fraction(3, 2))
    assert ComparableKey(ExactRoot(Fraction(9, 4))) == ComparableKey(Fraction(3, 2))
    assert ComparableKey(ExactRoot(Fraction(9, 4), negative=True)) == ComparableKey(Fraction(-3, 2))


def test_the_negated_key_is_the_descending_sort_key() -> None:
    """``-key`` negates the exact value (the evaluator ranks descending with it)."""
    root_two = ExactRoot(Fraction(2))
    negative_two = ExactRoot(Fraction(2), negative=True)
    assert -ComparableKey(root_two) == ComparableKey(negative_two)
    assert -ComparableKey(negative_two) == ComparableKey(root_two)
    assert -ComparableKey(Fraction(3, 2)) == ComparableKey(Fraction(-3, 2))
    values = [root_two, Fraction(0), negative_two]
    descending = sorted(values, key=lambda value: -ComparableKey(value))
    assert descending == [root_two, Fraction(0), negative_two]


# --------------------------------------------------------------- block comparisons (a mask)
def test_a_mask_compares_a_surd_with_a_rational_literal() -> None:
    """``volatility(days=3)`` against a rational literal is an exact Boolean, not a TypeError."""
    panel = _panel()
    # Row 3 radicands: A 13/300, B 1/300, C 127/2700; against (1/10)**2 = 1/100 = 3/300.
    row = evaluate_all(parse_expression("volatility(days=3) < 1/10"), panel)[3]
    assert row == (False, True, False)
    assert evaluate_all(parse_expression("volatility(days=3) > 1/10"), panel)[3] == (
        True,
        False,
        True,
    )
    assert evaluate_all(parse_expression("volatility(days=3) >= 1/10"), panel)[3] == (
        True,
        False,
        True,
    )
    assert evaluate_all(parse_expression("volatility(days=3) <= 1/10"), panel)[3] == (
        False,
        True,
        False,
    )
    assert evaluate_all(parse_expression("volatility(days=3) < -1"), panel)[3] == (
        False,
        False,
        False,
    )
    assert all(
        isinstance(cell, ExactRoot)
        for cell in evaluate_all(parse_expression("volatility(days=3)"), panel)[3]
    )
    # equality: two exactly equal surds only (same sign and radicand)
    assert evaluate_all(parse_expression("volatility(days=3) == volatility(days=3)"), panel)[3] == (
        True,
        True,
        True,
    )
    assert evaluate_all(parse_expression("volatility(days=3) == volatility(days=2)"), panel)[3] == (
        False,
        False,
        False,
    )


# ------------------------------------------------------------ rank over surd operand values
def test_rank_of_a_windowed_surd_orders_the_radicands() -> None:
    """``rank(volatility(days=3))`` ascending positions by exact radicand, ties by asset id."""
    panel = _panel()
    ranks = evaluate_all(parse_expression("rank(volatility(days=3), universe=eligible)"), panel)
    # Row 3 radicands A 13/300, B 1/300, C 127/2700: ascending B, A, C -> 0, 1/2, 1.
    assert ranks[3] == (Fraction(1, 2), Fraction(0), Fraction(1))
    # Rows before the window are pre_listing at the operand, never a short-window rank.
    assert ranks[1] == (
        Missing(MissingReason.PRE_LISTING),
        Missing(MissingReason.PRE_LISTING),
        Missing(MissingReason.PRE_LISTING),
    )


def test_rank_of_a_surd_zscore_orders_its_own_output() -> None:
    """``rank(zscore(quote_volume))`` orders the z-score's surd outputs exactly.

    Row 0 volumes are 1000, 2000, 500: mean 3500/3, deviations -500/3, 2500/3, -2000/3. The
    z-scores are negative for A and C (C more negative than A) and positive for B, so the ascending
    positions are C, A, B -> ranks (A, B, C) = (1/2, 1, 0).
    """
    panel = _panel()
    zscores = evaluate_all(parse_expression("zscore(quote_volume, universe=eligible)"), panel)[0]
    assert isinstance(zscores[0], ExactRoot)
    assert zscores[0].negative
    assert zscores[0].radicand == Fraction(1, 21)
    assert zscores[2].negative
    ranks = evaluate_all(
        parse_expression("rank(zscore(quote_volume, universe=eligible), universe=eligible)"), panel
    )
    assert ranks[0] == (Fraction(1, 2), Fraction(1), Fraction(0))
    # a mask comparison over the z-score's own surd outputs is exact too: A and C are negative.
    assert evaluate_all(parse_expression("zscore(quote_volume, universe=eligible) < 0"), panel)[
        0
    ] == (True, False, True)


# ------------------------------------------------- the fixture world (W-ZE, days=7 window)
def _fixture_world(tmp_path: Path) -> Any:
    """The zero-edge fixture world's loaded tables (its holdout days are not declared here)."""
    root = tmp_path / "W-ZE"
    zero_edge_world().tables().write(root)
    context = AccessContext.for_evaluator(
        synthetic_calendar(None), declared_region=Region.DISCOVERY
    )
    return load_world_tables(root, context=context)


def _fixture_build(tmp_path: Path) -> PanelBuild:
    """The zero-edge fixture world's decision panel (nine day rows, four decisions)."""
    return build_decision_panel(_fixture_world(tmp_path))


def test_rank_of_a_seven_day_volatility_evaluates_on_the_fixture_world(tmp_path: Path) -> None:
    """``rank(volatility(days=7))`` evaluates; the ranks are the exact radicand order.

    The zero-edge fixture's last row (2026-06-09) is the one decision with a complete seven-slot
    return window: A 1/2, B 1, C 0 by exact radicand (B < A < C).
    """
    build = _fixture_build(tmp_path)
    panel = build.panel
    volatility = evaluate_all(parse_expression("volatility(days=7)"), panel)
    last = len(build.days) - 1
    assert all(isinstance(cell, ExactRoot) for cell in volatility[last])
    ranks = evaluate_all(parse_expression("rank(volatility(days=7), universe=eligible)"), panel)[
        last
    ]
    eligible = panel.field_values("eligible")[last]
    members = [(index, asset) for index, asset in enumerate(build.assets) if eligible[index]]
    ascending = sorted(members, key=lambda item: (volatility[last][item[0]].radicand, item[1]))
    expected = {
        index: Fraction(position, len(ascending) - 1)
        for position, (index, _asset) in enumerate(ascending)
    }
    assert tuple(ranks[index] for index, _asset in members) == tuple(
        expected[index] for index, _asset in members
    )
    # The hand-checked order and the exact rank values.
    assert ranks == (
        Fraction(1, 2),
        Fraction(1),
        Fraction(0),
        Missing(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE),
    )


def test_rank_of_a_zscore_evaluates_when_the_zscore_math_is_rational(tmp_path: Path) -> None:
    """``rank(zscore(close))`` orders the z-score's own surd outputs by exact sign and radicand."""
    build = _fixture_build(tmp_path)
    panel = build.panel
    last = len(build.days) - 1
    zscores = evaluate_all(parse_expression("zscore(close, universe=eligible)"), panel)[last]
    assert any(isinstance(cell, ExactRoot) for cell in zscores)
    ranks = evaluate_all(
        parse_expression("rank(zscore(close, universe=eligible), universe=eligible)"), panel
    )[last]
    eligible = panel.field_values("eligible")[last]
    close_row = panel.field_values("close")[last]
    members = [(index, asset) for index, asset in enumerate(build.assets) if eligible[index]]
    values = [close_row[index] for index, _asset in members]
    mean = sum(values, Fraction(0)) / len(values)
    variance = sum(((value - mean) ** 2 for value in values), Fraction(0)) / (len(values) - 1)
    pairs = {
        index: (
            1 if close_row[index] > mean else (-1 if close_row[index] < mean else 0),
            (close_row[index] - mean) ** 2 / variance,
        )
        for index, _asset in members
    }
    # independent exact ascending order: negatives (larger radicand first), zero, positives
    # (smaller radicand first), ties by asset id
    expected_order = sorted(
        members,
        key=lambda item: (
            0 if pairs[item[0]][0] < 0 else (1 if pairs[item[0]][0] == 0 else 2),
            -pairs[item[0]][1] if pairs[item[0]][0] < 0 else pairs[item[0]][1],
            item[1],
        ),
    )
    expected = {
        index: Fraction(position, len(expected_order) - 1)
        for position, (index, _asset) in enumerate(expected_order)
    }
    assert tuple(ranks[index] for index, _asset in members) == tuple(
        expected[index] for index, _asset in members
    )
    # every surd cell carries exactly the independently computed radicand and sign
    for index, _asset in members:
        if isinstance(zscores[index], ExactRoot):
            assert zscores[index].radicand == pairs[index][1]
            assert zscores[index].negative == (pairs[index][0] < 0)


# --------------------------------------------------- the evaluator's cross-section ranking
def test_the_evaluator_ranking_of_a_surd_operand_is_exact(tmp_path: Path) -> None:
    """``ranked_cross_section`` orders surd order keys by sign/radicand, ties by id (PD5)."""
    world = _fixture_world(tmp_path)
    build = build_decision_panel(world)
    program = compile_source(_block("rank(volatility(days=7d))"), limits=load_limits())
    rows = score_rows(program.expression("score"), build, mask=program.expression("mask"))
    decisions = decision_scores_from_rows(
        rows.score, operand_rows=rows.operand, mask_rows=rows.mask, build=build
    )
    ranked = ranked_cross_section(decisions[-1])
    last = len(build.days) - 1
    volatility = evaluate_all(parse_expression("volatility(days=7)"), build.panel)[last]
    eligible = build.panel.field_values("eligible")[last]
    members = [(index, asset) for index, asset in enumerate(build.assets) if eligible[index]]
    expected = [
        asset
        for index, asset in sorted(
            members, key=lambda item: (-_exact_radicand(volatility[item[0]]), item[1])
        )
    ]
    assert [name for name, _value in ranked] == expected
    assert all(isinstance(value, ExactRoot) for _name, value in ranked)
    for name, value in ranked:
        index = next(index for index, asset in members if asset == name)
        assert value == volatility[index]
    # the full evaluator path accepts the program over the fixture world's declared decisions
    outcome = evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=world,
            decision_days=build.days[5:],
            return_days=build.days[5:],
            cost_model=evaluation_cost_model(),
        )
    )
    assert outcome.result.series.days == build.days[5:]


def test_the_evaluator_ranking_of_a_rational_cross_section_is_unchanged(tmp_path: Path) -> None:
    """A rational cross-section orders exactly as the pre-change ``(-value, id)`` sort did."""
    build = _fixture_build(tmp_path)
    program = compile_source(_block("rank(close)"), limits=load_limits())
    rows = score_rows(program.expression("score"), build, mask=program.expression("mask"))
    decisions = decision_scores_from_rows(
        rows.score, operand_rows=rows.operand, mask_rows=rows.mask, build=build
    )
    ranked = ranked_cross_section(decisions[-1])
    last = len(build.days) - 1
    close_row = build.panel.field_values("close")[last]
    eligible = build.panel.field_values("eligible")[last]
    members = [(index, asset) for index, asset in enumerate(build.assets) if eligible[index]]
    expected = [
        asset for index, asset in sorted(members, key=lambda item: (-close_row[item[0]], item[1]))
    ]
    assert [name for name, _value in ranked] == expected
    assert all(isinstance(value, Fraction) for _name, value in ranked)


# ------------------------------------------------------------- the arithmetic boundary
def test_arithmetic_on_a_surd_stays_refused() -> None:
    """Only ordering gained support: any arithmetic node receiving a surd keeps the ValueError."""
    panel = _panel()
    sources = (
        "trailing_mean(ret_1d, days=2) / volatility(days=2)",
        "volatility(days=3) + 1",
        "volatility(days=3) * 2",
        "1 - volatility(days=3)",
        "zscore(volatility(days=3), universe=eligible)",
    )
    for source in sources:
        with pytest.raises(
            ValueError, match=r"^arithmetic on an exact surd is not used by the reference library$"
        ):
            evaluate_all(parse_expression(source), panel)


def test_the_surd_ordering_is_deterministic(tmp_path: Path) -> None:
    """Two evaluations of the same program are equal; nothing depends on a clock or a seed."""
    build = _fixture_build(tmp_path)
    for source in (
        "rank(volatility(days=7), universe=eligible)",
        "rank(zscore(close, universe=eligible), universe=eligible)",
    ):
        expression = parse_expression(source)
        first = evaluate_all(expression, build.panel)
        second = evaluate_all(expression, build.panel)
        assert first == second


# -------------------------------------------------------------- the real tape (read-only)
def _require_real_world() -> Path:
    """Skip when the gitignored real tape is absent (an environment condition, not a weak test)."""
    missing = [
        str(REAL_WORLD / name)
        for name in ("bars_daily.csv", "universe_member.csv")
        if not (REAL_WORLD / name).is_file()
    ]
    if missing:
        pytest.skip(f"the gitignored P1-REAL-0009 world is not in this checkout: {missing}")
    return REAL_WORLD


def _real_panel(
    world_dir: Path, decision_day: str
) -> tuple[Panel, tuple[str, ...], tuple[str, ...]]:
    """The eight panel rows ending at one decision day, from the world's own tables (read-only).

    The close cell of a row is the newest daily bar strictly before that day's 00:00 decision
    instant (the world's ``newest_bar_before`` rule: an unusable newest bar keeps its reason; no
    earlier bar is ``pre_listing``). The eligible cell is the membership row at the instant.
    """
    days = tuple(
        (date.fromisoformat(decision_day) - timedelta(days=offset)).isoformat()
        for offset in range(7, -1, -1)
    )
    day_set = set(days)
    bars: dict[str, list[tuple[str, str, Fraction, bool, str]]] = {}
    universe: set[str] = set()
    with (world_dir / "bars_daily.csv").open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            instrument = row["instrument_id"]
            universe.add(instrument)
            bars.setdefault(instrument, []).append(
                (
                    row["date"],
                    row["close_time"],
                    Fraction(row["close"]),
                    row["usable"] == "true",
                    row["reason"],
                )
            )
    eligible_by_day: dict[str, set[str]] = {}
    with (world_dir / "universe_member.csv").open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            instrument = row["instrument_id"]
            universe.add(instrument)
            day_iso = row["decision_time"][:10]
            if day_iso in day_set and row["eligible"] == "true":
                eligible_by_day.setdefault(day_iso, set()).add(instrument)
    for entries in bars.values():
        entries.sort(key=lambda entry: (entry[0], entry[1]))
    dates_of = {instrument: [entry[0] for entry in entries] for instrument, entries in bars.items()}
    assets = tuple(sorted(universe))
    close_rows: list[tuple[Fraction | Missing, ...]] = []
    for day_iso in days:
        cells: list[Fraction | Missing] = []
        for asset in assets:
            entries = bars.get(asset, [])
            position = bisect.bisect_left(dates_of.get(asset, []), day_iso)
            if position == 0:
                cells.append(Missing(MissingReason.PRE_LISTING))
                continue
            _day, _close_time, close, usable, reason = entries[position - 1]
            cells.append(close if usable else Missing(MissingReason(reason)))
        close_rows.append(tuple(cells))
    eligible_rows = tuple(
        tuple(asset in eligible_by_day.get(day_iso, set()) for asset in assets) for day_iso in days
    )
    panel = Panel(
        decisions=days,
        assets=assets,
        columns=(("close", tuple(close_rows)), ("eligible", eligible_rows)),
    )
    return panel, assets, days


def test_the_real_tape_volatility_rank_matches_the_exact_radicands() -> None:
    """One P1-REAL-0009 decision day: ``rank(volatility(days=7))`` evaluates, exactly.

    The top/bottom quintile ordering of the evaluator's ranking is compared with an independent
    exact sort of the trailing variances (the surds' radicands) computed by hand from the same
    world's closes -- no float and no decimal.
    """
    world_dir = _require_real_world()
    panel, assets, days = _real_panel(world_dir, REAL_DECISION_DAY)
    last = len(days) - 1
    index_of = {asset: index for index, asset in enumerate(assets)}
    close_rows = panel.field_values("close")
    eligible = panel.field_values("eligible")[last]
    volatility_rows = evaluate_all(parse_expression("volatility(days=7)"), panel)
    rank_rows = evaluate_all(parse_expression("rank(volatility(days=7), universe=eligible)"), panel)
    variances: dict[str, Fraction] = {}
    for index, asset in enumerate(assets):
        if not eligible[index]:
            continue
        window = [close_rows[row][index] for row in range(last - 7, last + 1)]
        if any(isinstance(cell, Missing) for cell in window):
            continue
        returns = [window[step] / window[step - 1] - 1 for step in range(1, len(window))]
        mean = sum(returns, Fraction(0)) / len(returns)
        variances[asset] = sum(((value - mean) ** 2 for value in returns), Fraction(0)) / (
            len(returns) - 1
        )
    assert variances, "the decision day must carry a full eligible window"
    for asset, variance in variances.items():
        cell = volatility_rows[last][index_of[asset]]
        assert _exact_radicand(cell) == variance
        if isinstance(cell, ExactRoot):
            assert not cell.negative
    # exact ascending order by (radicand, instrument id) -> the rank positions
    ascending = sorted(variances, key=lambda asset: (variances[asset], asset))
    assert len(ascending) >= 5
    expected_rank = {
        asset: Fraction(position, len(ascending) - 1) for position, asset in enumerate(ascending)
    }
    for asset, expected in expected_rank.items():
        assert rank_rows[last][index_of[asset]] == expected, asset
    # the evaluator's ranking (descending, PD5 id tie-break) and its top/bottom quintile
    build = PanelBuild(panel=panel, days=days, assets=assets, membership={}, read_days=())
    decision = decision_scores_from_rows(
        rank_rows,
        operand_rows=volatility_rows,
        mask_rows=panel.field_values("eligible"),
        build=build,
        decisions=(REAL_DECISION_DAY,),
    )[0]
    ranked = ranked_cross_section(decision)
    expected_descending = sorted(variances, key=lambda asset: (-variances[asset], asset))
    assert [name for name, _value in ranked] == expected_descending
    assert any(isinstance(value, ExactRoot) for _name, value in ranked)
    per_leg = len(ranked) // 5
    assert per_leg >= 1
    assert [name for name, _value in ranked[:per_leg]] == expected_descending[:per_leg]
    assert [name for name, _value in ranked[-per_leg:]] == expected_descending[-per_leg:]
