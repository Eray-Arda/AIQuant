"""Typed, strict loader for the WP3 scenario files (``tests/fixtures/hand/wp3/SCHEMA.md``).

Only the ``inputs`` block (plus the scenario name) is ever read. The ``expected`` block is the
independent oracle and must never influence an engine; the loader does not look inside it.

Strictness (security and determinism):

* the YAML is parsed with a ``SafeLoader`` subclass restricted to plain scalars, mappings and
  sequences. Anchors, aliases, explicit tags, merge keys, duplicate keys and unquoted dates are
  rejected;
* numbers are built from their text with ``Decimal`` (exact), then ``Fraction``. A binary float or
  a boolean where a number is required is rejected, so no rounding can enter the exact core;
* every field is type- and range-checked; unknown keys are rejected, and keys that name a case
  the approved conventions leave out of scope (U1-U12, decision D8) are rejected with the named
  ``UnsupportedScenarioError`` code instead of being ignored;
* an asset with a non-raw ``price_basis`` and an explicit dividend raises
  ``DoubleCountedDividendError`` (C08, P11, [G p.8]) before any event can be produced;
* a non-zero target for an asset whose execution-session quote is ``terminated`` with no terminal
  event raises ``TerminatedWithoutEventError`` (C23, D18); the held case depends on the realised
  holdings and is rejected at run time by both engines;
* a declared ``portfolio_label`` must match the exposure of every target (C14, C15, D52: gross 1 or
  2 AND net 0, exact arithmetic, no flat exit target), and an invalid
  ``borrow_data_provenance`` is rejected (U13). Result labels are NOT stored here: each engine
  computes them from its realised holdings (:func:`result_labels`, C17, D19);
* deeply nested YAML is a ``ScenarioSchemaError``, not a ``RecursionError``;
* ``validate_sessions="nyse"`` optionally checks the session list against the NYSE calendar
  (every date a session, no session missing between first and last). The default is no check,
  because fixtures 02, 03 and 08 deliberately use sparse lists (C21).

Validation order: schema and key-level rejections while parsing, then cross-checks (double-counted
dividend first, then the semantic U-codes).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date as _date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

import yaml

from aiquant.engine.errors import (
    MISSING_REASONS,
    ScenarioSchemaError,
    SchemaCode,
    TerminatedWithoutEventError,
    UnsupportedCode,
    UnsupportedScenarioError,
)
from aiquant.equity.returns import RAW_PRICE_BASIS, guard_against_double_counted_dividend

#: Engineering guard against pathological input files (not a research threshold).
MAX_SCENARIO_BYTES: Final = 5_000_000

PORTFOLIO_LABELS: Final = frozenset({"FUNDED_RESEARCH_PORTFOLIO", "ECONOMIC_FACTOR_SPREAD"})
#: Gross target exposure each portfolio label requires ([G p.9]: funded gross 1, spread gross 2).
#: Both labels also require net exactly 0 at every target (decision D52).
PORTFOLIO_GROSS_EXPOSURE: Final = {
    "FUNDED_RESEARCH_PORTFOLIO": Fraction(1),
    "ECONOMIC_FACTOR_SPREAD": Fraction(2),
}
SESSION_VALIDATION_MODES: Final = (None, "nyse")
COST_SCENARIO_LABEL: Final = "cost_scenario"
#: v1.3 segment tags (C24): the two portfolio labels and the flat tag of an unavailable rebalance.
FLAT_SEGMENT_TAG: Final = "FLAT_UNAVAILABLE"
SEGMENT_TAGS: Final = frozenset({*PORTFOLIO_LABELS, FLAT_SEGMENT_TAG})
#: Declared price bases. Anything other than ``raw`` is rejected with an explicit dividend (C08)
#: or without one (U6).
KNOWN_PRICE_BASES: Final = frozenset(
    {RAW_PRICE_BASIS, "dividend_adjusted", "split_adjusted", "total_return", "vendor_total_return"}
)

_DATE_TEXT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_NUMBER_TEXT = re.compile(r"[+-]?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")

# ------------------------------------------------------------------------------------------
# Typed scenario model
# ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CostRate:
    """Cost fractions of filled notional (C05); ``total = fee + half_spread + slippage``."""

    fee: Fraction
    half_spread: Fraction
    slippage: Fraction
    total: Fraction


@dataclass(frozen=True)
class Asset:
    """A fictional or real instrument id and the basis of its supplied prices."""

    id: str
    price_basis: str


@dataclass(frozen=True)
class Quote:
    """Raw open and close of one asset in one session; both ``None`` when missing (C10, C22)."""

    open: Fraction | None
    close: Fraction | None
    missing_reason: str | None

    @property
    def is_missing(self) -> bool:
        """True when there is no quote (open and close are both ``None``)."""
        return self.open is None


@dataclass(frozen=True)
class Session:
    """One listed session (C21): ISO date and a quote for every asset."""

    date: str
    quotes: Mapping[str, Quote]


@dataclass(frozen=True)
class Dividend:
    """Cash dividend per share going ex on ``ex_date`` (C07)."""

    asset: str
    ex_date: str
    amount_per_share: Fraction


@dataclass(frozen=True)
class Split:
    """Integer split effective at the start of ``effective_date`` (C09, U9)."""

    asset: str
    effective_date: str
    ratio: Fraction


@dataclass(frozen=True)
class RecoveryScenario:
    """One alternative recovery as a fraction of the last valid close (C12); ``key`` as written."""

    key: str
    fraction: Fraction


@dataclass(frozen=True)
class TerminalEvent:
    """Terminal event; ``proceeds_per_share is None`` means unknown proceeds (C12)."""

    asset: str
    effective_date: str
    proceeds_per_share: Fraction | None
    recovery_scenarios: tuple[RecoveryScenario, ...]


@dataclass(frozen=True)
class Target:
    """Target weights of pre-trade equity decided at the close of ``decision_date`` (C01, C03).

    ``segment`` (C24, v1.3) is the segment tag, ``None`` when the key is absent; a scenario is
    segmented iff some target has it. ``portfolio_label`` (C24) is only meaningful on a segmented
    target (``None`` = absent or ``null``).
    """

    decision_date: str
    weights: Mapping[str, Fraction]
    segment: str | None = None
    portfolio_label: str | None = None


@dataclass(frozen=True)
class SegmentSpec:
    """One segment of the plan (C27 rule 1): a maximal run of consecutive targets, equal tags."""

    segment_id: int
    tag: str
    opened_by_decision_date: str
    #: Listed session whose open executes the segment's first target (boundary, C27 rule 2).
    opened_at_session: str
    #: Execution session of the next segment's first target; ``None`` for the last segment.
    closed_at_session: str | None
    decision_dates: tuple[str, ...]

    @property
    def is_flat(self) -> bool:
        """True for a ``FLAT_UNAVAILABLE`` segment."""
        return self.tag == FLAT_SEGMENT_TAG


@dataclass(frozen=True)
class SegmentPlan:
    """The segmentation of a segmented scenario, derived from its inputs only."""

    segments: tuple[SegmentSpec, ...]
    segment_id_by_decision_date: Mapping[str, int]

    def spec(self, segment_id: int) -> SegmentSpec:
        """The segment with the given 1-based id."""
        return self.segments[segment_id - 1]


@dataclass(frozen=True)
class FlatWindow:
    """The D77 window of one flat segment (C27 rule 2): U23's trigger scope (D77, D123).

    The window runs from the segment's execution session through the execution session of the next
    segment, inclusive; the end of the sample for the last segment.
    """

    segment_id: int
    execution_session: str
    end_session: str


#: D123(a): the proposed (user review pending) disposition of a corporate action whose position is
#: exactly zero across the event. The event itself is the asserted record; this string is the
#: fixture author's proposed engineering name (D123(a)), not a fixtured value.
RECORDED_INERT_ZERO_POSITION = "recorded_inert_zero_position"


def flat_windows(scenario: Scenario) -> tuple[FlatWindow, ...]:
    """The U23 window of every flat segment of ``scenario``; empty for an unsegmented run."""
    if not scenario.segmented:
        return ()
    plan = scenario.segment_plan()
    last_session = scenario.session_dates[-1]
    return tuple(
        FlatWindow(
            segment_id=spec.segment_id,
            execution_session=spec.opened_at_session,
            end_session=spec.closed_at_session or last_session,
        )
        for spec in plan.segments
        if spec.is_flat
    )


def flat_window_of(windows: tuple[FlatWindow, ...], day: str) -> FlatWindow | None:
    """The flat window containing ``day`` (inclusive window, D77), or ``None``."""
    for window in windows:
        if window.execution_session <= day <= window.end_session:
            return window
    return None


@dataclass(frozen=True)
class FillOverride:
    """An order that does not fill although a quote exists (C13)."""

    session: str
    asset: str
    reason_code: str


@dataclass(frozen=True)
class Scenario:
    """Validated scenario inputs. Immutable; contains nothing from ``expected``."""

    name: str
    currency: str
    starting_cash: Fraction
    cost_rate: CostRate
    borrow_rate_daily: Fraction
    #: Declared provenance of historical borrow availability and fees (C17, v1.1); ``None`` means
    #: no evidence. The content is opaque to the engines.
    borrow_data_provenance: str | None
    cash_rate_daily: Fraction
    portfolio_label: str | None
    assets: tuple[Asset, ...]
    sessions: tuple[Session, ...]
    dividends: tuple[Dividend, ...]
    splits: tuple[Split, ...]
    terminal_events: tuple[TerminalEvent, ...]
    targets: tuple[Target, ...]
    fill_overrides: tuple[FillOverride, ...]

    @property
    def asset_ids(self) -> tuple[str, ...]:
        """Asset ids in declaration order (the order used in every event)."""
        return tuple(a.id for a in self.assets)

    @property
    def session_dates(self) -> tuple[str, ...]:
        """Listed session dates in order."""
        return tuple(s.date for s in self.sessions)

    def has_terminal_event_by(self, asset: str, session: str) -> bool:
        """True if a terminal event of ``asset`` has ``effective_date <= session`` (C23)."""
        return any(e.asset == asset and e.effective_date <= session for e in self.terminal_events)

    def execution_targets(self) -> dict[str, Target]:
        """Map each execution session (next listed after a decision date) to its target (C01)."""
        dates = self.session_dates
        return {dates[dates.index(t.decision_date) + 1]: t for t in self.targets}

    def decision_date_of(self, execution_session: str) -> str:
        """Return the decision date whose orders execute at ``execution_session``."""
        dates = self.session_dates
        return dates[dates.index(execution_session) - 1]

    @property
    def segmented(self) -> bool:
        """True iff at least one target has a ``segment`` key (C24)."""
        return any(t.segment is not None for t in self.targets)

    def segment_plan(self) -> SegmentPlan:
        """Segments as maximal runs of equal tags in decision-date order (C27 rule 1, B27).

        Raises:
            ValueError: if the scenario is not segmented.
        """
        if not self.segmented:
            raise ValueError("segment_plan needs a segmented scenario")
        dates = self.session_dates
        ordered = sorted(self.targets, key=lambda t: t.decision_date)
        tags: list[str] = []
        decisions: list[list[str]] = []
        id_by_decision: dict[str, int] = {}
        for target in ordered:
            tag = target.segment
            if tag is None:  # unreachable after validation; refuse rather than guess
                raise ValueError(f"target {target.decision_date} has no segment tag")
            if not tags or tags[-1] != tag:
                tags.append(tag)
                decisions.append([])
            decisions[-1].append(target.decision_date)
            id_by_decision[target.decision_date] = len(tags)

        def exec_session(decision_date: str) -> str:
            return dates[dates.index(decision_date) + 1]

        specs = tuple(
            SegmentSpec(
                segment_id=i + 1,
                tag=tags[i],
                opened_by_decision_date=decisions[i][0],
                opened_at_session=exec_session(decisions[i][0]),
                closed_at_session=exec_session(decisions[i + 1][0]) if i + 1 < len(tags) else None,
                decision_dates=tuple(decisions[i]),
            )
            for i in range(len(tags))
        )
        return SegmentPlan(specs, MappingProxyType(id_by_decision))

    def unfilled_override(self, session: str, asset: str) -> FillOverride | None:
        """Return the input override that blocks the fill of ``asset`` in ``session``, if any."""
        for override in self.fill_overrides:
            if override.session == session and override.asset == asset:
                return override
        return None


def result_labels(scenario: Scenario, *, short_held_at_close: bool) -> tuple[str, ...]:
    """The labels of a result, ascending in code-point order (C17, v1.1, decision D19).

    ``cost_scenario`` iff a short position is held at some close of the run (judged by the engine
    on realised holdings, passed in as ``short_held_at_close``) and ``borrow_data_provenance`` is
    absent; plus the declared ``portfolio_label`` (C14, C15). ``[G p.8]``: "If historical borrow
    availability and fees are absent, label the result a cost scenario, not an executable net
    equity strategy."
    """
    labels: set[str] = set()
    if scenario.portfolio_label is not None:
        labels.add(scenario.portfolio_label)
    if short_held_at_close and scenario.borrow_data_provenance is None:
        labels.add(COST_SCENARIO_LABEL)
    return tuple(sorted(labels))


# ------------------------------------------------------------------------------------------
# Exact YAML reader
# ------------------------------------------------------------------------------------------


def _feature_error(message: str) -> ScenarioSchemaError:
    return ScenarioSchemaError(SchemaCode.YAML_FEATURE_NOT_ALLOWED, message)


class _ExactLoader(yaml.SafeLoader):
    """SafeLoader restricted to the plain subset the fixture schema uses (SCHEMA section 1)."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            raise _feature_error("YAML aliases are not allowed")
        event = self.peek_event()  # type: ignore[no-untyped-call]
        if getattr(event, "anchor", None) is not None:
            raise _feature_error("YAML anchors are not allowed")
        if getattr(event, "tag", None) is not None:
            raise _feature_error("explicit YAML tags are not allowed")
        return super().compose_node(parent, index)

    def construct_mapping(self, node: Any, deep: bool = False) -> dict[Any, Any]:
        if isinstance(node, yaml.MappingNode):
            seen: set[Any] = set()
            for key_node, _value_node in node.value:
                if key_node.tag == "tag:yaml.org,2002:merge":
                    raise _feature_error("YAML merge keys are not allowed")
                key = self.construct_object(key_node, deep=True)
                if not isinstance(key, str):
                    raise ScenarioSchemaError(
                        SchemaCode.WRONG_TYPE, f"mapping keys must be strings, got {key!r}"
                    )
                if key in seen:
                    raise ScenarioSchemaError(SchemaCode.DUPLICATE_KEY, f"duplicate key {key!r}")
                seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _construct_number(loader: yaml.SafeLoader, node: Any) -> Decimal:
    text = loader.construct_scalar(node)
    if not isinstance(text, str) or _NUMBER_TEXT.fullmatch(text) is None:
        raise ScenarioSchemaError(
            SchemaCode.NOT_A_NUMBER,
            f"{text!r} is not a plain decimal literal (no exponent, underscore, base prefix, "
            "leading zero or special value)",
        )
    return Decimal(text)


def _reject_timestamp(loader: yaml.SafeLoader, node: Any) -> Any:
    raise ScenarioSchemaError(
        SchemaCode.UNQUOTED_DATE,
        f'date {loader.construct_scalar(node)!r} must be a quoted string "YYYY-MM-DD"',
    )


_ExactLoader.add_constructor("tag:yaml.org,2002:int", _construct_number)
_ExactLoader.add_constructor("tag:yaml.org,2002:float", _construct_number)
_ExactLoader.add_constructor("tag:yaml.org,2002:timestamp", _reject_timestamp)


def load_yaml_exact_text(text: str) -> Any:
    """Parse YAML text with exact decimals (``Decimal``) for every number.

    Raises:
        ScenarioSchemaError: on a YAML syntax error, a feature outside the allowed subset, or
            nesting so deep that the parser would hit the recursion limit (``YAML_TOO_DEEP``).
    """
    try:
        return yaml.load(text, Loader=_ExactLoader)  # noqa: S506 (restricted SafeLoader subclass)
    except yaml.YAMLError as exc:
        raise ScenarioSchemaError(SchemaCode.YAML_SYNTAX, str(exc).replace("\n", " ")) from exc
    except RecursionError as exc:
        raise ScenarioSchemaError(
            SchemaCode.YAML_TOO_DEEP, "YAML nesting is too deep for the scenario schema"
        ) from exc


def load_yaml_exact(path: str | Path) -> Any:
    """Read ``path`` (UTF-8) and parse it as :func:`load_yaml_exact_text`.

    Raises:
        ScenarioSchemaError: if the file is too large, not UTF-8, or not in the allowed subset.
    """
    file_path = Path(path)
    size = file_path.stat().st_size
    if size > MAX_SCENARIO_BYTES:
        raise ScenarioSchemaError(
            SchemaCode.BAD_VALUE, f"{file_path.name} is {size} bytes, limit {MAX_SCENARIO_BYTES}"
        )
    try:
        text = file_path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ScenarioSchemaError(SchemaCode.YAML_SYNTAX, f"{file_path.name} is not UTF-8") from exc
    return load_yaml_exact_text(text)


# ------------------------------------------------------------------------------------------
# Field-level validators
# ------------------------------------------------------------------------------------------


def _schema(code: SchemaCode, message: str, location: str) -> ScenarioSchemaError:
    return ScenarioSchemaError(code, message, location)


def _unsupported(code: UnsupportedCode, message: str, location: str) -> UnsupportedScenarioError:
    return UnsupportedScenarioError(code, message, location)


def _mapping(raw: object, location: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise _schema(
            SchemaCode.WRONG_TYPE, f"expected a mapping, got {type(raw).__name__}", location
        )
    return raw


def _sequence(raw: object, location: str) -> Sequence[Any]:
    if not isinstance(raw, list):
        raise _schema(SchemaCode.WRONG_TYPE, f"expected a list, got {type(raw).__name__}", location)
    return raw


def _text(raw: object, location: str) -> str:
    if not isinstance(raw, str) or not raw:
        raise _schema(SchemaCode.WRONG_TYPE, "expected a non-empty string", location)
    return raw


def _number(raw: object, location: str) -> Fraction:
    """Exact number from ``int`` or ``Decimal``; booleans and binary floats are rejected."""
    if isinstance(raw, bool):
        raise _schema(SchemaCode.WRONG_TYPE, "expected a number, got a boolean", location)
    if isinstance(raw, float):
        raise _schema(
            SchemaCode.FLOAT_NOT_ALLOWED,
            "binary floats are not accepted; supply a decimal literal (Decimal) or int",
            location,
        )
    if isinstance(raw, int):
        return Fraction(raw)
    if isinstance(raw, Decimal):
        if not raw.is_finite():
            raise _schema(SchemaCode.NOT_A_NUMBER, "non-finite number", location)
        return Fraction(raw)
    raise _schema(SchemaCode.WRONG_TYPE, f"expected a number, got {type(raw).__name__}", location)


def _decimal_text(raw: object) -> str:
    """The number as written (``0.0``, ``0.5``), used to name recovery scenarios."""
    if isinstance(raw, Decimal):
        return format(raw, "f")
    return str(raw)


def _date_text(raw: object, location: str) -> str:
    if not isinstance(raw, str):
        raise _schema(SchemaCode.WRONG_TYPE, "dates must be quoted strings", location)
    if _DATE_TEXT.fullmatch(raw) is None:
        raise _schema(SchemaCode.BAD_DATE, f"{raw!r} is not YYYY-MM-DD", location)
    try:
        _date.fromisoformat(raw)
    except ValueError as exc:
        raise _schema(SchemaCode.BAD_DATE, f"{raw!r} is not a calendar date", location) from exc
    return raw


def _check_keys(
    mapping: Mapping[str, Any],
    location: str,
    *,
    required: Sequence[str],
    optional: Sequence[str] = (),
    unsupported: Mapping[str, UnsupportedCode] | None = None,
) -> None:
    """Reject unsupported (named), unknown and missing keys, in a deterministic order."""
    known = set(required) | set(optional)
    for key in sorted(mapping):
        if key in known:
            continue
        if unsupported is not None and key in unsupported:
            raise _unsupported(
                unsupported[key],
                f"key {key!r} requests a case the approved conventions leave out of scope",
                f"{location}.{key}",
            )
        raise _schema(SchemaCode.UNKNOWN_KEY, f"unknown key {key!r}", f"{location}.{key}")
    for key in required:
        if key not in mapping:
            raise _schema(SchemaCode.MISSING_KEY, f"missing required key {key!r}", location)


_INPUT_UNSUPPORTED: Final[dict[str, UnsupportedCode]] = {
    "max_stale_sessions": UnsupportedCode.U3_STALE_AGE_RULE,
    "max_stale_age": UnsupportedCode.U3_STALE_AGE_RULE,
    "stale_forced_exit": UnsupportedCode.U3_STALE_AGE_RULE,
    "withholding_tax": UnsupportedCode.U5_DIVIDEND_VARIANT,
    "dividend_pay_date_mode": UnsupportedCode.U5_DIVIDEND_VARIANT,
    "special_dividends": UnsupportedCode.U5_DIVIDEND_VARIANT,
    "stock_dividends": UnsupportedCode.U5_DIVIDEND_VARIANT,
    "spin_offs": UnsupportedCode.U5_DIVIDEND_VARIANT,
    "calendar_day_borrow": UnsupportedCode.U7_BORROW_VARIANT,
    "hard_to_borrow_fee": UnsupportedCode.U7_BORROW_VARIANT,
    "short_rebate_rate": UnsupportedCode.U7_BORROW_VARIANT,
    "cash_interest_rate": UnsupportedCode.U7_CASH_INTEREST,
    "partial_fills": UnsupportedCode.U8_PARTIAL_FILL,
    "liquidity_cap": UnsupportedCode.U8_LIQUIDITY_OR_RETRY,
    "participation_cap": UnsupportedCode.U8_LIQUIDITY_OR_RETRY,
    "order_retry": UnsupportedCode.U8_LIQUIDITY_OR_RETRY,
    "external_flows": UnsupportedCode.U10_EXTERNAL_FLOWS,
    "deposits": UnsupportedCode.U10_EXTERNAL_FLOWS,
    "withdrawals": UnsupportedCode.U10_EXTERNAL_FLOWS,
    "cost_scenarios": UnsupportedCode.U11_COST_SCENARIO,
    "cost_multiplier": UnsupportedCode.U11_COST_SCENARIO,
    "max_gross_exposure": UnsupportedCode.U12_LEVERAGE_CAP,
    "max_net_exposure": UnsupportedCode.U12_LEVERAGE_CAP,
    "leverage_cap": UnsupportedCode.U12_LEVERAGE_CAP,
    "concentration_cap": UnsupportedCode.U12_LEVERAGE_CAP,
}
_DIVIDEND_UNSUPPORTED: Final[dict[str, UnsupportedCode]] = {
    "pay_date": UnsupportedCode.U5_DIVIDEND_VARIANT,
    "withholding_tax": UnsupportedCode.U5_DIVIDEND_VARIANT,
    "dividend_type": UnsupportedCode.U5_DIVIDEND_VARIANT,
    "special": UnsupportedCode.U5_DIVIDEND_VARIANT,
    "stock": UnsupportedCode.U5_DIVIDEND_VARIANT,
    "in_kind": UnsupportedCode.U5_DIVIDEND_VARIANT,
}
_SPLIT_UNSUPPORTED: Final[dict[str, UnsupportedCode]] = {
    "cash_in_lieu": UnsupportedCode.U9_REVERSE_OR_FRACTIONAL_SPLIT,
}
_TERMINAL_UNSUPPORTED: Final[dict[str, UnsupportedCode]] = {
    "proceeds_date": UnsupportedCode.U4_PROCEEDS_AFTER_TERMINAL_DATE,
    "partial_proceeds": UnsupportedCode.U4_PARTIAL_OR_CONTINGENT_PROCEEDS,
    "contingent_proceeds": UnsupportedCode.U4_PARTIAL_OR_CONTINGENT_PROCEEDS,
}
_OVERRIDE_UNSUPPORTED: Final[dict[str, UnsupportedCode]] = {
    "fill_fraction": UnsupportedCode.U8_PARTIAL_FILL,
    "retry": UnsupportedCode.U8_LIQUIDITY_OR_RETRY,
}


# ------------------------------------------------------------------------------------------
# Block parsers
# ------------------------------------------------------------------------------------------


def _parse_borrow_provenance(raw: object, location: str) -> str | None:
    """Absent or ``null`` is "no evidence"; otherwise a non-blank string (U13)."""
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise _unsupported(
            UnsupportedCode.U13_INVALID_BORROW_PROVENANCE,
            "borrow_data_provenance must be absent, null, or a non-empty string that names the "
            f"declared source of borrow availability and fees; got {raw!r} (U13)",
            location,
        )
    return raw


def _parse_cost_rate(raw: object, location: str) -> CostRate:
    m = _mapping(raw, location)
    _check_keys(m, location, required=("fee", "half_spread", "slippage", "total"))
    values = {
        k: _number(m[k], f"{location}.{k}") for k in ("fee", "half_spread", "slippage", "total")
    }
    for key, value in values.items():
        if value < 0:
            raise _schema(
                SchemaCode.BAD_VALUE, "a cost rate cannot be negative", f"{location}.{key}"
            )
    if values["total"] != values["fee"] + values["half_spread"] + values["slippage"]:
        raise _schema(
            SchemaCode.COST_RATE_INCONSISTENT,
            "total must equal fee + half_spread + slippage ([G p.18])",
            location,
        )
    return CostRate(values["fee"], values["half_spread"], values["slippage"], values["total"])


def _parse_assets(raw: object, location: str) -> tuple[Asset, ...]:
    items = _sequence(raw, location)
    if not items:
        raise _schema(SchemaCode.BAD_VALUE, "at least one asset is required", location)
    assets: list[Asset] = []
    for i, item in enumerate(items):
        loc = f"{location}[{i}]"
        m = _mapping(item, loc)
        _check_keys(m, loc, required=("id", "price_basis"))
        asset_id = _text(m["id"], f"{loc}.id")
        basis = _text(m["price_basis"], f"{loc}.price_basis")
        if basis not in KNOWN_PRICE_BASES:
            raise _schema(
                SchemaCode.BAD_VALUE,
                f"unknown price_basis {basis!r}; known: {sorted(KNOWN_PRICE_BASES)}",
                f"{loc}.price_basis",
            )
        if any(a.id == asset_id for a in assets):
            raise _schema(SchemaCode.DUPLICATE_ID, f"duplicate asset id {asset_id!r}", loc)
        assets.append(Asset(asset_id, basis))
    return tuple(assets)


def _parse_quote(raw: object, location: str) -> Quote:
    m = _mapping(raw, location)
    _check_keys(m, location, required=("open", "close"), optional=("missing_reason",))
    open_raw, close_raw = m["open"], m["close"]
    reason_raw = m.get("missing_reason")
    if (open_raw is None) != (close_raw is None):
        raise _unsupported(
            UnsupportedCode.U2_HALF_MISSING_QUOTE,
            "open and close must both be present or both be null",
            location,
        )
    if open_raw is None:
        if reason_raw is None:
            raise _schema(
                SchemaCode.MISSING_REASON_REQUIRED,
                "a missing quote needs a missing_reason from the [G p.7] list (never zero)",
                location,
            )
        reason = _text(reason_raw, f"{location}.missing_reason")
        if reason not in MISSING_REASONS:
            raise _schema(
                SchemaCode.UNKNOWN_MISSING_REASON,
                f"{reason!r} is not one of {sorted(MISSING_REASONS)}",
                f"{location}.missing_reason",
            )
        return Quote(None, None, reason)
    if reason_raw is not None:
        raise _schema(
            SchemaCode.MISSING_REASON_UNEXPECTED,
            "missing_reason given for a present quote",
            location,
        )
    open_px = _number(open_raw, f"{location}.open")
    close_px = _number(close_raw, f"{location}.close")
    if open_px <= 0 or close_px <= 0:
        raise _schema(SchemaCode.NON_POSITIVE_PRICE, "prices must be strictly positive", location)
    return Quote(open_px, close_px, None)


def _parse_sessions(raw: object, asset_ids: tuple[str, ...], location: str) -> tuple[Session, ...]:
    items = _sequence(raw, location)
    if not items:
        raise _schema(SchemaCode.BAD_VALUE, "at least one session is required", location)
    sessions: list[Session] = []
    for i, item in enumerate(items):
        loc = f"{location}[{i}]"
        m = _mapping(item, loc)
        _check_keys(m, loc, required=("date", "quotes"))
        day = _date_text(m["date"], f"{loc}.date")
        if sessions and day <= sessions[-1].date:
            raise _schema(
                SchemaCode.SESSIONS_NOT_INCREASING,
                f"{day} does not come after {sessions[-1].date}",
                f"{loc}.date",
            )
        quotes_raw = _mapping(m["quotes"], f"{loc}.quotes")
        if set(quotes_raw) != set(asset_ids):
            raise _schema(
                SchemaCode.QUOTE_ASSET_MISMATCH,
                f"quotes must cover exactly the declared assets {list(asset_ids)}, "
                f"got {sorted(quotes_raw)}",
                f"{loc}.quotes",
            )
        quotes = {a: _parse_quote(quotes_raw[a], f"{loc}.quotes.{a}") for a in asset_ids}
        sessions.append(Session(day, MappingProxyType(quotes)))
    return tuple(sessions)


def _known_asset(raw: object, asset_ids: tuple[str, ...], location: str) -> str:
    asset = _text(raw, location)
    if asset not in asset_ids:
        raise _schema(SchemaCode.UNKNOWN_ASSET, f"{asset!r} is not a declared asset", location)
    return asset


def _listed_date(raw: object, dates: tuple[str, ...], location: str) -> str:
    day = _date_text(raw, location)
    if day not in dates:
        raise _schema(SchemaCode.UNLISTED_DATE, f"{day} is not a listed session (C21)", location)
    return day


def _parse_dividends(
    raw: object, asset_ids: tuple[str, ...], dates: tuple[str, ...], location: str
) -> tuple[Dividend, ...]:
    out: list[Dividend] = []
    for i, item in enumerate(_sequence(raw, location)):
        loc = f"{location}[{i}]"
        m = _mapping(item, loc)
        _check_keys(
            m,
            loc,
            required=("asset", "ex_date", "amount_per_share"),
            unsupported=_DIVIDEND_UNSUPPORTED,
        )
        asset = _known_asset(m["asset"], asset_ids, f"{loc}.asset")
        ex_date = _listed_date(m["ex_date"], dates, f"{loc}.ex_date")
        amount = _number(m["amount_per_share"], f"{loc}.amount_per_share")
        if amount <= 0:
            raise _schema(
                SchemaCode.BAD_VALUE,
                "dividend per share must be positive",
                f"{loc}.amount_per_share",
            )
        if any(d.asset == asset and d.ex_date == ex_date for d in out):
            raise _schema(
                SchemaCode.DUPLICATE_CORPORATE_ACTION,
                f"second dividend for {asset} on {ex_date} (special dividends are U5)",
                loc,
            )
        out.append(Dividend(asset, ex_date, amount))
    return tuple(out)


def _parse_splits(
    raw: object, asset_ids: tuple[str, ...], dates: tuple[str, ...], location: str
) -> tuple[Split, ...]:
    out: list[Split] = []
    for i, item in enumerate(_sequence(raw, location)):
        loc = f"{location}[{i}]"
        m = _mapping(item, loc)
        _check_keys(
            m,
            loc,
            required=("asset", "effective_date", "ratio_new_shares_per_old"),
            unsupported=_SPLIT_UNSUPPORTED,
        )
        asset = _known_asset(m["asset"], asset_ids, f"{loc}.asset")
        effective = _listed_date(m["effective_date"], dates, f"{loc}.effective_date")
        ratio = _number(m["ratio_new_shares_per_old"], f"{loc}.ratio_new_shares_per_old")
        if ratio <= 0:
            raise _schema(
                SchemaCode.BAD_VALUE,
                "split ratio must be positive",
                f"{loc}.ratio_new_shares_per_old",
            )
        if ratio.denominator != 1 or ratio < 1:
            raise _unsupported(
                UnsupportedCode.U9_REVERSE_OR_FRACTIONAL_SPLIT,
                f"split ratio {ratio} is a reverse or fractional split; only integer ratios >= 1",
                f"{loc}.ratio_new_shares_per_old",
            )
        if any(s.asset == asset and s.effective_date == effective for s in out):
            raise _schema(
                SchemaCode.DUPLICATE_CORPORATE_ACTION,
                f"second split for {asset} on {effective}",
                loc,
            )
        out.append(Split(asset, effective, ratio))
    return tuple(out)


def _parse_terminal_events(
    raw: object, asset_ids: tuple[str, ...], dates: tuple[str, ...], location: str
) -> tuple[TerminalEvent, ...]:
    out: list[TerminalEvent] = []
    for i, item in enumerate(_sequence(raw, location)):
        loc = f"{location}[{i}]"
        m = _mapping(item, loc)
        _check_keys(
            m,
            loc,
            required=("asset", "effective_date", "proceeds_per_share", "recovery_scenarios"),
            unsupported=_TERMINAL_UNSUPPORTED,
        )
        asset = _known_asset(m["asset"], asset_ids, f"{loc}.asset")
        effective = _listed_date(m["effective_date"], dates, f"{loc}.effective_date")
        if any(t.asset == asset for t in out):
            raise _schema(
                SchemaCode.DUPLICATE_CORPORATE_ACTION, f"second terminal event for {asset}", loc
            )
        proceeds: Fraction | None = None
        if m["proceeds_per_share"] is not None:
            proceeds = _number(m["proceeds_per_share"], f"{loc}.proceeds_per_share")
            if proceeds < 0:
                raise _schema(
                    SchemaCode.BAD_VALUE, "proceeds cannot be negative", f"{loc}.proceeds_per_share"
                )
        scenarios = _parse_recovery_scenarios(
            m["recovery_scenarios"], proceeds, f"{loc}.recovery_scenarios"
        )
        out.append(TerminalEvent(asset, effective, proceeds, scenarios))
    return tuple(out)


def _parse_recovery_scenarios(
    raw: object, proceeds: Fraction | None, location: str
) -> tuple[RecoveryScenario, ...]:
    items = _sequence(raw, location)
    if proceeds is not None:
        if items:
            raise _schema(
                SchemaCode.RECOVERY_SCENARIOS_UNEXPECTED,
                "recovery_scenarios must be empty when proceeds are known",
                location,
            )
        return ()
    if not items:
        raise _schema(
            SchemaCode.RECOVERY_SCENARIOS_REQUIRED,
            "unknown proceeds need at least one recovery scenario (C12, [G p.8])",
            location,
        )
    scenarios: list[RecoveryScenario] = []
    for j, item in enumerate(items):
        loc = f"{location}[{j}]"
        fraction = _number(item, loc)
        if not 0 <= fraction <= 1:
            raise _schema(
                SchemaCode.RECOVERY_FRACTION_RANGE,
                "a recovery fraction of the last valid close must lie in [0, 1]",
                loc,
            )
        key = f"recovery_{_decimal_text(item)}"
        if any(s.key == key or s.fraction == fraction for s in scenarios):
            raise _schema(SchemaCode.DUPLICATE_ID, f"duplicate recovery scenario {key}", loc)
        scenarios.append(RecoveryScenario(key, fraction))
    return tuple(scenarios)


def _parse_targets(
    raw: object, asset_ids: tuple[str, ...], dates: tuple[str, ...], location: str
) -> tuple[Target, ...]:
    out: list[Target] = []
    items = _sequence(raw, location)
    # C24: a scenario is segmented iff some target has the ``segment`` key; only then is a
    # target-level ``portfolio_label`` known (otherwise it is an unknown key, exactly as in v1.2).
    segmented = any(isinstance(item, Mapping) and "segment" in item for item in items)
    optional = ("segment", "portfolio_label") if segmented else ("segment",)
    for i, item in enumerate(items):
        loc = f"{location}[{i}]"
        m = _mapping(item, loc)
        _check_keys(m, loc, required=("decision_date", "weights"), optional=optional)
        decision = _listed_date(m["decision_date"], dates, f"{loc}.decision_date")
        if decision == dates[-1]:
            raise _schema(
                SchemaCode.DECISION_WITHOUT_EXECUTION_SESSION,
                f"decision date {decision} has no later listed session (C01)",
                f"{loc}.decision_date",
            )
        if any(t.decision_date == decision for t in out):
            raise _schema(
                SchemaCode.DUPLICATE_DECISION_DATE, f"two targets for decision date {decision}", loc
            )
        weights_raw = _mapping(m["weights"], f"{loc}.weights")
        weights: dict[str, Fraction] = {}
        for asset in sorted(weights_raw):
            _known_asset(asset, asset_ids, f"{loc}.weights.{asset}")
            weights[asset] = _number(weights_raw[asset], f"{loc}.weights.{asset}")
        segment: str | None = None
        if "segment" in m:
            if not isinstance(m["segment"], str):
                raise _schema(
                    SchemaCode.WRONG_TYPE,
                    f"segment must be a string tag, got {type(m['segment']).__name__} (B28)",
                    f"{loc}.segment",
                )
            segment = m["segment"]
        target_label: str | None = None
        if m.get("portfolio_label") is not None:
            target_label = _text(m["portfolio_label"], f"{loc}.portfolio_label")
        out.append(Target(decision, MappingProxyType(weights), segment, target_label))
    return tuple(out)


def _parse_fill_overrides(
    raw: object,
    asset_ids: tuple[str, ...],
    sessions: tuple[Session, ...],
    targets: tuple[Target, ...],
    location: str,
) -> tuple[FillOverride, ...]:
    dates = tuple(s.date for s in sessions)
    execution_sessions = {dates[dates.index(t.decision_date) + 1] for t in targets}
    out: list[FillOverride] = []
    for i, item in enumerate(_sequence(raw, location)):
        loc = f"{location}[{i}]"
        m = _mapping(item, loc)
        _check_keys(
            m,
            loc,
            required=("session", "asset", "status", "reason_code"),
            unsupported=_OVERRIDE_UNSUPPORTED,
        )
        session = _listed_date(m["session"], dates, f"{loc}.session")
        asset = _known_asset(m["asset"], asset_ids, f"{loc}.asset")
        status = _text(m["status"], f"{loc}.status")
        if status != "unfilled":
            raise _unsupported(
                UnsupportedCode.U8_PARTIAL_FILL,
                f"fill status {status!r}: only all-or-nothing 'unfilled' is modelled (C13)",
                f"{loc}.status",
            )
        reason = _text(m["reason_code"], f"{loc}.reason_code")
        if reason not in MISSING_REASONS:
            raise _schema(
                SchemaCode.UNKNOWN_MISSING_REASON,
                f"{reason!r} is not one of {sorted(MISSING_REASONS)}",
                f"{loc}.reason_code",
            )
        if session not in execution_sessions:
            raise _schema(
                SchemaCode.OVERRIDE_NOT_APPLICABLE, f"{session} is not an execution session", loc
            )
        quote = sessions[dates.index(session)].quotes[asset]
        if quote.is_missing:
            raise _schema(
                SchemaCode.OVERRIDE_NOT_APPLICABLE,
                f"{asset} has no quote on {session}: the order is blocked, not unfilled",
                loc,
            )
        if any(o.session == session and o.asset == asset for o in out):
            raise _schema(SchemaCode.DUPLICATE_ID, f"two overrides for {asset} on {session}", loc)
        out.append(FillOverride(session, asset, reason))
    return tuple(out)


# ------------------------------------------------------------------------------------------
# Cross-checks
# ------------------------------------------------------------------------------------------


def _cross_check(scenario: Scenario) -> None:
    """Whole-scenario rules, in a fixed order: C08 first, then the semantic U-codes."""
    dividend_assets = {d.asset for d in scenario.dividends}
    # C08 / P11: reject before anything else; no partial run, no silent drop of the dividend.
    for asset in scenario.assets:
        guard_against_double_counted_dividend(
            asset.id,
            asset.price_basis,
            asset.id in dividend_assets,
            f"inputs.assets[{asset.id}]",
        )
    for asset in scenario.assets:
        if asset.price_basis != RAW_PRICE_BASIS:
            raise _unsupported(
                UnsupportedCode.U6_NON_RAW_PRICE_BASIS,
                f"asset {asset.id} has price_basis {asset.price_basis!r}; the account simulator "
                "accepts only raw prices (C02)",
                f"inputs.assets[{asset.id}]",
            )
    # U5 (same-day split and dividend) is resolved by controller decision D112 and implemented by
    # both engines: the split applies FIRST and the dividend is paid on the post-split count at
    # the vendor's post-split amount (fixture 19, conventions v1.4). The other U5 limbs (pay-date,
    # withholding, stock, special and in-kind dividends, spin-offs) remain key-level rejections
    # under ``U5_DIVIDEND_VARIANT``, and reverse or fractional split ratios under
    # ``U9_REVERSE_OR_FRACTIONAL_SPLIT``.
    if scenario.segmented:
        _check_segments(scenario)
    else:
        _check_portfolio_label(scenario)
    _check_terminal_events(scenario)
    _check_terminated_targets(scenario)
    if scenario.segmented:
        _check_segmented_actions(scenario)


def _check_portfolio_label(scenario: Scenario) -> None:
    """A declared portfolio label must match the exposure of every target (C14, C15, [G p.9]).

    Strict rule (decision D52, closes O2), exact ``Fraction`` arithmetic, no tolerance:

    * ``FUNDED_RESEARCH_PORTFOLIO``: gross exposure exactly 1 and net exactly 0 (+0.5 / -0.5 legs);
    * ``ECONOMIC_FACTOR_SPREAD``: gross exposure exactly 2 AND net exactly 0 (unit long minus
      unit short).

    The rule holds for EVERY target of a labelled scenario. A flat (all-zero) target, e.g. an
    exit, has gross 0 and is therefore rejected: an end-of-sample liquidation is reported
    separately and never relabelled. A labelled scenario without any target never takes the
    exposure it claims and is rejected as well.
    """
    label = scenario.portfolio_label
    if label is None:
        return
    required = PORTFOLIO_GROSS_EXPOSURE[label]
    if not scenario.targets:
        raise _schema(
            SchemaCode.PORTFOLIO_LABEL_EXPOSURE_MISMATCH,
            f"portfolio_label {label} claims gross exposure {required} and net 0 but the "
            "scenario has no target",
            "inputs.targets",
        )
    for i, target in enumerate(scenario.targets):
        problem = _label_exposure_problem(label, target.weights)
        if problem is not None:
            raise _schema(
                SchemaCode.PORTFOLIO_LABEL_EXPOSURE_MISMATCH,
                f"target for decision date {target.decision_date}: {problem} ([G p.9])",
                f"inputs.targets[{i}]",
            )


def target_gross_net(weights: Mapping[str, Fraction]) -> tuple[Fraction, Fraction]:
    """Exact gross (sum of absolute weights) and net (sum of weights) exposure of a target."""
    longs = sum((w for w in weights.values() if w > 0), Fraction(0))
    shorts = sum((-w for w in weights.values() if w < 0), Fraction(0))
    return longs + shorts, longs - shorts


def _label_exposure_problem(label: str, weights: Mapping[str, Fraction]) -> str | None:
    """Why a target does not satisfy its portfolio label (D52), or ``None`` if it does."""
    required = PORTFOLIO_GROSS_EXPOSURE[label]
    gross, net = target_gross_net(weights)
    if gross == 0:
        return (
            f"flat target (gross exposure is 0, net 0): {label} requires gross {required} "
            "and net 0 at every target, no flat exit inside a labelled scenario (D52)"
        )
    if gross != required:
        return f"gross exposure is {gross}, {label} requires {required}"
    if net != 0:
        return f"net exposure is {net}, {label} requires 0"
    return None


def _check_segments(scenario: Scenario) -> None:
    """C25: validation of a segmented scenario, whole-run rejection, in the fixed order (D73).

    Scenario-level ``portfolio_label`` is forbidden first (U15, B29); then per target, in input
    order: rule 1 missing tag, rule 2 unknown tag, then for a flat tag rule 3 (carries a label)
    before rule 4 (non-zero weight), for a labelled tag rule 5 (label conflict) before rule 6 (the
    strict D52 exposure); finally rule 7 (more than one portfolio label in the run). Gross and net
    are exact ``Fraction`` values, no tolerance.
    """
    if scenario.portfolio_label is not None:
        raise _schema(
            SchemaCode.SCENARIO_LABEL_IN_SEGMENTED_RUN,
            f"scenario-level portfolio_label {scenario.portfolio_label} is forbidden in a "
            "segmented scenario: the label of a labelled segment comes from its targets' "
            "segment tag (D73, U15)",
            "inputs.portfolio_label",
        )
    for i, target in enumerate(scenario.targets):
        loc = f"inputs.targets[{i}]"
        day, tag = target.decision_date, target.segment
        if tag is None:
            raise _schema(
                SchemaCode.SEGMENT_TAG_MISSING,
                f"target for decision date {day} has no segment tag in a segmented scenario; "
                "every target needs one (C25 rule 1)",
                loc,
            )
        if tag not in SEGMENT_TAGS:
            raise _schema(
                SchemaCode.SEGMENT_TAG_UNKNOWN,
                f"target for decision date {day} has segment tag {tag!r}; allowed: "
                f"{sorted(SEGMENT_TAGS)} (C25 rule 2)",
                f"{loc}.segment",
            )
        if tag == FLAT_SEGMENT_TAG:
            if target.portfolio_label is not None:
                raise _schema(
                    SchemaCode.FLAT_SEGMENT_CARRIES_LABEL,
                    f"target for decision date {day} is tagged {FLAT_SEGMENT_TAG} but carries the "
                    f"portfolio label {target.portfolio_label}: a flat period is never relabelled "
                    "(D69, C25 rule 3)",
                    f"{loc}.portfolio_label",
                )
            nonzero = sorted(a for a, w in target.weights.items() if w != 0)
            if nonzero:
                raise _schema(
                    SchemaCode.FLAT_SEGMENT_NONZERO_TARGET,
                    f"target for decision date {day} is tagged {FLAT_SEGMENT_TAG} but has a "
                    f"non-zero weight for {nonzero}: a flat target is all-zero (D63, D69, C25 "
                    "rule 4)",
                    f"{loc}.weights",
                )
            continue
        if target.portfolio_label is not None and target.portfolio_label != tag:
            raise _schema(
                SchemaCode.SEGMENT_LABEL_CONFLICT,
                f"target for decision date {day} has segment tag {tag} but portfolio_label "
                f"{target.portfolio_label} (C25 rule 5)",
                f"{loc}.portfolio_label",
            )
        problem = _label_exposure_problem(tag, target.weights)
        if problem is not None:
            raise _schema(
                SchemaCode.PORTFOLIO_LABEL_EXPOSURE_MISMATCH,
                f"target for decision date {day} (segment {tag}): {problem} (D52, C25 rule 6)",
                loc,
            )
    labels = sorted({t.segment for t in scenario.targets if t.segment in PORTFOLIO_LABELS})
    if len(labels) > 1:
        raise _schema(
            SchemaCode.SEGMENT_LABEL_MIXED,
            f"one account carries one portfolio label, found {labels} (D69, D73 U25, C25 rule 7)",
            "inputs.targets",
        )


def _check_segmented_actions(scenario: Scenario) -> None:
    """U23 (conventions v1.5, D123): the flat-window dispositions are decided at run time.

    Nothing in U23's window is rejected here any more except the UNRESOLVED terminal event, whose
    own ratified rule (C12/B33: a segmented run needs a single headline equity) already applies to
    every segmented run, window or not.

    A dividend, split or RESOLVED terminal event whose disposition depends on the REALISED position
    at the event (zero / held-then-exited / residual) cannot be judged from the inputs alone, so
    the engines decide it at run time: a zero position is recorded and economically inert
    (D123(a), fixture 19; C07(c) flow 0, C09 shares and marks, C11 proceeds 0 at zero shares), the
    decision-to-fill interior case is attributed to the OLD segment's ``prior_close_to_open`` leg
    (D123(b), fixture 19b), and a position that survives the flat exit raises
    ``U23_CORPORATE_ACTION_IN_FLAT_SEGMENT`` there (D123(c)(d)) - U23's stale-residual half, still
    unresolved until its own fixture exists.
    """
    for event in scenario.terminal_events:
        if event.proceeds_per_share is None:
            raise _unsupported(
                UnsupportedCode.U23_UNRESOLVED_TERMINAL_IN_SEGMENTED_RUN,
                f"terminal event of {event.asset} on {event.effective_date} has unknown proceeds: "
                "a segmented run needs a single headline equity for the segment legs (C27), which "
                "an unresolved terminal event removes (C12); unresolved (U23)",
                "inputs.terminal_events",
            )


def _check_terminated_targets(scenario: Scenario) -> None:
    """C23, targeted case: a non-zero target for an asset whose execution quote is terminated.

    Decidable from the inputs alone, so it is rejected at load. The held case depends on the
    realised holdings and is rejected at run time by both engines.
    """
    for execution_session, target in sorted(scenario.execution_targets().items()):
        session = next(s for s in scenario.sessions if s.date == execution_session)
        for asset in scenario.asset_ids:
            quote = session.quotes[asset]
            if (
                quote.missing_reason == "terminated"
                and target.weights.get(asset, Fraction(0)) != 0
                and not scenario.has_terminal_event_by(asset, execution_session)
            ):
                raise TerminatedWithoutEventError(asset, execution_session, "targeted")


def _check_terminal_events(scenario: Scenario) -> None:
    dates = scenario.session_dates
    for event in scenario.terminal_events:
        # C11: "There is no later quote (missing_reason: terminated)" (builder decision B9).
        for session in scenario.sessions:
            if session.date >= event.effective_date:
                quote = session.quotes[event.asset]
                if not quote.is_missing or quote.missing_reason != "terminated":
                    raise _schema(
                        SchemaCode.QUOTE_AFTER_TERMINATION,
                        f"{event.asset} must have a missing quote with reason 'terminated' on "
                        f"{session.date}, on or after its terminal event ({event.effective_date})",
                        f"inputs.sessions[{dates.index(session.date)}].quotes.{event.asset}",
                    )
        actions: list[Dividend | Split] = [*scenario.dividends, *scenario.splits]
        for action in actions:
            action_date = action.ex_date if isinstance(action, Dividend) else action.effective_date
            if action.asset == event.asset and action_date >= event.effective_date:
                raise _schema(
                    SchemaCode.BAD_VALUE,
                    f"corporate action for {event.asset} on {action_date}, on or after its "
                    f"terminal event ({event.effective_date})",
                    "inputs",
                )
    unresolved = [e for e in scenario.terminal_events if e.proceeds_per_share is None]
    if len(unresolved) > 1:
        raise _unsupported(
            UnsupportedCode.U4_MULTIPLE_UNRESOLVED_TERMINALS,
            "more than one terminal event with unknown proceeds: scenario combinations are "
            "not specified",
            "inputs.terminal_events",
        )
    for event in unresolved:
        for execution_session in scenario.execution_targets():
            if execution_session >= event.effective_date:
                raise _unsupported(
                    UnsupportedCode.U4_REBALANCE_AFTER_UNRESOLVED_TERMINAL,
                    f"an execution on {execution_session} falls on or after the unresolved "
                    f"terminal event of {event.asset} ({event.effective_date}); sizing equity "
                    "would depend on the recovery scenario (U4)",
                    "inputs.targets",
                )
        later: list[str] = [
            d.ex_date for d in scenario.dividends if d.ex_date > event.effective_date
        ]
        later += [
            s.effective_date for s in scenario.splits if s.effective_date > event.effective_date
        ]
        later += [
            t.effective_date
            for t in scenario.terminal_events
            if t.asset != event.asset and t.effective_date >= event.effective_date
        ]
        if later:
            raise _unsupported(
                UnsupportedCode.U4_ACTION_AFTER_UNRESOLVED_TERMINAL,
                f"corporate action(s) on {sorted(later)} after the unresolved terminal event of "
                f"{event.asset}: only the fixture-shaped case is specified (builder decision B8)",
                "inputs",
            )


# ------------------------------------------------------------------------------------------
# Entry points
# ------------------------------------------------------------------------------------------

_TOP_LEVEL_KEYS: Final = (
    "schema_version",
    "scenario",
    "description",
    "guide_refs",
    "conventions_used",
    "labels",
    "inputs",
    "expected",
    # v1.3 descriptive keys of the segment fixtures; never read (B35)
    "conventions_version",
    "regression_of",
)
_INPUT_REQUIRED: Final = (
    "currency",
    "starting_cash",
    "cost_rate",
    "borrow_rate_daily",
    "cash_rate_daily",
    "assets",
    "sessions",
    "dividends",
    "splits",
    "terminal_events",
    "targets",
    "fill_overrides",
)


def _check_session_calendar(dates: tuple[str, ...]) -> None:
    """``validate_sessions="nyse"``: every date is an NYSE session and none is missing.

    The calendar module is imported lazily so that the engine does not depend on it unless the
    check is requested.
    """
    from aiquant.calendar import nyse

    first, last = _date.fromisoformat(dates[0]), _date.fromisoformat(dates[-1])
    try:
        expected = nyse.sessions(first, last)
    except nyse.CalendarBoundsError as exc:
        raise _schema(SchemaCode.SESSION_NOT_NYSE, str(exc), "inputs.sessions") from exc
    expected_text = {d.isoformat() for d in expected}
    listed = set(dates)
    for i, day in enumerate(dates):
        if day not in expected_text:
            raise _schema(
                SchemaCode.SESSION_NOT_NYSE,
                f"{day} is not an NYSE session",
                f"inputs.sessions[{i}].date",
            )
    missing = sorted(expected_text - listed)
    if missing:
        raise _schema(
            SchemaCode.SESSION_GAP,
            f"the session list skips NYSE session(s) {missing[:5]}"
            f"{' ...' if len(missing) > 5 else ''} between {dates[0]} and {dates[-1]}; "
            'sparse lists are only allowed without validate_sessions="nyse" (C21)',
            "inputs.sessions",
        )


def parse_scenario(
    doc: object, *, expected_name: str | None = None, validate_sessions: str | None = None
) -> Scenario:
    """Validate a parsed scenario document and return the typed :class:`Scenario`.

    Only ``schema_version``, ``scenario`` and ``inputs`` are read; ``expected`` (and the purely
    descriptive keys) are not inspected.

    Args:
        doc: Mapping as returned by :func:`load_yaml_exact_text` (numbers are ``Decimal``/``int``).
        expected_name: If given, ``scenario`` must equal it (the file stem).
        validate_sessions: ``None`` (default): the session list is taken as given (C21, sparse
            lists allowed, as in fixtures 02, 03 and 08). ``"nyse"``: also require every date to
            be an NYSE session and the list to be contiguous.

    Raises:
        ValueError: for a ``validate_sessions`` value other than ``None`` or ``"nyse"``.
        DoubleCountedDividendError: code ``DOUBLE_COUNTED_DIVIDEND`` (C08).
        TerminatedWithoutEventError: code ``TERMINATED_WITHOUT_EVENT``, targeted case (C23).
        UnsupportedScenarioError: a case in U1-U12 or otherwise out of scope; ``code`` names it.
        ScenarioSchemaError: any malformed input; ``code`` names it, ``location`` locates it.
    """
    if validate_sessions not in SESSION_VALIDATION_MODES:
        raise ValueError(f"validate_sessions must be None or 'nyse', got {validate_sessions!r}")
    top = _mapping(doc, "<document>")
    _check_keys(
        top, "", required=("schema_version", "scenario", "inputs"), optional=_TOP_LEVEL_KEYS
    )
    if _number(top["schema_version"], "schema_version") != 1:
        raise _schema(SchemaCode.SCHEMA_VERSION, "schema_version must be 1", "schema_version")
    name = _text(top["scenario"], "scenario")
    if expected_name is not None and name != expected_name:
        raise _schema(
            SchemaCode.SCENARIO_NAME_MISMATCH,
            f"scenario {name!r} does not match file name {expected_name!r}",
            "scenario",
        )
    inputs = _mapping(top["inputs"], "inputs")
    _check_keys(
        inputs,
        "inputs",
        required=_INPUT_REQUIRED,
        optional=("portfolio_label", "borrow_data_provenance"),
        unsupported=_INPUT_UNSUPPORTED,
    )
    if inputs["currency"] != "USD":
        raise _schema(SchemaCode.CURRENCY_NOT_USD, "USD only (C20)", "inputs.currency")
    starting_cash = _number(inputs["starting_cash"], "inputs.starting_cash")
    if starting_cash <= 0:
        raise _schema(
            SchemaCode.BAD_VALUE, "starting_cash must be positive", "inputs.starting_cash"
        )
    cost_rate = _parse_cost_rate(inputs["cost_rate"], "inputs.cost_rate")
    borrow = _number(inputs["borrow_rate_daily"], "inputs.borrow_rate_daily")
    if borrow < 0:
        raise _schema(
            SchemaCode.BAD_VALUE, "borrow_rate_daily cannot be negative", "inputs.borrow_rate_daily"
        )
    provenance = _parse_borrow_provenance(
        inputs.get("borrow_data_provenance"), "inputs.borrow_data_provenance"
    )
    cash_rate = _number(inputs["cash_rate_daily"], "inputs.cash_rate_daily")
    if cash_rate != 0:
        raise _unsupported(
            UnsupportedCode.U7_CASH_INTEREST,
            "cash earns nothing (C16): cash_rate_daily must be 0",
            "inputs.cash_rate_daily",
        )
    label: str | None = None
    if "portfolio_label" in inputs:
        label = _text(inputs["portfolio_label"], "inputs.portfolio_label")
        if label not in PORTFOLIO_LABELS:
            raise _schema(
                SchemaCode.BAD_VALUE,
                f"portfolio_label must be one of {sorted(PORTFOLIO_LABELS)}",
                "inputs.portfolio_label",
            )
    assets = _parse_assets(inputs["assets"], "inputs.assets")
    asset_ids = tuple(a.id for a in assets)
    sessions = _parse_sessions(inputs["sessions"], asset_ids, "inputs.sessions")
    dates = tuple(s.date for s in sessions)
    if validate_sessions == "nyse":
        _check_session_calendar(dates)
    dividends = _parse_dividends(inputs["dividends"], asset_ids, dates, "inputs.dividends")
    splits = _parse_splits(inputs["splits"], asset_ids, dates, "inputs.splits")
    terminals = _parse_terminal_events(
        inputs["terminal_events"], asset_ids, dates, "inputs.terminal_events"
    )
    targets = _parse_targets(inputs["targets"], asset_ids, dates, "inputs.targets")
    overrides = _parse_fill_overrides(
        inputs["fill_overrides"], asset_ids, sessions, targets, "inputs.fill_overrides"
    )
    scenario = Scenario(
        name=name,
        currency="USD",
        starting_cash=starting_cash,
        cost_rate=cost_rate,
        borrow_rate_daily=borrow,
        borrow_data_provenance=provenance,
        cash_rate_daily=cash_rate,
        portfolio_label=label,
        assets=assets,
        sessions=sessions,
        dividends=dividends,
        splits=splits,
        terminal_events=terminals,
        targets=targets,
        fill_overrides=overrides,
    )
    _cross_check(scenario)
    return scenario


def parse_scenario_text(
    text: str, *, expected_name: str | None = None, validate_sessions: str | None = None
) -> Scenario:
    """Parse YAML text and validate it as a scenario (see :func:`parse_scenario`)."""
    return parse_scenario(
        load_yaml_exact_text(text),
        expected_name=expected_name,
        validate_sessions=validate_sessions,
    )


def load_scenario(path: str | Path, *, validate_sessions: str | None = None) -> Scenario:
    """Load a fixture file as a validated :class:`Scenario` (inputs only; ``expected`` ignored).

    The ``scenario`` key must equal the file stem.

    Raises:
        DoubleCountedDividendError: see :func:`parse_scenario`.
        UnsupportedScenarioError: see :func:`parse_scenario`.
        ScenarioSchemaError: see :func:`parse_scenario`.
    """
    file_path = Path(path)
    return parse_scenario(
        load_yaml_exact(file_path),
        expected_name=file_path.stem,
        validate_sessions=validate_sessions,
    )
