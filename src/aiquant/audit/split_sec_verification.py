"""SEC verification of the split factors detected from the SimFin export (WP4, D41).

D41: factors detected by adjusted-volume divisibility (``equity.corporate_actions``) are checked
against SEC XBRL company facts, read through the existing SEC adapter (snapshots, fair-access
rate limit, identifying User-Agent from the environment). For one detected event of factor N:

* evidence A, REPORTED RATIO: facts ``us-gaap:StockholdersEquityNoteStockSplitConversionRatio1``
  (unit ``pure``) in the export window, attributed to the nearest detected event of the security.
  A fact matches if its value is N, or its reciprocal rounds to N (some filers report 0.25 for a
  4-for-1); another positive value disagrees;
* evidence B, SHARE COUNT ACROSS THE SPLIT: ratios of cover-page counts
  ``dei:EntityCommonStockSharesOutstanding`` (summed over the classes of one filing) of 10-K and
  10-Q filings only (a 20-F count is of ordinary shares, not of the traded ADS). A dated event
  uses the latest count dated before its uncertainty window and the earliest dated at or after the
  detected date; an undated (post-export) event uses consecutive counts after the file end. The
  ratio "agrees" if it rounds to N, "differs" if it rounds to an integer of at least 2 that is two
  or more units from N, and is otherwise inconclusive (flat, or adjacent to N: organic share-count
  drift between two filings is of that size, so adjacent integers cannot be told apart).

Verdicts: ``verified`` (a match and no conflicting count; or B agrees and A has no fact),
``contradicted`` (A facts disagree, or the counts differ, with no match and no agreeing count),
``not_verifiable`` (no usable evidence; counts flat or adjacent to N;
SEC evidence inconsistent among itself; an undated event with no jump visible through the latest
filed cover, which cannot exclude a split after it). Every verdict lists the accessions it rests
on. Nothing here changes a detection; a ``contradicted`` audit split name means D41 falls back
to D40.

``python -m aiquant.audit.split_sec_verification`` runs the live check (needs ``SEC_USER_AGENT``
in the environment; the value is never printed). Design: ``specs/wp4_design.md`` 4.8.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from typing import Final

import polars as pl

from aiquant.adapters.errors import AdapterError, ParseError
from aiquant.adapters.provenance import adapter_commit
from aiquant.adapters.sec_edgar import (
    acquire_filing_context,
    open_sec_session,
    require_identifying_user_agent,
)
from aiquant.adapters.sec_parse import CompanyFactsDocument, ConceptNotFoundError, ReportedFact
from aiquant.adapters.simfin import write_canonical_json
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.snapshot import SnapshotStore

__all__ = [
    "CONTRADICTED",
    "DEFAULT_TICKERS",
    "NOT_VERIFIABLE",
    "VERIFIED",
    "EventTarget",
    "SplitVerification",
    "main",
    "verify_split_event",
]

VERIFIED: Final = "verified"
NOT_VERIFIABLE: Final = "not_verifiable"
CONTRADICTED: Final = "contradicted"
VERIFICATION_SCHEMA: Final = "split_sec_verification_v1"
#: The split audit names of the task (known splits, used only to choose WHICH detected events are
#: checked; the checked factor is always the DETECTED one).
DEFAULT_TICKERS: Final = ("NVDA", "AMZN", "GOOG", "AVGO", "CMG", "WMT")
_RATIO_TAG: Final = ("us-gaap", "StockholdersEquityNoteStockSplitConversionRatio1", "pure")
_COVER_TAG: Final = ("dei", "EntityCommonStockSharesOutstanding", "shares")
_COVER_FORM_PREFIX: Final = "10-"


@dataclass(frozen=True)
class EventTarget:
    """One detected event to verify (identifiers and detected values only)."""

    simfin_id: int
    ticker: str | None
    cik: int
    event_kind: str
    factor: int
    effective_date: date | None
    uncertain_from_date: date | None


@dataclass(frozen=True)
class SplitVerification:
    """Verdict for one event with the evidence it rests on."""

    target: EventTarget
    status: str
    method: str
    detail: str
    evidence: dict[str, object]

    def to_dict(self) -> dict[str, object]:
        """JSON-compatible form."""
        t = self.target
        return {
            "simfin_id": t.simfin_id,
            "ticker": t.ticker,
            "cik": t.cik,
            "event_kind": t.event_kind,
            "detected_factor": t.factor,
            "detected_effective_date": t.effective_date,
            "status": self.status,
            "method": self.method,
            "detail": self.detail,
            "evidence": self.evidence,
        }


def _safe_facts(doc: CompanyFactsDocument, tag: tuple[str, str, str]) -> tuple[ReportedFact, ...]:
    try:
        return doc.facts(*tag)
    except ConceptNotFoundError:
        return ()


def _cover_counts(doc: CompanyFactsDocument) -> list[tuple[date, str, str, Decimal]]:
    """One ``(end, accession, form, total)`` per cover date of the 10-K/10-Q filings: classes of
    one filing are summed, and where several filings report the same date the earliest filed
    (then lowest accession) is used."""
    grouped: dict[tuple[date, str], list[ReportedFact]] = defaultdict(list)
    for fact in _safe_facts(doc, _COVER_TAG):
        if fact.form.startswith(_COVER_FORM_PREFIX):
            grouped[(fact.period_end, fact.accession)].append(fact)
    best: dict[date, tuple[date, str, str, Decimal]] = {}
    for (end, accession), facts in grouped.items():
        filed = min(f.filed for f in facts)
        candidate = (filed, accession, facts[0].form, sum((f.value for f in facts), Decimal(0)))
        if end not in best or candidate[:2] < best[end][:2]:
            best[end] = candidate
    return sorted((end, v[1], v[2], v[3]) for end, v in best.items())


def _nearest_event(day: date, event_day: date | None, others: Sequence[date]) -> bool:
    """True if ``event_day`` is the nearest of all detected event dates to ``day`` (ties go to
    the earlier date); an undated event owns facts later than every dated one."""
    if event_day is None:
        return all(day > o for o in others)
    mine = abs((day - event_day).days)
    for other in others:
        d = abs((day - other).days)
        if d < mine or (d == mine and other < event_day):
            return False
    return True


def _ratio_matches(value: Decimal, factor: int) -> bool:
    """``value`` is the factor, or (a filer reporting the reciprocal) 1/value rounds to it."""
    if value == Decimal(factor):
        return True
    return 0 < value < 1 and int((Decimal(1) / value).to_integral_value()) == factor


def _cover_pair(
    a: tuple[date, str, str, Decimal], b: tuple[date, str, str, Decimal]
) -> dict[str, object]:
    ratio = b[3] / a[3]
    return {
        "pre_cover_date": a[0],
        "pre_accession": a[1],
        "pre_form": a[2],
        "post_cover_date": b[0],
        "post_accession": b[1],
        "post_form": b[2],
        "ratio": float(round(ratio, 4)),
        "rounds_to": int(ratio.to_integral_value()),
    }


def verify_split_event(
    doc: CompanyFactsDocument,
    target: EventTarget,
    *,
    other_event_dates: Sequence[date],
    export_first_date: date,
    export_last_date: date,
    download_date: date,
) -> SplitVerification:
    """Verify one detected event against parsed SEC company facts (see the module docstring).

    ``other_event_dates``: dated detected events of the same security (any status) so each
    reported-ratio fact is attributed to the nearest event; ``download_date`` bounds an undated
    (post-export) event. A fact that the strict SEC parser rejects makes the event
    ``not_verifiable`` with the parser message (never a pass).
    """
    try:
        return _verify(
            doc,
            target,
            other_event_dates=other_event_dates,
            export_first_date=export_first_date,
            export_last_date=export_last_date,
            download_date=download_date,
        )
    except ParseError as exc:
        return SplitVerification(
            target, NOT_VERIFIABLE, "none", f"SEC facts rejected by the strict parser: {exc}", {}
        )


def _verify(
    doc: CompanyFactsDocument,
    target: EventTarget,
    *,
    other_event_dates: Sequence[date],
    export_first_date: date,
    export_last_date: date,
    download_date: date,
) -> SplitVerification:
    factor = target.factor
    dated = target.effective_date is not None
    low = export_first_date if dated else export_last_date
    matches: list[dict[str, object]] = []
    others: list[dict[str, object]] = []
    for fact in _safe_facts(doc, _RATIO_TAG):
        if not low <= fact.period_end <= download_date:
            continue
        if not _nearest_event(fact.period_end, target.effective_date, other_event_dates):
            continue
        entry: dict[str, object] = {
            "value": str(fact.value),
            "period_end": fact.period_end,
            "accession": fact.accession,
            "form": fact.form,
            "filed": fact.filed,
            "days_from_detected_date": None
            if target.effective_date is None
            else (fact.period_end - target.effective_date).days,
        }
        (matches if _ratio_matches(fact.value, factor) else others).append(entry)
    order = lambda e: (str(e["period_end"]), str(e["accession"]))  # noqa: E731
    matches.sort(key=order)
    others.sort(key=order)

    covers = _cover_counts(doc)
    share: dict[str, object] | None = None
    if target.effective_date is not None:
        pre_limit = target.uncertain_from_date or target.effective_date
        pre = [c for c in covers if c[0] < pre_limit]
        post = [c for c in covers if c[0] >= target.effective_date]
        if pre and post and pre[-1][3] > 0:
            share = _cover_pair(pre[-1], post[0])
    else:
        before = [c for c in covers if c[0] <= export_last_date]
        after = [c for c in covers if export_last_date < c[0] <= download_date]
        chain = ([before[-1]] if before else []) + after
        jumps = [_cover_pair(a, b) for a, b in pairwise(chain) if a[3] > 0]
        if jumps:
            share = max(jumps, key=lambda j: float(str(j["ratio"])))
            share["latest_cover_date"] = chain[-1][0]
    rounds_to = None if share is None else int(str(share["rounds_to"]))
    share_ok = None if rounds_to is None else rounds_to == factor
    # adjacent integers cannot be told apart: organic share-count drift between two filings
    # (buybacks, issuance) moves the ratio by a few percent, which is a unit of N for large N
    share_other = rounds_to is not None and rounds_to >= 2 and abs(rounds_to - factor) >= 2
    evidence: dict[str, object] = {
        "reported_ratio_matches": matches[:5],
        "reported_ratio_disagreements": others[:5],
        "share_count_across_split" if dated else "largest_cover_jump_after_export": share,
    }

    def done(status: str, method: str, detail: str) -> SplitVerification:
        return SplitVerification(target, status, method, detail, evidence)

    inconsistent = (
        "SEC evidence is inconsistent (the reported ratio and the cover share counts disagree): "
        "nothing is decided"
    )
    if matches:
        flat_across_dated_split = dated and rounds_to is not None and rounds_to <= 1
        if share_other or flat_across_dated_split:
            return done(NOT_VERIFIABLE, "reported_ratio_vs_share_count", inconsistent)
        method = "reported_ratio" + ("+share_count" if share_ok else "")
        return done(VERIFIED, method, "a filing reports the detected factor as the split ratio")
    if others:
        if share_ok:
            return done(NOT_VERIFIABLE, "reported_ratio_vs_share_count", inconsistent)
        return done(
            CONTRADICTED,
            "reported_ratio",
            "filings report a different split ratio for this event and none reports the "
            "detected factor",
        )
    if share_ok:
        return done(
            VERIFIED, "share_count", "cover share counts across the split round to the factor"
        )
    if share_other:
        return done(
            CONTRADICTED,
            "share_count",
            "cover share counts jump by a different factor (two or more units from the "
            "detected one)",
        )
    if share is not None:
        return done(
            NOT_VERIFIABLE,
            "share_count",
            "cover share counts are flat or adjacent to the factor (inconclusive: a split after "
            "the latest filed cover, or organic drift, cannot be excluded)",
        )
    return done(
        NOT_VERIFIABLE,
        "none",
        "no reported split ratio and no pair of cover share counts bracketing the event",
    )


# ---------------------------------------------------------------------------------------------
# Live runner
# ---------------------------------------------------------------------------------------------


def _targets(
    events: pl.DataFrame, id_map: pl.DataFrame, tickers: Sequence[str] | None
) -> tuple[list[EventTarget], dict[int, list[date]]]:
    ciks = {
        int(r["simfin_id"]): (r["cik"], r["ticker"])
        for r in id_map.select("simfin_id", "cik", "ticker").iter_rows(named=True)
    }
    chosen = {
        sid for sid, (cik, ticker) in ciks.items() if tickers is None or ticker in set(tickers)
    }
    dated: dict[int, list[date]] = defaultdict(list)
    for rec in events.filter(pl.col("effective_date").is_not_null()).iter_rows(named=True):
        dated[int(rec["simfin_id"])].append(rec["effective_date"])
    out: list[EventTarget] = []
    accepted = events.filter(
        (pl.col("status") == "accepted") & pl.col("simfin_id").is_in(sorted(chosen))
    ).sort(["simfin_id", "effective_date"], nulls_last=True)
    for rec in accepted.iter_rows(named=True):
        cik, ticker = ciks[int(rec["simfin_id"])]
        if cik is None:
            continue
        out.append(
            EventTarget(
                simfin_id=int(rec["simfin_id"]),
                ticker=ticker,
                cik=int(cik),
                event_kind=str(rec["event_kind"]),
                factor=int(rec["factor"]),
                effective_date=rec["effective_date"],
                uncertain_from_date=rec["uncertain_from_date"],
            )
        )
    return out, dict(dated)


def run_verification(
    targets: Sequence[EventTarget],
    dated: Mapping[int, Sequence[date]],
    *,
    store: SnapshotStore,
    user_agent: str,
    commit: str,
    export_first_date: date,
    export_last_date: date,
    download_date: date,
) -> tuple[list[SplitVerification], dict[str, dict[str, str]]]:
    """Fetch (snapshot) the company facts of every distinct CIK and verify each target.

    A fetch or parse failure of a CIK makes its events ``not_verifiable`` with the exception type
    recorded (never swallowed silently, never read as a pass).
    """
    results: list[SplitVerification] = []
    snapshots: dict[str, dict[str, str]] = {}
    by_cik: dict[int, list[EventTarget]] = defaultdict(list)
    for target in targets:
        by_cik[target.cik].append(target)
    with open_sec_session(store, user_agent, adapter_commit=commit) as session:
        for cik in sorted(by_cik):
            try:
                context = acquire_filing_context(
                    store, session, cik=cik, requests=[], adapter_commit=commit
                )
            except AdapterError as exc:
                results.extend(
                    SplitVerification(
                        target,
                        NOT_VERIFIABLE,
                        "none",
                        f"SEC facts could not be fetched or parsed ({type(exc).__name__})",
                        {},
                    )
                    for target in by_cik[cik]
                )
                continue
            snap = store.get_snapshot(context.facts_snapshot_id)
            snapshots[f"{cik:010d}"] = {
                "facts_snapshot_id": snap.snapshot_id,
                "facts_sha256": snap.sha256,
                "entity_name": context.facts.entity_name,
            }
            results.extend(
                verify_split_event(
                    context.facts,
                    target,
                    other_event_dates=[
                        d for d in dated.get(target.simfin_id, ()) if d != target.effective_date
                    ],
                    export_first_date=export_first_date,
                    export_last_date=export_last_date,
                    download_date=download_date,
                )
                for target in by_cik[cik]
            )
    return results, snapshots


def main(argv: Sequence[str] | None = None) -> int:
    """Run the live SEC verification; writes ``reports/wp4/split_sec_verification.json``.

    Exit status: 0 all verified or not verifiable, 1 if any event is contradicted or a failure
    occurred, 2 for a configuration problem.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--events", type=Path, default=Path("data/reports/wp4/split_events.parquet")
    )
    parser.add_argument(
        "--identifier-map", type=Path, default=Path("data/reports/wp4/identifier_map.parquet")
    )
    parser.add_argument("--tickers", default=",".join(DEFAULT_TICKERS))
    parser.add_argument("--all-accepted", action="store_true")
    parser.add_argument("--export-first", type=date.fromisoformat, required=True)
    parser.add_argument("--export-last", type=date.fromisoformat, required=True)
    parser.add_argument("--download-date", type=date.fromisoformat, required=True)
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--out", type=Path, default=Path("reports/wp4/split_sec_verification.json"))
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args(argv)

    user_agent = os.environ.get("SEC_USER_AGENT", "")
    if not user_agent.strip():
        sys.stderr.write("error: environment variable SEC_USER_AGENT is required\n")
        return 2
    try:
        require_identifying_user_agent(user_agent)
        commit = adapter_commit(args.repo_root, allow_dirty=args.allow_dirty)
    except (ValueError, AdapterError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    events = pl.read_parquet(args.events)
    id_map = pl.read_parquet(args.identifier_map)
    wanted = None if args.all_accepted else [t for t in args.tickers.split(",") if t]
    targets, dated = _targets(events, id_map, wanted)
    with Registry(args.registry) as registry:
        store = SnapshotStore(registry, args.raw_root)
        results, snapshots = run_verification(
            targets,
            dated,
            store=store,
            user_agent=user_agent,
            commit=commit,
            export_first_date=args.export_first,
            export_last_date=args.export_last,
            download_date=args.download_date,
        )
    counts: dict[str, int] = defaultdict(int)
    for result in results:
        counts[result.status] += 1
    payload: dict[str, object] = {
        "schema": VERIFICATION_SCHEMA,
        "adapter_commit": commit,
        "scope": "all accepted detected events" if args.all_accepted else list(wanted or []),
        "export_first_date": args.export_first,
        "export_last_date": args.export_last,
        "download_date": args.download_date,
        "method": (
            "reported split ratio (us-gaap:StockholdersEquityNoteStockSplitConversionRatio1) and "
            "cover share counts (dei:EntityCommonStockSharesOutstanding) across the split; see "
            "audit/split_sec_verification.py"
        ),
        "counts": dict(sorted(counts.items())),
        "sec_snapshots": dict(sorted(snapshots.items())),
        "results": [r.to_dict() for r in results],
    }
    jsonable = _jsonable(payload)
    if not isinstance(jsonable, dict):
        raise TypeError("payload must be a mapping")
    digest = write_canonical_json(args.out, jsonable)
    sys.stdout.write(f"wrote {args.out} sha256={digest} counts={dict(sorted(counts.items()))}\n")
    for r in results:
        t = r.target
        sys.stdout.write(
            f"{t.ticker} {t.event_kind} N={t.factor} {t.effective_date}: {r.status} ({r.method})\n"
        )
    return 1 if counts.get(CONTRADICTED) else 0


def _jsonable(value: object) -> object:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    return value


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
