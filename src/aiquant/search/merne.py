"""MERNE — the minimum economically relevant net effect (C0b; PD46; [G p.25]).

[G p.25]: "Choose a minimum economically relevant net effect and document the sample size
supporting its recovery." PD46 anchors that effect to a **measured** burden and forbids a
full-sample short-cut: "MERNE = 2 x the measured daily cost drag of the frozen 0B cross-sectional
momentum baseline on the locked discovery region at 1x costs (published in the PB5 baseline
report); computed in C0 from that report **restricted to the discovery region** (fallback:
recompute the drag from the frozen baseline's stored daily return series on the discovery region —
never a full-sample figure, which would leak validation/holdout cost information into the
preregistered effect) and frozen in `search_spec.yaml` before any null or power run".

The reading fixed in ``specs/c0b_design.md`` (C0b-5..C0b-9): the drag is the frozen report's
published **no-cost arm minus its 1x net arm**, per day, averaged over the discovery-region days
(both are [G p.16] report fields; the no-cost arm is the ratified E9 reading "neither trading costs
nor funding", so the difference is the baseline's whole measured cost burden — trading costs
**and** funding — at the decision's 1x scenario, PD42). The measurement also publishes the
decomposition ``mean((funding + trading_costs)/denominator)`` as evidence beside the primary
figure, and MERNE = 2 x the drag exactly.

Two structural guards keep the discovery restriction honest:

* the function that computes the drag **always** takes the locked window and has no parameter or
  mode that computes over the full sample (C0b-9);
* the per-day calendar of the report's series must be *verifiable* — the report's own date-bearing
  fields (per-baseline ``eligible_count`` keys, or the header's span + decision count) have to
  agree with the series length, or the measurement refuses (``CALENDAR_UNVERIFIABLE``) rather than
  silently reporting a full-sample figure (C0b-7).

Nothing here reads a clock, a network or a random source; every number is exact ``Fraction``
arithmetic over the report's own exact-decimal strings.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext
from enum import StrEnum
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any, Final

__all__ = [
    "DEFAULT_FREEZE_PATH",
    "DEFAULT_REPORT_PATH",
    "DISPLAY_DECIMAL_DIGITS",
    "REPORT_MARKER",
    "XSMOM_NAME",
    "DiscoveryCostDrag",
    "MerneError",
    "MerneMeasurement",
    "MerneRefusal",
    "XsmomDailySeries",
    "compute_merne",
    "discovery_region_drag",
    "fraction_text",
    "read_freeze",
    "read_report",
    "xsmom_daily_series",
]

DEFAULT_REPORT_PATH: Final = Path("reports/pb5/baselines.json")
DEFAULT_FREEZE_PATH: Final = Path("reports/pb5/baseline_freeze.json")
#: The writer's own report marker (``baselines_cli._header``).
REPORT_MARKER: Final = "pb5_crypto_baselines"
#: The frozen baseline PD46 anchors on ([G p.16]'s cross-sectional momentum).
XSMOM_NAME: Final = "xsmom"
#: Display precision of the labelled decimal renderings in the artifact (never the spec value).
DISPLAY_DECIMAL_DIGITS: Final = 30


class MerneRefusal(StrEnum):
    """The named refusals of the MERNE measurement (``specs/c0b_design.md`` §5)."""

    REPORT_MISSING = "REPORT_MISSING"
    REPORT_SCHEMA_UNSUPPORTED = "REPORT_SCHEMA_UNSUPPORTED"
    FREEZE_MISSING = "FREEZE_MISSING"
    FREEZE_SCHEMA_UNSUPPORTED = "FREEZE_SCHEMA_UNSUPPORTED"
    FREEZE_REPORT_MISMATCH = "FREEZE_REPORT_MISMATCH"
    XSMOM_ABSENT = "XSMOM_ABSENT"
    CALENDAR_UNVERIFIABLE = "CALENDAR_UNVERIFIABLE"
    DISCOVERY_REGION_NOT_REPRESENTED = "DISCOVERY_REGION_NOT_REPRESENTED"
    X1_ARM_MISMATCH = "X1_ARM_MISMATCH"
    NON_POSITIVE_DRAG = "NON_POSITIVE_DRAG"


class MerneError(ValueError):
    """A MERNE refusal, carrying the code that names the boundary it refused at."""

    def __init__(self, message: str, code: MerneRefusal) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def file_sha256(path: Path | str) -> str:
    """SHA-256 (hex) of a file's bytes."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _load_json(path: Path | str, *, code: MerneRefusal, label: str) -> Mapping[str, Any]:
    """Read a JSON mapping, refusing typed (naming the path) when it cannot be read."""
    target = Path(path)
    if not target.is_file():
        raise MerneError(
            f"{target}: the frozen PB5 {label} is missing; MERNE is measured from the frozen "
            "baselines and never invented (PD46; [G p.16])",
            code,
        )
    try:
        document: Any = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MerneError(f"{target}: the {label} is unreadable ({exc})", code) from None
    if not isinstance(document, Mapping):
        raise MerneError(
            f"{target}: the {label} is {type(document).__name__}, not a JSON mapping", code
        )
    return document


@dataclass(frozen=True, slots=True)
class Pb5Report:
    """The frozen PB5 baseline report: its mapping and the digest of the committed bytes."""

    path: str
    sha256: str
    document: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Pb5Freeze:
    """The PB5 freeze manifest ([G p.16]): its mapping and the digest of the committed bytes."""

    path: str
    sha256: str
    document: Mapping[str, Any]


def read_report(path: Path | str = DEFAULT_REPORT_PATH) -> Pb5Report:
    """Read the PB5 baseline report.

    Raises:
        MerneError: ``REPORT_MISSING`` (absent/unreadable/not JSON) or
            ``REPORT_SCHEMA_UNSUPPORTED`` (not the writer's report shape).
    """
    document = _load_json(path, code=MerneRefusal.REPORT_MISSING, label="baseline report")
    header = document.get("header")
    if not isinstance(header, Mapping) or header.get("report") != REPORT_MARKER:
        raise MerneError(
            f"{path}: the document is not a {REPORT_MARKER} report (header report field "
            f"{header.get('report') if isinstance(header, Mapping) else type(header).__name__!r})",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    if not isinstance(document.get("baselines"), Mapping):
        raise MerneError(
            f"{path}: the report carries no baselines mapping",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    return Pb5Report(path=str(path), sha256=file_sha256(path), document=document)


def read_freeze(path: Path | str = DEFAULT_FREEZE_PATH) -> Pb5Freeze:
    """Read the PB5 freeze manifest.

    Raises:
        MerneError: ``FREEZE_MISSING`` (absent/unreadable/not JSON) or
            ``FREEZE_SCHEMA_UNSUPPORTED`` (no ``frozen_before_search``/``spec_*`` identity).
    """
    document = _load_json(path, code=MerneRefusal.FREEZE_MISSING, label="baseline freeze manifest")
    if document.get("frozen_before_search") is not True:
        raise MerneError(
            f"{path}: the freeze manifest does not assert frozen_before_search=true; a report "
            "whose freeze is not before the search cannot preregister MERNE ([G p.16])",
            MerneRefusal.FREEZE_SCHEMA_UNSUPPORTED,
        )
    for key in ("spec_path", "spec_status", "spec_file_sha256", "spec_canonical_json_sha256"):
        if not isinstance(document.get(key), str) or not document.get(key):
            raise MerneError(
                f"{path}: the freeze manifest lacks {key!r}",
                MerneRefusal.FREEZE_SCHEMA_UNSUPPORTED,
            )
    return Pb5Freeze(path=str(path), sha256=file_sha256(path), document=document)


# ---------------------------------------------------------------------------------- the series
@dataclass(frozen=True, slots=True)
class XsmomDailySeries:
    """The frozen xsmom baseline's daily series with a **verified** per-day calendar."""

    days: tuple[date, ...]
    net_returns: tuple[Fraction, ...]
    no_cost_returns: tuple[Fraction, ...]
    funding_usd: tuple[Fraction, ...]
    trading_costs_usd: tuple[Fraction, ...]
    denominator_usd: Fraction
    calendar_source: str
    x1_matches_net: bool | None


def _exact_list(raw: object, label: str) -> tuple[Fraction, ...]:
    """An exact-decimal string list as Fractions, refusing floats and unparseable entries."""
    if not isinstance(raw, list) or not raw:
        raise MerneError(
            f"the xsmom baseline carries no {label!r} series",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    values: list[Fraction] = []
    for item in raw:
        if isinstance(item, (float, bool)):
            raise MerneError(
                f"the xsmom {label} series carries a float ({item!r}); the report's exact-decimal "
                "strings are required (a float would round the measurement)",
                MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
            )
        try:
            values.append(Fraction(str(item)))
        except (ValueError, ZeroDivisionError):
            raise MerneError(
                f"the xsmom {label} series carries {item!r}, not an exact number",
                MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
            ) from None
    return tuple(values)


def _require_mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise MerneError(
            f"the report carries no {label} mapping (got {type(value).__name__})",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    return value


def _iso_date(text: object) -> date:
    return date.fromisoformat(str(text))


def _calendar_from_eligible_count(
    counts: Mapping[str, Any], length: int
) -> tuple[date, ...] | None:
    """The report's per-baseline ``eligible_count`` keys as the calendar, when they can carry it."""
    if not counts or len(counts) != length:
        return None
    try:
        days = tuple(sorted(_iso_date(day) for day in counts))
    except ValueError:
        return None
    if len(set(days)) != length or any(later <= earlier for earlier, later in pairwise(days)):
        return None
    return days


def _calendar_from_header(header: Mapping[str, Any], length: int) -> tuple[date, ...] | None:
    """The header's contiguous span as the calendar, when the span and count verify it."""
    sample = header.get("sample_dates")
    count = header.get("decision_days")
    if not isinstance(sample, str) or " .. " not in sample:
        return None
    first_text, _, last_text = sample.partition(" .. ")
    try:
        first, last = _iso_date(first_text), _iso_date(last_text)
    except ValueError:
        return None
    span = (last - first).days + 1
    if span != length or count != length:
        return None
    days = tuple(first + timedelta(days=offset) for offset in range(span))
    span_note = header.get("decision_span")
    if isinstance(span_note, Mapping):
        first_served = span_note.get("first_served_decision_day")
        last_served = span_note.get("last_served_decision_day")
        if first_served is not None and _iso_date(first_served) != first:
            return None
        if last_served is not None and _iso_date(last_served) != last:
            return None
    return days


def xsmom_daily_series(report: Pb5Report) -> XsmomDailySeries:
    """The frozen xsmom baseline's series and its verified per-day calendar (C0b-7).

    Raises:
        MerneError: ``XSMOM_ABSENT`` (the report carries no xsmom record),
            ``REPORT_SCHEMA_UNSUPPORTED`` (malformed fields, a float in an exact series,
            unequal series lengths) or
            ``CALENDAR_UNVERIFIABLE`` (no date-bearing field verifies the per-day calendar — the
            drag is never silently computed over the full sample), ``X1_ARM_MISMATCH`` (the
            published 1x scenario disagrees with the net arm the drag reads).
    """
    baselines = _require_mapping(report.document.get("baselines"), "baselines")
    record = baselines.get(XSMOM_NAME)
    if not isinstance(record, Mapping):
        raise MerneError(
            f"{report.path}: the report carries no {XSMOM_NAME!r} baseline; MERNE is anchored to "
            "the frozen cross-sectional momentum baseline (PD46)",
            MerneRefusal.XSMOM_ABSENT,
        )
    net = _exact_list(record.get("daily_net_account_returns"), "daily_net_account_returns")
    no_cost = _exact_list(record.get("no_cost_daily_net_returns"), "no_cost_daily_net_returns")
    funding = _exact_list(record.get("funding"), "funding")
    costs = _exact_list(record.get("trading_costs"), "trading_costs")
    lengths = {len(net), len(no_cost), len(funding), len(costs)}
    if len(lengths) != 1:
        raise MerneError(
            f"{report.path}: the xsmom series lengths disagree ({sorted(lengths)}); a drag is "
            "never computed across misaligned arms",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    raw_denominator = record.get("denominator_usd")
    try:
        denominator = Fraction(str(raw_denominator))
    except (ValueError, ZeroDivisionError):
        raise MerneError(
            f"{report.path}: the xsmom denominator_usd is {raw_denominator!r}, not an exact number "
            "([G p.9]: every metric names its denominator)",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        ) from None
    if denominator <= 0:
        raise MerneError(
            f"{report.path}: the xsmom denominator_usd is not positive ({denominator})",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    header = _require_mapping(report.document.get("header"), "header")
    counts = record.get("eligible_count")
    from_counts = (
        _calendar_from_eligible_count(counts, len(net)) if isinstance(counts, Mapping) else None
    )
    from_header = _calendar_from_header(header, len(net))
    if from_counts is not None and from_header is not None and from_counts != from_header:
        raise MerneError(
            f"{report.path}: the xsmom eligible_count calendar and the header span disagree "
            f"({from_counts[0]}..{from_counts[-1]} vs {from_header[0]}..{from_header[-1]}); a "
            "report whose own day index contradicts itself is not the frozen report (C0b-7)",
            MerneRefusal.CALENDAR_UNVERIFIABLE,
        )
    days = from_counts or from_header
    if days is None:
        raise MerneError(
            f"{report.path}: the report carries no verifiable per-day calendar for xsmom "
            f"({len(net)} series entries): neither eligible_count nor the header span "
            "(sample_dates + decision_days) matches the series; a drag that cannot be restricted "
            "to the locked discovery region is refused, never computed over the full sample "
            "(PD46; C0b-7)",
            MerneRefusal.CALENDAR_UNVERIFIABLE,
        )
    source = "eligible_count_keys" if from_counts is not None else "header_contiguous_span"
    scenarios = record.get("cost_scenarios")
    x1_matches: bool | None = None
    if isinstance(scenarios, Mapping) and isinstance(scenarios.get("x1"), list):
        x1 = _exact_list(scenarios["x1"], "cost_scenarios.x1")
        if len(x1) == len(net):
            x1_matches = x1 == net
            if not x1_matches:
                raise MerneError(
                    f"{report.path}: the published 'x1' cost scenario disagrees with "
                    "daily_net_account_returns; the drag is measured at 1x costs (PD46) and the "
                    "report's own 1x arm must be the net arm it reads",
                    MerneRefusal.X1_ARM_MISMATCH,
                )
    return XsmomDailySeries(
        days=days,
        net_returns=net,
        no_cost_returns=no_cost,
        funding_usd=funding,
        trading_costs_usd=costs,
        denominator_usd=denominator,
        calendar_source=source,
        x1_matches_net=x1_matches,
    )


# -------------------------------------------------------------------------------- the drag
@dataclass(frozen=True, slots=True)
class DiscoveryCostDrag:
    """The measured daily cost drag over the locked discovery region (exact)."""

    days_covered: int
    region_days: int
    first_day: date
    last_day: date
    drag_daily: Fraction
    funding_daily: Fraction
    trading_cost_daily: Fraction

    def as_mapping(self) -> Mapping[str, object]:
        """The JSON-safe evidence row (fraction strings + labelled decimal renderings)."""
        return {
            "days_covered": self.days_covered,
            "region_days": self.region_days,
            "first_day": self.first_day.isoformat(),
            "last_day": self.last_day.isoformat(),
            "drag_daily": fraction_text(self.drag_daily),
            "drag_daily_decimal": decimal_text(self.drag_daily),
            "funding_daily": fraction_text(self.funding_daily),
            "trading_cost_daily": fraction_text(self.trading_cost_daily),
            "definition": (
                "mean over the discovery-region days of (no_cost_daily_net_return - "
                "daily_net_account_return) of the frozen xsmom baseline at its 1x scenario "
                "(PD46; C0b-5); funding_daily/trading_cost_daily are the charged-burden "
                "decomposition mean((funding + trading_costs)/denominator) beside it"
            ),
        }


def discovery_region_drag(
    series: XsmomDailySeries, *, discovery_first_day: date, discovery_last_day: date
) -> DiscoveryCostDrag:
    """The daily cost drag restricted to the locked discovery window (C0b-5, C0b-9).

    The window is a required argument: there is no mode that averages the whole series.

    Raises:
        MerneError: ``DISCOVERY_REGION_NOT_REPRESENTED`` when no series day falls inside the
            window (the region cannot be measured — never a full-sample substitute).
    """
    if discovery_first_day > discovery_last_day:
        raise MerneError(
            f"the discovery window {discovery_first_day}..{discovery_last_day} is empty",
            MerneRefusal.DISCOVERY_REGION_NOT_REPRESENTED,
        )
    selected = [
        index
        for index, day in enumerate(series.days)
        if discovery_first_day <= day <= discovery_last_day
    ]
    if not selected:
        raise MerneError(
            f"the discovery region {discovery_first_day.isoformat()}.."
            f"{discovery_last_day.isoformat()} is not represented in the xsmom series "
            f"({series.days[0].isoformat()}..{series.days[-1].isoformat()}, "
            f"{len(series.days)} days); the drag is never computed over the full sample (PD46)",
            MerneRefusal.DISCOVERY_REGION_NOT_REPRESENTED,
        )
    count = len(selected)
    drag = (
        sum(
            (series.no_cost_returns[index] - series.net_returns[index] for index in selected),
            Fraction(0),
        )
        / count
    )
    funding = (
        sum((series.funding_usd[index] / series.denominator_usd for index in selected), Fraction(0))
        / count
    )
    costs = (
        sum(
            (series.trading_costs_usd[index] / series.denominator_usd for index in selected),
            Fraction(0),
        )
        / count
    )
    covered = [series.days[index] for index in selected]
    return DiscoveryCostDrag(
        days_covered=count,
        region_days=(discovery_last_day - discovery_first_day).days + 1,
        first_day=covered[0],
        last_day=covered[-1],
        drag_daily=drag,
        funding_daily=funding,
        trading_cost_daily=costs,
    )


@dataclass(frozen=True, slots=True)
class MerneMeasurement:
    """The measured MERNE: the discovery-region drag and 2 x it, with its input identities."""

    drag: DiscoveryCostDrag
    merne_value: Fraction
    discovery_first_day: date
    discovery_last_day: date
    report_path: str
    report_sha256: str
    freeze_path: str
    freeze_sha256: str
    calendar_source: str

    def fills(self) -> Mapping[str, str]:
        """The two MERNE leaf values (C0b-6: exact reduced fraction strings)."""
        return {
            "merne.measured_daily_cost_drag": fraction_text(self.drag.drag_daily),
            "merne.merne_value": fraction_text(self.merne_value),
        }

    def as_mapping(self) -> Mapping[str, object]:
        """The measurement as the artifact body (deterministic)."""
        return {
            "schema": "c0b_merne_v1",
            "rule": (
                "PD46: MERNE = 2 x the measured daily cost drag of the frozen 0B cross-sectional "
                "momentum baseline on the locked discovery region at 1x costs"
            ),
            "discovery_region": {
                "first_day": self.discovery_first_day.isoformat(),
                "last_day": self.discovery_last_day.isoformat(),
            },
            "drag": self.drag.as_mapping(),
            "merne_value": fraction_text(self.merne_value),
            "merne_value_decimal": decimal_text(self.merne_value),
            "exactness": (
                "the spec leaves carry exact reduced fraction strings (C0b-6); the *_decimal "
                f"fields are {DISPLAY_DECIMAL_DIGITS}-significant-digit renderings for display only"
            ),
            "inputs": {
                "report_path": self.report_path,
                "report_sha256": self.report_sha256,
                "freeze_path": self.freeze_path,
                "freeze_sha256": self.freeze_sha256,
                "calendar_source": self.calendar_source,
            },
        }


def compute_merne(
    *,
    report_path: Path | str = DEFAULT_REPORT_PATH,
    freeze_path: Path | str = DEFAULT_FREEZE_PATH,
    discovery_first_day: date,
    discovery_last_day: date,
) -> MerneMeasurement:
    """Measure MERNE from the frozen PB5 report + freeze, on the locked discovery region.

    Raises:
        MerneError: any refusal of ``specs/c0b_design.md`` §5 — the report/freeze absent (named),
            the report and freeze from different runs, xsmom absent, the calendar unverifiable,
            the discovery region not represented, the 1x arm disagreeing with the net arm, or a
            drag that is not positive (a zero drag makes MERNE meaningless — refuse, never
            invent).
    """
    report = read_report(report_path)
    freeze = read_freeze(freeze_path)
    header = _require_mapping(report.document.get("header"), "header")
    mismatched = sorted(
        key
        for key in ("spec_path", "spec_status", "spec_file_sha256", "spec_canonical_json_sha256")
        if str(header.get(key)) != str(freeze.document.get(key))
    )
    if mismatched:
        raise MerneError(
            f"{report.path} and {freeze.path} disagree on {mismatched}: the report is not the "
            "report of that freeze; MERNE reads one frozen run (C0b-8)",
            MerneRefusal.FREEZE_REPORT_MISMATCH,
        )
    series = xsmom_daily_series(report)
    drag = discovery_region_drag(
        series, discovery_first_day=discovery_first_day, discovery_last_day=discovery_last_day
    )
    if drag.drag_daily <= 0:
        raise MerneError(
            f"the measured daily cost drag over {drag.first_day.isoformat()}.."
            f"{drag.last_day.isoformat()} is {fraction_text(drag.drag_daily)} (not positive): a "
            "zero or negative drag makes MERNE meaningless and is refused, never invented (PD46)",
            MerneRefusal.NON_POSITIVE_DRAG,
        )
    return MerneMeasurement(
        drag=drag,
        merne_value=2 * drag.drag_daily,
        discovery_first_day=discovery_first_day,
        discovery_last_day=discovery_last_day,
        report_path=report.path,
        report_sha256=report.sha256,
        freeze_path=freeze.path,
        freeze_sha256=freeze.sha256,
        calendar_source=series.calendar_source,
    )


def fraction_text(value: Fraction) -> str:
    """A reduced exact fraction as its canonical string (``n/d``, or ``n`` when integral)."""
    return str(Fraction(value))


def decimal_text(value: Fraction, *, digits: int = DISPLAY_DECIMAL_DIGITS) -> str:
    """A labelled decimal rendering of an exact fraction (display only; never a spec value).

    Rounds half-even at ``digits`` significant digits inside a local decimal context, so the
    module's rendering never depends on (or mutates) the interpreter's global decimal state.
    """
    with localcontext() as context:
        context.prec = digits
        rendered = Decimal(value.numerator) / Decimal(value.denominator)
    return str(rendered)
