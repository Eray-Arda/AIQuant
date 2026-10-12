"""Unit tests of PB4's risk layer: the surd algebra, the caps pipeline, margin and class-(iii).

Sources: [G p.18, 19]; PD8/PD10/PD11/PD13 v2/PD21/PD27; the D102 readings (the caps order with no
redistribution, the sqrt(365) population covariance scalar, maintenance 1/80 at the mark, the
rounding event, the class-(iii) orderings) and the pb4 fixture SCHEMA's escalation list. Every
rejection path is exercised: the layer refuses rather than rounding or defaulting.
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.crypto.ledger import risk as risk_policy
from aiquant.crypto.ledger.errors import InputError, MissingObservationError
from aiquant.crypto.ledger.fixture_world import load_fixture_world, load_ledger_parameters
from aiquant.crypto.ledger.inputs import MarketWorld, parse_instant
from aiquant.crypto.ledger.radical import (
    Radical,
    weight_abs_sum,
    weight_compare,
    weight_is_above,
    weight_normalise,
    weight_ratio,
    weight_scale,
    weight_sign,
    weight_sum,
    weight_text,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
PB4_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb4"


@pytest.fixture(scope="module")
def parameters() -> Any:
    return load_ledger_parameters(SPEC_PATH)


@pytest.fixture(scope="module")
def world() -> MarketWorld:
    return load_fixture_world(PB4_FIXTURE_DIR).world


# --------------------------------------------------------------------------------- the surd algebra
def test_radical_canonical_form() -> None:
    """One canonical form: a vanished root folds into the rational term."""
    assert Radical.of_square(Fraction(4)).rational_value == 2
    assert Radical.of_square(Fraction(9, 4)).rational_value == Fraction(3, 2)
    assert Radical.of_square(Fraction(0)) == Fraction(0)
    assert Radical.of_square(Fraction(2)).as_mapping()["radicand"] == "2"
    assert Radical.from_fraction(Fraction(3, 4)).rational_value == Fraction(3, 4)
    assert Radical.of(Fraction(1, 2)) == Fraction(1, 2)
    assert Radical.of(Radical(Fraction(1), Fraction(3))) == Radical(Fraction(1), Fraction(3))
    assert Radical.scaled(square=Fraction(4), factor=Fraction(3)) == Fraction(6)
    assert str(Radical(Fraction(1), Fraction(2))) == "Radical(1.sqrt(2))"
    assert str(Radical(Fraction(1), Fraction(2), Fraction(1, 3))).startswith("Radical(1/3 + ")
    assert str(Radical(Fraction(2))) == "Radical(2)"


def test_radical_rejects_non_canonical_and_negative() -> None:
    """A non-squarefree radicand, a zero with a root and a negative square all refuse."""
    with pytest.raises(InputError, match="squarefree"):
        Radical(Fraction(1), Fraction(4))
    with pytest.raises(InputError, match="radicand 1"):
        Radical(Fraction(0), Fraction(3))
    with pytest.raises(InputError, match="positive"):
        Radical(Fraction(1), Fraction(0))
    with pytest.raises(InputError, match="negative square"):
        Radical.of_square(Fraction(-1))
    with pytest.raises(InputError, match="exact Fractions"):
        Radical(Fraction(1), 3)  # type: ignore[arg-type]
    with pytest.raises(InputError, match="must be a Fraction"):
        Radical.from_fraction(3)  # type: ignore[arg-type]
    with pytest.raises(InputError, match="must be a Fraction"):
        Radical.of_square(2)  # type: ignore[arg-type]
    with pytest.raises(InputError, match="no inverse"):
        Radical(Fraction(0)).inverse()
    with pytest.raises(InputError, match="division by zero"):
        weight_ratio(Fraction(1), Fraction(0))
    with pytest.raises(InputError, match="division by zero"):
        Radical(Fraction(1), Fraction(2)) / 0
    with pytest.raises(TypeError, match="not a weight"):
        weight_compare(Fraction(1), "x")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="bool"):
        weight_compare(Fraction(1), True)


def test_radical_arithmetic_is_exact() -> None:
    """The closed algebra: sums, products, inverses and comparisons are exact."""
    root_two = Radical.of_square(Fraction(2))
    assert (root_two * root_two).rational_value == 2
    assert (root_two * root_two) == 2
    assert (root_two + root_two) == root_two * 2
    assert (Fraction(1) + root_two).as_mapping()["rational"] == "1"
    assert (root_two - root_two) == 0
    assert (root_two.inverse() * root_two).rational_value == Fraction(1)
    assert abs(Radical(Fraction(-3), Fraction(2))) == Radical(Fraction(3), Fraction(2))
    assert weight_sign(Radical(Fraction(-3), Fraction(2))) == -1
    assert weight_sign(Fraction(0)) == 0
    assert weight_sign(Fraction(2)) == 1
    assert weight_compare(Radical.of_square(Fraction(3)), Fraction(2)) == -1
    assert weight_compare(Radical.of_square(Fraction(5)), Fraction(2)) == 1
    assert weight_compare(root_two, root_two) == 0
    assert weight_is_above(Radical.of_square(Fraction(1, 100)), Fraction(1, 10)) is False
    assert weight_is_above(Radical.of_square(Fraction(9, 25)), Fraction(1, 10)) is True
    assert weight_sum([Fraction(1, 2), Radical.of_square(Fraction(2))]).as_mapping() == {
        "coefficient": "1",
        "radicand": "2",
        "decimal": "1.914213562373095048801689",
        "rational": "1/2",
    }
    assert weight_normalise(Radical(Fraction(3), Fraction(1))) == 3
    assert weight_scale(Radical.of_square(Fraction(2)), Fraction(1, 2)) == Radical(
        Fraction(1, 2), Fraction(2)
    )
    assert (
        weight_abs_sum([Fraction(-1, 2), Radical.of_square(Fraction(2))]).as_mapping()[
            "coefficient"
        ]
        == "1"
    )
    assert weight_text(Radical.of_square(Fraction(2))) == "1.414213562373095048801689"
    assert weight_text(Fraction(3, 2)) == "1.5"


def test_radical_refuses_mixed_radicands() -> None:
    """Two different irrational radicands have no single-surd form: the algebra refuses."""
    with pytest.raises(InputError, match=r"different .*radicands"):
        weight_sum([Radical.of_square(Fraction(2)), Radical.of_square(Fraction(3))])
    with pytest.raises(InputError, match=r"different .*radicands"):
        weight_compare(Radical.of_square(Fraction(2)), Radical.of_square(Fraction(3)))
    with pytest.raises(InputError, match=r"different .*radicands"):
        Radical.of_square(Fraction(2)) * Radical.of_square(Fraction(3))
    # a rational against a surd is always comparable
    assert weight_compare(Radical.of_square(Fraction(2)), Fraction(0)) == 1
    assert weight_compare(Fraction(0), Radical.of_square(Fraction(2))) == -1


def test_radical_decimal_matches_a_high_precision_product() -> None:
    """The published decimal is the true value of coefficient x sqrt(radicand), 25 digits."""
    value = Radical(Fraction(2, 7), Fraction(3))
    from decimal import Decimal, localcontext

    with localcontext() as ctx:
        ctx.prec = 60
        expected = (Decimal(2) / Decimal(7)) * Decimal(3).sqrt()
    assert value.decimal.startswith(str(expected)[:20])
    assert value.squared == Fraction(4, 49) * 3


def test_of_square_selects_the_path_by_documented_operand_size() -> None:
    """D113(b)/D121: exact at fixture scale, a 60-digit Decimal root above it - by size, no clock.

    The boundary is the documented constant ``_EXACT_FACTORISATION_MAX_BITS`` over
    ``numerator x denominator`` (every fixture operand is far inside it; a real archive's daily
    variance is hundreds of bits outside). The exact path keeps the surd (a squarefree remainder
    stays under the root), the decimal path returns the rational canonical form.
    """
    from aiquant.crypto.ledger import radical as radical_module

    threshold = radical_module._EXACT_FACTORISATION_MAX_BITS
    assert threshold > 0
    assert radical_module._DECIMAL_ROOT_PRECISION >= 34  # D53/D121's floor

    # a smooth operand whose product sits exactly ON the threshold (bit_length == threshold): the
    # exact decomposition runs and sqrt(2**(threshold-1)) = 2**((threshold-2)/2).sqrt(2)
    inside = Fraction(2 ** (threshold - 1))
    assert (inside.numerator * inside.denominator).bit_length() == threshold
    exact = Radical.of_square(inside)
    assert exact.radicand == 2
    assert exact.coefficient == 2 ** ((threshold - 2) // 2)
    assert exact.squared == inside

    # one bit beyond it: the decimal path, and the value is the correctly-rounded 60-digit root
    outside = Fraction(2**threshold * 3)
    assert (outside.numerator * outside.denominator).bit_length() > threshold
    value = Radical.of_square(outside)
    assert value.is_rational
    assert value.radicand == 1
    assert value.coefficient == 0
    with localcontext() as ctx:
        ctx.prec = 2 * radical_module._DECIMAL_ROOT_PRECISION
        reference = (Decimal(outside.numerator) / Decimal(outside.denominator)).sqrt()
    resolved = Fraction(value.rational)
    error = abs(resolved - Fraction(reference)) / Fraction(reference)
    assert error < Fraction(1, 10) ** 40  # >= 40 digits of agreement: far beyond the D113(b) 12
    # the same operand always takes the same path to the same value (no cache, no clock)
    assert Radical.of_square(outside) == value
    assert Radical.of_square(outside, negative=True) == -value


def test_of_square_large_operand_completes_without_trial_division() -> None:
    """A real-scale operand (a 900-bit product that has no small factors) never trial-divides.

    The exact path would scan up to sqrt(product) ~ 2**450 divisors and never finish; the decimal
    path returns in milliseconds. The value is published at the working precision, not exactly.
    """
    product = Fraction(2**900 + 1)  # no small factor: the exact scan would be infeasible
    value = Radical.of_square(product)
    assert value.is_rational
    # sqrt(2**900 + 1) is 2**450 to within 1e-271, so a 60-digit root is 2**450 to 1e-59
    half = Fraction(2**450)
    assert abs(value.rational - half) / half < Fraction(1, 10**50)
    assert value.squared != product  # a 60-digit root is a declared approximation, never "exact"


def test_production_precision_records_the_radical_selection() -> None:
    """The D113(b) production record states the selection; the fixture record stays exact-only."""
    from aiquant.crypto.baselines.panels import TargetPrecision
    from aiquant.crypto.ledger.radical import square_root_reading

    reading = square_root_reading()
    assert "96 bits" in reading
    assert "60-significant-digit" in reading
    assert "Fraction(Decimal" in reading
    production_text = TargetPrecision.production().text
    assert "12 significant decimal digits" in production_text
    assert reading in production_text
    assert "96 bits" not in TargetPrecision.exact().text


def test_balanced_sum_is_the_left_fold_value() -> None:
    """The pairwise accumulation is a pure implementation change: the exact value is identical.

    Exact addition is associative and commutative, so a balanced tree returns the very reduced
    fraction a left fold returns (the real archive's quadratic form is where it pays: thousands of
    large-denominator terms whose left fold reduces a multi-million-bit lcm at every step).
    """
    from aiquant.crypto.ledger.radical import balanced_sum

    values = [Fraction(2**200 + index, 3**150 + index) for index in range(1, 24)]
    folded = Fraction(0)
    for value in values:
        folded += value
    assert balanced_sum(values) == folded
    assert balanced_sum(reversed(values)) == folded  # order-independent, exactly
    assert balanced_sum([]) == 0
    assert balanced_sum([Fraction(3, 7)]) == Fraction(3, 7)

    root_two = Radical.of_square(Fraction(2))
    total = weight_sum([Fraction(1, 3), root_two, Fraction(2, 5), root_two])
    shuffled = weight_sum([root_two, Fraction(2, 5), root_two, Fraction(1, 3)])
    assert total == shuffled  # one canonical form, whatever the term order
    assert total.rational == Fraction(1, 3) + Fraction(2, 5)
    assert total.coefficient == 2
    assert total.radicand == 2
    # coefficients that cancel leave the rational term alone (the canonical fold, unchanged)
    assert weight_sum([root_two, -root_two, Fraction(1, 2)]) == Fraction(1, 2)
    # the refusal still fires on a later, different radicand
    with pytest.raises(InputError, match=r"different .*radicands"):
        weight_sum([root_two, Radical.of_square(Fraction(3))])


# ------------------------------------------------------------------------------------ caps pipeline
def test_apply_caps_order_and_excess(parameters: Any) -> None:
    """D102's order (instrument -> leg -> gross), excess to cash, no redistribution."""
    limits = risk_policy.RiskLimits.for_book("xsmom", parameters)
    capped = risk_policy.apply_caps({"AAA": Fraction(12, 100), "BBB": Fraction(-1, 10)}, limits)
    assert capped.caps_order == ("instrument", "leg", "gross")
    assert capped.after_instrument_cap.weights["AAA"] == Fraction(1, 10)
    assert capped.instrument_excess == Fraction(2, 100)
    assert capped.instrument_cap_binds is True
    assert capped.leg_cap_binds is False
    assert capped.final.unallocated == Fraction(1) - capped.final.gross
    assert set(capped.stages) == {
        "candidate",
        "vol_scalar",
        "after_instrument_cap",
        "after_leg_cap",
        "after_gross_cap",
    }
    assert capped.stages["after_instrument_cap"].weights["AAA"] == Fraction(1, 10)
    assert capped.realized_gross == capped.final.gross
    mapping = capped.as_mapping()
    assert mapping["final_gross"] == "0.2"
    assert mapping["caps_order"] == ["instrument", "leg", "gross"]
    assert "stages" in mapping


def test_apply_caps_alternative_order_and_refusals(parameters: Any) -> None:
    """The fixture's published alternative order and every refusal of the pipeline."""
    limits = risk_policy.RiskLimits.for_book("xsmom", parameters)
    weights = {"AAA": Fraction(35, 100), "CCC": Fraction(25, 100), "BBB": Fraction(-1, 2)}
    leg_first = risk_policy.apply_caps(
        weights, limits, order=risk_policy.CAPS_ORDER_PB4_ALTERNATIVE
    )
    assert leg_first.caps_order == ("leg", "instrument", "gross")
    # the leg cap fires first under the alternative reading, the instrument cap under D102's
    assert leg_first.after_leg_cap.weights["AAA"] == Fraction(7, 24)
    assert leg_first.after_instrument_cap.weights["AAA"] == Fraction(1, 10)
    assert leg_first.final.weights == {
        "AAA": Fraction(1, 10),
        "CCC": Fraction(1, 10),
        "BBB": Fraction(-1, 10),
    }
    with pytest.raises(InputError, match="unknown caps order"):
        risk_policy.apply_caps(weights, limits, order=("gross", "leg", "instrument"))
    with pytest.raises(InputError, match="positive"):
        risk_policy.apply_caps(weights, limits, vol_scalar=Fraction(-1))
    with pytest.raises(InputError, match="at least one weight"):
        risk_policy.book_of({})
    with pytest.raises(InputError, match="flat book"):
        risk_policy.scale_to_gross({"AAA": Fraction(0)}, Fraction(1))
    with pytest.raises(InputError, match="negative"):
        risk_policy.scale_to_gross({"AAA": Fraction(1)}, Fraction(-1))
    # PB5 escalation 5 (fixed): an irrational gross normalises at D113(b)'s 12 significant digits
    # instead of refusing; the exact weights (1 - sqrt(2)/2 and (sqrt(2) - 1)/2) have no finite
    # decimal, so the record is the 12-digit rounding
    surd = risk_policy.scale_to_gross(
        {"AAA": Radical.of_square(Fraction(2)), "BBB": Fraction(1)}, Fraction(1, 2)
    )
    assert surd.weights["AAA"] == Fraction(292893218813, 10**12)
    assert surd.weights["BBB"] == Fraction(207106781187, 10**12)
    assert surd.gross == Fraction(1, 2)
    with pytest.raises(InputError, match="unknown book"):
        risk_policy.RiskLimits.for_book("nope", parameters)


def test_caps_scale_an_irrational_book_exactly(parameters: Any) -> None:
    """A surd book scales and caps exactly (the b4 case's instrument cap binds)."""
    limits = risk_policy.RiskLimits.for_book("trend", parameters)
    scalar = Radical.of_square(Fraction(1, 100) / Fraction(3))
    capped = risk_policy.apply_caps(
        {"AAA": Fraction(1, 10), "BBB": Fraction(-1, 5)}, limits, vol_scalar=scalar
    )
    # 0.1 x (1/sqrt(3)) = 0.0577 < 0.10: the cap does not bind and the book keeps its shape
    assert capped.instrument_cap_binds is False
    # the scalar is sqrt((1/100)/(1/3)) = sqrt(3)/10; the book's gross is (3/10) x sqrt(3)/10
    assert capped.final.gross == Radical.scaled(square=Fraction(1, 3), factor=Fraction(3, 100))
    assert weight_compare(capped.final.gross, Fraction(0)) > 0
    assert capped.final.unallocated == weight_sum((Fraction(1), -capped.final.gross))


def test_scale_to_gross_rational_path_is_unchanged(parameters: Any) -> None:
    """The all-rational path keeps today's exact proportional values (same digests as before)."""
    book = {"AAA": Fraction(12, 100), "BBB": Fraction(-8, 100), "CCC": Fraction(3, 100)}
    scaled = risk_policy.scale_to_gross(book, Fraction(98, 100))
    assert dict(scaled.weights) == {
        "AAA": Fraction(294, 575),  # 0.12 x 0.98/0.23
        "BBB": Fraction(-196, 575),
        "CCC": Fraction(147, 1150),
    }
    assert (scaled.gross, scaled.net, scaled.unallocated) == (
        Fraction(49, 50),
        Fraction(343, 1150),
        Fraction(1, 50),
    )
    for name, value in scaled.weights.items():
        assert isinstance(value, Fraction), name


def test_scale_to_gross_irrational_gross_records_at_the_d113b_precision() -> None:
    """An irrational common-radicand gross normalises at D113(b)'s 12 recorded digits."""
    raw = {
        "AAA": Radical(Fraction(75, 7), Fraction(14)),
        "BBB": Radical(Fraction(-1), Fraction(14)),
    }
    gross = risk_policy.weight_abs_sum(raw.values())
    assert gross == Radical(Fraction(82, 7), Fraction(14))
    scaled = risk_policy.scale_to_gross(raw, Fraction(49, 50))
    for name, coefficient in (("AAA", Fraction(75, 7)), ("BBB", Fraction(-1))):
        # the exact closed form of w = c.sqrt(14) x 0.98/(C.sqrt(14)) is the rational c/C x 0.98
        exact = coefficient * Fraction(49, 50) / (Fraction(75, 7) + 1)
        with localcontext() as context:
            context.prec = 34
            decimal_value = Decimal(exact.numerator) / Decimal(exact.denominator)
            quantum = Decimal(1).scaleb(decimal_value.adjusted() - 11)
            recorded = Fraction(decimal_value.quantize(quantum, rounding=ROUND_HALF_EVEN))
        assert isinstance(scaled.weights[name], Fraction)
        assert scaled.weights[name] == recorded
    assert scaled.weights["AAA"] == Fraction(179268292683, 200000000000)
    assert scaled.weights["BBB"] == Fraction(-418292682927, 5000000000000)
    # the recorded gross sits one rounding unit from the target, never a refusal
    assert abs(scaled.gross - Fraction(49, 50)) < Fraction(1, 10**10)


def test_trend_book_normalises_the_irrational_inverse_vol_gross(parameters: Any) -> None:
    """PB5 escalation 5: (15.sqrt(14)/14).S normalises by exact cancellation, not a refusal."""
    signs = {"AAA": Fraction(1), "BBB": Fraction(-1)}
    # vol_i = a_i.sqrt(14)/15 with a = 1/10 and 3/40 (the pb5 fixture's structure, S = 70/3)
    daily_vols = {
        "AAA": Radical.of_square(Fraction(14, 150**2)),
        "BBB": Radical.of_square(Fraction(14, 200**2)),
    }
    returns = {
        "AAA": [Fraction(3, 100), Fraction(-3, 100)] * 15,
        "BBB": [Fraction(1, 100), Fraction(-1, 100)] * 15,
    }
    limits = risk_policy.RiskLimits.for_book("trend", parameters)
    book = risk_policy.trend_book(
        signs=signs,
        returns=returns,
        daily_vols=daily_vols,
        limits=limits,
        target_annualized=Fraction(1, 10),
        covariance_window=30,
    )
    # the raw gross is (15.sqrt(14)/14) x 70/3 = 25.sqrt(14)
    assert book.raw_gross == Radical(Fraction(25), Fraction(14))
    assert dict(book.normalized.weights) == {
        "AAA": Fraction(21, 50),
        "BBB": Fraction(-14, 25),
    }
    assert book.normalized.gross == Fraction(49, 50)
    # PB5's exact-division composition from the same PB4 primitives: identical to the frozen
    # precision (and in fact exactly, because sqrt(14) cancels)
    raw = risk_policy.inverse_vol_weights(signs=signs, daily_vols=daily_vols)
    raw_gross = risk_policy.weight_abs_sum(raw.values())
    composed = {
        name: weight_scale(weight_ratio(raw[name], raw_gross), limits.gross_target)
        for name in sorted(signs)
    }
    _, covariance = risk_policy.population_covariance(returns, 30)
    variance = risk_policy.portfolio_daily_variance(composed, ("AAA", "BBB"), covariance)
    scalar = risk_policy.vol_target_scalar(
        daily_variance=variance, target_annualized=Fraction(1, 10)
    )
    composed_caps = risk_policy.apply_caps(composed, limits, vol_scalar=scalar.radical)
    assert dict(book.caps.final.weights) == dict(composed_caps.final.weights)
    assert book.cap_binds is True

    def recorded(value: Fraction) -> Fraction:
        with localcontext() as context:
            context.prec = 34
            decimal_value = Decimal(value.numerator) / Decimal(value.denominator)
            quantum = Decimal(1).scaleb(
                decimal_value.adjusted() - (risk_policy.WEIGHT_RECORD_SIGNIFICANT_DIGITS - 1)
            )
            return Fraction(decimal_value.quantize(quantum, rounding=ROUND_HALF_EVEN))

    for name in sorted(signs):
        assert recorded(book.normalized.weights[name]) == recorded(composed[name])


def test_book_of_and_exposures(parameters: Any) -> None:
    """The published book fields and the realized-exposure helper."""
    book = risk_policy.book_of({"AAA": Fraction(1, 2), "BBB": Fraction(-1, 2)})
    assert (book.gross, book.net, book.unallocated) == (1, 0, 0)
    assert risk_policy.book_fields(book)["gross"] == 1
    exposure = risk_policy.realized_exposure(
        positions={"AAA": Fraction(2)}, marks={"AAA": Fraction(100)}, equity=Fraction(400)
    )
    assert exposure == {"AAA": Fraction(1, 2)}
    with pytest.raises(InputError, match="positive equity"):
        risk_policy.realized_exposure(positions={}, marks={}, equity=Fraction(0))
    with pytest.raises(InputError, match="without a mark"):
        risk_policy.realized_exposure(
            positions={"AAA": Fraction(1)}, marks={}, equity=Fraction(100)
        )


# -------------------------------------------------------------------------------- trend pipeline
def test_trend_pipeline_rejects_bad_windows(parameters: Any) -> None:
    """The trend pipeline's preconditions ([G p.16], PD22): windows, vols, signs, matrix."""
    limits = risk_policy.RiskLimits.for_book("trend", parameters)
    with pytest.raises(InputError, match="at least two instruments"):
        risk_policy.population_covariance({"AAA": [Fraction(1)] * 5}, window=5)
    with pytest.raises(InputError, match="exactly 5 returns"):
        risk_policy.population_covariance(
            {"AAA": [Fraction(1)] * 5, "BBB": [Fraction(1)] * 4}, window=5
        )
    with pytest.raises(InputError, match="not in the covariance matrix"):
        risk_policy.portfolio_daily_variance({"CCC": Fraction(1)}, ("AAA",), ((Fraction(1),),))
    with pytest.raises(InputError, match="trend sign"):
        risk_policy.inverse_vol_weights(signs={"AAA": Fraction(2)}, daily_vols={"AAA": Fraction(1)})
    with pytest.raises(InputError, match="no volatility"):
        risk_policy.inverse_vol_weights(signs={"AAA": Fraction(1)}, daily_vols={})
    with pytest.raises(InputError, match="non-positive volatility"):
        risk_policy.inverse_vol_weights(signs={"AAA": Fraction(1)}, daily_vols={"AAA": Fraction(0)})
    with pytest.raises(InputError, match="exactly 5 returns"):
        risk_policy.daily_volatility([Fraction(1)] * 4, window=5)
    with pytest.raises(InputError, match="at least one instrument"):
        risk_policy.trend_book(
            signs={},
            returns={},
            limits=limits,
            target_annualized=Fraction(1, 10),
            covariance_window=30,
        )
    with pytest.raises(InputError, match="at least two instruments"):
        risk_policy.trend_book(
            signs={"AAA": Fraction(1)},
            returns={"AAA": [Fraction(1, 100)] * 30},
            limits=limits,
            target_annualized=Fraction(1, 10),
            covariance_window=30,
        )
    with pytest.raises(InputError, match="no volatility declared"):
        risk_policy.trend_book(
            signs={"AAA": Fraction(1), "BBB": Fraction(-1)},
            returns={"AAA": [Fraction(1, 100)] * 30, "BBB": [Fraction(1, 100)] * 30},
            daily_vols={"AAA": Fraction(1, 100)},
            limits=limits,
            target_annualized=Fraction(1, 10),
            covariance_window=30,
        )


def test_vol_target_scalar_refusals(parameters: Any) -> None:
    """A zero variance has no scalar; a negative variance or annualization refuses."""
    zero = risk_policy.vol_target_scalar(
        daily_variance=Fraction(0), target_annualized=Fraction(1, 10)
    )
    with pytest.raises(InputError, match="zero portfolio variance"):
        _ = zero.exact_square
    with pytest.raises(InputError, match="must not be negative"):
        risk_policy.vol_target_scalar(
            daily_variance=Fraction(-1), target_annualized=Fraction(1, 10)
        )
    with pytest.raises(InputError, match="annualization"):
        risk_policy.vol_target_scalar(
            daily_variance=Fraction(1),
            target_annualized=Fraction(1, 10),
            annualization_years=Fraction(0),
        )
    scalar = risk_policy.vol_target_scalar(
        daily_variance=Fraction(1, 36_500), target_annualized=Fraction(1, 10)
    )
    assert scalar.as_fraction == Fraction(1)
    assert scalar.significant_digits == 25
    irrational = risk_policy.vol_target_scalar(
        daily_variance=Fraction(1, 10_000), target_annualized=Fraction(1, 10)
    )
    assert irrational.as_fraction is None
    assert irrational.decimal_sigma_daily.startswith("0.01")
    assert irrational.radical.as_mapping()["radicand"] != "1"


# --------------------------------------------------------------------------------- margin model
def test_margin_model_and_forced_close(parameters: Any) -> None:
    """D102: maintenance 1/80, liquidation at the mark, the flat-close cost charged."""
    model = risk_policy.MarginModel()
    assert model.maintenance_fraction == Fraction(1, 80)
    assert model.label == "liquidation realism limited"
    assert model.maintenance_margin(quantity=Fraction(-2), mark_price=Fraction(100)) == Fraction(
        5, 2
    )
    assert model.liquidation_required(
        equity=Fraction(2), quantity=Fraction(2), mark_price=Fraction(100)
    )
    assert not model.liquidation_required(
        equity=Fraction(3), quantity=Fraction(2), mark_price=Fraction(100)
    )
    close = risk_policy.forced_close(
        instrument_id="X",
        quantity=Fraction(10_000),
        entry_price=Fraction(5, 2),
        mark_price=Fraction(24, 10),
        wallet=Fraction(1_200),
        cost_rate=Fraction(1, 1000),
    )
    assert close.realized_pnl == Fraction(-1_000)
    assert close.cost == Fraction(24)
    assert close.wallet_after == Fraction(176)
    assert close.equity_after == Fraction(176)
    assert close.label == "liquidation realism limited"
    with pytest.raises(InputError, match="positive mark"):
        risk_policy.forced_close(
            instrument_id="X",
            quantity=Fraction(1),
            entry_price=Fraction(1),
            mark_price=Fraction(0),
            wallet=Fraction(1),
            cost_rate=Fraction(0),
        )
    with pytest.raises(InputError, match="cost rate"):
        risk_policy.forced_close(
            instrument_id="X",
            quantity=Fraction(1),
            entry_price=Fraction(1),
            mark_price=Fraction(1),
            wallet=Fraction(1),
            cost_rate=Fraction(-1),
        )
    with pytest.raises(InputError, match="maintenance fraction"):
        risk_policy.MarginModel(maintenance_fraction=Fraction(1))
    with pytest.raises(InputError, match="mark price must be positive"):
        model.maintenance_margin(quantity=Fraction(1), mark_price=Fraction(0))


# ------------------------------------------------------------------------ class-(iii) collision
def test_class_iii_collision_both_orderings(world: MarketWorld, parameters: Any) -> None:
    """The two orderings, the sensitivity and the identity with the forced-close cost."""
    collision = risk_policy.SameHourCollision(
        instrument_id="binance_usdm:EEEUSDT",
        decision_instant_utc=parse_instant("2026-08-09T03:00:00.000Z"),
        collision_instant_utc=parse_instant("2026-08-09T04:00:00.000Z"),
        opening_quantity=Fraction(10_000),
        opening_entry_price=Fraction(5, 2),
        opening_wallet=Fraction(1_200),
        target_quantity=Fraction(5_000),
    )
    orderings = risk_policy.same_hour_orderings(
        world=world, parameters=parameters, collision=collision
    )
    check_first = orderings.check_then_target
    target_first = orderings.target_then_check
    assert [event.kind for event in check_first] == [
        "mark",
        "mark_update",
        "liquidation_close",
        "target_fill",
    ]
    assert [event.kind for event in target_first] == [
        "mark",
        "target_fill",
        "mark_update_and_check",
    ]
    assert check_first[1].check == "FIRES"
    assert check_first[1].threshold == Fraction(300)
    assert check_first[2].closed_quantity == Fraction(10_000)
    assert check_first[2].realized_pnl == Fraction(-1_000)
    assert check_first[2].fee == Fraction(24)
    assert target_first[2].check == "passes"
    assert target_first[1].realized_pnl == Fraction(-500)
    assert orderings.equity_differs is True
    assert orderings.sensitivity_explained is True
    assert orderings.as_mapping()["label"] == "liquidation realism limited"
    with pytest.raises(InputError, match="collision hour"):
        risk_policy.SameHourCollision(
            instrument_id="binance_usdm:EEEUSDT",
            decision_instant_utc=parse_instant("2026-08-09T04:00:00.000Z"),
            collision_instant_utc=parse_instant("2026-08-09T03:00:00.000Z"),
            opening_quantity=Fraction(1),
            opening_entry_price=Fraction(1),
            opening_wallet=Fraction(1),
            target_quantity=Fraction(0),
        )
    with pytest.raises(InputError, match="opening position"):
        risk_policy.SameHourCollision(
            instrument_id="binance_usdm:EEEUSDT",
            decision_instant_utc=parse_instant("2026-08-09T03:00:00.000Z"),
            collision_instant_utc=parse_instant("2026-08-09T04:00:00.000Z"),
            opening_quantity=Fraction(0),
            opening_entry_price=Fraction(1),
            opening_wallet=Fraction(1),
            target_quantity=Fraction(0),
        )


def test_class_iii_no_liquidation_and_missing_price(world: MarketWorld, parameters: Any) -> None:
    """A collision that never fires, an inactive target and a missing fill price."""
    collision = risk_policy.SameHourCollision(
        instrument_id="binance_usdm:EEEUSDT",
        decision_instant_utc=parse_instant("2026-08-09T03:00:00.000Z"),
        collision_instant_utc=parse_instant("2026-08-09T04:00:00.000Z"),
        opening_quantity=Fraction(100),
        opening_entry_price=Fraction(5, 2),
        opening_wallet=Fraction(10_000),
        target_quantity=Fraction(100),
    )
    orderings = risk_policy.same_hour_orderings(
        world=world, parameters=parameters, collision=collision
    )
    assert orderings.sensitivity == 0
    assert orderings.equity_differs is False
    assert orderings.equity_check_then_target == orderings.equity_target_then_check
    kinds = [event.kind for event in orderings.check_then_target]
    assert kinds == ["mark", "mark_update", "target_fill"]
    assert orderings.check_then_target[-1].check == "target already held"
    # a collision instant with no bar (outside the world's hours) refuses rather than pricing stale
    empty = risk_policy.SameHourCollision(
        instrument_id="binance_usdm:EEEUSDT",
        decision_instant_utc=parse_instant("2026-07-31T00:00:00.000Z"),
        collision_instant_utc=parse_instant("2026-09-30T00:00:00.000Z"),
        opening_quantity=Fraction(1),
        opening_entry_price=Fraction(1),
        opening_wallet=Fraction(1),
        target_quantity=Fraction(0),
    )
    with pytest.raises((MissingObservationError, InputError)):
        risk_policy.same_hour_orderings(world=world, parameters=parameters, collision=empty)


def test_radical_remaining_branches() -> None:
    """The small branches: signed surds, int operands, hashing, ordering and the zero guard."""
    root_two = Radical.of_square(Fraction(2))
    mixed = Radical(Fraction(1, 2), Fraction(2), Fraction(1, 3))
    assert mixed.sign == 1
    assert (Radical(Fraction(-1, 2), Fraction(2), Fraction(-1, 3))).sign == -1
    assert Radical(Fraction(1, 2), Fraction(2), Fraction(-2)).sign == -1
    assert Radical(Fraction(1, 2), Fraction(2), Fraction(2)).sign == 1
    assert Radical(Fraction(1, 2), Fraction(2), Fraction(-1)).sign == -1
    assert Radical(Fraction(1, 2), Fraction(2), Fraction(1)).sign == 1
    assert mixed.decimal.startswith("1.040")
    assert Radical.from_fraction(Fraction(3, 2)).decimal == "1.5"
    assert (2 * root_two) == root_two * 2
    assert (root_two / 2) == Radical(Fraction(1, 2), Fraction(2))
    assert Radical(Fraction(1, 2), Fraction(2)) / 2 == Radical(Fraction(1, 4), Fraction(2))
    assert (root_two == True) is False  # noqa: E712 - a bool is not a weight
    assert (root_two == "x") is False
    assert (root_two != True) is True  # noqa: E712
    assert hash(Radical.from_fraction(Fraction(3))) == hash(Fraction(3))
    assert root_two < Fraction(2)
    assert root_two <= Fraction(2)
    assert Fraction(2) > root_two
    assert root_two >= root_two
    assert weight_compare(2, root_two) == 1
    assert Radical(Fraction(3), Fraction(2), Fraction(-4)) < Radical(Fraction(3), Fraction(2))
    assert Radical(Fraction(-3), Fraction(2), Fraction(4)) > Radical(Fraction(-3), Fraction(2))
    assert weight_text(Radical.from_fraction(Fraction(3, 2))) == "1.5"
    with pytest.raises(InputError, match="division by zero"):
        weight_ratio(root_two, Radical(Fraction(0)))


def test_collision_account_fill_branches(world: MarketWorld, parameters: Any) -> None:
    """The collision model's own fills: an increase, a flip, a zero fill and a vanished radius."""
    instant = parse_instant("2026-08-09T04:00:00.000Z")
    account = risk_policy._CollisionAccount(
        instrument_id="binance_usdm:EEEUSDT",
        world=world,
        cost_rate=parameters.cost_rate_per_side,
        wallet=Fraction(1_000),
        quantity=Fraction(1_000),
        entry=Fraction(2, 1),
    )
    with pytest.raises(Exception, match="zero quantity"):
        account.apply_fill(instant=instant, quantity=Fraction(0))
    increased = account.apply_fill(instant=instant, quantity=Fraction(1_000))
    assert increased["price"] == Fraction(24, 10)
    assert account.quantity == Fraction(2_000)
    assert account.entry == Fraction((1_000 * 2 + 1_000 * Fraction(24, 10)), 2_000)
    flipped = account.apply_fill(instant=instant, quantity=Fraction(-3_000))
    assert flipped["realized"] == Fraction(1_000) * (Fraction(24, 10) - Fraction(2, 1)) + Fraction(
        1_000
    ) * (Fraction(24, 10) - Fraction(24, 10))
    assert account.quantity == Fraction(-1_000)
    assert account.entry == Fraction(24, 10)
    closed = account.apply_fill(instant=instant, quantity=Fraction(1_000))
    assert account.quantity == 0
    assert account.entry == Fraction(24, 10)
    assert closed["fee"] == Fraction(1_000) * Fraction(24, 10) * parameters.cost_rate_per_side
    baseline = _collision_account(world, parameters)
    decision = parse_instant("2026-08-09T03:00:00.000Z")
    assert baseline.equity(decision) == Fraction(1_200)
    assert baseline.equity(instant) == Fraction(200)
    assert baseline.mark_price(instant) == Fraction(24, 10)
    assert baseline.maintenance(risk_policy.MarginModel(), instant) == Fraction(300)
    baseline.quantity = Fraction(0)
    assert baseline.equity(instant) == baseline.wallet
    assert baseline.maintenance(risk_policy.MarginModel(), instant) is None


def _collision_account(world: MarketWorld, parameters: Any) -> Any:
    return risk_policy._CollisionAccount(
        instrument_id="binance_usdm:EEEUSDT",
        world=world,
        cost_rate=parameters.cost_rate_per_side,
        wallet=Fraction(1_200),
        quantity=Fraction(10_000),
        entry=Fraction(5, 2),
    )


def test_inverse_vol_and_variance_branches() -> None:
    """A zero sign publishes a zero weight; a surd book's quadratic form is exact."""
    weights = risk_policy.inverse_vol_weights(
        signs={"AAA": Fraction(0), "BBB": Fraction(1)},
        daily_vols={"AAA": Fraction(1, 100), "BBB": Fraction(1, 100)},
    )
    assert weights["AAA"] == 0
    variance = risk_policy.portfolio_daily_variance(
        {"AAA": Radical.of_square(Fraction(2))},
        ("AAA",),
        ((Fraction(1, 4),),),
    )
    assert variance == Fraction(1, 2)
    assert risk_policy.weight_mul(Fraction(1, 2), Fraction(1, 2)) == Fraction(1, 4)
    assert (
        risk_policy.weight_mul(Radical.of_square(Fraction(2)), Radical.of_square(Fraction(2))) == 2
    )
    exposure = risk_policy.carry_open(
        starting_equity=Fraction(100_000),
        spot_reference_price=Fraction(100),
        perp_reference_price=Fraction(100),
        spot_lot_step=Fraction(1, 1000),
        perp_lot_step=Fraction(1, 1000),
        cost_rate=Fraction(1, 1000),
    )
    assert exposure.capital.return_on_committed_capital_denominator == Fraction(115_000)
    book = risk_policy.trend_book(
        signs={"AAA": Fraction(1), "BBB": Fraction(-1)},
        returns={
            "AAA": [Fraction(2, 100), Fraction(1, 100)] * 15,
            "BBB": [Fraction(-2, 100), Fraction(-1, 100)] * 15,
        },
        limits=risk_policy.RiskLimits.for_book("trend", load_ledger_parameters(SPEC_PATH)),
        target_annualized=Fraction(1, 10),
        covariance_window=30,
    )
    mapping = book.as_mapping()
    assert set(mapping["final_weights"]) == {"AAA", "BBB"}
    assert mapping["caps_order"] == ["instrument", "leg", "gross"]
    assert mapping["label"].startswith("a volatility target is a convention")
    with pytest.raises(InputError, match="lot step"):
        risk_policy.carry_open(
            starting_equity=Fraction(100),
            spot_reference_price=Fraction(1),
            perp_reference_price=Fraction(1),
            spot_lot_step=Fraction(-1),
            perp_lot_step=Fraction(1),
            cost_rate=Fraction(0),
        )


def test_pipeline_small_branches() -> None:
    """A book inside every cap, both legs over the leg cap, a zero position and the mappings."""
    parameters = load_ledger_parameters(SPEC_PATH)
    limits = risk_policy.RiskLimits.for_book("xsmom", parameters)
    inside = risk_policy.apply_caps({"AAA": Fraction(1, 100), "BBB": Fraction(-1, 100)}, limits)
    assert inside.instrument_cap_binds is False
    assert inside.leg_cap_binds is False
    assert inside.final.gross == Fraction(2, 100)
    assert inside.as_mapping()["final_gross"] == "0.02"
    assert inside.stages["after_gross_cap"].gross == Fraction(2, 100)
    # both legs above their cap at once: each side scales, the smaller factor is published
    wide_book = {f"L{index}": Fraction(1, 10) for index in range(6)}
    wide_book.update({f"S{index}": Fraction(-1, 10) for index in range(6)})
    wide = risk_policy.apply_caps(wide_book, risk_policy.RiskLimits.for_book("xsmom", parameters))
    assert wide.instrument_cap_binds is False
    assert wide.leg_cap_binds is True
    assert wide.after_leg_cap.gross == 1
    assert wide.scale_factors["leg"] == Fraction(5, 6)
    assert wide.leg_excess == Fraction(1, 5)
    # the xsmom book's gross target is the [G p.35] hard cap 1.0; the PD21 0.98 buffer is the
    # TREND book's target (RiskLimits.for_book), so no gross scale is needed here
    assert wide.final.gross == 1
    assert wide.gross_excess == 0
    trend_limits = risk_policy.RiskLimits.for_book("trend", parameters)
    assert trend_limits.gross_target == parameters.target_gross_exposure_max
    assert risk_policy.RiskLimits.for_book("xsmom", parameters).gross_target == 1
    exposure = risk_policy.realized_exposure(
        positions={"AAA": Fraction(0), "BBB": Fraction(1)},
        marks={"AAA": Fraction(100), "BBB": Fraction(100)},
        equity=Fraction(100),
    )
    assert exposure == {"BBB": Fraction(1)}
    # a rational radical is a rational weight for the pipeline (the canonical fold)
    folding = risk_policy.apply_caps(
        {"AAA": Radical(Fraction(2, 100))}, risk_policy.RiskLimits.for_book("xsmom", parameters)
    )
    assert folding.final.gross == Fraction(2, 100)
    outcome = risk_policy.mark_trade_dislocation(
        position=Fraction(1, 5),
        entry_price=Fraction(30_000),
        trade_price=Fraction(29_000),
        mark_price=Fraction(32_000),
        wallet=Fraction(99_994),
    )
    assert outcome.as_mapping()["marking_sensitivity"] == "600"


def test_stress_scenario_shift_and_parameters() -> None:
    """The declared-input helpers of the generic scenario path (PB3's entry point)."""
    base = risk_policy.StressScenarioInput(
        scenario=risk_policy.StressScenario.OVERNIGHT_MOVE_30_PCT,
        parameters={"move_fraction": Fraction(3, 10)},
    )
    shifted = risk_policy.shift_scenario(
        base=base, parameter="move_fraction", value=Fraction(-1, 10)
    )
    assert shifted.parameters["move_fraction"] == Fraction(-1, 10)
    assert "sensitivity" in shifted.label
    with pytest.raises(InputError, match="not a declared parameter"):
        risk_policy.shift_scenario(base=base, parameter="nope", value=Fraction(0))


def test_production_square_root_reading_and_declared_precision_fallback() -> None:
    """D129: above the fixture scale the square root takes the declared-precision path.

    A real archive's 30-day variance is a hundreds-of-digits fraction that cannot be factorised;
    at or below ``_EXACT_FACTORISATION_MAX_BITS`` the exact decomposition is untouched (every
    fixture value stays bit-identical), above it the root is ``Decimal.sqrt`` at the published
    working precision converted with D53's ``Fraction(Decimal(...))`` and kept in rational
    canonical form, and the selection is stated for the run's records.
    """
    from decimal import Decimal, localcontext

    from aiquant.crypto.baselines.panels import TargetPrecision
    from aiquant.crypto.ledger.radical import (
        _DECIMAL_ROOT_PRECISION,
        _EXACT_FACTORISATION_MAX_BITS,
        Radical,
        square_root_reading,
    )

    # a fixture-scale operand keeps the exact decomposition (the fixture contract)
    exact = Radical.of_square(Fraction(9, 16))
    assert exact.rational == Fraction(3, 4)
    assert exact.radicand == 1
    surd = Radical.of_square(Fraction(2))
    assert surd.radicand == 2  # sqrt(2) stays the exact surd of the fixtures
    assert _EXACT_FACTORISATION_MAX_BITS >= 2  # the guard is above every fixture operand
    # above it: the declared-precision rational root, no radicand, no refusal
    operand = Fraction(10**40) / 3  # ~132 bits
    assert (operand.numerator * operand.denominator).bit_length() > _EXACT_FACTORISATION_MAX_BITS
    with localcontext() as ctx:
        ctx.prec = _DECIMAL_ROOT_PRECISION
        expected = Fraction((Decimal(operand.numerator) / Decimal(operand.denominator)).sqrt())
    fallback = Radical.of_square(operand)
    assert fallback.radicand == 1
    assert fallback.rational == expected
    assert fallback.rational**2 == expected * expected  # deterministic, no clock, no cache
    assert Radical.of_square(operand) == fallback
    # the selection is published with the production precision, not with the fixture one
    assert "exact factorisation" in square_root_reading()
    assert square_root_reading() in TargetPrecision.production().text
    assert square_root_reading() not in TargetPrecision.exact().text
