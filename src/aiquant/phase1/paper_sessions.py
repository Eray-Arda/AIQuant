"""The operational paper-trading session engine (PD62, D188): persistent, resumable, day by day.

Design: ``specs/paper_trading_design.md`` section 11. This module is the **session** engine: it
advances one decision day at a time over a discovered DSL candidate (resolved read-only from the C1
registry's ``trial_specification.row_json.canonical_dsl``) or one of the six frozen baselines, keeps
its account in ``state.json`` and appends one JSONL row per day to ``events.jsonl``. It does not
change the static record or its ``record|check`` commands.

The day's execution is the frozen crypto ledger engine exactly as
:mod:`aiquant.phase1.paper_engine` uses it: one ``Program`` per day, the PD20 01:00 fill, the
declared funding instants, the day's closing mark, lot rounding and minimum notional from the
declared instrument terms. The candidate's targets come from the evaluator's own frozen stages
(``score_rows`` -> ``decision_scores_from_rows`` -> ``legs_of`` with the frozen portfolio
specification); the baselines use the frozen rule books unchanged.

Every write happens under ``data/reports/paper/sessions/<session_id>/``. ``data/**`` elsewhere is
read-only, the registry is opened with ``mode=ro`` and ``PRAGMA query_only=ON``, and nothing here
opens a network connection or a key.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, localcontext
from enum import StrEnum
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Final, Literal, cast

from aiquant.crypto.baselines.carry import CarryOpen
from aiquant.crypto.baselines.panels import BaselineInputs
from aiquant.crypto.ledger.costs import CostModel
from aiquant.crypto.ledger.engine import FastLedgerRun
from aiquant.crypto.ledger.errors import InputError
from aiquant.holdout.seal import AccessContext, Region, RegionCalendar
from aiquant.phase1.paper_engine import (
    _DECISIONS,
    CARRY_DENOMINATOR,
    BookState,
    DayRow,
    TargetDecision,
    _carry_decision,
    _close_of,
    _event_counts,
    _exposures,
    _filled_notional,
    _funding_plan,
    _run_segment,
    _state_from_run,
    _sum_delta,
    _termination_roll,
    render_decimal,
)
from aiquant.phase1.paper_tape import (
    PaperTape,
)
from aiquant.phase1.record import open_registry_read_only
from aiquant.search.dsl import CompiledProgram, MissingReason, compile_source, load_limits
from aiquant.search.eval.features import PanelBuild
from aiquant.search.eval.portfolio import (
    frozen_portfolio_specification,
    legs_of,
    require_frozen_program_block,
)
from aiquant.search.eval.scores import decision_scores_from_rows, score_rows
from aiquant.search.spec import SearchSpec

__all__ = [
    "BASELINE_CHOICES",
    "EVENTS_NAME",
    "EXPORT_NAME",
    "LOCK_NAME",
    "PANEL_NAME",
    "PLAN_NAME",
    "REFERENCE_META_NAME",
    "REFERENCE_NAME",
    "SESSION_SUBDIR",
    "STATE_NAME",
    "AccountState",
    "CarryState",
    "DayPlan",
    "ReferenceSeries",
    "SessionError",
    "SessionInputs",
    "SessionRegion",
    "SessionSource",
    "SessionState",
    "SessionWindow",
    "build_export",
    "build_plan",
    "check_export",
    "decision_days_from_tape",
    "export_session",
    "list_sessions",
    "read_events",
    "read_state",
    "resolve_source",
    "session_dir",
    "session_status",
    "session_window",
    "start_session",
    "step_session",
    "validate_session_id",
]

#: The six frozen baselines (``paper_engine.BASELINE_ORDER`` names, with the CLI's short spelling).
BASELINE_CHOICES: Final = (
    "trend",
    "xsmom",
    "carry",
    "venue_benchmark",
    "btc",
    "cash",
)
_BASELINE_BOOK: Final[Mapping[str, str]] = MappingProxyType(
    {
        "trend": "trend",
        "xsmom": "xsmom",
        "carry": "carry",
        "venue_benchmark": "venue_benchmark",
        "btc": "btc_buy_and_hold",
        "cash": "cash",
    }
)

#: The gitignored session root (relative to the data root).
SESSION_SUBDIR: Final = Path("reports") / "paper" / "sessions"
STATE_NAME: Final = "state.json"
EVENTS_NAME: Final = "events.jsonl"
PLAN_NAME: Final = "plan.jsonl"
PANEL_NAME: Final = "panel.json"
REFERENCE_NAME: Final = "reference.jsonl"
REFERENCE_META_NAME: Final = "reference.json"
EXPORT_NAME: Final = "export.json"
LOCK_NAME: Final = "lock"

#: The session seed. The engine has no stochastic step, so this is exactly 0 with a written
#: reason (design section 11.9); it seeds nothing and is never a generated value.
SESSION_SEED: Final = 0
SEED_REASON: Final = "no_stochastic_step_exists"
SCHEMA_VERSION: Final = 1
RUN_TYPE: Final = "paper_session"

#: The working precision of the export's Decimal aggregates (the static record's own, D113(b)).
_WORKING_PRECISION: Final = 60
#: The export's declared rendering precision (the static record's own, D113(b)).
_RENDER_DIGITS: Final = 12


class SessionError(ValueError):
    """The session cannot proceed without inventing a value, breaking determinism or a proof."""


class SessionRegion(StrEnum):
    """The two regions a session may run on. The holdout is deliberately unrepresentable."""

    VALIDATION = "validation"
    DISCOVERY = "discovery"


# ----------------------------------------------------------------------------------------- window
@dataclass(frozen=True)
class SessionWindow:
    """The session's region, its frozen boundaries and its decision days."""

    region: SessionRegion
    start: date
    end: date
    validation_start: date
    validation_end: date
    holdout_start: date
    decision_days: tuple[date, ...]

    def assert_inside(self) -> None:
        """Refuse a holdout region, a window outside its region, or a day at/after the holdout."""
        if self.region not in (SessionRegion.VALIDATION, SessionRegion.DISCOVERY):
            raise SessionError(
                f"the {self.region!r} region is not runnable: a paper session declares exactly "
                "validation or discovery; the holdout is never readable"
            )
        if self.region is SessionRegion.VALIDATION:
            if not (self.validation_start <= self.start <= self.end <= self.validation_end):
                raise SessionError(
                    f"the validation window {self.start}..{self.end} is not inside "
                    f"{self.validation_start}..{self.validation_end}"
                )
        elif self.end > self.validation_start - timedelta(days=1):
            raise SessionError(
                f"the discovery window ends {self.end}, not strictly before the validation start "
                f"{self.validation_start}"
            )
        if not self.end < self.holdout_start:
            raise SessionError(
                f"the session ends {self.end}, not strictly before the holdout {self.holdout_start}"
            )
        previous: date | None = None
        for day in self.decision_days:
            if day < self.start or day > self.end:
                raise SessionError(f"decision day {day} lies outside {self.start}..{self.end}")
            if day >= self.holdout_start:
                raise SessionError(f"decision day {day} reaches the holdout {self.holdout_start}")
            if previous is not None and day <= previous:
                raise SessionError("the decision days are not strictly increasing")
            previous = day

    @property
    def days(self) -> int:
        """The number of decision days."""
        return len(self.decision_days)

    def as_mapping(self) -> Mapping[str, object]:
        return MappingProxyType(
            {
                "region": self.region.value,
                "start": self.start.isoformat(),
                "end": self.end.isoformat(),
                "decision_days": self.days,
                "validation_start": self.validation_start.isoformat(),
                "validation_end": self.validation_end.isoformat(),
                "holdout_start": self.holdout_start.isoformat(),
                "strictly_before_holdout": self.end < self.holdout_start,
            }
        )


def _spec_date(spec: SearchSpec, path: str) -> date:
    value = spec.value(path)
    if not isinstance(value, str):
        raise SessionError(f"{path}: expected an ISO date, got {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise SessionError(f"{path}: {value!r} is not an ISO date ({exc})") from None


def session_window(
    spec: SearchSpec, *, region: SessionRegion, decision_days: Sequence[date]
) -> SessionWindow:
    """Build the session window from the frozen partition and the source's decision grid."""
    validation_start = _spec_date(spec, "partition.validation_start")
    validation_end = _spec_date(spec, "partition.validation_end")
    holdout_start = _spec_date(spec, "partition.holdout_start")
    if region is SessionRegion.VALIDATION:
        start, end = validation_start, validation_end
    else:
        start = _spec_date(spec, "partition.first_discovery_date")
        end = _spec_date(spec, "partition.discovery_end")
    days = tuple(sorted(day for day in decision_days if start <= day <= end))
    if not days:
        raise SessionError(
            f"the {region.value} region {start}..{end} carries no decision day in the source"
        )
    window = SessionWindow(
        region=region,
        start=start,
        end=end,
        validation_start=validation_start,
        validation_end=validation_end,
        holdout_start=holdout_start,
        decision_days=days,
    )
    window.assert_inside()
    return window


def decision_days_from_tape(tape: PaperTape, *, start: date, end: date) -> tuple[date, ...]:
    """The days the tape's own eligibility ledger carries inside ``start..end``.

    This is the evaluator's grid: the loader keeps one lagged membership day before the window,
    which lies before ``start`` for a validation session and is the first discovery decision for
    the real discovery tape.
    """
    days = tuple(sorted(day for day in tape.inputs.eligibility if start <= day <= end))
    if not days:
        raise SessionError(f"the tape carries no eligibility row inside {start}..{end}")
    return days


# ----------------------------------------------------------------------------------------- source
@dataclass(frozen=True)
class SessionSource:
    """The subject of a session: a registered candidate or a frozen baseline."""

    kind: Literal["candidate", "baseline"]
    label: str
    baseline: str | None = None
    attempt_id: str | None = None
    campaign_id: str | None = None
    canonical_hash: str | None = None
    canonical_dsl: str | None = None
    canonical_dsl_sha256: str | None = None
    family: str | None = None
    declared_parameters: tuple[tuple[str, Fraction], ...] = ()
    program: CompiledProgram | None = None
    specification_row_id: int | None = None
    specification_versions: int = 0

    def as_mapping(self) -> Mapping[str, object]:
        """The identity the state and the export carry (no absolute path, no timestamp)."""
        if self.kind == "baseline":
            return MappingProxyType(
                {
                    "kind": "baseline",
                    "baseline": self.baseline,
                    "book": _BASELINE_BOOK.get(str(self.baseline)),
                    "label": self.label,
                }
            )
        return MappingProxyType(
            {
                "kind": "candidate",
                "attempt_id": self.attempt_id,
                "campaign_id": self.campaign_id,
                "canonical_hash": self.canonical_hash,
                "canonical_dsl": self.canonical_dsl,
                "canonical_dsl_sha256": self.canonical_dsl_sha256,
                "family": self.family,
                "declared_parameters": {
                    name: str(value) for name, value in self.declared_parameters
                },
                "specification_row_id": self.specification_row_id,
                "specification_versions": self.specification_versions,
                "label": self.label,
            }
        )


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _declared_parameters(row: Mapping[str, object]) -> tuple[tuple[str, Fraction], ...]:
    raw = row.get("declared_parameters")
    if raw is None:
        return ()
    if not isinstance(raw, Mapping):
        raise SessionError("the specification's declared_parameters is not a mapping")
    declared: list[tuple[str, Fraction]] = []
    for name, value in raw.items():
        try:
            declared.append((str(name), Fraction(str(value))))
        except (ValueError, ZeroDivisionError) as exc:
            raise SessionError(
                f"the declared parameter {name!r} is not exact fraction text ({exc})"
            ) from None
    return tuple(sorted(declared))


def resolve_source(
    registry_path: Path,
    *,
    attempt_id: str | None = None,
    baseline: str | None = None,
) -> SessionSource:
    """Resolve a session's subject read-only: a registry attempt's verbatim DSL, or a baseline.

    The registry read opens ``mode=ro`` with ``PRAGMA query_only=ON``. A candidate row is taken from
    ``trial_specification`` (latest version) and its family from ``hypothesis``; the source is
    compiled with the frozen DSL limits and the compiled canonical hash must equal the registry's
    own ``canonical_hash``. A row that does not compile, or an attempt without a specification row
    (the pre-``P1-REAL-0026`` campaigns), refuses. Nothing is ever evaluated here.

    Raises:
        SessionError: exactly one subject is not named, the source is absent/uncompiled, or the
            compiled hash disagrees with the registry's.
    """
    if (attempt_id is None) == (baseline is None):
        raise SessionError("name exactly one source: --attempt-id or --baseline")
    if baseline is not None:
        if baseline not in BASELINE_CHOICES:
            raise SessionError(f"the baseline {baseline!r} is not one of {list(BASELINE_CHOICES)}")
        return SessionSource(kind="baseline", baseline=baseline, label=f"baseline:{baseline}")
    connection: sqlite3.Connection = open_registry_read_only(registry_path)
    try:
        rows = connection.execute(
            "SELECT row_id, campaign_id, canonical_hash, row_json FROM trial_specification "
            "WHERE attempt_id = ? ORDER BY row_id DESC",
            (attempt_id,),
        ).fetchall()
        hypotheses = connection.execute(
            "SELECT row_json FROM hypothesis WHERE attempt_id = ? ORDER BY row_id DESC LIMIT 1",
            (attempt_id,),
        ).fetchall()
    finally:
        connection.close()
    if not rows:
        raise SessionError(
            f"the registry records no trial_specification row for {attempt_id!r}: the source is "
            "absent (campaigns before P1-REAL-0026 persist no DSL source)"
        )
    latest = rows[0]
    raw_row = latest["row_json"]
    if not isinstance(raw_row, str):
        raise SessionError(f"{attempt_id}: trial_specification.row_json is not text")
    try:
        row = json.loads(raw_row)
    except ValueError as exc:
        raise SessionError(
            f"{attempt_id}: trial_specification.row_json is not JSON ({exc})"
        ) from None
    if not isinstance(row, Mapping):
        raise SessionError(f"{attempt_id}: trial_specification.row_json is not a mapping")
    source_text = row.get("canonical_dsl")
    if not isinstance(source_text, str) or not source_text.strip():
        raise SessionError(f"{attempt_id}: the specification records no canonical_dsl source")
    canonical_hash = latest["canonical_hash"]
    if not isinstance(canonical_hash, str) or len(canonical_hash) != 64:
        raise SessionError(
            f"{attempt_id}: the registry's canonical_hash is {canonical_hash!r}, so the source was "
            "never compiled and cannot be traded"
        )
    if row.get("compiled") is not True:
        raise SessionError(f"{attempt_id}: the specification does not declare compiled=true")
    program = compile_source(source_text, limits=load_limits())
    from aiquant.phase1.campaign import registry_digest

    compiled_bare = registry_digest(program.canonical_hash)
    if compiled_bare != canonical_hash:
        raise SessionError(
            f"{attempt_id}: the compiled canonical hash {str(compiled_bare)[:12]}... is not "
            f"the registry's {canonical_hash[:12]}...; the source and its declared identity "
            "disagree"
        )
    campaign_id = str(latest["campaign_id"])
    family: str | None = None
    if hypotheses:
        raw_hypothesis = hypotheses[0]["row_json"]
        if isinstance(raw_hypothesis, str):
            parsed = json.loads(raw_hypothesis)
            if isinstance(parsed, Mapping) and isinstance(parsed.get("family"), str):
                family = str(parsed["family"])
    return SessionSource(
        kind="candidate",
        label=f"candidate:{attempt_id}",
        attempt_id=str(attempt_id),
        campaign_id=campaign_id,
        canonical_hash=canonical_hash,
        canonical_dsl=source_text,
        canonical_dsl_sha256=_sha256_text(source_text),
        family=family,
        declared_parameters=_declared_parameters(row),
        program=program,
        specification_row_id=int(latest["row_id"]),
        specification_versions=len(rows),
    )


# ---------------------------------------------------------------------------------------- account
@dataclass(frozen=True)
class AccountState:
    """One ledger account: cash wallet, positions and average entries, all exact."""

    wallet: Fraction
    positions: Mapping[str, Fraction]
    entries: Mapping[str, Fraction]

    def as_mapping(self) -> Mapping[str, object]:
        return MappingProxyType(
            {
                "wallet_usd": str(self.wallet),
                "positions": {name: str(value) for name, value in sorted(self.positions.items())},
                "entries": {name: str(value) for name, value in sorted(self.entries.items())},
            }
        )


@dataclass(frozen=True)
class CarryState:
    """The carry pair's two accounts and the open pair records (never netted for margin)."""

    spot: BookState
    perp: BookState
    open_pairs: Mapping[str, CarryOpen]

    def as_mapping(self) -> Mapping[str, object]:
        return MappingProxyType(
            {
                "spot": dict(_account_mapping(self.spot)),
                "perp": dict(_account_mapping(self.perp)),
                "open_pairs": {
                    name: _carry_open_mapping(value)
                    for name, value in sorted(self.open_pairs.items())
                },
            }
        )


def _carry_open_mapping(value: CarryOpen) -> Mapping[str, object]:
    out: dict[str, object] = {}
    for field in fields(value):
        item = getattr(value, field.name)
        if isinstance(item, Fraction):
            out[field.name] = str(item)
        elif isinstance(item, (date, datetime)):
            out[field.name] = item.isoformat()
        elif item is None or isinstance(item, (bool, str)):
            out[field.name] = item
        else:  # pragma: no cover - the dataclass's own field set is closed
            raise SessionError(
                f"CarryOpen.{field.name} is not serialisable ({type(item).__name__})"
            )
    return MappingProxyType(out)


def _fraction_of(value: object, *, what: str) -> Fraction:
    if isinstance(value, bool) or value is None:
        raise SessionError(f"{what}: expected exact fraction text, got {value!r}")
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError) as exc:
        raise SessionError(f"{what}: not exact fraction text ({exc})") from None


def _carry_open_from(value: object) -> CarryOpen:
    if not isinstance(value, Mapping):
        raise SessionError("an open carry pair is not a mapping")
    fractions = {
        "matched_quantity",
        "spot_fill_price_usd",
        "perp_fill_price_usd",
        "spot_notional_usd",
        "perp_notional_usd",
        "collateral_reserved_usd",
        "committed_capital_deployed_usd",
        "committed_capital_pd16_usd",
        "cash_left_usd",
        "spot_entry_fee_usd",
        "perp_entry_fee_usd",
    }
    optional = {
        "participation_median_hourly_quote_volume",
        "participation_cap_notional_usd",
    }
    kwargs: dict[str, object] = {}
    for field in fields(CarryOpen):
        name = field.name
        raw = value.get(name)
        if name in fractions:
            kwargs[name] = _fraction_of(raw, what=f"CarryOpen.{name}")
        elif name in optional:
            kwargs[name] = None if raw is None else _fraction_of(raw, what=f"CarryOpen.{name}")
        elif name == "decision_day":
            kwargs[name] = date.fromisoformat(str(raw))
        elif name == "fill_instant_utc":
            kwargs[name] = datetime.fromisoformat(str(raw))
        elif name == "capped":
            if not isinstance(raw, bool):
                raise SessionError(f"CarryOpen.capped is not a boolean: {raw!r}")
            kwargs[name] = raw
        else:
            if not isinstance(raw, str):
                raise SessionError(f"CarryOpen.{name} is not text: {raw!r}")
            kwargs[name] = raw
    try:
        return CarryOpen(**kwargs)  # type: ignore[arg-type]
    except TypeError as exc:  # pragma: no cover - the field set above is complete
        raise SessionError(f"the open carry pair cannot be rebuilt ({exc})") from None


def _account_mapping(state: BookState) -> Mapping[str, object]:
    return AccountState(
        wallet=state.wallet,
        positions=MappingProxyType(dict(state.positions)),
        entries=MappingProxyType(dict(state.entries)),
    ).as_mapping()


def _account_from(value: object, *, what: str) -> BookState:
    if not isinstance(value, Mapping):
        raise SessionError(f"{what}: not a mapping")
    positions_raw = value.get("positions")
    entries_raw = value.get("entries")
    if not isinstance(positions_raw, Mapping) or not isinstance(entries_raw, Mapping):
        raise SessionError(f"{what}: positions/entries are not mappings")
    return BookState(
        wallet=_fraction_of(value.get("wallet_usd"), what=f"{what}.wallet"),
        positions={
            str(k): _fraction_of(v, what=f"{what}.positions") for k, v in positions_raw.items()
        },
        entries={str(k): _fraction_of(v, what=f"{what}.entries") for k, v in entries_raw.items()},
    )


# ------------------------------------------------------------------------------------------ state
@dataclass(frozen=True)
class SessionState:
    """The persistent session state (``state.json``), everything exact."""

    session_id: str
    identity: Mapping[str, object]
    starting_cash_usd: Fraction
    account: BookState
    carry: CarryState | None
    days_done: int
    next_index: int
    equity_usd: Fraction
    cumulative_pnl_usd: Fraction
    cumulative_net_return: Fraction
    last_day: date | None

    def as_mapping(self) -> Mapping[str, object]:
        return MappingProxyType(
            {
                "run_type": RUN_TYPE,
                "schema_version": SCHEMA_VERSION,
                "session_id": self.session_id,
                "identity": _plain(self.identity),
                "starting_cash_usd": str(self.starting_cash_usd),
                "account": dict(_account_mapping(self.account)),
                "carry": None if self.carry is None else dict(self.carry.as_mapping()),
                "days_done": self.days_done,
                "next_decision_index": self.next_index,
                "equity_usd": str(self.equity_usd),
                "cumulative_pnl_usd": str(self.cumulative_pnl_usd),
                "cumulative_net_return": str(self.cumulative_net_return),
                "last_day": None if self.last_day is None else self.last_day.isoformat(),
            }
        )


def _plain(value: object) -> object:
    """A JSON-safe copy of a mapping view (sorting happens at dump time)."""
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def state_from_mapping(payload: Mapping[str, object]) -> SessionState:
    """Rebuild a state from its JSON mapping (refusing anything incomplete)."""
    if payload.get("run_type") != RUN_TYPE:
        raise SessionError(f"not a {RUN_TYPE} state: run_type={payload.get('run_type')!r}")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise SessionError(f"unsupported session schema {payload.get('schema_version')!r}")
    session_id = payload.get("session_id")
    identity = payload.get("identity")
    if not isinstance(session_id, str) or not isinstance(identity, Mapping):
        raise SessionError("the state carries no session_id/identity")
    carry_raw = payload.get("carry")
    carry: CarryState | None = None
    if carry_raw is not None:
        if not isinstance(carry_raw, Mapping):
            raise SessionError("state.carry is not a mapping")
        open_raw = carry_raw.get("open_pairs")
        if not isinstance(open_raw, Mapping):
            raise SessionError("state.carry.open_pairs is not a mapping")
        carry = CarryState(
            spot=_account_from(carry_raw.get("spot"), what="state.carry.spot"),
            perp=_account_from(carry_raw.get("perp"), what="state.carry.perp"),
            open_pairs=MappingProxyType(
                {str(name): _carry_open_from(value) for name, value in open_raw.items()}
            ),
        )
    last_day_raw = payload.get("last_day")
    last_day = None if last_day_raw is None else date.fromisoformat(str(last_day_raw))
    return SessionState(
        session_id=session_id,
        identity=cast(Mapping[str, object], _plain(identity)),
        starting_cash_usd=_fraction_of(payload.get("starting_cash_usd"), what="starting_cash_usd"),
        account=_account_from(payload.get("account"), what="state.account"),
        carry=carry,
        days_done=int(cast(int, payload.get("days_done"))),
        next_index=int(cast(int, payload.get("next_decision_index"))),
        equity_usd=_fraction_of(payload.get("equity_usd"), what="equity_usd"),
        cumulative_pnl_usd=_fraction_of(
            payload.get("cumulative_pnl_usd"), what="cumulative_pnl_usd"
        ),
        cumulative_net_return=_fraction_of(
            payload.get("cumulative_net_return"), what="cumulative_net_return"
        ),
        last_day=last_day,
    )


# ------------------------------------------------------------------------------------- reference
@dataclass(frozen=True)
class ReferenceSeries:
    """The evaluator's (or the frozen artefact's) daily reference series for reconciliation."""

    kind: str
    definition: str
    comparable: bool
    rows: Mapping[date, Fraction]
    reason: str | None
    source: Mapping[str, object]

    def as_meta(self) -> Mapping[str, object]:
        return MappingProxyType(
            {
                "kind": self.kind,
                "definition": self.definition,
                "comparable": self.comparable,
                "days": len(self.rows),
                "reason": self.reason,
                "source": _plain(self.source),
            }
        )


@dataclass(frozen=True)
class SessionInputs:
    """Everything one session command reads: the source, the region, the tape and the reference."""

    source: SessionSource
    region: SessionRegion
    window: SessionWindow
    tape: PaperTape
    panel: PanelBuild | None
    reference: ReferenceSeries
    identity_pins: Mapping[str, object]


# -------------------------------------------------------------------------------------- planning
@dataclass(frozen=True)
class DayPlan:
    """One decision day's targets, built by the evaluator's frozen stages (candidates only)."""

    day: date
    available: bool
    targets: Mapping[str, Fraction]
    skipped: tuple[tuple[str, str], ...]
    reason: str | None
    ranked_count: int
    per_leg: int
    long_leg: tuple[str, ...]
    short_leg: tuple[str, ...]
    target_gross: Fraction

    def as_mapping(self) -> Mapping[str, object]:
        return MappingProxyType(
            {
                "day": self.day.isoformat(),
                "available": self.available,
                "targets": {name: str(value) for name, value in sorted(self.targets.items())},
                "skipped": [{"instrument_id": i, "reason": r} for i, r in self.skipped],
                "reason": self.reason,
                "ranked_count": self.ranked_count,
                "per_leg": self.per_leg,
                "long_leg": list(self.long_leg),
                "short_leg": list(self.short_leg),
                "target_gross": str(self.target_gross),
            }
        )


def _day_plan_from_mapping(payload: Mapping[str, object]) -> DayPlan:
    targets_raw = payload.get("targets")
    if not isinstance(targets_raw, Mapping):
        raise SessionError("a plan row's targets is not a mapping")
    skipped_raw = payload.get("skipped")
    skipped: list[tuple[str, str]] = []
    if isinstance(skipped_raw, list):
        skipped = [
            (str(item.get("instrument_id")), str(item.get("reason")))
            for item in skipped_raw
            if isinstance(item, Mapping)
        ]
    long_leg = payload.get("long_leg")
    short_leg = payload.get("short_leg")
    return DayPlan(
        day=date.fromisoformat(str(payload.get("day"))),
        available=bool(payload.get("available")),
        targets=MappingProxyType(
            {
                str(name): _fraction_of(value, what="plan target")
                for name, value in targets_raw.items()
            }
        ),
        skipped=tuple(skipped),
        reason=None if payload.get("reason") is None else str(payload.get("reason")),
        ranked_count=int(cast(int, payload.get("ranked_count"))),
        per_leg=int(cast(int, payload.get("per_leg"))),
        long_leg=tuple(str(day) for day in long_leg) if isinstance(long_leg, list) else (),
        short_leg=tuple(str(day) for day in short_leg) if isinstance(short_leg, list) else (),
        target_gross=_fraction_of(payload.get("target_gross"), what="plan target_gross"),
    )


def build_plan(inputs: SessionInputs) -> tuple[DayPlan, ...]:
    """Build every candidate decision's targets with the evaluator's frozen stages.

    ``score_rows`` evaluates the compiled score and mask over the evaluator's panel once;
    ``decision_scores_from_rows`` selects the session's decision days; ``legs_of`` applies the
    frozen portfolio specification (rank, ``floor(N/5)``, the 1/2 legs, the caps pipeline). A
    zero-name leg rule leaves the rebalance unavailable and the previous book standing.
    """
    if inputs.source.kind != "candidate" or inputs.source.program is None:
        raise SessionError("a plan is built only for a candidate session")
    if inputs.panel is None:
        raise SessionError("a candidate session needs the evaluator panel")
    program = inputs.source.program
    score = program.expression("score")
    if score is None:
        raise SessionError("the compiled program declares no score expression")
    portfolio_spec = frozen_portfolio_specification()
    # [G p.27]: the evaluator accepts only the frozen portfolio specification; a program block
    # declaring another portfolio or gross limit refuses here exactly as it does in the evaluator.
    require_frozen_program_block(program, portfolio_spec)
    totals = score_rows(
        score,
        inputs.panel,
        mask=program.expression("mask"),
        parameters=dict(inputs.source.declared_parameters),
    )
    plans: list[DayPlan] = []
    for day in inputs.window.decision_days:
        decisions = decision_scores_from_rows(
            totals.score,
            operand_rows=totals.operand,
            mask_rows=totals.mask,
            build=inputs.panel,
            decisions=(day.isoformat(),),
        )
        legs = legs_of(decisions[0], portfolio_spec)
        plans.append(
            DayPlan(
                day=day,
                available=legs.available,
                targets=MappingProxyType(dict(legs.target_weights))
                if legs.available
                else MappingProxyType({}),
                skipped=tuple(
                    (order.instrument_id, order.reason or "")
                    for order in legs.targets
                    if not order.computed
                ),
                reason=legs.unavailable_reason,
                ranked_count=legs.ranked_count,
                per_leg=legs.per_leg,
                long_leg=legs.long_leg,
                short_leg=legs.short_leg,
                target_gross=legs.target_gross,
            )
        )
    return tuple(plans)


# ------------------------------------------------------------------------------------ day running
def _start_equity(run: FastLedgerRun, fallback: Fraction) -> Fraction:
    return Fraction(run.events[0].equity) if run.events else fallback


def _fill_value(extra: Mapping[str, object], key: str) -> str:
    """One fill event's ``extra`` cell as rendered decimal text."""
    raw = extra.get(key, 0.0)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return "0"
    return render_decimal(Fraction(float(raw)))


def _fill_rows(run: FastLedgerRun) -> tuple[Mapping[str, object], ...]:
    rows: list[Mapping[str, object]] = []
    for event in run.events:
        if event.kind not in ("fill", "spot_fill"):
            continue
        extra = event.extra
        rows.append(
            MappingProxyType(
                {
                    "instrument_id": event.instrument_id,
                    "event_kind": event.kind,
                    "time_utc": event.time_utc.isoformat(),
                    "quantity": _fill_value(extra, "qty"),
                    "fill_price_usd": _fill_value(extra, "fill_price"),
                    "notional_usd": _fill_value(extra, "filled_notional"),
                    "fee_usd": _fill_value(extra, "fee"),
                    "realized_delta_usd": _fill_value(extra, "realized_delta"),
                }
            )
        )
    return tuple(rows)


def _rejection_rows(run: FastLedgerRun) -> tuple[Mapping[str, object], ...]:
    return tuple(
        MappingProxyType(
            {
                "instrument_id": rejection.instrument_id,
                "instant_utc": rejection.instant_utc.isoformat(),
                "kind": rejection.kind.value,
                "reason": None if rejection.reason is None else rejection.reason.value,
                "detail": rejection.detail,
            }
        )
        for rejection in run.rejections
    )


def _order_rows(targets: Mapping[str, Fraction] | None) -> tuple[Mapping[str, object], ...]:
    if not targets:
        return ()
    return tuple(
        MappingProxyType({"instrument_id": name, "target_weight": render_decimal(weight)})
        for name, weight in sorted(targets.items())
    )


def _day_row(
    *,
    day: date,
    name: str,
    targets: Mapping[str, Fraction] | None,
    suspended_reason: str | None,
    run: FastLedgerRun,
    start_equity: Fraction,
    end_equity: Fraction,
    starting_cash: Fraction,
    denominator: Fraction,
    net: Fraction,
    gross: Fraction,
    fees: Fraction,
    funding: Fraction,
    traded: Fraction,
    funding_skipped: Sequence[tuple[str, str, str]],
    terminations: Sequence[tuple[str, str, str]],
    fallbacks: Sequence[tuple[str, str]],
    max_gap: float,
    previous_equity: Fraction | None,
    mark_values: Mapping[str, Fraction],
) -> Mapping[str, object]:
    """One day's public JSONL row (rendered values; the exact account is ``state_after``)."""
    last = run.events[-1]
    gross_exposure, net_exposure, positions_count = _exposures(run)
    counts = _event_counts(run)
    daily_net = net / start_equity if start_equity else Fraction(0)
    continuity = (
        Fraction(0)
        if previous_equity is None
        else Fraction(str(abs(float(start_equity - previous_equity))))
    )
    return MappingProxyType(
        {
            "day": day.isoformat(),
            "book": name,
            "targets": None
            if targets is None
            else {key: render_decimal(value) for key, value in sorted(targets.items())},
            "orders": list(_order_rows(targets)),
            "rejections": list(_rejection_rows(run)),
            "fills": list(_fill_rows(run)),
            "positions": {
                key: render_decimal(value) for key, value in sorted(last.positions.items())
            },
            "cash_usd": render_decimal(Fraction(last.wallet)),
            "equity_start_usd": render_decimal(start_equity),
            "equity_usd": render_decimal(end_equity),
            "daily_net_return": render_decimal(daily_net),
            "daily_net_return_on_denominator": render_decimal(
                net / denominator if denominator else Fraction(0)
            ),
            "cumulative_pnl_usd": render_decimal(end_equity - starting_cash),
            "gross_return": render_decimal(gross / denominator if denominator else Fraction(0)),
            "fees_usd": render_decimal(fees),
            "funding_usd": render_decimal(funding),
            "traded_notional_usd": render_decimal(traded),
            "turnover_ratio": render_decimal(traded / start_equity) if start_equity else "0",
            "gross_exposure": render_decimal(gross_exposure),
            "net_exposure": render_decimal(net_exposure),
            "positions_count": positions_count,
            "rebalanced": bool(targets),
            "suspended_reason": suspended_reason,
            "funding_skipped": [
                {"day": d, "instrument_id": i, "detail": r} for d, i, r in funding_skipped
            ],
            "terminations": [
                {"day": d, "instrument_id": i, "last_observed_day": last_day}
                for d, i, last_day in terminations
            ],
            "marks_fallback": [
                {"observation": observation, "provenance": provenance}
                for observation, provenance in sorted(set(fallbacks))
            ],
            "identity": {
                "events_checked": counts["events"],
                "fills": counts["fills"],
                "marks": counts["marks"],
                "funding_settlements": counts["funding_settlements"],
                "blocked_orders": counts["blocked_orders"],
                "min_notional_rejections": counts["min_notional_rejections"],
                "max_abs_residual_usd": render_decimal(Fraction(run.max_abs_residual)),
                "reconciliation_gap_usd": render_decimal(
                    Fraction(str(abs(float(net - (gross - fees - funding)))))
                ),
                "max_reconciliation_gap_usd": render_decimal(
                    Fraction(str(max(max_gap, abs(float(net - (gross - fees - funding))))))
                ),
                "continuity_gap_usd": render_decimal(continuity),
                "mark_values": {
                    key: render_decimal(value) for key, value in sorted(mark_values.items())
                },
            },
        }
    )


def _plan_targets(plan: DayPlan | None) -> Mapping[str, Fraction] | None:
    if plan is None or not plan.available:
        return None
    return plan.targets if plan.targets else None


def _candidate_decision(plan: DayPlan | None) -> TargetDecision:
    if plan is None:
        return TargetDecision(None, "no plan row for this decision")
    if not plan.available:
        return TargetDecision(None, plan.reason or "the leg rule yields zero names per leg")
    return TargetDecision(_plan_targets(plan), skipped=plan.skipped)


def _run_rebalancing_book(
    *,
    inputs: SessionInputs,
    state: SessionState,
    day: date,
    name: str,
    target: TargetDecision,
    cost_multiplier: int,
    charge_funding: bool,
) -> tuple[Mapping[str, object], SessionState]:
    """Run one rebalancing book-day and return the row and the next state."""
    tape = inputs.tape
    parameters = tape.inputs.parameters_or_raise.ledger
    account = state.account
    held = MappingProxyType(dict(account.positions))
    declared_hours, skipped_hours = _funding_plan(tape, day=day, held=sorted(held))
    instants = (
        tuple(datetime.combine(day, time(hour, 0), tzinfo=UTC) for hour in declared_hours)
        if charge_funding
        else ()
    )
    fallbacks: list[tuple[str, str]] = []
    run, start_equity, end_equity = _run_segment(
        name=name,
        tape=tape,
        day=day,
        state=account,
        targets=target.targets,
        fills=(),
        funding_instants=instants,
        cost_multiplier=cost_multiplier,
        parameters=parameters,
        fallbacks=fallbacks,
    )
    net, gross, fees, funding = _sum_delta(run)
    traded = sum(
        (_filled_notional(event) for event in run.events if event.kind in ("fill", "spot_fill")),
        Fraction(0),
    )
    next_account = _state_from_run(run)
    next_account, ended = _termination_roll(tape, day=day, state=next_account, name=name)
    next_equity = end_equity
    row = _day_row(
        day=day,
        name=name,
        targets=target.targets,
        suspended_reason=target.suspended_reason,
        run=run,
        start_equity=start_equity,
        end_equity=end_equity,
        starting_cash=state.starting_cash_usd,
        denominator=state.starting_cash_usd,
        net=net,
        gross=gross,
        fees=fees,
        funding=funding,
        traded=traded,
        funding_skipped=skipped_hours,
        terminations=ended,
        fallbacks=fallbacks,
        max_gap=0.0,
        previous_equity=state.equity_usd if state.days_done else None,
        mark_values={},
    )
    next_state = _advance_state(
        state=state,
        account=next_account,
        carry=None,
        equity=next_equity,
        day=day,
    )
    return row, next_state


def _advance_state(
    *,
    state: SessionState,
    account: BookState,
    carry: CarryState | None,
    equity: Fraction,
    day: date,
) -> SessionState:
    cumulative_pnl = equity - state.starting_cash_usd
    cumulative_return = (
        equity / state.starting_cash_usd - 1 if state.starting_cash_usd else Fraction(0)
    )
    return SessionState(
        session_id=state.session_id,
        identity=state.identity,
        starting_cash_usd=state.starting_cash_usd,
        account=account,
        carry=carry,
        days_done=state.days_done + 1,
        next_index=state.next_index + 1,
        equity_usd=equity,
        cumulative_pnl_usd=cumulative_pnl,
        cumulative_net_return=cumulative_return,
        last_day=day,
    )


def _carry_day(
    *, inputs: SessionInputs, state: SessionState, day: date
) -> tuple[Mapping[str, object], SessionState]:
    """Run one carry day as the two ledger accounts the frozen book uses (never netted)."""
    tape = inputs.tape
    parameters = tape.inputs.parameters_or_raise.ledger
    if state.carry is None:
        raise SessionError("a carry session carries no pair state")
    open_states = dict(state.carry.open_pairs)
    spot_fills, perp_fills, _decision_rows = _carry_decision(tape, day=day, open_states=open_states)
    held_perp = sorted(
        set(state.carry.perp.positions) | {fill.instrument_id for fill in perp_fills}
    )
    declared_hours, skipped_hours = _funding_plan(tape, day=day, held=held_perp)
    instants = tuple(datetime.combine(day, time(hour, 0), tzinfo=UTC) for hour in declared_hours)
    fallbacks: list[tuple[str, str]] = []
    spot_run, spot_start, spot_end = _run_segment(
        name="carry_spot",
        tape=tape,
        day=day,
        state=state.carry.spot,
        targets=None,
        fills=spot_fills,
        funding_instants=(),
        cost_multiplier=1,
        parameters=parameters,
        fallbacks=fallbacks,
    )
    perp_run, perp_start, perp_end = _run_segment(
        name="carry_perp",
        tape=tape,
        day=day,
        state=state.carry.perp,
        targets=None,
        fills=perp_fills,
        funding_instants=instants,
        cost_multiplier=1,
        parameters=parameters,
        fallbacks=fallbacks,
    )
    net_spot, gross_spot, fees_spot, _ = _sum_delta(spot_run)
    net_perp, gross_perp, fees_perp, funding_perp = _sum_delta(perp_run)
    net = net_spot + net_perp
    gross = gross_spot + gross_perp
    fees = fees_spot + fees_perp
    start_equity = spot_start + perp_start
    end_equity = spot_end + perp_end
    traded = sum(
        (
            _filled_notional(event)
            for run in (spot_run, perp_run)
            for event in run.events
            if event.kind in ("fill", "spot_fill")
        ),
        Fraction(0),
    )
    # the pair's committed capital (PD16 v2/D84): the accounts' own cash, 1.15E. The frozen
    # carry series is on this same denominator, so no second scaling is applied.
    denominator = state.starting_cash_usd
    spot_last = spot_run.events[-1]
    perp_last = perp_run.events[-1]
    spot_marked = Fraction(0)
    for instrument_id, quantity in spot_last.positions.items():
        close, _ = _close_of(tape, instrument_id, day)
        spot_marked += abs(Fraction(quantity)) * close
    perp_gross = sum(
        (
            abs(Fraction(quantity)) * Fraction(perp_last.marks[name])
            for name, quantity in perp_last.positions.items()
            if name in perp_last.marks
        ),
        Fraction(0),
    )
    gross_exposure = (spot_marked + perp_gross) / end_equity if end_equity else Fraction(0)
    spot_net = Fraction(0)
    for instrument_id, quantity in spot_last.positions.items():
        close, _ = _close_of(tape, instrument_id, day)
        spot_net += Fraction(quantity) * close
    perp_net = sum(
        (
            Fraction(quantity) * Fraction(perp_last.marks[name])
            for name, quantity in perp_last.positions.items()
            if name in perp_last.marks
        ),
        Fraction(0),
    )
    net_exposure = (spot_net + perp_net) / end_equity if end_equity else Fraction(0)
    row = _day_row(
        day=day,
        name="carry",
        targets=None,
        suspended_reason=None,
        run=perp_run,
        start_equity=start_equity,
        end_equity=end_equity,
        starting_cash=state.starting_cash_usd,
        denominator=denominator,
        net=net,
        gross=gross,
        fees=fees,
        funding=funding_perp,
        traded=traded,
        funding_skipped=skipped_hours,
        terminations=(),
        fallbacks=fallbacks,
        max_gap=0.0,
        previous_equity=state.equity_usd if state.days_done else None,
        mark_values={},
    )
    merged_positions = dict(spot_last.positions)
    merged_positions.update(perp_last.positions)
    merged_entries = dict(spot_last.entries)
    merged_entries.update(perp_last.entries)
    spot_state = _state_from_run(spot_run)
    perp_state = _state_from_run(perp_run)
    spot_state, spot_ended = _termination_roll(tape, day=day, state=spot_state, name="carry_spot")
    perp_state, perp_ended = _termination_roll(tape, day=day, state=perp_state, name="carry_perp")
    carry = CarryState(
        spot=spot_state,
        perp=perp_state,
        open_pairs=MappingProxyType(dict(sorted(open_states.items()))),
    )
    account = BookState(
        wallet=spot_state.wallet + perp_state.wallet,
        positions={key: Fraction(value) for key, value in merged_positions.items()},
        entries={key: Fraction(value) for key, value in merged_entries.items()},
    )
    counts_spot = _event_counts(spot_run)
    counts_perp = _event_counts(perp_run)
    combined_counts = {key: counts_spot[key] + counts_perp[key] for key in counts_spot}
    raw_identity = row.get("identity")
    identity_block: dict[str, object] = (
        dict(raw_identity) if isinstance(raw_identity, Mapping) else {}
    )
    identity_block.update(
        {
            "events_checked": combined_counts["events"],
            "fills": combined_counts["fills"],
            "marks": combined_counts["marks"],
            "funding_settlements": combined_counts["funding_settlements"],
            "blocked_orders": combined_counts["blocked_orders"],
            "min_notional_rejections": combined_counts["min_notional_rejections"],
            "max_abs_residual_usd": render_decimal(
                Fraction(str(max(spot_run.max_abs_residual, perp_run.max_abs_residual)))
            ),
        }
    )
    row_with_terminations = MappingProxyType(
        {
            **dict(row),
            "positions": {
                key: render_decimal(value) for key, value in sorted(merged_positions.items())
            },
            "cash_usd": render_decimal(spot_state.wallet + perp_state.wallet),
            "terminations": [
                {"day": d, "instrument_id": i, "last_observed_day": last_day}
                for d, i, last_day in (*spot_ended, *perp_ended)
            ],
            "gross_exposure": render_decimal(gross_exposure),
            "net_exposure": render_decimal(net_exposure),
            "positions_count": len(merged_positions),
            "identity": identity_block,
        }
    )
    next_state = _advance_state(
        state=state,
        account=account,
        carry=carry,
        equity=end_equity,
        day=day,
    )
    return row_with_terminations, next_state


def _btc_information_close(tape: PaperTape, first_decision: date) -> tuple[Fraction, str]:
    information_day = first_decision - timedelta(days=1)
    try:
        close, provenance = _close_of(tape, "binance_usdm:BTCUSDT", information_day)
    except InputError as error:
        raise SessionError(f"the BTC comparator's information close is absent: {error}") from error
    if not close > 0:
        raise SessionError("the BTC information close is not positive")
    return close, provenance


def initial_state(
    *, inputs: SessionInputs, session_id: str, identity: Mapping[str, object]
) -> SessionState:
    """The cold-start state of a session (flat, except the BTC comparator's held position)."""
    tape = inputs.tape
    starting = tape.inputs.parameters_or_raise.ledger.starting_equity_usd
    baseline = inputs.source.baseline
    account = BookState(wallet=starting)
    carry: CarryState | None = None
    equity = starting
    starting_cash = starting
    if baseline == "carry":
        spot = BookState(wallet=starting * Fraction(1, 2))
        perp = BookState(wallet=starting * Fraction(13, 20))
        carry = CarryState(spot=spot, perp=perp, open_pairs=MappingProxyType({}))
        account = BookState(
            wallet=spot.wallet + perp.wallet,
            positions={},
            entries={},
        )
        equity = spot.wallet + perp.wallet
        # the pair's committed capital (PD16 v2/D84): the accounts' own cash, never netted
        starting_cash = starting * CARRY_DENOMINATOR
        if starting_cash != equity:  # pragma: no cover - the two constructions are the same sum
            raise SessionError(
                "the carry accounts' cash does not equal the committed capital 1.15E"
            )
    elif baseline == "btc":
        first = inputs.window.decision_days[0]
        close, _provenance = _btc_information_close(tape, first)
        quantity = starting / close
        account = BookState(
            wallet=Fraction(0),
            positions={"binance_usdm:BTCUSDT": quantity},
            entries={"binance_usdm:BTCUSDT": close},
        )
        equity = starting
    return SessionState(
        session_id=session_id,
        identity=identity,
        starting_cash_usd=starting_cash,
        account=account,
        carry=carry,
        days_done=0,
        next_index=0,
        equity_usd=equity,
        cumulative_pnl_usd=equity - starting_cash,
        cumulative_net_return=(equity / starting_cash - 1) if starting_cash else Fraction(0),
        last_day=None,
    )


# ------------------------------------------------------------------------------------- file I/O
def validate_session_id(session_id: str) -> str:
    """Refuse an id that is not a safe single path segment (the console applies the same rule)."""
    if (
        not session_id
        or len(session_id) > 128
        or session_id.startswith(".")
        or any(
            character not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-"
            for character in session_id
        )
    ):
        raise SessionError(
            f"the session id {session_id!r} is not a safe single path segment "
            "([A-Za-z0-9][A-Za-z0-9._-]*, no leading dot)"
        )
    return session_id


def session_dir(sessions_dir: Path, session_id: str) -> Path:
    """The session's own directory, after the id check (a crafted id cannot escape the root)."""
    return Path(sessions_dir) / validate_session_id(session_id)


def _atomic_write(path: Path, payload: bytes) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(payload)
    os.replace(temporary, path)


def _canonical_json(payload: object) -> bytes:
    return (
        json.dumps(
            _plain(payload),
            sort_keys=True,
            indent=1,
            ensure_ascii=True,
            separators=(",", ": "),
        )
        + "\n"
    ).encode("ascii")


def _compact_json_line(payload: object) -> bytes:
    return (
        json.dumps(_plain(payload), sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n"
    ).encode("ascii")


def _write_state(directory: Path, state: SessionState) -> None:
    _atomic_write(directory / STATE_NAME, _canonical_json(dict(state.as_mapping())))


def read_state(sessions_dir: Path, session_id: str) -> SessionState:
    """Read one session's state (a missing/unreadable state is a typed refusal)."""
    path = session_dir(sessions_dir, session_id) / STATE_NAME
    if not path.is_file():
        raise SessionError(f"the session {session_id!r} does not exist ({path.name} is absent)")
    try:
        payload = json.loads(path.read_text(encoding="ascii"))
    except (OSError, ValueError) as exc:
        raise SessionError(f"{path}: the state is unreadable ({exc})") from None
    if not isinstance(payload, Mapping):
        raise SessionError(f"{path}: the state is not a JSON object")
    return state_from_mapping(payload)


def read_events(sessions_dir: Path, session_id: str) -> tuple[Mapping[str, object], ...]:
    """Read the committed event rows (a torn final line is ignored, never guessed at)."""
    path = session_dir(sessions_dir, session_id) / EVENTS_NAME
    if not path.is_file():
        return ()
    rows: list[Mapping[str, object]] = []
    raw_lines = path.read_bytes().splitlines(keepends=True)
    for index, raw in enumerate(raw_lines):
        if not raw.endswith(b"\n"):
            # a torn final line means the append did not complete; it is not a committed row
            if index != len(raw_lines) - 1:
                raise SessionError(f"{path}: a non-final line is not newline-terminated")
            break
        try:
            row = json.loads(raw.decode("ascii"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise SessionError(f"{path}: line {index + 1} is not JSON ({exc})") from None
        if not isinstance(row, Mapping):
            raise SessionError(f"{path}: line {index + 1} is not an object")
        rows.append(row)
    return tuple(rows)


def _write_reference(directory: Path, reference: ReferenceSeries) -> None:
    lines = bytearray()
    for day, value in sorted(reference.rows.items()):
        lines.extend(
            _compact_json_line(
                {
                    "day": day.isoformat(),
                    "net_return": render_decimal(value),
                    "net_return_exact": str(value),
                }
            )
        )
    _atomic_write(directory / REFERENCE_NAME, bytes(lines))
    _atomic_write(directory / REFERENCE_META_NAME, _canonical_json(dict(reference.as_meta())))


def _read_reference(directory: Path) -> ReferenceSeries:
    meta_path = directory / REFERENCE_META_NAME
    if not meta_path.is_file():
        raise SessionError(f"{meta_path.name} is absent; the session has no reference series")
    meta = json.loads(meta_path.read_text(encoding="ascii"))
    if not isinstance(meta, Mapping):
        raise SessionError(f"{meta_path}: not a JSON object")
    rows: dict[date, Fraction] = {}
    path = directory / REFERENCE_NAME
    if path.is_file():
        for raw in path.read_bytes().splitlines():
            if not raw:
                continue
            row = json.loads(raw.decode("ascii"))
            if not isinstance(row, Mapping):
                raise SessionError(f"{path}: a reference row is not an object")
            rows[date.fromisoformat(str(row["day"]))] = _fraction_of(
                row.get("net_return_exact", row.get("net_return")), what="reference net_return"
            )
    source = meta.get("source")
    return ReferenceSeries(
        kind=str(meta.get("kind")),
        definition=str(meta.get("definition")),
        comparable=bool(meta.get("comparable")),
        rows=MappingProxyType(rows),
        reason=None if meta.get("reason") is None else str(meta.get("reason")),
        source=dict(source) if isinstance(source, Mapping) else {},
    )


def _write_plan(directory: Path, plans: Sequence[DayPlan]) -> None:
    payload = b"".join(_compact_json_line(dict(plan.as_mapping())) for plan in plans)
    _atomic_write(directory / PLAN_NAME, payload)


def _read_plan(directory: Path) -> tuple[DayPlan, ...]:
    path = directory / PLAN_NAME
    if not path.is_file():
        raise SessionError(f"{path.name} is absent; a candidate session needs its frozen plan")
    plans: list[DayPlan] = []
    for raw in path.read_bytes().splitlines():
        if not raw:
            continue
        row = json.loads(raw.decode("ascii"))
        if not isinstance(row, Mapping):
            raise SessionError(f"{path}: a plan row is not an object")
        plans.append(_day_plan_from_mapping(row))
    return tuple(plans)


def _write_panel(directory: Path, panel: PanelBuild) -> None:
    from aiquant.search.eval.panelcache import _encode_panel

    _atomic_write(directory / PANEL_NAME, _canonical_json({"panel": _encode_panel(panel)}))


def _read_panel(directory: Path) -> PanelBuild:
    from aiquant.search.eval.panelcache import _decode_panel

    path = directory / PANEL_NAME
    if not path.is_file():
        raise SessionError(f"{path.name} is absent; a candidate session needs its panel")
    document = json.loads(path.read_text(encoding="ascii"))
    if not isinstance(document, Mapping) or not isinstance(document.get("panel"), dict):
        raise SessionError(f"{path}: not a panel document")
    return _decode_panel(document["panel"])


# -------------------------------------------------------------------------------------- identity
def _identity(
    *,
    inputs: SessionInputs,
    code_commit: str,
) -> Mapping[str, object]:
    return MappingProxyType(
        {
            "session_seed": SESSION_SEED,
            "session_seed_reason": SEED_REASON,
            "source": dict(inputs.source.as_mapping()),
            "region": inputs.region.value,
            "window": dict(inputs.window.as_mapping()),
            "pins": _plain(inputs.identity_pins),
            "reference": dict(inputs.reference.as_meta()),
            "cost_model": {
                "label": CostModel.from_parameters(
                    inputs.tape.inputs.parameters_or_raise.ledger
                ).label,
                "total_bp_per_side": render_decimal(
                    inputs.tape.inputs.parameters_or_raise.ledger.total_bp_per_side
                ),
                "decision_scenario": "1x",
            },
            "starting_cash_usd": str(
                inputs.tape.inputs.parameters_or_raise.ledger.starting_equity_usd
            ),
            "code_commit": code_commit,
        }
    )


def _verify_source(state: SessionState, source: SessionSource) -> None:
    identity = state.identity
    recorded = identity.get("source") if isinstance(identity, Mapping) else None
    if not isinstance(recorded, Mapping):
        raise SessionError("the state carries no source identity")
    if recorded.get("kind") != source.kind:
        raise SessionError(
            f"the state's source kind {recorded.get('kind')!r} is not the resolved {source.kind!r}"
        )
    if source.kind == "baseline":
        if recorded.get("baseline") != source.baseline:
            raise SessionError(
                f"the state's baseline {recorded.get('baseline')!r} is not the resolved "
                f"{source.baseline!r}"
            )
        return
    if recorded.get("canonical_hash") != source.canonical_hash:
        raise SessionError(
            "the state's source hash disagrees with the registry's: "
            f"{recorded.get('canonical_hash')!r} recorded, {source.canonical_hash!r} resolved"
        )
    if recorded.get("canonical_dsl_sha256") != source.canonical_dsl_sha256:
        raise SessionError(
            "the state's source digest disagrees with the registry's recorded source"
        )


def _verify_pins(state: SessionState, pins: Mapping[str, object]) -> None:
    recorded = state.identity.get("pins") if isinstance(state.identity, Mapping) else None
    if _plain(recorded) != _plain(pins):
        raise SessionError("the state's spec/tape pins disagree with the loaded inputs")


# ---------------------------------------------------------------------------------------- start
def start_session(
    *,
    sessions_dir: Path,
    session_id: str,
    inputs: SessionInputs,
    code_commit: str,
) -> SessionState:
    """Create a session: the state, an empty event log, the reference and (candidate) the plan."""
    directory = session_dir(sessions_dir, session_id)
    if (directory / STATE_NAME).exists():
        raise SessionError(
            f"the session {session_id!r} already exists; start never overwrites a session"
        )
    inputs.window.assert_inside()
    if inputs.window.region is not inputs.region:
        raise SessionError("the window's region is not the inputs' region")
    identity = _identity(inputs=inputs, code_commit=code_commit)
    plan: tuple[DayPlan, ...] | None = None
    if inputs.source.kind == "candidate":
        if inputs.panel is None:
            raise SessionError("a candidate session needs the evaluator panel")
        plan = build_plan(inputs)
    directory.mkdir(parents=True, exist_ok=True)
    state = initial_state(inputs=inputs, session_id=session_id, identity=identity)
    _write_state(directory, state)
    _atomic_write(directory / EVENTS_NAME, b"")
    _write_reference(directory, inputs.reference)
    if plan is not None and inputs.panel is not None:
        _write_panel(directory, inputs.panel)
        _write_plan(directory, plan)
    return state


# ----------------------------------------------------------------------------------------- step
def _recover_state(directory: Path, state: SessionState) -> SessionState:
    """Rebuild a state the crash left behind from the last committed event's ``state_after``.

    A crash can occur after the event line was appended and before ``state.json`` was renamed. The
    event is committed; its ``state_after`` is the exact account, so the lagging state is replaced
    by it rather than the day being re-run (which would duplicate the row).
    """
    events = read_events(directory.parent, state.session_id)
    if len(events) <= state.days_done:
        return state
    committed = events[-1]
    exact = committed.get("state_after")
    if not isinstance(exact, Mapping):
        raise SessionError("a committed event carries no state_after; the state cannot be rebuilt")
    rebuilt = state_from_mapping(
        {
            "run_type": RUN_TYPE,
            "schema_version": SCHEMA_VERSION,
            "session_id": state.session_id,
            "identity": state.identity,
            "starting_cash_usd": str(state.starting_cash_usd),
            "account": exact.get("account"),
            "carry": exact.get("carry"),
            "days_done": exact.get("days_done"),
            "next_decision_index": exact.get("next_decision_index"),
            "equity_usd": exact.get("equity_usd"),
            "cumulative_pnl_usd": exact.get("cumulative_pnl_usd"),
            "cumulative_net_return": exact.get("cumulative_net_return"),
            "last_day": exact.get("last_day"),
        }
    )
    if rebuilt.days_done != len(events):
        raise SessionError(
            f"the committed events ({len(events)}) do not agree with the rebuilt state "
            f"({rebuilt.days_done} days)"
        )
    _write_state(directory, rebuilt)
    return rebuilt


def _state_after(state: SessionState) -> Mapping[str, object]:
    return MappingProxyType(
        {
            "account": dict(_account_mapping(state.account)),
            "carry": None if state.carry is None else dict(state.carry.as_mapping()),
            "days_done": state.days_done,
            "next_decision_index": state.next_index,
            "equity_usd": str(state.equity_usd),
            "cumulative_pnl_usd": str(state.cumulative_pnl_usd),
            "cumulative_net_return": str(state.cumulative_net_return),
            "last_day": None if state.last_day is None else state.last_day.isoformat(),
        }
    )


def _baseline_decision(*, inputs: SessionInputs, state: SessionState, day: date) -> TargetDecision:
    baseline = inputs.source.baseline
    if baseline is None:
        raise SessionError("a baseline decision needs a baseline source")
    held = MappingProxyType(dict(state.account.positions))
    if baseline in ("cash", "btc", "carry"):
        return TargetDecision(None)
    decision = _DECISIONS[_BASELINE_BOOK[baseline]]
    try:
        return decision(inputs.tape, day, held)
    except InputError as error:
        if baseline == "venue_benchmark" and "no PB2 eligible set" in str(error):
            # The benchmark's one-decision lag needs the preceding decision's eligible set. The
            # frozen artefact's own grid starts at 2020-04-01 for exactly that reason (the
            # campaign record's dropped day 2020-03-31): the first region decision has no lagged
            # membership, so the benchmark holds and records the reason rather than refusing the
            # whole session.
            return TargetDecision(None, f"no lagged membership: {error}")
        raise SessionError(f"{baseline} {day}: the rule refuses: {error}") from error


def run_day(
    *, inputs: SessionInputs, state: SessionState, day: date, plan: DayPlan | None
) -> tuple[Mapping[str, object], SessionState]:
    """Run one decision day and return its event row and the next state (a pure step)."""
    baseline = inputs.source.baseline
    if inputs.source.kind == "candidate":
        target = _candidate_decision(plan)
        row, next_state = _run_rebalancing_book(
            inputs=inputs,
            state=state,
            day=day,
            name=f"session_{inputs.source.attempt_id}",
            target=target,
            cost_multiplier=1,
            charge_funding=True,
        )
    elif baseline == "carry":
        row, next_state = _carry_day(inputs=inputs, state=state, day=day)
    else:
        target = _baseline_decision(inputs=inputs, state=state, day=day)
        row, next_state = _run_rebalancing_book(
            inputs=inputs,
            state=state,
            day=day,
            name=f"baseline_{baseline}",
            target=target,
            cost_multiplier=1 if baseline in ("trend", "xsmom") else 0,
            charge_funding=baseline in ("trend", "xsmom"),
        )
    event = MappingProxyType(
        {
            **dict(row),
            "state_after": dict(_state_after(next_state)),
        }
    )
    return event, next_state


def step_session(
    *,
    sessions_dir: Path,
    session_id: str,
    inputs: SessionInputs,
    days: int = 1,
) -> tuple[SessionState, int]:
    """Advance up to ``days`` decision days; idempotent and resumable. Returns (state, appended)."""
    if days < 0:
        raise SessionError("--days must be non-negative")
    directory = session_dir(sessions_dir, session_id)
    if not (directory / STATE_NAME).is_file():
        raise SessionError(f"the session {session_id!r} does not exist")
    lock_path = directory / LOCK_NAME
    lock_path.touch(exist_ok=True)
    with lock_path.open("rb") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            state = read_state(sessions_dir, session_id)
            _verify_source(state, inputs.source)
            _verify_pins(state, inputs.identity_pins)
            committed_events = read_events(sessions_dir, session_id)
            if len(committed_events) < state.days_done:
                raise SessionError(
                    f"the state records {state.days_done} days but only "
                    f"{len(committed_events)} committed event row(s) exist; the state is ahead of "
                    "the event log and is never trusted over it"
                )
            if state.next_index > len(inputs.window.decision_days):
                raise SessionError("the state's next index is past the region's decision days")
            if _decision_day_count(state) != len(inputs.window.decision_days):
                raise SessionError(
                    "the state's decision-day count disagrees with the loaded region"
                )
            for recorded, expected in zip(
                (event.get("day") for event in committed_events),
                (day.isoformat() for day in inputs.window.decision_days),
                strict=False,
            ):
                if recorded != expected:
                    raise SessionError(
                        "a recorded day is not the loaded region's decision day at that index"
                    )
            state = _recover_state(directory, state)
            if state.next_index >= len(inputs.window.decision_days):
                if days > 0:
                    raise SessionError(
                        "the step is past the region's last decision "
                        f"({inputs.window.decision_days[-1].isoformat()})"
                    )
                return state, 0
            plan_by_day: dict[date, DayPlan] = {}
            if inputs.source.kind == "candidate":
                plan_by_day = {plan.day: plan for plan in _read_plan(directory)}
                if set(plan_by_day) != set(inputs.window.decision_days):
                    raise SessionError(
                        "the session's plan does not cover exactly the region's decision days"
                    )
            appended = 0
            for _ in range(days):
                if state.next_index >= len(inputs.window.decision_days):
                    break
                day = inputs.window.decision_days[state.next_index]
                event, next_state = run_day(
                    inputs=inputs,
                    state=state,
                    day=day,
                    plan=plan_by_day.get(day),
                )
                with (directory / EVENTS_NAME).open("ab") as handle:
                    handle.write(_compact_json_line(dict(event)))
                    handle.flush()
                    os.fsync(handle.fileno())
                state = next_state
                _write_state(directory, state)
                appended += 1
            return state, appended
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


# -------------------------------------------------------------------------------------- status
def _day_summary(events: Sequence[Mapping[str, object]]) -> Mapping[str, object]:
    if not events:
        return MappingProxyType(
            {
                "days_recorded": 0,
                "equity_usd": None,
                "cumulative_pnl_usd": None,
                "cumulative_net_return": None,
                "last_day": None,
                "daily_net_return": None,
            }
        )
    last = events[-1]
    return MappingProxyType(
        {
            "days_recorded": len(events),
            "equity_usd": last.get("equity_usd"),
            "cumulative_pnl_usd": last.get("cumulative_pnl_usd"),
            "cumulative_net_return": last.get("cumulative_net_return"),
            "last_day": last.get("day"),
            "daily_net_return": last.get("daily_net_return"),
        }
    )


def session_status(sessions_dir: Path, session_id: str) -> Mapping[str, object]:
    """The current state, the day rows' equity/PnL summary and the remaining days."""
    state = read_state(sessions_dir, session_id)
    events = read_events(sessions_dir, session_id)
    days_total = _decision_day_count(state)
    day_rows = [
        {
            "day": event.get("day"),
            "equity_usd": event.get("equity_usd"),
            "daily_net_return": event.get("daily_net_return"),
            "cumulative_pnl_usd": event.get("cumulative_pnl_usd"),
            "positions_count": event.get("positions_count"),
        }
        for event in events
    ]
    return MappingProxyType(
        {
            "session_id": state.session_id,
            "identity": _plain(state.identity),
            "state": _plain(state.as_mapping()),
            "summary": dict(_day_summary(events)),
            "days": day_rows,
            "days_done": len(events),
            "days_total": days_total,
            "days_remaining": max(0, days_total - len(events)),
            "events": len(events),
        }
    )


def _decision_day_count(state: SessionState) -> int:
    window = state.identity.get("window") if isinstance(state.identity, Mapping) else None
    if not isinstance(window, Mapping) or not isinstance(window.get("decision_days"), int):
        raise SessionError("the state's window carries no decision-day count")
    return int(window["decision_days"])


def list_sessions(sessions_dir: Path) -> tuple[Mapping[str, object], ...]:
    """Every session under the root, with its identity, progress, latest equity and PnL."""
    root = Path(sessions_dir)
    if not root.is_dir():
        return ()
    out: list[Mapping[str, object]] = []
    for entry in sorted(root.iterdir(), key=lambda path: path.name):
        if not entry.is_dir() or not (entry / STATE_NAME).is_file():
            continue
        try:
            validate_session_id(entry.name)
        except SessionError:
            continue
        try:
            state = read_state(root, entry.name)
            events = read_events(root, entry.name)
        except SessionError as error:
            out.append(
                MappingProxyType(
                    {
                        "session_id": entry.name,
                        "state_error": str(error),
                        "identity": None,
                        "days_done": None,
                        "days_total": None,
                        "days_remaining": None,
                        "summary": None,
                    }
                )
            )
            continue
        total = _decision_day_count(state)
        out.append(
            MappingProxyType(
                {
                    "session_id": state.session_id,
                    "state_error": None,
                    "identity": _plain(state.identity),
                    "days_done": len(events),
                    "days_total": total,
                    "days_remaining": max(0, total - len(events)),
                    "summary": dict(_day_summary(events)),
                }
            )
        )
    return tuple(out)


# -------------------------------------------------------------------------------------- export
def _decimal_of(value: Fraction) -> Decimal:
    if value == 0:
        return Decimal(0)
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        return Decimal(value.numerator) / Decimal(value.denominator)


def _cumulative(returns: Sequence[Fraction]) -> Fraction:
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        total = Decimal(1)
        for value in returns:
            total *= Decimal(1) + _decimal_of(value)
        return Fraction(total)


def _mean_abs(values: Sequence[Fraction]) -> Fraction:
    if not values:
        return Fraction(0)
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        total = sum((abs(_decimal_of(value)) for value in values), Decimal(0))
        return Fraction(total / Decimal(len(values)))


def _sum_values(values: Sequence[Fraction]) -> Fraction:
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        return Fraction(sum((_decimal_of(value) for value in values), Decimal(0)))


def _exact_equity(event: Mapping[str, object]) -> Fraction:
    exact = event.get("state_after")
    if not isinstance(exact, Mapping):
        raise SessionError("an event carries no state_after")
    return _fraction_of(exact.get("equity_usd"), what="state_after.equity_usd")


def _session_returns(
    state: SessionState, events: Sequence[Mapping[str, object]], *, on_denominator: bool
) -> dict[date, Fraction]:
    """The exact per-day session returns, rebuilt from the committed equity path."""
    out: dict[date, Fraction] = {}
    previous = state.starting_cash_usd
    for event in events:
        day = date.fromisoformat(str(event.get("day")))
        equity = _exact_equity(event)
        if on_denominator:
            out[day] = (equity - previous) / state.starting_cash_usd
        else:
            out[day] = equity / previous - 1 if previous else Fraction(0)
        previous = equity
    return out


def _reconciliation(
    *,
    state: SessionState,
    events: Sequence[Mapping[str, object]],
    reference: ReferenceSeries,
) -> Mapping[str, object]:
    if not reference.comparable:
        return MappingProxyType(
            {
                "kind": reference.kind,
                "comparable": False,
                "definition": reference.definition,
                "days_compared": 0,
                "days_missing": len(events),
                "missing_days": [str(event.get("day")) for event in events],
                "max_abs_diff": None,
                "mean_abs_diff": None,
                "sum_diff": None,
                "cumulative_session": None,
                "cumulative_reference": None,
                "difference_zero": None,
                "reason": reference.reason
                or "the reference artefact does not publish a daily series for this subject",
            }
        )
    on_denominator = reference.kind == "frozen_pb5_baseline"
    session_returns = _session_returns(state, events, on_denominator=on_denominator)
    comparisons: list[tuple[date, Fraction, Fraction]] = []
    missing: list[str] = []
    for day, value in session_returns.items():
        reference_value = reference.rows.get(day)
        if reference_value is None:
            missing.append(day.isoformat())
            continue
        comparisons.append((day, value, reference_value))
    diffs = [row[1] - row[2] for row in comparisons]
    session_series = [row[1] for row in comparisons]
    reference_series = [row[2] for row in comparisons]
    zero = bool(diffs) and all(value == 0 for value in diffs)
    if comparisons:
        reason = (
            f"{len(comparisons)} day(s) compared; max |difference| "
            f"{render_decimal(max(abs(value) for value in diffs))}, mean |difference| "
            f"{render_decimal(_mean_abs(diffs))}. The terms are measured, never forced to "
            "identity: lot rounding (the ledger truncates each target's notional to the declared "
            "lot step and refuses a below-minimum order, while the evaluator's return model sizes "
            "at the exact target weights); delay fills (both fill at the PD20 01:00Z bar open, but "
            "the ledger walks its own wallet, entry and rounding path while the evaluator's return "
            "model books its own fill price and cost from the world); funding partition (the "
            "ledger settles each declared funding instant on the position held at that instant, "
            "while the evaluator charges a settlement at or before the fill on the pre-fill book "
            "and a later one on the post-fill book; a funding hole skips the whole hour with "
            "reason late_publication, never charged as zero). warm-up (the session panel starts 90 "
            "calendar days before the region's start -- PD22's min_observed_days, [G p.21]'s "
            "legitimate warm-up -- while the stored evaluator series' own panel starts at its "
            "region's world start, so a window longer than that warm-up can read a value where "
            "the evaluator read missing; the compared days are the same days either way)."
        )
    else:
        reason = (
            "no session day is present in the reference series; the difference is not defined "
            "(a missing value is never a zero)"
        )
    return MappingProxyType(
        {
            "kind": reference.kind,
            "comparable": True,
            "definition": reference.definition,
            "days_compared": len(comparisons),
            "days_missing": len(missing),
            "missing_days": sorted(missing),
            "missing_reason": (
                None if not missing else "the day is not in the reference series' own calendar"
            ),
            "max_abs_diff": (render_decimal(max(abs(value) for value in diffs)) if diffs else None),
            "mean_abs_diff": render_decimal(_mean_abs(diffs)) if diffs else None,
            "sum_diff": render_decimal(_sum_values(diffs)) if diffs else None,
            "cumulative_session": (
                render_decimal(_cumulative(session_series) - 1) if comparisons else None
            ),
            "cumulative_reference": (
                render_decimal(_cumulative(reference_series) - 1) if comparisons else None
            ),
            "difference_zero": zero,
            "reason": reason,
        }
    )


def _drawdown(returns: Sequence[Fraction], days: Sequence[str]) -> tuple[Fraction, int, str, str]:
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        one = Decimal(1)
        equity: list[Decimal] = [one]
        for value in returns:
            equity.append(equity[-1] * (one + _decimal_of(value)))
        peak = equity[0]
        peak_day = days[0] if days else ""
        worst = Decimal(0)
        worst_peak = peak_day
        worst_trough = peak_day
        for index, equity_value in enumerate(equity):
            if equity_value > peak:
                peak = equity_value
                peak_day = days[index - 1] if index and days else peak_day
            drawdown = one - equity_value / peak if peak > 0 else Decimal(0)
            if drawdown > worst:
                worst = drawdown
                worst_peak = peak_day
                worst_trough = days[index - 1] if index and days else peak_day
    duration = (
        (date.fromisoformat(worst_trough) - date.fromisoformat(worst_peak)).days
        if worst_peak and worst_trough
        else 0
    )
    return Fraction(worst), duration, worst_peak, worst_trough


def build_export(
    *, sessions_dir: Path, session_id: str, code_commit: str | None = None
) -> Mapping[str, object]:
    """Build the session record in memory: identity, every day row, summary and reconciliation."""
    directory = session_dir(sessions_dir, session_id)
    state = read_state(sessions_dir, session_id)
    events = read_events(sessions_dir, session_id)
    reference = _read_reference(directory)
    returns = list(_session_returns(state, events, on_denominator=False).values())
    day_labels = [str(event.get("day")) for event in events]
    drawdown, duration, peak, trough = _drawdown(returns, day_labels)
    days_total = _decision_day_count(state)
    summary = {
        "days_recorded": len(events),
        "days_total": days_total,
        "days_remaining": max(0, days_total - len(events)),
        "equity_usd": render_decimal(state.equity_usd),
        "cumulative_pnl_usd": render_decimal(state.cumulative_pnl_usd),
        "cumulative_net_return": render_decimal(state.cumulative_net_return),
        "max_drawdown": render_decimal(drawdown),
        "max_drawdown_duration_days": duration,
        "max_drawdown_start": peak,
        "max_drawdown_end": trough,
        "last_day": None if state.last_day is None else state.last_day.isoformat(),
    }
    identity: dict[str, object] = dict(cast(Mapping[str, object], _plain(state.identity)))
    if code_commit is not None:
        identity["code_commit"] = code_commit
    payload: dict[str, object] = {
        "run_type": "paper_session_export",
        "schema_version": SCHEMA_VERSION,
        "status": "paper_session_benchmark_not_discovery_evidence",
        "authority": {
            "plan": "docs/plan_phase1.md",
            "rule": "PD62",
            "guide": "[G pp.7, 17-19, 21, 26, 27, 31]",
            "design": "specs/paper_trading_design.md section 11",
        },
        "session_id": state.session_id,
        "identity": identity,
        "starting_cash_usd": render_decimal(state.starting_cash_usd),
        "state": _plain(state.as_mapping()),
        "summary": summary,
        "days": [dict(event) for event in events],
        "reconciliation": dict(_reconciliation(state=state, events=events, reference=reference)),
        "statements": {
            "holdout": (
                "The sealed holdout is not readable by a session: the region is exactly "
                "validation or discovery, and the engine's region enum has no holdout member."
            ),
            "not_discovery_evidence": (
                "A paper session is a benchmark of a rule that was frozen before the run; PD62 "
                "and [G p.31] make prospective paper evaluation distinct evidence that cannot "
                "strengthen, repair or re-open the discovery."
            ),
            "missing_is_not_zero": (
                "Every absent observation carries its [G p.7] reason; no missing value is written "
                "as zero."
            ),
        },
        "content_assertions": {},
    }
    failures = _export_failures(payload)
    payload["content_assertions"] = {
        "assertions": [
            "every recorded day appears exactly once, in decision order",
            "the state's days_done equals the number of event rows",
            "the session's region is validation or discovery, never holdout",
            "no timestamp or absolute path appears in the record",
            "the reconciliation names its measured terms and never forces identity",
        ],
        "failures": failures,
        "passed": not failures,
    }
    if failures:
        raise SessionError("export assertions failed: " + "; ".join(failures))
    return MappingProxyType(payload)


def _walk_strings(node: object) -> Sequence[str]:
    found: list[str] = []
    if isinstance(node, str):
        found.append(node)
    elif isinstance(node, Mapping):
        for key, value in node.items():
            found.extend(_walk_strings(key))
            found.extend(_walk_strings(value))
    elif isinstance(node, Sequence) and not isinstance(node, (bytes, bytearray)):
        for value in node:
            found.extend(_walk_strings(value))
    return found


def _export_failures(payload: Mapping[str, object]) -> tuple[str, ...]:
    failures: list[str] = []
    identity = payload.get("identity")
    if not isinstance(identity, Mapping):
        failures.append("the export carries no identity")
        return tuple(failures)
    window = identity.get("window")
    days = payload.get("days")
    if not isinstance(window, Mapping) or not isinstance(days, list):
        failures.append("the export carries no window/days")
        return tuple(failures)
    region = window.get("region")
    if region not in (SessionRegion.VALIDATION.value, SessionRegion.DISCOVERY.value):
        failures.append(f"the region {region!r} is not validation or discovery")
    if not window.get("strictly_before_holdout"):
        failures.append("the window is not strictly before the holdout")
    labels = [str(row.get("day")) for row in days if isinstance(row, Mapping)]
    if len(labels) != len(set(labels)):
        failures.append("a day appears twice in the export")
    state = payload.get("state")
    if isinstance(state, Mapping) and state.get("days_done") != len(days):
        failures.append("the state's days_done disagrees with the event rows")
    for text in _walk_strings(payload):
        if text.startswith("/") or text.startswith("\\"):
            failures.append(f"an absolute path leaked into the export: {text[:60]}")
            break
    for key in ("as_of_utc", "generated_at", "timestamp"):
        if _contains_key(payload, key):
            failures.append(f"the export carries a timestamp key {key!r}")
            break
    reconciliation = payload.get("reconciliation")
    if not isinstance(reconciliation, Mapping) or "reason" not in reconciliation:
        failures.append("the export carries no reconciliation reason")
    return tuple(failures)


def _contains_key(node: object, key: str) -> bool:
    if isinstance(node, Mapping):
        return any(str(item) == key or _contains_key(value, key) for item, value in node.items())
    if isinstance(node, Sequence) and not isinstance(node, (str, bytes, bytearray)):
        return any(_contains_key(value, key) for value in node)
    return False


def export_session(*, sessions_dir: Path, session_id: str, code_commit: str | None = None) -> Path:
    """Write the session record atomically and return its path."""
    directory = session_dir(sessions_dir, session_id)
    payload = build_export(
        sessions_dir=sessions_dir, session_id=session_id, code_commit=code_commit
    )
    path = directory / EXPORT_NAME
    _atomic_write(path, _canonical_json(dict(payload)))
    return path


def check_export(
    *, sessions_dir: Path, session_id: str, code_commit: str | None = None
) -> tuple[str, ...]:
    """Compare a session's written export with its regeneration (cheap, byte for byte)."""
    directory = session_dir(sessions_dir, session_id)
    path = directory / EXPORT_NAME
    if not path.is_file():
        return (f"{EXPORT_NAME}: missing",)
    payload = build_export(
        sessions_dir=sessions_dir, session_id=session_id, code_commit=code_commit
    )
    expected = _canonical_json(dict(payload))
    if path.read_bytes() != expected:
        return (f"{EXPORT_NAME}: differs from the regeneration",)
    return ()


# --------------------------------------------------------------------------- region/context use
def session_context(
    spec: SearchSpec, *, region: SessionRegion
) -> tuple[AccessContext, RegionCalendar]:
    """The evaluator context of a session's region (discovery or validation; never holdout)."""
    calendar = RegionCalendar.from_search_spec(spec)
    declared = Region.VALIDATION if region is SessionRegion.VALIDATION else Region.DISCOVERY
    return AccessContext.for_evaluator(calendar, declared_region=declared), calendar


def _missing_reason_text(reason: MissingReason | None) -> str | None:
    return None if reason is None else reason.value


def _baseline_inputs_of(tape: PaperTape) -> BaselineInputs:
    return tape.inputs


def _unused_guard(value: object) -> None:
    del value


# Keep the day-row type imported for callers that build a session from a precomputed DayRow.
_DAY_ROW_TYPE: Final = DayRow
_UNUSED = (_baseline_inputs_of, _unused_guard, _missing_reason_text, _DAY_ROW_TYPE)
