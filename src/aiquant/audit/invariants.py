"""Domain invariants of the normalized SimFin tables (WP4, [G p.7]).

[G p.7]: "Validate domain invariants: high >= open/close >= low; nonnegative volume; unique times;
monotonic effective intervals; no overlapping security mappings; compatible price/share
adjustment bases; and available_at no earlier than the documented information event."

Each check returns an :class:`InvariantResult` with counts and a bounded, sorted sample of KEYS
(never values: committed reports must not carry vendor values). A failed check is data, not an
exception: the caller decides (the release gate refuses a failed schema or duplicate check).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import polars as pl

__all__ = [
    "SAMPLE_LIMIT",
    "InvariantResult",
    "check_availability_order",
    "check_high_low",
    "check_monotonic_intervals",
    "check_no_zero_price_marked_ok",
    "check_non_overlapping_intervals",
    "check_unique_keys",
    "check_volume_nonnegative",
    "run_bar_invariants",
]

#: Engineering bound on the number of violating keys kept per check (design section 10).
SAMPLE_LIMIT: Final = 20


@dataclass(frozen=True)
class InvariantResult:
    """Outcome of one invariant check.

    ``checked`` is the number of rows (or groups) the rule applied to, ``violations`` the number
    that broke it, ``sample_keys`` up to :data:`SAMPLE_LIMIT` sorted violating keys.
    """

    name: str
    description: str
    checked: int
    violations: int
    sample_keys: tuple[str, ...]

    @property
    def passed(self) -> bool:
        """True when no row violates the rule."""
        return self.violations == 0

    def to_dict(self) -> dict[str, object]:
        """JSON-compatible form (keys only, no vendor values)."""
        return {
            "name": self.name,
            "description": self.description,
            "checked": self.checked,
            "violations": self.violations,
            "passed": self.passed,
            "sample_keys": list(self.sample_keys),
        }


def _key_sample(frame: pl.DataFrame, columns: Sequence[str]) -> tuple[str, ...]:
    if frame.height == 0:
        return ()
    keys = frame.select(pl.concat_str([pl.col(c).cast(pl.Utf8) for c in columns], separator="|"))
    return tuple(sorted(keys.to_series().to_list())[:SAMPLE_LIMIT])


def _usable(bars: pl.DataFrame) -> pl.DataFrame:
    return bars.filter(pl.col("quote_status") == "ok")


def check_high_low(bars: pl.DataFrame) -> tuple[InvariantResult, InvariantResult]:
    """``High >= max(Open, Close)`` and ``Low <= min(Open, Close)`` on usable quotes."""
    usable = _usable(bars)
    high_bad = usable.filter(pl.col("High") < pl.max_horizontal("Open", "Close"))
    low_bad = usable.filter(pl.col("Low") > pl.min_horizontal("Open", "Close"))
    key = ("SimFinId", "Date")
    return (
        InvariantResult(
            "ohlc_high",
            "High >= max(Open, Close) on usable quotes",
            usable.height,
            high_bad.height,
            _key_sample(high_bad, key),
        ),
        InvariantResult(
            "ohlc_low",
            "Low <= min(Open, Close) on usable quotes",
            usable.height,
            low_bad.height,
            _key_sample(low_bad, key),
        ),
    )


def check_volume_nonnegative(bars: pl.DataFrame) -> InvariantResult:
    """``Volume >= 0`` on every row; a null volume is a violation (missing is not zero)."""
    bad = bars.filter((pl.col("Volume") < 0) | pl.col("Volume").is_null())
    return InvariantResult(
        "volume_nonnegative",
        "Volume >= 0 and not null",
        bars.height,
        bad.height,
        _key_sample(bad, ("SimFinId", "Date")),
    )


def check_no_zero_price_marked_ok(bars: pl.DataFrame) -> InvariantResult:
    """No usable quote may carry a zero price in Open, High, Low or Close.

    A partial zero (for example Low = 0 with a positive Close) is a vendor rounding artefact kept
    under a quality flag, so it is reported by its own flag count, not here: this rule covers the
    all-zero vendor encoding, which must never be marked usable.
    """
    bad = _usable(bars).filter(
        (pl.col("Open") == 0)
        & (pl.col("High") == 0)
        & (pl.col("Low") == 0)
        & (pl.col("Close") == 0)
    )
    return InvariantResult(
        "no_zero_ohlc_marked_usable",
        "an all-zero OHLC row is never a usable quote",
        bars.height,
        bad.height,
        _key_sample(bad, ("SimFinId", "Date")),
    )


def check_unique_keys(frame: pl.DataFrame, columns: Sequence[str], name: str) -> InvariantResult:
    """Every combination of ``columns`` occurs at most once (a null in a key counts as a value)."""
    counts = frame.group_by(list(columns)).agg(n=pl.len()).filter(pl.col("n") > 1)
    duplicate_rows = int(counts["n"].sum()) if counts.height else 0
    return InvariantResult(
        name,
        f"unique key ({', '.join(columns)})",
        frame.height,
        duplicate_rows,
        _key_sample(counts, columns),
    )


def check_monotonic_intervals(
    frame: pl.DataFrame, valid_from: str, valid_to: str, key_columns: Sequence[str], name: str
) -> InvariantResult:
    """Effective intervals are well-ordered: ``valid_from <= valid_to`` and, inside one mapping
    key, each interval starts no earlier than the previous interval started (rows sorted by
    ``valid_from``). Rows with a null bound are skipped (their absence carries a reason code)."""
    dated = frame.filter(pl.col(valid_from).is_not_null() & pl.col(valid_to).is_not_null())
    inverted = dated.filter(pl.col(valid_from) > pl.col(valid_to))
    ordered = dated.sort([*key_columns, valid_from, valid_to]).with_columns(
        prev_from=pl.col(valid_from).shift(1).over(list(key_columns))
    )
    out_of_order = ordered.filter(
        pl.col("prev_from").is_not_null() & (pl.col(valid_from) < pl.col("prev_from"))
    )
    bad = pl.concat([inverted.select(key_columns), out_of_order.select(key_columns)]).unique()
    return InvariantResult(
        name,
        f"{valid_from} <= {valid_to} and interval starts non-decreasing per "
        f"({', '.join(key_columns)})",
        dated.height,
        bad.height,
        _key_sample(bad, key_columns),
    )


def check_non_overlapping_intervals(
    frame: pl.DataFrame, key: str, valid_from: str, valid_to: str, id_column: str, name: str
) -> InvariantResult:
    """No two DIFFERENT ids sharing one mapping ``key`` value have overlapping closed intervals.

    Rows with a null key or a null bound are skipped. Violations count keys (not pairs).
    """
    dated = frame.filter(
        pl.col(key).is_not_null()
        & pl.col(valid_from).is_not_null()
        & pl.col(valid_to).is_not_null()
    ).select(key, id_column, valid_from, valid_to)
    left = dated.rename({id_column: "id_a", valid_from: "from_a", valid_to: "to_a"})
    right = dated.rename({id_column: "id_b", valid_from: "from_b", valid_to: "to_b"})
    overlaps = (
        left.join(right, on=key)
        .filter(
            (pl.col("id_a") < pl.col("id_b"))
            & (pl.col("from_a") <= pl.col("to_b"))
            & (pl.col("from_b") <= pl.col("to_a"))
        )
        .select(key)
        .unique()
    )
    return InvariantResult(
        name,
        f"intervals with the same {key} and different {id_column} do not overlap",
        dated.height,
        overlaps.height,
        _key_sample(overlaps, (key,)),
    )


def check_availability_order(versions: pl.DataFrame) -> InvariantResult:
    """``available_at >= published_at`` and ``available_at >= event_time`` on every row (D10)."""
    bad = versions.filter(
        (pl.col("available_at") < pl.col("published_at"))
        | (pl.col("available_at") < pl.col("event_time"))
    )
    return InvariantResult(
        "available_at_not_before_information_event",
        "available_at >= published_at and available_at >= event_time (D10)",
        versions.height,
        bad.height,
        _key_sample(bad, ("row_id",)),
    )


def run_bar_invariants(bars: pl.DataFrame) -> tuple[InvariantResult, ...]:
    """All price-table invariants: OHLC order, volume, zero-quote rule, unique keys."""
    high, low = check_high_low(bars)
    return (
        high,
        low,
        check_volume_nonnegative(bars),
        check_no_zero_price_marked_ok(bars),
        check_unique_keys(bars, ("SimFinId", "Date"), "unique_simfinid_date"),
        check_unique_keys(bars, ("Ticker", "Date"), "unique_ticker_date"),
    )
