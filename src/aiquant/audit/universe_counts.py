"""WP8 real-data run: month-end universe counts (counts only; no returns, no performance).

For every month-end decision session of the SimFin price window it publishes ([G p.9]: "Publish
both the eligible count and the fraction excluded each month"): the base universe ``U`` (type,
identifier and listing conditions, D54/D59), the base exclusions by code (published separately,
outside ``fraction_excluded``), the post-screen count ``N``, the per-reason PRIMARY breakdown (sums
to ``U - N``), the incidence counts, ``fraction_excluded`` as an exact fraction, and the bank and
insurer accounting flags (D59 U7). Nothing here reads a return or computes a performance number.

Inputs are the newest WP4 normalized releases (``simfin_company``, ``simfin_equity_bar``,
``simfin_identifier_map``, ``simfin_industry``, ``simfin_statement_version``; their release ids
and file digests are recorded), the SEC submissions snapshots of ``adapters.sec_submissions`` (the
index digest is recorded) and ``specs/calibration_spec.yaml`` (its canonical SHA-256 is recorded in
the report: "The spec hash is stored in every run").

Determinism: the report holds no wall-clock time, sorts every key and every list; two runs on the
same inputs give byte-identical files (the two SHA-256 are printed).

LIMITATIONS (also written into the report): SIC and state of incorporation are CURRENT SEC values;
the identifier map was built over the whole export; the industry label is current; the first
months have an incomplete 60-session window because the export starts on 2020-11-05 (left-censored,
reason ``unknown``/``before_export_start``, not a market fact); rebuilt raw closes carry the D41/D45
limits (fractional forward splits are not detected, reverse splits are unsupported).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

import polars as pl

from aiquant.adapters.sec_submissions import FetchIndex, load_profiles
from aiquant.calendar import nyse
from aiquant.equity.calibration import DEFAULT_SPEC_PATH, load_frozen_calibration_spec
from aiquant.equity.corporate_actions import detect_splits, reconstruct_raw_close
from aiquant.equity.liquidity import TRAILING_SESSIONS, trailing_median_dollar_volume
from aiquant.equity.security_types import SecProfile, classify_security_type
from aiquant.equity.universe import (
    MonthUniverse,
    PriceEvidence,
    SecurityMonthInput,
    SessionQuote,
    build_month,
    decision_window,
    exact_decimal_from_float,
    rebalance_preview,
)
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.snapshot import SnapshotStore, sha256_file

__all__ = [
    "BANK_INDUSTRY_IDS",
    "INSURER_INDUSTRY_IDS",
    "InvariantViolationError",
    "WorldInputs",
    "build_report",
    "compute_month",
    "cross_check_liquidity",
    "main",
    "render_markdown",
]

REPORT_SCHEMA: Final = "wp8_universe_counts_v1"
#: D59 U7: SimFin industries Banks (104002) and Insurance (104004, 104005, 104006, 104013).
BANK_INDUSTRY_IDS: Final = frozenset({104002})
INSURER_INDUSTRY_IDS: Final = frozenset({104004, 104005, 104006, 104013})
_FAMILY_BANK: Final = frozenset({"income-banks", "balance-banks"})
_FAMILY_INSURER: Final = frozenset({"income-insurance", "balance-insurance"})
_TABLES: Final = (
    "simfin_company",
    "simfin_equity_bar",
    "simfin_identifier_map",
    "simfin_industry",
    "simfin_statement_version",
)
_FLOAT_MEDIAN_RELATIVE_TOLERANCE: Final = 1e-9
LIMITATIONS: Final = (
    "SIC, state of incorporation and the business address are the CURRENT SEC values, not point in "
    "time (D57); the 10-K versus 20-F test uses the dated filing history, annual reports filed "
    "strictly before the decision session (D9). DC and the US territories (PR, GU, VI, AS, MP) "
    "count as US (D62).",
    "D62 fallback rule: where the SEC record has no state of incorporation, a 10-K-family filer "
    "(dated history before the decision session) is classified by its SEC business address (a US "
    "state, DC or a US territory: ordinary common; a foreign address: security_type_foreign; no "
    "address: security_type_unresolved); a 20-F/40-F filer is foreign first. The stored SEC "
    "snapshots are used, nothing is refetched. The basis of each decision is counted below.",
    "The identifier map (WP4) was built over the whole export (alias and overlap evidence use "
    "later dates); the month functions read no market data after the decision session.",
    "The bank/insurer flag uses the current SimFin industry label OR statement-family rows with a "
    "Publish Date before the decision session (D59 U7).",
    "The export starts on 2020-11-05: months whose 60-session window starts before it have an "
    "incomplete window for a data reason (left-censored: reason unknown, detail "
    "before_export_start), not a market reason; N is 0 there.",
    "Rebuilt raw closes (D41/D45): fractional forward splits are not detected and reverse splits "
    "are unsupported (excluded, D47); a decision session inside the date-uncertainty window of an "
    "accepted split is excluded price_split_date_uncertain (D65, U8: the applied factor is only an "
    "upper bound, so the raw close cannot be shown to be at least $5).",
    "A usable zero-volume session keeps a genuine 0 dollar volume in the median (D45, D64); a "
    "usable Close of 0.00 is a quote that fails the $5 screen (D65).",
    "preview_100_20_rule is the 100-names / 20-per-leg rule evaluated on the post-screen N for "
    "information only; D59 U10 applies it to the per-factor eligible count (WP9/WP10), which is "
    "not computed here.",
    "No return, signal or performance number is computed or published by this report.",
)


class InvariantViolationError(RuntimeError):
    """An internal cross-check failed (the run stops: nothing is smoothed over)."""


@dataclass(frozen=True)
class WorldInputs:
    """Typed inputs of the month computation (no I/O)."""

    bars: (
        pl.DataFrame
    )  # SimFinId, Date, Close, Volume, quote_status, missing_reason, missing_detail
    raw_close: pl.DataFrame  # output of reconstruct_raw_close
    companies: pl.DataFrame  # SimFinId, CIK, IndustryId
    identifier_exclusion: Mapping[int, str | None]
    profiles: Mapping[int, SecProfile | None]
    bank_first_publish: Mapping[int, date]
    insurer_first_publish: Mapping[int, date]
    export_first_date: date


# --------------------------------------------------------------------------------------------
def _financial_class(
    simfin_id: int, industry_id: int | None, world: WorldInputs, decision_date: date
) -> str | None:
    if industry_id in BANK_INDUSTRY_IDS:
        return "bank"
    if industry_id in INSURER_INDUSTRY_IDS:
        return "insurer"
    bank = world.bank_first_publish.get(simfin_id)
    if bank is not None and bank < decision_date:
        return "bank"
    insurer = world.insurer_first_publish.get(simfin_id)
    if insurer is not None and insurer < decision_date:
        return "insurer"
    return None


def compute_month(
    world: WorldInputs, decision_date: date, first_rows: Mapping[int, date]
) -> tuple[MonthUniverse, dict[str, Any]]:
    """The universe of one decision session, plus counts that are not part of ``MonthUniverse``.

    ``first_rows`` maps SimFinId to the date of its first row of any kind.
    """
    sessions = decision_window(decision_date)
    position = {s: i for i, s in enumerate(sessions)}
    windows: dict[int, list[SessionQuote | None]] = {}
    in_window = world.bars.filter(
        (pl.col("Date") >= sessions[0]) & (pl.col("Date") <= decision_date)
    ).select(
        "SimFinId", "Date", "Close", "Volume", "quote_status", "missing_reason", "missing_detail"
    )
    for sid, day, close, volume, status, reason, detail in in_window.iter_rows():
        index = position.get(day)
        if index is None:
            continue  # a vendor row on a day that is not an NYSE session is outside the window
        row = windows.setdefault(int(sid), [None] * TRAILING_SESSIONS)
        if status == "ok" and close is not None:
            row[index] = SessionQuote(
                exact_decimal_from_float(float(close)),
                None if volume is None else int(volume),
            )
        else:
            row[index] = SessionQuote(None, None if volume is None else int(volume), reason, detail)
    at_d = {
        int(r["simfin_id"]): r
        for r in world.raw_close.filter(pl.col("Date") == decision_date).iter_rows(named=True)
    }
    empty: tuple[SessionQuote | None, ...] = (None,) * TRAILING_SESSIONS
    inputs: list[SecurityMonthInput] = []
    uncertain_ids: set[str] = set()
    basis_outcomes: dict[str, dict[str, int]] = {}
    for rec in world.companies.iter_rows(named=True):
        sid = int(rec["SimFinId"])
        key = f"simfin:{sid}"
        cik = rec["CIK"]
        decision = classify_security_type(
            int(cik) if cik is not None else None,
            world.profiles.get(int(cik)) if cik else None,
            decision_date,
        )
        if decision.basis is not None:
            outcomes = basis_outcomes.setdefault(decision.basis, {})
            outcome = decision.code or "ordinary_common"
            outcomes[outcome] = outcomes.get(outcome, 0) + 1
        window = tuple(windows[sid]) if sid in windows else empty
        last = window[-1]
        price: PriceEvidence | None = None
        if last is not None and last.close_usd is not None:
            raw = at_d.get(sid)
            if raw is None:
                raise InvariantViolationError(f"no raw-close row for {key} on {decision_date}")
            status = str(raw["raw_close_status"])
            factor = raw["cumulative_split_factor"]
            price = PriceEvidence(
                close_usd=last.close_usd,
                cumulative_factor=int(factor) if status == "ok" and factor is not None else None,
                raw_close_status=status,
                missing_reason=raw["raw_close_missing_reason"],
                missing_detail=raw["raw_close_missing_detail"],
                split_date_uncertain=bool(raw["split_date_uncertain"]),
            )
            if raw["split_date_uncertain"]:
                uncertain_ids.add(key)
        inputs.append(
            SecurityMonthInput(
                security_id=key,
                type_exclusion=decision.code,
                identifier_exclusion=world.identifier_exclusion.get(sid),
                financial_class=_financial_class(sid, rec["IndustryId"], world, decision_date),
                window=window,
                first_row_session=first_rows.get(sid),
                price=price,
                type_basis=decision.basis,
            )
        )
    month = build_month(
        decision_date,
        sessions,
        inputs,
        history_start_session=world.export_first_date,
        keep_series=False,
    )
    members = {r.security_id for r in month.records if r.in_universe}
    eligible = set(month.eligible_ids)
    extra = {
        "split_date_uncertain_in_U": len(uncertain_ids & members),
        "split_date_uncertain_in_N": len(uncertain_ids & eligible),
        "window_starts_before_export": sessions[0] < world.export_first_date,
        "type_basis_outcomes": {
            basis: dict(sorted(counts.items())) for basis, counts in sorted(basis_outcomes.items())
        },
    }
    return month, extra


def cross_check_liquidity(
    bars: pl.DataFrame, months: Sequence[MonthUniverse], decision_dates: Sequence[date]
) -> int:
    """Compare the exact screens with the WP4 ``liquidity`` helper (float) for every member.

    ``n_usable`` / ``n_missing`` must be equal; when all 60 sessions are usable the float median
    must equal the exact one within a relative 1e-9 (float rounding of the products only).
    Returns the number of (security, month) pairs compared.

    Raises:
        InvariantViolationError: any disagreement.
    """
    sessions = nyse.sessions(date(2020, 1, 1), max(decision_dates))
    liq = trailing_median_dollar_volume(
        bars.select("SimFinId", "Date", "Close", "Volume", "quote_status"),
        sessions,
        list(decision_dates),
    )
    reference: dict[tuple[date, int], tuple[int, int, float | None]] = {
        (r["decision_date"], int(r["simfin_id"])): (
            int(r["n_usable"]),
            int(r["n_missing"]),
            r["median_dollar_volume"],
        )
        for r in liq.iter_rows(named=True)
    }
    compared = 0
    for month in months:
        for rec in month.records:
            if not rec.in_universe or rec.dollar_volume is None:
                continue
            sid = int(rec.security_id.split(":")[1])
            ref = reference.get((month.decision_date, sid))
            if ref is None:
                raise InvariantViolationError(
                    f"{rec.security_id} {month.decision_date}: no liquidity row"
                )
            screen = rec.dollar_volume
            if (screen.n_usable, screen.n_missing) != (ref[0], ref[1]):
                raise InvariantViolationError(
                    f"{rec.security_id} {month.decision_date}: usable {screen.n_usable} vs {ref[0]}"
                )
            if screen.median is not None and ref[2] is not None:
                exact = float(screen.median)
                if abs(exact - ref[2]) > _FLOAT_MEDIAN_RELATIVE_TOLERANCE * max(1.0, abs(exact)):
                    raise InvariantViolationError(
                        f"{rec.security_id} {month.decision_date}: median {exact} vs float {ref[2]}"
                    )
            compared += 1
    return compared


# --------------------------------------------------------------------------------------------
def _fraction_json(value: Fraction | None) -> dict[str, Any] | None:
    if value is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 15
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
    return {
        "fraction": f"{value.numerator}/{value.denominator}"
        if value.denominator != 1
        else str(value.numerator),
        "decimal": format(decimal, "f") if decimal == decimal.to_integral() else str(decimal),
    }


def month_json(month: MonthUniverse, extra: Mapping[str, Any]) -> dict[str, Any]:
    """Aggregates of one month (counts only; no security-level SEC text)."""
    outside: dict[str, int] = {}
    for _id, reason in month.outside_universe:
        outside[reason.reason_code] = outside.get(reason.reason_code, 0) + 1
    preview = rebalance_preview(month.eligible_count)
    return {
        "decision_date": month.decision_date.isoformat(),
        "window_first_session": month.window_first_session.isoformat(),
        "window_starts_before_export": extra["window_starts_before_export"],
        "U_base_universe_count": month.universe_count,
        "N_post_screen_count": month.eligible_count,
        "excluded_count": month.excluded_count,
        "fraction_excluded": _fraction_json(month.fraction_excluded),
        "primary_reason_breakdown": dict(sorted(month.primary_reason_breakdown.items())),
        "incidence_by_reason": dict(sorted(month.incidence_by_reason.items())),
        "base_exclusions_by_reason": dict(sorted(month.base_exclusions_by_reason.items())),
        "base_exclusions_total": sum(month.base_exclusions_by_reason.values()),
        "no_quote_data_reasons": dict(sorted(outside.items())),
        "financial_flags_in_U": {
            k: len(v) for k, v in sorted(month.financial_flags_in_universe.items())
        },
        "financial_flags_in_N": {
            k: len(v) for k, v in sorted(month.financial_flags_in_eligible.items())
        },
        "split_date_uncertain_in_U": extra["split_date_uncertain_in_U"],
        "split_date_uncertain_in_N": extra["split_date_uncertain_in_N"],
        "security_type_basis_in_U": dict(sorted(month.type_basis_in_universe.items())),
        "security_type_basis_outcomes_all_ids": extra["type_basis_outcomes"],
        "preview_100_20_rule": {
            "status": preview.status,
            "details": list(preview.details),
            "leg_size_floor_0_2_N": preview.leg_size_floor_0_2_n,
            "note": "information only; D59 U10 applies the rule to the per-factor eligible count",
        },
    }


def _sum_dicts(items: Sequence[Mapping[str, int]]) -> dict[str, int]:
    total: dict[str, int] = {}
    for item in items:
        for key, value in item.items():
            total[key] = total.get(key, 0) + value
    return dict(sorted(total.items()))


def build_report(
    months: Sequence[dict[str, Any]], inputs: Mapping[str, Any], parameters: Mapping[str, Any]
) -> dict[str, Any]:
    """The full report document (deterministic: no clock, sorted keys at dump time)."""
    first, last = months[0], months[-1]
    return {
        "schema": REPORT_SCHEMA,
        "scope": "counts only: no returns, no signals, no performance",
        "inputs": dict(inputs),
        "parameters": dict(parameters),
        "limitations": list(LIMITATIONS),
        "months": list(months),
        "summary": {
            "n_months": len(months),
            "first_month": {
                k: first[k]
                for k in ("decision_date", "U_base_universe_count", "N_post_screen_count")
            },
            "last_month": {
                k: last[k]
                for k in ("decision_date", "U_base_universe_count", "N_post_screen_count")
            },
            "totals_primary_reason_breakdown": _sum_dicts(
                [m["primary_reason_breakdown"] for m in months]
            ),
            "totals_incidence_by_reason": _sum_dicts([m["incidence_by_reason"] for m in months]),
            "totals_base_exclusions_by_reason": _sum_dicts(
                [m["base_exclusions_by_reason"] for m in months]
            ),
            "totals_security_type_basis_in_U": _sum_dicts(
                [m["security_type_basis_in_U"] for m in months]
            ),
            "last_month_security_type_basis_in_U": last["security_type_basis_in_U"],
            "last_month_security_type_basis_outcomes_all_ids": last[
                "security_type_basis_outcomes_all_ids"
            ],
            "months_with_window_starting_before_export": sum(
                1 for m in months if m["window_starts_before_export"]
            ),
            "months_with_N_below_100": sum(1 for m in months if m["N_post_screen_count"] < 100),
        },
    }


def render_markdown(report: Mapping[str, Any]) -> str:
    """Human-readable form of the report (same content, no extra numbers)."""
    lines = [
        "# WP8 universe counts (counts only)",
        "",
        "No return, signal or performance number appears in this report.",
        "",
        "## Inputs",
        "",
    ]
    for key, value in sorted(report["inputs"].items()):
        lines.append(f"- {key}: `{value}`")
    lines += ["", "## Parameters", ""]
    for key, value in sorted(report["parameters"].items()):
        lines.append(f"- {key}: `{value}`")
    lines += ["", "## Limitations", ""]
    lines += [f"- {text}" for text in report["limitations"]]
    reasons = [
        "price_below_min",
        "price_unsupported_raw_close",
        "price_band_straddles_5usd",
        "price_split_date_uncertain",
        "dollar_volume_window_incomplete",
        "dollar_volume_below_min",
    ]
    lines += [
        "",
        "## Months",
        "",
        "`U` base universe, `N` post-screen count, primary reasons sum to `U - N`; `base_excl` is "
        "the number of securities outside `U` (published separately).",
        "",
        "| decision date | U | N | fraction excluded | "
        + " | ".join(reasons)
        + " | base_excl | U via address fallback (D62) | banks in U | insurers in U"
        " | window before export |",
        "|---|---|---|---|" + "---|" * (len(reasons) + 5),
    ]
    for m in report["months"]:
        frac = m["fraction_excluded"]["fraction"] if m["fraction_excluded"] else "n/a"
        row = [
            m["decision_date"],
            str(m["U_base_universe_count"]),
            str(m["N_post_screen_count"]),
            frac,
            *(str(m["primary_reason_breakdown"].get(r, 0)) for r in reasons),
            str(m["base_exclusions_total"]),
            str(m["security_type_basis_in_U"].get("business_address_fallback", 0)),
            str(m["financial_flags_in_U"].get("bank", 0)),
            str(m["financial_flags_in_U"].get("insurer", 0)),
            "yes" if m["window_starts_before_export"] else "no",
        ]
        lines.append("| " + " | ".join(row) + " |")
    summary = report["summary"]
    lines += ["", "## Totals over all months (security-months)", ""]
    for key in (
        "totals_primary_reason_breakdown",
        "totals_incidence_by_reason",
        "totals_base_exclusions_by_reason",
        "totals_security_type_basis_in_U",
    ):
        lines.append(f"- {key}: `{json.dumps(summary[key], sort_keys=True)}`")
    lines += ["", "## Security-type classification basis in the last month (D62)", ""]
    for key in (
        "last_month_security_type_basis_in_U",
        "last_month_security_type_basis_outcomes_all_ids",
    ):
        lines.append(f"- {key}: `{json.dumps(summary[key], sort_keys=True)}`")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------
def _latest_common_version(root: Path) -> str:
    """The newest version present for every table (by ``published_at_utc`` of the manifest)."""
    candidates: dict[str, str] | None = None
    for table in _TABLES:
        versions: dict[str, str] = {}
        for manifest in sorted((root / table).glob("*/release.json")):
            versions[manifest.parent.name] = json.loads(manifest.read_text("utf-8"))[
                "published_at_utc"
            ]
        candidates = (
            versions
            if candidates is None
            else {k: v for k, v in candidates.items() if k in versions}
        )
    if not candidates:
        raise FileNotFoundError("no release version exists for every WP4 table")
    return max(candidates, key=lambda k: (candidates[k], k))


def _release_digest(root: Path, table: str, version: str) -> tuple[Path, str]:
    folder = root / table / version
    manifest = json.loads((folder / "release.json").read_text("utf-8"))
    (entry,) = manifest["files"]
    path = folder / entry["path"]
    digest, _size = sha256_file(path)
    if digest != entry["sha256"]:
        raise InvariantViolationError(f"{path}: digest differs from the release manifest")
    return path, digest


def _write(path: Path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the WP8 month-end universe counts. Exit status 0 on success."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--normalized-root", type=Path, default=Path("data/normalized"))
    parser.add_argument("--version", default=None, help="release version (default: newest common)")
    parser.add_argument(
        "--sec-index", type=Path, default=Path("data/work/wp8/sec_submissions_index.json")
    )
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH)
    parser.add_argument("--out-dir", type=Path, default=Path("reports/wp8"))
    parser.add_argument("--detail-dir", type=Path, default=Path("data/reports/wp8"))
    args = parser.parse_args(argv)

    # D66, D79/D81: a real-data run is refused before any data is touched unless the spec is
    # FROZEN_v2
    spec = load_frozen_calibration_spec(args.spec)
    version = args.version or _latest_common_version(args.normalized_root)
    paths: dict[str, Path] = {}
    digests: dict[str, str] = {}
    for table in _TABLES:
        paths[table], digests[table] = _release_digest(args.normalized_root, table, version)

    bars_full = pl.read_parquet(paths["simfin_equity_bar"])
    if bars_full.select(pl.struct("SimFinId", "Date").is_duplicated().any()).item():
        raise InvariantViolationError("duplicate (SimFinId, Date) keys in the price table")
    companies = (
        pl.read_parquet(paths["simfin_company"])
        .select("SimFinId", "CIK", "IndustryId")
        .sort("SimFinId")
    )
    id_map = pl.read_parquet(paths["simfin_identifier_map"])
    identifier_exclusion = {
        int(r["simfin_id"]): r["exclusion_reason"] for r in id_map.iter_rows(named=True)
    }
    statements = (
        pl.read_parquet(
            paths["simfin_statement_version"],
            columns=["simfin_id", "source_family", "publish_date"],
        )
        .filter(pl.col("publish_date").is_not_null())
        .group_by("simfin_id", "source_family")
        .agg(first=pl.col("publish_date").min())
    )
    bank_first: dict[int, date] = {}
    insurer_first: dict[int, date] = {}
    for sid, family, first in statements.iter_rows():
        target = (
            bank_first
            if family in _FAMILY_BANK
            else insurer_first
            if family in _FAMILY_INSURER
            else None
        )
        if target is not None and (int(sid) not in target or first < target[int(sid)]):
            target[int(sid)] = first

    index = FetchIndex.load(args.sec_index)
    with Registry(args.registry) as registry:
        profiles = load_profiles(index, SnapshotStore(registry, args.raw_root))
    index_digest = hashlib.sha256(args.sec_index.read_bytes()).hexdigest()
    ciks = sorted({int(c) for c in companies["CIK"].drop_nulls().to_list() if int(c) >= 1})
    status_counts: dict[str, int] = {}
    for cik in ciks:
        entry = index.entries.get(f"{cik:010d}")
        key = "not_fetched" if entry is None else entry.status
        status_counts[key] = status_counts.get(key, 0) + 1

    detection = detect_splits(bars_full)
    raw_close = reconstruct_raw_close(bars_full, detection)
    export_first = bars_full["Date"].min()
    export_last = bars_full["Date"].max()
    if not isinstance(export_first, date) or not isinstance(export_last, date):
        raise InvariantViolationError("the price table has no dates")
    first_rows = {
        int(r[0]): r[1]
        for r in bars_full.group_by("SimFinId")
        .agg(pl.col("Date").min())
        .sort("SimFinId")
        .iter_rows()
    }
    world = WorldInputs(
        bars=bars_full,
        raw_close=raw_close,
        companies=companies,
        identifier_exclusion=identifier_exclusion,
        profiles=profiles,
        bank_first_publish=bank_first,
        insurer_first_publish=insurer_first,
        export_first_date=export_first,
    )
    decision_dates = nyse.month_end_sessions(export_first, export_last)
    results = [compute_month(world, d, first_rows) for d in decision_dates]
    months_universe = [m for m, _ in results]
    compared = cross_check_liquidity(bars_full, months_universe, decision_dates)

    month_docs = [month_json(m, e) for m, e in results]
    inputs = {
        "calibration_spec_status": spec.value("metadata.status"),
        **{f"release_{t}": f"{t}@{version}" for t in _TABLES},
        **{f"sha256_{t}": digests[t] for t in _TABLES},
        "calibration_spec_sha256": spec.sha256,
        "sec_submissions_index_sha256": index_digest,
        "sec_submissions_ciks": len(ciks),
        "sec_submissions_status_counts": dict(sorted(status_counts.items())),
        "sec_submissions_logical_requests": index.logical_requests,
        "sec_submissions_guidance_requests": 1,
        "sec_submissions_complete": status_counts.get("not_fetched", 0) == 0,
        "export_first_date": export_first.isoformat(),
        "export_last_date": export_last.isoformat(),
        "liquidity_cross_check_pairs": compared,
    }
    parameters = {
        "price_minimum_usd": spec.value("screen.price_minimum_usd"),
        "band_half_width_usd_per_unit_factor": spec.value(
            "screen.band_half_width_usd_per_unit_factor"
        ),
        "dollar_volume_minimum_usd": spec.value("screen.dollar_volume_minimum_usd"),
        "dollar_volume_window_sessions": spec.value("screen.dollar_volume_window_sessions"),
        "required_usable_sessions": spec.value("screen.dollar_volume_required_usable_sessions"),
        "straddling_band_is_excluded": spec.value("screen.straddling_band_is_excluded"),
        "decision_dates": "last NYSE session of each calendar month in the price window",
    }
    report = build_report(month_docs, inputs, parameters)
    json_text = json.dumps(report, sort_keys=True, indent=1) + "\n"
    md_text = render_markdown(report)
    json_hash = _write(args.out_dir / "universe_counts.json", json_text)
    md_hash = _write(args.out_dir / "universe_counts.md", md_text)

    rows = [
        {
            "decision_date": month.decision_date,
            "simfin_id": int(rec.security_id.split(":")[1]),
            "in_universe": rec.in_universe,
            "base_exclusion_reason": rec.base_exclusion_reason,
            "all_failing_base_conditions": ",".join(rec.all_failing_base_conditions),
            "primary_reason": rec.primary_reason,
            "failing_reasons": ",".join(rec.failing_reasons),
            "eligible": rec.eligible,
            "financial_class": rec.financial_class,
            "type_basis": rec.type_basis,
        }
        for month in months_universe
        for rec in month.records
    ]
    args.detail_dir.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(rows).write_parquet(args.detail_dir / "universe_security_months.parquet")
    sys.stdout.write(
        f"months={len(month_docs)} cross_check_pairs={compared}\n"
        f"universe_counts.json sha256={json_hash}\nuniverse_counts.md sha256={md_hash}\n"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
