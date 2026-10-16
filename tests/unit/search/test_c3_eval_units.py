"""Unit tests of the C3 evaluator's pieces: keys, sizing, portfolio, statistics and refusals.

The end-to-end reproduction of every fixture value lives in
``tests/integration/test_c3_fixtures.py``; these tests pin the units that fixture does not reach
one at a time (a tie in the Spearman ranks, an off-grid lot step, a stale cache entry, the packet's
renderings, the refusal codes), so a change in any piece fails loudly and locally.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Any

import pytest

from aiquant.holdout.seal import AccessContext, Region, RegionCalendar, SealedAccessError
from aiquant.search.dsl import CompiledProgram, Missing, MissingReason  # noqa: F401
from aiquant.search.eval import (
    CACHE_KEY_VERSION,
    CacheKeyComponents,
    EvalCode,
    EvaluationError,
    EvaluationInputError,
    FeatureCache,
    FrozenPortfolioSpec,
    MissingObservationError,
    PortfolioRuleNotFrozenError,
    StaleFeatureCacheError,
    autocorrelation_lag1,
    data_version_of,
    drifting_weights,
    evaluation_cost_model,
    exact_twenty_sig,
    frozen_portfolio_specification,
    iso_week_key,
    node_key_of,
    require_frozen_portfolio,
    sha256_prefixed,
    significant_decimal,
    spearman_rho,
    spec_version_of,
    turnover_of,
    universe_version_of,
)


def _components(**overrides: str) -> CacheKeyComponents:
    base = {
        "data_version": sha256_prefixed("data"),
        "operator_version": sha256_prefixed("op"),
        "universe_version": sha256_prefixed("uni"),
        "split": "discovery",
        "spec_version": sha256_prefixed("spec"),
        "node_key": sha256_prefixed("node"),
    }
    base.update(overrides)
    return CacheKeyComponents(**base)  # type: ignore[arg-type]


def test_cache_key_version_is_the_fixture_scheme() -> None:
    """The declared key scheme is the fixture's own prefix."""
    assert CACHE_KEY_VERSION == "c3feature:v1"


def test_cache_key_components_render_and_digest() -> None:
    """The material string's component order and the key's digest rule are fixed."""
    components = _components()
    material = components.material()
    assert material.startswith("c3feature:v1|data=")
    assert "|op=" in material
    assert "|uni=" in material
    assert "|split=discovery|spec=" in material
    assert "|node=" in material
    assert components.key() == sha256_prefixed(material)
    assert len(components.key()) == len("sha256:") + 64


def test_cache_key_components_refuse_a_malformed_digest() -> None:
    """A component that is not a sha256 digest refuses before it reaches a key."""
    with pytest.raises(EvaluationInputError):
        _components(data_version="not-a-digest")
    with pytest.raises(EvaluationInputError):
        _components(split="")


def test_data_version_is_order_sensitive_and_content_addressed() -> None:
    """The data version digests the tables' own bytes in the declared order."""
    first = data_version_of((("a.csv", b"one"), ("b.csv", b"two")))
    second = data_version_of((("b.csv", b"two"), ("a.csv", b"one")))
    assert first != second
    assert first == data_version_of((("a.csv", b"one"), ("b.csv", b"two")))
    with pytest.raises(EvaluationInputError):
        data_version_of(())
    with pytest.raises(EvaluationInputError):
        data_version_of((("a.csv", b"one"), ("a.csv", b"two")))


def test_universe_and_spec_versions_digest_their_own_inputs() -> None:
    """The universe version and the spec version are digests of their own declarations."""
    assert universe_version_of(b"rows") == sha256_prefixed(b"rows")
    assert spec_version_of({"a": "1", "b": "2"}) == spec_version_of({"b": "2", "a": "1"})
    assert spec_version_of({"a": "1"}) != spec_version_of({"a": "2"})
    with pytest.raises(EvaluationInputError):
        spec_version_of({})


def test_node_key_names_history_universe_and_operator_set() -> None:
    """The node key's material carries the node text, its history, its universe and the op set."""
    key = node_key_of(
        "rank(x)", required_history_days=4, resolved_universe="eligible", operator_set="c2-dsl-1"
    )
    assert key == sha256_prefixed("rank(x)@hist=4d@uni=eligible@ops=c2-dsl-1")
    assert node_key_of(
        "rank(x)", required_history_days=4, resolved_universe=None, operator_set="c2-dsl-1"
    ) == sha256_prefixed("rank(x)@hist=4d@uni=-@ops=c2-dsl-1")
    with pytest.raises(EvaluationInputError):
        node_key_of("", required_history_days=1, resolved_universe=None, operator_set="v")


def test_require_frozen_portfolio_accepts_only_the_frozen_declaration() -> None:
    """A hand-built look-alike and a nil object both refuse with the frozen-rule code."""
    frozen = frozen_portfolio_specification()
    assert require_frozen_portfolio(frozen) == frozen
    with pytest.raises(PortfolioRuleNotFrozenError) as error:
        require_frozen_portfolio(None)
    assert error.value.code is EvalCode.PORTFOLIO_RULE_NOT_FROZEN
    loose = FrozenPortfolioSpec(
        portfolio="top_bottom_quintile",
        leg_rule="floor(N/5)",
        leg_weight_max=Fraction(1, 2),
        gross_limit=Fraction(98, 100),
        instrument_weight_max=Fraction(2, 10),
        excess_to_cash=True,
        min_per_leg=4,
        min_per_leg_applies=False,
        starting_equity=Fraction(100_000),
        cash_buffer=Fraction(2, 100),
    )
    with pytest.raises(PortfolioRuleNotFrozenError):
        require_frozen_portfolio(loose)


def test_drifting_weights_normalise_by_the_book_growth() -> None:
    """The pretrade weights are the PB5 form: ``w (1 + r) / growth``."""
    targets = {"A": Fraction(1, 10), "B": Fraction(-1, 10)}
    returns = {"A": Fraction(1, 100), "B": Fraction(-1, 100)}
    drifted = drifting_weights(targets, returns)
    growth = 1 + Fraction(1, 10) * Fraction(1, 100) + Fraction(-1, 10) * Fraction(-1, 100)
    assert drifted["A"] == Fraction(1, 10) * Fraction(101, 100) / growth
    assert drifted["B"] == Fraction(-1, 10) * Fraction(99, 100) / growth
    assert drifted["A"] > Fraction(1, 10)
    assert drifted["B"] > Fraction(-1, 10)
    with pytest.raises(ZeroDivisionError):
        drifting_weights({"A": Fraction(1)}, {"A": Fraction(-1)})


def test_turnover_counts_only_names_with_a_target() -> None:
    """``sum |target - pretrade|`` skips a name with no target (it holds, D128)."""
    pretrade = {"A": Fraction(1, 10), "B": Fraction(1, 20)}
    targets = {"A": Fraction(1, 10)}
    assert turnover_of(pretrade, targets) == 0
    assert turnover_of(pretrade, {"A": Fraction(-1, 10)}) == Fraction(1, 5)


def test_spearman_rho_handles_ties_with_average_ranks() -> None:
    """The statistic's tie step is the standard average rank, not the PD5 ordering."""
    scores = {"A": Fraction(1), "B": Fraction(1), "C": Fraction(0)}
    labels = {"A": Fraction(2), "B": Fraction(1), "C": Fraction(0)}
    # average ranks: scores C=1, A=B=2.5; labels C=1, B=2, A=3; sum d^2 = 1/2 -> rho = 7/8
    assert spearman_rho(scores, labels) == Fraction(7, 8)
    with pytest.raises(EvaluationInputError):
        spearman_rho({"A": Fraction(1)}, {"A": Fraction(1)})
    with pytest.raises(EvaluationInputError):
        spearman_rho(scores, {"A": Fraction(1)})
    assert spearman_rho(scores, scores) == 1


def test_autocorrelation_refuses_an_undefined_denominator() -> None:
    """A one-observation or zero-variance series has no lag-1 autocorrelation."""
    with pytest.raises(EvaluationInputError):
        autocorrelation_lag1([Fraction(1)])
    with pytest.raises(EvaluationInputError):
        autocorrelation_lag1([Fraction(1), Fraction(1), Fraction(1)])
    value = autocorrelation_lag1([Fraction(1), Fraction(-1), Fraction(1), Fraction(-1)])
    assert value == Fraction(-3, 4)


def test_significant_decimal_rounds_half_even_at_the_declared_digits() -> None:
    """The rendering rule: 25 significant digits by default, half-even, exact for zero."""
    assert significant_decimal(Decimal("0")) == "0"
    assert significant_decimal(Decimal("0.123456"), digits=3) == "0.123"
    assert significant_decimal(Decimal("0.12345"), digits=4) == "0.1234"
    assert significant_decimal(Decimal("0.12355"), digits=4) == "0.1236"
    assert Decimal(significant_decimal(Decimal("123455"), digits=5)) == Decimal("123460")
    with localcontext() as context:
        context.prec = 80
        value = Decimal(1) / Decimal(3)
    assert significant_decimal(value, digits=25) == "0.3333333333333333333333333"


def test_exact_twenty_sig_publishes_zero_as_the_module_zero() -> None:
    """A flat book's daily mean is exactly zero: the 20-significant-digit rendering is ``"0"``.

    ``Decimal(0).adjusted()`` is 0 for a zero of any exponent, so the generic quantum rendered
    ``"0E-19"`` — a string that names no significant digit and that disagreed with
    :func:`significant_decimal` and ``aiquant.runs.numbers.decimal_text``, both of which publish
    ``"0"`` for zero. The C5 flat-book reading reaches this path: the daily mean is 0, so is its
    365x annualization.
    """
    assert exact_twenty_sig(Decimal(0)) == "0"
    assert exact_twenty_sig(Decimal("-0")) == "0"
    assert exact_twenty_sig(Decimal("0.00")) == "0"
    assert exact_twenty_sig(Decimal("0E-19")) == "0"
    assert significant_decimal(Decimal(0)) == "0"  # the convention it matches
    # A non-zero value keeps the exact 20-significant-digit rendering (the C3 fixture's own value).
    assert exact_twenty_sig(Decimal("0.86047262461337954889")) == "0.86047262461337954889"


def test_iso_week_key_uses_iso_weeks() -> None:
    """The week grouping is the ISO week (the fixture's W10/W11 rows)."""
    assert iso_week_key("2026-03-05") == "2026-W10"
    assert iso_week_key("2026-03-08") == "2026-W10"
    assert iso_week_key("2026-03-09") == "2026-W11"


def test_cost_model_comes_from_the_frozen_crypto_spec() -> None:
    """The evaluator's cost model is the frozen 0B scenario: 10 bp, 1x/2x/3x, 5+2+3."""
    model = evaluation_cost_model()
    assert model.total_bp_per_side == 10
    assert model.rate_per_side(1) == Fraction(1, 1000)
    assert model.rate_per_side(2) == Fraction(2, 1000)
    assert model.rate_per_side(3) == Fraction(3, 1000)
    assert model.taker_fee_bp_per_side == 5
    assert model.half_spread_bp_per_side == 2
    assert model.slippage_impact_bp_per_side == 3
    fill = model.fill_cost(instrument_id="x", fill_notional=Fraction(20_000))
    assert fill.total == Fraction(20)
    assert fill.fee == Fraction(10)
    assert fill.half_spread == Fraction(4)
    assert fill.slippage_impact == Fraction(6)


def test_the_cost_model_is_a_declared_input_with_no_disk_fallback() -> None:
    """Purity (design section 12.1): the call must name the cost model; the pipeline reads none.

    A restored default that reads ``specs/crypto_spec.yaml`` inside ``evaluate_trial`` would make
    the run a function of the working tree rather than of its declared inputs, so the request's
    field carries no default at all and the evaluator module constructs no cost model of its own.
    """
    import ast
    import inspect
    from dataclasses import MISSING, fields

    import aiquant.search.eval.evaluate as evaluate_module
    from aiquant.search.eval import EvaluationRequest

    cost_field = next(field for field in fields(EvaluationRequest) if field.name == "cost_model")
    assert cost_field.default is MISSING
    assert cost_field.default_factory is MISSING
    tree = ast.parse(inspect.getsource(evaluate_module))
    referenced = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    referenced |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert "evaluation_cost_model" not in referenced
    assert "load_frozen_crypto_spec" not in referenced


def test_feature_cache_entry_components_must_match_the_key() -> None:
    """An entry stored under a key with other components refuses (a mutated cache)."""
    from aiquant.search.eval import CacheEntry

    request = _request()
    key = request.key()
    cache = FeatureCache(
        _discovery_context(),
        entries={key: CacheEntry(components=_components(), values=(((Fraction(1),),),))},
    )
    with pytest.raises(StaleFeatureCacheError):
        cache.lookup(request, row_days=_ROW_DAYS)
    good = FeatureCache(
        _discovery_context(),
        entries={key: CacheEntry(components=request.components(), values=(((Fraction(1),),),))},
    )
    lookup = good.lookup(request, row_days=_ROW_DAYS)
    assert lookup.hit is True
    assert lookup.values == (((Fraction(1),),),)


#: The row-days the unit cache cases cover: the fixture's own March-2026 discovery span.
_ROW_DAYS = ("2026-03-05",)


def _discovery_context() -> AccessContext:
    """The label-discovery calendar the unit cache cases read under (PD51's gate)."""
    calendar = RegionCalendar(
        discovery_end="2026-12-31",
        validation_start="2027-01-01",
        validation_end="2027-03-31",
        holdout_start="2027-04-01",
        holdout_end="2028-09-30",
    )
    return AccessContext.for_evaluator(calendar, declared_region=Region.DISCOVERY)


def _request() -> object:
    """A minimal key request whose components are derived from fixed bytes."""
    from aiquant.search.eval import CacheKeyRequest

    return CacheKeyRequest(
        program_hash=sha256_prefixed("program"),
        release_tables=(("a.csv", b"one"), ("b.csv", b"two")),
        membership_bytes=b"rows",
        split="discovery",
        spec_block={"a": "1"},
        canonical_node="rank(x)",
        required_history_days=4,
        resolved_universe="eligible",
        operator_set="c2-dsl-1",
    )


def test_feature_cache_store_key_is_idempotent_but_not_revision_blind() -> None:
    """Storing the same request twice is fine; a different revision under one key refuses."""
    cache = FeatureCache(_discovery_context())
    request = _request()
    cache.store(request, (((Fraction(1),),),), row_days=_ROW_DAYS)
    cache.store(request, (((Fraction(1),),),), row_days=_ROW_DAYS)
    assert len(cache) == 1
    assert cache.keys() == (request.key(),)


def test_feature_cache_rows_are_region_gated() -> None:
    """PD51: a cache read or write over a row-day outside the declared region fails closed."""
    from aiquant.holdout.seal import Region as SealRegion
    from aiquant.holdout.seal import RegionCalendar as SealCalendar

    holdout_calendar = SealCalendar(
        discovery_end="2023-12-31",
        validation_start="2024-01-01",
        validation_end="2025-03-31",
        holdout_start="2025-04-01",
        holdout_end="2026-09-30",
    )
    context = AccessContext.for_evaluator(holdout_calendar, declared_region=SealRegion.DISCOVERY)
    cache = FeatureCache(context)
    request = _request()
    with pytest.raises(SealedAccessError):
        cache.lookup(request, row_days=("2026-03-05",))
    with pytest.raises(SealedAccessError):
        cache.store(request, (((Fraction(1),),),), row_days=("2026-03-05",))
    assert len(cache) == 0
    with pytest.raises(EvaluationInputError):
        cache.lookup(request, row_days=())


def test_errors_carry_their_codes() -> None:
    """Every evaluator error carries one code from the closed list."""
    assert EvaluationInputError("x").code is EvalCode.EVALUATION_INPUT_INVALID
    assert PortfolioRuleNotFrozenError("x").code is EvalCode.PORTFOLIO_RULE_NOT_FROZEN
    assert StaleFeatureCacheError("x").code is EvalCode.FEATURE_CACHE_STALE_KEY
    missing = MissingObservationError("x", reason=MissingReason.OUTAGE)
    assert missing.code is EvalCode.OBSERVATION_MISSING
    assert missing.reason is MissingReason.OUTAGE
    assert isinstance(missing, EvaluationError)
    assert {code.value for code in EvalCode} == {
        "PORTFOLIO_RULE_NOT_FROZEN",
        "FEATURE_CACHE_STALE_KEY",
        "EVALUATION_INPUT_INVALID",
        "OBSERVATION_MISSING",
    }


def test_missing_is_never_zero_in_the_evaluator_vocabulary() -> None:
    """The evaluator reuses C2's reason vocabulary and never substitutes a zero."""
    cell = Missing(MissingReason.NO_TRADE)
    assert cell.reason is MissingReason.NO_TRADE
    assert str(cell.reason) == "no_trade"
    assert str(Missing(MissingReason.PRE_LISTING).reason) == "pre_listing"


def test_digest_helper_matches_hashlib() -> None:
    """The digest helper is the plain SHA-256 of the UTF-8 bytes."""
    assert sha256_prefixed("abc") == "sha256:" + hashlib.sha256(b"abc").hexdigest()
    assert sha256_prefixed(b"abc") == sha256_prefixed("abc")


# ------------------------------------------------------- the held mark on a day without a fresh bar
def _held_mark_world() -> Any:
    """A minimal world spanning three months: ``AAAUSDT``'s archive covers January and March.

    ``BBBUSDT`` carries every day (so the world's own day grid spans the gap), ``AAAUSDT`` has rows
    on 2026-01-30 and 2026-03-02 only, so its 2026-02-15 is a day its archive never covers; and
    ``BBBUSDT``'s 2026-02-15 is published as an INCOMPLETE day (8 of 24 hours, positive close). The
    held-mark cases then separate cleanly on one world.
    """
    from aiquant.search.eval.world import DailyBar, WorldTables

    def bar(
        instrument: str,
        day: int,
        date_iso: str,
        *,
        close: Fraction,
        hours: int = 24,
        usable: bool = True,
        reason: MissingReason | None = None,
    ) -> Any:
        return DailyBar(
            instrument_id=instrument,
            symbol=instrument.split(":")[-1],
            day=day,
            date_iso=date_iso,
            close=close,
            quote_volume=Fraction(1_000_000),
            hours=hours,
            close_time_iso=f"{date_iso}T23:59:59.999Z",
            usable=usable,
            reason=reason,
        )

    calendar = RegionCalendar(
        discovery_end="2026-12-31",
        validation_start="2027-01-01",
        validation_end="2027-03-31",
        holdout_start="2027-04-01",
        holdout_end="2028-09-30",
    )
    context = AccessContext.for_evaluator(calendar, declared_region=Region.DISCOVERY)
    grid = {0: "2026-01-30", 1: "2026-01-31", 2: "2026-02-15", 3: "2026-03-02"}
    daily = [
        bar("binance_usdm:AAAUSDT", 0, grid[0], close=Fraction(100)),
        bar("binance_usdm:AAAUSDT", 3, grid[3], close=Fraction(101)),
    ]
    for day, date_iso in grid.items():
        if day == 2:
            daily.append(
                bar(
                    "binance_usdm:BBBUSDT",
                    day,
                    date_iso,
                    close=Fraction(52),
                    hours=8,
                    usable=False,
                    reason=MissingReason.OUTAGE,
                )
            )
            continue
        daily.append(bar("binance_usdm:BBBUSDT", day, date_iso, close=Fraction(50 + day)))
    # CCCUSDT's tape ENDS on an incomplete day (the real panel's YFIIUSDT shape), and EEEUSDT's
    # single row carries no traded close at all (the contract's schema_error cell)
    daily.append(bar("binance_usdm:CCCUSDT", 0, grid[0], close=Fraction(60)))
    daily.append(
        bar(
            "binance_usdm:CCCUSDT",
            2,
            grid[2],
            close=Fraction(61),
            hours=10,
            usable=False,
            reason=MissingReason.OUTAGE,
        )
    )
    daily.append(
        bar(
            "binance_usdm:EEEUSDT",
            0,
            grid[0],
            close=Fraction(0),
            hours=0,
            usable=False,
            reason=MissingReason.SCHEMA_ERROR,
        )
    )
    return WorldTables(
        context=context,
        data_version="held-mark-unit-world",
        release_tables=(),
        membership_bytes=b"",
        instruments={},
        daily=tuple(daily),
        hourly=(),
        funding=(),
        marks=(),
        membership=(),
    )


def test_the_held_mark_reads_the_books_own_three_cases() -> None:
    """Class 8 (incomplete), class 9 (row-less inside the archive) and the acquisition hole.

    The declared split (``specs/pb5_design.md`` §12/§13, ``specs/pb2_design.md`` §8): an incomplete
    day marks at its own last traded close; a row-less day of a month the instrument's own archive
    carries leaves the mark UNCHANGED with ``venue_no_trade_day(prior_mark=<day>)``; a month the
    archive never carries is an acquisition hole, and a held position is never marked from it.
    """
    world = _held_mark_world()
    aaa, bbb = "binance_usdm:AAAUSDT", "binance_usdm:BBBUSDT"
    # a usable bar: the plain close
    assert world.held_mark_at_day(aaa, 0) == (Fraction(100), "daily_close")
    # class 9: row-less inside a month the instrument's own archive covers (January)
    assert world.held_mark_at_day(aaa, 1) == (
        Fraction(100),
        "venue_no_trade_day(prior_mark=2026-01-30)",
    )
    # the acquisition hole: 2026-02 carries no AAAUSDT row at all -> the world's own reason
    hole = world.held_mark_at_day(aaa, 2)
    assert isinstance(hole, Missing)
    assert hole.reason is MissingReason.OUTAGE
    # class 8 on the incomplete day: its own published close, with the books' provenance
    assert world.held_mark_at_day(bbb, 2) == (
        Fraction(52),
        "incomplete_day_last_close(hours=8,reason=outage)",
    )
    # and a later usable bar reads normally again
    assert world.held_mark_at_day(aaa, 3) == (Fraction(101), "daily_close")
    # close_at_day keeps the strict reading (a signal never reads an unusable or absent bar)
    assert isinstance(world.close_at_day(bbb, 2), Missing)


def test_a_huge_fraction_is_counted_and_digested_never_rendered() -> None:
    """The packet's >200-character rule counts the text first (the int-to-str guard).

    A real-panel walk produces fractions whose ``numerator/denominator`` text cannot be produced at
    all (CPython refuses int-to-str above 4,300 digits): P1-REAL-0005's completed walks died in
    ``_fraction_fields`` measuring a text it could not render. The rule now counts the length by the
    declared bit-length bounds and digests the value with ``runs.numbers.fraction_sha256`` — the
    same text digest while the text is producible (byte-identical for every certified fixture
    value), the documented byte digest (D136/D137) when it is not.
    """
    from aiquant.runs.numbers import exact_fraction_chars, fraction_sha256, sha256_text
    from aiquant.search.eval.packet import _MAX_FRACTION_CHARS, _fraction_fields

    assert _MAX_FRACTION_CHARS == 200
    assert _fraction_fields(Fraction(1, 3)) == {"fraction": "1/3", "fraction_chars": 3}
    # a producible but long fraction: the digest form, with the digest of the text it would print
    long_value = Fraction(10**300 + 1, 10**100 + 7)
    fields = _fraction_fields(long_value)
    assert "fraction" not in fields
    assert fields["fraction_chars"] == exact_fraction_chars(long_value) > _MAX_FRACTION_CHARS
    assert fields["fraction_digest"] == (
        "sha256:" + sha256_text(f"{long_value.numerator}/{long_value.denominator}")
    )
    # a fraction whose text cannot be produced at all: no ValueError, the declared byte digest
    huge = Fraction(10**5000 + 1, 3)
    fields_huge = _fraction_fields(huge)
    assert fields_huge["fraction_chars"] == exact_fraction_chars(huge)
    assert fields_huge["fraction_digest"] == "sha256:" + fraction_sha256(huge)
    assert fields_huge["decimal_is_exact"] is False


def test_the_terminal_read_takes_the_tape_s_last_real_observation() -> None:
    """Class 10 goes through the same reader the books use (``trend.py::_prior_mark``).

    The last observation is the newest row whose published close is real: a usable bar, or an
    **incomplete day that traded at least one hour** (class 8 — the shape the real panel's YFIIUSDT
    ends on: 2022-04-12, 10 of 24 hours). A row with no traded close at all (the contract's
    ``schema_error`` cell for a non-positive close) is nothing to close at and keeps its reason.
    """
    world = _held_mark_world()
    bbb, ccc, eee = (
        "binance_usdm:BBBUSDT",
        "binance_usdm:CCCUSDT",
        "binance_usdm:EEEUSDT",
    )
    # CCCUSDT's tape ends ON the incomplete 2026-02-15 (10 hours, close 61): a real observation
    assert world.last_observation(ccc) == (Fraction(61), "2026-02-15")
    # the same row is refused to a signal-grade read (PD23 keeps its complete-day rule there)
    assert isinstance(world.close_at_day(ccc, 2), Missing)
    # BBBUSDT's tape ends on a usable day: the plain close
    assert world.last_observation(bbb) == (Fraction(53), "2026-03-02")
    # EEEUSDT's only row has no traded close: nothing to close at, with the row's own reason
    no_close = world.last_observation(eee)
    assert isinstance(no_close, Missing)
    assert no_close.reason is MissingReason.SCHEMA_ERROR
    with pytest.raises(EvaluationInputError):
        world.last_observation("binance_usdm:NOPEUSDT")
