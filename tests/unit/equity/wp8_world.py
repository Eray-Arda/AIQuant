"""Builders shared by the WP8 tests: fixture loading and fixture -> typed-input conversion.

The conversion goes through the PRODUCTION code wherever one exists: split evidence through
``corporate_actions.reconstruct_raw_close`` and identifier decisions through
``identifiers.build_identifier_map``. The module never reads an ``expected`` block.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any

import polars as pl
import yaml

from aiquant.equity.corporate_actions import (
    SPLIT_EVENT_SCHEMA,
    SplitDetection,
    SplitEvent,
    reconstruct_raw_close,
)
from aiquant.equity.identifiers import build_identifier_map
from aiquant.equity.security_types import (
    TYPE_ETF,
    TYPE_FUND,
    TYPE_PREFERRED,
    TYPE_UNRESOLVED,
)
from aiquant.equity.universe import (
    PriceEvidence,
    SecurityMonthInput,
    SessionQuote,
    decision_window,
    exact_decimal_from_float,
)

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "wp8"
DATA_START = date(2020, 11, 5)

TYPE_CODE = {
    "ordinary_common": None,
    "etf": TYPE_ETF,
    "preferred": TYPE_PREFERRED,
    "fund": TYPE_FUND,
    "unknown": TYPE_UNRESOLVED,
}


def load_fixture(name: str) -> dict[str, Any]:
    """Load one fixture YAML (safe subset; dates stay strings)."""
    loaded = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def frac(value: object) -> Fraction:
    """``Fraction`` of a decimal string, an integer or a ``{fraction: ...}`` mapping."""
    if isinstance(value, Mapping):
        return Fraction(str(value["fraction"]))
    return Fraction(str(value))


def d(text: str) -> date:
    return date.fromisoformat(text)


# --- split evidence through reconstruct_raw_close ----------------------------------------------
@dataclass(frozen=True)
class SplitSpec:
    effective_date: date | None
    factor: int
    status: str
    kind: str
    reason: str | None


def split_specs(raw: Sequence[Mapping[str, Any]]) -> list[SplitSpec]:
    out = []
    for e in raw:
        eff = e.get("effective_date")
        out.append(
            SplitSpec(
                d(eff) if eff is not None else None,
                int(e["factor"]),
                str(e["status"]),
                str(e["kind"]),
                e.get("reason"),
            )
        )
    return out


def build_split_events(simfin_id: int, specs: Sequence[SplitSpec]) -> tuple[SplitEvent, ...]:
    """SplitEvent objects: each accepted event's ``cum_factor_before`` is the product of its own
    factor, every later accepted dated factor and the undated post-export factor."""
    terminal = 1
    for s in specs:
        if s.status == "accepted" and s.effective_date is None:
            terminal *= s.factor
    dated = sorted(
        (s for s in specs if s.status == "accepted" and s.effective_date is not None),
        key=lambda s: s.effective_date or date.min,
    )
    cum_before: dict[int, int] = {}
    running = terminal
    for s in reversed(dated):
        running *= s.factor
        cum_before[id(s)] = running
    events: list[SplitEvent] = []
    for s in specs:
        accepted = s.status == "accepted"
        if accepted and s.effective_date is None:
            level: int | None = terminal
        elif accepted:
            level = cum_before[id(s)]
        else:
            level = None
        events.append(
            SplitEvent(
                simfin_id=simfin_id,
                ticker=None,
                detection_basis="fixture",
                event_kind=s.kind,
                status=s.status,
                unsupported_reason=None if accepted else s.reason,
                effective_date=s.effective_date,
                effective_date_basis="fixture",
                factor=s.factor,
                cum_factor_before=level,
                cum_factor_after=None,
                pre_run_rows=0,
                pre_run_start_date=None,
                pre_run_gcd=None,
                post_window_rows=0,
                post_window_gcd=None,
                post_window_non_divisible_rows=None,
                log10_p_chance_pre_run=None,
                p_effective_date_earlier=None,
                date_uncertainty_rows=None,
                uncertain_from_date=None,
                close_min_ratio_in_window=None,
                close_n_fold_step=None,
            )
        )
    return tuple(events)


@dataclass(frozen=True)
class PriceCase:
    key: str
    decision_date: date
    close: Fraction | None  # adjusted close of the decision session; None = zero-OHLC row
    specs: Sequence[SplitSpec]
    not_assessable: bool = False


def price_evidence_batch(cases: Sequence[PriceCase]) -> dict[str, PriceEvidence]:
    """Run the production ``reconstruct_raw_close`` on one decision-date row per case."""
    ids = {c.key: n + 1 for n, c in enumerate(cases)}
    rows = []
    objects: list[SplitEvent] = []
    assess = []
    for c in cases:
        usable = c.close is not None
        rows.append(
            {
                "SimFinId": ids[c.key],
                "Date": c.decision_date,
                "Close": float(c.close) if c.close is not None else 0.0,
                "quote_status": "ok" if usable else "missing",
                "missing_reason": None if usable else "no_trade",
                "missing_detail": None if usable else "zero_ohlc_zero_volume",
            }
        )
        objects.extend(build_split_events(ids[c.key], c.specs))
        assess.append(
            {
                "simfin_id": ids[c.key],
                "evidence_rows": 100,
                "assessable": not c.not_assessable,
                "n_accepted": sum(1 for s in c.specs if s.status == "accepted"),
                "n_unsupported": sum(1 for s in c.specs if s.status != "accepted"),
            }
        )
    bars = pl.DataFrame(
        rows,
        schema={
            "SimFinId": pl.Int64,
            "Date": pl.Date,
            "Close": pl.Float64,
            "quote_status": pl.Utf8,
            "missing_reason": pl.Utf8,
            "missing_detail": pl.Utf8,
        },
    )
    detection = SplitDetection(
        min_run=60,
        events=pl.DataFrame(schema=SPLIT_EVENT_SCHEMA),
        assessment=pl.DataFrame(
            assess,
            schema={
                "simfin_id": pl.Int64,
                "evidence_rows": pl.Int64,
                "assessable": pl.Boolean,
                "n_accepted": pl.Int64,
                "n_unsupported": pl.Int64,
            },
        ),
        event_objects=tuple(objects),
    )
    result = reconstruct_raw_close(bars, detection)
    by_id = {int(r["simfin_id"]): r for r in result.iter_rows(named=True)}
    out: dict[str, PriceEvidence] = {}
    for c in cases:
        r = by_id[ids[c.key]]
        status = str(r["raw_close_status"])
        factor = r["cumulative_split_factor"]
        out[c.key] = PriceEvidence(
            close_usd=exact_decimal_from_float(float(c.close)) if c.close is not None else None,
            cumulative_factor=int(factor) if status == "ok" and factor is not None else None,
            raw_close_status=status,
            missing_reason=r["raw_close_missing_reason"],
            missing_detail=r["raw_close_missing_detail"],
        )
    return out


# --- identifier decisions through build_identifier_map ------------------------------------------
def _relation(pair: Mapping[str, Any], min_common: int = 60) -> str:
    common = int(pair["common_usable_dates"])
    if common == 0:
        return "no_common_dates"
    if not pair["ohlc_identical_on_all_common_dates"]:
        return "distinct_security"
    return "alias" if common >= min_common else "insufficient_common_dates"


def identifier_exclusions(
    attrs: Mapping[str, Mapping[str, Any]], pairs: Sequence[Mapping[str, Any]]
) -> dict[str, str | None]:
    """Primary identifier exclusion of every id in ``attrs`` from the production WP4 map.

    The fixture gives the pair evidence directly (counts of common dates and whether OHLC is
    identical on all of them); the four-way relation of ``specs/wp4_design.md`` 4.5 is derived
    from it and ``build_identifier_map`` applies the rest (primary of an alias set, multi-class,
    shared ISIN, overlap of observation intervals).
    """
    ids = sorted(attrs)
    num = {i: n + 1 for n, i in enumerate(ids)}
    companies = pl.DataFrame(
        {
            "SimFinId": [num[i] for i in ids],
            "Ticker": list(ids),
            "Company Name": list(ids),
            "CIK": [attrs[i]["cik"] for i in ids],
            "ISIN": [attrs[i]["isin"] for i in ids],
        },
        schema={
            "SimFinId": pl.Int64,
            "Ticker": pl.Utf8,
            "Company Name": pl.Utf8,
            "CIK": pl.Int64,
            "ISIN": pl.Utf8,
        },
    )
    bar_rows = []
    for i in ids:
        first = d(attrs[i].get("first") or attrs[i]["first_quote"])
        last = d(attrs[i].get("last") or attrs[i]["last_quote"])
        n_rows = int(attrs[i]["price_rows"])
        # only the span and the row count matter to the map; the extra rows repeat the first date
        dates = [first, last] + [first] * max(0, n_rows - 2)
        bar_rows.extend({"SimFinId": num[i], "Date": x, "quote_status": "ok"} for x in dates)
    bars = pl.DataFrame(
        bar_rows, schema={"SimFinId": pl.Int64, "Date": pl.Date, "quote_status": pl.Utf8}
    )
    evidence = pl.DataFrame(
        [
            {
                "cik": int(p["cik"]),
                "simfin_id_a": min(num[p["a"]], num[p["b"]]),
                "ticker_a": "",
                "simfin_id_b": max(num[p["a"]], num[p["b"]]),
                "ticker_b": "",
                "common_dates": int(p["common_usable_dates"]),
                "equal_close_dates": 0,
                "equal_ohlc_dates": 0,
                "relation": _relation(p),
            }
            for p in pairs
        ],
        schema={
            "cik": pl.Int64,
            "simfin_id_a": pl.Int64,
            "ticker_a": pl.Utf8,
            "simfin_id_b": pl.Int64,
            "ticker_b": pl.Utf8,
            "common_dates": pl.Int64,
            "equal_close_dates": pl.Int64,
            "equal_ohlc_dates": pl.Int64,
            "relation": pl.Utf8,
        },
    )
    spans = pl.DataFrame(
        schema={
            "SimFinId": pl.Int64,
            "first_report_date": pl.Date,
            "last_report_date": pl.Date,
        }
    )
    id_map = build_identifier_map(
        companies,
        bars,
        spans,
        evidence,
        export_last_date=date(2025, 10, 9),
        export_first_date=DATA_START,
    )
    by_num = {int(r["simfin_id"]): r["exclusion_reason"] for r in id_map.iter_rows(named=True)}
    return {i: by_num[num[i]] for i in ids}


# --- group definitions (fixtures 05 and 06) -> month inputs ------------------------------------
def _regime_value(regimes: Sequence[Mapping[str, Any]], session: date, key: str) -> Any:
    value: Any = None
    for regime in regimes:
        start = regime["from"]
        if start is None or d(start) <= session:
            value = regime[key]
    return value


def member_series(
    group: Mapping[str, Any], member_index: int, session: date
) -> tuple[Fraction, int]:
    """Close (exact) and volume of the ``member_index``-th (1-based) member on ``session``."""
    rule = group.get("per_id_rule")
    if rule is not None:
        n = member_index
        close = Fraction(int(rule["close_base_usd"]) + n % int(rule["close_mod"]))
        volume = int(rule["volume_base"]) + int(rule["volume_step"]) * n
        return close, volume
    close = frac(_regime_value(group["close_regimes"], session, "close"))
    volume = int(_regime_value(group["volume_regimes"], session, "volume"))
    return close, volume


def group_quotes(
    group: Mapping[str, Any], member_index: int, sessions: Sequence[date]
) -> tuple[SessionQuote | None, ...]:
    first = d(group["first_quote"]) if group.get("first_quote") else None
    last = d(group["last_quote"]) if group.get("last_quote") else None
    zero = {d(z["session"]): int(z["volume"]) for z in group.get("zero_ohlc_rows", [])}
    out: list[SessionQuote | None] = []
    for s in sessions:
        if (first is not None and s < first) or (last is not None and s > last):
            out.append(None)
        elif s in zero:
            volume = zero[s]
            out.append(
                SessionQuote(
                    None,
                    volume,
                    "no_trade" if volume == 0 else "unknown",
                    "zero_ohlc_zero_volume" if volume == 0 else "zero_ohlc_with_positive_volume",
                )
            )
        else:
            close, volume = member_series(group, member_index, s)
            out.append(SessionQuote(close, volume))
    return tuple(out)


def month_inputs(
    groups: Sequence[Mapping[str, Any]],
    decision_date: date,
    identifier_status: Mapping[str, str | None],
    only: set[str] | None = None,
) -> list[SecurityMonthInput]:
    """One ``SecurityMonthInput`` per member of every group at ``decision_date``."""
    sessions = decision_window(decision_date)
    rows: list[tuple[str, Mapping[str, Any], int]] = []
    for g in groups:
        for n, member in enumerate(g["members"], start=1):
            if only is None or member in only:
                rows.append((member, g, n))
    cases = []
    quotes: dict[str, tuple[SessionQuote | None, ...]] = {}
    for member, g, n in rows:
        quotes[member] = group_quotes(g, n, sessions)
        last = quotes[member][-1]
        close = last.close_usd if last is not None else None
        # decision-session close as the vendor float, converted back to its decimal string
        cases.append(
            PriceCase(
                member,
                decision_date,
                close,
                split_specs(g.get("events", [])),
                bool(g.get("splits_not_assessable", False)),
            )
        )
    evidence = price_evidence_batch([c for c in cases if c.close is not None])
    out = []
    for member, g, _n in rows:
        window = quotes[member]
        first_quote = d(g["first_quote"]) if g.get("first_quote") else DATA_START
        price = evidence.get(member)
        out.append(
            SecurityMonthInput(
                security_id=member,
                type_exclusion=TYPE_CODE[g.get("security_type", "ordinary_common")],
                identifier_exclusion=identifier_status.get(member),
                financial_class=(g.get("financial_class_by_id") or {}).get(member),
                window=window,
                first_row_session=first_quote,
                price=price,
            )
        )
    return out
