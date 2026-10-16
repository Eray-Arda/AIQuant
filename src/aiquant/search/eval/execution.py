"""The execution, cost and funding stages: PD20/D83 fills, PD9 rounding, PD10 costs, D98 funding.

Design: ``specs/c3_design.md`` section 3 (stages 6-8) and section 11.

**Execution (PD20/D83).** The fill price is the ``open`` of the hourly bar that **opens one hour
after** the decision instant. [G p.17]: "The next hourly open is a coarse research execution proxy,
not a guaranteed attainable fill for a zero-latency computation" - so the signal price is never
used for a fill, and a world without that bar refuses rather than falling back.

**Sizing (PD9/[G p.17]).** ``q_desired = w * E_pretrade / P_fill`` rounded **toward zero** to the
lot step (never over-trade), with the two-step minimum-notional rule the fixture's oracle pins: a
rounded *target position* below the minimum is not created, and an *order* whose traded notional is
below the minimum is dropped with the position unchanged (a computed zero target still exits,
D128). Fees are charged on the **filled notional** of the order (R5/[G p.17] literal; C3-A8
resolved in the fixture's own direction).

**Costs (PD10/[G p.18]).** The frozen cost implementation is reused -
:class:`aiquant.crypto.ledger.costs.CostModel`, built from the frozen crypto spec's
``taker_fee_bp_per_side`` + ``half_spread_bp_per_side`` + ``slippage_impact_bp_per_side`` - and its
5 + 2 + 3 bp decomposition is published per day and in total. No second cost model is written here.

**Funding ([G p.17], D98).** ``-q * M * f`` on the position actually held at each settlement
instant (positive ``f`` means longs pay): a settlement **at or before the fill instant** settles on
the book held before the fill (the previous day's book, charged to this day's record — the same
settle-before-fill order at equal instants the slow ledger's timeline uses, §11), a later settlement
on the day's new book. ``M`` is the row's published D98 settlement mark, cross-checked against the
venue's mark series where a mark bar opens at the same instant.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from aiquant.crypto.ledger.costs import CostModel, lot_round_toward_zero
from aiquant.crypto.ledger.inputs import LedgerParameters
from aiquant.crypto.ledger.risk import RiskLimits
from aiquant.crypto.spec import load_frozen_crypto_spec
from aiquant.search.eval.errors import EvaluationInputError
from aiquant.search.eval.portfolio import FrozenPortfolioSpec, TargetOrder
from aiquant.search.eval.world import InstrumentTerms, WorldTables, fill_instant_text

__all__ = [
    "CostBreakdown",
    "FundingCharge",
    "SizedOrder",
    "cost_breakdown",
    "day_funding_charges",
    "evaluation_cost_model",
    "evaluation_risk_limits",
    "size_orders",
]


@dataclass(frozen=True, slots=True)
class CostBreakdown:
    """One day's cost, by the `[G p.18]` components (each ``bp x filled notional``)."""

    total: Fraction
    taker_5bp: Fraction
    half_spread_2bp: Fraction
    impact_3bp: Fraction


@dataclass(frozen=True, slots=True)
class SizedOrder:
    """One order's sizing record: every intermediate published (PD9/R5)."""

    instrument_id: str
    target_weight: Fraction
    equity_pretrade: Fraction
    fill_price: Fraction
    desired_qty: Fraction
    lot_rounded_qty: Fraction
    target_notional: Fraction
    held_qty: Fraction
    traded_qty: Fraction
    traded_notional: Fraction
    dropped_because: str | None

    @property
    def placed(self) -> bool:
        """Whether an order was created (a dropped residual is never promoted to a trade)."""
        return self.dropped_because is None and self.traded_qty != 0


@dataclass(frozen=True, slots=True)
class FundingCharge:
    """One settlement's charge on one instrument (positive = paid away, `[G p.17]`)."""

    instrument_id: str
    instant_iso: str
    quantity: Fraction
    mark: Fraction
    rate: Fraction
    charged: Fraction
    book: str

    @property
    def reason(self) -> str | None:
        """``None`` for a charged instant, ``no_position_at_that_instant`` for an unheld one.

        The distinction matters for the packet ([G p.7] "missing is never zero"): a genuine zero on
        a held position is a zero, an unheld instant is not a measurement.
        """
        if self.quantity == 0:
            return "no_position_at_that_instant"
        return None


def evaluation_cost_model(spec_path: Path | str | None = None) -> CostModel:
    """The frozen cost model the evaluator reuses (PD10).

    Read from ``specs/crypto_spec.yaml`` through :func:`aiquant.crypto.spec.load_frozen_crypto_spec`
    and :meth:`aiquant.crypto.ledger.inputs.LedgerParameters.from_spec`, so the evaluator's cost is
    the ledger's cost, produced by one implementation and one frozen spec  -  never a local default.

    Raises:
        SearchSpecError: the spec is not the loader's frozen status (D110).
    """
    if spec_path is None:
        parameters = LedgerParameters.from_spec(load_frozen_crypto_spec())
    else:
        parameters = LedgerParameters.from_spec(load_frozen_crypto_spec(spec_path))
    return CostModel.from_parameters(parameters)


def evaluation_risk_limits(
    spec: FrozenPortfolioSpec, *, spec_path: Path | str | None = None
) -> RiskLimits:
    """The frozen caps limits, with the instrument cap read from the crypto spec (PD21/PB4)."""
    if spec_path is None:
        parameters = LedgerParameters.from_spec(load_frozen_crypto_spec())
    else:
        parameters = LedgerParameters.from_spec(load_frozen_crypto_spec(spec_path))
    from aiquant.search.eval.portfolio import risk_limits_of

    return risk_limits_of(spec, instrument_weight_max=parameters.instrument_weight_max)


def size_orders(
    *,
    target_orders: Sequence[TargetOrder],
    holdings: Mapping[str, Fraction],
    equity_pretrade: Fraction,
    fill_price_of: Mapping[str, Fraction],
    terms: Mapping[str, InstrumentTerms],
    min_notional: Fraction,
    unfilled: Collection[str] = (),
) -> tuple[SizedOrder, ...]:
    """Size one decision's orders (PD9/R5).

    Args:
        target_orders: the decision's targets (``None`` = no target: the name holds, D128).
        holdings: the quantities held before the fill.
        equity_pretrade: ``E_pretrade`` (R6): the equity at the trade.
        fill_price_of: the PD20/D83 fill price per instrument (present for every name that trades).
        terms: the declared contract terms (lot step, minimum notional).
        min_notional: the minimum notional (the fixture's declared metadata value).
        unfilled: the names whose fill bar the venue published none of. No order is created for
            them: an unfilled order leaves the held position where it was and opens nothing new
            (the PB5 books' ``no_trade`` rule, ``crypto/baselines/daily.py`` design section 6/PD24),
            and the day's record publishes the receipt. Empty on every certified path.

    Returns:
        One :class:`SizedOrder` per name with a target the world can fill, in the given order.

    Raises:
        EvaluationInputError: a name that must trade has no fill price and is not declared unfilled
            (the two inputs contradict each other: a genuine internal inconsistency, never data).
    """
    orders: list[SizedOrder] = []
    for order in target_orders:
        if order.target_weight is None:
            continue  # no target: the realised position stands (D128)
        if order.instrument_id in unfilled:
            continue  # no fill bar: the order is not filled today, the position stands (no_trade)
        held = holdings.get(order.instrument_id, Fraction(0))
        weight = order.target_weight
        needs_price = weight != 0 or held != 0
        fill_price = fill_price_of.get(order.instrument_id)
        if needs_price and fill_price is None:
            raise EvaluationInputError(
                f"{order.instrument_id}: a filled order needs its PD20/D83 fill price; the world "
                "declares none at this decision and the name is not in the unfilled set"
            )
        instrument_terms = terms.get(order.instrument_id)
        if instrument_terms is None:
            raise EvaluationInputError(f"{order.instrument_id}: no declared contract terms")
        price = fill_price if fill_price is not None else Fraction(0)
        desired = (weight * equity_pretrade / price) if price != 0 else Fraction(0)
        rounded = lot_round_toward_zero(desired, instrument_terms.lot_step).rounded
        target_notional = abs(rounded) * price
        dropped: str | None = None
        if rounded != 0 and target_notional < min_notional:
            # a rounded target position below the minimum is not created (PD9's first test)
            rounded = Fraction(0)
            target_notional = Fraction(0)
            dropped = "target_notional_below_minimum"
        traded = rounded - held
        traded_notional = abs(traded) * price
        if traded != 0 and traded_notional < min_notional:
            # a residual below the minimum is dropped: no order, no fee, position unchanged
            traded = Fraction(0)
            traded_notional = Fraction(0)
            dropped = "order_notional_below_minimum"
        orders.append(
            SizedOrder(
                instrument_id=order.instrument_id,
                target_weight=weight,
                equity_pretrade=equity_pretrade,
                fill_price=price,
                desired_qty=desired,
                lot_rounded_qty=rounded,
                target_notional=target_notional,
                held_qty=held,
                traded_qty=traded,
                traded_notional=traded_notional,
                dropped_because=dropped,
            )
        )
    return tuple(orders)


def cost_breakdown(
    model: CostModel, orders: Sequence[SizedOrder], *, multiplier: int = 1
) -> CostBreakdown:
    """The day's cost by component, from the frozen cost model ([G p.18]; PD10)."""
    total = Fraction(0)
    taker = Fraction(0)
    half_spread = Fraction(0)
    impact = Fraction(0)
    for order in orders:
        if order.traded_qty == 0:
            continue
        fill = model.fill_cost(
            instrument_id=order.instrument_id,
            fill_notional=order.traded_notional,
            multiplier=multiplier,
        )
        total += fill.total
        taker += fill.fee
        half_spread += fill.half_spread
        impact += fill.slippage_impact
    return CostBreakdown(
        total=total, taker_5bp=taker, half_spread_2bp=half_spread, impact_3bp=impact
    )


def day_funding_charges(
    world: WorldTables,
    *,
    day_iso: str,
    decision_iso: str,
    holdings_before: Mapping[str, Fraction],
    holdings_after: Mapping[str, Fraction],
) -> tuple[FundingCharge, ...]:
    """Every settlement of one day, charged on the position actually held (`[G p.17]`, D98/R8).

    A settlement **at or before the fill instant** settles on the book held **before** the fill (the
    previous day's book, charged to this day's record); a later settlement settles on the day's new
    book. The boundary is the PD20/D83 fill instant (the decision instant plus the declared one-hour
    delay), which is the fast engine's own settle-before-fill rule and the slow ledger's timeline
    order at equal instants ([G p.17]'s suggested order; design section 11). Every row's D98 mark is
    cross-checked against the mark series before it is used.

    Raises:
        MissingObservationError: a settlement carries no realized row (a data gap, never a zero).
        EvaluationInputError: the row's mark contradicts the mark series (``schema_error``), or the
            declared fill instant does not follow the decision instant.
    """
    fill_instant_iso = fill_instant_text(day_iso)
    if fill_instant_iso <= decision_iso:
        raise EvaluationInputError(
            f"the fill instant {fill_instant_iso} does not follow the decision instant "
            f"{decision_iso}: PD20/D83's one-hour delay places the fill after the decision"
        )
    charges: list[FundingCharge] = []
    for row in world.funding_day(day_iso):
        world.assert_settlement_mark(row)
        on_old_book = row.calc_time_iso <= fill_instant_iso
        quantity = (holdings_before if on_old_book else holdings_after).get(
            row.instrument_id, Fraction(0)
        )
        charges.append(
            FundingCharge(
                instrument_id=row.instrument_id,
                instant_iso=row.calc_time_iso,
                quantity=quantity,
                mark=row.settlement_mark,
                rate=row.rate,
                charged=quantity * row.settlement_mark * row.rate,
                book="held_before_the_fill" if on_old_book else "held_after_the_fill",
            )
        )
    return tuple(charges)
