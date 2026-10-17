"""The paper run's committed record (PD62): the cross-check, the seal proof and the artifacts.

Design: ``specs/paper_trading_design.md``. The record is a pure function of its inputs: no
timestamp, no random value, no absolute path. ``--command check`` regenerates every byte and
compares, using the committed record's declared ``code_commit`` (an input) so the check proves
regeneration, not a re-declaration.

The record states, in words and in keys, that the **shortlist is empty**, that the run
**demonstrates the harness over the declared baselines**, and that it is **not evidence for the
discovery** (PD62; [G p.31]).
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from aiquant.crypto.ledger.costs import CostModel
from aiquant.crypto.ledger.inputs import LedgerParameters
from aiquant.crypto.spec import CryptoSpec
from aiquant.holdout.seal import HoldoutAccessStatus, holdout_access_status
from aiquant.phase1.paper_engine import BASELINE_ORDER, BookResult, render_decimal
from aiquant.phase1.paper_tape import (
    PaperTape,
    PaperTapeError,
)
from aiquant.phase1.record import open_registry_read_only
from aiquant.search.spec import SearchSpec

__all__ = [
    "ARTIFACT_NAMES",
    "DEFAULT_REPORTS_DIR",
    "DETAIL_NAME",
    "MANIFEST_JSON",
    "PAPER_RECORD_JSON",
    "PAPER_RECORD_MD",
    "REPORTS_SUBDIR",
    "CrossCheckRow",
    "PaperArtifacts",
    "PaperRecordError",
    "SealStatus",
    "build_artifacts",
    "build_detail_bytes",
    "canonical_bytes",
    "check_artifacts",
    "cross_check",
    "read_seal_status",
    "render_markdown",
    "write_artifacts",
]

REPO: Final = Path(__file__).resolve().parents[3]
DEFAULT_REPORTS_DIR: Final = REPO / "reports"
REPORTS_SUBDIR: Final = Path("reports") / "paper"
DETAIL_SUBDIR: Final = Path("data") / "reports" / "paper"
PAPER_RECORD_JSON: Final = "paper_run.json"
PAPER_RECORD_MD: Final = "paper_run.md"
MANIFEST_JSON: Final = "manifest.json"
DETAIL_NAME: Final = "paper_detail.jsonl.gz"
ARTIFACT_NAMES: Final = (PAPER_RECORD_JSON, PAPER_RECORD_MD, MANIFEST_JSON)
RUN_TYPE: Final = "paper_run"
SCHEMA_VERSION: Final = 1
#: The repository's committed-output budget (docs/status.md D136: the default is 24 MiB; the
#: absolute 50 MiB cap is unchanged). No separate, stricter bound is invented for this record.
REPOSITORY_BUDGET_BYTES: Final = 24 * 1024 * 1024

#: The modules whose bytes define the paper run's code identity (the replay, the record and the
#: frozen rule/ledger code they call). The digest travels in the record so ``--check`` can prove the
#: numbers are reproducible from the code present, not merely from the same commit string.
PAPER_SOURCE_PATHS: Final = (
    "src/aiquant/crypto/ledger",
    "src/aiquant/crypto/baselines",
    "src/aiquant/crypto/spec.py",
    "src/aiquant/phase1/paper.py",
    "src/aiquant/phase1/paper_engine.py",
    "src/aiquant/phase1/paper_tape.py",
    "src/aiquant/phase1/record.py",
    "src/aiquant/holdout/seal.py",
    "src/aiquant/search/spec.py",
    "src/aiquant/storage/reasons.py",
)


def paper_source_digest(repo_root: Path = REPO) -> str:
    """The SHA-256 over the sorted ``(relative path, file sha256)`` pairs of the paper sources."""
    files: list[Path] = []
    for relative in PAPER_SOURCE_PATHS:
        path = repo_root / relative
        if path.is_dir():
            files.extend(sorted(path.rglob("*.py")))
        elif path.is_file():
            files.append(path)
        else:
            raise PaperRecordError(f"a declared paper source is missing: {path}")
    outer = hashlib.sha256()
    for path in sorted(files):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        outer.update(f"{path.relative_to(repo_root).as_posix()}\0{digest}\n".encode())
    return outer.hexdigest()


STATEMENTS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "shortlist_is_empty": (
            "The frozen Phase-1 shortlist is empty: no candidate reached "
            "`frozen_for_validation` in any campaign (reports/phase1/shortlist_freeze.json, "
            "freeze_id P1-SHORTLIST-0001, sha256 "
            "8efdbf7521ed6c5b6fd42f1a9e2d59f43ef762101676b5c9f4ce389f8e168ef8)."
        ),
        "harness_demonstration": (
            "This run demonstrates the paper harness over the frozen PB5 baseline rule set (the "
            "four [G p.16] books plus the two [G p.15] comparators). It is a benchmark of rules "
            "that were frozen before the search; it is not a replay of a discovered candidate."
        ),
        "not_evidence_for_the_discovery": (
            "This run is NOT evidence for the Phase-1 discovery. PD62 and [G p.31] make a "
            "prospective paper evaluation distinct evidence; it cannot strengthen, repair or "
            "re-open the measured null. The discovered-candidate replay is impossible on this "
            "tree because the evaluated specifications' DSL sources were never persisted."
        ),
        "holdout_untouched": (
            "The sealed holdout is untouched: no receipt, no access event and status `never_used`, "
            "read from the registry's own counters and the shortlist freeze's holdout block. The "
            "window ends 2025-03-31, strictly before holdout_start = 2025-04-01."
        ),
    }
)

LIMITATIONS: Final[tuple[str, ...]] = (
    (
        "The evaluated search candidates cannot be replayed: the campaign records persist the "
        "canonical hashes of the compiled specifications, not their DSL sources. Owed improvement "
        "for any future search: persist the canonical DSL source with every attempt."
    ),
    (
        "The shortlist is empty, so the subject is the frozen PB5 baseline rule set; the run is a "
        "harness demonstration and a benchmark, not a replay of a discovered candidate (PD62)."
    ),
    (
        "The run is not P5: a prospective evaluation of a finalist and the [G p.31] handoff do "
        "not occur. The single-use holdout reservation remains intact."
    ),
    (
        "The paper run is a cold start at the window's first day: no position, average entry or "
        "realized P&L is carried from the frozen full-tape run. The frozen series' state is the "
        "measured reason its values differ from the paper series (see the cross-check)."
    ),
    (
        "The ledger engine is an independent implementation of the [G p.17] accounting; its "
        "sizing, cost and marking path is not the PB5 driver's path. The measured differences are "
        "published, never assumed away."
    ),
    (
        "The paper run reads the complete tape (b466046c…) through a measured projection of its "
        "monthly entries: the complete tape carries no daily entries inside the loaded span and "
        "its monthly entries are entry-identical to the PB5 inputs manifest's in that span. The "
        "frozen artefact itself pins the PB5 inputs manifest (4bc5cee3…)."
    ),
    (
        "The current crypto spec is FROZEN_v3; the frozen PB5 artefact pinned FROZEN_v2. v3's own "
        "written reason is additive (the records.manifest_form section), and no value the books "
        "read moved; both pins are recorded."
    ),
    (
        "A funding settlement hour carrying a hole for a held instrument is not declared for that "
        "segment; every due settlement at it is recorded as skipped with reason late_publication, "
        "never charged as a zero."
    ),
    (
        "The carry pair is replayed as two ledger accounts (spot + perpetual) whose equities are "
        "summed; the collateral is never netted for margin (PD16 v2)."
    ),
    (
        "The venue benchmark is a return-space comparator ([G p.15]); its replay charges no costs "
        "and no funding, matching its frozen definition, and uses 100000 as a declared account "
        "level because the engine's lot/min-notional constraints cannot size a 1.0 account. The "
        "cross-check compares returns, not account dollars."
    ),
    "No claim is made about the future performance of any rule set; the paper run is a benchmark.",
)


class PaperRecordError(ValueError):
    """The record cannot be built without inventing a value or violating a proof."""


# ------------------------------------------------------------------------------------------ seal
@dataclass(frozen=True)
class SealStatus:
    """The holdout seal's own status, read from its own sources."""

    status: str
    receipt_count: int | None
    event_count: int | None
    uses_per_pair: int
    read: bool
    freeze_status: str
    freeze_receipt_count: int | None
    registry_cited: bool
    source: str

    def as_mapping(self) -> Mapping[str, object]:
        return MappingProxyType(
            {
                "status": self.status,
                "read": self.read,
                "receipt_count": self.receipt_count,
                "event_count": self.event_count,
                "uses_per_pair": self.uses_per_pair,
                "freeze_status": self.freeze_status,
                "freeze_receipt_count": self.freeze_receipt_count,
                "registry_cited": self.registry_cited,
                "source": self.source,
                "receipt_count_reason": (None if self.receipt_count is not None else "unknown"),
                "event_count_reason": (None if self.event_count is not None else "unknown"),
            }
        )


def read_seal_status(*, data_root: Path, shortlist_path: Path) -> SealStatus:
    """Read the seal's status from the freeze artifact and the registry's own counters.

    Raises:
        PaperRecordError: the freeze/registry disagree with ``never_used`` (the run refuses).
    """
    if not shortlist_path.is_file():
        raise PaperRecordError(f"the shortlist freeze is missing: {shortlist_path}")
    freeze = json.loads(shortlist_path.read_text(encoding="utf-8"))
    block = freeze.get("holdout") if isinstance(freeze, Mapping) else None
    if not isinstance(block, Mapping):
        raise PaperRecordError(f"{shortlist_path}: no holdout block")
    freeze_status = str(block.get("status", ""))
    freeze_read = bool(block.get("read", True))
    freeze_receipts = block.get("receipt_count")
    freeze_uses = block.get("uses_per_pair")
    if isinstance(freeze_uses, bool) or not isinstance(freeze_uses, int) or freeze_uses < 1:
        raise PaperRecordError(
            f"{shortlist_path}: the holdout block has no positive integer uses_per_pair"
        )
    if freeze_status != HoldoutAccessStatus.NEVER_USED.value or freeze_read:
        raise PaperRecordError(
            f"{shortlist_path}: the holdout block is {freeze_status!r} (read={freeze_read}), not "
            "never_used; the paper run refuses to proceed on a used seal"
        )
    registry = data_root / "registry.sqlite"
    receipts: int | None = None
    events: int | None = None
    registry_cited = registry.is_file()
    if registry_cited:
        connection: sqlite3.Connection = open_registry_read_only(registry)
        try:
            receipts = int(
                connection.execute("SELECT count(*) FROM holdout_access_receipt").fetchone()[0]
            )
            events = int(
                connection.execute(
                    "SELECT count(*) FROM event WHERE entity_type = 'holdout_access'"
                ).fetchone()[0]
            )
        finally:
            connection.close()
    if receipts is not None:
        used = receipts
    elif isinstance(freeze_receipts, int) and not isinstance(freeze_receipts, bool):
        used = freeze_receipts
    else:
        raise PaperRecordError(
            f"{shortlist_path}: there is no registry and the freeze carries no receipt_count; "
            "the seal's status cannot be measured"
        )
    status = holdout_access_status(used, uses_per_pair=freeze_uses)
    if (
        status is not HoldoutAccessStatus.NEVER_USED
        or (receipts not in (None, 0))
        or (events not in (None, 0))
        or (isinstance(freeze_receipts, int) and freeze_receipts > 0)
    ):
        raise PaperRecordError(
            f"the holdout seal is not never_used: receipts={receipts}, events={events}, "
            f"status={status.value}"
        )
    return SealStatus(
        status=status.value,
        receipt_count=receipts,
        event_count=events,
        uses_per_pair=freeze_uses,
        read=freeze_read,
        freeze_status=freeze_status,
        freeze_receipt_count=int(freeze_receipts) if isinstance(freeze_receipts, int) else None,
        registry_cited=registry_cited,
        source=(
            "registry.sqlite (mode=ro, query_only): holdout_access_receipt rows and "
            "entity_type='holdout_access' events; plus the shortlist freeze's holdout block"
        ),
    )


# ------------------------------------------------------------------------------------ cross-check
@dataclass(frozen=True)
class CrossCheckRow:
    """One book's measured cross-check against the frozen PB5 artefact."""

    name: str
    comparable: bool
    days_compared: int
    days_missing: int
    missing_days: tuple[str, ...]
    max_abs_diff: str | None
    mean_abs_diff: str | None
    sum_diff: str | None
    cumulative_paper: str | None
    cumulative_frozen: str | None
    daily: tuple[Mapping[str, str], ...] | None
    difference_zero: bool | None
    first_30_mean_abs_diff: str | None
    last_30_mean_abs_diff: str | None
    reason: str
    note: str | None

    def as_mapping(self) -> Mapping[str, object]:
        return MappingProxyType(
            {
                "comparable": self.comparable,
                "days_compared": self.days_compared,
                "days_missing": self.days_missing,
                "missing_days": list(self.missing_days),
                "max_abs_diff": self.max_abs_diff,
                "mean_abs_diff": self.mean_abs_diff,
                "sum_diff": self.sum_diff,
                "cumulative_paper_net_return": self.cumulative_paper,
                "cumulative_frozen_net_return": self.cumulative_frozen,
                "daily": None if self.daily is None else [dict(row) for row in self.daily],
                "difference_zero": self.difference_zero,
                "first_30_mean_abs_diff": self.first_30_mean_abs_diff,
                "last_30_mean_abs_diff": self.last_30_mean_abs_diff,
                "reason": self.reason,
                "note": self.note,
            }
        )


def _decode_encoded(value: object) -> Fraction | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        inner = value.get("decimal")
        if inner is None:
            return None
        value = inner
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, str)):
        try:
            return Fraction(str(value))
        except (ValueError, ZeroDivisionError):
            return None
    return None


#: The working precision of the record's Decimal aggregates (moments, cumulative returns and the
#: drawdown path). The exact per-day differences remain Fractions; an aggregate is a reading at
#: this declared precision, rendered at the record's 12-significant-digit declaration.
_WORKING_PRECISION: Final = 60


def _decimal_of(value: Fraction) -> Decimal:
    """The Decimal reading of an exact value at the working precision."""
    if value == 0:
        return Decimal(0)
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        return Decimal(value.numerator) / Decimal(value.denominator)


def _cumulative(returns: Sequence[Fraction]) -> Decimal:
    """The cumulative return ``prod(1+r) - 1`` at the working precision."""
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        total = Decimal(1)
        for value in returns:
            total *= Decimal(1) + _decimal_of(value)
        return total - Decimal(1)


def _mean_abs(values: Sequence[Fraction]) -> Decimal:
    """The mean absolute value at the working precision (zero for an empty series)."""
    if not values:
        return Decimal(0)
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        total = Decimal(0)
        for value in values:
            total += abs(_decimal_of(value))
        return total / Decimal(len(values))


def _sum_values(values: Sequence[Fraction]) -> Decimal:
    """The sum at the working precision."""
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        total = Decimal(0)
        for value in values:
            total += _decimal_of(value)
        return total


def _frozen_calendar(source: Mapping[str, Any], series_key: str) -> tuple[list[str], list[object]]:
    """The frozen series' own day calendar and values, from the artefact's own keys."""
    values = source.get(series_key)
    counts = source.get("eligible_count")
    if isinstance(values, list) and isinstance(counts, Mapping):
        keys = sorted(str(key) for key in counts)
        if len(keys) == len(values):
            return keys, values
    days = source.get("days")
    if isinstance(values, list) and isinstance(days, list):
        return [str(day) for day in days], values
    raise PaperRecordError(
        "the frozen artefact's series carries no day calendar of the same length "
        f"(series key {series_key!r})"
    )


def _cross_reason(
    *,
    name: str,
    first_30: Decimal | None,
    last_30: Decimal | None,
    days: int,
    zero: bool,
    tape: PaperTape,
    frozen_manifest_note: str,
) -> str:
    parts: list[str] = []
    if zero:
        parts.append(
            f"all {days} published differences are exactly zero (measured: max_abs_diff = 0, "
            "mean_abs_diff = 0)."
        )
    if first_30 is not None and last_30 is not None:
        parts.append(
            "state: the paper run is a cold start at the window's first day (flat; the rule's "
            "trailing windows read the loaded history from 2023-06 - [G p.21]'s legitimate "
            "warm-up), while the frozen series carries the book's full-tape state from "
            "2020-03-31. Measured support: the first-30-day mean |difference| is "
            f"{render_decimal(first_30)} and the last-30-day mean |difference| is "
            f"{render_decimal(last_30)}."
        )
    parts.append(
        "path: the ledger engine sizes, charges and marks independently of the PB5 baseline "
        "cores (actual filled notional at the PD20 fill; the daily boundary is the day's last "
        "trade close; funding settlements use the venue mark open, D98)."
    )
    if name == "xsmom":
        parts.append(
            "definition: the frozen xsmom row for day D books the interval ending at D-1's close "
            "(its own `marked = D-1` convention) and the rebalance at D; the paper row for day D "
            "books D-1's close to D's close with the rebalance at D. The same day labels are "
            "compared as published; the one-day return-interval offset is the frozen definition's."
        )
    if name == "venue_benchmark":
        parts.append(
            "convention: the frozen benchmark is a return-space comparator with no execution "
            "costs ([G p.15]); the replay matches that convention, so the difference is not a "
            "cost-model difference. The frozen series is close-to-close; the paper replay "
            "rebalances at the PD20 01:00 fill and marks at the day's close. The paper account "
            "level is 100000 (the engine cannot size a 1.0 account under its lot/min-notional "
            "rules); returns, not account dollars, are compared."
        )
    if name == "carry":
        parts.append(
            "composition: the pair is two ledger accounts (spot + perpetual) summed on the 1.15E "
            "committed-capital denominator; the frozen driver composes the same legs on the same "
            "denominator, but its daily funding partition is (fill(D-1), fill(D)] and its exit "
            "interpolation is its own, while the paper row covers the calendar day D."
        )
    parts.append(frozen_manifest_note)
    return " ".join(parts)


def cross_check(
    *,
    books: Mapping[str, BookResult],
    tape: PaperTape,
    frozen_baselines: Path,
    frozen_manifest_note: str,
) -> Mapping[str, CrossCheckRow]:
    """Compare each book's net series to the frozen artefact, day by day, and explain it."""
    if not frozen_baselines.is_file():
        raise PaperRecordError(f"the frozen baselines artefact is missing: {frozen_baselines}")
    frozen = json.loads(frozen_baselines.read_text(encoding="utf-8"))
    baselines = frozen.get("baselines")
    comparators = frozen.get("comparators")
    if not isinstance(baselines, Mapping) or not isinstance(comparators, Mapping):
        raise PaperRecordError(f"{frozen_baselines}: no baselines/comparators blocks")
    out: dict[str, CrossCheckRow] = {}
    for name in ("trend", "xsmom", "carry", "venue_benchmark"):
        source = baselines.get(name)
        if not isinstance(source, Mapping):
            raise PaperRecordError(f"{frozen_baselines}: no baselines.{name}")
        keys, values = _frozen_calendar(source, "daily_net_account_returns")
        index = {key: position for position, key in enumerate(keys)}
        comparisons: list[tuple[str, Fraction, Fraction]] = []
        missing: list[str] = []
        for day_row in books[name].days:
            day = day_row.day.isoformat()
            position = index.get(day)
            if position is None:
                missing.append(day)
                continue
            decoded = _decode_encoded(values[position])
            if decoded is None:
                missing.append(day)
                continue
            comparisons.append((day, day_row.net_return, decoded))
        if not comparisons:
            raise PaperRecordError(f"{name}: no window day is present in the frozen series")
        paper = [row[1] for row in comparisons]
        frozen_values = [row[2] for row in comparisons]
        diffs = [row[1] - row[2] for row in comparisons]
        daily = tuple(
            {
                "day": day,
                "paper_net_return": render_decimal(paper_value),
                "frozen_net_return": render_decimal(frozen_value),
                "difference": render_decimal(paper_value - frozen_value),
            }
            for day, paper_value, frozen_value in comparisons
        )
        first = diffs[:30]
        last = diffs[-30:]
        zero = all(value == 0 for value in diffs)
        first_mean = _mean_abs(first)
        last_mean = _mean_abs(last)
        out[name] = CrossCheckRow(
            name=name,
            comparable=True,
            days_compared=len(diffs),
            days_missing=len(missing),
            missing_days=tuple(missing),
            max_abs_diff=render_decimal(max(abs(value) for value in diffs)),
            mean_abs_diff=render_decimal(_mean_abs(diffs)),
            sum_diff=render_decimal(_sum_values(diffs)),
            cumulative_paper=render_decimal(_cumulative(paper)),
            cumulative_frozen=render_decimal(_cumulative(frozen_values)),
            daily=daily,
            difference_zero=zero,
            first_30_mean_abs_diff=render_decimal(first_mean),
            last_30_mean_abs_diff=render_decimal(last_mean),
            reason=_cross_reason(
                name=name,
                first_30=first_mean,
                last_30=last_mean,
                days=len(diffs),
                zero=zero,
                tape=tape,
                frozen_manifest_note=frozen_manifest_note,
            ),
            note=None,
        )
    cash_source = comparators.get("cash")
    if not isinstance(cash_source, Mapping):
        raise PaperRecordError(f"{frozen_baselines}: no comparators.cash")
    keys, values = _frozen_calendar(cash_source, "daily_returns")
    index = {key: position for position, key in enumerate(keys)}
    comparisons = []
    missing = []
    for day_row in books["cash"].days:
        day = day_row.day.isoformat()
        position = index.get(day)
        if position is None:
            missing.append(day)
            continue
        decoded = _decode_encoded(values[position])
        if decoded is None:
            missing.append(day)
            continue
        comparisons.append((day, day_row.net_return, decoded))
    paper = [row[1] for row in comparisons]
    frozen_values = [row[2] for row in comparisons]
    diffs = [row[1] - row[2] for row in comparisons]
    daily = tuple(
        {
            "day": day,
            "paper_net_return": render_decimal(paper_value),
            "frozen_net_return": render_decimal(frozen_value),
            "difference": render_decimal(paper_value - frozen_value),
        }
        for day, paper_value, frozen_value in comparisons
    )
    zero = all(value == 0 for value in diffs)
    out["cash"] = CrossCheckRow(
        name="cash",
        comparable=True,
        days_compared=len(diffs),
        days_missing=len(missing),
        missing_days=tuple(missing),
        max_abs_diff=render_decimal(max((abs(value) for value in diffs), default=Fraction(0))),
        mean_abs_diff=render_decimal(_mean_abs(diffs)),
        sum_diff=render_decimal(_sum_values(diffs)),
        cumulative_paper=render_decimal(_cumulative(paper)),
        cumulative_frozen=render_decimal(_cumulative(frozen_values)),
        daily=daily,
        difference_zero=zero,
        first_30_mean_abs_diff=render_decimal(_mean_abs(diffs[:30])),
        last_30_mean_abs_diff=render_decimal(_mean_abs(diffs[-30:])),
        reason=(
            "a constant-cash account holds no position, so every daily return is zero in both "
            f"series; the measured difference is exactly 0 on all {len(diffs)} compared days."
        ),
        note=None,
    )
    btc_source = comparators.get("btc_buy_and_hold")
    frozen_two_point: str | None = None
    btc_note = (
        "The frozen artefact publishes the BTC comparator as a full-sample two-point return "
        "(information 2020-03-30 close -> 2026-10-01 close), not a daily series; a day-by-day "
        "comparison is not defined. The paper run's own window two-point return is reported and "
        "is not the frozen full-sample value."
    )
    if isinstance(btc_source, Mapping):
        raw = btc_source.get("two_point_return")
        if raw is not None:
            decoded = _decode_encoded(raw)
            frozen_two_point = render_decimal(decoded) if decoded is not None else str(raw)
        if btc_source.get("status") == "unavailable":
            btc_note = (
                "The frozen artefact records the BTC comparator as unavailable: "
                f"{btc_source.get('reason')}. The paper run's own window two-point return is "
                "reported; no comparison is defined."
            )
    out["btc_buy_and_hold"] = CrossCheckRow(
        name="btc_buy_and_hold",
        comparable=False,
        days_compared=0,
        days_missing=0,
        missing_days=(),
        max_abs_diff=None,
        mean_abs_diff=None,
        sum_diff=None,
        cumulative_paper=books["btc_buy_and_hold"].two_point_return,
        cumulative_frozen=frozen_two_point,
        daily=None,
        difference_zero=None,
        first_30_mean_abs_diff=None,
        last_30_mean_abs_diff=None,
        reason=btc_note,
        note=(
            "the paper run's cumulative_paper_net_return is its own window two-point return "
            f"({books['btc_buy_and_hold'].two_point_return}); the frozen full-sample value is "
            "context only, on a different window."
        ),
    )
    return MappingProxyType({name: out[name] for name in BASELINE_ORDER})


# ----------------------------------------------------------------------------------- summaries
def _drawdown(returns: Sequence[Fraction], days: Sequence[date]) -> tuple[Decimal, int, date, date]:
    """The maximum drawdown of ``prod(1+r)`` at the working precision (peak to trough)."""
    with localcontext() as context:
        context.prec = _WORKING_PRECISION
        one = Decimal(1)
        equity: list[Decimal] = [one]
        for value in returns:
            equity.append(equity[-1] * (one + _decimal_of(value)))
        peak: Decimal = equity[0]
        peak_day = days[0]
        worst = Decimal(0)
        worst_peak = days[0]
        worst_trough = days[0]
        for index, equity_value in enumerate(equity):
            if equity_value > peak:
                peak = equity_value
                peak_day = days[index - 1] if index else days[0]
            drawdown = one - equity_value / peak if peak > 0 else Decimal(0)
            if drawdown > worst:
                worst = drawdown
                worst_peak = peak_day
                worst_trough = days[index - 1] if index else days[0]
    return worst, (worst_trough - worst_peak).days, worst_peak, worst_trough


def _book_payload(result: BookResult, *, label: str, tolerance: Fraction) -> Mapping[str, object]:
    days = [row.day for row in result.days]
    returns = [row.net_return for row in result.days]
    drawdown, duration, peak, trough = _drawdown(returns, days)
    traded_days = sum(1 for row in result.days if row.traded_notional_usd != 0)
    turnover_total = _sum_values([row.turnover_ratio for row in result.days])
    mean_turnover = turnover_total / Decimal(len(result.days)) if result.days else Decimal(0)
    gross_max = max((row.gross_exposure for row in result.days), default=Fraction(0))
    gross_mean = _mean_abs([row.gross_exposure for row in result.days])
    net_mean = (
        _sum_values([row.net_exposure for row in result.days]) / Decimal(len(result.days))
        if result.days
        else Decimal(0)
    )
    positions_max = max((row.positions_count for row in result.days), default=0)
    positions_mean = (
        Fraction(sum(row.positions_count for row in result.days), len(result.days))
        if result.days
        else Fraction(0)
    )
    identity_passed = (
        result.max_abs_residual_usd <= float(tolerance)
        and result.max_reconciliation_gap_usd <= float(tolerance)
        and result.max_continuity_gap_usd <= float(tolerance)
    )
    return MappingProxyType(
        {
            "label": label,
            "denominator_usd": render_decimal(result.denominator_usd),
            "start_state": result.start_state,
            "daily": [dict(row.as_mapping()) for row in result.days],
            "cumulative_net_return": render_decimal(_cumulative(returns)),
            "cumulative_gross_return": render_decimal(
                _cumulative([row.gross_return for row in result.days])
            ),
            "drawdown": {
                "definition": (
                    "the maximum drawdown of the record's own daily net-return equity curve "
                    "(peak to trough; the frozen PB5 report's definition)"
                ),
                "max_drawdown": render_decimal(drawdown),
                "duration_days": duration,
                "start": peak.isoformat(),
                "end": trough.isoformat(),
            },
            "turnover": {
                "definition": (
                    "sum of the day's filled notional / the day's start equity; the sum and mean "
                    "are over the decision days"
                ),
                "days_traded": traded_days,
                "total_turnover_ratio": render_decimal(turnover_total),
                "mean_daily_turnover_ratio": render_decimal(mean_turnover),
                "total_traded_notional_usd": render_decimal(
                    sum((row.traded_notional_usd for row in result.days), Fraction(0))
                ),
            },
            "positions": {
                "mean_gross_exposure": render_decimal(gross_mean),
                "max_gross_exposure": render_decimal(gross_max),
                "mean_net_exposure": render_decimal(net_mean),
                "mean_positions_count": render_decimal(positions_mean),
                "max_positions_count": positions_max,
                "end_positions_count": (result.days[-1].positions_count if result.days else 0),
            },
            "events": dict(result.events),
            "funding_skipped": [
                {"day": day, "instrument_id": instrument_id, "detail": detail}
                for day, instrument_id, detail in result.funding_skipped
            ],
            "terminations": [
                {"day": day, "instrument_id": instrument_id, "last_observed_day": last_day}
                for day, instrument_id, last_day in result.terminations
            ],
            "marks_fallback": [
                {"observation": observation, "provenance": provenance}
                for observation, provenance in result.marks_fallback
            ],
            "identity": {
                "events_checked": int(result.events.get("events", 0)),
                "max_abs_residual_usd": render_decimal(result.max_abs_residual_usd),
                "max_reconciliation_gap_usd": render_decimal(result.max_reconciliation_gap_usd),
                "max_continuity_gap_usd": render_decimal(result.max_continuity_gap_usd),
                "tolerance_usd": render_decimal(tolerance),
                "identity_passed": identity_passed,
            },
        }
    )


# ---------------------------------------------------------------------------------- serialisation
def _json_default(value: object) -> object:
    """A last-resort JSON encoder for a stray Fraction or mapping view (never a silent value)."""
    if isinstance(value, Fraction):
        return render_decimal(value)
    if isinstance(value, Decimal):
        return render_decimal(value)
    if isinstance(value, Mapping):
        return {str(key): _json_default(item) for key, item in value.items()}
    raise TypeError(f"the detail row carries a non-serializable {type(value).__name__}")


def canonical_bytes(payload: Mapping[str, object], *, indent: int | None = 2) -> bytes:
    """The committed JSON's canonical bytes (sorted keys, UTF-8, one trailing newline)."""
    text = json.dumps(
        payload,
        sort_keys=True,
        indent=indent,
        ensure_ascii=False,
        separators=(",", ":") if indent is None else (",", ": "),
        default=_json_default,
    )
    return (text + "\n").encode("utf-8")


def build_detail_bytes(books: Mapping[str, BookResult]) -> tuple[bytes, int]:
    """The deterministic gzip of the per-event detail rows (``mtime=0``)."""
    rows = 0
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", mtime=0, fileobj=buffer) as handle:
        for name in BASELINE_ORDER:
            for row in books[name].detail_rows:
                if row.get("book") != name:
                    raise PaperRecordError(
                        f"{name}: a detail row of kind {row.get('kind')!r} names the book "
                        f"{row.get('book')!r}"
                    )
                handle.write(
                    (
                        json.dumps(
                            dict(row),
                            sort_keys=True,
                            separators=(",", ":"),
                            ensure_ascii=False,
                            default=_json_default,
                        )
                        + "\n"
                    ).encode("utf-8")
                )
                rows += 1
    return buffer.getvalue(), rows


@dataclass(frozen=True)
class PaperArtifacts:
    """The three committed files and the gitignored detail file's bytes."""

    files: Mapping[str, bytes]
    detail_bytes: bytes
    detail_rows: int
    content_failures: tuple[str, ...]


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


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


def _content_failures(
    *,
    payload: Mapping[str, object],
    tape: PaperTape,
    books: Mapping[str, BookResult],
    cross: Mapping[str, CrossCheckRow],
    seal: SealStatus,
    shortlist_sha: str,
    phase1_manifest_sha: str,
    json_bytes: bytes,
) -> tuple[str, ...]:
    failures: list[str] = []
    window = tape.window
    try:
        window.assert_inside()
    except PaperTapeError as error:
        failures.append(f"window placement: {error}")
    if not (window.validation_start <= window.start <= window.end <= window.validation_end):
        failures.append("the window is not inside the validation region")
    if not window.end < window.holdout_start:
        failures.append("the window is not strictly before the holdout start")
    if any(day >= window.holdout_start for day in window.decision_days):
        failures.append("a decision day reaches the holdout")
    if seal.status != HoldoutAccessStatus.NEVER_USED.value:
        failures.append(f"the seal is {seal.status!r}, not never_used")
    if seal.receipt_count not in (None, 0) or seal.event_count not in (None, 0):
        failures.append("the registry records holdout access")
    if set(books) != set(BASELINE_ORDER):
        failures.append(f"the books are {sorted(books)}, not the declared six")
    tolerance = tape.inputs.parameters_or_raise.ledger.small_fixture_cash_abs_usd
    for name in BASELINE_ORDER:
        result = books.get(name)
        if result is None:
            continue
        if len(result.days) != len(window.decision_days):
            failures.append(f"{name}: {len(result.days)} day rows, not {len(window.decision_days)}")
        if not result.events.get("events", 0):
            failures.append(f"{name}: no events were checked")
        if result.max_abs_residual_usd > float(tolerance):
            failures.append(
                f"{name}: the identity residual {result.max_abs_residual_usd} exceeds the frozen "
                f"tolerance {float(tolerance)}"
            )
        if result.max_reconciliation_gap_usd > float(tolerance):
            failures.append(
                f"{name}: the daily reconciliation gap {result.max_reconciliation_gap_usd} "
                f"exceeds the frozen tolerance {float(tolerance)} USD ([G p.19])"
            )
        if result.max_continuity_gap_usd > float(tolerance):
            failures.append(
                f"{name}: the cross-segment continuity gap {result.max_continuity_gap_usd} "
                f"exceeds the frozen tolerance {float(tolerance)} USD ([G p.19])"
            )
    for name, row in cross.items():
        if row.comparable and row.days_compared == 0:
            failures.append(f"{name}: the cross-check compared no day")
    statements = payload.get("statements")
    if not isinstance(statements, Mapping) or set(statements) != set(STATEMENTS):
        failures.append("the record does not carry the declared statements")
    for text in _walk_strings(payload):
        if text.startswith("/") or text.startswith("\\"):
            failures.append(f"an absolute path leaked into the record: {text[:60]}")
            break
    if len(json_bytes) > REPOSITORY_BUDGET_BYTES:
        failures.append(
            f"the committed record is {len(json_bytes)} bytes, above the repository's "
            f"{REPOSITORY_BUDGET_BYTES}-byte budget (docs/status.md D136)"
        )
    if tape.identity.monthly_entry_differences:
        failures.append("the complete tape's monthly entries differ from the PB5 manifest's")
    if tape.identity.daily_entries_in_span:
        failures.append("the complete tape carries daily entries inside the loaded span")
    if tape.identity.loaded_rows_at_or_after_holdout:
        failures.append("a loaded tape row is dated at or after the holdout start")
    if not payload.get("code_commit"):
        failures.append("the record carries no code commit")
    identity = payload.get("identity")
    recorded_digest = identity.get("source_digest") if isinstance(identity, Mapping) else None
    if not isinstance(recorded_digest, str) or len(recorded_digest) != 64:
        failures.append("the record carries no paper source digest")
    if phase1_manifest_sha and len(phase1_manifest_sha) != 64:
        failures.append("the Phase-1 manifest hash is not a sha256 digest")
    return tuple(failures)


# ------------------------------------------------------------------------------------ artifacts
def build_artifacts(
    *,
    tape: PaperTape,
    books: Mapping[str, BookResult],
    cross: Mapping[str, CrossCheckRow],
    seal: SealStatus,
    code_commit: str,
    crypto_spec: CryptoSpec,
    search_spec: SearchSpec,
    parameters: LedgerParameters,
    frozen_baselines: Path,
    freeze_manifest: Path,
    shortlist_freeze: Path,
    phase1_manifest: Path,
    source_digest: str,
    detail_path_citation: str = f"{DETAIL_SUBDIR.as_posix()}/{DETAIL_NAME}",
) -> PaperArtifacts:
    """Build the record, its Markdown and the manifest; write nothing."""
    if not code_commit or "/" in code_commit:
        raise PaperRecordError(f"a code commit is required, got {code_commit!r}")
    frozen_bytes = frozen_baselines.read_bytes()
    freeze_bytes = freeze_manifest.read_bytes()
    shortlist_bytes = shortlist_freeze.read_bytes()
    phase1_bytes = phase1_manifest.read_bytes()
    shortlist = json.loads(shortlist_bytes)
    if not isinstance(shortlist, Mapping):
        raise PaperRecordError(f"{shortlist_freeze}: the freeze is not a mapping")
    if list(shortlist.get("frozen_selection", [])) != []:
        raise PaperRecordError(
            "the shortlist is not empty; the paper adapter only knows the frozen baselines and "
            "the candidates' DSL sources were never persisted (recorded limitation)"
        )
    phase1 = json.loads(phase1_bytes)
    if not isinstance(phase1, Mapping):
        raise PaperRecordError(f"{phase1_manifest}: not a mapping")
    pinned = phase1.get("artifacts")
    shortlist_sha = _sha256_bytes(shortlist_bytes)
    if isinstance(pinned, Mapping):
        entry = pinned.get("shortlist_freeze.json")
        if isinstance(entry, Mapping) and entry.get("sha256") != shortlist_sha:
            raise PaperRecordError(
                "the shortlist freeze's sha256 does not match the Phase-1 manifest's pin"
            )
    for path, raw in (
        (frozen_baselines, frozen_bytes),
        (freeze_manifest, freeze_bytes),
    ):
        if not raw:
            raise PaperRecordError(f"{path}: empty artefact")
    frozen_sha = _sha256_bytes(frozen_bytes)
    freeze_sha = _sha256_bytes(freeze_bytes)
    labels: dict[str, str] = {}
    frozen = json.loads(frozen_bytes)
    sources = frozen.get("baselines") if isinstance(frozen, Mapping) else None
    if isinstance(sources, Mapping):
        for name in BASELINE_ORDER:
            source = sources.get(name)
            if isinstance(source, Mapping) and isinstance(source.get("label"), str):
                labels[name] = str(source["label"])
    detail_bytes, detail_rows = build_detail_bytes(books)
    detail_sha = _sha256_bytes(detail_bytes)
    tolerance = parameters.small_fixture_cash_abs_usd
    window = tape.window
    cost = CostModel.from_parameters(parameters)
    payload: dict[str, object] = {
        "run_type": RUN_TYPE,
        "schema_version": SCHEMA_VERSION,
        "status": "paper_harness_demonstration_not_discovery_evidence",
        "authority": {
            "plan": "docs/plan_phase1.md",
            "rule": "PD62",
            "guide": "[G pp.21, 31]",
            "design": "specs/paper_trading_design.md",
        },
        "code_commit": code_commit,
        "window": {
            "start": window.start.isoformat(),
            "end": window.end.isoformat(),
            "decision_days": len(window.decision_days),
            "validation_start": window.validation_start.isoformat(),
            "validation_end": window.validation_end.isoformat(),
            "holdout_start": window.holdout_start.isoformat(),
            "inside_validation_region": True,
            "strictly_before_holdout": True,
            "source": "specs/search_spec.yaml partition.validation_start/end and holdout_start",
        },
        "subject": {
            "shortlist": {
                "status": "empty",
                "path": "reports/phase1/shortlist_freeze.json",
                "sha256": shortlist_sha,
                "freeze_id": shortlist.get("freeze_id"),
                "frozen_selection": list(shortlist.get("frozen_selection", [])),
                "qualifying_families": list(shortlist.get("qualifying_families", [])),
                "reason": shortlist.get("reason"),
                "holdout": dict(shortlist.get("holdout", {}))
                if isinstance(shortlist.get("holdout"), Mapping)
                else None,
            },
            "baseline_rule_set": [
                {
                    "name": name,
                    "label": labels.get(name, books[name].label),
                    "module": {
                        "trend": "aiquant.crypto.baselines.trend",
                        "xsmom": "aiquant.crypto.baselines.xsmom",
                        "carry": "aiquant.crypto.baselines.carry",
                        "venue_benchmark": "aiquant.crypto.baselines.venue_benchmark",
                        "btc_buy_and_hold": "aiquant.crypto.baselines.venue_benchmark.comparator",
                        "cash": "aiquant.crypto.baselines.venue_benchmark.comparator",
                    }[name],
                }
                for name in BASELINE_ORDER
            ],
            "candidates_not_replayable": {
                "statement": (
                    "The evaluated search candidates cannot be replayed: their campaign records "
                    "persist the canonical hashes of the compiled specifications, not the DSL "
                    "sources."
                ),
                "owed_improvement": (
                    "Persist the canonical DSL source with every attempt in any future search."
                ),
            },
        },
        "statements": dict(STATEMENTS),
        "identity": {
            "rule_set": {
                "baselines": dict(labels),
                "crypto_spec": {
                    "path": "specs/crypto_spec.yaml",
                    "status": crypto_spec.value("metadata.status"),
                    "sha256": crypto_spec.sha256,
                },
                "search_spec": {
                    "path": "specs/search_spec.yaml",
                    "status": search_spec.value("metadata.status"),
                    "sha256": search_spec.sha256,
                },
                "frozen_artefact": {
                    "path": "reports/pb5/baselines.json",
                    "sha256": frozen_sha,
                    "freeze_manifest_path": "reports/pb5/baseline_freeze.json",
                    "freeze_manifest_sha256": freeze_sha,
                    "pinned_spec_status": frozen.get("header", {}).get("spec_status")
                    if isinstance(frozen.get("header"), Mapping)
                    else None,
                    "pinned_klines_manifest_sha256": frozen.get("header", {})
                    .get("data_snapshots", {})
                    .get("klines_manifest", {})
                    .get("sha256")
                    if isinstance(frozen.get("header"), Mapping)
                    else None,
                },
                "precision": tape.inputs.parameters_or_raise.precision.text,
            },
            "source_digest": source_digest,
            "tape": dict(tape.identity.as_mapping()),
            "cost_model": {
                "label": cost.label,
                "taker_fee_bp_per_side": render_decimal(cost.taker_fee_bp_per_side),
                "half_spread_bp_per_side": render_decimal(cost.half_spread_bp_per_side),
                "slippage_impact_bp_per_side": render_decimal(cost.slippage_impact_bp_per_side),
                "total_bp_per_side": render_decimal(parameters.total_bp_per_side),
                "scenarios": list(parameters.cost_scenario_multipliers),
                "decision_scenario": "1x",
                "benchmark_and_comparators": (
                    "no execution costs and no funding: their frozen [G p.15] definitions"
                ),
            },
            "seal": dict(seal.as_mapping()),
        },
        "books": {
            name: dict(
                _book_payload(
                    books[name],
                    label=labels.get(name, books[name].label),
                    tolerance=tolerance,
                )
            )
            for name in BASELINE_ORDER
        },
        "cross_check": {
            "policy": (
                "Every window day present in the frozen artefact's own calendar is compared. "
                "Never claim identity that was not measured: difference_zero is true only when "
                "every published difference is exactly zero. The state, path, convention and "
                "tape/spec differences are named and measured."
            ),
            "start_state": books["trend"].start_state,
            "frozen_artefact": {
                "path": "reports/pb5/baselines.json",
                "sha256": frozen_sha,
                "freeze_manifest_path": "reports/pb5/baseline_freeze.json",
                "freeze_manifest_sha256": freeze_sha,
            },
            "per_baseline": {name: dict(cross[name].as_mapping()) for name in BASELINE_ORDER},
            "notes": {
                "bitcoin_comparator": (
                    "The frozen BTC value is a full-sample two-point return (2020-03-30 -> "
                    "2026-10-01); the paper value is the window's own (2023-12-31 -> 2025-03-31). "
                    "They are on different windows and are never compared as if equal."
                )
            },
        },
        "limitations": list(LIMITATIONS),
        "detail": {
            "path": detail_path_citation,
            "sha256": detail_sha,
            "bytes": len(detail_bytes),
            "rows": detail_rows,
            "content": (
                "one row per book, day, rule decision and engine event (positions, marks, "
                "equity, deltas, fees, funding, residual, fill notional); gzip mtime=0"
            ),
            "note": "gitignored detail: the committed record carries its digest and summary",
        },
        "sizes": {
            "policy": (
                "the committed artifacts' byte counts are recorded in manifest.json; the detail "
                "file's digest, byte count and row count are recorded here"
            ),
            "repository_budget_bytes": REPOSITORY_BUDGET_BYTES,
            "detail_bytes": len(detail_bytes),
            "detail_rows": detail_rows,
        },
        "content_assertions": {},
    }
    json_bytes_candidate = canonical_bytes(payload)
    failures = _content_failures(
        payload=payload,
        tape=tape,
        books=books,
        cross=cross,
        seal=seal,
        shortlist_sha=shortlist_sha,
        phase1_manifest_sha=_sha256_bytes(phase1_bytes),
        json_bytes=json_bytes_candidate,
    )
    payload["content_assertions"] = {
        "assertions": [
            "the window is inside the validation region",
            "the window is strictly before the holdout start; every decision day too",
            "the shortlist is empty and its sha256 matches the Phase-1 manifest's pin",
            "the holdout seal is never_used with zero receipts and zero access events",
            "all six books cover every decision day",
            "the engine identity residual is within the frozen tolerance on every book",
            "each comparable book has a measured cross-check with at least one compared day",
            "the record carries the four declared statements",
            "no absolute path appears in the record",
            "the committed record is below the repository's 24 MiB budget (docs/status.md D136)",
            "the complete tape's monthly entries are entry-identical to the PB5 manifest's in span",
            "the complete tape carries no daily entry inside the loaded span",
            "no loaded tape row is dated at or after the holdout start",
            "the record carries the code commit",
        ],
        "failures": list(failures),
        "passed": not failures,
    }
    if failures:
        raise PaperRecordError("content assertions failed: " + "; ".join(failures))
    json_bytes = canonical_bytes(payload)
    markdown = render_markdown(payload)
    markdown_bytes = markdown.encode("utf-8")
    manifest = {
        "record_type": "paper_artifacts",
        "schema_version": SCHEMA_VERSION,
        "generated_from": {
            "complete_tape": {
                "path": tape.identity.complete_manifest_path,
                "sha256": tape.identity.complete_manifest_sha256,
            },
            "pb5_inputs_manifest": {
                "path": tape.identity.pb5_manifest_path,
                "sha256": tape.identity.pb5_manifest_sha256,
            },
            "frozen_baselines": {
                "path": "reports/pb5/baselines.json",
                "sha256": frozen_sha,
            },
            "freeze_manifest": {
                "path": "reports/pb5/baseline_freeze.json",
                "sha256": freeze_sha,
            },
            "shortlist_freeze": {
                "path": "reports/phase1/shortlist_freeze.json",
                "sha256": shortlist_sha,
            },
            "phase1_manifest": {
                "path": "reports/phase1/manifest.json",
                "sha256": _sha256_bytes(phase1_bytes),
            },
            "crypto_spec": {
                "path": "specs/crypto_spec.yaml",
                "status": str(crypto_spec.value("metadata.status")),
                "sha256": crypto_spec.sha256,
            },
            "search_spec": {
                "path": "specs/search_spec.yaml",
                "status": str(search_spec.value("metadata.status")),
                "sha256": search_spec.sha256,
            },
            "code_commit": code_commit,
            "source_digest": source_digest,
            "detail": {
                "path": detail_path_citation,
                "sha256": detail_sha,
                "bytes": len(detail_bytes),
                "rows": detail_rows,
            },
        },
        "artifacts": {
            PAPER_RECORD_JSON: {
                "bytes": len(json_bytes),
                "sha256": _sha256_bytes(json_bytes),
            },
            PAPER_RECORD_MD: {
                "bytes": len(markdown_bytes),
                "sha256": _sha256_bytes(markdown_bytes),
            },
        },
        "manifest_note": "the manifest does not hash itself",
        "content_assertions": payload["content_assertions"],
    }
    manifest_bytes = canonical_bytes(manifest)
    files = MappingProxyType(
        {
            PAPER_RECORD_JSON: json_bytes,
            PAPER_RECORD_MD: markdown_bytes,
            MANIFEST_JSON: manifest_bytes,
        }
    )
    return PaperArtifacts(
        files=files,
        detail_bytes=detail_bytes,
        detail_rows=detail_rows,
        content_failures=(),
    )


def _mapping(value: object, *, what: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise PaperRecordError(f"{what}: not a mapping")
    return value


def render_markdown(payload: Mapping[str, object]) -> str:
    """The human rendering of the record's own values (no value exists only here)."""
    lines: list[str] = []
    window = _mapping(payload["window"], what="window")
    identity = _mapping(payload["identity"], what="identity")
    lines.append("# Paper run — the frozen PB5 baseline rule set (PD62)")
    lines.append("")
    statements = _mapping(payload["statements"], what="statements")
    for key in (
        "shortlist_is_empty",
        "harness_demonstration",
        "not_evidence_for_the_discovery",
        "holdout_untouched",
    ):
        lines.append(f"> {statements[key]}")
        lines.append("")
    lines.append("## Window")
    lines.append("")
    lines.append(
        f"`{window['start']}` .. `{window['end']}` — {window['decision_days']} decision days. "
        f"Validation region `{window['validation_start']}` .. `{window['validation_end']}`; "
        f"holdout starts `{window['holdout_start']}`. The window is strictly inside the validation "
        "region and strictly before the holdout."
    )
    lines.append("")
    lines.append("## Identity")
    lines.append("")
    tape = _mapping(identity["tape"], what="identity.tape")
    complete = _mapping(tape["complete_tape"], what="tape.complete_tape")
    pb5_manifest = _mapping(tape["pb5_inputs_manifest"], what="tape.pb5_inputs_manifest")
    membership = _mapping(tape["membership_log"], what="tape.membership_log")
    funding_manifest = _mapping(tape["funding_manifest"], what="tape.funding_manifest")
    mark_manifest = _mapping(tape["mark_manifest"], what="tape.mark_manifest")
    lines.append("| identity | value |")
    lines.append("|---|---|")
    lines.append(f"| complete tape | `{complete['sha256']}` |")
    lines.append(f"| world hash | `{tape['world_hash']}` |")
    lines.append(f"| PB5 inputs manifest | `{pb5_manifest['sha256']}` |")
    lines.append(f"| membership log | `{membership['sha256']}` |")
    lines.append(f"| funding manifest | `{funding_manifest['sha256']}` |")
    lines.append(f"| mark manifest | `{mark_manifest['sha256']}` |")
    rule_set = _mapping(identity["rule_set"], what="identity.rule_set")
    crypto = _mapping(rule_set["crypto_spec"], what="rule_set.crypto_spec")
    search = _mapping(rule_set["search_spec"], what="rule_set.search_spec")
    lines.append(f"| crypto spec | `{crypto['status']}` `{crypto['sha256']}` |")
    lines.append(f"| search spec | `{search['status']}` |")
    frozen = _mapping(rule_set["frozen_artefact"], what="rule_set.frozen_artefact")
    lines.append(f"| frozen baselines | `{frozen['sha256']}` |")
    lines.append(f"| freeze manifest | `{frozen['freeze_manifest_sha256']}` |")
    lines.append(f"| code commit | `{payload['code_commit']}` |")
    seal = _mapping(identity["seal"], what="identity.seal")
    lines.append(
        f"| holdout seal | `{seal['status']}` (receipts {seal['receipt_count']}, "
        f"events {seal['event_count']}) |"
    )
    lines.append("")
    books = _mapping(payload["books"], what="books")
    lines.append("## Books")
    lines.append("")
    lines.append("| book | cumulative net | cumulative gross | max drawdown | events | identity |")
    lines.append("|---|---|---|---|---|---|")
    for name in BASELINE_ORDER:
        book = _mapping(books[name], what=f"books.{name}")
        drawdown = _mapping(book["drawdown"], what=f"books.{name}.drawdown")
        identity_block = _mapping(book["identity"], what=f"books.{name}.identity")
        events = _mapping(book["events"], what=f"books.{name}.events")
        lines.append(
            f"| `{name}` | {book['cumulative_net_return']} | {book['cumulative_gross_return']} | "
            f"{drawdown['max_drawdown']} | {events.get('events', 0)} | "
            f"{'passed' if identity_block['identity_passed'] else 'FAILED'} |"
        )
    lines.append("")
    lines.append("## Cross-check against `reports/pb5/baselines.json`")
    lines.append("")
    lines.append("| book | comparable | days | max abs diff | mean abs diff | sum diff | zero |")
    lines.append("|---|---|---|---|---|---|---|")
    cross = _mapping(payload["cross_check"], what="cross_check")
    per = _mapping(cross["per_baseline"], what="cross_check.per_baseline")
    for name in BASELINE_ORDER:
        row = _mapping(per[name], what=f"cross_check.{name}")
        lines.append(
            f"| `{name}` | {row['comparable']} | {row['days_compared']} | "
            f"{row['max_abs_diff']} | {row['mean_abs_diff']} | {row['sum_diff']} | "
            f"{row['difference_zero']} |"
        )
    lines.append("")
    lines.append(
        "Every difference is explained by the record's `reason` field: the cold start versus the "
        "frozen full-tape state, the independent ledger path, the daily mark basis and the "
        "tape/spec pins."
    )
    lines.append("")
    detail = _mapping(payload["detail"], what="detail")
    lines.append("## Detail and limitations")
    lines.append("")
    lines.append(
        f"The gitignored detail file `{detail['path']}` carries {detail['rows']} rows "
        f"({detail['bytes']} bytes, sha256 `{detail['sha256']}`)."
    )
    lines.append("")
    limitations = payload["limitations"]
    if not isinstance(limitations, Sequence) or isinstance(limitations, (str, bytes)):
        raise PaperRecordError("limitations: not a sequence")
    lines.extend(f"- {limitation}" for limitation in limitations)
    lines.append("")
    lines.append(
        "The committed artifacts' byte counts are recorded in `manifest.json`. The record is "
        "read-only over `data/**`; the run makes no network call and uses no key."
    )
    lines.append("")
    return "\n".join(lines)


def write_artifacts(
    artifacts: PaperArtifacts, reports_dir: Path, detail_dir: Path
) -> tuple[Path, ...]:
    """Write the three committed files and the deterministic detail file (the only writes)."""
    directory = reports_dir / REPORTS_SUBDIR.name
    directory.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for name in ARTIFACT_NAMES:
        path = directory / name
        path.write_bytes(artifacts.files[name])
        paths.append(path)
    detail_directory = detail_dir / DETAIL_SUBDIR.name
    detail_directory.mkdir(parents=True, exist_ok=True)
    detail_path = detail_directory / DETAIL_NAME
    detail_path.write_bytes(artifacts.detail_bytes)
    paths.append(detail_path)
    return tuple(paths)


def check_artifacts(
    artifacts: PaperArtifacts, reports_dir: Path, detail_dir: Path
) -> tuple[str, ...]:
    """Compare every regenerated byte with the committed files (and the detail, when present)."""
    mismatches: list[str] = []
    directory = reports_dir / REPORTS_SUBDIR.name
    for name in ARTIFACT_NAMES:
        path = directory / name
        if not path.is_file():
            mismatches.append(f"{name}: missing")
            continue
        if path.read_bytes() != artifacts.files[name]:
            mismatches.append(f"{name}: differs from the regeneration")
    detail_path = detail_dir / DETAIL_SUBDIR.name / DETAIL_NAME
    if detail_path.is_file() and detail_path.read_bytes() != artifacts.detail_bytes:
        mismatches.append(f"{DETAIL_NAME}: differs from the regeneration")
    return tuple(mismatches)
