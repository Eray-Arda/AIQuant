"""Time-bounded identifier map built from the SimFin export (WP4, [G p.5, p.7, p.8]).

[G p.5]: "Do not use today's ticker list as the historical universe. Build identifiers from the
export and supported historical evidence. Company IDs identify issuers, not necessarily
individual share classes; when that distinction cannot be resolved, exclude the ambiguous
security with a reason code. Keep CIK and ticker mappings time-bounded."

What the export gives (measured, ``specs/wp4_design.md`` 0.3): one ticker per SimFinId (a current
label applied to the whole history), a CIK per company (not per share class), no share-class
field and no listing or delisting dates. So:

* ``valid_from`` / ``valid_to`` are the first and last dates the id is OBSERVED (left-censored at
  the file start, right-censored at the file end), never listing or delisting dates;
* the same CIK under two SimFinIds is an ALIAS (renamed company: identical Open, High, Low and
  Close on every common date, over at least :data:`MIN_ALIAS_COMMON_DATES` common dates) or two
  distinct securities (share classes: some common date differs); a pair without common dates, or
  with identical series over too few common dates to prove an alias, is unresolved and left alone
  (it is excluded only if the two observation intervals overlap);
* aliases keep one primary id (the longest price history); unresolved multi-class groups are
  excluded. WP8 MUST map an alias group to the id that holds the statements and the share counts
  it needs: the primary by price history need not be that id (statements of a renamed company may
  sit under either id).

Everything is deterministic: ties break by the lowest SimFinId.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Final

import polars as pl

from aiquant.storage.reasons import MissingReason

__all__ = [
    "IDENTIFIER_MAP_COLUMNS",
    "MIN_ALIAS_COMMON_DATES",
    "RELATIONS",
    "ExclusionReason",
    "IdentifierSummary",
    "alias_evidence",
    "build_identifier_map",
    "summarize_identifier_map",
]

RELATIONS: Final = (
    "alias",
    "distinct_security",
    "no_common_dates",
    "insufficient_common_dates",
)
#: Minimum number of common price dates (all four of Open, High, Low, Close identical on every
#: one) before two same-CIK ids are called aliases. ENGINEERING DEFAULT, not a research threshold
#: (decision log D42): 60 sessions is about one quarter; the measured aliases of the export
#: overlap on 353 to 1,237 dates, and the two pairs with 1 and 12 common dates are exactly the
#: ones whose identity one cannot tell from a coincidence.
MIN_ALIAS_COMMON_DATES: Final = 60
IDENTIFIER_MAP_COLUMNS: Final = (
    "security_id",
    "simfin_id",
    "ticker",
    "cik",
    "isin",
    "company_name",
    "valid_from",
    "valid_to",
    "valid_to_status",
    "observation_basis",
    "validity_basis",
    "ticker_basis",
    "share_class",
    "alias_group",
    "status",
    "exclusion_reason",
    "exclusion_reasons_all",
    "ticker_missing_reason",
    "cik_missing_reason",
    "valid_from_missing_reason",
    "share_class_missing_reason",
)


class ExclusionReason(StrEnum):
    """Why a SimFinId is not an included security (reason codes of the identifier map)."""

    NO_TICKER = "no_ticker"
    NO_PRICE_HISTORY = "no_price_history"
    ALIAS_OF_OTHER_SIMFIN_ID = "alias_of_other_simfin_id"
    MULTI_CLASS_UNRESOLVED = "multi_class_unresolved"
    SHARED_ISIN = "shared_isin"
    OVERLAPPING_CIK_MAPPING = "overlapping_cik_mapping"


_PRECEDENCE: Final = (
    ExclusionReason.NO_TICKER,
    ExclusionReason.NO_PRICE_HISTORY,
    ExclusionReason.ALIAS_OF_OTHER_SIMFIN_ID,
    ExclusionReason.MULTI_CLASS_UNRESOLVED,
    ExclusionReason.SHARED_ISIN,
    ExclusionReason.OVERLAPPING_CIK_MAPPING,
)


def alias_evidence(
    bars: pl.DataFrame,
    companies: pl.DataFrame,
    *,
    min_common_dates: int = MIN_ALIAS_COMMON_DATES,
) -> pl.DataFrame:
    """Pairwise evidence for SimFinIds that share a CIK.

    ``bars`` needs ``SimFinId``, ``Date``, ``Open``, ``High``, ``Low``, ``Close`` and
    ``quote_status`` (only ``ok`` quotes are compared: two vendor zeros are not evidence).
    ``companies`` needs ``SimFinId``, ``Ticker``, ``CIK``. Output columns: ``cik``,
    ``simfin_id_a``, ``ticker_a``, ``simfin_id_b``, ``ticker_b`` (a < b), ``common_dates``,
    ``equal_close_dates``, ``equal_ohlc_dates`` (Open, High, Low and Close all equal to the
    cent), ``relation`` (one of ``RELATIONS``):

    * ``no_common_dates``: no date on which both ids have a usable quote;
    * ``distinct_security``: some common date differs in Open, High, Low or Close (a single
      difference proves the series are not the same);
    * ``alias``: identical OHLC on every common date and at least ``min_common_dates`` of them;
    * ``insufficient_common_dates``: identical OHLC on every common date but fewer than
      ``min_common_dates`` of them (a coincidence cannot be excluded).

    Sorted by ``(cik, simfin_id_a, simfin_id_b)``.

    Raises:
        ValueError: ``min_common_dates < 1``.
    """
    if min_common_dates < 1:
        raise ValueError("min_common_dates must be at least 1")
    shared = (
        companies.filter(pl.col("CIK").is_not_null())
        .group_by("CIK")
        .agg(ids=pl.col("SimFinId").sort(), n=pl.len())
        .filter(pl.col("n") > 1)
    )
    members = (
        companies.filter(pl.col("CIK").is_not_null())
        .join(shared.select("CIK"), on="CIK")
        .select("CIK", "SimFinId", "Ticker")
    )
    pairs = (
        members.rename({"SimFinId": "simfin_id_a", "Ticker": "ticker_a"})
        .join(
            members.rename({"SimFinId": "simfin_id_b", "Ticker": "ticker_b"}),
            on="CIK",
        )
        .filter(pl.col("simfin_id_a") < pl.col("simfin_id_b"))
        .rename({"CIK": "cik"})
    )
    quotes = (
        bars.filter(pl.col("quote_status") == "ok")
        .select("SimFinId", "Date", "Open", "High", "Low", "Close")
        .join(members.select("SimFinId"), on="SimFinId")
    )
    ohlc = ("Open", "High", "Low", "Close")
    qa = quotes.rename({"SimFinId": "simfin_id_a", **{c: f"{c}_a" for c in ohlc}})
    qb = quotes.rename({"SimFinId": "simfin_id_b", **{c: f"{c}_b" for c in ohlc}})
    same_ohlc = pl.all_horizontal(*(pl.col(f"{c}_a") == pl.col(f"{c}_b") for c in ohlc))
    common = (
        pairs.select("simfin_id_a", "simfin_id_b")
        .join(qa, on="simfin_id_a")
        .join(qb, on=["simfin_id_b", "Date"])
        .group_by("simfin_id_a", "simfin_id_b")
        .agg(
            common_dates=pl.len(),
            equal_close_dates=(pl.col("Close_a") == pl.col("Close_b")).sum(),
            equal_ohlc_dates=same_ohlc.sum(),
        )
    )
    out = (
        pairs.join(common, on=["simfin_id_a", "simfin_id_b"], how="left")
        .with_columns(
            common_dates=pl.col("common_dates").fill_null(0).cast(pl.Int64),
            equal_close_dates=pl.col("equal_close_dates").fill_null(0).cast(pl.Int64),
            equal_ohlc_dates=pl.col("equal_ohlc_dates").fill_null(0).cast(pl.Int64),
        )
        .with_columns(
            relation=pl.when(pl.col("common_dates") == 0)
            .then(pl.lit("no_common_dates"))
            .when(pl.col("equal_ohlc_dates") < pl.col("common_dates"))
            .then(pl.lit("distinct_security"))
            .when(pl.col("common_dates") >= min_common_dates)
            .then(pl.lit("alias"))
            .otherwise(pl.lit("insufficient_common_dates"))
        )
        .select(
            "cik",
            "simfin_id_a",
            "ticker_a",
            "simfin_id_b",
            "ticker_b",
            "common_dates",
            "equal_close_dates",
            "equal_ohlc_dates",
            "relation",
        )
        .sort(["cik", "simfin_id_a", "simfin_id_b"])
    )
    return out


def _components(edges: list[tuple[int, int]], nodes: set[int]) -> dict[int, int]:
    """Union-find over alias edges; maps each node to the smallest id of its component."""
    parent = {n: n for n in nodes}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            low, high = (ra, rb) if ra < rb else (rb, ra)
            parent[high] = low
    return {n: find(n) for n in nodes}


def build_identifier_map(
    companies: pl.DataFrame,
    bars: pl.DataFrame,
    statement_spans: pl.DataFrame,
    evidence: pl.DataFrame,
    *,
    export_last_date: date,
    export_first_date: date,
) -> pl.DataFrame:
    """One row per SimFinId: time-bounded mapping, status and exclusion reasons.

    Args:
        companies: ``SimFinId``, ``Ticker``, ``Company Name``, ``CIK``, ``ISIN`` (companies table).
        bars: normalized bars (``SimFinId``, ``Date``, ``quote_status``).
        statement_spans: ``SimFinId``, ``first_report_date``, ``last_report_date`` over all
            statement tables (used only for ids that have no price history).
        evidence: output of :func:`alias_evidence`.
        export_first_date, export_last_date: first and last price date of the file.

    Columns of the result: ``security_id``, ``simfin_id``, ``ticker``, ``cik``, ``isin``,
    ``company_name``, ``valid_from``, ``valid_to``, ``valid_to_status``, ``observation_basis``,
    ``validity_basis``, ``ticker_basis``, ``share_class``, ``alias_group``, ``status``,
    ``exclusion_reason``, ``exclusion_reasons_all``, and one ``*_missing_reason`` column per
    nullable mapping field (missing is never silent, [G p.7]).
    """
    price_spans = (
        bars.filter(pl.col("quote_status") == "ok")
        .group_by("SimFinId")
        .agg(first_price=pl.col("Date").min(), last_price=pl.col("Date").max(), n_quotes=pl.len())
    )
    base = (
        companies.select("SimFinId", "Ticker", "Company Name", "CIK", "ISIN")
        .join(price_spans, on="SimFinId", how="left")
        .join(statement_spans, on="SimFinId", how="left")
        .sort("SimFinId")
    )
    ids = set(base["SimFinId"].to_list())
    price_rows = {
        int(i): int(n)
        for i, n in zip(
            price_spans["SimFinId"].to_list(), price_spans["n_quotes"].to_list(), strict=True
        )
    }
    alias_edges = [
        (int(a), int(b))
        for a, b in evidence.filter(pl.col("relation") == "alias")
        .select("simfin_id_a", "simfin_id_b")
        .iter_rows()
    ]
    comp = _components(alias_edges, ids)
    members: dict[int, list[int]] = {}
    for node, root in comp.items():
        members.setdefault(root, []).append(node)
    primary: dict[int, int] = {}
    for root, group in members.items():
        primary[root] = sorted(group, key=lambda n: (-price_rows.get(n, 0), n))[0]
    in_distinct: set[int] = set()
    for a, b in (
        evidence.filter(pl.col("relation") == "distinct_security")
        .select("simfin_id_a", "simfin_id_b")
        .iter_rows()
    ):
        in_distinct.update((int(a), int(b)))
    # an alias set that contains a member of a distinct pair is itself multi-class
    distinct_roots = {comp[n] for n in in_distinct}
    # same CIK, no common price date (or identical series over too few common dates to prove an
    # alias), but overlapping observation intervals: the mapping is ambiguous (two ids claim the
    # same issuer at the same time without a proven relation)
    span = {
        int(i): (a, b)
        for i, a, b in zip(
            price_spans["SimFinId"].to_list(),
            price_spans["first_price"].to_list(),
            price_spans["last_price"].to_list(),
            strict=True,
        )
    }
    overlapping: set[int] = set()
    for a, b in (
        evidence.filter(pl.col("relation").is_in(["no_common_dates", "insufficient_common_dates"]))
        .select("simfin_id_a", "simfin_id_b")
        .iter_rows()
    ):
        sa, sb = span.get(int(a)), span.get(int(b))
        if sa is not None and sb is not None and sa[0] <= sb[1] and sb[0] <= sa[1]:
            overlapping.update((int(a), int(b)))
    isin_counts = (
        base.filter(pl.col("ISIN").is_not_null())
        .group_by("ISIN")
        .agg(n=pl.len())
        .filter(pl.col("n") > 1)["ISIN"]
        .to_list()
    )
    shared_isin = set(isin_counts)

    rows: list[dict[str, object]] = []
    for rec in base.iter_rows(named=True):
        sid = int(rec["SimFinId"])
        reasons: list[ExclusionReason] = []
        if rec["Ticker"] is None:
            reasons.append(ExclusionReason.NO_TICKER)
        if rec["first_price"] is None:
            reasons.append(ExclusionReason.NO_PRICE_HISTORY)
        root = comp[sid]
        group = members[root]
        if len(group) > 1 and primary[root] != sid:
            reasons.append(ExclusionReason.ALIAS_OF_OTHER_SIMFIN_ID)
        if root in distinct_roots:
            reasons.append(ExclusionReason.MULTI_CLASS_UNRESOLVED)
        if rec["ISIN"] is not None and rec["ISIN"] in shared_isin:
            reasons.append(ExclusionReason.SHARED_ISIN)
        if sid in overlapping:
            reasons.append(ExclusionReason.OVERLAPPING_CIK_MAPPING)
        ordered = [r for r in _PRECEDENCE if r in reasons]
        if rec["first_price"] is not None:
            basis = "prices"
            valid_from: date | None = rec["first_price"]
            valid_to: date | None = rec["last_price"]
            to_status = (
                "open_at_export_end"
                if rec["last_price"] == export_last_date
                else "ended_before_export_end"
            )
        elif rec["first_report_date"] is not None:
            basis = "statements_only"
            valid_from = rec["first_report_date"]
            valid_to = rec["last_report_date"]
            to_status = "not_applicable_statements_only"
        else:
            basis = "none"
            valid_from = None
            valid_to = None
            to_status = "no_observation"
        rows.append(
            {
                "security_id": f"simfin:{sid}",
                "simfin_id": sid,
                "ticker": rec["Ticker"],
                "cik": rec["CIK"],
                "isin": rec["ISIN"],
                "company_name": rec["Company Name"],
                "valid_from": valid_from,
                "valid_to": valid_to,
                "valid_to_status": to_status,
                "observation_basis": basis,
                "validity_basis": "observed_in_export_left_censored_at_"
                f"{export_first_date.isoformat()}",
                "ticker_basis": "vendor_current_label_back_applied",
                "share_class": None,
                "alias_group": f"simfin:{root}" if len(group) > 1 else None,
                "status": "excluded" if ordered else "included",
                "exclusion_reason": ordered[0].value if ordered else None,
                "exclusion_reasons_all": ",".join(r.value for r in ordered) if ordered else None,
                "ticker_missing_reason": MissingReason.UNKNOWN.value
                if rec["Ticker"] is None
                else None,
                "cik_missing_reason": MissingReason.UNKNOWN.value if rec["CIK"] is None else None,
                "valid_from_missing_reason": MissingReason.UNKNOWN.value
                if valid_from is None
                else None,
                "share_class_missing_reason": MissingReason.UNKNOWN.value,
            }
        )
    schema: dict[str, pl.DataType | type[pl.DataType]] = {
        "security_id": pl.Utf8,
        "simfin_id": pl.Int64,
        "ticker": pl.Utf8,
        "cik": pl.Int64,
        "isin": pl.Utf8,
        "company_name": pl.Utf8,
        "valid_from": pl.Date,
        "valid_to": pl.Date,
        "valid_to_status": pl.Utf8,
        "observation_basis": pl.Utf8,
        "validity_basis": pl.Utf8,
        "ticker_basis": pl.Utf8,
        "share_class": pl.Utf8,
        "alias_group": pl.Utf8,
        "status": pl.Utf8,
        "exclusion_reason": pl.Utf8,
        "exclusion_reasons_all": pl.Utf8,
        "ticker_missing_reason": pl.Utf8,
        "cik_missing_reason": pl.Utf8,
        "valid_from_missing_reason": pl.Utf8,
        "share_class_missing_reason": pl.Utf8,
    }
    return pl.DataFrame(rows, schema=schema).sort("simfin_id")


@dataclass(frozen=True)
class IdentifierSummary:
    """Counts describing an identifier map (aggregates only)."""

    securities: int
    included: int
    excluded: int
    exclusion_reason_counts: dict[str, int]
    alias_groups: int
    alias_pairs: int
    distinct_security_pairs: int
    no_common_date_pairs: int
    insufficient_common_date_pairs: int
    cik_groups_with_multiple_ids: int


def summarize_identifier_map(id_map: pl.DataFrame, evidence: pl.DataFrame) -> IdentifierSummary:
    """Aggregate counts of the map and the pair evidence (no per-security detail)."""
    reasons = (
        id_map.filter(pl.col("exclusion_reason").is_not_null())
        .group_by("exclusion_reason")
        .agg(n=pl.len())
        .sort("exclusion_reason")
    )
    relation_counts = {
        str(r): int(n) for r, n in evidence.group_by("relation").agg(n=pl.len()).iter_rows()
    }
    return IdentifierSummary(
        securities=id_map.height,
        included=int((id_map["status"] == "included").sum()),
        excluded=int((id_map["status"] == "excluded").sum()),
        exclusion_reason_counts={str(r): int(n) for r, n in reasons.iter_rows()},
        alias_groups=int(id_map["alias_group"].drop_nulls().n_unique()),
        alias_pairs=relation_counts.get("alias", 0),
        distinct_security_pairs=relation_counts.get("distinct_security", 0),
        no_common_date_pairs=relation_counts.get("no_common_dates", 0),
        insufficient_common_date_pairs=relation_counts.get("insufficient_common_dates", 0),
        cik_groups_with_multiple_ids=int(evidence["cik"].n_unique()) if evidence.height else 0,
    )
