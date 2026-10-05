"""Is the SimFin ``Dividend`` column on the same split basis as ``Close``? (WP9 review S5.)

[G p.8]: "for an unadjusted price P and a dividend D, a simple one-period total return is (P_end +
D)/P_start - 1 ... A split requires the corresponding change in shares ... Never use a
dividend-adjusted return and add the same dividend again." The monthly total return of WP9 adds the
vendor ``Dividend`` to the split-adjusted ``Close`` (P1, D56), which is only right if both are on
the same split basis. WP4 states (specs/wp4_design.md 0.3) that ``Dividend`` is split-adjusted and
rounded to cents; this module MEASURES it on the export instead of assuming it.

Evidence. The vendor ``Adj. Close`` is the split-adjusted ``Close`` adjusted backward for dividends:
``A_(t-1)/C_(t-1) = (1 - D_t / C_(t-1)) x A_t/C_t`` (the rule that
``corporate_actions.reconstruct_adj_close`` implements), so the dividend that the vendor APPLIED at
``t`` is ``D_implied = C_(t-1) - A_(t-1) C_t / A_t`` on the basis of ``Close``. Every price is
rounded to cents, so ``D_implied`` is an interval (exact interval arithmetic over +-0.005 per
price; no tolerance is invented). For a dividend at a row whose cumulative later-split factor is
``F >= 2`` the two hypotheses are distinguishable:

* H_same: the file's ``Dividend`` is on the ``Close`` basis: ``D`` within the interval widened by
  the cent rounding of ``D`` (0.005);
* H_raw: the file's ``Dividend`` is on the raw (pre-split) basis: ``D / F`` within the interval
  widened by ``0.005 / F``.

The per-event verdict is ``same_basis`` (only H_same holds), ``raw_basis`` (only H_raw holds),
``both`` (both hold: not informative), ``neither``. The overall verdict is a deterministic function
of the counts (no cut-off is invented): ``same_basis_verified`` iff at least one informative event
supports H_same and none supports H_raw; ``raw_basis`` in the mirror case; else ``inconclusive``.
The counts are always reported.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Final

import polars as pl

from aiquant.equity.universe import exact_decimal_from_float

__all__ = [
    "VERDICT_INCONCLUSIVE",
    "VERDICT_RAW",
    "VERDICT_SAME",
    "DividendBasisReport",
    "EventEvidence",
    "audit_dividend_basis",
    "audit_security",
    "classify_event",
    "closer_hypothesis",
    "implied_dividend_interval",
]

VERDICT_SAME: Final = "same_basis_verified"
VERDICT_RAW: Final = "raw_basis"
VERDICT_INCONCLUSIVE: Final = "inconclusive"
_HALF_CENT: Final = Fraction(1, 200)


def implied_dividend_interval(
    close_prev: Fraction, adj_prev: Fraction, close_now: Fraction, adj_now: Fraction
) -> tuple[Fraction, Fraction] | None:
    """Interval of ``C_(t-1) - A_(t-1) C_t / A_t`` given cent-rounded inputs (+-0.005 each).

    Monotone in every input (increasing in ``C_(t-1)`` and ``A_t``, decreasing in ``A_(t-1)`` and
    ``C_t``), so the exact extremes are at the corners. ``None`` if ``A_t - 0.005 <= 0`` (the
    adjusted price is too small to bound the ratio).
    """
    lo_a_now = adj_now - _HALF_CENT
    if lo_a_now <= 0:
        return None
    low = (close_prev - _HALF_CENT) - (adj_prev + _HALF_CENT) * (close_now + _HALF_CENT) / lo_a_now
    high = (close_prev + _HALF_CENT) - (adj_prev - _HALF_CENT) * (close_now - _HALF_CENT) / (
        adj_now + _HALF_CENT
    )
    return low, high


def _distance(value: Fraction, interval: tuple[Fraction, Fraction]) -> Fraction:
    low, high = interval
    if value < low:
        return low - value
    if value > high:
        return value - high
    return Fraction(0)


def closer_hypothesis(dividend: Fraction, factor: int, interval: tuple[Fraction, Fraction]) -> str:
    """For an event that fits neither hypothesis: which is nearer (``same_basis``, ``raw_basis`` or
    ``tie``), by distance of ``D`` and of ``D / F`` to the implied-dividend interval."""
    same, raw = _distance(dividend, interval), _distance(dividend / factor, interval)
    if same == raw:
        return "tie"
    return "same_basis" if same < raw else "raw_basis"


def classify_event(dividend: Fraction, factor: int, interval: tuple[Fraction, Fraction]) -> str:
    """``same_basis``, ``raw_basis``, ``both`` or ``neither`` for one dividend (see module doc)."""
    low, high = interval
    same = low - _HALF_CENT <= dividend <= high + _HALF_CENT
    half = _HALF_CENT / factor
    raw = low - half <= dividend / factor <= high + half
    if same and raw:
        return "both"
    if same:
        return "same_basis"
    if raw:
        return "raw_basis"
    return "neither"


@dataclass(frozen=True)
class EventEvidence:
    """One dividend event that could be assessed."""

    simfin_id: int
    session: date
    dividend: Fraction
    factor: int
    interval_low: Fraction
    interval_high: Fraction
    verdict: str


def audit_security(
    simfin_id: int,
    dates: Sequence[date],
    close: Sequence[float],
    adj_close: Sequence[float],
    dividend: Sequence[float | None],
    factor: Sequence[int | None],
) -> list[EventEvidence]:
    """Assessable dividend events of one security (rows sorted by date, usable quotes only).

    An event needs a positive dividend, a previous row, both closes and adjusted closes positive,
    and a cumulative later-split factor ``F >= 2`` at the row (so the hypotheses differ).
    """
    out: list[EventEvidence] = []
    for i in range(1, len(dates)):
        div = dividend[i]
        f = factor[i]
        if div is None or div <= 0 or f is None or f < 2:
            continue
        if min(close[i - 1], close[i], adj_close[i - 1], adj_close[i]) <= 0:
            continue
        interval = implied_dividend_interval(
            exact_decimal_from_float(close[i - 1]),
            exact_decimal_from_float(adj_close[i - 1]),
            exact_decimal_from_float(close[i]),
            exact_decimal_from_float(adj_close[i]),
        )
        if interval is None:
            continue
        d_exact = exact_decimal_from_float(div)
        out.append(
            EventEvidence(
                simfin_id,
                dates[i],
                d_exact,
                f,
                interval[0],
                interval[1],
                classify_event(d_exact, f, interval),
            )
        )
    return out


@dataclass(frozen=True)
class DividendBasisReport:
    """Counts of the audit and the deterministic verdict."""

    n_securities_with_events: int
    n_events: int
    counts: dict[str, int]
    verdict: str
    n_securities_same_only: int
    n_securities_raw_only: int
    neither_closer_to: dict[str, int]
    examples_same_basis: tuple[EventEvidence, ...]
    examples_neither: tuple[EventEvidence, ...]


def _verdict(counts: dict[str, int]) -> str:
    same, raw = counts.get("same_basis", 0), counts.get("raw_basis", 0)
    if same > 0 and raw == 0:
        return VERDICT_SAME
    if raw > 0 and same == 0:
        return VERDICT_RAW
    return VERDICT_INCONCLUSIVE


def audit_dividend_basis(bars: pl.DataFrame, raw_close: pl.DataFrame) -> DividendBasisReport:
    """Run :func:`audit_security` over every security.

    ``bars``: ``SimFinId``, ``Date``, ``Close``, ``Adj. Close``, ``Dividend``, ``quote_status``.
    ``raw_close``: output of ``corporate_actions.reconstruct_raw_close`` (``simfin_id``, ``Date``,
    ``cumulative_split_factor``; the factor is the cumulative factor of the splits dated after the
    row, including an undated post-export factor, ``null`` unless the raw close is supported).
    """
    joined = (
        bars.filter((pl.col("quote_status") == "ok") & (pl.col("Close") > 0))
        .select("SimFinId", "Date", "Close", "Adj. Close", "Dividend")
        .join(
            raw_close.select(
                pl.col("simfin_id").alias("SimFinId"), "Date", "cumulative_split_factor"
            ),
            on=["SimFinId", "Date"],
            how="left",
        )
        .sort(["SimFinId", "Date"])
    )
    events: list[EventEvidence] = []
    for key, group in joined.group_by("SimFinId", maintain_order=True):
        if group.filter(pl.col("Dividend") > 0).height == 0:
            continue
        events.extend(
            audit_security(
                int(str(key[0])),
                group["Date"].to_list(),
                group["Close"].to_list(),
                group["Adj. Close"].to_list(),
                group["Dividend"].to_list(),
                group["cumulative_split_factor"].to_list(),
            )
        )
    counts: dict[str, int] = {}
    per_security: dict[int, set[str]] = {}
    for e in events:
        counts[e.verdict] = counts.get(e.verdict, 0) + 1
        per_security.setdefault(e.simfin_id, set()).add(e.verdict)
    same_only = sum(1 for v in per_security.values() if v == {"same_basis"})
    raw_only = sum(1 for v in per_security.values() if v == {"raw_basis"})
    closer: dict[str, int] = {}
    for e in events:
        if e.verdict == "neither":
            nearer = closer_hypothesis(e.dividend, e.factor, (e.interval_low, e.interval_high))
            closer[nearer] = closer.get(nearer, 0) + 1
    return DividendBasisReport(
        n_securities_with_events=len(per_security),
        n_events=len(events),
        counts=dict(sorted(counts.items())),
        verdict=_verdict(counts),
        n_securities_same_only=same_only,
        n_securities_raw_only=raw_only,
        neither_closer_to=dict(sorted(closer.items())),
        examples_same_basis=tuple([e for e in events if e.verdict == "same_basis"][:5]),
        examples_neither=tuple([e for e in events if e.verdict == "neither"][:5]),
    )


def _event_json(e: EventEvidence) -> dict[str, object]:
    return {
        "simfin_id": e.simfin_id,
        "session": e.session.isoformat(),
        "dividend": f"{e.dividend.numerator}/{e.dividend.denominator}",
        "factor": e.factor,
        "implied_low": f"{float(e.interval_low):.6f}",
        "implied_high": f"{float(e.interval_high):.6f}",
        "verdict": e.verdict,
    }


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover  (exercised on real data)
    """Audit the newest WP4 price release and write ``reports/wp8/dividend_basis_audit.json``."""
    import argparse
    import json
    from pathlib import Path

    from aiquant.audit.universe_counts import _latest_common_version, _release_digest
    from aiquant.equity.corporate_actions import detect_splits, reconstruct_raw_close

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--normalized-root", type=Path, default=Path("data/normalized"))
    parser.add_argument("--out", type=Path, default=Path("reports/wp8/dividend_basis_audit.json"))
    args = parser.parse_args(argv)
    version = _latest_common_version(args.normalized_root)
    path, digest = _release_digest(args.normalized_root, "simfin_equity_bar", version)
    bars = pl.read_parquet(path)
    report = audit_dividend_basis(bars, reconstruct_raw_close(bars, detect_splits(bars)))
    doc = {
        "schema": "wp8_dividend_basis_audit_v1",
        "release": f"simfin_equity_bar@{version}",
        "sha256_simfin_equity_bar": digest,
        "n_securities_with_events": report.n_securities_with_events,
        "n_events": report.n_events,
        "counts": report.counts,
        "verdict": report.verdict,
        "n_securities_same_basis_only": report.n_securities_same_only,
        "n_securities_raw_basis_only": report.n_securities_raw_only,
        "neither_closer_to": report.neither_closer_to,
        "examples_same_basis": [_event_json(e) for e in report.examples_same_basis],
        "examples_neither": [_event_json(e) for e in report.examples_neither],
        "method": "specs: audit/dividend_basis.py module docstring (implied dividend interval from "
        "Close and Adj. Close, +-0.005 per price, exact interval arithmetic)",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
