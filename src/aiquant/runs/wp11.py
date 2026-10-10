"""WP11 real-data accounting panel (stage 3): counts, exclusions and the E3 refusal ONLY.

``python -m aiquant.runs.wp11`` (``make wp11-factors``) loads the FROZEN calibration spec (D66;
``FROZEN_v2`` after D79/D81, U11-8), resolves the exact release ids and verifies the file digests
(D35), builds the exploratory accounting panel (``aiquant.factors.wp11_panel``), runs the four
[G p.11] diagnostics at every June decision the release supports and writes

* ``reports/wp11/accounting_factors.json`` and ``.md`` (committed aggregates): per decision the
  per-recipe counts (numerator-computable companies, exclusions by reason, the fraction excluded
  over the panel), the value refusal line with the D97 wording, the two sealed [G p.11] result
  strings, the availability numbers, the report-only extreme listing, and a header with the release
  ids, their SHA-256 digests, the spec SHA-256 and the code commit.

No return, no spread and no performance number is computed or written ([G p.10] discipline; the
runner phase-1 pattern). No vendor statement value is published: counts, the panel's own derived
signals of the review list, and identifiers already published by the WP4/WP8 reports.

The PRIMARY selection is the FROZEN WP7 join (``aiquant.pit.statement_versions.june_formation_join``
with ``Panel.EXPLORATORY``) at both offsets; the labelled publish-basis counterfactual (D97/U11-3)
and the per-decision equivalence check use the WP11 cascade of
:mod:`aiquant.factors.wp11_common`, which ``tests/integration/test_wp11_fixtures.py`` pins to that
join on the hand fixture world and :func:`equivalence_report` re-checks on the real release.

Run it twice: the printed SHA-256 of the report files must not change (determinism). A failed run
writes nothing. Nothing here touches the network, ``.env`` or a secret.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from aiquant.calendar import nyse
from aiquant.equity.calibration import (
    DEFAULT_SPEC_PATH,
    CalibrationSpec,
    load_frozen_calibration_spec,
)
from aiquant.factors.investment import (
    DIRECTION_RULE,
    ExtremePair,
    duration_check,
    investment_direction,
    investment_result,
    non_positive_asset_pairs,
    review_extremes,
    transition_entity_years,
)
from aiquant.factors.profitability import (
    gross_profitability_result,
    op_proxy_result,
)
from aiquant.factors.value import book_equity_result, value_refusal
from aiquant.factors.wp11_common import (
    CONCEPT_TOTAL_ASSETS,
    EXPLORATORY_VINTAGE_STATUS,
    FREE_DATA_RESULT_STRINGS,
    FUNDAMENTAL_DATA_STATUS,
    GP_CONCEPTS,
    GP_NEVER_LABEL,
    GROSS_PROFITABILITY_LABEL,
    LIMITED_LABEL,
    MAX_AGE_MONTHS,
    OP_CONCEPTS,
    OP_PROXY_LABEL,
    VALUE_CONCEPTS,
    AvailabilityClock,
    CompanyPanel,
    ConceptSelection,
    DecisionContext,
    PanelCompany,
    PanelRow,
    RecipeCounts,
    RecipeName,
    RecipeResult,
    SelectFn,
    SelectionStatus,
    Wp11Error,
    Wp11ErrorCode,
    recipe_counts,
    select_concept,
)
from aiquant.factors.wp11_panel import (
    ReleasePanel,
    availability_counts,
    load_release_panel,
    require_frozen_spec_status,
    visible_period_ends_by_entity,
)
from aiquant.pit.model import JoinStatus, Panel
from aiquant.pit.periods import staleness_cutoff
from aiquant.pit.snapshots import ReleaseSource
from aiquant.pit.statement_versions import JoinResult, Query, june_formation_join
from aiquant.registry.sqlite_events import Registry
from aiquant.runs.numbers import decimal_text, fraction_text
from aiquant.runs.provenance import code_commit, source_digest
from aiquant.runs.real import ReleaseSet, resolve_releases
from aiquant.runs.report import canonical_json, sha256_bytes, write_atomic

__all__ = [
    "DEFAULT_NORMALIZED_ROOT",
    "DEFAULT_OUT_DIR",
    "DEFAULT_REGISTRY",
    "DEFAULT_WP8_REPORT",
    "JSON_NAME",
    "MD_NAME",
    "REPORT_SCHEMA",
    "build_report",
    "decision_context",
    "june_decisions",
    "main",
    "render_markdown",
    "write_outputs",
]

DEFAULT_NORMALIZED_ROOT: Final = Path("data/normalized")
DEFAULT_REGISTRY: Final = Path("data/registry.sqlite")
DEFAULT_OUT_DIR: Final = Path("reports/wp11")
DEFAULT_WP8_REPORT: Final = Path("reports/wp8/universe_counts.json")
REPORT_SCHEMA: Final = "wp11_accounting_factors_v1"
JSON_NAME: Final = "accounting_factors.json"
MD_NAME: Final = "accounting_factors.md"
_LIMITATIONS: Final = (
    "fundamental-panel evidence LIMITED (E1): every statement row of this release is "
    "restated_unknown_vintage and every selected row carries exclude_from_PIT_claim = true; these "
    "results are not a point-in-time fundamental-factor reconstruction and no PIT claim may be "
    "made from them.",
    "E3: historical market equity is UNRESOLVED, so the value recipe emits NO ratio. Only the "
    "numerator leg (positive common book equity and its fiscal period) is counted; December market "
    "equity is neither read nor multiplied by a share count (close x shares is never computed).",
    "Common book equity is the general-family Total Equity used as-is: the vendor's general "
    "balance sheet carries no Preferred Equity line, so preferred capital, if present, is not "
    "separable and is not deducted (D97).",
    "The restated-availability basis is the primary panel; the publish-basis column is a LABELLED "
    "counterfactual (never PIT evidence) and is never merged with the primary counts (D97/U11-3).",
    "The 18-month staleness rule is implemented for the offset-1 period; at a June decision a "
    "period ending in y-1 cannot reach it (S5.3). Offset 2 carries no age rule (D30).",
    "Expenses are normalized with normalized_expense = -value, so a positive vendor Interest "
    "Expense, Net (net interest income) is ADDED by the subtraction (U11-2, D97).",
    "The fiscal-duration comparison of asset growth is report-only: the vendor period_start is "
    "nominal on every release row, so the check can only fail on off-calendar/transition shapes "
    "(U11-6, D97). Transition entity-years are excluded from asset growth with "
    "NOT_COMPARABLE_FISCAL_DURATION and flagged for review (U11-7).",
    "No winsorization, no clipping and no outlier threshold: the largest |growth| pairs are listed "
    "for review with their original values and any future threshold must be a preregistered "
    "controller decision (P11-12, U11-6).",
    "Banks and insurers (D59) are excluded from every accounting recipe and counted; the SimFin "
    "industry id behind that flag is a CURRENT company attribute (D65), while the bank/insurance "
    "statement families are read from the company's own rows.",
    "The WP6 filing sample cannot support the vendor mappings of accounting rows it did not fetch "
    "(U11-9), and the consolidation basis of the vendor statements is unverified (U11-1).",
    "The decisions are every June decision whose formation year y-1 has an annual period in this "
    "release (the release's own period_end span); 2026 is a data-availability artefact of the "
    "release window (S11.8).",
)


def _say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


# ------------------------------------------------------------------------------------- decisions
def june_decisions(years: Sequence[int]) -> tuple[date, ...]:
    """The last NYSE session of June for every year whose June month lies in the pinned calendar."""
    out: list[date] = []
    for year in sorted(set(years)):
        try:
            out.append(nyse.last_session_of_month(year, 6))
        except nyse.CalendarBoundsError:
            continue
    return tuple(out)


def decision_context(
    decision_date: date, *, clock: AvailabilityClock = AvailabilityClock.RESTATED
) -> DecisionContext:
    """The frozen parameters of the June decision whose session is ``decision_date`` (M01, S5)."""
    instant = nyse.session_close_utc(decision_date)
    year = decision_date.year
    return DecisionContext(
        decision_utc=instant,
        calendar_year=year - 1,
        comparison_year=year - 2,
        max_age_months=MAX_AGE_MONTHS,
        clock=clock,
    )


def decision_years(panel: ReleasePanel) -> tuple[int, ...]:
    """The June decision years the release supports: ``min(period_end) + 1 .. max(period_end) + 1``.

    A June decision of year ``y`` asks for the annual period ending in ``y - 1`` ([G p.11]), so the
    decision years are the release's own period-end years shifted by one on BOTH ends: a period
    ending in ``E`` supports exactly one June decision, that of ``E + 1``. The release's span is the
    only scope statement made here, so no threshold is invented; a year outside the pinned NYSE
    calendar is skipped by the calendar itself.
    """
    years = sorted({row.period_end.year for row in panel.ledger})
    if not years:
        return ()
    return tuple(range(years[0] + 1, years[-1] + 2))


# ----------------------------------------------------------------------------------- selections
def panel_query_plan(panel: CompanyPanel) -> tuple[tuple[PanelCompany, str, int], ...]:
    """Every ``(company, concept, offset)`` the recipes of the general panel ask for."""
    plan: list[tuple[PanelCompany, str, int]] = []
    for company in panel.general:
        plan.extend((company, concept, 1) for concept in OP_CONCEPTS)
        plan.append((company, CONCEPT_TOTAL_ASSETS, 1))
        plan.append((company, CONCEPT_TOTAL_ASSETS, 2))
    return tuple(plan)


def _row_index(panel: CompanyPanel) -> dict[tuple[str, str, date], PanelRow]:
    index: dict[tuple[str, str, date], PanelRow] = {}
    for company in panel.companies:
        for row in company.rows:
            index[(row.holder, row.concept, row.period_end)] = row
    return index


def concept_selection_from_join(
    result: JoinResult,
    *,
    entity: str,
    holder: str,
    row_index: Mapping[tuple[str, str, date], PanelRow],
    calendar_year: int,
) -> ConceptSelection:
    """Adapt one frozen WP7 join record to the WP11 :class:`ConceptSelection` contract.

    Raises:
        Wp11Error: the record is ``rejected`` (fail visibly, WP7 P9), or its value differs from the
            panel row it must correspond to (the release is then not the one the panel was built
            from).
    """
    if result.status is JoinStatus.REJECTED:
        code = "" if result.error_code is None else f"{result.error_code.value}: "
        raise Wp11Error(
            Wp11ErrorCode.RELEASE_MANIFEST_MISMATCH,
            f"{entity!r}/{result.concept!r}: the WP7 join rejected the query ({code}"
            f"{result.message})",
        )
    if result.status is JoinStatus.MISSING:
        if result.reason_code is None or result.detail is None:  # pragma: no cover
            # unreachable: a missing JoinResult always carries a reason code and a detail
            raise Wp11Error(
                Wp11ErrorCode.INVALID_PANEL_ROW,
                f"{entity!r}/{result.concept!r}: a missing join record without a reason",
            )
        return ConceptSelection(
            entity=entity,
            concept=result.concept,
            status=SelectionStatus.MISSING,
            period_end=None,
            period_start=None,
            period_start_basis=None,
            value=None,
            units=None,
            currency=None,
            reason_code=result.reason_code,
            detail=result.detail.value,
            availability_basis=None,
            visible_periods=(),
            latest_annual_period=None,
            calendar_year=calendar_year,
        )
    if result.period is None or result.value is None:  # pragma: no cover
        # unreachable: a selected JoinResult always carries its period and its value
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW,
            f"{entity!r}/{result.concept!r}: a selected join record without a period or a value",
        )
    period_end = date.fromisoformat(result.period.split(":", 1)[1])
    row = row_index[(holder, result.concept, period_end)]
    if Fraction(result.value) != row.value:
        raise Wp11Error(
            Wp11ErrorCode.RELEASE_MANIFEST_MISMATCH,
            f"{entity!r}/{result.concept!r}/{period_end.isoformat()}: the join value "
            f"{result.value} differs from the panel row {row.value}",
        )
    return ConceptSelection(
        entity=entity,
        concept=result.concept,
        status=SelectionStatus.SELECTED,
        period_end=period_end,
        period_start=row.period_start,
        period_start_basis=row.period_start_basis,
        value=row.value,
        units=row.units,
        currency=row.currency,
        reason_code=None,
        detail=None,
        availability_basis=row.availability_basis,
        visible_periods=(),
        latest_annual_period=None,
        calendar_year=calendar_year,
    )


def join_selections(
    source: ReleaseSource,
    context: DecisionContext,
    plan: Sequence[tuple[PanelCompany, str, int]],
    row_index: Mapping[tuple[str, str, date], PanelRow],
) -> dict[tuple[str, str, int], ConceptSelection]:
    """The FROZEN WP7 join's selection for every entry of ``plan`` (one join call per offset)."""
    out: dict[tuple[str, str, int], ConceptSelection] = {}
    for offset in sorted({entry[2] for entry in plan}):
        entries = [entry for entry in plan if entry[2] == offset]
        queries = [Query(company.statements_holder, concept) for company, concept, _ in entries]
        results = june_formation_join(
            source,
            context.decision_utc,
            offset=offset,
            queries=queries,
            panel=Panel.EXPLORATORY,
        )
        for (company, concept, _), result in zip(entries, results, strict=True):
            out[(company.entity, concept, offset)] = concept_selection_from_join(
                result,
                entity=company.entity,
                holder=company.statements_holder,
                row_index=row_index,
                calendar_year=context.comparison_year if offset == 2 else context.calendar_year,
            )
    return out


def selection_selector(selections: Mapping[tuple[str, str, int], ConceptSelection]) -> SelectFn:
    """A recipe selector backed by precomputed selections (the frozen join's or the cascade's)."""

    def select(
        company: PanelCompany, concept: str, context: DecisionContext, offset: int | None = None
    ) -> ConceptSelection:
        del context
        key = (company.entity, concept, 1 if offset is None else offset)
        if key not in selections:
            raise Wp11Error(
                Wp11ErrorCode.INVALID_PANEL_ROW,
                f"{company.entity!r}/{concept!r}/offset {key[2]}: the query plan missed it",
            )
        return selections[key]

    return select


def cascade_selections(
    plan: Sequence[tuple[PanelCompany, str, int]], context: DecisionContext
) -> dict[tuple[str, str, int], ConceptSelection]:
    """The WP11 cascade for every entry of ``plan``: the labelled counterfactual and the check."""
    return {
        (company.entity, concept, offset): select_concept(company, concept, context, offset)
        for company, concept, offset in plan
    }


def equivalence_report(
    plan: Sequence[tuple[PanelCompany, str, int]],
    joined: Mapping[tuple[str, str, int], ConceptSelection],
    cascaded: Mapping[tuple[str, str, int], ConceptSelection],
) -> dict[str, Any]:
    """Compare the frozen join's restated-basis selections with the WP11 cascade, per query.

    The cascade drives the labelled publish-basis counterfactual; this check keeps it honest on the
    real release (the fixture integration test pins the same equality on the hand fixture world).
    A divergence is a defect, never a rounding difference: the run is refused.

    Raises:
        Wp11Error: any ``(company, concept, offset)`` disagrees on status, period, value, reason or
            detail.
    """
    mismatches: list[str] = []
    compared = 0
    for company, concept, offset in plan:
        if offset == 2:
            continue
        key = (company.entity, concept, offset)
        theirs = joined[key]
        ours = cascaded[key]
        compared += 1
        if (
            ours.status is not theirs.status
            or ours.period_end != theirs.period_end
            or ours.value != theirs.value
            or ours.reason_code != theirs.reason_code
            or ours.detail != theirs.detail
        ):
            mismatches.append(
                f"{company.entity}/{concept}/offset {offset}: join "
                f"{theirs.status.value}/{theirs.period_end}/{theirs.detail} vs cascade "
                f"{ours.status.value}/{ours.period_end}/{ours.detail}"
            )
    if mismatches:
        raise Wp11Error(
            Wp11ErrorCode.SELECTION_ENGINE_DIVERGENCE,
            f"{len(mismatches)} of {compared} restated-basis selections differ between the frozen "
            f"WP7 join and the WP11 cascade: {mismatches[:5]}",
        )
    return {"queries_compared": compared, "mismatches": 0, "status": "matched"}


# ------------------------------------------------------------------------------------- recipes
def recipe_results(
    company: PanelCompany,
    context: DecisionContext,
    selections: Mapping[tuple[str, str, int], ConceptSelection],
    *,
    transition_years: tuple[int, ...],
) -> tuple[RecipeResult, ...]:
    """The four [G p.11] diagnostics of one general company at one decision."""
    select = selection_selector(selections)
    return (
        book_equity_result(company, context, select=select),
        op_proxy_result(company, context, select=select),
        gross_profitability_result(company, context, select=select),
        investment_result(company, context, transition_years=transition_years, select=select),
    )


def transition_years_for(
    ends: Mapping[str, tuple[date, ...]], company: PanelCompany, context: DecisionContext
) -> tuple[int, ...]:
    """The transition entity-years of one company at one decision (D97/U11-7)."""
    return transition_entity_years(
        ends.get(company.entity, ()),
        calendar_years=(context.calendar_year, context.comparison_year),
    )


def decision_report(
    source: ReleaseSource,
    panel: ReleasePanel,
    context: DecisionContext,
    *,
    row_index: Mapping[tuple[str, str, date], PanelRow],
    wp8_report: Path,
    release: ReleaseSet,
) -> dict[str, Any]:
    """Every published number of one June decision (counts, exclusions and the refusal only)."""
    plan = panel_query_plan(panel.panel)
    joined = join_selections(source, context, plan, row_index)
    cascaded = cascade_selections(plan, context)
    equivalence = equivalence_report(plan, joined, cascaded)
    publish_context = replace(context, clock=AvailabilityClock.PUBLISH)
    cascade_publish = cascade_selections(plan, publish_context)
    ends_primary = visible_period_ends_by_entity(panel.ledger, context)
    ends_publish = visible_period_ends_by_entity(panel.ledger, publish_context)

    results: list[RecipeResult] = []
    publish_results: list[RecipeResult] = []
    for company in panel.panel.general:
        results.extend(
            recipe_results(
                company,
                context,
                joined,
                transition_years=transition_years_for(ends_primary, company, context),
            )
        )
        publish_results.extend(
            recipe_results(
                company,
                publish_context,
                cascade_publish,
                transition_years=transition_years_for(ends_publish, company, publish_context),
            )
        )
    panel_count = len(panel.panel.general)
    recipes: dict[str, Any] = {}
    for recipe in RecipeName:
        publish_eligible = sum(
            1
            for result in publish_results
            if result.recipe is recipe and result.status.value == "selected"
        )
        recipes[recipe.value] = _counts_json(
            recipe_counts(
                recipe, results, panel_count, publish_basis_eligible_count=publish_eligible
            )
        )
    investment_results = [r for r in results if r.recipe is RecipeName.INVESTMENT]
    direction = investment_direction(investment_results)
    availability = availability_counts(panel.ledger, context)
    refusal = value_refusal()
    return {
        "decision_date": context.decision_utc.date().isoformat(),
        "decision_instant": context.decision_utc.isoformat().replace("+00:00", "Z"),
        "y": context.calendar_year + 1,
        "formation_year": context.calendar_year,
        "comparison_year": context.comparison_year,
        "staleness_cutoff": staleness_cutoff(
            context.decision_utc, context.max_age_months
        ).isoformat(),
        "panel_count": panel_count,
        "financial_companies": dict(panel.panel.financial_counts()),
        "availability": {
            "entities_with_formation_period_available": (
                availability.entities_with_formation_period_available
            ),
            "entities_with_formation_period_available_all_families": (
                availability.entities_with_formation_period_available_all_families
            ),
            "original_publish_available_after_decision": (
                availability.original_publish_available_after_decision
            ),
            "restated_available_after_decision": availability.restated_available_after_decision,
        },
        "recipes": recipes,
        "value": _refusal_json(refusal),
        "investment_review": {
            "direction_rule": direction.rule,
            "direction_matches_the_frozen_sign": direction.rule == DIRECTION_RULE,
            "ranked_companies": len(direction.ascending),
            # report-only ranking (P11-12/U11-6): EVERY pair, no cap and no threshold
            "review_extremes": [
                _extreme_json(pair) for pair in review_extremes(investment_results)
            ],
            "non_positive_asset_pairs": list(non_positive_asset_pairs(investment_results)),
            "durations": _duration_summary(investment_results),
        },
        "equivalence_join_vs_cascade": equivalence,
        "price_only_universe_context": _wp8_context(
            wp8_report, release, context.decision_utc.date()
        ),
    }


def _refusal_json(refusal: Any) -> dict[str, Any]:
    return {
        "status": refusal.status,
        "reason_code": refusal.reason_code,
        "refusal_wording": refusal.refusal_wording,
        "limited_label": refusal.limited_label,
        "ratio_emitted": refusal.ratio_emitted,
        "numerator_leg_only": refusal.numerator_leg_only,
        "unblocking": refusal.unblocking,
    }


def _number_json(value: Fraction) -> dict[str, Any]:
    text, exact = decimal_text(value)
    return {"fraction": fraction_text(value), "decimal": text, "decimal_is_exact": exact}


def _counts_json(counts: RecipeCounts) -> dict[str, Any]:
    return {
        "eligible_count": counts.eligible_count,
        "excluded_count": counts.excluded_count,
        "panel_count": counts.panel_count,
        "fraction_excluded": _number_json(counts.fraction_excluded),
        "publish_basis_counterfactual_eligible_count": counts.publish_basis_eligible_count,
        "exclusions_by_reason": [
            {
                "reason_code": bucket.reason_code,
                "detail": bucket.detail,
                "stage": bucket.stage,
                "count": bucket.count,
            }
            for bucket in counts.exclusions
        ],
    }


def _extreme_json(pair: ExtremePair) -> dict[str, Any]:
    return {
        "entity": pair.entity,
        "label": pair.label,
        "abs_growth": _number_json(pair.abs_growth),
        "transition_entity_years": list(pair.transition_entity_years),
    }


def _duration_summary(results: Sequence[RecipeResult]) -> dict[str, Any]:
    """The report-only duration table summary (U11-6): counts, never a threshold."""
    differences: dict[int, int] = {}
    pairs = 0
    for result in results:
        if result.status.value != "selected":
            continue
        check = duration_check(result.per_concept[0], result.per_concept[1])
        if check is None:  # pragma: no cover - a selected pair always carries its period starts
            continue
        pairs += 1
        differences[check.duration_months_difference] = (
            differences.get(check.duration_months_difference, 0) + 1
        )
    return {
        "pairs_with_both_periods": pairs,
        "duration_difference_months_counts": {
            str(key): value for key, value in sorted(differences.items())
        },
        "exclusion_from_the_comparison_itself": False,
        "period_start_basis": "nominal_12_months_not_from_vendor on every release row",
        "note": "report-only (D97/U11-6): the vendor period_start is nominal, so the comparison "
        "cannot exclude a pair; the transition entity-year rule does (U11-7).",
    }


def _wp8_context(wp8_path: Path, release: ReleaseSet, decision_date: date) -> dict[str, Any]:
    """The WP8 gate's U/N of the decision month, or why it is not comparable (never guessed)."""
    if not wp8_path.is_file():
        return {"status": "unavailable", "reason": "no WP8 report found"}
    report = json.loads(wp8_path.read_text("utf-8"))
    inputs = report.get("inputs", {})
    if inputs.get("release_simfin_statement_version") != release.release_ids.get(
        "simfin_statement_version"
    ):
        return {
            "status": "not_comparable",
            "reason": "the WP8 report was produced from another statement release (U11-10)",
        }
    month = next(
        (
            m
            for m in report.get("months", [])
            if m.get("decision_date") == decision_date.isoformat()
        ),
        None,
    )
    if month is None:
        return {"status": "unavailable", "reason": "the WP8 report has no such month"}
    return {
        "status": "matched",
        "wp8_report_sha256": hashlib.sha256(wp8_path.read_bytes()).hexdigest(),
        "U_base_universe_count": month["U_base_universe_count"],
        "N_post_screen_count": month["N_post_screen_count"],
        "financial_flags_in_N": month.get("financial_flags_in_N"),
        "financial_flags_in_U": month.get("financial_flags_in_U"),
    }


# -------------------------------------------------------------------------------------- report
def _inputs_json(
    panel: ReleasePanel, spec: CalibrationSpec, release: ReleaseSet, commit: str
) -> dict[str, Any]:
    facts = panel.facts
    return {
        "release_version": release.version,
        "release_ids": dict(sorted(release.release_ids.items())),
        "release_file_sha256": dict(sorted(release.sha256.items())),
        "release_input_snapshot_ids": {
            table: list(ids) for table, ids in sorted(release.input_snapshot_ids.items())
        },
        "run_manifest_data_version": release.run_manifest_data_version,
        "calibration_spec": {
            "path": DEFAULT_SPEC_PATH.as_posix(),
            "status": spec.value("metadata.status"),
            "sha256": spec.sha256,
        },
        "code_commit": commit,
        "code_source_sha256": source_digest(Path(__file__).resolve().parents[1]),
        "statement_rows": facts.statement_rows,
        "recipe_rows": facts.recipe_rows,
        "statement_entities": facts.statement_entities,
        "panel_companies": facts.panel_companies,
        "general_companies": facts.general_companies,
        "financial_companies": dict(sorted(facts.financial_companies.items())),
        "vintage_status_counts": dict(sorted(facts.vintage_status_counts.items())),
        "availability_basis_counts": dict(sorted(facts.availability_basis_counts.items())),
        "source_family_counts": dict(sorted(facts.source_family_counts.items())),
        "recipe_concept_rows": dict(sorted(facts.recipe_concept_rows.items())),
        "recipe_concepts_missing": list(facts.recipe_concepts_missing),
        "alias_holders_attributed": facts.alias_holders_attributed,
        "unresolved_alias_holders": list(facts.unresolved_alias_holders),
        "unresolved_alias_rows": facts.unresolved_alias_rows,
        "multi_class_unresolved_statements": len(facts.multi_class_unresolved_statements),
        "holders_absent_from_identifier_map": len(facts.holders_absent_from_identifier_map),
    }


def _parameters_json() -> dict[str, Any]:
    """The frozen parameters the run applies, with their source (no invented number)."""
    return {
        "formation_month": 6,
        "holding_months": "july_to_june",
        "fiscal_period_rule": "latest_eligible_annual_period_ending_in_year_y_minus_1",
        "max_age_months": MAX_AGE_MONTHS,
        "offset2_max_age_months": None,
        "missing_required_accounting_input": "exclude_never_substitute_zero",
        "sign_normalization": "normalized_expense = -value (COGS, SG&A, Interest Expense, Net)",
        "op_proxy_label": OP_PROXY_LABEL,
        "gross_profitability_label": GROSS_PROFITABILITY_LABEL,
        "gross_profitability_never_labelled": GP_NEVER_LABEL,
        "value_concepts": list(VALUE_CONCEPTS),
        "op_proxy_concepts": list(OP_CONCEPTS),
        "gross_profitability_concepts": list(GP_CONCEPTS),
        "investment_sign": "long_low_growth_short_high_growth",
        "winsorization": "none",
        "source": "[G p.11] in full; specs/wp11_conventions.md (FROZEN, D97); "
        "specs/factor_mapping_sheet.csv",
    }


def build_report(
    panel: ReleasePanel,
    spec: CalibrationSpec,
    release: ReleaseSet,
    commit: str,
    *,
    registry: Registry,
    normalized_root: Path,
    wp8_report: Path,
    years: Sequence[int] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """The whole committed report: header, panel facts, per-decision counts, labels, limitations.

    Args:
        panel: the loaded exploratory panel.
        spec: the FROZEN calibration spec (its ``metadata.status`` is required to be frozen).
        release: the resolved, digest-verified release set.
        commit: the code commit string of the run.
        registry: the WP1 registry holding the release (the frozen join reads through it).
        normalized_root: the normalized-zone root of the release.
        wp8_report: the committed WP8 report, used for the price-only context (never as an input).
        years: the June decision years to run; ``None`` derives them from the release's period-end
            span (:func:`decision_years`).
        progress: an optional progress sink (the CLI prints; tests stay silent).
    """
    require_frozen_spec_status(spec.value("metadata.status"))
    say = progress or (lambda _line: None)
    source = ReleaseSource(
        registry, release.release_ids["simfin_statement_version"], normalized_root
    )
    row_index = _row_index(panel.panel)
    decision_year_list = tuple(years) if years is not None else decision_years(panel)
    decisions: list[dict[str, Any]] = []
    for decision_date in june_decisions(decision_year_list):
        context = decision_context(decision_date)
        decisions.append(
            decision_report(
                source,
                panel,
                context,
                row_index=row_index,
                wp8_report=wp8_report,
                release=release,
            )
        )
        say(
            f"  {decision_date.isoformat()}: panel {decisions[-1]['panel_count']} companies, "
            f"op_proxy {decisions[-1]['recipes'][RecipeName.OP_PROXY.value]['eligible_count']}"
        )
    return {
        "schema": REPORT_SCHEMA,
        "scope": "WP11 stage 3: value, profitability and investment on the exploratory accounting "
        "panel; counts and exclusions only, no return and no performance number ([G p.10, 11])",
        "labels": {
            "fundamental_data_status": FUNDAMENTAL_DATA_STATUS,
            "accounting_evidence_label": LIMITED_LABEL,
            "free_data_boundary_result_strings": list(FREE_DATA_RESULT_STRINGS),
            "free_data_boundary_note": "[G p.11] spells the second string with a lowercase "
            "'limited'; the frozen spec label is uppercase LIMITED. Both appear exactly where they "
            "belong and neither replaces the other (D97/S5.2): 'price-factor validation completed' "
            "is the price-factor (WP9/WP10) result, 'fundamental-panel evidence limited' is the "
            "accounting result of this panel.",
            "exploratory_panel_vintage_status": EXPLORATORY_VINTAGE_STATUS,
            "exclude_from_PIT_claim": True,
            "op_proxy_label": OP_PROXY_LABEL,
            "pit_claim_refused": True,
        },
        "value_refusal": _refusal_json(value_refusal()),
        "inputs": _inputs_json(panel, spec, release, commit),
        "parameters": _parameters_json(),
        "decisions": decisions,
        "limitations": list(_LIMITATIONS),
    }


_MD_COLUMNS: Final = (
    "decision",
    "panel",
    "value_leg",
    "op_proxy",
    "gross_profitability_optional",
    "investment",
)


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render the report as Markdown (the committed human-readable aggregate)."""
    inputs = report["inputs"]
    release_id = inputs["release_ids"].get("simfin_statement_version", "(not recorded)")
    release_digest = inputs["release_file_sha256"].get("simfin_statement_version", "(not recorded)")
    lines = [
        "# WP11 accounting factors (value / profitability / investment) on the exploratory panel",
        "",
        f"- schema: `{report['schema']}`",
        f"- release: `{release_id}` (statement sha256 `{release_digest}`)",
        f"- calibration spec: `{inputs['calibration_spec']['sha256']}` "
        f"({inputs['calibration_spec']['status']})",
        f"- code commit: `{inputs['code_commit']}` "
        f"(source sha256 `{inputs['code_source_sha256']}`)",
        f"- panel: {inputs['general_companies']} general companies, "
        f"{inputs['statement_rows']} statement rows; decisions: {len(report['decisions'])}",
        "",
        "**fundamental-panel evidence LIMITED (E1)**: every statement row is "
        f"`{report['labels']['exploratory_panel_vintage_status']}` and every selected row carries "
        "`exclude_from_PIT_claim`; these results are not a point-in-time fundamental-factor "
        "reconstruction.",
        "",
        "**value: " + report["value_refusal"]["refusal_wording"] + "** — no ratio is emitted; the "
        "numerator leg below is availability evidence only (E3, D97/U11-4).",
        "",
        "| " + " | ".join(_MD_COLUMNS) + " |",
        "|" + "---|" * len(_MD_COLUMNS),
    ]
    for decision in report["decisions"]:
        recipes = decision["recipes"]
        cells = [str(decision["decision_date"]), str(decision["panel_count"])]
        cells += [
            f"{recipes[name]['eligible_count']} / {recipes[name]['excluded_count']}"
            for name in (
                RecipeName.VALUE.value,
                RecipeName.OP_PROXY.value,
                RecipeName.GROSS_PROFITABILITY_OPTIONAL.value,
                RecipeName.INVESTMENT.value,
            )
        ]
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        "Eligible / excluded companies per recipe (the fraction excluded is in the JSON).",
    ]
    for decision in report["decisions"]:
        lines += [
            "",
            f"## {decision['decision_date']} (formation year {decision['formation_year']})",
            "",
            f"- panel {decision['panel_count']} general companies; "
            f"financial excluded: {json.dumps(decision['financial_companies'], sort_keys=True)}",
            f"- availability: {json.dumps(decision['availability'], sort_keys=True)}",
            "- publish-basis counterfactual (labelled, never PIT evidence): "
            + ", ".join(
                f"{name} {recipes['publish_basis_counterfactual_eligible_count']}"
                for name, recipes in sorted(decision["recipes"].items())
            ),
            f"- join-vs-cascade equivalence: "
            f"{json.dumps(decision['equivalence_join_vs_cascade'], sort_keys=True)}",
            f"- price-only universe context: "
            f"{json.dumps(decision['price_only_universe_context'], sort_keys=True)}",
        ]
        for name, counts in sorted(decision["recipes"].items()):
            buckets = ", ".join(
                f"{b['detail']}/{b['stage']} {b['count']}" for b in counts["exclusions_by_reason"]
            )
            lines.append(f"- {name}: {counts['eligible_count']} eligible; exclusions: {buckets}")
        for pair in decision["investment_review"]["review_extremes"]:
            lines.append(
                f"- review |growth| {pair['abs_growth']['fraction']} ({pair['entity']}, "
                f"{pair['label']})"
            )
    lines += ["", "## Limitations", ""]
    lines += [f"{index}. {text}" for index, text in enumerate(_LIMITATIONS, start=1)]
    lines.append("")
    return "\n".join(lines)


def write_outputs(report: Mapping[str, Any], out_dir: Path) -> dict[str, str]:
    """Build both artifacts in memory, then write them atomically; returns their SHA-256."""
    json_bytes = canonical_json(report).encode("utf-8")
    md_bytes = render_markdown(report).encode("utf-8")
    write_atomic(out_dir / JSON_NAME, json_bytes)
    write_atomic(out_dir / MD_NAME, md_bytes)
    return {"json": sha256_bytes(json_bytes), "md": sha256_bytes(md_bytes)}


def main(argv: Sequence[str] | None = None) -> int:
    """Run the WP11 stage-3 driver. Exit status 0 on success."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--normalized-root", type=Path, default=DEFAULT_NORMALIZED_ROOT)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--version", default=None, help="release version (default: newest common)")
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH)
    parser.add_argument("--wp8-report", type=Path, default=DEFAULT_WP8_REPORT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<sha>-dirty' when the code or the spec is not committed",
    )
    args = parser.parse_args(argv)
    started = time.monotonic()
    spec = load_frozen_calibration_spec(args.spec)  # D66 / U11-8: before any data is touched
    require_frozen_spec_status(spec.value("metadata.status"))
    commit = code_commit(args.repo_root, allow_dirty=args.allow_dirty)
    releases = resolve_releases(args.normalized_root, args.registry, args.version)
    _say(f"release version {releases.version}; code commit {commit}")
    version = releases.version
    panel = load_release_panel(
        statement_parquet=args.normalized_root
        / "simfin_statement_version"
        / version
        / "simfin_statement_version.parquet",
        missing_parquet=args.normalized_root
        / "simfin_statement_missing"
        / version
        / "simfin_statement_missing.parquet",
        identifier_map_parquet=args.normalized_root
        / "simfin_identifier_map"
        / version
        / "simfin_identifier_map.parquet",
        company_parquet=args.normalized_root
        / "simfin_company"
        / version
        / "simfin_company.parquet",
    )
    _say(
        f"panel: {panel.facts.panel_companies} companies "
        f"({panel.facts.general_companies} general), {panel.facts.statement_rows} statement rows "
        f"in {time.monotonic() - started:.1f}s"
    )
    with Registry(args.registry) as registry:
        report = build_report(
            panel,
            spec,
            releases,
            commit,
            registry=registry,
            normalized_root=args.normalized_root,
            wp8_report=args.wp8_report,
            progress=_say,
        )
    hashes = write_outputs(report, args.out_dir)
    _say(
        f"decisions={len(report['decisions'])} elapsed={time.monotonic() - started:.1f}s\n"
        f"{JSON_NAME} sha256={hashes['json']}\n{MD_NAME} sha256={hashes['md']}"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
