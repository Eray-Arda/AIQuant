# ruff: noqa: S311 - seeded random.Random shuffles test operands only (reproducible, not security)
"""The threshold-gated cross-day aggregation: routing, recorded mode, precision, determinism.

``aiquant.crypto.baselines.aggregate`` moves a report aggregate to bounded decimal arithmetic
exactly when one of its own operands exceeds the declared digit limit (PROPOSED DEFAULT: 2,000
decimal digits) and accumulates at the declared precision (PROPOSED DEFAULT: 30 significant
digits) under an explicit local ``decimal`` context. These tests pin the properties the live
full-span stall requires the path to have:

* the routing is exact at the boundary — an operand of exactly the limit stays exact, one digit
  more switches — tested on the numerator and the denominator, and through a real fold;
* below the limit every gated function equals the pre-existing exact expression (the fixture bytes
  cannot move; the fixture-level comparison is the integration test's job);
* above the limit the published record names the mode and the precision, and the reading matches
  the exactly computed value within the proven accumulation bound (the tests compute both);
* the mode is a pure function of the operands: the same inputs give the same mode and the same
  bytes twice, and one huge operand switches its **whole** fold (never a mid-fold switch);
* the operand conversion is the correctly rounded 15-digit reading ``exact._significant_decimal``
  documents (the equivalence ``_significant_decimal`` itself is pinned against ``decimal_text`` by
  ``test_pb5_serialization``; the difference here — a terminating expansion longer than the digit
  count rounds instead of expanding — is asserted as the documented distinction).
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.crypto.baselines import report as report_module
from aiquant.crypto.baselines.aggregate import (
    BOUNDED_AGGREGATION_NOTE,
    BOUNDED_AGGREGATION_PRECISION,
    MAX_EXACT_AGGREGATION_DIGITS,
    Aggregation,
    Bounded,
    _PowerOfTen,
    aggregate_text,
    derived_aggregation,
    exceeds_exact_limit,
    is_zero,
    product_aggregate,
    ratio_minus_one,
    scale_aggregate,
    sum_aggregate,
)
from aiquant.crypto.baselines.exact import _significant_decimal
from aiquant.runs.numbers import decimal_text

#: Exactly at the limit (2,000 decimal digits) and one digit above it.
AT_LIMIT: Fraction = Fraction(10**1999)
OVER_LIMIT: Fraction = Fraction(10**2000)


def _chained_terms(count: int, target_digits: int) -> list[Fraction]:
    """``count`` terms whose shared denominator ends at ~``target_digits`` digits.

    The shape of the real ``_contributions`` fold: each day's denominator is the previous day's
    times that day's factor, so the terms are chained and the fold's own cost grows with the day.
    The early terms are below the digit limit and the last ones above it.
    """
    factor_digits = max(3, target_digits // count)
    factor = 10**factor_digits + 1
    denominator = 3 ** (target_digits // 8)
    numerator = 7 ** (target_digits // 8)
    terms: list[Fraction] = []
    for index in range(count):
        denominator *= factor + 2 * index
        terms.append(Fraction(numerator + 10**6 + index, denominator))
    return terms


def _exact_reference(value: Fraction, digits: int) -> Decimal:
    """``value`` at ``digits`` significant digits through the (slow) ambient-free decimal route.

    Only small test values ever reach this: ``Decimal(n) / Decimal(d)`` converts the huge integers
    through the quadratic C route, which is exactly what the production conversion avoids.
    """
    with localcontext() as context:
        context.prec = digits + 20
        return Decimal(value.numerator) / Decimal(value.denominator)


# ------------------------------------------------------------------------------- the routing
def test_the_declared_thresholds_are_the_proposed_defaults() -> None:
    assert MAX_EXACT_AGGREGATION_DIGITS == 2000
    assert BOUNDED_AGGREGATION_PRECISION == 30


def test_the_digit_limit_routes_exactly_at_the_boundary() -> None:
    """2,000 digits stays exact, 2,001 switches — for the numerator and the denominator alike."""
    assert exceeds_exact_limit(AT_LIMIT) is False
    assert exceeds_exact_limit(OVER_LIMIT) is True
    assert exceeds_exact_limit(Fraction(1, 10**1999)) is False
    assert exceeds_exact_limit(Fraction(1, 10**2000)) is True
    assert Aggregation.for_values((AT_LIMIT,)).mode == "exact"
    assert Aggregation.for_values((OVER_LIMIT,)).mode == "bounded"
    # a negative numerator counts its digits, not its sign
    assert exceeds_exact_limit(-AT_LIMIT) is False
    assert exceeds_exact_limit(-OVER_LIMIT) is True
    assert exceeds_exact_limit(Fraction(-1, 10**2000)) is True


def test_a_fold_is_exact_below_the_limit_and_bounded_above_it() -> None:
    assert isinstance(sum_aggregate((AT_LIMIT, Fraction(1))), Fraction)
    assert isinstance(sum_aggregate((Fraction(1), Fraction(2, 3))), Fraction)
    bounded = sum_aggregate((AT_LIMIT, OVER_LIMIT))
    assert isinstance(bounded, Bounded)
    assert bounded.precision == BOUNDED_AGGREGATION_PRECISION
    assert isinstance(product_aggregate((OVER_LIMIT, Fraction(1, 3))), Bounded)
    assert isinstance(ratio_minus_one(OVER_LIMIT, AT_LIMIT), Bounded)
    assert isinstance(scale_aggregate(OVER_LIMIT, 365), Bounded)
    assert isinstance(scale_aggregate(AT_LIMIT, 365), Fraction)


def test_one_operand_above_the_limit_switches_the_whole_fold_never_mid_fold() -> None:
    """A huge operand last, first or in the middle: one mode, fixed before the fold starts."""
    small = [Fraction(index + 1, 7) for index in range(5)]
    huge = OVER_LIMIT
    for terms in (
        [*small, huge],
        [huge, *small],
        [small[0], small[1], huge, small[2], small[3]],
    ):
        aggregation = Aggregation.for_values(terms)
        assert aggregation.mode == "bounded"
        total = aggregation.wrap(aggregation.sum(terms))
        assert isinstance(total, Bounded)
        # the same fold through the module's one-shot helper gives the identical reading
        assert sum_aggregate(tuple(terms)) == total
    # and an all-small fold never becomes bounded "because of the running total"
    aggregation = Aggregation.for_values(small)
    assert aggregation.mode == "exact"
    assert isinstance(aggregation.wrap(aggregation.sum(small)), Fraction)


def test_the_mode_is_a_pure_function_of_the_operands_whatever_the_order() -> None:
    terms = _chained_terms(12, 2400)
    forward = sum_aggregate(tuple(terms))
    backward = sum_aggregate(tuple(reversed(terms)))
    assert isinstance(forward, Bounded)
    assert isinstance(backward, Bounded)
    # the accumulation order is the fold's own business, but the reading order is the caller's:
    # reversing the operands changes nothing about the mode
    assert forward.precision == backward.precision == BOUNDED_AGGREGATION_PRECISION


# ------------------------------------------------------------------- the exact path is unchanged
def test_below_the_limit_every_gated_function_is_the_old_expression() -> None:
    """Every gated site recomputed by hand with the pre-existing exact expressions."""
    returns = [Fraction(1, 100), Fraction(-1, 200), Fraction(3, 1000)]
    days = [date(2026, 1, 5) + timedelta(days=index) for index in range(len(returns))]
    equity = [Fraction(100_000)]
    for value in returns:
        equity.append(equity[-1] * (1 + value))
    # daily_mean_std: the pre-existing formula, term by term
    count = len(returns)
    mean_reference = sum(returns, Fraction(0)) / count
    variance_reference = (
        sum(((value - mean_reference) ** 2 for value in returns), Fraction(0)) / count
    )
    mean, std = report_module.daily_mean_std(tuple(returns))
    assert mean == mean_reference
    assert std == report_module._sqrt_fraction(variance_reference)
    # the drawdown loop over the equity path: the pre-existing expression
    reference_drawdown = Fraction(0)
    peak = equity[0]
    for value in equity:
        if value > peak:
            peak = value
        reference_drawdown = max(reference_drawdown, 1 - value / peak)
    drawdown, duration, _, _ = report_module.max_drawdown_days(tuple(equity), tuple(days))
    assert drawdown == reference_drawdown
    del duration
    # the monthly panel: the pre-existing per-month ratio (one month here, a second one beside it)
    panel = report_module.monthly_panel_from_equity(tuple(days), tuple(equity))
    assert dict(panel) == {"2026-01": equity[-1] / equity[0] - 1}
    two_month_days = [date(2026, 1, 30), date(2026, 1, 31), date(2026, 2, 2)]
    two_month_equity = [Fraction(100_000), Fraction(100_100), Fraction(100_050), Fraction(100_200)]
    panel = report_module.monthly_panel_from_equity(tuple(two_month_days), tuple(two_month_equity))
    assert dict(panel) == {
        "2026-01": two_month_equity[2] / two_month_equity[0] - 1,
        "2026-02": two_month_equity[3] / two_month_equity[2] - 1,
    }
    # the rolling seven-day window: the pre-existing per-window ratio (eight days, two windows)
    week_days = [date(2026, 3, 1) + timedelta(days=index) for index in range(8)]
    week_steps = [
        Fraction(1, 100),
        Fraction(-1, 50),
        Fraction(1, 200),
        Fraction(1, 300),
        Fraction(1, 400),
        Fraction(1, 500),
        Fraction(1, 600),
        Fraction(1, 700),
    ]
    week_equity = [Fraction(100_000)]
    for step in week_steps:
        week_equity.append(week_equity[-1] * (1 + step))
    reference_week, reference_start = min(
        (week_equity[start + 7] / week_equity[start] - 1, week_days[start])
        for start in range(len(week_days) - 6)
    )
    week, week_start = report_module.worst_week_from_equity(tuple(week_days), tuple(week_equity))
    assert week == reference_week
    assert week_start == reference_start
    # the compounded scenario: the pre-existing running product
    reference_compounded = Fraction(1)
    for value in returns:
        reference_compounded *= 1 + value
    assert report_module._compounded(tuple(returns)) == reference_compounded - 1
    # the source's own drawdown record: the exact str rendering, no record key
    assert isinstance(report_module._drawdown_mapping(tuple(returns))["max_drawdown"], str)
    # the gated contributions are byte-identical plain strings on a fixture-scale source
    long_total, short_total, concentration = report_module._contributions(_small_source())
    assert isinstance(long_total, Fraction)
    assert isinstance(short_total, Fraction)
    cells = [dict(cell) for cell in concentration.values()]
    assert all(isinstance(cell["contribution"], str) for cell in cells)
    assert all(isinstance(cell["mean_weight"], str) for cell in cells)
    assert all("aggregation" not in cell for cell in cells)
    # the report-level note is absent when no bounded aggregate exists
    document = dict(
        report_module.baseline_report(header={"x": 1}, sources=[_small_source()]).as_mapping()
    )
    assert "aggregation" not in document
    assert "aggregation" not in document["packets"]["tiny"]["turnover"]


def _small_source() -> report_module.BaselineSource:
    """A fixture-scale source: every operand far below the digit limit."""
    days = tuple(date(2026, 2, 1) + timedelta(days=index) for index in range(4))
    returns = (Fraction(1, 100), Fraction(-1, 150), Fraction(1, 300), Fraction(1, 1000))
    equity: list[Fraction] = [Fraction(100_000)]
    for value in returns:
        equity.append(equity[-1] * (1 + value))
    contributions = {
        day: {f"binance_usdm:NAME{index}USDT": returns[index] / 10}
        for index, day in enumerate(days)
    }
    return report_module.BaselineSource(
        name="tiny",
        label="test",
        denominator_usd=Fraction(100_000),
        denominator_label="100,000 USD",
        precision_text="exact",
        starting_equity_usd=equity[0],
        equity_usd=tuple(equity[1:]),
        days=days,
        net_returns=returns,
        no_cost_returns=returns,
        gross_pnl_usd=tuple(equity[index + 1] - equity[index] for index in range(len(days))),
        funding_usd=tuple(Fraction(0) for _ in days),
        trading_costs_usd=tuple(Fraction(0) for _ in days),
        gross_exposure=tuple(Fraction(1) for _ in days),
        net_exposure=tuple(Fraction(0) for _ in days),
        turnover=tuple(Fraction(1, 50) for _ in days),
        cost_components={
            day: {"fee": Fraction(1, 1000), "half_spread": Fraction(0), "impact": Fraction(0)}
            for day in days
        },
        cost_scenarios={"x1": returns, "x2": returns},
        contributions=contributions,
        signed_exposure={
            day: {name: Fraction(1, 10) for name in contributions[day]} for day in days
        },
    )


# ------------------------------------------------------------- the bounded reading and its bound
def test_a_bounded_fold_matches_the_exact_value_within_the_declared_precision() -> None:
    """The mid-size case: both values computed (the exact one is affordable at ~2,500 digits).

    The terms are positive and of one magnitude band (the first dominates), so every partial sum's
    adjusted exponent is the final one's and the documented accumulation bound is literal: each of
    the fold's steps rounds at most a half unit in the 30th significant digit off, so the reading
    differs from the exact value by at most ``steps x 0.5 x 10**-29`` relative.
    """
    terms = _chained_terms(40, 2400)
    exact = sum(terms, Fraction(0))
    reference = _exact_reference(exact, 40)
    bounded = sum_aggregate(tuple(terms))
    assert isinstance(bounded, Bounded)
    reading = bounded.decimal
    assert abs(reference - reading) <= abs(reference) * Decimal(len(terms)) * Decimal("5e-30")
    # and stronger: no precision is lost beyond the declared digits — the first 25 significant
    # digits are the exact value's own (the published readings are 8-25 digits, so nothing the
    # report publishes can feel the accumulation)
    assert abs(reference - reading) <= abs(reference) * Decimal("1e-25")
    # the same for a bounded product and a bounded ratio
    factors = [1 + value for value in terms]
    product = product_aggregate(tuple(factors))
    assert isinstance(product, Bounded)
    exact_product = Fraction(1)
    for factor in factors:
        exact_product *= factor
    product_reference = _exact_reference(exact_product, 40)
    assert abs(product_reference - product.decimal) <= abs(product_reference) * (
        Decimal(len(factors)) * Decimal("5e-30")
    )
    assert abs(product_reference - product.decimal) <= abs(product_reference) * Decimal("1e-25")
    ratio = ratio_minus_one(terms[-1], terms[0])
    assert isinstance(ratio, Bounded)
    exact_ratio = terms[-1] / terms[0] - 1
    ratio_reference = _exact_reference(exact_ratio, 40)
    assert abs(ratio_reference - ratio.decimal) <= abs(ratio_reference) * Decimal("1e-25")


def test_the_conversion_is_the_correctly_rounded_reading() -> None:
    """The operand conversion equals the documented 15-digit reading for non-terminating values."""
    corpus = [
        Fraction(2, 3),
        Fraction(-22, 7),
        Fraction(10**15, 3),
        Fraction(7, 3 * 10**30),
        Fraction(1, 3 * 10**25),
        Fraction(3**300 + 1, 7 * 3**300),
        Fraction(10**40 + 1, 3),
    ]
    for value in corpus:
        text, is_exact = decimal_text(value)
        assert is_exact is False, value
        mine = Aggregation.bounded(15).convert(value)
        assert mine == Decimal(text), value
        documented, documented_exact = _significant_decimal(value)
        assert documented_exact is False, value
        assert mine == Decimal(documented), value
    # a terminating expansion longer than the digit count: the documented renderer expands it
    # exactly (its contract for the encoded fields), the bounded conversion rounds it — the
    # documented distinction, and the rounded value is the correctly rounded one
    terminating = Fraction(2000000000000001, 4000000000000000)  # 0.50000000000000025
    assert _significant_decimal(terminating) == ("0.50000000000000025", True)
    mine = Aggregation.bounded(15).convert(terminating)
    assert mine == Decimal("0.500000000000000")
    assert mine == _exact_reference(terminating, 15).quantize(Decimal("0.000000000000001"))


def test_the_power_cache_returns_the_exact_powers_and_no_reading_moves() -> None:
    """The fold's shared ``10**n`` cache is a performance device: exact integers either way.

    The cached power is stepped by the exact difference, so it equals a fresh ``10**n`` for any
    access order, and the conversions of a fold's operands are identical whatever order they are
    visited in (which is what makes the fold's reading independent of the cache's state).
    """
    powers = _PowerOfTen()
    for exponent in (0, 5, 500, 2_500, 40, 2_500, 0):
        assert powers.of(exponent) == 10**exponent
    terms = _chained_terms(30, 2500)
    forward = Aggregation.bounded()
    readings = [forward.convert(value) for value in terms]
    backward = Aggregation.bounded()
    reversed_readings = [backward.convert(value) for value in reversed(terms)]
    assert readings == list(reversed(reversed_readings))
    shuffled = list(terms)
    random.Random(20261014).shuffle(shuffled)
    third = Aggregation.bounded()
    by_identity = {id(value): third.convert(value) for value in shuffled}
    for index, value in enumerate(terms):
        assert by_identity[id(value)] == readings[index]


def test_the_published_record_names_the_mode_and_the_precision() -> None:
    assert aggregate_text(Fraction(1, 3)) == "1/3"
    record = aggregate_text(Bounded(Decimal("0.333333333333333333333333333333"), 30))
    assert record == {
        "decimal": "0.333333333333333333333333333333",
        "aggregation": {
            "mode": "bounded",
            "precision": 30,
            "note": BOUNDED_AGGREGATION_NOTE,
        },
    }
    assert sum_aggregate((Fraction(1), Fraction(2))) == Fraction(3)


def test_a_bounded_reading_never_carries_more_than_the_declared_digits() -> None:
    terms = _chained_terms(25, 2600)
    bounded = sum_aggregate(tuple(terms))
    assert isinstance(bounded, Bounded)
    assert len(bounded.decimal.as_tuple().digits) <= BOUNDED_AGGREGATION_PRECISION


def test_mixing_precisions_and_entering_the_exact_mode_refuse_loudly() -> None:
    with pytest.raises(report_module.InputError):
        Aggregation.for_values((Bounded(Decimal(1), 30), Bounded(Decimal(1), 40)))
    with pytest.raises(report_module.InputError):
        Aggregation.exact().add(Bounded(Decimal(1), 30), Fraction(1))
    with pytest.raises(report_module.InputError):
        Aggregation.exact().wrap(Decimal(1))
    with pytest.raises(report_module.InputError):
        Aggregation.bounded(30).wrap(Fraction(1))
    with pytest.raises(report_module.InputError):
        Aggregation.bounded(1)
    with pytest.raises(report_module.InputError):
        Bounded(Decimal(1), 1)
    with pytest.raises(report_module.InputError):
        Bounded(Fraction(1), 30)  # type: ignore[arg-type]
    assert is_zero(Bounded(Decimal(0), 30)) is True
    assert is_zero(Fraction(0)) is True
    assert is_zero(Fraction(1, 10**30)) is False


# ------------------------------------------------------------------------------- determinism
def test_two_runs_of_one_report_give_identical_bytes() -> None:
    """Same inputs, same mode, same reading, same bytes — twice, in the same process."""
    source = _huge_source()
    first = report_module.baseline_report(header={"h": "x"}, sources=[source])
    second = report_module.baseline_report(header={"h": "x"}, sources=[source])
    first_mapping = dict(first.as_mapping())
    second_mapping = dict(second.as_mapping())
    assert first_mapping == second_mapping
    encoded_first = json.dumps(report_module._jsonable(first_mapping), sort_keys=True)
    encoded_second = json.dumps(report_module._jsonable(second_mapping), sort_keys=True)
    assert encoded_first == encoded_second
    assert report_module.render_markdown(first) == report_module.render_markdown(second)
    # the digest identity moves together with the bytes
    from aiquant.engine.canonical import events_hash

    assert events_hash([first_mapping]) == events_hash([second_mapping])


def _huge_source() -> report_module.BaselineSource:
    """A source with one above-the-limit operand in every cross-day aggregate.

    Eight days so the rolling seven-day window (:func:`report.worst_week_from_equity`) really
    runs; the huge operand appears on the first days and one negative contribution on the last, so
    the long and the short totals both have huge operands.
    """
    days = tuple(date(2026, 3, 1) + timedelta(days=index) for index in range(8))
    huge = Fraction(3**9000 + 1, 3**9001)  # ~4,295 digits: above the limit, cheap to compute
    returns = (
        huge,
        Fraction(1, 100),
        huge + Fraction(1, 10**6),
        Fraction(1, 200),
        Fraction(1, 300),
        Fraction(1, 400),
        Fraction(1, 500),
        Fraction(1, 600),
    )
    equity: list[Fraction] = [Fraction(100_000)]
    for value in returns:
        equity.append(equity[-1] * (1 + value))
    contributions = {
        days[0]: {"binance_usdm:BTCUSDT": huge},
        days[1]: {"binance_usdm:BTCUSDT": Fraction(1, 50)},
        days[7]: {"binance_usdm:ETHUSDT": -huge},
    }
    return report_module.BaselineSource(
        name="huge",
        label="test",
        denominator_usd=Fraction(100_000),
        denominator_label="100,000 USD",
        precision_text="exact",
        starting_equity_usd=equity[0],
        equity_usd=tuple(equity[1:]),
        days=days,
        net_returns=returns,
        no_cost_returns=returns,
        gross_pnl_usd=tuple(
            equity[index + 1] - equity[index] + huge + huge for index in range(len(days))
        ),
        funding_usd=tuple(huge for _ in days),
        trading_costs_usd=tuple(huge for _ in days),
        gross_exposure=tuple(Fraction(1) for _ in days),
        net_exposure=tuple(Fraction(1) for _ in days),
        turnover=tuple(huge for _ in days),
        cost_components={
            day: {"fee": huge, "half_spread": Fraction(0), "impact": Fraction(0)} for day in days
        },
        cost_scenarios={"x1": returns, "x2": tuple(value * 2 for value in returns)},
        contributions=contributions,
        signed_exposure={
            day: {name: Fraction(1, 10) for name in day_map}
            for day, day_map in contributions.items()
        },
    )


def test_every_aggregating_site_of_the_packet_is_gated_on_the_huge_source() -> None:
    source = _huge_source()
    packet = report_module.baseline_packet(source)
    assert isinstance(packet.cumulative_return, Bounded)
    assert isinstance(packet.arithmetic_constant_denominator_return, Bounded)
    assert isinstance(packet.max_drawdown, Bounded)
    assert isinstance(packet.worst_week, Bounded)
    assert isinstance(packet.daily_mean, Bounded)
    assert isinstance(packet.daily_std, Bounded)
    assert isinstance(packet.annual_mean, Bounded)
    assert isinstance(packet.sharpe, Bounded)
    assert isinstance(packet.autocorrelation_1, Bounded)
    assert all(isinstance(value, Bounded) for value in packet.monthly_returns.values())
    assert isinstance(packet.long_contribution, Bounded)
    assert isinstance(packet.short_contribution, Bounded)
    assert isinstance(packet.turnover, Bounded)
    # per-aggregate modes again: the fee component (huge operands) is bounded, the two components
    # whose every operand is exactly zero stay the exact zero
    assert isinstance(packet.costs_by_component["fee"], Bounded)
    assert packet.costs_by_component["half_spread"] == Fraction(0)
    assert packet.costs_by_component["impact"] == Fraction(0)
    assert isinstance(packet.funding_contribution, Bounded)
    assert all(
        isinstance(cell["contribution"], dict) and "aggregation" in cell["contribution"]
        for cell in packet.instrument_concentration.values()
    )
    assert all(isinstance(value, Bounded) for value in packet.cost_scenarios.values())
    # the selections and records stay exact: the worst day is a comparison, the equity a value
    assert isinstance(packet.worst_day, Fraction)
    assert isinstance(packet.cumulative_equity_usd, Fraction)
    assert isinstance(packet.sharpe_stderr, Fraction)  # count-only: never data-dependent
    # the source's own drawdown record is gated too, and the report note names the contract
    mapping = dict(report_module.baseline_report(header={"h": "x"}, sources=[source]).as_mapping())
    drawdown = mapping["baselines"]["huge"]["drawdown"]["max_drawdown"]
    assert isinstance(drawdown, dict)
    assert drawdown["aggregation"]["mode"] == "bounded"
    assert mapping["aggregation"]["max_exact_aggregation_digits"] == 2000
    assert mapping["aggregation"]["precision"] == 30


def test_the_bounded_packet_keeps_every_published_byte_stable_across_two_runs(
    tmp_path: Path,
) -> None:
    first_dir, second_dir = tmp_path / "first", tmp_path / "second"
    source = _huge_source()
    report = report_module.baseline_report(header={"h": "x"}, sources=[source])
    first = report_module.write_report(report, first_dir)
    second = report_module.write_report(
        report_module.baseline_report(header={"h": "x"}, sources=[source]), second_dir
    )
    assert first == second
    assert (first_dir / "baselines.json").read_bytes() == (
        second_dir / "baselines.json"
    ).read_bytes()
    assert (first_dir / "baselines.md").read_bytes() == (second_dir / "baselines.md").read_bytes()
    payload = json.loads((first_dir / "baselines.json").read_text(encoding="utf-8"))
    assert payload["aggregation"]["mode"] == "bounded"
    # the bounded readings appear in the markdown as readings, never as digests
    markdown = (first_dir / "baselines.md").read_text(encoding="utf-8")
    assert "fraction_sha256" not in markdown
    assert "cumulative return:" in markdown


def test_derived_aggregation_inherits_the_bounded_mode_from_its_operands() -> None:
    bounded = Bounded(Decimal("0.5"), 30)
    aggregation = derived_aggregation(bounded)
    assert aggregation.mode == "bounded"
    total = aggregation.wrap(aggregation.add(bounded, Fraction(1, 4)))
    assert isinstance(total, Bounded)
    assert total.decimal == Decimal("0.75")
