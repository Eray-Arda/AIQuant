"""The comparators: the equal-weight venue return benchmark, BTC buy-and-hold and cash ([G p.15]).

[G p.15]: "Compare against an equal-weight venue return benchmark built from the same eligible
instruments and using lagged membership, or another declared implementable rule. It must not be
called the total crypto market return unless its weighting inputs and coverage justify that label."
PD18 fixes the lag at **one daily decision**: the membership of a comparison instant is the eligible
set as of the *preceding* 00:00 UTC decision, equal weight within it.

The other two comparators are [G p.15]'s "additional simple comparators": BTC buy-and-hold (a
two-point price computation, no costs, no funding) and cash ([G p.19]: no Treasury yield on
collateral by default). The label rules are load-bearing (plan ground rule 9): the benchmark is
never the "total crypto market", a low-minus-high volume sort is a **liquidity sort** and never the
LTW size factor, and the verdict label is ``VENUE ADAPTATION`` with venue, sample and spec version.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction
from itertools import pairwise
from types import MappingProxyType

from aiquant.crypto.baselines.panels import BaselineInputs
from aiquant.crypto.ledger.costs import turnover
from aiquant.crypto.ledger.errors import InputError

__all__ = [
    "LABELS",
    "BenchmarkDay",
    "BenchmarkMembership",
    "BenchmarkTurnover",
    "BtcBuyAndHold",
    "CashComparator",
    "VenueBenchmark",
    "assert_labels",
    "btc_buy_and_hold",
    "cash_comparator",
    "venue_benchmark",
]

#: The forbidden label ([G p.15]); asserted absent from every published label.
FORBIDDEN_LABEL = "total crypto market"

#: The label vocabulary every baseline report carries ([G p.15, 19]; plan ground rule 9).
LABELS: Mapping[str, str] = MappingProxyType(
    {
        "verdict": "VENUE ADAPTATION (venue, sample and specification version stated; [G p.15])",
        "benchmark": (
            "equal-weight venue return benchmark with one-decision-lagged membership (PD18); the "
            "[G p.15] market-wide label does not apply to it"
        ),
        "volatility_target": "a convention, not a promised risk outcome ([G p.19])",
        "liquidation": "liquidation realism limited ([G p.19]; PD8)",
        "cost_scenario": "declared conservative cost scenario ([G p.18]; PD10)",
        "size_or_liquidity": (
            "a liquidity sort, never the LTW size factor; true size replication reported "
            "unavailable ([G p.15])"
        ),
        "xsmom": "a project adaptation, not an exact Liu-Tsyvinski-Wu claim ([G p.16])",
        "carry": "financing and limits to arbitrage, not a constant yield ([G p.16])",
        "ltw_replication": "exact LTW replication LIMITED ([G p.15])",
        "currency": "stablecoin-denominated returns with a stated currency limitation ([G p.19])",
    }
)


def assert_labels(labels: Mapping[str, str]) -> None:
    """Refuse a published label that carries the forbidden string ([G p.15]).

    Raises:
        InputError: any label contains "total crypto market" (case-insensitive).
    """
    for name, text in labels.items():
        if FORBIDDEN_LABEL in text.lower():
            raise InputError(
                f"the label {name!r} carries the forbidden string {FORBIDDEN_LABEL!r} "
                "([G p.15]: it must not be called the total crypto market return)"
            )


@dataclass(frozen=True)
class BenchmarkMembership:
    """The lagged equal-weight membership of one comparison instant ([G p.15], PD18)."""

    comparison_day: date
    membership_decision_day: date
    ids: tuple[str, ...]

    @property
    def n(self) -> int:
        """The membership size (the equal-weight denominator)."""
        return len(self.ids)

    @property
    def weight(self) -> Fraction:
        """``1/n`` within the lagged membership."""
        if not self.ids:
            raise InputError("an empty membership has no equal weight")
        return Fraction(1, self.n)

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the membership."""
        return MappingProxyType(
            {
                "comparison_day": self.comparison_day.isoformat(),
                "membership_decision_day": self.membership_decision_day.isoformat(),
                "ids": list(self.ids),
                "n": self.n,
                "weight": str(self.weight),
                "lag": "one daily decision (PD18)",
            }
        )


@dataclass(frozen=True)
class BenchmarkDay:
    """One comparison day's benchmark return and its per-member contributions."""

    comparison_day: date
    benchmark_return: Fraction
    contributions: Mapping[str, Fraction]
    n: int

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the day."""
        return MappingProxyType(
            {
                "comparison_day": self.comparison_day.isoformat(),
                "benchmark_return": str(self.benchmark_return),
                "n": self.n,
                "contributions": {
                    name: str(value) for name, value in sorted(self.contributions.items())
                },
            }
        )


@dataclass(frozen=True)
class BenchmarkTurnover:
    """The benchmark book's turnover at one rebalance ([G p.18]'s definition of turnover)."""

    comparison_day: date
    pretrade_weights: Mapping[str, Fraction]
    target_weights: Mapping[str, Fraction]
    turnover: Fraction
    growth_factor: Fraction

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the rebalance."""
        return MappingProxyType(
            {
                "comparison_day": self.comparison_day.isoformat(),
                "turnover": str(self.turnover),
                "growth_factor": str(self.growth_factor),
                "pretrade_weights": {
                    name: str(value) for name, value in sorted(self.pretrade_weights.items())
                },
                "target_weights": {
                    name: str(value) for name, value in sorted(self.target_weights.items())
                },
            }
        )


@dataclass(frozen=True)
class VenueBenchmark:
    """The equal-weight venue benchmark over a sequence of comparison instants ([G p.15], PD18)."""

    memberships: tuple[BenchmarkMembership, ...]
    days: tuple[BenchmarkDay, ...]
    turnover: tuple[BenchmarkTurnover, ...]
    label: str = LABELS["benchmark"]

    @property
    def cumulative_return(self) -> Fraction:
        """The compounded benchmark return over the comparison days."""
        product = Fraction(1)
        for day in self.days:
            product *= 1 + day.benchmark_return
        return product - 1

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the benchmark."""
        return MappingProxyType(
            {
                "memberships": [dict(item.as_mapping()) for item in self.memberships],
                "days": [dict(item.as_mapping()) for item in self.days],
                "turnover": [dict(item.as_mapping()) for item in self.turnover],
                "cumulative_return": str(self.cumulative_return),
                "label": self.label,
            }
        )


def lagged_membership(inputs: BaselineInputs, comparison_day: date) -> BenchmarkMembership:
    """The membership of one comparison instant: the eligible set one decision earlier (PD18).

    Raises:
        InputError: the preceding decision day is not in the eligibility table (the lag is never
            silently shortened to zero).
    """
    decision_day = comparison_day - timedelta(days=1)
    return BenchmarkMembership(
        comparison_day=comparison_day,
        membership_decision_day=decision_day,
        ids=tuple(sorted(inputs.eligible_on(decision_day))),
    )


def venue_benchmark(inputs: BaselineInputs, comparison_days: Sequence[date]) -> VenueBenchmark:
    """The equal-weight venue return benchmark with one-decision-lagged membership ([G p.15], PD18).

    Each comparison day's return is the equal-weighted average of its members' one-day returns, and
    the per-member contributions sum to it (the [G p.15] implementation check). The turnover record
    applies [G p.18]'s definition to the membership change: ``sum |target - pretrade|`` with the
    pre-trade weights drifted by the day's returns (an entrant has no pre-trade weight, a leaver is
    still held until the rebalance).

    Raises:
        InputError: the comparison days are not strictly increasing or a member has no usable close
            (an equal-weight book is never valued at an invented price).
    """
    days = list(comparison_days)
    if any(later <= earlier for earlier, later in pairwise(days)):
        raise InputError("the comparison days must be strictly increasing")
    memberships: list[BenchmarkMembership] = []
    day_rows: list[BenchmarkDay] = []
    turnover_rows: list[BenchmarkTurnover] = []
    previous_book: Mapping[str, Fraction] = MappingProxyType({})
    previous_day: date | None = None
    for comparison_day in days:
        membership = lagged_membership(inputs, comparison_day)
        memberships.append(membership)
        weight = membership.weight
        contributions: dict[str, Fraction] = {}
        gross_pnl = Fraction(0)
        for instrument_id in membership.ids:
            daily = _daily_return(inputs, instrument_id, comparison_day)
            contributions[instrument_id] = weight * daily
            gross_pnl += weight * daily
        day_rows.append(
            BenchmarkDay(
                comparison_day=comparison_day,
                benchmark_return=gross_pnl,
                contributions=MappingProxyType(contributions),
                n=membership.n,
            )
        )
        if previous_day is not None:
            drift_day = previous_day
            growth, drifted = _drift(inputs, previous_book, drift_day)
            target = MappingProxyType(dict.fromkeys(membership.ids, weight))
            turnover_rows.append(
                BenchmarkTurnover(
                    comparison_day=comparison_day,
                    pretrade_weights=drifted,
                    target_weights=target,
                    turnover=turnover(pretrade_weights=drifted, target_weights=target),
                    growth_factor=growth,
                )
            )
        previous_book = MappingProxyType(dict.fromkeys(membership.ids, weight))
        previous_day = comparison_day
    return VenueBenchmark(
        memberships=tuple(memberships), days=tuple(day_rows), turnover=tuple(turnover_rows)
    )


def _daily_return(inputs: BaselineInputs, instrument_id: str, day: date) -> Fraction:
    """The one-day close-to-close return of a benchmark member ([G p.15]).

    Raises:
        InputError: either close is absent or unusable (an equal-weight book is never valued at an
            invented price; [G p.14]).
    """
    current = inputs.daily_bar(instrument_id, day)
    previous = inputs.daily_bar(instrument_id, day - timedelta(days=1))
    if current is None or previous is None or not current.usable or not previous.usable:
        raise InputError(
            f"{instrument_id} {day.isoformat()}: the closes needed to value the benchmark are "
            "unavailable ([G p.14])"
        )
    return current.close_usd / previous.close_usd - 1


def _drift(
    inputs: BaselineInputs, weights: Mapping[str, Fraction], day: date
) -> tuple[Fraction, Mapping[str, Fraction]]:
    """``(growth, drifted weights)`` of a held book over one day ([G p.8])."""
    growth = Fraction(1)
    for instrument_id, weight in weights.items():
        growth += weight * _daily_return(inputs, instrument_id, day)
    if growth == 0:
        raise InputError("a benchmark book with a zero growth factor cannot be reweighted")
    drifted = {
        instrument_id: weight * (1 + _daily_return(inputs, instrument_id, day)) / growth
        for instrument_id, weight in weights.items()
    }
    return growth, MappingProxyType(drifted)


@dataclass(frozen=True)
class BtcBuyAndHold:
    """BTC buy-and-hold ([G p.15]: an additional simple comparator, no costs and no funding)."""

    instrument_id: str
    information_instant_utc: date
    valuation_instant_utc: date
    information_close_usd: Fraction
    valuation_close_usd: Fraction
    intermediate_close_usd: Fraction | None = None

    @property
    def two_point_return(self) -> Fraction:
        """``close(valuation)/close(information) - 1`` (one multiplication, one division)."""
        return self.valuation_close_usd / self.information_close_usd - 1

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the comparator."""
        return MappingProxyType(
            {
                "instrument_id": self.instrument_id,
                "information_instant_utc": _instant_text(self.information_instant_utc),
                "valuation_instant_utc": _instant_text(self.valuation_instant_utc),
                "information_close_usd": str(self.information_close_usd),
                "valuation_close_usd": str(self.valuation_close_usd),
                "two_point_return": str(self.two_point_return),
                "costs": "none (a buy-and-hold price series, [G p.15])",
            }
        )


def _instant_text(instant: date) -> str:
    """The comparator's instants are UTC days here (the fixture states them as days)."""
    return instant.isoformat()


def btc_buy_and_hold(
    inputs: BaselineInputs,
    *,
    instrument_id: str,
    information_day: date,
    valuation_day: date,
) -> BtcBuyAndHold:
    """BTC buy-and-hold between two comparison instants ([G p.15]).

    The information instant is the day before the first comparison instant (the close a decision can
    use), the valuation instant the last comparison instant. Raises on a missing close (never a
    forward-filled price).
    """
    information = _close(inputs, instrument_id, information_day)
    valuation = _close(inputs, instrument_id, valuation_day)
    return BtcBuyAndHold(
        instrument_id=instrument_id,
        information_instant_utc=information_day,
        valuation_instant_utc=valuation_day,
        information_close_usd=information,
        valuation_close_usd=valuation,
    )


def _close(inputs: BaselineInputs, instrument_id: str, day: date) -> Fraction:
    bar = inputs.daily_bar(instrument_id, day)
    if bar is None or not bar.usable:
        raise InputError(
            f"{instrument_id} {day.isoformat()}: the comparator's close is unavailable "
            "([G p.14]: never forward-filled)"
        )
    return bar.close_usd


@dataclass(frozen=True)
class CashComparator:
    """Cash as an additional simple comparator ([G p.15, p.19]: no yield by default)."""

    days: tuple[date, ...]

    @property
    def daily_returns(self) -> tuple[Fraction, ...]:
        """A zero return on every comparison day (no Treasury yield on collateral, PD12)."""
        return tuple(Fraction(0) for _ in self.days)

    @property
    def cumulative_return(self) -> Fraction:
        """Zero over the comparison days."""
        return Fraction(0)

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the comparator."""
        return MappingProxyType(
            {
                "days": [day.isoformat() for day in self.days],
                "daily_returns": [str(value) for value in self.daily_returns],
                "cumulative_return": str(self.cumulative_return),
                "note": "no Treasury yield on collateral by default ([G p.19]; PD12)",
            }
        )


def cash_comparator(comparison_days: Sequence[date]) -> CashComparator:
    """The cash comparator over the comparison instants ([G p.15, p.19])."""
    return CashComparator(days=tuple(sorted(comparison_days)))
