"""Deterministic choice of the ten audit companies from the export (WP4, [G p.5] step 3).

[G p.5]: "Inspect ten companies chosen for ordinary operations, financial-sector statements,
multiple share classes, a split, a restatement and a terminated listing. If a case cannot be
found in the export, record that coverage gap rather than substituting a current survivor."

The rules (``specs/wp4_design.md`` 4.7) are applied to a per-security feature table built from the
normalized tables; the rules, not preference, decide, and ties break by the lowest SimFinId. A
category that finds fewer companies than its quota records the shortfall as a gap; no category
borrows from another. The "split" category can never be satisfied from this export (it carries no
split data), so it is always recorded as a gap and never filled.

Required feature columns: ``simfin_id``, ``ticker``, ``company_name``, ``cik``, ``sector``,
``status`` (identifier map), ``n_quotes``, ``first_price``, ``last_price``, ``n_missing_quotes``,
``n_absent_rows``, ``n_income``, ``n_balance``, ``n_income_banks``, ``n_balance_banks``,
``n_income_insurance``, ``n_balance_insurance``, ``restated_all_rows``, ``off_cycle_rows``,
``sibling_ids``, ``has_later_sibling``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Final

import polars as pl

__all__ = [
    "CATEGORY_QUOTAS",
    "REQUIRED_FEATURES",
    "SelectedCompany",
    "Selection",
    "select_audit_companies",
]

#: ordered selection sequence and quota per category (the ten of [G p.5] step 3, with the split
#: category recorded separately as a gap).
CATEGORY_QUOTAS: Final[tuple[tuple[str, int], ...]] = (
    ("financial_bank", 1),
    ("financial_insurer", 1),
    ("multiple_share_classes", 1),
    ("terminated_no_successor", 1),
    ("terminated_with_same_cik_successor", 1),
    ("restatement_off_cycle_evidence", 1),
    ("restatement_mechanical_pattern", 1),
    ("ordinary_operations", 3),
)

REQUIRED_FEATURES: Final = (
    "simfin_id",
    "ticker",
    "company_name",
    "cik",
    "sector",
    "status",
    "n_quotes",
    "first_price",
    "last_price",
    "n_missing_quotes",
    "n_absent_rows",
    "n_income",
    "n_balance",
    "n_income_banks",
    "n_balance_banks",
    "n_income_insurance",
    "n_balance_insurance",
    "restated_all_rows",
    "off_cycle_rows",
    "sibling_ids",
    "has_later_sibling",
)


@dataclass(frozen=True)
class SelectedCompany:
    """One audit company (identifiers and measured evidence only, no vendor values)."""

    category: str
    simfin_id: int
    ticker: str | None
    company_name: str | None
    cik: int | None
    sector: str | None
    securities: tuple[tuple[int, str | None], ...] = ()
    evidence: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        """JSON-compatible form."""
        return {
            "category": self.category,
            "simfin_id": self.simfin_id,
            "ticker": self.ticker,
            "company_name": self.company_name,
            "cik": self.cik,
            "sector": self.sector,
            "securities": [{"simfin_id": i, "ticker": t} for i, t in self.securities],
            "evidence": self.evidence,
        }


@dataclass(frozen=True)
class Selection:
    """The chosen companies and the recorded gaps."""

    companies: tuple[SelectedCompany, ...]
    gaps: tuple[dict[str, str], ...]


def _company(row: dict[str, object], category: str, evidence: dict[str, object]) -> SelectedCompany:
    sid = int(str(row["simfin_id"]))
    cik = row["cik"]
    return SelectedCompany(
        category=category,
        simfin_id=sid,
        ticker=None if row["ticker"] is None else str(row["ticker"]),
        company_name=None if row["company_name"] is None else str(row["company_name"]),
        cik=None if cik is None else int(str(cik)),
        sector=None if row["sector"] is None else str(row["sector"]),
        securities=((sid, None if row["ticker"] is None else str(row["ticker"])),),
        evidence=evidence,
    )


def select_audit_companies(
    features: pl.DataFrame,
    pair_evidence: pl.DataFrame,
    *,
    export_first_date: date,
    export_last_date: date,
) -> Selection:
    """Apply the selection rules; see the module docstring and design 4.7.

    Args:
        features: one row per SimFinId with :data:`REQUIRED_FEATURES`.
        pair_evidence: ``alias_evidence`` output (used for the multi-class category).
        export_first_date, export_last_date: first and last price date of the file.

    Raises:
        ValueError: a required feature column is missing.
    """
    missing = [c for c in REQUIRED_FEATURES if c not in features.columns]
    if missing:
        raise ValueError(f"selection features lack columns: {missing}")
    max_rows = {
        name: _as_int(features[name].max())
        for name in (
            "n_income",
            "n_balance",
            "n_income_banks",
            "n_balance_banks",
            "n_income_insurance",
            "n_balance_insurance",
        )
    }
    base = features.sort("simfin_id").with_columns(
        full_window=(pl.col("first_price") == export_first_date)
        & (pl.col("last_price") == export_last_date),
    )
    clean_prices = (
        pl.col("ticker").is_not_null()
        & pl.col("full_window")
        & (pl.col("n_missing_quotes") == 0)
        & (pl.col("n_absent_rows") == 0)
    )
    clean_included = clean_prices & (pl.col("status") == "included")
    general = (
        (pl.col("n_income") > 0)
        & (pl.col("n_income_banks") == 0)
        & (pl.col("n_income_insurance") == 0)
        & (pl.col("n_income") == max_rows["n_income"])
        & (pl.col("n_balance") == max_rows["n_balance"])
        & (pl.col("sibling_ids") == 0)
    )
    chosen_ids: set[int] = set()
    selected: list[SelectedCompany] = []
    gaps: list[dict[str, str]] = [
        {
            "category": "split",
            "reason": "the export carries no split event or split factor, so a company with a "
            "split cannot be identified from it; recorded as a gap, not substituted "
            "(externally reported splits appear only as unverified continuity probes)",
        }
    ]

    def pick(frame: pl.DataFrame, n: int) -> list[dict[str, object]]:
        rows = [
            r
            for r in frame.sort("simfin_id").iter_rows(named=True)
            if r["simfin_id"] not in chosen_ids
        ]
        return rows[:n]

    def take(
        category: str, quota: int, frame: pl.DataFrame, evidence_cols: tuple[str, ...]
    ) -> None:
        rows = pick(frame, quota)
        for r in rows:
            chosen_ids.add(_as_int(r["simfin_id"]))
            selected.append(_company(r, category, {c: _py(r[c]) for c in evidence_cols}))
        if len(rows) < quota:
            gaps.append(
                {
                    "category": category,
                    "reason": f"found {len(rows)} of {quota} companies satisfying the rule "
                    "in the export",
                }
            )

    common_cols = ("n_quotes", "first_price", "last_price", "n_income", "n_balance")
    bank = base.filter(
        clean_included
        & (pl.col("n_income_banks") == max_rows["n_income_banks"])
        & (pl.col("n_income_banks") > 0)
        & (pl.col("n_balance_banks") == max_rows["n_balance_banks"])
    )
    take("financial_bank", 1, bank, (*common_cols, "n_income_banks", "n_balance_banks"))
    insurer = base.filter(
        clean_included
        & (pl.col("n_income_insurance") == max_rows["n_income_insurance"])
        & (pl.col("n_income_insurance") > 0)
        & (pl.col("n_balance_insurance") == max_rows["n_balance_insurance"])
    )
    take(
        "financial_insurer", 1, insurer, (*common_cols, "n_income_insurance", "n_balance_insurance")
    )

    # multiple share classes: lowest CIK whose members include a distinct-security pair and
    # whose members all have clean full-window prices (excluded status is expected here)
    selection_made = False
    distinct = pair_evidence.filter(pl.col("relation") == "distinct_security")
    for cik in sorted({int(c) for c in distinct["cik"].to_list()}):
        group_ids = sorted(
            {
                int(i)
                for col in ("simfin_id_a", "simfin_id_b")
                for i in distinct.filter(pl.col("cik") == cik)[col].to_list()
            }
        )
        members = base.filter(pl.col("simfin_id").is_in(group_ids))
        if members.height != len(group_ids):
            continue
        if not bool(members.select(clean_prices.all()).item()):
            continue
        if any(i in chosen_ids for i in group_ids):
            continue
        rows = list(members.sort("simfin_id").iter_rows(named=True))
        first = rows[0]
        company = _company(first, "multiple_share_classes", {"securities": len(rows)})
        company = SelectedCompany(
            category=company.category,
            simfin_id=company.simfin_id,
            ticker=company.ticker,
            company_name=company.company_name,
            cik=company.cik,
            sector=company.sector,
            securities=tuple(
                (int(r["simfin_id"]), None if r["ticker"] is None else str(r["ticker"]))
                for r in rows
            ),
            evidence={
                "securities": len(rows),
                "relation": "same CIK, distinct close series on common dates (not aliases)",
                "status_in_identifier_map": sorted({str(r["status"]) for r in rows}),
            },
        )
        selected.append(company)
        chosen_ids.update(group_ids)
        selection_made = True
        break
    if not selection_made:
        gaps.append(
            {
                "category": "multiple_share_classes",
                "reason": "no CIK with distinct securities and clean full-window prices found",
            }
        )

    term_base = base.filter(
        pl.col("ticker").is_not_null()
        & (pl.col("last_price") < export_last_date)
        & pl.col("last_price").is_not_null()
    )
    no_succ = term_base.filter(
        ~pl.col("has_later_sibling")
        & ((pl.col("n_income") + pl.col("n_income_banks") + pl.col("n_income_insurance")) > 0)
    ).sort(["n_quotes", "simfin_id"], descending=[True, False])
    take(
        "terminated_no_successor",
        1,
        no_succ,
        ("n_quotes", "first_price", "last_price", "n_income", "n_balance"),
    )
    with_succ = term_base.filter(pl.col("has_later_sibling")).sort(
        ["n_quotes", "simfin_id"], descending=[True, False]
    )
    take(
        "terminated_with_same_cik_successor",
        1,
        with_succ,
        ("n_quotes", "first_price", "last_price"),
    )

    restated_base = base.filter(clean_included & general & pl.col("restated_all_rows"))
    take(
        "restatement_off_cycle_evidence",
        1,
        restated_base.filter(pl.col("off_cycle_rows") > 0),
        (*common_cols, "off_cycle_rows"),
    )
    take(
        "restatement_mechanical_pattern",
        1,
        restated_base.filter(pl.col("off_cycle_rows") == 0),
        common_cols,
    )
    ordinary = base.filter(clean_included & general & (pl.col("sector") != "Financial Services"))
    take("ordinary_operations", 3, ordinary, common_cols)
    return Selection(companies=tuple(selected), gaps=tuple(gaps))


def _as_int(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, int | float):
        return int(value)
    raise TypeError(f"expected an integer, got {type(value).__name__}")


def _py(value: object) -> object:
    if isinstance(value, date):
        return value.isoformat()
    return value
