"""Survivors versus names that disappear (WP4, [G p.5]).

[G p.5]: "Produce a second report showing surviving companies versus names that disappear. An
absence of terminal observations is an unresolved risk, not a zero return." The export has no
delisting flag, no terminal price and no proceeds, so a name whose price series ends before the
end of the file has an UNRESOLVED terminal observation: nothing in this module assigns it a
return (zero, minus 100 percent or otherwise). Disappearance is not always termination: a renamed
company reappears under a new SimFinId with the same CIK, and an alias (identical Open, High, Low
and Close on every common date, over enough common dates) continues the same history under the
successor id.

Definitions (all from the export, no outside evidence):

* survivor: the id has a usable quote on the last date of the file;
* disappeared: its last usable quote is earlier. A zero-OHLC row on the last date (or after the
  last usable quote) is a MISSING quote ([G p.7]), not a quote: such an id is counted as
  disappeared by this rule, but the vendor still lists it, so it is no evidence of termination;
  :attr:`SurvivorshipReport.disappeared_with_zero_ohlc_row_on_last_date` and
  :attr:`SurvivorshipReport.disappeared_with_missing_row_after_last_usable` count them and their
  terminal observation stays unresolved like every other disappearance;
* ``alias_continues``: the id is an alias (see ``equity.identifiers``) of an id that continues,
  so its history is not lost;
* ``same_cik_successor_not_alias``: another id with the same CIK ends later but the series are
  not identical (share class or successor without overlap): the relation is ambiguous;
* ``no_successor``: no other id with the same CIK ends later.

``unresolved_terminal_observation`` = ``same_cik_successor_not_alias`` + ``no_successor``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import polars as pl

__all__ = ["SurvivorshipReport", "survivorship_report"]

_GAP_BINS = (
    ("0", 0, 0),
    ("1_to_7", 1, 7),
    ("8_to_30", 8, 30),
    ("31_to_90", 31, 90),
    ("over_90", 91, 10**9),
)


@dataclass(frozen=True)
class SurvivorshipReport:
    """Aggregates of the survivor / disappeared split (no per-security values)."""

    export_first_date: str
    export_last_date: str
    ids_with_prices: int
    survivors: int
    disappeared: int
    present_on_first_date: int
    present_on_first_date_and_disappeared: int
    started_after_first_date: int
    disappeared_by_end_year: dict[str, int]
    last_date_gap_days_buckets: dict[str, int]
    alias_continues: int
    same_cik_successor_not_alias: int
    no_successor: int
    unresolved_terminal_observation: int
    ids_with_only_missing_quotes: int
    ids_without_any_price_row: int
    disappeared_with_zero_ohlc_row_on_last_date: int
    disappeared_with_missing_row_after_last_usable: int
    treatment: str

    def to_dict(self) -> dict[str, object]:
        """JSON-compatible form."""
        return {
            "export_first_date": self.export_first_date,
            "export_last_date": self.export_last_date,
            "ids_with_prices": self.ids_with_prices,
            "survivors": self.survivors,
            "disappeared": self.disappeared,
            "present_on_first_date": self.present_on_first_date,
            "present_on_first_date_and_disappeared": self.present_on_first_date_and_disappeared,
            "started_after_first_date": self.started_after_first_date,
            "disappeared_by_end_year": dict(sorted(self.disappeared_by_end_year.items())),
            "last_date_gap_days_buckets": dict(self.last_date_gap_days_buckets),
            "alias_continues": self.alias_continues,
            "same_cik_successor_not_alias": self.same_cik_successor_not_alias,
            "no_successor": self.no_successor,
            "unresolved_terminal_observation": self.unresolved_terminal_observation,
            "ids_with_only_missing_quotes": self.ids_with_only_missing_quotes,
            "ids_without_any_price_row": self.ids_without_any_price_row,
            "disappeared_with_zero_ohlc_row_on_last_date": (
                self.disappeared_with_zero_ohlc_row_on_last_date
            ),
            "disappeared_with_missing_row_after_last_usable": (
                self.disappeared_with_missing_row_after_last_usable
            ),
            "treatment": self.treatment,
        }


def survivorship_report(
    bars: pl.DataFrame,
    companies: pl.DataFrame,
    alias_pairs: pl.DataFrame,
    *,
    total_company_ids: int,
) -> tuple[SurvivorshipReport, pl.DataFrame]:
    """Compute the survivor/disappeared report.

    Args:
        bars: normalized bars (``SimFinId``, ``Date``, ``quote_status``).
        companies: ``SimFinId`` and ``CIK``.
        alias_pairs: output of ``alias_evidence`` (relation per same-CIK pair).
        total_company_ids: number of ids in the companies table.

    Returns:
        The aggregate report and the per-id detail frame (``SimFinId``, ``last_date``,
        ``bucket``, ``terminal_status``) for the gitignored detail output.
    """
    usable = bars.filter(pl.col("quote_status") == "ok")
    export_first = usable["Date"].min()
    export_last = usable["Date"].max()
    if not isinstance(export_first, date) or not isinstance(export_last, date):
        raise ValueError("no usable quotes: survivorship cannot be computed")
    spans = (
        usable.group_by("SimFinId")
        .agg(first_date=pl.col("Date").min(), last_date=pl.col("Date").max())
        .join(companies.select("SimFinId", "CIK"), on="SimFinId", how="left")
        .sort("SimFinId")
    )
    last_by_id = {int(i): d for i, d in zip(spans["SimFinId"], spans["last_date"], strict=True)}
    cik_by_id = {
        int(i): c for i, c in zip(spans["SimFinId"], spans["CIK"], strict=True) if c is not None
    }
    members: dict[int, list[int]] = {}
    for sid, cik in cik_by_id.items():
        members.setdefault(int(cik), []).append(sid)
    alias_of: dict[int, set[int]] = {}
    for a, b in (
        alias_pairs.filter(pl.col("relation") == "alias")
        .select("simfin_id_a", "simfin_id_b")
        .iter_rows()
    ):
        alias_of.setdefault(int(a), set()).add(int(b))
        alias_of.setdefault(int(b), set()).add(int(a))
    detail_rows: list[dict[str, object]] = []
    status_counts = {"alias_continues": 0, "same_cik_successor_not_alias": 0, "no_successor": 0}
    for rec in spans.iter_rows(named=True):
        sid = int(rec["SimFinId"])
        last: date = rec["last_date"]
        gap = (export_last - last).days
        bucket = next(name for name, lo, hi in _GAP_BINS if lo <= gap <= hi)
        if last == export_last:
            terminal = "survivor"
        else:
            cik = cik_by_id.get(sid)
            siblings = [s for s in members.get(int(cik), []) if s != sid] if cik else []
            later = [s for s in siblings if last_by_id[s] > last]
            aliases_later = [s for s in later if s in alias_of.get(sid, set())]
            if aliases_later:
                terminal = "alias_continues"
            elif later:
                terminal = "same_cik_successor_not_alias"
            else:
                terminal = "no_successor"
            status_counts[terminal] += 1
        detail_rows.append(
            {
                "SimFinId": sid,
                "last_date": last,
                "gap_days_to_file_end": gap,
                "bucket": bucket,
                "terminal_status": terminal,
            }
        )
    detail = pl.DataFrame(
        detail_rows,
        schema={
            "SimFinId": pl.Int64,
            "last_date": pl.Date,
            "gap_days_to_file_end": pl.Int64,
            "bucket": pl.Utf8,
            "terminal_status": pl.Utf8,
        },
    )
    disappeared = spans.filter(pl.col("last_date") < export_last)
    last_rows = bars.group_by("SimFinId").agg(last_row=pl.col("Date").max())
    with_rows = disappeared.join(last_rows, on="SimFinId", how="left")
    after_last_usable = with_rows.filter(pl.col("last_row") > pl.col("last_date")).height
    on_last_date = with_rows.filter(pl.col("last_row") == export_last).height
    present_first = spans.filter(pl.col("first_date") == export_first)
    by_year = {
        str(int(y)): int(n)
        for y, n in disappeared.group_by(pl.col("last_date").dt.year().alias("y"))
        .agg(n=pl.len())
        .sort("y")
        .iter_rows()
    }
    buckets = {
        name: int(detail.filter(pl.col("bucket") == name).height) for name, _, _ in _GAP_BINS
    }
    unresolved = status_counts["same_cik_successor_not_alias"] + status_counts["no_successor"]
    report = SurvivorshipReport(
        export_first_date=export_first.isoformat(),
        export_last_date=export_last.isoformat(),
        ids_with_prices=spans.height,
        survivors=spans.height - disappeared.height,
        disappeared=disappeared.height,
        present_on_first_date=present_first.height,
        present_on_first_date_and_disappeared=present_first.filter(
            pl.col("last_date") < export_last
        ).height,
        started_after_first_date=spans.filter(pl.col("first_date") > export_first).height,
        disappeared_by_end_year=by_year,
        last_date_gap_days_buckets=buckets,
        alias_continues=status_counts["alias_continues"],
        same_cik_successor_not_alias=status_counts["same_cik_successor_not_alias"],
        no_successor=status_counts["no_successor"],
        unresolved_terminal_observation=unresolved,
        ids_with_only_missing_quotes=int(bars["SimFinId"].n_unique()) - spans.height,
        ids_without_any_price_row=total_company_ids - int(bars["SimFinId"].n_unique()),
        disappeared_with_zero_ohlc_row_on_last_date=on_last_date,
        disappeared_with_missing_row_after_last_usable=after_last_usable,
        treatment=(
            "a missing terminal observation is an unresolved risk, never a zero return: no "
            "delisting flag, terminal price or proceeds exist in the export; post-end absences "
            "carry reason 'terminated' (unverified) and the terminal event stays unresolved; a "
            "zero-OHLC row on the last file date is a missing quote, not a quote: the id counts "
            "as disappeared but its listing is still present in the vendor file, so it is "
            "reported separately and is not evidence of termination"
        ),
    )
    return report, detail
