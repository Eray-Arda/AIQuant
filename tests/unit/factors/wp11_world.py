"""The WP11 hand fixture world, loaded through the PRODUCTION panel loader (test-side entry point).

Not a test module. ``tests/fixtures/hand/wp11/`` declares 18 fictional companies
(``statements.csv``, ``bars.csv``, ``00_inputs.yaml``) with exact integer statement values, four
clocks per row and one missing entry. This module writes those inputs into the RELEASE SHAPE
(Parquet files named and columned like ``simfin_statement_version``,
``simfin_statement_missing``, ``simfin_identifier_map`` and ``simfin_company``) and then calls
``aiquant.factors.wp11_panel.load_release_panel``, exactly the entry point the real driver uses.

It also builds the :class:`~aiquant.pit.model.StatementVersion` rows of the same world so the
FROZEN WP7 join (``aiquant.pit.statement_versions.june_formation_join``) can be run over them
(``tests/integration/test_wp11_fixtures.py`` pins the WP11 cascade to it) and a
:class:`~aiquant.runs.real.ReleaseSet`-shaped header for the real driver.

Nothing here reads an expected value: the ``01``-``05`` YAMLs belong to the tests alone.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

import polars as pl
import yaml

from aiquant.factors.wp11_common import (
    CONCEPT_PATH,
    SOURCE_COLUMN,
    AvailabilityClock,
    CompanyPanel,
    DecisionContext,
    MissingCell,
    PanelCompany,
    PanelRow,
)
from aiquant.factors.wp11_panel import (
    AvailabilityRow,
    ReleasePanel,
    ReleasePanelFacts,
    load_release_panel,
)
from aiquant.pit.model import (
    FiscalPeriod,
    PublishedAtPrecision,
    StatementVersion,
    VintageStatus,
    period_key,
)
from aiquant.storage.reasons import MissingReason

FIXTURE_DIR: Final = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "wp11"
TABLE: Final = "simfin_statement_version"
#: The fixture's short concept names and their release concept paths.
SHORT_TO_PATH: Final = dict(CONCEPT_PATH)
PATH_TO_SHORT: Final = {path: name for name, path in CONCEPT_PATH.items()}
#: The statement columns the WP11 loader reads (the release carries more; the fixture writes these).
STATEMENT_COLUMNS: Final = (
    "row_id",
    "entity",
    "simfin_id",
    "ticker",
    "concept",
    "source_column",
    "source_family",
    "period",
    "period_start",
    "period_end",
    "period_start_basis",
    "fiscal_period_type",
    "version",
    "value",
    "units",
    "currency",
    "value_basis",
    "vintage_status",
    "publish_date",
    "published_at",
    "publish_available_at",
    "restated_date",
    "restated_available_at",
    "available_at",
    "availability_basis",
    "fiscal_year",
)
MISSING_COLUMNS: Final = (
    "scope",
    "source_family",
    "simfin_id",
    "ticker",
    "report_date",
    "source_column",
    "reason",
    "detail",
    "source_snapshot_id",
)
IDENTIFIER_COLUMNS: Final = (
    "security_id",
    "simfin_id",
    "ticker",
    "status",
    "exclusion_reason",
    "alias_group",
)
COMPANY_COLUMNS: Final = ("Ticker", "SimFinId", "IndustryId")


@dataclass(frozen=True)
class Decision:
    """One June decision of the fixture world."""

    id: str
    date: date
    instant: datetime
    y: int
    staleness_cutoff: date

    def context(self, *, clock: AvailabilityClock = AvailabilityClock.RESTATED) -> DecisionContext:
        return DecisionContext(
            decision_utc=self.instant,
            calendar_year=self.y - 1,
            comparison_year=self.y - 2,
            clock=clock,
        )


@dataclass(frozen=True)
class FixtureWorld:
    """The fixture world as the production loader returns it, plus the test-side mappings."""

    inputs: Mapping[str, Any]
    decisions: Mapping[str, Decision]
    release: ReleasePanel
    versions: tuple[StatementVersion, ...]
    release_dir: Path
    key_of: Mapping[str, str]
    entity_of: Mapping[str, str]
    holder_of: Mapping[str, str]

    @property
    def panel(self) -> CompanyPanel:
        return self.release.panel

    @property
    def ledger(self) -> tuple[AvailabilityRow, ...]:
        return self.release.ledger

    @property
    def facts(self) -> ReleasePanelFacts:
        return self.release.facts

    @property
    def general(self) -> tuple[str, ...]:
        """The general-family entity keys, ascending."""
        return tuple(sorted(self.key_of[entity] for entity in self._general_entities()))

    @property
    def financial(self) -> tuple[str, ...]:
        """The bank/insurer entity keys, ascending."""
        return tuple(sorted(self.key_of[entity] for entity in self._financial_entities()))

    def _general_entities(self) -> list[str]:
        return [c.entity for c in self.panel.general]

    def _financial_entities(self) -> list[str]:
        return [c.entity for c in self.panel.financial]

    def company(self, key: str) -> PanelCompany:
        """The panel company of a fixture key (``OP01``, ``ALKD``, ...)."""
        entity = self.entity_of[key]
        return next(c for c in self.panel.companies if c.entity == entity)

    def rows(self, key: str, concept: str) -> tuple[PanelRow, ...]:
        """The panel rows of a fixture key for one mapping-sheet concept name."""
        return self.company(key).rows_for(CONCEPT_PATH[concept])


def load_yaml(name: str) -> Mapping[str, Any]:
    """Read one fixture YAML (or the ``00_inputs.yaml`` inputs)."""
    loaded = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def statement_records(inputs: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """The fixture statement rows in the release's column shape (``concept`` = the concept path)."""
    rows: list[dict[str, Any]] = []
    tickers = {int(e["simfin_id"]): str(e["ticker"]) for e in inputs["entities"]}
    with (FIXTURE_DIR / "statements.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            simfin_id = int(row["simfin_id"])
            concept = SHORT_TO_PATH[row["concept"]]
            assert concept == row["concept_path"], f"concept path mismatch: {row['concept']}"
            assert row["source_column"] == SOURCE_COLUMN[row["concept"]], "source column mismatch"
            period_end = date.fromisoformat(row["period_end"])
            rows.append(
                {
                    "row_id": f"{row['source_family']}|{simfin_id}|{period_end.isoformat()}|"
                    f"{row['source_column']}",
                    "entity": f"simfin:{simfin_id}",
                    "simfin_id": simfin_id,
                    "ticker": tickers[simfin_id],
                    "concept": concept,
                    "source_column": row["source_column"],
                    "source_family": row["source_family"],
                    "period": period_key(
                        FiscalPeriod("FY", date.fromisoformat(row["period_start"]), period_end)
                    ),
                    "period_start": date.fromisoformat(row["period_start"]),
                    "period_end": period_end,
                    "period_start_basis": row["period_start_basis"],
                    "fiscal_period_type": row["fiscal_period_type"],
                    "version": int(row["version"]),
                    "value": int(row["value"]),
                    "units": row["units"],
                    "currency": row["currency"],
                    "value_basis": row["value_basis"],
                    "vintage_status": row["vintage_status"],
                    "publish_date": date.fromisoformat(row["publish_date"]),
                    "published_at": _instant(row["published_at"]),
                    "publish_available_at": _instant(row["publish_available_at"]),
                    "restated_date": _optional_date(row["restated_date"]),
                    "restated_available_at": (
                        None
                        if not row["restated_available_at"]
                        else _instant(row["restated_available_at"])
                    ),
                    "available_at": _instant(row["available_at"]),
                    "availability_basis": row["availability_basis"],
                    "fiscal_year": int(row["fiscal_year"]),
                }
            )
    return tuple(rows)


def inputs_key(inputs: Mapping[str, Any], simfin_id: int) -> str:
    """The fixture key of a ``simfin_id`` (``OP01``, ...)."""
    for entity in inputs["entities"]:
        if int(entity["simfin_id"]) == simfin_id:
            return str(entity["key"])
    raise KeyError(simfin_id)


def missing_records(inputs: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """The fixture's ``simfin_statement_missing`` rows (release column shape)."""
    tickers = {int(e["simfin_id"]): str(e["ticker"]) for e in inputs["entities"]}
    return tuple(
        {
            "scope": "cell",
            "source_family": entry["source_family"],
            "simfin_id": int(entry["simfin_id"]),
            "ticker": tickers[int(entry["simfin_id"])],
            "report_date": date.fromisoformat(entry["period_end"]),
            "source_column": SOURCE_COLUMN[entry["concept"]],
            "reason": entry["reason"],
            "detail": entry["detail"],
            "source_snapshot_id": "fixture",
        }
        for entry in inputs["missing_entries"]
    )


def identifier_records(inputs: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """The fixture's identifier map in the release's column shape (D44 MINOR-1 groups).

    The fixture declares the group from the alias member's side only (``alias_of``); the release
    carries the group label on BOTH members of a group, so the kept member receives the same label
    here (measured on the real map: 22 groups of exactly two labelled rows).
    """
    out: list[dict[str, Any]] = []
    kept_labels: dict[int, str] = {}
    for entry in inputs["identifier_map"]:
        alias_of = entry["alias_of"]
        if alias_of is not None:
            kept_labels[int(alias_of)] = f"simfin:{int(alias_of)}"
    for entry in inputs["identifier_map"]:
        simfin_id = int(entry["simfin_id"])
        alias_of = entry["alias_of"]
        group = f"simfin:{int(alias_of)}" if alias_of is not None else kept_labels.get(simfin_id)
        out.append(
            {
                "security_id": f"simfin:{simfin_id}",
                "simfin_id": simfin_id,
                "ticker": str(entry["ticker"]),
                "status": "included" if entry["included"] else "excluded",
                "exclusion_reason": entry["exclusion_reason"],
                "alias_group": group,
            }
        )
    return tuple(out)


def company_records(inputs: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """The fixture's ``simfin_company`` rows (the SimFin IndustryId of D59)."""
    return tuple(
        {
            "Ticker": str(entry["ticker"]),
            "SimFinId": int(entry["simfin_id"]),
            "IndustryId": entry["simfin_industry_id"],
        }
        for entry in inputs["entities"]
    )


def write_release(
    directory: Path, inputs: Mapping[str, Any]
) -> tuple[Path, tuple[dict[str, Any], ...]]:
    """Write the fixture world as release-shaped Parquet files; returns the directory and rows."""
    directory.mkdir(parents=True, exist_ok=True)
    statements = statement_records(inputs)
    pl.DataFrame(list(statements), schema=_statement_schema()).write_parquet(
        directory / f"{TABLE}.parquet"
    )
    pl.DataFrame(list(missing_records(inputs)), schema=_missing_schema()).write_parquet(
        directory / "simfin_statement_missing.parquet"
    )
    pl.DataFrame(list(identifier_records(inputs)), schema=_identifier_schema()).write_parquet(
        directory / "simfin_identifier_map.parquet"
    )
    pl.DataFrame(list(company_records(inputs)), schema=_company_schema()).write_parquet(
        directory / "simfin_company.parquet"
    )
    return directory, statements


def _statement_schema() -> dict[str, Any]:
    return {
        "row_id": pl.Utf8,
        "entity": pl.Utf8,
        "simfin_id": pl.Int64,
        "ticker": pl.Utf8,
        "concept": pl.Utf8,
        "source_column": pl.Utf8,
        "source_family": pl.Utf8,
        "period": pl.Utf8,
        "period_start": pl.Date,
        "period_end": pl.Date,
        "period_start_basis": pl.Utf8,
        "fiscal_period_type": pl.Utf8,
        "version": pl.Int64,
        "value": pl.Int64,
        "units": pl.Utf8,
        "currency": pl.Utf8,
        "value_basis": pl.Utf8,
        "vintage_status": pl.Utf8,
        "publish_date": pl.Date,
        "published_at": pl.Datetime("us", "UTC"),
        "publish_available_at": pl.Datetime("us", "UTC"),
        "restated_date": pl.Date,
        "restated_available_at": pl.Datetime("us", "UTC"),
        "available_at": pl.Datetime("us", "UTC"),
        "availability_basis": pl.Utf8,
        "fiscal_year": pl.Int64,
    }


def _missing_schema() -> dict[str, Any]:
    return {
        "scope": pl.Utf8,
        "source_family": pl.Utf8,
        "simfin_id": pl.Int64,
        "ticker": pl.Utf8,
        "report_date": pl.Date,
        "source_column": pl.Utf8,
        "reason": pl.Utf8,
        "detail": pl.Utf8,
        "source_snapshot_id": pl.Utf8,
    }


def _identifier_schema() -> dict[str, Any]:
    return {
        "security_id": pl.Utf8,
        "simfin_id": pl.Int64,
        "ticker": pl.Utf8,
        "status": pl.Utf8,
        "exclusion_reason": pl.Utf8,
        "alias_group": pl.Utf8,
    }


def _company_schema() -> dict[str, Any]:
    return {"Ticker": pl.Utf8, "SimFinId": pl.Int64, "IndustryId": pl.Int64}


def _instant(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _event_time(period_end: date) -> datetime:
    """The information event of a row: the close of its fiscal period's last day (UTC)."""
    return datetime.combine(period_end, time(21, 0), tzinfo=UTC)


def statement_versions(rows: Sequence[Mapping[str, Any]]) -> tuple[StatementVersion, ...]:
    """The frozen WP7 :class:`StatementVersion` rows of the fixture world.

    ``form`` and ``accession`` are null with reason ``unknown`` (the fixture declares neither, P10)
    and ``published_at_precision`` is ``date`` (P2: New York midnight of a date-only filing).
    """
    return tuple(
        StatementVersion(
            row_id=str(row["row_id"]),
            entity=str(row["entity"]),
            concept=str(row["concept"]),
            period=str(row["period"]),
            version=int(row["version"]),
            value=Decimal(int(row["value"])),
            units=str(row["units"]),
            form=None,
            accession=None,
            fiscal_period=FiscalPeriod(
                "FY", _as_date(row["period_start"]), _as_date(row["period_end"])
            ),
            vintage_status=VintageStatus(str(row["vintage_status"])),
            event_time=_event_time(_as_date(row["period_end"])),
            published_at=_as_datetime(row["published_at"]),
            published_at_precision=PublishedAtPrecision.DATE,
            available_at=_as_datetime(row["available_at"]),
            ingested_at=_as_datetime(row["available_at"]),
            form_missing_reason=MissingReason.UNKNOWN,
            accession_missing_reason=MissingReason.UNKNOWN,
        )
        for row in rows
    )


def _optional_date(value: object) -> date | None:
    return None if not value else date.fromisoformat(str(value))


def _as_date(value: object) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _as_datetime(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    return _instant(str(value))


def decisions_of(inputs: Mapping[str, Any]) -> dict[str, Decision]:
    """The fixture's June decisions, keyed by ``D1``/``D2``."""
    out: dict[str, Decision] = {}
    for entry in inputs["decisions"]:
        out[str(entry["id"])] = Decision(
            id=str(entry["id"]),
            date=date.fromisoformat(entry["decision_date"]),
            instant=_instant(entry["decision_instant"]),
            y=int(entry["y"]),
            staleness_cutoff=date.fromisoformat(entry["staleness_cutoff"]),
        )
    return out


def build_world(directory: Path) -> FixtureWorld:
    """Load ``tests/fixtures/hand/wp11/`` through the production panel loader."""
    inputs = load_yaml("00_inputs.yaml")
    release_dir, rows = write_release(directory, inputs)
    release = load_release_panel(
        statement_parquet=release_dir / f"{TABLE}.parquet",
        missing_parquet=release_dir / "simfin_statement_missing.parquet",
        identifier_map_parquet=release_dir / "simfin_identifier_map.parquet",
        company_parquet=release_dir / "simfin_company.parquet",
    )
    key_of = {
        company.entity: inputs_key(inputs, int(company.entity.split(":", 1)[1]))
        for company in release.panel.companies
    }
    entity_of = {key: entity for entity, key in key_of.items()}
    holder_of = {key: company.statements_holder for key, company in _companies(release, key_of)}
    return FixtureWorld(
        inputs=inputs,
        decisions=decisions_of(inputs),
        release=release,
        versions=statement_versions(rows),
        release_dir=release_dir,
        key_of=key_of,
        entity_of=entity_of,
        holder_of=holder_of,
    )


def _companies(
    release: ReleasePanel, key_of: Mapping[str, str]
) -> Iterable[tuple[str, PanelCompany]]:
    for company in release.panel.companies:
        yield key_of[company.entity], company


def fraction_of(node: Mapping[str, Any]) -> Fraction:
    """The exact value of a fixture ``{fraction, decimal, decimal_is_exact}`` node."""
    return Fraction(str(node["fraction"]))


# ---------------------------------------------------------------- small synthetic worlds
def instant(text: str) -> datetime:
    """A UTC instant from ``YYYY-MM-DDTHH:MM:SSZ`` text."""
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def panel_row(
    entity: str,
    concept: str,
    period_end: str,
    value: int,
    available_at: str,
    *,
    period_start: str | None = None,
    period_start_basis: str = "nominal_12_months_not_from_vendor",
    publish_available_at: str | None = None,
    restated_available_at: str | None = None,
    availability_basis: str = "publish_date",
    version: int = 1,
    currency: str = "USD",
    units: str = "USD",
    source_family: str = "income",
    holder: str | None = None,
    vintage_status: VintageStatus = VintageStatus.RESTATED_UNKNOWN_VINTAGE,
) -> PanelRow:
    """One :class:`PanelRow` for the small unit-test worlds (clocks given as text)."""
    end = date.fromisoformat(period_end)
    start = (
        date.fromisoformat(period_start) if period_start else date(end.year - 1, end.month, end.day)
    )
    publish_availability = instant(publish_available_at or available_at)
    restated = None if restated_available_at is None else instant(restated_available_at)
    return PanelRow(
        row_id=f"{source_family}|{entity}|{period_end}|{concept}",
        entity=entity,
        holder=holder or entity,
        concept=concept,
        period_end=end,
        period_start=start,
        period_start_basis=period_start_basis,
        fiscal_period_type="FY",
        version=version,
        value=Fraction(value),
        units=units,
        currency=currency,
        source_family=source_family,
        published_at=instant(publish_available_at or available_at),
        publish_available_at=publish_availability,
        restated_available_at=restated,
        available_at=instant(available_at),
        availability_basis=availability_basis,
        vintage_status=vintage_status,
    )


def company(
    entity: str,
    rows: Sequence[PanelRow],
    *,
    missing: Sequence[MissingCell] = (),
    financial_class: str | None = None,
    financial_basis: tuple[str, ...] = (),
    holder: str | None = None,
) -> PanelCompany:
    """One :class:`PanelCompany` for the small unit-test worlds."""
    return PanelCompany(
        entity=entity,
        statements_holder=holder or (rows[0].holder if rows else entity),
        financial_class=financial_class,
        financial_basis=financial_basis,
        rows=tuple(rows),
        missing_cells=tuple(missing),
    )


def world_context(decision: str = "2025-06-30T20:00:00Z") -> DecisionContext:
    """A June decision context: ``calendar_year = y - 1``, ``comparison_year = y - 2`` (S5.1)."""
    moment = instant(decision)
    year = moment.year - 1
    return DecisionContext(decision_utc=moment, calendar_year=year, comparison_year=year - 1)


__all__ = [
    "FIXTURE_DIR",
    "Decision",
    "FixtureWorld",
    "build_world",
    "company",
    "decisions_of",
    "fraction_of",
    "instant",
    "load_yaml",
    "panel_row",
    "statement_records",
    "statement_versions",
    "world_context",
]
