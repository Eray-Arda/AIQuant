"""The session engine's data adapter: the evaluator panel, the tapes and the reference series.

Design: ``specs/paper_trading_design.md`` section 11. The engine in
:mod:`aiquant.phase1.paper_sessions` is pure over its :class:`SessionInputs`; this module builds
them from the read-only sources:

* the validation tape is the existing paper loader (``paper_tape.load_paper_tape``);
* the discovery tape is the same complete tape projected onto the frozen discovery region with the
  PD22 90-day warm-up (the loader's span is a parameter here; the validation loader's constants are
  left untouched so ``record|check`` stays byte-identical);
* the decision panel is the evaluator's own construction (D86's strict availability, PD19's
  completed prior funding day, PD2/PD23's derived returns), built from the tape's loaded rows;
* the candidate's reference series is the evaluator's **stored** ``result_array`` series (read-only,
  digest-verified, never written back into the registry integrity table); the baseline's is the
  frozen PB5 artefact.

No network, no key and no write outside the session directory. Every path is explicit.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from aiquant.crypto.baselines.panels import DailyBar
from aiquant.crypto.baselines_cli import load_real_inputs
from aiquant.crypto.spec import CryptoSpec, load_frozen_crypto_spec
from aiquant.phase1.paper_sessions import (
    ReferenceSeries,
    SessionError,
    SessionInputs,
    SessionRegion,
    SessionSource,
    SessionWindow,
    decision_days_from_tape,
    session_window,
)
from aiquant.phase1.paper_tape import (
    DEFAULT_COMPLETE_MANIFEST,
    DEFAULT_DATA_ROOT,
    DEFAULT_EXCHANGE_INFO,
    DEFAULT_FUNDING_MANIFEST,
    DEFAULT_MARK_MANIFEST,
    DEFAULT_MEMBERSHIP_LOG,
    DEFAULT_PB5_MANIFEST,
    DEFAULT_SPOT_EXCHANGE_INFO,
    DEFAULT_UNIVERSE_REPORT,
    PaperTape,
    PaperTapeError,
    PaperWindow,
    TapeIdentity,
    _build_ledger_terms,
    _filter_membership_log,
    _monthly_periods,
    _payload,
    _phase1_data_version,
    _terms_tiers_cited,
    _write_projected_manifest,
    cite_path,
    project_manifest_entries,
    sha256_file,
)
from aiquant.phase1.record import open_registry_read_only
from aiquant.search.dsl import Missing, MissingReason, Panel
from aiquant.search.dsl.library import Value, derive_returns
from aiquant.search.eval.features import PANEL_COLUMNS, PanelBuild
from aiquant.search.eval.world import MemberRow, decision_instant_text, render_instant_text
from aiquant.search.spec import SearchSpec, load_search_spec

__all__ = [
    "DISCOVERY_WARMUP_DAYS",
    "RETURN_FORMATION_DAYS",
    "SessionSources",
    "available_membership_rows",
    "build_session_inputs",
    "describe_tape",
    "frozen_reference",
    "identity_pins",
    "load_region_tape",
    "load_search_and_crypto",
    "panel_from_tape",
    "read_membership_rows",
    "registry_reference",
    "unavailable_reference",
]

#: PD22's ``min_observed_days``: the tape is loaded this many calendar days before the frozen region
#: start so the rule's own 90-day warm-up is available ([G p.21]'s legitimate warm-up).
DISCOVERY_WARMUP_DAYS: Final = 90
#: The two extra calendar days that form the first and last daily return of a 90-return window
#: (PD22 names 90 observed bars; a 90-return window needs the boundary bar on each side).
RETURN_FORMATION_DAYS: Final = 2


# ----------------------------------------------------------------------------------- membership
def read_membership_rows(
    log_path: Path, *, first_day: date, last_day: date
) -> tuple[MemberRow, ...]:
    """Read the PB2 membership log's own published fields for ``first_day..last_day``.

    The log is the eligibility authority; the fields are copied, never recomputed. A row without a
    rank or median is not ranked (the log's own "not computable" state), so it is not a
    ``MemberRow``; it is simply absent, and the panel's eligible column is false for it.
    """
    if not log_path.is_file():
        raise SessionError(f"the membership log is missing: {log_path}")
    out: list[MemberRow] = []
    with gzip.open(log_path, "rt", encoding="utf-8") as reader:
        for line in reader:
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, Mapping):
                continue
            raw_decision = row.get("decision_time_utc")
            if not isinstance(raw_decision, str):
                continue
            day = datetime.fromisoformat(raw_decision.replace("Z", "+00:00")).date()
            if not (first_day <= day <= last_day):
                continue
            if (
                row.get("lagged_rank") is None
                or row.get("lagged_median_daily_quote_volume") is None
            ):
                continue
            eligible = bool(row.get("eligible"))
            reasons = row.get("failing_reasons")
            exclusion = (
                ";".join(str(reason) for reason in reasons)
                if isinstance(reasons, (list, tuple))
                else ""
            )
            cutoff = row.get("supporting_information_cutoff")
            out.append(
                MemberRow(
                    universe_id=str(row.get("universe_id", "")),
                    decision_time_iso=render_instant_text(
                        datetime.fromisoformat(raw_decision.replace("Z", "+00:00")).astimezone(UTC)
                    ),
                    instrument_id=str(row.get("instrument_id")),
                    eligible=eligible,
                    lagged_rank=int(row["lagged_rank"]),
                    lagged_median_daily_quote_volume=Fraction(
                        str(row["lagged_median_daily_quote_volume"])
                    ),
                    exclusion_reasons=exclusion,
                    supporting_information_cutoff_iso=(
                        str(cutoff) if isinstance(cutoff, str) else ""
                    ),
                )
            )
    return tuple(out)


def available_membership_rows(
    tape: PaperTape, *, first_day: date, last_day: date, data_root: Path | None = None
) -> tuple[MemberRow, ...]:
    """The membership rows a ``PaperTape`` can serve: its identity's cited log, when reachable.

    The citation is repository-relative (``data/...``); the worktree may hold no ``data/`` while a
    linked worktree's data root does, so the explicit ``data_root`` is tried as well. An unreadable
    log is not a refusal here: the rows are informational for the panel build (the eligibility
    column comes from the tape), so absence leaves the mapping empty and the tape's own eligibility
    remains the authority.
    """
    citation = tape.identity.membership_log_path
    candidates = [Path(citation)]
    if not candidates[0].is_absolute():
        from aiquant.phase1.paper_tape import REPO

        candidates.append(REPO / citation)
        if data_root is not None and citation.startswith("data/"):
            candidates.append(Path(data_root) / citation[len("data/") :])
    for path in candidates:
        if path.is_file():
            return read_membership_rows(path, first_day=first_day, last_day=last_day)
    return ()


# ---------------------------------------------------------------------------------------- panel
def _bar_reason(bar: DailyBar) -> MissingReason:
    if bar.reason is None:
        return MissingReason.UNKNOWN
    try:
        return MissingReason(str(bar.reason))
    except ValueError:
        return MissingReason.UNKNOWN


def _newest_close_before(
    bars: Sequence[DailyBar], bar_days: Sequence[date], day: date
) -> tuple[Fraction, Fraction, date] | Missing:
    """The newest usable bar strictly before the day's 00:00 decision (D86), or its reason."""
    import bisect

    position = bisect.bisect_left(bar_days, day) - 1
    if position < 0:
        return Missing(MissingReason.PRE_LISTING)
    newest = bars[position]
    if not newest.usable:
        return Missing(_bar_reason(newest))
    return newest.close_usd, newest.quote_volume_usd, newest.day_utc


def _funding_cell(
    *,
    funding_total: Mapping[date, Fraction],
    bar_first: date | None,
    bar_last: date | None,
    funding_first: date | None,
    funding_last: date | None,
    prior_day: date,
) -> Fraction | Missing:
    """The completed prior day's exact settlement sum, or the world's own missing reason."""
    total = funding_total.get(prior_day)
    if total is not None:
        return total
    if bar_first is not None and bar_last is not None:
        if prior_day < bar_first:
            return Missing(MissingReason.PRE_LISTING)
        if prior_day > bar_last:
            return Missing(MissingReason.TERMINATED)
        return Missing(MissingReason.OUTAGE)
    if funding_first is None or funding_last is None or prior_day < funding_first:
        return Missing(MissingReason.PRE_LISTING)
    if prior_day > funding_last:
        return Missing(MissingReason.TERMINATED)
    return Missing(MissingReason.OUTAGE)


def panel_from_tape(
    tape: PaperTape,
    *,
    panel_days: Sequence[date] | None = None,
    membership_rows: Sequence[MemberRow] = (),
) -> PanelBuild:
    """Build the evaluator's decision panel from the tape's loaded rows.

    The rules are the frozen ones (``features.build_decision_panel``): one row per panel day, the
    close/volume of the newest bar strictly before the 00:00 decision (D86), the eligibility flag of
    the membership row keyed at the decision (PB2), the **completed prior day's** exact funding
    total (PD19), and ``ret_1d`` derived by the library's own ``derive_returns`` (PD2/PD23). A
    missing cell carries its [G p.7] reason, never a zero. The assets are the union of the tape's
    eligible ids (the PB2 ledger's ranked universe); a never-eligible ranked name cannot enter a
    cross-section, so its absence is the same fact as an excluded cell.
    """
    inputs = tape.inputs
    eligible_instruments = sorted(
        {instrument_id for ids in inputs.eligibility.values() for instrument_id in ids}
    )
    if not eligible_instruments:
        raise SessionError("the tape declares no eligible instrument")
    bars_by_asset = {
        asset: tuple(inputs.daily_bars.get(asset, ())) for asset in eligible_instruments
    }
    bar_days_by_asset = {
        asset: tuple(bar.day_utc for bar in bars) for asset, bars in bars_by_asset.items()
    }
    all_bar_days = [day for days in bar_days_by_asset.values() for day in days]
    if not all_bar_days:
        raise SessionError("the tape declares no daily bar for any eligible instrument")
    first_bar_day = min(all_bar_days)
    last_day = max(panel_days) if panel_days is not None else max(inputs.eligibility)
    days: list[date] = []
    cursor = first_bar_day
    while cursor <= last_day:
        days.append(cursor)
        cursor += timedelta(days=1)
    funding_by_asset = {
        asset: {row.calc_time_utc.date(): row.rate_decimal for row in inputs.funding.get(asset, ())}
        for asset in eligible_instruments
    }
    funding_totals: dict[str, dict[date, Fraction]] = {}
    for asset, rows in funding_by_asset.items():
        totals: dict[date, Fraction] = {}
        for day_key, rate in rows.items():
            totals[day_key] = totals.get(day_key, Fraction(0)) + rate
        funding_totals[asset] = totals
    member_index = {(row.instrument_id, row.decision_time_iso): row for row in membership_rows}
    close_rows: list[tuple[Value, ...]] = []
    eligible_rows: list[tuple[Value, ...]] = []
    volume_rows: list[tuple[Value, ...]] = []
    funding_rows: list[tuple[Value, ...]] = []
    membership: dict[tuple[str, str], MemberRow | None] = {}
    read_days: set[str] = set()
    for day in days:
        decision_iso = decision_instant_text(day.isoformat())
        eligible_ids = set(inputs.eligibility.get(day, ()))
        close_row: list[Value] = []
        eligible_row: list[Value] = []
        volume_row: list[Value] = []
        for asset in eligible_instruments:
            eligible_row.append(asset in eligible_ids)
            membership[(asset, decision_iso)] = member_index.get((asset, decision_iso))
            newest = _newest_close_before(bars_by_asset[asset], bar_days_by_asset[asset], day)
            if isinstance(newest, Missing):
                close_row.append(newest)
                volume_row.append(newest)
            else:
                close_row.append(newest[0])
                volume_row.append(newest[1])
                read_days.add(newest[2].isoformat())
        prior_day = day - timedelta(days=1)
        funding_row: list[Value] = []
        for asset in eligible_instruments:
            days_of_asset = bar_days_by_asset[asset]
            funding_days = tuple(sorted(funding_totals[asset]))
            funding_row.append(
                _funding_cell(
                    funding_total=funding_totals[asset],
                    bar_first=days_of_asset[0] if days_of_asset else None,
                    bar_last=days_of_asset[-1] if days_of_asset else None,
                    funding_first=funding_days[0] if funding_days else None,
                    funding_last=funding_days[-1] if funding_days else None,
                    prior_day=prior_day,
                )
            )
        read_days.add(prior_day.isoformat())
        close_rows.append(tuple(close_row))
        eligible_rows.append(tuple(eligible_row))
        volume_rows.append(tuple(volume_row))
        funding_rows.append(tuple(funding_row))
    panel = Panel(
        decisions=tuple(decision_instant_text(day.isoformat()) for day in days),
        assets=tuple(eligible_instruments),
        columns=(
            ("close", tuple(close_rows)),
            ("eligible", tuple(eligible_rows)),
            ("quote_volume", tuple(volume_rows)),
            ("funding_rate", tuple(funding_rows)),
            ("ret_1d", derive_returns(tuple(close_rows))),
        ),
    )
    if set(PANEL_COLUMNS) != {name for name, _rows in panel.columns}:
        raise SessionError("the panel is missing one of the evaluator's declared columns")
    return PanelBuild(
        panel=panel,
        days=tuple(day.isoformat() for day in days),
        assets=tuple(eligible_instruments),
        membership=membership,
        read_days=tuple(sorted(read_days)),
    )


# --------------------------------------------------------------------------------------- tapes
@dataclass(frozen=True)
class SessionSources:
    """The explicit read-only paths one session command may use."""

    data_root: Path = DEFAULT_DATA_ROOT
    complete_manifest: Path = DEFAULT_COMPLETE_MANIFEST
    pb5_manifest: Path = DEFAULT_PB5_MANIFEST
    funding_manifest: Path = DEFAULT_FUNDING_MANIFEST
    mark_manifest: Path = DEFAULT_MARK_MANIFEST
    membership_log: Path = DEFAULT_MEMBERSHIP_LOG
    exchange_info: Path = DEFAULT_EXCHANGE_INFO
    spot_exchange_info: Path = DEFAULT_SPOT_EXCHANGE_INFO
    universe_report: Path = DEFAULT_UNIVERSE_REPORT
    phase1_record: Path = DEFAULT_DATA_ROOT.parent / "reports/phase1/phase1_record.json"
    registry: Path = DEFAULT_DATA_ROOT / "registry.sqlite"
    frozen_baselines: Path = DEFAULT_DATA_ROOT.parent / "reports/pb5/baselines.json"
    crypto_spec: Path = DEFAULT_DATA_ROOT.parent / "specs/crypto_spec.yaml"
    search_spec: Path = DEFAULT_DATA_ROOT.parent / "specs/search_spec.yaml"


def _projection_windows(
    *, region: SessionRegion, window: SessionWindow
) -> tuple[date, str, str, str]:
    """The tape's load span: the region's first day minus the PD22 warm-up through its end."""
    first = window.start - timedelta(days=DISCOVERY_WARMUP_DAYS + RETURN_FORMATION_DAYS)
    return first, first.strftime("%Y-%m"), window.end.strftime("%Y-%m"), first.strftime("%Y-%m")


def load_region_tape(
    *,
    window: SessionWindow,
    sources: SessionSources,
) -> PaperTape:
    """Load a region's complete-tape span through the PB5 loader (read-only).

    The loader's own validation constants (``paper_tape.LEDGER_FIRST_MONTH``/``LEDGER_LAST_MONTH``)
    are untouched, so the static record's ``check`` keeps its byte identity. The span here is the
    session's own: ``max(region.start - 90 days, the first archived month)`` through the region's
    end, with the funding and mark tapes loaded over the same span (the candidate panel's trailing
    funding windows, up to the frozen DSL's declared window grid, must be available from the first
    decision). The projection, the entry-identity measurement and the per-row holdout proof are the
    same as the paper loader's.
    """
    if window.region not in (SessionRegion.VALIDATION, SessionRegion.DISCOVERY):
        raise SessionError("a region tape serves validation or discovery only")
    window.assert_inside()
    data = Path(sources.data_root)
    first_day, first_month, last_month, funding_first_month = _projection_windows(
        region=window.region, window=window
    )
    complete_path = Path(sources.complete_manifest)
    pb5_path = Path(sources.pb5_manifest)
    fund_path = Path(sources.funding_manifest)
    mark_path = Path(sources.mark_manifest)
    log_path = Path(sources.membership_log)
    exchange_path = Path(sources.exchange_info)
    spot_exchange_path = Path(sources.spot_exchange_info)
    universe_path = Path(sources.universe_report)
    expected_complete, expected_world = _phase1_data_version(Path(sources.phase1_record))
    complete_sha = sha256_file(complete_path)
    if complete_sha != expected_complete:
        raise PaperTapeError(
            f"{complete_path}: sha256 {complete_sha} is not the Phase-1 complete-tape pin "
            f"{expected_complete}"
        )
    pb5_sha = sha256_file(pb5_path)
    complete_payload = _payload(complete_path)
    pb5_payload = _payload(pb5_path)
    projected_klines = project_manifest_entries(
        complete_payload,
        feeds=("um_klines", "spot_klines"),
        first_month=first_month,
        last_month=last_month,
        include_daily=(),
    )
    projected_pb5 = project_manifest_entries(
        pb5_payload,
        feeds=("um_klines", "spot_klines"),
        first_month=first_month,
        last_month=last_month,
        include_daily=(),
    )
    complete_monthly = {
        (
            str(entry.get("symbol", "")),
            str(entry.get("period", "")),
            str(entry.get("snapshot_id", "")),
            str(entry.get("sha256", "")),
        )
        for entry in projected_klines
    }
    pb5_monthly = {
        (
            str(entry.get("symbol", "")),
            str(entry.get("period", "")),
            str(entry.get("snapshot_id", "")),
            str(entry.get("sha256", "")),
        )
        for entry in projected_pb5
    }
    differences = tuple(
        sorted(f"{key[0]} {key[1]} {key[2]}" for key in complete_monthly ^ pb5_monthly)
    )
    if differences:
        raise PaperTapeError(
            "the complete tape's projected monthly entries differ from the PB5 inputs manifest's: "
            + ", ".join(differences[:5])
        )
    daily_in_span = tuple(
        entry
        for entry in complete_payload.get("entries", [])
        if isinstance(entry, Mapping)
        and str(entry.get("feed", "")) in ("um_klines", "spot_klines")
        and str(entry.get("period_kind", "month")) == "day"
        and first_month <= str(entry.get("period", "")) <= last_month
    )
    if daily_in_span:
        # The complete tape's daily entries inside the span are excluded by the monthly
        # projection (the PB5 loader's contract); the count is measured and carried in the tape
        # identity. The equivalence that matters is the monthly entry set, checked above.
        pass
    spec: CryptoSpec = load_frozen_crypto_spec(Path(sources.crypto_spec))
    with tempfile.TemporaryDirectory(prefix="aiquant-paper-session-") as temporary:
        temp = Path(temporary)
        klines_projection = temp / "klines_manifest.json"
        _write_projected_manifest(complete_payload, projected_klines, klines_projection)
        funding_projected = project_manifest_entries(
            _payload(fund_path),
            feeds=("um_funding_rate",),
            first_month=funding_first_month,
            last_month=last_month,
            include_daily=(),
        )
        mark_projected = project_manifest_entries(
            _payload(mark_path),
            feeds=("um_mark_price_klines",),
            first_month=funding_first_month,
            last_month=last_month,
            include_daily=(),
        )
        funding_projection = temp / "funding_manifest.json"
        mark_projection = temp / "mark_manifest.json"
        _write_projected_manifest(_payload(fund_path), funding_projected, funding_projection)
        _write_projected_manifest(_payload(mark_path), mark_projected, mark_projection)
        membership_projection = temp / "membership.jsonl.gz"
        _filter_membership_log(
            log_path,
            first_day=window.start - timedelta(days=1),
            last_day=window.end,
            out_path=membership_projection,
        )
        real = load_real_inputs(
            spec=spec,
            spec_path=Path(sources.crypto_spec),
            membership_log=membership_projection,
            klines_manifest=klines_projection,
            funding_manifest=funding_projection,
            mark_manifest=mark_projection,
            exchange_info=exchange_path,
            raw_root=data / "raw",
            spot_exchange_info=spot_exchange_path,
            universe_report=universe_path,
            spot_klines_manifest=None,
        )
    inputs = real.inputs
    keep = (
        {instrument_id for ids in inputs.eligibility.values() for instrument_id in ids}
        | {"binance_usdm:BTCUSDT", "binance_usdm:ETHUSDT"}
        | {"binance_spot:BTCUSDT_SPOT", "binance_spot:ETHUSDT_SPOT"}
    )
    present = set(inputs.terms)
    keep &= present
    keep |= {
        instrument_id
        for instrument_id in present
        if instrument_id.endswith(":BTCUSDT_SPOT") or instrument_id.endswith(":ETHUSDT_SPOT")
    }
    trimmed = _trim_inputs_for(inputs, window, keep, first_day=first_day)
    ledger_terms = _build_ledger_terms(
        trimmed,
        exchange_info=exchange_path,
        spot_exchange_info=spot_exchange_path,
        universe_report=universe_path,
        keep=keep,
    )
    loaded_rows_at_or_after_holdout = (
        sum(
            1
            for bars in trimmed.daily_bars.values()
            for bar in bars
            if bar.day_utc >= window.holdout_start
        )
        + sum(
            1
            for bars in trimmed.hourly_bars.values()
            for bar in bars
            if bar.open_time_utc.date() >= window.holdout_start
        )
        + sum(
            1
            for bars in trimmed.mark_bars.values()
            for bar in bars
            if bar.open_time_utc.date() >= window.holdout_start
        )
        + sum(
            1
            for rows in trimmed.funding.values()
            for row in rows
            if row.calc_time_utc.date() >= window.holdout_start
        )
    )
    if loaded_rows_at_or_after_holdout:
        raise PaperTapeError(
            f"{loaded_rows_at_or_after_holdout} loaded rows are dated at or after the holdout "
            f"start {window.holdout_start}"
        )
    holdout_month = window.holdout_start.strftime("%Y-%m")
    entries_at_or_after_holdout_excluded = sum(
        1
        for entry in complete_payload.get("entries", [])
        if isinstance(entry, Mapping)
        and str(entry.get("feed", "")) in ("um_klines", "spot_klines")
        and str(entry.get("period", "")) >= holdout_month
    )
    daily_close = MappingProxyType(
        {
            instrument_id: MappingProxyType(
                {
                    bar.day_utc: bar.close_usd
                    for bar in bars
                    if bar.usable and bar.close_usd is not None
                }
            )
            for instrument_id, bars in trimmed.daily_bars.items()
        }
    )
    last_usable = MappingProxyType({name: max(series) for name, series in daily_close.items()})
    medians = MappingProxyType(
        {
            day: MappingProxyType(dict(values))
            for day, values in real.participation_medians.items()
            if window.start <= day <= window.end
        }
    )
    identity = TapeIdentity(
        complete_manifest_path=cite_path(complete_path, data_root=data),
        complete_manifest_sha256=complete_sha,
        pb5_manifest_path=cite_path(pb5_path, data_root=data),
        pb5_manifest_sha256=pb5_sha,
        world_hash=expected_world,
        world_hash_source=(
            "reports/phase1/phase1_record.json data_version.groups[1] (D160's complete tape)"
        ),
        membership_log_path=cite_path(log_path, data_root=data),
        membership_log_sha256=sha256_file(log_path),
        funding_manifest_path=cite_path(fund_path, data_root=data),
        funding_manifest_sha256=sha256_file(fund_path),
        mark_manifest_path=cite_path(mark_path, data_root=data),
        mark_manifest_sha256=sha256_file(mark_path),
        exchange_info_path=cite_path(exchange_path, data_root=data),
        exchange_info_sha256=sha256_file(exchange_path),
        spot_exchange_info_path=cite_path(spot_exchange_path, data_root=data),
        spot_exchange_info_sha256=sha256_file(spot_exchange_path),
        projected_entries_in_span=len(projected_klines),
        daily_entries_in_span=len(daily_in_span),
        monthly_entries_compared=len(complete_monthly),
        monthly_entry_differences=differences,
        entries_at_or_after_holdout_excluded=entries_at_or_after_holdout_excluded,
        loaded_rows_at_or_after_holdout=loaded_rows_at_or_after_holdout,
        loaded=MappingProxyType(
            {
                "daily_bars": int(real.daily_bars_loaded),
                "hourly_fill_bars": int(real.hourly_fill_bars_loaded),
                "mark_bars": int(real.mark_bars_loaded),
                "funding_rows": int(real.funding_rows_loaded),
            }
        ),
        terms_tiers=_terms_tiers_cited(real.terms_sources, data_root=data),
    )
    loader_window = PaperWindow(
        start=window.start,
        end=window.end,
        # ``PaperWindow``'s two region fields are its validation-era API. A session's declared
        # region is the session's own (validation or discovery), and the loader's guard proves the
        # properties that matter: the window lies inside its declared region and strictly before
        # the holdout, and every decision day is strictly before the holdout.
        validation_start=window.start,
        validation_end=window.end,
        holdout_start=window.holdout_start,
        decision_days=tuple(
            window.start + timedelta(days=offset)
            for offset in range((window.end - window.start).days + 1)
        ),
    )
    # paper_tape's own guard runs here too: the window is inside the declared region and strictly
    # before the holdout, and every decision day is strictly before the holdout (PD30/[G p.21]).
    loader_window.assert_inside()
    return PaperTape(
        window=loader_window,
        inputs=trimmed,
        medians=medians,
        ledger_terms=ledger_terms,
        last_usable_day=last_usable,
        archive_periods=_monthly_periods(complete_payload, present),
        identity=identity,
        daily_close=daily_close,
    )


def _trim_inputs_for(inputs: Any, window: SessionWindow, keep: set[str], *, first_day: date) -> Any:
    """The discovery analogue of ``paper_tape._trim_inputs`` (the span's first day is explicit)."""
    from dataclasses import replace

    first_hour = datetime.combine(window.start - timedelta(days=1), time(0, 0), tzinfo=UTC)
    last_hour = datetime.combine(window.end, time(23, 0), tzinfo=UTC)
    funding_first = datetime.combine(first_day, time(0, 0), tzinfo=UTC)
    daily = {
        instrument_id: tuple(bar for bar in bars if first_day <= bar.day_utc <= window.end)
        for instrument_id, bars in inputs.daily_bars.items()
        if instrument_id in keep
    }
    hourly = {
        instrument_id: tuple(bar for bar in bars if first_hour <= bar.open_time_utc <= last_hour)
        for instrument_id, bars in inputs.hourly_bars.items()
        if instrument_id in keep
    }
    marks = {
        instrument_id: tuple(bar for bar in bars if funding_first <= bar.open_time_utc <= last_hour)
        for instrument_id, bars in inputs.mark_bars.items()
        if instrument_id in keep
    }
    funding = {
        instrument_id: tuple(row for row in rows if funding_first <= row.calc_time_utc <= last_hour)
        for instrument_id, rows in inputs.funding.items()
        if instrument_id in keep
    }
    eligibility = {
        day: ids
        for day, ids in inputs.eligibility.items()
        if window.start - timedelta(days=1) <= day <= window.end
    }
    if not eligibility:
        raise PaperTapeError("the membership log carries no eligible day inside the window")
    terms = {
        instrument_id: row for instrument_id, row in inputs.terms.items() if instrument_id in keep
    }
    return replace(
        inputs,
        daily_bars=MappingProxyType(daily),
        hourly_bars=MappingProxyType(hourly),
        mark_bars=MappingProxyType(marks),
        funding=MappingProxyType(funding),
        eligibility=MappingProxyType(eligibility),
        terms=MappingProxyType(terms),
    )


# ------------------------------------------------------------------------------------- reference
def _decode_encoded(value: object) -> Fraction | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        value = value.get("decimal")
        if value is None:
            return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, str)):
        try:
            return Fraction(str(value))
        except (ValueError, ZeroDivisionError):
            return None
    return None


def _frozen_calendar(source: Mapping[str, Any], series_key: str) -> tuple[list[str], list[object]]:
    values = source.get(series_key)
    counts = source.get("eligible_count")
    if isinstance(values, list) and isinstance(counts, Mapping):
        keys = sorted(str(key) for key in counts)
        if len(keys) == len(values):
            return keys, values
    days = source.get("days")
    if isinstance(values, list) and isinstance(days, list):
        return [str(day) for day in days], values
    raise SessionError(
        "the frozen artefact's series carries no day calendar of the same length "
        f"(series key {series_key!r})"
    )


def frozen_reference(
    *, frozen_baselines: Path, baseline: str, window: SessionWindow
) -> ReferenceSeries:
    """The frozen PB5 artefact's daily series for a baseline session (read-only)."""
    if not frozen_baselines.is_file():
        raise SessionError(f"the frozen baselines artefact is missing: {frozen_baselines}")
    raw = frozen_baselines.read_bytes()
    payload = json.loads(raw)
    if not isinstance(payload, Mapping):
        raise SessionError(f"{frozen_baselines}: not a JSON object")
    sha = hashlib.sha256(raw).hexdigest()
    book = {
        "trend": "trend",
        "xsmom": "xsmom",
        "carry": "carry",
        "venue_benchmark": "venue_benchmark",
    }.get(baseline)
    source = {
        "path": "reports/pb5/baselines.json",
        "sha256": sha,
        "book": baseline,
    }
    definition = (
        "the frozen artefact's daily net account return on its own denominator "
        "(daily_net_account_returns)"
    )
    if book is not None:
        baselines = payload.get("baselines")
        block = baselines.get(book) if isinstance(baselines, Mapping) else None
        if not isinstance(block, Mapping):
            raise SessionError(f"{frozen_baselines}: no baselines.{book}")
        keys, values = _frozen_calendar(block, "daily_net_account_returns")
        rows: dict[date, Fraction] = {}
        for key, value in zip(keys, values, strict=True):
            decoded = _decode_encoded(value)
            if decoded is not None:
                rows[date.fromisoformat(key)] = decoded
        return ReferenceSeries(
            kind="frozen_pb5_baseline",
            definition=definition,
            comparable=True,
            rows=MappingProxyType(rows),
            reason=None,
            source=source,
        )
    if baseline == "cash":
        comparators = payload.get("comparators")
        block = comparators.get("cash") if isinstance(comparators, Mapping) else None
        if not isinstance(block, Mapping):
            raise SessionError(f"{frozen_baselines}: no comparators.cash")
        keys, values = _frozen_calendar(block, "daily_returns")
        rows = {}
        for key, value in zip(keys, values, strict=True):
            decoded = _decode_encoded(value)
            if decoded is not None:
                rows[date.fromisoformat(key)] = decoded
        return ReferenceSeries(
            kind="frozen_pb5_baseline",
            definition="the frozen zero-yield cash comparator's daily return",
            comparable=True,
            rows=MappingProxyType(rows),
            reason=None,
            source=source,
        )
    if baseline == "btc":
        return ReferenceSeries(
            kind="frozen_pb5_baseline",
            definition="not day-comparable (the frozen BTC comparator is a two-point return)",
            comparable=False,
            rows=MappingProxyType({}),
            reason=(
                "the frozen artefact publishes the BTC comparator as a full-sample two-point "
                "return, not a daily series; a day-by-day difference is not defined. The session's "
                "own window two-point return is reported as context, never compared as if equal."
            ),
            source=source,
        )
    raise SessionError(f"the baseline {baseline!r} has no frozen reference")


def registry_reference(
    *,
    registry_path: Path,
    attempt_id: str,
    window: SessionWindow,
    data_root: Path | None = None,
) -> ReferenceSeries:
    """The evaluator's stored net-return series for one attempt (read-only, digest-verified)."""
    if not registry_path.is_file():
        raise SessionError(f"the registry is missing: {registry_path}")
    connection: sqlite3.Connection = open_registry_read_only(registry_path)
    try:
        row = connection.execute(
            "SELECT array_id, path, sha256, byte_count, row_count, calendar_version "
            "FROM result_array WHERE attempt_id = ? AND column_name = 'net_return' "
            "ORDER BY array_id DESC LIMIT 1",
            (attempt_id,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        return unavailable_reference(
            reason=(
                "the registry stores no evaluator net_return array for this attempt: the "
                "evaluator's own result is absent, so the difference is not defined (missing is "
                "never zero)"
            ),
            source={"registry": "data/registry.sqlite", "attempt_id": attempt_id},
        )
    path = Path(str(row["path"]))
    if not path.is_file():
        return unavailable_reference(
            reason=(
                "the stored evaluator series is missing from the data root; the difference cannot "
                "be measured without inventing a reference"
            ),
            source={
                "path": _cite_data_path(path, data_root=data_root),
                "sha256": str(row["sha256"]),
                "reason": "file_absent",
            },
        )
    observed = sha256_file(path)
    if observed != str(row["sha256"]):
        return unavailable_reference(
            reason=(
                "the stored evaluator series does not match its pointer's sha256; the reference is "
                "torn and is never substituted"
            ),
            source={
                "path": _cite_data_path(path, data_root=data_root),
                "sha256": str(row["sha256"]),
            },
        )
    import polars as pl

    frame = pl.read_parquet(path)
    if frame.height != int(row["row_count"]):
        return unavailable_reference(
            reason=(
                "the stored evaluator series' row count disagrees with its pointer; the reference "
                "is torn and is never substituted"
            ),
            source={
                "path": _cite_data_path(path, data_root=data_root),
                "sha256": str(row["sha256"]),
            },
        )
    rows: dict[date, Fraction] = {}
    for day, value in zip(frame["date"].to_list(), frame["value"].to_list(), strict=True):
        rows[date.fromisoformat(str(day))] = Fraction(str(value))
    return ReferenceSeries(
        kind="evaluator_stored_series",
        definition=(
            "the evaluator's own daily net return (equity_d / equity_{d-1} - 1) as stored in the "
            "registry's result_array"
        ),
        comparable=True,
        rows=MappingProxyType(rows),
        reason=None,
        source={
            "path": _cite_data_path(path, data_root=data_root),
            "sha256": str(row["sha256"]),
            "row_count": int(row["row_count"]),
            "calendar_version": str(row["calendar_version"]),
            "attempt_id": attempt_id,
            "region": window.region.value,
        },
    )


def _cite_data_path(path: Path, *, data_root: Path | None = None) -> str:
    from aiquant.phase1.paper_tape import REPO

    roots: list[tuple[Path, str | None]] = []
    if data_root is not None:
        roots.append((Path(data_root).resolve(), "data"))
    roots.extend(((Path(DEFAULT_DATA_ROOT).resolve(), "data"), (REPO.resolve(), None)))
    resolved = path.resolve()
    for root, prefix in roots:
        if resolved == root or root in resolved.parents:
            relative = resolved.relative_to(root).as_posix()
            return f"{prefix}/{relative}" if prefix else relative
    return path.name


def unavailable_reference(*, reason: str, source: Mapping[str, object]) -> ReferenceSeries:
    """A declared unavailable reference (never a zero series)."""
    return ReferenceSeries(
        kind="unavailable",
        definition="not available",
        comparable=False,
        rows=MappingProxyType({}),
        reason=reason,
        source=source,
    )


# ------------------------------------------------------------------------------------ inputs
def identity_pins(
    *,
    tape: PaperTape,
    crypto_spec: CryptoSpec,
    search_spec: SearchSpec,
    projection_rule: str | None = None,
) -> Mapping[str, object]:
    """The spec/tape pins a step verifies before it advances (the static record's own identity).

    ``projection_rule`` restates the tape's projection for the session's own span: the frozen
    ``TapeIdentity.as_mapping`` hard-codes the paper record's validation span, which would be a
    false statement for a discovery session. The measured counts are the loader's own; only the
    rule sentence is replaced, and only when a caller names it.
    """
    tape_identity = dict(tape.identity.as_mapping())
    if projection_rule is not None:
        raw_projection = tape_identity.get("projection")
        projection = dict(raw_projection) if isinstance(raw_projection, Mapping) else {}
        projection["rule"] = projection_rule
        tape_identity["projection"] = projection
    return MappingProxyType(
        {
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
            "precision": tape.inputs.parameters_or_raise.precision.text,
            "tape": tape_identity,
        }
    )


def build_session_inputs(
    *,
    source: SessionSource,
    region: SessionRegion,
    sources: SessionSources,
    panel_required: bool,
    search_spec: SearchSpec,
    crypto_spec: CryptoSpec,
    tape: PaperTape,
) -> SessionInputs:
    """Build one command's inputs from the loaded tape (the session's own decision grid)."""
    days = decision_days_from_tape(
        tape, start=_region_start(region, search_spec), end=_region_end(region, search_spec)
    )
    window = session_window(search_spec, region=region, decision_days=days)
    panel: PanelBuild | None = None
    if panel_required:
        membership = available_membership_rows(
            tape,
            first_day=window.start - timedelta(days=1),
            last_day=window.end,
            data_root=Path(sources.data_root),
        )
        panel = panel_from_tape(tape, panel_days=window.decision_days, membership_rows=membership)
    if source.kind == "candidate":
        if region is SessionRegion.DISCOVERY:
            reference = registry_reference(
                registry_path=Path(sources.registry),
                attempt_id=str(source.attempt_id),
                window=window,
                data_root=Path(sources.data_root),
            )
        else:
            reference = unavailable_reference(
                reason=(
                    "no evaluator evaluation of the validation region exists: the stored "
                    "campaign series cover the discovery region only, and the evaluator's "
                    "region-gated world cannot read the validation region's discovery warm-up "
                    "without bypassing the per-row seal. The difference is therefore not defined "
                    "here; it is never written as a zero."
                ),
                source={
                    "region": region.value,
                    "reason": "no_evaluator_series_for_the_validation_region",
                },
            )
    else:
        reference = frozen_reference(
            frozen_baselines=Path(sources.frozen_baselines),
            baseline=str(source.baseline),
            window=window,
        )
    _, first_month, last_month, _ = _projection_windows(region=region, window=window)
    projection_rule = (
        f"um_klines and spot_klines monthly entries in {first_month}..{last_month} "
        "(monthly only; daily entries inside the span are excluded and counted)"
    )
    return SessionInputs(
        source=source,
        region=region,
        window=window,
        tape=tape,
        panel=panel,
        reference=reference,
        identity_pins=identity_pins(
            tape=tape,
            crypto_spec=crypto_spec,
            search_spec=search_spec,
            projection_rule=projection_rule,
        ),
    )


def _region_start(region: SessionRegion, spec: SearchSpec) -> date:
    if region is SessionRegion.VALIDATION:
        return date.fromisoformat(str(spec.value("partition.validation_start")))
    return date.fromisoformat(str(spec.value("partition.first_discovery_date")))


def _region_end(region: SessionRegion, spec: SearchSpec) -> date:
    if region is SessionRegion.VALIDATION:
        return date.fromisoformat(str(spec.value("partition.validation_end")))
    return date.fromisoformat(str(spec.value("partition.discovery_end")))


def load_search_and_crypto(
    *, search_spec_path: Path, crypto_spec_path: Path
) -> tuple[SearchSpec, CryptoSpec]:
    """Load the two frozen specs (read-only)."""
    return load_search_spec(search_spec_path), load_frozen_crypto_spec(crypto_spec_path)


def describe_tape(tape: PaperTape) -> Mapping[str, object]:
    """The tape identity as a plain mapping (for a CLI line)."""
    return MappingProxyType(dict(tape.identity.as_mapping()))
