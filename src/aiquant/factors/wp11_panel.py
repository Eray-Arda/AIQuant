"""The exploratory accounting panel over a normalized release (WP7 W04, E1/D39, S5.2/S10).

Read-only. The loader reads the release's Parquet files, never writes, and never touches the raw
zone: it decodes ``simfin_statement_version`` (the six recipe concepts),
``simfin_statement_missing``
(the blank vendor cells and the build-rejected rows, S3.5/S8), ``simfin_identifier_map`` (the
D44 MINOR-1 alias groups and the multi-class exclusion, S10) and ``simfin_company`` (the current
SimFin industry id, disclosed as a current-value attribute, D65).

What the panel does, in the order of ``specs/wp11_conventions.md`` S10:

1. every statement entity is attributed to the identifier-map identity that carries its statements;
2. an alias-excluded id's statements belong to the group's KEPT id (D44 MINOR-1, measured: 8 of 22
   release groups hold them only on the excluded member) — the group then contributes ONE company;
3. a company whose identifier is ``multi_class_unresolved`` seeds no panel entry and is counted;
4. banks and insurers (D59: a bank/insurance statement family OR the SimFin industry ids) stay in
   the panel but are excluded from every accounting recipe and counted separately.

Every row keeps its three clocks (``available_at`` on the D44 restated basis,
``publish_available_at`` as the labelled counterfactual, ``restated_available_at``) and its
``vintage_status``: on this release every row is ``restated_unknown_vintage``, so every row enters
flagged ``exclude_from_PIT_claim`` and nothing here certifies a point-in-time factor (E1/D39).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

import polars as pl

from aiquant.factors.wp11_common import (
    BANK_FAMILIES,
    BANK_INDUSTRY_IDS,
    CONCEPT_PATH,
    FINANCIAL_FAMILIES,
    INSURER_FAMILIES,
    INSURER_INDUSTRY_IDS,
    MISSING_DETAIL_PUBLISH_BEFORE_PERIOD_END,
    MISSING_DETAIL_VENDOR_BLANK,
    SOURCE_COLUMN,
    AvailabilityClock,
    CompanyPanel,
    DecisionContext,
    MissingCell,
    PanelCompany,
    PanelRow,
    Wp11Error,
    Wp11ErrorCode,
)
from aiquant.pit.model import VintageStatus
from aiquant.storage.reasons import MissingReason

__all__ = [
    "ALIAS_REASON",
    "IDENTIFIER_STATUS_EXCLUDED",
    "IDENTIFIER_STATUS_INCLUDED",
    "MULTI_CLASS_REASON",
    "RECIPE_CONCEPT_SET",
    "AliasResolution",
    "AvailabilityCounts",
    "AvailabilityRow",
    "ReleasePanel",
    "ReleasePanelFacts",
    "alias_resolution",
    "availability_counts",
    "build_company_panel",
    "classify_financial",
    "load_release_panel",
    "panel_rows_from_records",
    "require_frozen_spec_status",
    "visible_period_ends_by_entity",
]

#: D44 MINOR-1: the identifier-map exclusion reason of an alias member.
ALIAS_REASON: Final = "alias_of_other_simfin_id"
#: S10.3: a company whose company id cannot be resolved to one share class.
MULTI_CLASS_REASON: Final = "multi_class_unresolved"
IDENTIFIER_STATUS_INCLUDED: Final = "included"
IDENTIFIER_STATUS_EXCLUDED: Final = "excluded"
#: The recipe concepts of the mapping sheet: only these are needed to build signals.
RECIPE_CONCEPT_SET: Final = frozenset(CONCEPT_PATH.values())


@dataclass(frozen=True)
class AliasResolution:
    """The D44 MINOR-1 alias map: holder id -> kept id, plus what could not be resolved."""

    kept_by_holder: Mapping[str, str]
    unresolved_holders: tuple[str, ...] = ()
    multi_class_unresolved_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class AvailabilityRow:
    """One annual statement row's usability clocks, for the S11.5 availability counts.

    ``entity`` is the panel entity (after alias resolution) and ``is_financial`` the D59 flag; the
    counts separate the general panel from the all-families variant (S11.4).
    """

    entity: str
    is_financial: bool
    period_end: date
    available_at: datetime
    publish_available_at: datetime

    def usability(self, decision: DecisionContext) -> datetime:
        """The instant from which this row is usable at ``decision`` (its clock, WP7 W03)."""
        if decision.clock is AvailabilityClock.PUBLISH:
            return self.publish_available_at
        return self.available_at


@dataclass(frozen=True)
class AvailabilityCounts:
    """The four availability numbers of one June decision (S5.4/S11.5; D29 applies to each)."""

    entities_with_formation_period_available: int
    entities_with_formation_period_available_all_families: int
    original_publish_available_after_decision: int
    restated_available_after_decision: int


@dataclass(frozen=True)
class ReleasePanelFacts:
    """Aggregates measured on the release while loading (counts and vocabularies only)."""

    statement_rows: int
    recipe_rows: int
    vintage_status_counts: Mapping[str, int]
    availability_basis_counts: Mapping[str, int]
    source_family_counts: Mapping[str, int]
    recipe_concept_rows: Mapping[str, int]
    recipe_concepts_missing: tuple[str, ...]
    statement_entities: int
    panel_companies: int
    general_companies: int
    financial_companies: Mapping[str, int]
    alias_holders_attributed: int
    unresolved_alias_holders: tuple[str, ...]
    multi_class_unresolved_statements: tuple[str, ...]
    holders_absent_from_identifier_map: tuple[str, ...]
    #: Statements of alias groups whose kept member cannot carry them (S10.2: unused, counted).
    unresolved_alias_rows: int = 0


@dataclass(frozen=True)
class ReleasePanel:
    """A loaded release: the panel, the measured facts and the availability ledger."""

    panel: CompanyPanel
    facts: ReleasePanelFacts
    ledger: tuple[AvailabilityRow, ...]


def _entity(simfin_id: int) -> str:
    """The release's entity naming (``simfin:<SimFinId>``)."""
    return f"simfin:{simfin_id}"


def classify_financial(
    rows: Sequence[PanelRow], industry_id: int | None
) -> tuple[str | None, tuple[str, ...]]:
    """D59: the financial class of a company and the evidence for it.

    A bank/insurance statement family OR one of the D59 SimFin industry ids flags the company; the
    statement family is read from the company's own rows (point-in-time by construction), the
    industry id is the current SimFin attribute (D65 disclosure).
    """
    families = {row.source_family for row in rows}
    bank = sorted(families & BANK_FAMILIES)
    insurer = sorted(families & INSURER_FAMILIES)
    if bank:
        basis = tuple(f"statement_family:{name}" for name in bank)
        if industry_id in BANK_INDUSTRY_IDS:
            basis += (f"industry_id:{industry_id}",)
        return "bank", basis
    if insurer:
        basis = tuple(f"statement_family:{name}" for name in insurer)
        if industry_id in INSURER_INDUSTRY_IDS:
            basis += (f"industry_id:{industry_id}",)
        return "insurer", basis
    if industry_id in BANK_INDUSTRY_IDS:
        return "bank", (f"industry_id:{industry_id}",)
    if industry_id in INSURER_INDUSTRY_IDS:
        return "insurer", (f"industry_id:{industry_id}",)
    return None, ()


def alias_resolution(identifier_records: Iterable[Mapping[str, Any]]) -> AliasResolution:
    """Resolve the D44 MINOR-1 alias groups of the identifier map (S10.2, S10.3).

    A holder whose identifier is excluded with ``alias_of_other_simfin_id`` is attributed to the
    INCLUDED member OF ITS GROUP. ``alias_group`` labels the group (both members carry it, and it
    names the statement-holding member, not necessarily the included one: measured 9 of 22 release
    groups are labelled by their excluded member). A group with no included member cannot be
    resolved: its statements are counted nowhere, so they are reported in ``unresolved_holders``
    and never guessed (measured: exactly one such group in this release, whose second member is
    excluded for ``shared_isin``).

    Args:
        identifier_records: the rows of ``simfin_identifier_map`` (mappings with ``security_id``,
            ``simfin_id``, ``status``, ``exclusion_reason`` and ``alias_group``).

    Raises:
        Wp11Error: a record without the required fields, or an alias exclusion without a group.
    """
    included_by_group: dict[str, int] = {}
    alias_holders: list[tuple[str, str]] = []
    multi_class: list[str] = []
    for record in identifier_records:
        for field in ("security_id", "simfin_id", "status", "exclusion_reason", "alias_group"):
            if field not in record:
                raise Wp11Error(
                    Wp11ErrorCode.RELEASE_MANIFEST_MISMATCH,
                    f"identifier-map row without {field!r}: {sorted(record)!r}",
                )
        group = record["alias_group"]
        holder = _entity(int(record["simfin_id"]))
        reason = record["exclusion_reason"]
        if record["status"] == IDENTIFIER_STATUS_INCLUDED and group is not None:
            included_by_group[str(group)] = int(record["simfin_id"])
        if record["status"] == IDENTIFIER_STATUS_EXCLUDED and reason == ALIAS_REASON:
            if group is None:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW,
                    f"{holder}: alias_of_other_simfin_id without an alias_group",
                )
            alias_holders.append((holder, str(group)))
        elif record["status"] == IDENTIFIER_STATUS_EXCLUDED and reason == MULTI_CLASS_REASON:
            multi_class.append(holder)
    kept: dict[str, str] = {}
    unresolved: list[str] = []
    for holder, group in sorted(alias_holders):
        kept_id = included_by_group.get(group)
        if kept_id is None or _entity(kept_id) == holder:
            unresolved.append(holder)
        else:
            kept[holder] = _entity(kept_id)
    return AliasResolution(
        kept_by_holder=kept,
        unresolved_holders=tuple(sorted(unresolved)),
        multi_class_unresolved_ids=tuple(sorted(multi_class)),
    )


def build_company_panel(
    rows: Sequence[PanelRow],
    missing_cells: Sequence[MissingCell],
    *,
    aliases: AliasResolution | None = None,
    industry_by_entity: Mapping[str, int] | None = None,
) -> CompanyPanel:
    """Assemble the panel from typed rows (the pure core; the Parquet reader calls this).

    Args:
        rows: every recipe-concept statement row of the release (``entity`` = the statement
            holder).
        missing_cells: the ``simfin_statement_missing`` entries of the recipe concepts plus the
            row-scope entries.
        aliases: the D44 MINOR-1 resolution; ``None`` means the release has no identifier map and
            every holder keeps its own identity.
        industry_by_entity: ``entity -> SimFin IndustryId`` (the current company attribute, D65).

    Raises:
        Wp11Error: a panel entity claimed twice, or a missing cell whose concept is unknown.
    """
    resolution = aliases or AliasResolution({})
    industry: Mapping[str, int] = industry_by_entity or {}
    dropped = frozenset(resolution.multi_class_unresolved_ids)
    by_holder: dict[str, list[PanelRow]] = {}
    for row in rows:
        if row.holder in dropped:
            continue
        by_holder.setdefault(row.holder, []).append(row)
    # S10.2: an alias group whose kept member cannot carry the statements (not in the map, or
    # itself excluded) contributes nothing to the panel and its statements are counted as excluded
    # by ``unresolved_alias_holders`` — never guessed onto another identity.
    unresolved = frozenset(resolution.unresolved_holders)
    holder_of: dict[str, str] = {}
    for holder in sorted(by_holder):
        if holder in unresolved:
            continue
        panel_entity = resolution.kept_by_holder.get(holder, holder)
        if panel_entity in holder_of:
            raise Wp11Error(
                Wp11ErrorCode.DUPLICATE_STATEMENT_ROW,
                f"panel entity {panel_entity} is claimed by two statement holders: "
                f"{holder_of[panel_entity]!r} and {holder!r}",
            )
        holder_of[panel_entity] = holder

    missing_by_holder: dict[str, list[MissingCell]] = {}
    for cell in missing_cells:
        missing_by_holder.setdefault(cell.holder, []).append(cell)

    companies: list[PanelCompany] = []
    for panel_entity in sorted(holder_of):
        holder = holder_of[panel_entity]
        held = tuple(
            row if row.entity == panel_entity else replace(row, entity=panel_entity)
            for row in sorted(by_holder[holder], key=lambda r: (r.concept, r.period_end, r.version))
        )
        financial_class, basis = classify_financial(held, industry.get(panel_entity))
        companies.append(
            PanelCompany(
                entity=panel_entity,
                statements_holder=holder,
                financial_class=financial_class,
                financial_basis=basis,
                rows=held,
                missing_cells=tuple(
                    sorted(
                        missing_by_holder.get(holder, ()),
                        key=lambda m: (m.concept or "", m.period_end),
                    )
                ),
            )
        )
    return CompanyPanel(
        companies=tuple(companies),
        unresolved_alias_holders=resolution.unresolved_holders,
        multi_class_unresolved=resolution.multi_class_unresolved_ids,
    )


def panel_rows_from_records(
    records: Iterable[Mapping[str, Any]], *, alias_kept: Mapping[str, str] | None = None
) -> tuple[PanelRow, ...]:
    """Typed :class:`PanelRow` objects from release-shaped records (tests and the Parquet reader).

    ``records`` carry the release columns of a statement row; ``alias_kept`` maps a statement holder
    to the panel entity that owns its statements (D44 MINOR-1). The conversion is exact: a Decimal
    vendor value becomes a :class:`~fractions.Fraction` without a float step (D53).
    """
    kept = alias_kept or {}
    out: list[PanelRow] = []
    for record in records:
        holder = str(record["entity"])
        value = record["value"]
        fraction = value if isinstance(value, Fraction) else Fraction(Decimal(str(value)))
        restated = record.get("restated_available_at")
        out.append(
            PanelRow(
                row_id=str(record["row_id"]),
                entity=kept.get(holder, holder),
                holder=holder,
                concept=str(record["concept"]),
                period_end=_as_date(record["period_end"]),
                period_start=_as_date(record["period_start"]),
                period_start_basis=str(record["period_start_basis"]),
                fiscal_period_type=str(record["fiscal_period_type"]),
                version=int(record["version"]),
                value=fraction,
                units=str(record["units"]),
                currency=str(record["currency"]),
                source_family=str(record["source_family"]),
                published_at=_as_utc(record["published_at"]),
                publish_available_at=_as_utc(record["publish_available_at"]),
                restated_available_at=None if restated is None else _as_utc(restated),
                available_at=_as_utc(record["available_at"]),
                availability_basis=str(record["availability_basis"]),
                vintage_status=VintageStatus(str(record["vintage_status"])),
            )
        )
    return tuple(out)


def _as_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _as_utc(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def require_frozen_spec_status(status: object) -> str:
    """D97/U11-8 + D66: the WP11 loader refuses any calibration-spec status but ``FROZEN_v2``."""
    from aiquant.equity.calibration import FROZEN_STATUS

    if status != FROZEN_STATUS:
        raise Wp11Error(
            Wp11ErrorCode.SPEC_STATUS_NOT_FROZEN,
            f"the calibration spec status is {status!r}, not {FROZEN_STATUS!r}: a real-data "
            "accounting panel must not run on a spec that is not frozen (D66; U11-8)",
        )
    return str(status)


def availability_counts(
    ledger: Sequence[AvailabilityRow], decision: DecisionContext
) -> AvailabilityCounts:
    """The four availability numbers of ``decision`` (S5.4/S11.5).

    Counts DISTINCT companies with at least one annual row ending in ``y - 1``: usable under the
    restated clock by ``d`` (the general panel and its all-families variant), having a later
    restated availability (the exploratory lag), and having a later ORIGINAL publish availability
    (the true delayed filings). Missing is never 0: a company without such a row is not counted.
    """
    year = decision.calendar_year
    financial: set[str] = set()
    available_general: set[str] = set()
    available_financial: set[str] = set()
    restated_late: set[str] = set()
    publish_late: set[str] = set()
    for row in ledger:
        if row.is_financial:
            financial.add(row.entity)
        if row.period_end.year != year:
            continue
        if row.available_at <= decision.decision_utc:
            (available_financial if row.is_financial else available_general).add(row.entity)
        else:
            restated_late.add(row.entity)
        if row.publish_available_at > decision.decision_utc:
            publish_late.add(row.entity)
    return AvailabilityCounts(
        entities_with_formation_period_available=len(available_general),
        entities_with_formation_period_available_all_families=(
            len(available_general | available_financial)
        ),
        original_publish_available_after_decision=len(publish_late - financial),
        restated_available_after_decision=len(restated_late - financial),
    )


def visible_period_ends_by_entity(
    ledger: Sequence[AvailabilityRow], decision: DecisionContext
) -> Mapping[str, tuple[date, ...]]:
    """The distinct annual ``period_end`` values usable at ``decision``, per panel entity.

    WP7 U2 / D97 U11-7: a transition entity-year is a calendar year in which more than one annual
    period ends, among the rows of ANY concept usable at the decision (WP7 W08 then takes the
    latest). The ledger carries every statement row of the release, so the caller can detect the
    transition years without a second pass over the release.
    """
    by_entity: dict[str, set[date]] = {}
    for row in ledger:
        if row.usability(decision) <= decision.decision_utc:
            by_entity.setdefault(row.entity, set()).add(row.period_end)
    return {entity: tuple(sorted(ends)) for entity, ends in sorted(by_entity.items())}


def load_release_panel(
    *,
    statement_parquet: Path,
    missing_parquet: Path | None = None,
    identifier_map_parquet: Path | None = None,
    company_parquet: Path | None = None,
) -> ReleasePanel:
    """Read a normalized release and build the exploratory accounting panel (read-only).

    Args:
        statement_parquet: ``simfin_statement_version`` of the release.
        missing_parquet: ``simfin_statement_missing`` of the same release (S3.5).
        identifier_map_parquet: ``simfin_identifier_map`` (D44 MINOR-1, S10).
        company_parquet: ``simfin_company`` (the SimFin IndustryId of D59, a current attribute).

    Returns:
        the panel, the measured release facts and the annual-row availability ledger.

    Raises:
        Wp11Error: the release violates a WP11 contract (an entity outside ``simfin:<id>``, a
            missing value that is not a Decimal, a mapping-sheet concept absent from the release).
    """
    full = pl.read_parquet(str(statement_parquet))
    concept_by_column = _concept_by_source_column(full)
    missing_cells: tuple[MissingCell, ...] = ()
    if missing_parquet is not None and missing_parquet.is_file():
        missing_cells = _missing_from_frame(
            pl.read_parquet(str(missing_parquet)), concept_by_column
        )
    aliases = AliasResolution({})
    if identifier_map_parquet is not None and identifier_map_parquet.is_file():
        aliases = alias_resolution(
            pl.read_parquet(str(identifier_map_parquet)).iter_rows(named=True)
        )
    industries: dict[str, int] = {}
    if company_parquet is not None and company_parquet.is_file():
        for record in pl.read_parquet(str(company_parquet)).iter_rows(named=True):
            industry = record["IndustryId"]
            if industry is not None:
                industries[_entity(int(record["SimFinId"]))] = int(industry)

    recipe_frame = _recipe_family_frame(full)
    recipe_rows = panel_rows_from_records(recipe_frame.iter_rows(named=True))
    panel = build_company_panel(
        recipe_rows, missing_cells, aliases=aliases, industry_by_entity=industries
    )
    ledger = _availability_ledger(full, aliases=aliases, industries=industries)
    general_counts = _counts_by(_general_family_frame(recipe_frame), "concept")
    counts = {
        short_name: general_counts.get(concept, 0)
        for short_name, concept in sorted(CONCEPT_PATH.items())
    }
    facts = ReleasePanelFacts(
        statement_rows=full.height,
        recipe_rows=recipe_frame.height,
        vintage_status_counts=_counts_by(full, "vintage_status"),
        availability_basis_counts=_counts_by(full, "availability_basis"),
        source_family_counts=_counts_by(full, "source_family"),
        recipe_concept_rows=dict(sorted(counts.items())),
        recipe_concepts_missing=tuple(sorted(name for name, rows in counts.items() if rows == 0)),
        statement_entities=len(set(full["entity"].to_list())),
        panel_companies=len(panel.companies),
        general_companies=len(panel.general),
        financial_companies=dict(panel.financial_counts()),
        alias_holders_attributed=sum(
            1 for company in panel.companies if company.entity != company.statements_holder
        ),
        unresolved_alias_holders=panel.unresolved_alias_holders,
        multi_class_unresolved_statements=panel.multi_class_unresolved,
        holders_absent_from_identifier_map=_holders_absent(identifier_map_parquet, full),
        unresolved_alias_rows=sum(
            1 for name in full["entity"].to_list() if str(name) in set(aliases.unresolved_holders)
        ),
    )
    return ReleasePanel(panel=panel, facts=facts, ledger=ledger)


def _concept_by_source_column(full: pl.DataFrame) -> dict[str, str]:
    """Map a vendor ``source_column`` to a concept path, preferring the general family.

    The bank/insurance families repeat the same column names (measured: ``Total Equity``,
    ``Total Assets``, ``Revenue`` and ``Preferred Equity`` exist in more than one family), and the
    missing table names only the column. The mapping-sheet concept is the general family's path;
    preferring it keeps a blank cell of a general company tied to the concept the recipes read.
    """
    out = {column: CONCEPT_PATH[name] for name, column in SOURCE_COLUMN.items()}
    for concept, column in sorted(
        {
            (str(concept), str(column))
            for concept, column in full.select("concept", "source_column").unique().iter_rows()
        }
    ):
        out.setdefault(column, concept)
    return out


def _recipe_family_frame(full: pl.DataFrame) -> pl.DataFrame:
    """The rows of every statement family whose column is a mapping-sheet concept (S3.1).

    The recipes read ONLY the general families (D59), but the panel must know the bank/insurance
    companies to exclude and count them, so their rows of the same columns are loaded too and
    carry their own family; :func:`classify_financial` does the rest.
    """
    return full.filter(pl.col("source_column").is_in(sorted(SOURCE_COLUMN.values())))


def _general_family_frame(frame: pl.DataFrame) -> pl.DataFrame:
    """The rows of the general ``income``/``balance`` families: the domain of the recipes (D59)."""
    return frame.filter(pl.col("source_family").is_in(["income", "balance"]))


def _counts_by(frame: pl.DataFrame, column: str) -> dict[str, int]:
    return {
        str(name): int(count)
        for name, count in frame.group_by(column).len().sort(column).iter_rows()
    }


def _holders_absent(identifier_map_parquet: Path | None, full: pl.DataFrame) -> tuple[str, ...]:
    if identifier_map_parquet is None or not identifier_map_parquet.is_file():
        return ()
    mapped = {
        _entity(int(value))
        for value in pl.read_parquet(str(identifier_map_parquet))["simfin_id"].to_list()
    }
    holders = {str(name) for name in full["entity"].unique().to_list()}
    return tuple(sorted(holders - mapped))


def _missing_from_frame(
    frame: pl.DataFrame, concept_by_column: Mapping[str, str]
) -> tuple[MissingCell, ...]:
    """The missing entries that can affect a recipe: its concepts' cells and the row-scope rows."""
    cells: list[MissingCell] = []
    for record in frame.iter_rows(named=True):
        column = record["source_column"]
        concept = None if column is None else concept_by_column.get(str(column))
        if column is not None and (concept is None or concept not in RECIPE_CONCEPT_SET):
            continue
        detail = str(record["detail"])
        if detail not in (MISSING_DETAIL_VENDOR_BLANK, MISSING_DETAIL_PUBLISH_BEFORE_PERIOD_END):
            continue
        report_date = record["report_date"]
        if report_date is None:
            raise Wp11Error(
                Wp11ErrorCode.RELEASE_MANIFEST_MISMATCH,
                f"a simfin_statement_missing entry has no report_date (simfin_id="
                f"{record['simfin_id']!r}, detail={detail!r})",
            )
        cells.append(
            MissingCell(
                holder=_entity(int(record["simfin_id"])),
                source_family=str(record["source_family"]),
                concept=concept,
                period_end=_as_date(report_date),
                reason=MissingReason(str(record["reason"])),
                detail=detail,
            )
        )
    return tuple(cells)


def _availability_ledger(
    full: pl.DataFrame, *, aliases: AliasResolution, industries: Mapping[str, int]
) -> tuple[AvailabilityRow, ...]:
    """One :class:`AvailabilityRow` per statement row (after alias resolution, D59-flagged)."""
    financial_entities = {
        entity
        for entity, industry in industries.items()
        if industry in BANK_INDUSTRY_IDS or industry in INSURER_INDUSTRY_IDS
    }
    family_financial = {
        _entity(int(simfin_id))
        for simfin_id, family in full.select("simfin_id", "source_family").unique().iter_rows()
        if str(family) in FINANCIAL_FAMILIES
    }
    financial = financial_entities | family_financial
    rows: list[AvailabilityRow] = []
    for record in full.iter_rows(named=True):
        holder = _entity(int(record["simfin_id"]))
        entity = aliases.kept_by_holder.get(holder, holder)
        rows.append(
            AvailabilityRow(
                entity=entity,
                is_financial=entity in financial,
                period_end=_as_date(record["period_end"]),
                available_at=_as_utc(record["available_at"]),
                publish_available_at=_as_utc(record["publish_available_at"]),
            )
        )
    return tuple(rows)
