"""The C5 world -> evaluator table contract (M2) and the exact rendering rules.

Design: ``specs/c5_design.md`` sections 3.1 and 6.

Every C5 world emits the five c3 release tables with the headers of
``tests/fixtures/hand/c3/SCHEMA.md`` section 4 **character for character** (the M2 contract; the
fixture's ``verify_oracle.py`` asserts each emitted header equals its declared string). Cells are
strings: UTF-8, LF line endings, no quoting, written in the declared file order, so a shape drift
cannot hide behind a CSV dialect.

Rendering rules (fixture-verified before this module was written, design section 11 item 1):

* a price is published at **12 significant digits** with ``ROUND_HALF_EVEN``
  (``100*exp(0.0005)`` -> ``100.050012502``, not the 10-decimal rounding);
* an irrational moment is published at 25 significant digits (the fit report's convention);
* an exact rational is published as its reduced fraction (``"96/173"``) or its exact decimal;
* an instant is the venue's millisecond UTC form ``YYYY-MM-DDTHH:MM:SS.mmmZ`` (D86);
* a boolean is ``true``/``false``; an absent reason is the empty cell (the c3 CSV convention).

No float is ever constructed: every value entering a world table is an exact
:class:`fractions.Fraction` or a :class:`decimal.Decimal` rendering of one.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Context, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Final

__all__ = [
    "M2_FILE_ORDER",
    "M2_HEADERS",
    "PB2_EXCLUSION_REASONS",
    "PB2_MEDIAN_DAILY_QUOTE_VOLUME_MIN_SOURCE",
    "TableSet",
    "parse_instant_text",
    "render_12_significant",
    "render_25_significant",
    "render_bool",
    "render_fraction",
    "render_instant_text",
    "validate_pb2_ledger",
]

#: The five tables and their **verbatim** c3 headers (fixture SCHEMA section 4).
M2_HEADERS: Final[Mapping[str, tuple[str, ...]]] = {
    "bars_daily": (
        "instrument_id",
        "symbol",
        "day",
        "date",
        "close",
        "quote_volume",
        "hours",
        "close_time",
        "usable",
        "reason",
    ),
    "bars_hourly": (
        "instrument_id",
        "symbol",
        "open_time",
        "close_time",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "quote_volume",
        "kind",
    ),
    "funding": (
        "instrument_id",
        "calc_time",
        "funding_interval_hours",
        "rate",
        "settlement_mark",
        "settlement_mark_alternative_d86",
    ),
    "hourly_mark_bars": (
        "instrument_id",
        "open_time",
        "close_time",
        "mark_open",
        "mark_close",
    ),
    "universe_member": (
        "universe_id",
        "decision_time",
        "instrument_id",
        "eligible",
        "lagged_rank",
        "lagged_median_daily_quote_volume",
        "exclusion_reasons",
        "supporting_information_cutoff",
    ),
}

#: The declared file order (the c3 release order the data version digests).
M2_FILE_ORDER: Final[tuple[tuple[str, str], ...]] = (
    ("bars_daily", "bars_daily.csv"),
    ("bars_hourly", "bars_hourly.csv"),
    ("funding", "funding.csv"),
    ("hourly_mark_bars", "hourly_mark_bars.csv"),
    ("universe_member", "universe_member.csv"),
)

#: The date-carrying column of each table (the region gate's own row key, PD51).
_DATE_COLUMN: Final[Mapping[str, str]] = {
    "bars_daily": "date",
    "bars_hourly": "open_time",
    "funding": "calc_time",
    "hourly_mark_bars": "open_time",
    "universe_member": "decision_time",
}

#: The PB2 exclusion vocabulary (``specs/crypto_spec.yaml`` ``eligibility.exclusion_reason_codes``).
PB2_EXCLUSION_REASONS: Final[frozenset[str]] = frozenset(
    {
        "not_perpetual_dated_delivery",
        "archive_settled_artifact",
        "mark_or_funding_coverage_missing",
        "incomplete_feature_window",
        "below_min_observed_days",
        "below_median_daily_quote_volume",
        "invalid_or_missing_metadata",
        "stablecoin_underlying",
        "leveraged_token",
        "outside_top_50",
        "non_crypto_contract_type",
    }
)

#: Where the PB2 liquidity threshold comes from (read from the frozen crypto spec, never invented).
PB2_MEDIAN_DAILY_QUOTE_VOLUME_MIN_SOURCE: Final = (
    "specs/crypto_spec.yaml eligibility.median_daily_quote_volume_min ([G p.35]); "
    "eligibility.liquidity_threshold_boundary: inclusive_greater_than_or_equal ([G p.14])"
)

_INSTANT_RE: Final = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")


def render_12_significant(value: Decimal) -> str:
    """The CSV price rendering: 12 significant digits, ``ROUND_HALF_EVEN`` (design section 11)."""
    return str(+Context(prec=12, rounding=ROUND_HALF_EVEN).create_decimal(value))


def render_25_significant(value: Decimal) -> str:
    """The fixture's 25-significant-digit rendering for an irrational fitted moment."""
    return str(+Context(prec=25, rounding=ROUND_HALF_EVEN).create_decimal(value))


def render_fraction(value: Fraction) -> str:
    """An exact rational as its reduced fraction (``"5"``, ``"-3/2"``)."""
    return str(value)


def render_bool(value: bool) -> str:
    """The c3 boolean spelling."""
    return "true" if value else "false"


def render_instant_text(instant: datetime) -> str:
    """The venue's millisecond UTC form (D86): ``YYYY-MM-DDTHH:MM:SS.mmmZ``.

    Raises:
        ValueError: the instant is not timezone-aware UTC.
    """
    offset = instant.utcoffset()
    if instant.tzinfo is None or offset is None or offset.total_seconds() != 0:
        raise ValueError("an instant must be timezone-aware UTC")
    return (
        f"{instant.year:04d}-{instant.month:02d}-{instant.day:02d}T"
        f"{instant.hour:02d}:{instant.minute:02d}:{instant.second:02d}."
        f"{instant.microsecond // 1000:03d}Z"
    )


def parse_instant_text(text: str) -> datetime:
    """Parse the venue's millisecond UTC form back to an aware ``datetime``.

    Raises:
        ValueError: the string is not that canonical form (never a loose parse).
    """
    if _INSTANT_RE.fullmatch(text) is None:
        raise ValueError(f"not a canonical millisecond UTC instant: {text!r}")
    return datetime(
        int(text[0:4]),
        int(text[5:7]),
        int(text[8:10]),
        int(text[11:13]),
        int(text[14:16]),
        int(text[17:19]),
        int(text[20:23]) * 1000,
        tzinfo=UTC,
    )


@dataclass(frozen=True, slots=True)
class TableSet:
    """A world's five M2 tables as exact string cells, plus their content hashes.

    The constructor validates the shape (every table present, every row's cell count equal to its
    header's) so an emitter bug fails at construction, not at a consumer.
    """

    tables: Mapping[str, tuple[tuple[str, ...], ...]]

    def __post_init__(self) -> None:
        declared = {name for name, _ in M2_FILE_ORDER}
        if set(self.tables) != declared:
            raise ValueError(
                f"a world emits exactly the five M2 tables {sorted(declared)}; got "
                f"{sorted(self.tables)}"
            )
        for name, _ in M2_FILE_ORDER:
            header = M2_HEADERS[name]
            for row in self.tables[name]:
                if len(row) != len(header):
                    raise ValueError(
                        f"{name}: a row has {len(row)} cells but the M2 header declares "
                        f"{len(header)}"
                    )

    def header(self, name: str) -> tuple[str, ...]:
        """The verbatim c3 header of one table."""
        return M2_HEADERS[name]

    def rows(self, name: str) -> tuple[tuple[str, ...], ...]:
        """The rows of one table, in emission order."""
        return self.tables[name]

    def to_csv_text(self, name: str) -> str:
        """The table as the exact CSV file text: header line, LF rows, trailing LF."""
        lines = [",".join(M2_HEADERS[name])]
        lines.extend(",".join(row) for row in self.tables[name])
        return "".join(line + "\n" for line in lines)

    def table_sha256(self, name: str) -> str:
        """SHA-256 of the table's exact CSV bytes."""
        return hashlib.sha256(self.to_csv_text(name).encode("utf-8")).hexdigest()

    def world_hash(self) -> str:
        """SHA-256 over the declared file order's ``name\\0table_sha256`` lines.

        Two builds of one world agree; a single cell change moves it. This is the hash
        ``make nulls`` prints twice (design section 6, invariant 1).
        """
        material = "".join(f"{name}\0{self.table_sha256(name)}\n" for name, _ in M2_FILE_ORDER)
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def write(self, directory: Path | str) -> tuple[Path, ...]:
        """Write the five CSVs into ``directory`` (created if needed); return their paths."""
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        for name, file_name in M2_FILE_ORDER:
            path = root / file_name
            path.write_text(self.to_csv_text(name), encoding="utf-8", newline="")
            written.append(path)
        return tuple(written)

    def with_table(self, name: str, rows: Sequence[Sequence[str]]) -> TableSet:
        """A copy with one table replaced (used by the leakage trap's declared injections)."""
        tables = dict(self.tables)
        tables[name] = tuple(tuple(row) for row in rows)
        return TableSet(tables=tables)

    def restrict_to_days(self, days: frozenset[str]) -> TableSet:
        """A copy holding only the rows dated inside ``days`` (a region-scoped view).

        The seal gates every row by its **date** (PD51), so a discovery-region run reads the
        discovery prefix of a world that carries a synthetic holdout. This is that view: the same
        cells, restricted, never rewritten.
        """
        tables: dict[str, tuple[tuple[str, ...], ...]] = {}
        for name, _ in M2_FILE_ORDER:
            column = _DATE_COLUMN[name]
            index = M2_HEADERS[name].index(column)
            tables[name] = tuple(row for row in self.tables[name] if row[index][:10] in days)
        return TableSet(tables=tables)

    def rows_matching(self, name: str, **cells: str) -> tuple[tuple[str, ...], ...]:
        """The rows of one table whose named cells equal the given values."""
        header = M2_HEADERS[name]
        columns = {header.index(key): value for key, value in cells.items()}
        return tuple(
            row for row in self.tables[name] if all(row[i] == v for i, v in columns.items())
        )


def validate_pb2_ledger(
    rows: Iterable[Sequence[str]],
    *,
    median_daily_quote_volume_min: Fraction,
) -> None:
    """Check a published ``universe_member`` ledger against the frozen PB2 rule.

    The worlds publish the PB2 gate's output as an input (PD45; fixture reading R1); this
    function
    only asserts the ledger a world declares is one the frozen gate could have produced:

    * every ``eligible=true`` row carries no exclusion reason and a lagged median at or above the
      inclusive threshold (``eligibility.liquidity_threshold_boundary``);
    * every ``eligible=false`` row carries at least one reason from the PB2 vocabulary;
    * within a decision, ``lagged_rank`` runs ``1..N`` ordered by descending lagged median volume
      with the frozen instrument-id-ascending tie-break (PD5).

    Raises:
        ValueError: the ledger contradicts the frozen PB2 rule.
    """
    by_decision: dict[str, list[Sequence[str]]] = {}
    for row in rows:
        instrument_id = row[2]
        eligible = row[3] == "true"
        median = Fraction(row[5])
        reasons = row[6]
        if eligible:
            if reasons:
                raise ValueError(f"{instrument_id}: eligible with exclusion reason {reasons!r}")
            if median < median_daily_quote_volume_min:
                raise ValueError(
                    f"{instrument_id}: eligible at {median} below the inclusive PB2 threshold "
                    f"{median_daily_quote_volume_min}"
                )
        else:
            if not reasons:
                raise ValueError(f"{instrument_id}: ineligible without an exclusion reason")
            for reason in reasons.split(";"):
                if reason not in PB2_EXCLUSION_REASONS:
                    raise ValueError(
                        f"{instrument_id}: {reason!r} is not in the PB2 exclusion vocabulary"
                    )
        by_decision.setdefault(row[1], []).append(row)
    for decision, decision_rows in by_decision.items():
        ordered = sorted(decision_rows, key=lambda r: (-Fraction(r[5]), r[2]))
        ranks = [int(r[4]) for r in ordered]
        if ranks != list(range(1, len(ordered) + 1)):
            raise ValueError(
                f"{decision}: lagged ranks are not 1..N in descending-volume (PD5) order: {ranks}"
            )
