"""The per-trial result: the daily series, the summary, the packet and the deterministic hash.

Design: ``specs/c3_design.md`` sections 3 (stage 10) and 6. The **summary** is always produced
(the daily series plus the moments the C4 family statistics need); the **full packet** is
materialized only for candidates reaching ``screened`` and above (a reading of `[G p.20, 32]`).

The daily series reaches the registry through C1's compressed store
(:func:`aiquant.registry.trials.record_result_array` — zstd Parquet under a caller-supplied root,
with a pointer + sha256 + row count + calendar version) and is read back through
:meth:`aiquant.registry.trials.ResultArrayStore.read`, which verifies the pointer first, so a torn
array can never enter a family statistic silently. A non-terminating rational is stored at the
declared 15-significant-digit rendering and the exact fraction stays in the trial result (and in its
hash): the file carries a faithful decimal, never a float.

**Determinism.** :meth:`TrialResult.result_hash` is the SHA-256 of the canonical JSON of the
result's own content, so two runs on identical inputs produce identical series, packets and hashes.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Final

from aiquant.holdout.seal import AccessContext, Store, require_in_region
from aiquant.registry.sqlite_events import canonical_json
from aiquant.registry.trials import ArrayPointer, ResultArrayStore, record_result_array
from aiquant.runs.numbers import decimal_text, exact_text
from aiquant.search.eval.account import DayRecord
from aiquant.search.eval.errors import EvaluationInputError
from aiquant.search.eval.ic import IcSeries
from aiquant.search.eval.packet import ResultPacket, SummaryMoments, day_record_text

__all__ = [
    "STORED_DECIMAL_SIGNIFICANT_DIGITS",
    "TrialResult",
    "TrialSeries",
    "read_series",
    "store_series",
]

#: The precision a non-terminating rational is rendered at in a stored series (`runs.numbers`).
STORED_DECIMAL_SIGNIFICANT_DIGITS = 15


#: The class-7 threshold for one exact quantity's text (D136/D137; the same 200 the packet's
#: own rule uses): below it the plain ``n/d`` text, above it the declared digest form.
MAX_FRACTION_CHARS: Final = 200


@dataclass(frozen=True, slots=True)
class TrialSeries:
    """The daily series of one trial: the three return lines and their equity paths."""

    days: tuple[str, ...]
    starting_equity: Fraction
    net_returns: tuple[Fraction, ...]
    gross_returns: tuple[Fraction, ...]
    no_cost_returns: tuple[Fraction, ...]
    equity_path: tuple[Fraction, ...]
    no_cost_equity_path: tuple[Fraction, ...]

    def __post_init__(self) -> None:
        lengths = {
            len(self.days),
            len(self.net_returns),
            len(self.gross_returns),
            len(self.no_cost_returns),
            len(self.equity_path),
            len(self.no_cost_equity_path),
        }
        if len(lengths) != 1:
            raise EvaluationInputError("a series' lines and its calendar must be the same length")
        if not self.days:
            raise EvaluationInputError(
                "an empty series is not stored; a missing series is null with a reason"
            )

    def stored_decimals(self, line: str) -> tuple[str, ...]:
        """One line's stored decimal strings (the house 15-significant-digit rendering rule).

        Raises:
            EvaluationInputError: the line is not one of ``net_return``/``gross_return``.
        """
        if line == "net_return":
            values = self.net_returns
        elif line == "gross_return":
            values = self.gross_returns
        else:
            raise EvaluationInputError(
                f"the store's columns are net_return and gross_return; got {line!r}"
            )
        return tuple(decimal_text(value)[0] for value in values)

    def arrays(self) -> Mapping[str, tuple[Sequence[str], Sequence[str]]]:
        """``{column: (dates, decimal values)}`` for C1's result-array store."""
        return {
            "net_return": (self.days, self.stored_decimals("net_return")),
            "gross_return": (self.days, self.stored_decimals("gross_return")),
        }


@dataclass(frozen=True, slots=True)
class TrialResult:
    """One completed evaluation: the series, the summary, the optional packet and the IC series."""

    program_canonical_hash: str
    region: str
    cache_key: str | None
    series: TrialSeries
    summary: SummaryMoments
    packet: ResultPacket | None
    ic: IcSeries
    day_records: tuple[DayRecord, ...]
    cost_multiplier: int

    def content_mapping(self) -> Mapping[str, object]:
        """The canonical content the result hash is taken over (no clock, no paths, no floats).

        The feature-cache key is **not** part of the hash: the fixture's determinism statement makes
        the pipeline "a pure function of (compiled program, frozen portfolio specification, the six
        input tables)" — the cache is an optimisation of the same computation, so a cached and an
        uncached run of the same inputs must hash identically. The key is still recorded on the
        result and in the registry receipt.
        """
        content: dict[str, object] = {
            "program_canonical_hash": self.program_canonical_hash,
            "region": self.region,
            "cost_multiplier": self.cost_multiplier,
            "days": list(self.series.days),
            "starting_equity": exact_text(
                self.series.starting_equity, max_fraction_chars=MAX_FRACTION_CHARS
            ),
            "net_returns": [
                exact_text(value, max_fraction_chars=MAX_FRACTION_CHARS)
                for value in self.series.net_returns
            ],
            "gross_returns": [
                exact_text(value, max_fraction_chars=MAX_FRACTION_CHARS)
                for value in self.series.gross_returns
            ],
            "no_cost_returns": [
                exact_text(value, max_fraction_chars=MAX_FRACTION_CHARS)
                for value in self.series.no_cost_returns
            ],
            "equity_path": [
                exact_text(value, max_fraction_chars=MAX_FRACTION_CHARS)
                for value in self.series.equity_path
            ],
            "no_cost_equity_path": [
                exact_text(value, max_fraction_chars=MAX_FRACTION_CHARS)
                for value in self.series.no_cost_equity_path
            ],
            "summary": {
                "days": self.summary.days,
                "cumulative_equity": exact_text(
                    self.summary.cumulative_equity, max_fraction_chars=MAX_FRACTION_CHARS
                ),
                "cumulative_return": exact_text(
                    self.summary.cumulative_return, max_fraction_chars=MAX_FRACTION_CHARS
                ),
                "daily_mean": exact_text(
                    self.summary.daily_mean, max_fraction_chars=MAX_FRACTION_CHARS
                ),
                "daily_sd": self.summary.daily_sd_decimal,
                "sharpe": self.summary.sharpe_decimal,
                "autocorrelation_lag1": self.summary.autocorrelation_lag1_decimal,
                "turnover_total": exact_text(
                    self.summary.turnover_total, max_fraction_chars=MAX_FRACTION_CHARS
                ),
                "costs_total": exact_text(
                    self.summary.costs_total, max_fraction_chars=MAX_FRACTION_CHARS
                ),
                "funding_total": exact_text(
                    self.summary.funding_total, max_fraction_chars=MAX_FRACTION_CHARS
                ),
                "max_identity_residual": exact_text(
                    self.summary.max_identity_residual, max_fraction_chars=MAX_FRACTION_CHARS
                ),
            },
            "days_detail": [day_record_text(record) for record in self.day_records],
            "ic": [
                {
                    "decision": observation.decision_iso,
                    "start": observation.label_start_instant,
                    "end": observation.label_end_instant,
                    "rho": (
                        None if observation.spearman_rho is None else str(observation.spearman_rho)
                    ),
                    "reason": observation.null_reason,
                }
                for observation in self.ic.observations
            ],
        }
        return content

    def packet_content_mapping(self) -> Mapping[str, object]:
        """The packet's own content (hashed separately: the packet is a view of the evaluation).

        Raises:
            EvaluationInputError: the packet was not materialized for this result.
        """
        if self.packet is None:
            raise EvaluationInputError(
                "this result carries the summary only; the full packet is materialized for "
                "screened and above (plan section 6 C3)"
            )
        packet: dict[str, object] = {
            "cumulative_equity": exact_text(
                self.packet.cumulative_equity, max_fraction_chars=MAX_FRACTION_CHARS
            ),
            "cumulative_return": exact_text(
                self.packet.cumulative_return, max_fraction_chars=MAX_FRACTION_CHARS
            ),
            "max_drawdown_depth": exact_text(
                self.packet.max_drawdown_depth, max_fraction_chars=MAX_FRACTION_CHARS
            ),
            "max_drawdown_duration_days": self.packet.max_drawdown_duration_days,
            "max_drawdown_duration_reason": self.packet.max_drawdown_duration_reason,
            "worst_day": [
                self.packet.worst_day[0],
                exact_text(self.packet.worst_day[1], max_fraction_chars=MAX_FRACTION_CHARS),
            ],
            "worst_week": [
                self.packet.worst_week[0],
                exact_text(self.packet.worst_week[1], max_fraction_chars=MAX_FRACTION_CHARS),
            ],
            "sharpe": self.packet.sharpe,
            "sharpe_uncertainty": self.packet.sharpe_uncertainty,
            "sharpe_uncertainty_reason": self.packet.sharpe_uncertainty_reason,
            "turnover_total": exact_text(
                self.packet.turnover_total, max_fraction_chars=MAX_FRACTION_CHARS
            ),
            "costs_total": exact_text(
                self.packet.costs_total, max_fraction_chars=MAX_FRACTION_CHARS
            ),
            "funding_total": exact_text(
                self.packet.funding_total, max_fraction_chars=MAX_FRACTION_CHARS
            ),
            "long_only_total": exact_text(
                self.packet.long_only_total, max_fraction_chars=MAX_FRACTION_CHARS
            ),
            "short_only_total": exact_text(
                self.packet.short_only_total, max_fraction_chars=MAX_FRACTION_CHARS
            ),
        }
        return packet

    def result_hash(self) -> str:
        """``sha256:<hex>`` of the canonical JSON of the evaluation's content."""
        canonical = canonical_json(dict(self.content_mapping()))
        return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()

    def packet_hash(self) -> str:
        """``sha256:<hex>`` of the packet's own content.

        Raises:
            EvaluationInputError: the packet was not materialized for this result.
        """
        canonical = canonical_json(dict(self.packet_content_mapping()))
        return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()

    def packet_required(self) -> bool:
        """Whether the full packet was materialized for this result."""
        return self.packet is not None


def store_series(
    store: ResultArrayStore,
    result: TrialResult,
    *,
    context: AccessContext,
    attempt_id: str,
    trial_id: str,
    campaign_id: str,
    calendar_version: str,
    code_commit: str,
) -> Mapping[str, ArrayPointer]:
    """Store the trial's daily series in C1's compressed store and return its pointers.

    Every summarised day is region-gated through ``seal.require_in_region(...,
    store=Store.REPORT_OUTPUTS)`` **before** anything is written (PD51; design section 5): a series
    whose days lie outside the context's declared region fails closed and leaves no array behind.

    The store writes zstd Parquet under its own root, computes the sha256 and the row count, and
    records both in the registry's ``result_array`` table. No delete or overwrite path exists.

    Raises:
        SealedAccessError: a summarised day is outside the context's declared region.
        sqlite3.IntegrityError: the pointer already exists (append-only; a correction is a new row).
        ValueError: the store refuses the array (a length mismatch or an empty series).
    """
    for day_iso in result.series.days:
        require_in_region(context, store=Store.REPORT_OUTPUTS, day_iso=day_iso)
    arrays = result.series.arrays()
    return record_result_array(
        store,
        attempt_id=attempt_id,
        trial_id=trial_id,
        campaign_id=campaign_id,
        dates=arrays["net_return"][0],
        gross_returns=tuple(arrays["gross_return"][1]),
        net_returns=tuple(arrays["net_return"][1]),
        calendar_version=calendar_version,
        code_commit=code_commit,
    )


def read_series(
    store: ResultArrayStore, pointer: ArrayPointer, *, code_commit: str
) -> tuple[tuple[str, str], ...]:
    """Read one stored series back, verifying its pointer first (a torn array raises)."""
    return store.read(pointer, code_commit=code_commit)
