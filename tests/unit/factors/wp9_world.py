"""Synthetic WP9 worlds and a canonical output hash, shared by the WP9 pipeline tests (tester).

Not a test module (no ``test_`` prefix). The tests load it by path because the project uses
``--import-mode=importlib`` (no sibling imports). Everything is a pure function of an integer seed
(``random.Random(seed)``, no clock, no global state), so a world is reproducible bit for bit.

A world is built from monthly *returns* (exact ``Fraction``) and the month-end TR index is the
running product, so perturbing a return changes the TR levels exactly as it would in reality:
every level from that month onward is rescaled. Some names are exact clones of another name's path
(signal ties), some list late (``pre_listing``), some have a missing month-end (random [G p.7]
code).
"""

# ruff: noqa: S311 - seeded random.Random generates synthetic test data only (reproducible, not security)

from __future__ import annotations

import hashlib
import json
import random
import sys
from collections.abc import Mapping
from fractions import Fraction
from typing import Any

from aiquant.factors.momentum import (
    MissingMonth,
    MomentumFormation,
    SignalResult,
    compute_universe_signals,
    form_momentum_portfolio,
)
from aiquant.factors.months import month_ordinal
from aiquant.factors.portfolios import NO_WP8_SCREENS_SYNTHETIC_ONLY, PortfolioLabel, freeze_targets
from aiquant.storage.reasons import MissingReason

F = month_ordinal(2024, 1)  # reference formation month (close 2024-01-31), t = 2024-02
START = F - 16  # first month of every history (its TR level is the base)
END = F + 8  # last month of every history
BASE = Fraction(100)
#: Monthly returns -10 %, -5 %, 0, +5 %, +10 %, +20 %: few values, so signal ties happen.
RETURN_CHOICES = tuple(Fraction(n, 20) for n in (-2, -1, 0, 1, 2, 4))
#: Replacement returns after the formation close: ordinary and extreme (all stay > -100 %).
FUTURE_CHOICES = (
    *RETURN_CHOICES,
    Fraction(10**6),
    Fraction(-99, 100),
    Fraction(-999999, 1000000),
    Fraction(7, 3),
)
REASONS = tuple(MissingReason)


def make_returns(seed: int) -> tuple[list[str], dict[str, dict[int, Fraction]]]:
    """Return ``(universe ids in a seeded random order, {id: {month: return}})``.

    125 to 150 names (after the seeded gaps about 100 to 135 stay eligible, so most rebalances are
    available and some are not); about 40 % of the
    names clone the return path of an earlier name (exact signal ties at every formation).
    """
    rng = random.Random(seed)
    n = rng.randint(125, 150)
    ids = [f"S{i:03d}" for i in range(1, n + 1)]
    returns: dict[str, dict[int, Fraction]] = {}
    for name in ids:
        if returns and rng.random() < 0.4:
            source = rng.choice(sorted(returns))
            returns[name] = dict(returns[source])
        else:
            returns[name] = {m: rng.choice(RETURN_CHOICES) for m in range(START + 1, END + 1)}
    rng.shuffle(ids)
    return ids, returns


def levels_from_returns(returns: Mapping[int, Fraction]) -> dict[int, Fraction]:
    """Month-end TR levels ``TR_k = TR_(k-1) (1 + r_k)`` from the base level at ``START``."""
    levels: dict[int, Fraction] = {START: BASE}
    for month in range(START + 1, END + 1):
        levels[month] = levels[month - 1] * (1 + returns[month])
    return levels


def make_histories(
    seed: int, returns: Mapping[str, Mapping[int, Fraction]]
) -> dict[str, dict[int, Any]]:
    """TR histories with seeded gaps: late listings and isolated missing month-ends."""
    rng = random.Random(f"gaps-{seed}")
    histories: dict[str, dict[int, Any]] = {}
    for name in sorted(returns):
        history: dict[int, Any] = dict(levels_from_returns(returns[name]))
        if rng.random() < 0.05:
            for month in range(START, START + rng.randint(1, 10)):
                history[month] = MissingMonth(MissingReason.PRE_LISTING)
        for month in range(START, END + 1):
            if rng.random() < 0.01:
                history[month] = MissingMonth(rng.choice(REASONS))
        histories[name] = history
    return histories


def perturb_after(
    returns: Mapping[str, Mapping[int, Fraction]], formation_month: int, seed: int
) -> dict[str, dict[int, Fraction]]:
    """Replace about half of every return dated after the formation month (arbitrary values)."""
    rng = random.Random(f"perturb-{seed}")
    out: dict[str, dict[int, Fraction]] = {}
    for name in sorted(returns):
        series = dict(returns[name])
        for month in range(formation_month + 1, END + 1):
            if rng.random() < 0.5:
                series[month] = rng.choice(FUTURE_CHOICES)
        out[name] = series
    return out


def to_float(histories: Mapping[str, Mapping[int, Any]]) -> dict[str, dict[int, Any]]:
    """The same histories as float64 (missing markers unchanged)."""
    return {
        name: {m: (float(v) if isinstance(v, Fraction) else v) for m, v in history.items()}
        for name, history in histories.items()
    }


def prefix(histories: Mapping[str, Mapping[int, Any]], month: int) -> dict[str, dict[int, Any]]:
    """Histories truncated to month-ends ``<= month`` (the information at the formation close)."""
    return {
        name: {m: v for m, v in history.items() if m <= month}
        for name, history in histories.items()
    }


def form(histories: Mapping[str, Mapping[int, Any]], ids: list[str], f: int) -> MomentumFormation:
    """The production ``form_momentum_portfolio`` (exact; synthetic world: no WP8 screens)."""
    return form_momentum_portfolio(histories, ids, f, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY)


def signal_stats(
    histories: Mapping[str, Mapping[int, Any]], ids: list[str], f: int
) -> tuple[SignalResult[Any], ...]:
    """The float64 STATISTICS path (D53): signals with the [G p.12] identity tolerance 1e-10.

    It cannot form a portfolio: the production entry points refuse float64.
    """
    return compute_universe_signals(histories, ids, f, identity_abs_tol=1e-10)


def canonical_signals(signals: tuple[SignalResult[Any], ...]) -> list[list[Any]]:
    """A JSON-serialisable canonical rendering of signal results (statistics path)."""
    return [
        [
            s.security_id,
            s.status.value,
            repr(s.signal),
            repr(s.identity_ratio),
            None if s.reason is None else s.reason.value,
            [(e.month, e.reason.value) for e in s.missing_month_ends],
            list(s.invalid_return_months),
            s.valid_return_count,
            [(e.month, e.reason.value) for e in s.missing_outside_window],
        ]
        for s in signals
    ]


def canonical(formation: MomentumFormation) -> dict[str, Any]:
    """A JSON-serialisable canonical rendering of every output of one formation."""
    rebalance = formation.rebalance
    out: dict[str, Any] = {
        "formation_month": formation.formation_month,
        "formation_session": formation.formation_session.isoformat(),
        "holding_month": formation.holding_month,
        "signals": canonical_signals(formation.signals),
        "status": rebalance.status.value,
        "reason_code": None if rebalance.reason_code is None else rebalance.reason_code.value,
        "details": [d.value for d in rebalance.details],
        "universe_count": rebalance.universe_count,
        "eligible_count": rebalance.eligible_count,
        "fraction_excluded": str(rebalance.fraction_excluded),
        "post_screen_count": rebalance.post_screen_count,
        "wp8_screens_applied": rebalance.wp8_screens_applied,
        "leg_size": rebalance.leg_size,
        "ranking": [[r.position, r.id, repr(r.signal), r.leg.value] for r in rebalance.ranking],
        "winners": rebalance.winners,
        "losers": rebalance.losers,
        "targets": {},
    }
    if rebalance.available:
        for label in PortfolioLabel:
            frozen = freeze_targets(
                rebalance, formation_month=formation.formation_month, label=label
            )
            out["targets"][label.value] = {
                "decision_date": frozen.decision_date.isoformat(),
                "path": frozen.path.value,
                "weights": {name: str(frozen.weights[name]) for name in sorted(frozen.weights)},
            }
    return out


def canonical_hash(formation: MomentumFormation) -> str:
    """SHA-256 of the canonical JSON (sorted keys, no whitespace) of one formation."""
    text = json.dumps(canonical(formation), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def world_hash(seed: int, *, floats: bool = False) -> str:
    """Hash of the seeded world at each formation month F-2 .. F+2.

    Exact: the whole production formation. Float64: the statistics path only (signals).
    """
    ids, returns = make_returns(seed)
    histories = make_histories(seed, returns)
    if floats:
        histories = to_float(histories)
    digest = hashlib.sha256()
    for f in range(F - 2, F + 3):
        if floats:
            text = json.dumps(canonical_signals(signal_stats(histories, ids, f)), sort_keys=True)
            digest.update(hashlib.sha256(text.encode("utf-8")).hexdigest().encode("ascii"))
        else:
            digest.update(canonical_hash(form(histories, ids, f)).encode("ascii"))
    return digest.hexdigest()


if __name__ == "__main__":  # run by the determinism test in a subprocess with another hash seed
    sys.stdout.write(world_hash(int(sys.argv[1]), floats=sys.argv[2] == "float") + "\n")
