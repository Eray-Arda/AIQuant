"""Synthetic WP10 worlds, builders, an independent reference model and a canonical output hash.

Not a test module (no ``test_`` prefix). The tests load it by path because the project uses
``--import-mode=importlib`` (no sibling imports). Everything is a pure function of an integer seed
(``random.Random(seed)``, no clock, no global state), so a world is reproducible bit for bit.

A world holds, for every security, one :class:`CloseObservation` per NYSE session from 2022-12-01
to 2024-03-29 (the windows of the formations 2023-12-29, 2024-01-31 and 2024-02-29 and the sessions
after them). Some names are exact clones of another name's closes scaled by an integer (exact
variance ties at every formation), some list late (``pre_listing``), some have stale or missing
runs, some carry dividends, a few have an unresolved terminal event.
"""

# ruff: noqa: S311 - seeded random.Random generates synthetic test data only (reproducible, not security)

from __future__ import annotations

import hashlib
import json
import random
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Any

from aiquant.calendar.nyse import sessions as nyse_sessions
from aiquant.factors.lowvol import (
    CloseObservation,
    LowVolFormation,
    LowVolResult,
    LowVolWindow,
    TerminalEventRecord,
    form_lowvol_portfolio,
    lowvol_window,
)
from aiquant.factors.months import month_ordinal
from aiquant.factors.portfolios import NO_WP8_SCREENS_SYNTHETIC_ONLY, PortfolioLabel
from aiquant.factors.tr_index import PriceBasis
from aiquant.storage.reasons import MissingReason

F1 = date(2024, 1, 31)
F2 = date(2024, 2, 29)
#: Formation month ordinal of the reference formation (close 2024-01-31, held in 2024-02).
FM = month_ordinal(2024, 1)
#: D37: the frozen value of the maximum gap (used as a TEST parameter; the code has no default).
MAX_GAP_D37 = 5
SESSIONS = nyse_sessions(date(2022, 12, 1), date(2024, 3, 29))
BASIS = PriceBasis.SPLIT_ADJUSTED
REASONS = tuple(MissingReason)
#: Reasons a data layer can attach to a missing close (``terminated`` is reserved for events).
MISSING_CHOICES = (
    MissingReason.OUTAGE,
    MissingReason.NO_TRADE,
    MissingReason.LATE_PUBLICATION,
    MissingReason.UNKNOWN,
)


# --------------------------------------------------------------------------- builders


def window_of(formation: date = F1) -> LowVolWindow:
    return lowvol_window(formation)


def build_observations(
    sessions: Sequence[date],
    closes: Sequence[int | Fraction | None],
    flags: str | None = None,
    missing_reasons: Mapping[date, MissingReason] | None = None,
    dividends: Mapping[date, Fraction] | None = None,
) -> dict[date, CloseObservation]:
    """Observations from aligned ``closes`` and a flag string (``.`` genuine, ``S`` stale, ``M``
    missing, as in the fixtures); a missing close takes its reason from ``missing_reasons``
    (default ``outage``)."""
    flag_text = flags if flags is not None else "." * len(closes)
    assert len(sessions) == len(closes) == len(flag_text)
    reasons = dict(missing_reasons or {})
    paid = dict(dividends or {})
    out: dict[date, CloseObservation] = {}
    for session, close, flag in zip(sessions, closes, flag_text, strict=True):
        dividend = paid.get(session)
        if flag == "M":
            out[session] = CloseObservation(
                session,
                None,
                missing_reason=reasons.get(session, MissingReason.OUTAGE),
                dividend_split_adjusted=dividend,
            )
        else:
            assert close is not None
            out[session] = CloseObservation(
                session,
                Fraction(close),
                stale=flag == "S",
                dividend_split_adjusted=dividend,
            )
    return out


def alternating(count: int, low: int = 100, high: int = 110) -> list[int]:
    """``low, high, low, ...`` of length ``count`` (returns alternate up and down)."""
    return [low if i % 2 == 0 else high for i in range(count)]


def cyclic(count: int, cycle: Sequence[int], offset: int = 0) -> list[int]:
    """The closes ``cycle[(offset + i) % len(cycle)]`` for ``i`` in ``range(count)``."""
    return [cycle[(offset + i) % len(cycle)] for i in range(count)]


def with_flags(
    closes: Sequence[int | None], invalid: Mapping[int, str]
) -> tuple[list[int | None], str]:
    """Apply ``{index: 'S' | 'M'}`` to ``closes``: a stale index carries the previous close (its
    own original value if the previous close is missing), a missing index holds ``None``.
    Returns ``(closes, flags)``."""
    out = list(closes)
    flags = ["."] * len(out)
    for index in sorted(invalid):
        flags[index] = invalid[index]
        carried = out[index - 1] if index > 0 else None
        out[index] = None if invalid[index] == "M" else (carried or closes[index])
    return out, "".join(flags)


def window_observations(
    closes: Sequence[int | None],
    flags: str | None = None,
    formation: date = F1,
    missing_reasons: Mapping[date, MissingReason] | None = None,
    dividends: Mapping[date, Fraction] | None = None,
) -> dict[date, CloseObservation]:
    """Observations over the 253 sessions of the window of ``formation``."""
    return build_observations(
        window_of(formation).sessions, closes, flags, missing_reasons, dividends
    )


# --------------------------------------------------------------------------- guarded mapping


class GuardedObservations(Mapping[date, CloseObservation]):
    """A mapping that fails the test on any lookup after ``cutoff`` and on any iteration or size
    query: proof that the signal reads only the window and never scans the history."""

    def __init__(self, data: Mapping[date, CloseObservation], cutoff: date) -> None:
        self._data = data
        self._cutoff = cutoff
        self.lookups: list[date] = []

    def __getitem__(self, key: date) -> CloseObservation:
        if key > self._cutoff:
            raise AssertionError(f"look-ahead: {key} is after the cutoff {self._cutoff}")
        self.lookups.append(key)
        return self._data[key]

    def __iter__(self) -> Iterator[date]:
        raise AssertionError("the observation mapping must never be iterated")

    def __len__(self) -> int:
        raise AssertionError("the observation mapping must never be measured")


# --------------------------------------------------------------------------- reference model


@dataclass(frozen=True)
class ModelOutcome:
    """The slot-level facts an independent model derives from a flag string alone."""

    valid_count: int
    invalid_count: int
    runs: tuple[int, ...]
    longest: int
    details: tuple[str, ...]


def reference_slots(flags: str, max_gap: int, *, terminal: bool = False) -> ModelOutcome:
    """Independent model of P-L2/P-L3/P-L7 on a 253-character flag string (index 0 = anchor).

    Slot ``i`` (1..252) is valid iff ``flags[i-1] == '.'`` and ``flags[i] == '.'``. Written with
    string operations only (no shared code with the implementation).
    """
    assert len(flags) == 253
    slots = "".join("v" if flags[i - 1] == "." and flags[i] == "." else "x" for i in range(1, 253))
    runs = tuple(len(chunk) for chunk in slots.replace("v", " ").split())
    longest = max(runs, default=0)
    details: list[str] = []
    if slots.count("v") < 240:
        details.append("BELOW_MIN_VALID_OBSERVATIONS")
    if longest > max_gap:
        details.append("MAX_GAP_EXCEEDED")
    if terminal:
        details.append("UNRESOLVED_TERMINAL_EVENT")
    return ModelOutcome(slots.count("v"), slots.count("x"), runs, longest, tuple(sorted(details)))


# --------------------------------------------------------------------------- random worlds


@dataclass(frozen=True)
class World:
    ids: list[str]
    observations: dict[str, dict[date, CloseObservation]]
    terminal_events: dict[str, list[TerminalEventRecord]]


def _walk(rng: random.Random, count: int) -> list[int]:
    """A positive integer-cent random walk (many distinct return denominators)."""
    price = rng.randint(2_000, 20_000)
    out = [price]
    for _ in range(count - 1):
        price = max(100, price + rng.randint(-300, 300))
        out.append(price)
    return out


def _alt_pair(rng: random.Random, count: int) -> list[int]:
    """A two-level alternating series from a small set of pairs (exact ties across names)."""
    low, high = rng.choice(((100, 110), (100, 120), (200, 230), (50, 55), (100, 110)))
    return alternating(count, low, high)


def make_world(seed: int) -> World:
    """A seeded world of 118 to 140 names (about 100 to 135 stay eligible at a formation)."""
    rng = random.Random(f"wp10-world-{seed}")
    count = len(SESSIONS)
    n_names = rng.randint(118, 140)
    ids = [f"S{i:03d}" for i in range(1, n_names + 1)]
    closes_by_id: dict[str, list[int]] = {}
    for name in ids:
        kind = rng.random()
        earlier = list(closes_by_id)
        if kind < 0.35 and earlier:
            scale = rng.choice((2, 3))
            closes_by_id[name] = [c * scale for c in closes_by_id[rng.choice(earlier)]]
        elif kind < 0.55:
            closes_by_id[name] = _alt_pair(rng, count)
        else:
            closes_by_id[name] = _walk(rng, count)
    observations: dict[str, dict[date, CloseObservation]] = {}
    events: dict[str, list[TerminalEventRecord]] = {}
    for name in ids:
        series: list[int | None] = list(closes_by_id[name])
        flags = ["."] * count
        reasons: dict[date, MissingReason] = {}
        dividends: dict[date, Fraction] = {}
        if rng.random() < 0.30:  # stale or missing runs
            for _ in range(rng.randint(1, 3)):
                start = rng.randint(1, count - 10)
                length = rng.randint(1, 7)
                kind_flag = rng.choice("SM")
                for i in range(start, min(count, start + length)):
                    flags[i] = kind_flag
                    if kind_flag == "M":
                        reasons[SESSIONS[i]] = rng.choice(MISSING_CHOICES)
        if rng.random() < 0.05:  # listed late
            length = rng.randint(1, 8)
            for i in range(length):
                flags[i] = "M"
                reasons[SESSIONS[i]] = MissingReason.PRE_LISTING
        if rng.random() < 0.15:  # dividends
            for _ in range(rng.randint(1, 3)):
                dividends[SESSIONS[rng.randint(1, count - 1)]] = Fraction(rng.randint(1, 40), 100)
        if rng.random() < 0.04:  # unresolved terminal event, before or after the formation
            index = rng.randint(count - 120, count - 1)
            events[name] = [TerminalEventRecord(SESSIONS[index])]
            for i in range(index, count):
                flags[i] = "M"
                reasons[SESSIONS[i]] = MissingReason.TERMINATED
        for i, flag in enumerate(flags):
            if flag == "S":
                series[i] = series[i - 1] if series[i - 1] is not None else closes_by_id[name][i]
            elif flag == "M":
                series[i] = None
        observations[name] = build_observations(
            SESSIONS, series, "".join(flags), reasons, dividends
        )
    order = list(ids)
    rng.shuffle(order)
    return World(order, observations, events)


def form(
    world: World,
    formation_month: int = FM,
    *,
    max_gap: int = MAX_GAP_D37,
    pre_excluded: Any = NO_WP8_SCREENS_SYNTHETIC_ONLY,
) -> LowVolFormation:
    return form_lowvol_portfolio(
        world.observations,
        world.ids,
        formation_month,
        max_gap_sessions=max_gap,
        price_basis=BASIS,
        pre_excluded=pre_excluded,
        terminal_events_by_id=world.terminal_events,
    )


# --------------------------------------------------------------------------- canonical output


def canonical_result(result: LowVolResult) -> list[Any]:
    return [
        result.security_id,
        result.status.value,
        None if result.reason_code is None else result.reason_code.value,
        [d.value for d in result.details],
        result.valid_observation_count,
        result.invalid_return_count,
        [
            (g.first_session.isoformat(), g.last_session.isoformat(), g.length)
            for g in result.gap_runs
        ],
        result.longest_gap_sessions,
        repr(result.mean_return),
        repr(result.sum_squared_deviations),
        repr(result.variance_sample),
    ]


def canonical(formation: LowVolFormation) -> dict[str, Any]:
    """A JSON-serialisable canonical rendering of every output of one formation."""
    rebalance = formation.rebalance
    out: dict[str, Any] = {
        "formation_month": formation.formation_month,
        "formation_session": formation.formation_session.isoformat(),
        "holding_month": formation.holding_month,
        "max_gap_sessions": formation.max_gap_sessions,
        "results": [canonical_result(r) for r in formation.results],
        "screens": [(s.security_id, s.reason.value) for s in formation.screen_exclusions],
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
            frozen = formation.freeze(label)
            out["targets"][label.value] = {
                "decision_date": frozen.decision_date.isoformat(),
                "path": frozen.path.value,
                "weights": {name: str(frozen.weights[name]) for name in sorted(frozen.weights)},
            }
    return out


def canonical_hash(formation: LowVolFormation) -> str:
    """SHA-256 of the canonical JSON (sorted keys, no whitespace) of one formation."""
    text = json.dumps(canonical(formation), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def world_hash(seed: int) -> str:
    """Hash of the seeded world at the formation months 2023-12, 2024-01 and 2024-02."""
    world = make_world(seed)
    digest = hashlib.sha256()
    for month in (FM - 1, FM, FM + 1):
        digest.update(canonical_hash(form(world, month)).encode("ascii"))
    return digest.hexdigest()


if __name__ == "__main__":  # run by the determinism test in a subprocess with another hash seed
    sys.stdout.write(world_hash(int(sys.argv[1])) + "\n")
