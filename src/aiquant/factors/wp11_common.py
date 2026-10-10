"""WP11 accounting factors: frozen vocabulary, panel rows, the June selection and recipe results.

Guide basis: [G p.11] in full (the four diagnostics, the June formation procedure, the 18-month
staleness rule, the free-data boundary). Conventions: ``specs/wp11_conventions.md`` FROZEN by D97
(the PROPOSED register P11-1..14 resolved there) and ``specs/factor_mapping_sheet.csv``. Design:
``specs/wp11_design.md`` sections 2-4.

Everything here is exact (D53): a value is a :class:`~fractions.Fraction`, never a float; signals,
comparisons and counts are never rounded. Missing is never zero: a selection that cannot resolve
carries a ``[G p.7]`` reason code plus a detail from :data:`DETAIL_CODES` (WP7 P6 for the period
cascade; the missing-entry reason after a period is selected, S3.5/S8).

The June selection is the WP7 W03/W08 cascade ([G p.6, 11]) re-expressed on this module's
:class:`PanelRow` so that the same code can run the labelled publish-basis counterfactual
(D97/U11-3). ``tests/integration/test_wp11_fixtures.py`` pins it, per ``(entity, concept,
decision)``, against the FROZEN join :func:`aiquant.pit.statement_versions.june_formation_join` on
the restated basis, which is what the real-data driver uses for the primary panel.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from fractions import Fraction
from typing import Final

from aiquant.pit.model import MissingDetail, VintageStatus
from aiquant.pit.periods import is_stale
from aiquant.storage.reasons import MissingReason

__all__ = [
    "BANK_FAMILIES",
    "BANK_INDUSTRY_IDS",
    "CONCEPT_COST_OF_REVENUE",
    "CONCEPT_INTEREST_EXPENSE_NET",
    "CONCEPT_PATH",
    "CONCEPT_REVENUE",
    "CONCEPT_SELLING_GENERAL_ADMINISTRATIVE",
    "CONCEPT_TOTAL_ASSETS",
    "CONCEPT_TOTAL_EQUITY",
    "DETAIL_CODES",
    "EXCLUDE_FROM_PIT_CLAIM",
    "EXPLORATORY_VINTAGE_STATUS",
    "FINANCIAL_FAMILIES",
    "FREE_DATA_RESULT_STRINGS",
    "FUNDAMENTAL_DATA_STATUS",
    "GP_CONCEPTS",
    "GP_NEVER_LABEL",
    "GROSS_PROFITABILITY_LABEL",
    "INSURER_FAMILIES",
    "INSURER_INDUSTRY_IDS",
    "LIMITED_LABEL",
    "MAX_AGE_MONTHS",
    "MISSING_DETAIL_PUBLISH_BEFORE_PERIOD_END",
    "MISSING_DETAIL_VENDOR_BLANK",
    "OP_CONCEPTS",
    "OP_PROXY_LABEL",
    "SOURCE_COLUMN",
    "VALUE_CONCEPTS",
    "VALUE_REASON_CODE",
    "VALUE_REFUSAL_WORDING",
    "VALUE_UNRESOLVED_STATUS",
    "AvailabilityClock",
    "CompanyPanel",
    "ConceptSelection",
    "DecisionContext",
    "ExclusionCount",
    "MissingCell",
    "PanelCompany",
    "PanelRow",
    "RecipeCounts",
    "RecipeName",
    "RecipeResult",
    "RecipeStatus",
    "SelectionStatus",
    "Stage",
    "Wp11Error",
    "Wp11ErrorCode",
    "concept_family",
    "excluded_result",
    "exclusion_counts",
    "recipe_counts",
    "recipe_label",
    "select_concept",
]

# ------------------------------------------------------------------------------------- labels
#: How a recipe resolves one ``(company, concept, offset)``: the WP11 cascade
#: (:func:`select_concept`) or the FROZEN WP7 join's precomputed selections (the driver).
SelectFn = Callable[["PanelCompany", str, "DecisionContext", int | None], "ConceptSelection"]

#: D97/[G p.11]: the mandatory profitable-signal label ("Label OP proxy unless all source
#: definitions match"). No definition-match record exists, so every emission carries it.
OP_PROXY_LABEL: Final = "OP proxy"
#: [G p.11] optional gross profitability: a SEPARATE benchmark, never the OP-proxy label.
GROSS_PROFITABILITY_LABEL: Final = "gross_profitability_optional"
#: [G p.11]: the GP benchmark is never labelled the same signal as operating profitability.
GP_NEVER_LABEL: Final = "operating profitability"
#: E1/D39, ``labels.fundamental_data_status`` = LIMITED; carried by every WP11 record.
FUNDAMENTAL_DATA_STATUS: Final = "LIMITED"
LIMITED_LABEL: Final = "fundamental-panel evidence LIMITED"
#: [G p.11] free-data boundary: the two sealed result strings, exactly as written.
FREE_DATA_RESULT_STRINGS: Final = (
    "price-factor validation completed",
    "fundamental-panel evidence limited",
)
#: E3/D97: the value refusal (U11-4/U11-5). No real-data value ratio is ever emitted.
VALUE_UNRESOLVED_STATUS: Final = "UNRESOLVED"
VALUE_REASON_CODE: Final = "market_equity_unvalidated"
VALUE_REFUSAL_WORDING: Final = "UNRESOLVED / LIMITED — market equity unavailable (E3)"
#: E1/D39: every statement row of this release is an unverified-vintage row.
EXPLORATORY_VINTAGE_STATUS: Final = "restated_unknown_vintage"
EXCLUDE_FROM_PIT_CLAIM: Final = True
#: [G p.11]: "Set a maximum age of 18 months as a project staleness rule" (offset 1 only, D30).
MAX_AGE_MONTHS: Final = 18

# ------------------------------------------------------------------------------------- concepts
CONCEPT_REVENUE: Final = "simfin:income:Revenue"
CONCEPT_COST_OF_REVENUE: Final = "simfin:income:Cost of Revenue"
CONCEPT_SELLING_GENERAL_ADMINISTRATIVE: Final = "simfin:income:Selling, General & Administrative"
CONCEPT_INTEREST_EXPENSE_NET: Final = "simfin:income:Interest Expense, Net"
CONCEPT_TOTAL_EQUITY: Final = "simfin:balance:Total Equity"
CONCEPT_TOTAL_ASSETS: Final = "simfin:balance:Total Assets"

#: The four income lines plus the balance denominator, in the recipe's own order (S4.2).
OP_CONCEPTS: Final = (
    CONCEPT_REVENUE,
    CONCEPT_COST_OF_REVENUE,
    CONCEPT_SELLING_GENERAL_ADMINISTRATIVE,
    CONCEPT_INTEREST_EXPENSE_NET,
    CONCEPT_TOTAL_EQUITY,
)
#: The value numerator only (S4.1): positive common book equity.
VALUE_CONCEPTS: Final = (CONCEPT_TOTAL_EQUITY,)
#: [G p.11] optional benchmark: (Revenue - COGS) / total assets.
GP_CONCEPTS: Final = (CONCEPT_REVENUE, CONCEPT_COST_OF_REVENUE, CONCEPT_TOTAL_ASSETS)
#: Every concept of the mapping sheet, in the reporting order of the fixture and the WP11 report.
ALL_CONCEPTS: Final = (*OP_CONCEPTS, CONCEPT_TOTAL_ASSETS)

#: The vendor ``source_column`` of every mapping-sheet concept (``specs/factor_mapping_sheet.csv``).
SOURCE_COLUMN: Final[Mapping[str, str]] = {
    "revenue": "Revenue",
    "cost_of_revenue": "Cost of Revenue",
    "selling_general_administrative": "Selling, General & Administrative",
    "interest_expense_net": "Interest Expense, Net",
    "total_equity": "Total Equity",
    "total_assets": "Total Assets",
}

#: Short concept names of the mapping sheet, for reports and fixtures.
CONCEPT_PATH: Final[Mapping[str, str]] = {
    "revenue": CONCEPT_REVENUE,
    "cost_of_revenue": CONCEPT_COST_OF_REVENUE,
    "selling_general_administrative": CONCEPT_SELLING_GENERAL_ADMINISTRATIVE,
    "interest_expense_net": CONCEPT_INTEREST_EXPENSE_NET,
    "total_equity": CONCEPT_TOTAL_EQUITY,
    "total_assets": CONCEPT_TOTAL_ASSETS,
}
_SHORT_NAME: Final[Mapping[str, str]] = {path: name for name, path in CONCEPT_PATH.items()}

#: D59: SimFin industries Banks (104002) and Insurance (104004, 104005, 104006, 104013). Kept in
#: step with :mod:`aiquant.runs.real` by a drift test (this package never imports the runner).
BANK_INDUSTRY_IDS: Final = frozenset({104002})
INSURER_INDUSTRY_IDS: Final = frozenset({104004, 104005, 104006, 104013})
BANK_FAMILIES: Final = frozenset({"income-banks", "balance-banks"})
INSURER_FAMILIES: Final = frozenset({"income-insurance", "balance-insurance"})
FINANCIAL_FAMILIES: Final = BANK_FAMILIES | INSURER_FAMILIES

#: WP7 P6 detail vocabulary plus the WP11 codes frozen by D97/S8 (identical to the fixture
#: vocabulary of ``tests/fixtures/hand/wp11/verify_oracle.py``).
DETAIL_CODES: Final = frozenset(
    {
        MissingDetail.NO_VISIBLE_ROWS.value,
        MissingDetail.UNVERIFIED_VINTAGE_ONLY.value,
        MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR.value,
        MissingDetail.STALE_OVER_MAX_AGE.value,
        "PERIOD_MISMATCH_ACROSS_CONCEPTS",
        "NON_POSITIVE_BOOK_EQUITY",
        "NOT_COMPARABLE_FISCAL_DURATION",
        "NON_USD_CURRENCY",
        "vendor_blank",
        "publish_date_before_period_end",
        # Builder reading, escalated (the freeze names no code for an undefined denominator and
        # the mapping sheet says a non-positive Total Assets is "reported and counted, never
        # flipped"): a comparison period of exactly zero assets excludes the pair instead of
        # producing a number. Any other non-positive denominator is computed as reported.
        "ZERO_ASSET_DENOMINATOR",
    }
)
MISSING_DETAIL_VENDOR_BLANK: Final = "vendor_blank"
MISSING_DETAIL_PUBLISH_BEFORE_PERIOD_END: Final = "publish_date_before_period_end"


class Wp11ErrorCode(StrEnum):
    """Stable codes of the WP11 rejections; every failure is raised, never returned."""

    OP_PROXY_LABEL_REQUIRED = "OP_PROXY_LABEL_REQUIRED"
    VALUE_UNRESOLVED_E3 = "VALUE_UNRESOLVED_E3"
    RELEASE_MANIFEST_MISMATCH = "RELEASE_MANIFEST_MISMATCH"
    SPEC_STATUS_NOT_FROZEN = "SPEC_STATUS_NOT_FROZEN"
    PIT_CLAIM_REFUSED = "PIT_CLAIM_REFUSED"
    DUPLICATE_STATEMENT_ROW = "DUPLICATE_STATEMENT_ROW"
    INVALID_PANEL_ROW = "INVALID_PANEL_ROW"
    FINANCIAL_COMPANY_IN_RECIPE = "FINANCIAL_COMPANY_IN_RECIPE"
    SELECTION_ENGINE_DIVERGENCE = "SELECTION_ENGINE_DIVERGENCE"
    NOT_COMPARABLE_FISCAL_DURATION = "NOT_COMPARABLE_FISCAL_DURATION"


class Wp11Error(ValueError):
    """A WP11 input or invariant violation; ``code`` names the reason."""

    def __init__(self, code: Wp11ErrorCode, message: str) -> None:
        super().__init__(f"{code.value}: {message}")
        self.code = code


class RecipeName(StrEnum):
    """The four [G p.11] diagnostics (gross profitability is the labelled optional benchmark)."""

    VALUE = "value"
    OP_PROXY = "op_proxy"
    GROSS_PROFITABILITY_OPTIONAL = "gross_profitability_optional"
    INVESTMENT = "investment"


class RecipeStatus(StrEnum):
    """A recipe outcome: a signal is available, or the company is excluded (never a value)."""

    SELECTED = "selected"
    EXCLUDED = "excluded"


class SelectionStatus(StrEnum):
    """One ``(company, concept)`` selection at a decision."""

    SELECTED = "selected"
    MISSING = "missing"


class AvailabilityClock(StrEnum):
    """Which usability clock a selection reads (WP7 W03; D97/U11-3).

    :attr:`RESTATED` is the primary panel (``available_at``, the D44 MINOR-2 value in hand);
    :attr:`PUBLISH` is the labelled counterfactual (``publish_available_at``), never PIT evidence.
    """

    RESTATED = "available_at"
    PUBLISH = "publish_available_at"


class Stage(StrEnum):
    """Where a recipe exclusion arose (the vocabulary of the frozen hand fixtures)."""

    SELECTION = "selection"
    SELECTION_OFFSET1 = "selection_offset1"
    SELECTION_OFFSET2 = "selection_offset2"
    MISSING_INPUT = "missing_input"
    SAME_PERIOD_SCREEN = "same_period_screen"
    FILTER = "filter"
    TRANSITION_ENTITY_YEAR = "transition_entity_year"


def _require_utc(value: object, name: str) -> datetime:
    if not isinstance(value, datetime):
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW, f"{name} must be a datetime, got {value!r}"
        )
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW, f"{name} must be timezone-aware UTC, got {value!r}"
        )
    return value


def _require_text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise Wp11Error(Wp11ErrorCode.INVALID_PANEL_ROW, f"{name} must be a non-empty string")
    return value


@dataclass(frozen=True)
class PanelRow:
    """One exploratory-panel statement row (the release contract, WP7 W01 plus the D44 clocks).

    ``entity`` is the panel entity after the D44 MINOR-1 alias resolution ("simfin:<kept id>") and
    ``holder`` the statement entity that actually carries the row. The three clocks are kept
    separate: ``available_at`` (the D44 value in hand), ``publish_available_at`` (the labelled
    counterfactual) and ``restated_available_at``. Every row of this release is
    ``restated_unknown_vintage`` and enters the panel flagged ``exclude_from_PIT_claim`` (E1/D39).

    Raises:
        Wp11Error: an invalid row (empty text, naive clock, non-``Fraction`` value, D44 basis
            inconsistent with the clocks).
    """

    row_id: str
    entity: str
    holder: str
    concept: str
    period_end: date
    period_start: date
    period_start_basis: str
    fiscal_period_type: str
    version: int
    value: Fraction
    units: str
    currency: str
    source_family: str
    published_at: datetime
    publish_available_at: datetime
    restated_available_at: datetime | None
    available_at: datetime
    availability_basis: str
    vintage_status: VintageStatus

    def __post_init__(self) -> None:
        for name in (
            "row_id",
            "entity",
            "holder",
            "concept",
            "period_start_basis",
            "fiscal_period_type",
            "units",
            "currency",
            "source_family",
            "availability_basis",
        ):
            _require_text(getattr(self, name), name)
        if isinstance(self.version, bool) or not isinstance(self.version, int) or self.version < 1:
            raise Wp11Error(
                Wp11ErrorCode.INVALID_PANEL_ROW, f"version must be >= 1, {self.version!r}"
            )
        if not isinstance(self.value, Fraction):
            raise Wp11Error(
                Wp11ErrorCode.INVALID_PANEL_ROW,
                f"value must be an exact Fraction (D53), got {type(self.value).__name__}",
            )
        for name in ("period_start", "period_end"):
            day = getattr(self, name)
            if isinstance(day, datetime) or not isinstance(day, date):
                raise Wp11Error(Wp11ErrorCode.INVALID_PANEL_ROW, f"{name} must be a date")
        if self.period_start > self.period_end:
            raise Wp11Error(Wp11ErrorCode.INVALID_PANEL_ROW, "period_start after period_end")
        _require_utc(self.published_at, "published_at")
        _require_utc(self.publish_available_at, "publish_available_at")
        _require_utc(self.available_at, "available_at")
        if self.restated_available_at is not None:
            _require_utc(self.restated_available_at, "restated_available_at")
        if not isinstance(self.vintage_status, VintageStatus):
            raise Wp11Error(
                Wp11ErrorCode.INVALID_PANEL_ROW,
                f"vintage_status must be a VintageStatus, got {self.vintage_status!r}",
            )
        self._check_availability_basis()

    def _check_availability_basis(self) -> None:
        """D44 MINOR-2: ``available_at`` is the basis it names, at or after the publish clock."""
        if self.availability_basis == "publish_date":
            if self.available_at != self.publish_available_at:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW,
                    f"row {self.row_id!r}: publish_date basis but available_at "
                    f"{self.available_at.isoformat()} is not publish_available_at",
                )
            return
        if self.availability_basis == "restated_date":
            restated = self.restated_available_at
            if restated is None or self.available_at != restated:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW,
                    f"row {self.row_id!r}: restated_date basis but available_at "
                    f"{self.available_at.isoformat()} is not the restated availability",
                )
            if self.available_at < self.publish_available_at:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW,
                    f"row {self.row_id!r}: restated availability earlier than the publish "
                    "availability",
                )
            return
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW,
            f"row {self.row_id!r}: unknown availability_basis {self.availability_basis!r}",
        )

    @property
    def exclude_from_pit_claim(self) -> bool:
        """E1/D39: every exploratory-panel row is flagged; nothing here certifies a PIT claim."""
        return EXCLUDE_FROM_PIT_CLAIM

    @property
    def family(self) -> str:
        """The source family (``income``/``balance`` and the excluded bank/insurance families)."""
        return self.source_family

    def usability(self, clock: AvailabilityClock) -> datetime:
        """The instant from which this row is usable under ``clock`` (WP7 W03 step 1)."""
        if clock is AvailabilityClock.RESTATED:
            return self.available_at
        return self.publish_available_at

    @property
    def is_financial(self) -> bool:
        """D59: a row of a bank/insurance statement family."""
        return self.source_family in FINANCIAL_FAMILIES


@dataclass(frozen=True)
class MissingCell:
    """A ``simfin_statement_missing`` entry: a blank vendor cell or a rejected row (S3.5/S8).

    ``concept`` is ``None`` for a row-scope entry (the whole row was rejected at build, e.g.
    ``publish_date_before_period_end``); it then applies to every concept of ``source_family``.
    """

    holder: str
    source_family: str
    concept: str | None
    period_end: date
    reason: MissingReason
    detail: str

    def __post_init__(self) -> None:
        _require_text(self.holder, "holder")
        _require_text(self.source_family, "source_family")
        if self.concept is not None:
            _require_text(self.concept, "concept")
        if isinstance(self.period_end, datetime) or not isinstance(self.period_end, date):
            raise Wp11Error(Wp11ErrorCode.INVALID_PANEL_ROW, "period_end must be a date")
        if not isinstance(self.reason, MissingReason):
            raise Wp11Error(
                Wp11ErrorCode.INVALID_PANEL_ROW,
                f"reason must be a MissingReason, got {self.reason!r}",
            )
        if self.detail not in DETAIL_CODES:
            raise Wp11Error(
                Wp11ErrorCode.INVALID_PANEL_ROW, f"detail {self.detail!r} outside the vocabulary"
            )

    def covers(self, concept: str) -> bool:
        """True if this entry speaks about ``concept`` (exact, or row-scope within its family)."""
        if self.concept is not None:
            return self.concept == concept
        return concept_family(concept) == self.source_family


def concept_family(concept: str) -> str:
    """The vendor family of a concept path (``simfin:income:Revenue`` -> ``income``)."""
    parts = concept.split(":")
    if len(parts) < 3 or parts[0] != "simfin":
        raise Wp11Error(Wp11ErrorCode.INVALID_PANEL_ROW, f"concept path {concept!r} is malformed")
    return parts[1]


@dataclass(frozen=True)
class PanelCompany:
    """One company of the exploratory panel: its entities, rows, missing cells and D59 class."""

    entity: str
    statements_holder: str
    financial_class: str | None
    financial_basis: tuple[str, ...]
    rows: tuple[PanelRow, ...]
    missing_cells: tuple[MissingCell, ...]

    def __post_init__(self) -> None:
        _require_text(self.entity, "entity")
        _require_text(self.statements_holder, "statements_holder")
        if self.financial_class not in (None, "bank", "insurer"):
            raise Wp11Error(
                Wp11ErrorCode.INVALID_PANEL_ROW,
                f"financial_class must be None, 'bank' or 'insurer', got {self.financial_class!r}",
            )

    @property
    def is_financial(self) -> bool:
        """D59: excluded from every accounting recipe, kept in the price-only diagnostics."""
        return self.financial_class is not None

    @property
    def exclusion_code(self) -> str | None:
        """``financial_statement_meaning_bank``/``_insurer`` (D59); ``None`` when general."""
        if self.financial_class is None:
            return None
        return f"financial_statement_meaning_{self.financial_class}"

    def rows_for(self, concept: str) -> tuple[PanelRow, ...]:
        """The company's rows for one concept, in ``(period_end, version)`` order."""
        return tuple(sorted((r for r in self.rows if r.concept == concept), key=_row_order))

    def missing_for(self, concept: str, period_end: date) -> MissingCell | None:
        """The missing entry covering ``(concept, period_end)``, if any (S3.5, WP7 W08).

        An exact per-concept entry wins over a row-scope entry of the same family.
        """
        exact = [
            m for m in self.missing_cells if m.concept == concept and m.period_end == period_end
        ]
        if exact:
            return sorted(exact, key=lambda m: (m.reason.value, m.detail))[0]
        row_scope = [
            m
            for m in self.missing_cells
            if m.concept is None
            and m.period_end == period_end
            and m.source_family == concept_family(concept)
        ]
        if row_scope:
            return sorted(row_scope, key=lambda m: (m.reason.value, m.detail))[0]
        return None


def _row_order(row: PanelRow) -> tuple[date, int]:
    return (row.period_end, row.version)


@dataclass(frozen=True)
class CompanyPanel:
    """The exploratory accounting panel (WP7 W04) and the counts of what never entered it."""

    companies: tuple[PanelCompany, ...]
    unresolved_alias_holders: tuple[str, ...] = ()
    multi_class_unresolved: tuple[str, ...] = ()

    @property
    def general(self) -> tuple[PanelCompany, ...]:
        """The general-industrial companies: the per-recipe denominator (S9, D59)."""
        return tuple(c for c in self.companies if not c.is_financial)

    @property
    def financial(self) -> tuple[PanelCompany, ...]:
        """The bank/insurance companies: excluded from the recipes, counted (D59)."""
        return tuple(c for c in self.companies if c.is_financial)

    def financial_counts(self) -> Mapping[str, int]:
        """Per-class counts of the financial companies (``bank``/``insurer``)."""
        counts = {"bank": 0, "insurer": 0}
        for company in self.companies:
            financial_class = company.financial_class
            if financial_class is not None:
                counts[financial_class] += 1
        return counts


@dataclass(frozen=True)
class DecisionContext:
    """The frozen parameters of one June decision (M01, [G p.11]; S2/S5)."""

    decision_utc: datetime
    calendar_year: int
    comparison_year: int
    max_age_months: int = MAX_AGE_MONTHS
    clock: AvailabilityClock = AvailabilityClock.RESTATED

    def __post_init__(self) -> None:
        _require_utc(self.decision_utc, "decision_utc")
        if self.calendar_year != self.comparison_year + 1:
            raise Wp11Error(
                Wp11ErrorCode.INVALID_PANEL_ROW,
                f"the comparison year must be the formation year minus one, got "
                f"{self.comparison_year!r} then {self.calendar_year!r}",
            )

    @property
    def is_publish_counterfactual(self) -> bool:
        """D97/U11-3: the publish-basis run is a labelled sensitivity, never PIT evidence."""
        return self.clock is AvailabilityClock.PUBLISH


@dataclass(frozen=True)
class ConceptSelection:
    """One ``(company, concept)`` resolution at a decision (WP7 W07 shape, WP11 vocabulary)."""

    entity: str
    concept: str
    status: SelectionStatus
    period_end: date | None
    period_start: date | None
    period_start_basis: str | None
    value: Fraction | None
    units: str | None
    currency: str | None
    reason_code: MissingReason | None
    detail: str | None
    availability_basis: str | None
    visible_periods: tuple[date, ...]
    latest_annual_period: date | None
    calendar_year: int

    def __post_init__(self) -> None:
        _require_text(self.entity, "entity")
        _require_text(self.concept, "concept")
        if self.status is SelectionStatus.SELECTED:
            if self.period_end is None or self.value is None:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW,
                    "a selected concept carries a period and a value",
                )
            if self.reason_code is not None or self.detail is not None:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW, "a selected concept carries no reason code"
                )
        else:
            if self.period_end is not None or self.value is not None:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW,
                    "a missing concept carries no value (never zero)",
                )
            if not isinstance(self.reason_code, MissingReason) or self.detail not in DETAIL_CODES:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW,
                    "a missing concept carries a [G p.7] reason code and a known detail",
                )

    @property
    def short_name(self) -> str:
        """The mapping-sheet concept name (``revenue``, ``total_equity``, ...)."""
        return _SHORT_NAME.get(self.concept, self.concept)


def select_concept(
    company: PanelCompany,
    concept: str,
    context: DecisionContext,
    offset: int | None = None,
) -> ConceptSelection:
    """The WP7 W03/W08 cascade for one ``(company, concept)`` at ``context`` ([G p.6, 11]).

    Steps: (1) rows usable by ``context.decision_utc`` under ``context.clock``; (2) the latest
    version per period (duplicates are a defect); (3) the latest annual period whose
    ``year(period_end)`` is the required calendar year, then the 18-month staleness test when an
    ``max_age_months`` applies; (4) no candidate: ``NO_VISIBLE_ROWS``, else
    ``STALE_OVER_MAX_AGE``, else ``NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR``. There is never a
    fallback to an earlier fiscal year (D29).

    Args:
        company: the panel company holding the rows.
        concept: the concept path to resolve.
        context: the decision and its frozen parameters.
        offset: ``2`` for the investment comparison period (``context.comparison_year``, no age
            rule, D30); ``1`` or ``None`` for the formation period (``context.calendar_year``).
    """
    if offset not in (None, 1, 2):
        raise Wp11Error(Wp11ErrorCode.INVALID_PANEL_ROW, f"offset must be 1 or 2, got {offset!r}")
    year = context.comparison_year if offset == 2 else context.calendar_year
    max_age = None if offset == 2 else context.max_age_months
    visible = [
        r
        for r in _latest_versions(company.rows_for(concept))
        if r.usability(context.clock) <= context.decision_utc
    ]
    visible_periods = tuple(r.period_end for r in visible)
    annual = [r for r in visible if r.fiscal_period_type == "FY"]
    latest_annual = max((r.period_end for r in annual), default=None)

    def missing(detail: str) -> ConceptSelection:
        return ConceptSelection(
            entity=company.entity,
            concept=concept,
            status=SelectionStatus.MISSING,
            period_end=None,
            period_start=None,
            period_start_basis=None,
            value=None,
            units=None,
            currency=None,
            reason_code=MissingReason.UNKNOWN,
            detail=detail,
            availability_basis=None,
            visible_periods=visible_periods,
            latest_annual_period=latest_annual,
            calendar_year=year,
        )

    in_year = [r for r in annual if r.period_end.year == year]
    if in_year:
        chosen = max(in_year, key=_row_order)
        if max_age is not None and is_stale(chosen.period_end, context.decision_utc, max_age):
            return missing(MissingDetail.STALE_OVER_MAX_AGE.value)
        return ConceptSelection(
            entity=company.entity,
            concept=concept,
            status=SelectionStatus.SELECTED,
            period_end=chosen.period_end,
            period_start=chosen.period_start,
            period_start_basis=chosen.period_start_basis,
            value=chosen.value,
            units=chosen.units,
            currency=chosen.currency,
            reason_code=None,
            detail=None,
            availability_basis=chosen.availability_basis,
            visible_periods=visible_periods,
            latest_annual_period=latest_annual,
            calendar_year=year,
        )
    if not visible:
        return missing(MissingDetail.NO_VISIBLE_ROWS.value)
    if (
        max_age is not None
        and latest_annual is not None
        and is_stale(latest_annual, context.decision_utc, max_age)
    ):
        return missing(MissingDetail.STALE_OVER_MAX_AGE.value)
    return missing(MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR.value)


def _latest_versions(rows: Sequence[PanelRow]) -> tuple[PanelRow, ...]:
    """The latest version per period (WP7 W03 step 2); a duplicate version is a defect (P5)."""
    by_period: dict[date, dict[int, PanelRow]] = {}
    for row in rows:
        versions = by_period.setdefault(row.period_end, {})
        if row.version in versions:
            raise Wp11Error(
                Wp11ErrorCode.DUPLICATE_STATEMENT_ROW,
                f"{row.entity!r}/{row.concept!r}/{row.period_end.isoformat()}: two rows with "
                f"version {row.version}",
            )
        versions[row.version] = row
    return tuple(versions[max(versions)] for _, versions in sorted(by_period.items()))


# ------------------------------------------------------------------------------------- results
def recipe_label(recipe: RecipeName) -> str | None:
    """The frozen label of a recipe ([G p.11]; D97/P11-4).

    The OP proxy must carry ``"OP proxy"`` (no definition-match record exists); the optional gross
    profitability benchmark carries its own label; the value leg and asset growth are unlabelled.
    """
    if recipe is RecipeName.OP_PROXY:
        return OP_PROXY_LABEL
    if recipe is RecipeName.GROSS_PROFITABILITY_OPTIONAL:
        return GROSS_PROFITABILITY_LABEL
    if recipe is RecipeName.INVESTMENT:
        return RecipeName.INVESTMENT.value
    return None


@dataclass(frozen=True)
class RecipeResult:
    """One company's outcome for one recipe at one decision (S4; every field frozen by D97).

    An excluded company carries NO signal field ([G p.11] "Exclude missing required inputs";
    SCHEMA.md section 5). ``components`` holds the exact inputs the signal was built from, in
    recipe order, so a reviewer can re-derive it without the vendor row (report values are the
    company's own statement values and are never published for real data).

    Raises:
        Wp11Error: an inconsistent record, or a label violation (``OP_PROXY_LABEL_REQUIRED``).
    """

    entity: str
    recipe: RecipeName
    status: RecipeStatus
    label: str | None
    period_end: date | None
    signal: Fraction | None
    reason_code: MissingReason | None
    detail: str | None
    stage: Stage | None
    missing_concept: str | None
    components: tuple[tuple[str, Fraction], ...] = ()
    per_concept: tuple[ConceptSelection, ...] = ()
    transition_entity_years: tuple[int, ...] = ()
    flagged_for_review: bool = False
    limited_label: str = LIMITED_LABEL
    exclude_from_pit_claim: bool = EXCLUDE_FROM_PIT_CLAIM

    def __post_init__(self) -> None:
        _require_text(self.entity, "entity")
        self._check_label()
        if self.limited_label != LIMITED_LABEL or self.exclude_from_pit_claim is not True:
            raise Wp11Error(
                Wp11ErrorCode.PIT_CLAIM_REFUSED,
                "every WP11 result carries the LIMITED label and exclude_from_PIT_claim = true "
                "(E1/D39); the exploratory panel never certifies a PIT factor",
            )
        if self.status is RecipeStatus.SELECTED:
            if self.period_end is None:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW, "a selected recipe carries its fiscal period"
                )
            if self.recipe is RecipeName.VALUE and self.signal is not None:
                raise Wp11Error(
                    Wp11ErrorCode.VALUE_UNRESOLVED_E3,
                    f"{self.entity!r}: no real-data value ratio may be emitted under E3 "
                    "(D97/U11-4; publish the numerator leg only)",
                )
            if self.recipe is not RecipeName.VALUE and self.signal is None:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW,
                    "a selected recipe carries an exact signal (D53)",
                )
            if self.reason_code is not None or self.detail is not None:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW, "a selected recipe carries no reason code"
                )
        else:
            if self.signal is not None:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW,
                    "an excluded company carries no signal field (missing is never zero)",
                )
            if self.reason_code is None or self.detail not in DETAIL_CODES or self.stage is None:
                raise Wp11Error(
                    Wp11ErrorCode.INVALID_PANEL_ROW,
                    "an exclusion carries a reason code, a known detail and a stage",
                )

    def _check_label(self) -> None:
        expected = recipe_label(self.recipe)
        if self.recipe is RecipeName.OP_PROXY and self.label != OP_PROXY_LABEL:
            raise Wp11Error(
                Wp11ErrorCode.OP_PROXY_LABEL_REQUIRED,
                f"{self.entity!r}: every serialized OP-proxy result must carry "
                f"{OP_PROXY_LABEL!r}, got {self.label!r} ([G p.11]; D97/P11-4)",
            )
        if self.recipe is RecipeName.GROSS_PROFITABILITY_OPTIONAL and self.label in (
            OP_PROXY_LABEL,
            GP_NEVER_LABEL,
        ):
            raise Wp11Error(
                Wp11ErrorCode.OP_PROXY_LABEL_REQUIRED,
                f"{self.entity!r}: the optional gross-profitability benchmark is never labelled "
                f"{self.label!r} ([G p.11])",
            )
        if self.label != expected and self.label is not None:
            raise Wp11Error(
                Wp11ErrorCode.OP_PROXY_LABEL_REQUIRED,
                f"{self.entity!r}: recipe {self.recipe.value!r} carries label {self.label!r}, "
                f"expected {expected!r}",
            )

    @property
    def serialized_label(self) -> str | None:
        """The label of the serialized record; re-checked here (never silently absent)."""
        self._check_label()
        return self.label

    @property
    def component_map(self) -> Mapping[str, Fraction]:
        """``components`` as a mapping."""
        return dict(self.components)


def concept_failure(
    company: PanelCompany,
    selection: ConceptSelection,
    resolved: Sequence[ConceptSelection],
) -> tuple[MissingReason, str, Stage]:
    """The reason, detail and stage of one UNRESOLVED concept of a recipe (S3.5, S5.5).

    The WP7 W08 cascade of the concept runs first; when it fails, an entry of
    ``simfin_statement_missing`` for that concept at the period the OTHER concepts of the recipe
    resolved to (the first of ``resolved``, in recipe order) decides: the vendor's cell was blank
    (``unknown``/``vendor_blank``) or its row was rejected at build
    (``schema_error``/``publish_date_before_period_end``). Both are exclusions with a reason code,
    never a zero.

    Raises:
        Wp11Error: the concept carries neither a missing entry nor a cascade reason (a defect).
    """
    period = next((s.period_end for s in resolved if s.period_end is not None), None)
    if period is not None:
        cell = company.missing_for(selection.concept, period)
        if cell is not None:
            return cell.reason, cell.detail, Stage.MISSING_INPUT
    if selection.reason_code is None or selection.detail is None:
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW,
            f"{company.entity!r}/{selection.concept!r}: unresolved selection without a reason",
        )
    return selection.reason_code, selection.detail, Stage.SELECTION


def excluded_result(
    entity: str,
    recipe: RecipeName,
    *,
    reason_code: MissingReason,
    detail: str,
    stage: Stage,
    missing_concept: str | None = None,
    period_end: date | None = None,
    components: tuple[tuple[str, Fraction], ...] = (),
    per_concept: tuple[ConceptSelection, ...] = (),
    transition_entity_years: tuple[int, ...] = (),
    flagged_for_review: bool = False,
) -> RecipeResult:
    """The single constructor of an exclusion record: never a value, always an attribution.

    ``[G p.11]`` "Exclude missing required inputs"; S8: every exclusion carries a ``[G p.7]``
    reason code, the WP7/ WP11 detail of the cause and the stage where it arose. No signal field
    exists on an exclusion record, so nothing can be read as a zero.
    """
    return RecipeResult(
        entity=entity,
        recipe=recipe,
        status=RecipeStatus.EXCLUDED,
        label=recipe_label(recipe),
        period_end=period_end,
        signal=None,
        reason_code=reason_code,
        detail=detail,
        stage=stage,
        missing_concept=missing_concept,
        components=components,
        per_concept=per_concept,
        transition_entity_years=transition_entity_years,
        flagged_for_review=flagged_for_review,
    )


@dataclass(frozen=True)
class ExclusionCount:
    """One ``(reason_code, detail, stage)`` bucket of an exclusion table."""

    reason_code: str
    detail: str
    stage: str
    count: int


def exclusion_counts(results: Iterable[RecipeResult]) -> tuple[ExclusionCount, ...]:
    """The exclusion table of a recipe, ordered by ``(reason_code, detail, stage)``."""
    # The fixture's order: sorted ascending by the (reason_code, detail, stage) tuple.
    buckets: dict[tuple[str, str, str], int] = {}
    for result in results:
        if result.status is not RecipeStatus.EXCLUDED:
            continue
        if result.reason_code is None or result.detail is None or result.stage is None:
            raise Wp11Error(
                Wp11ErrorCode.INVALID_PANEL_ROW, f"{result.entity!r}: exclusion without a reason"
            )
        key = (result.reason_code.value, result.detail, result.stage.value)
        buckets[key] = buckets.get(key, 0) + 1
    return tuple(
        ExclusionCount(reason_code=a, detail=b, stage=c, count=n)
        for (a, b, c), n in sorted(buckets.items())
    )


@dataclass(frozen=True)
class RecipeCounts:
    """The published per-decision counts of one recipe (P11-14; [G p.9] D59 U10).

    ``fraction_excluded`` is ``excluded_count / panel_count`` (the fixture's stated basis: the
    general-family companies after the D59 exclusion; SCHEMA.md UNRESOLVED 3).
    """

    recipe: RecipeName
    panel_count: int
    eligible_count: int
    excluded_count: int
    fraction_excluded: Fraction
    exclusions: tuple[ExclusionCount, ...]
    publish_basis_eligible_count: int | None = None

    def __post_init__(self) -> None:
        if self.eligible_count + self.excluded_count != self.panel_count:
            raise Wp11Error(
                Wp11ErrorCode.INVALID_PANEL_ROW,
                f"{self.recipe.value}: eligible {self.eligible_count} + excluded "
                f"{self.excluded_count} != panel {self.panel_count}",
            )


def recipe_counts(
    recipe: RecipeName,
    results: Sequence[RecipeResult],
    panel_count: int,
    *,
    publish_basis_eligible_count: int | None = None,
) -> RecipeCounts:
    """Count one recipe's results over the panel (the denominator is ``panel_count``)."""
    ours = [r for r in results if r.recipe is recipe]
    if len(ours) != panel_count:
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW,
            f"{recipe.value}: {len(ours)} results for a panel of {panel_count} companies",
        )
    eligible = sum(1 for r in ours if r.status is RecipeStatus.SELECTED)
    excluded = len(ours) - eligible
    return RecipeCounts(
        recipe=recipe,
        panel_count=panel_count,
        eligible_count=eligible,
        excluded_count=excluded,
        fraction_excluded=Fraction(excluded, panel_count) if panel_count else Fraction(0),
        exclusions=exclusion_counts(ours),
        publish_basis_eligible_count=publish_basis_eligible_count,
    )
