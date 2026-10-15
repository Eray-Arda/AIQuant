"""The certification bound, per design: computed, never counted (PD38, PD41; [G p.25, 34]).

[G p.25]: "Require the one-sided 95 % binomial upper bound on campaign false-promotion probability
to be <= 5 % … If a failure occurs, calculate the bound rather than treating the whole exercise as
automatically passed or failed by intuition." PD38: the gate is decided **per principal null
design**; the pooled row is reported for information only and **a pooled pass cannot rescue a
failing design** (2 failures in 400 pooled passes while 2 in 100 fails).

The arithmetic is C4's (:func:`aiquant.search.stats.bounds.campaign_error_bound`, the exact
polynomial solve); this module adds the record-facing layer the C6 fixture fixes: the 16-decimal
rendering of a computed bound, the per-design row, the pooled row and the verdict - plus the
[G p.25] on-failure path, which runs whatever the bound says.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final

from aiquant.nulls.manifest import design_index, require_campaign_error_set
from aiquant.search.stats.bounds import campaign_error_bound, pooled_bound
from aiquant.search.stats.spec import C4Parameters

__all__ = [
    "BOUND_DECIMAL_PLACES",
    "BOUND_METHOD",
    "DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET",
    "DesignBound",
    "PerDesignDecision",
    "decide_per_design",
    "design_bound",
    "on_failure_path",
    "pooled_row",
    "render_bound",
    "require_principal_design_set",
]

#: The record's bound rendering: 16 decimal places, ``ROUND_HALF_EVEN`` (the fixture's strings:
#: ``0.0295130496070399``, ``0.0005128014162623``, ``0.0192692292830882``).
BOUND_DECIMAL_PLACES: Final[int] = 16

#: The ``bound_method`` string the Gate C record carries (``record_schema.json``; PD38).
BOUND_METHOD: Final = "exact_one_sided_95_clopper_pearson"

#: The C5 refusal label for a design set that would enter the campaign error estimate wrongly.
DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET: Final = "DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET"


def render_bound(bound: Decimal) -> str:
    """A computed bound as the record's quoted decimal string (16 decimal places, half-even)."""
    return str(bound.quantize(Decimal(1).scaleb(-BOUND_DECIMAL_PLACES), rounding=ROUND_HALF_EVEN))


@dataclass(frozen=True, slots=True)
class DesignBound:
    """One design's certification row: the counts, the computed bound and the verdict."""

    design: str
    campaigns: int
    failures: int
    bound_upper_95: str
    bound_method: str
    passes: bool

    def to_record(self) -> dict[str, object]:
        """The row as ``certification.designs[]`` of the Gate C record (the schema's field set)."""
        return {
            "design": self.design,
            "campaigns": self.campaigns,
            "failures": self.failures,
            "bound_upper_95": self.bound_upper_95,
            "bound_method": self.bound_method,
            "passes": self.passes,
        }


def design_bound(
    design: str, failures: int, campaigns: int, *, parameters: C4Parameters
) -> DesignBound:
    """One design's bound: computed from the observed failure count ([G p.25]).

    Raises:
        StatisticInputError: an impossible count (C4's own refusal).
    """
    computed = campaign_error_bound(failures, campaigns, parameters=parameters)
    return DesignBound(
        design=design,
        campaigns=campaigns,
        failures=failures,
        bound_upper_95=render_bound(computed.bound),
        bound_method=BOUND_METHOD,
        passes=computed.passed,
    )


def pooled_row(failures: int, campaigns: int, *, parameters: C4Parameters) -> dict[str, object]:
    """The pooled row: the same arithmetic over the summed counts, information only (PD38).

    The pooled bound is computed over the **pooled counts** (sum the failures, sum the campaigns) --
    what PD38's own "2/400" implies -- never as an average of per-design bounds (reading C6-A4).
    """
    computed = pooled_bound(failures, campaigns, parameters=parameters)
    return {
        "campaigns": campaigns,
        "failures": failures,
        "bound_upper_95": render_bound(computed.bound),
    }


@dataclass(frozen=True, slots=True)
class PerDesignDecision:
    """The [G p.34] C2 verdict: per design, with the pooled row beside it and never deciding."""

    designs: tuple[DesignBound, ...]
    pooled: Mapping[str, object]
    passes: bool
    failing_designs: tuple[str, ...]
    decided_per_design: bool
    pooled_reported_for_information_only: bool
    failure_counts: Mapping[str, int]

    def to_record(self) -> dict[str, object]:
        """The ``certification`` block of the Gate C record."""
        return {
            "decided_per_design": self.decided_per_design,
            "pooled_reported_for_information_only": self.pooled_reported_for_information_only,
            "designs": [row.to_record() for row in self.designs],
            "pooled": dict(self.pooled),
        }


def require_principal_design_set(failure_counts: Mapping[str, int]) -> tuple[str, ...]:
    """Accept only a per-design decision set whose every design counts toward the campaign error.

    The [G p.25]/PD38 bound is over the principal null designs; a non-counting world (the
    accounting and leakage suites, the planted power curve) and the economic-friction scenario are
    refused, and the refusal is a *typed* one: pooling the friction world's zero failures in would
    lower the published bound (0/500 = 0.5965 % against 0/100 = 2.9513 %) while the per-design rule
    is exactly what PD38 fixes. This reader is what the decision uses, so the exclusion is not the
    nulls CLI's alone.

    Raises:
        KeyError: a design resolves to no declared world under any spelling.
        CampaignErrorSetError: a design does not count toward the campaign error estimate or is not
            a principal null design (``DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET``).
    """
    rows = tuple(design_index(design) for design in failure_counts)
    require_campaign_error_set(rows)
    return tuple(failure_counts)


def decide_per_design(
    failure_counts: Mapping[str, int], campaigns_per_design: int, *, parameters: C4Parameters
) -> PerDesignDecision:
    """The per-design decision over the principal designs (PD38).

    Args:
        failure_counts: design id -> the number of its certification campaigns with ``I_b = 1``
            (PD49: a campaign that promoted at least one candidate).
        campaigns_per_design: the number of certification campaigns of each design ([G p.25, 35]).
        parameters: the frozen C4 values (the 5 % requirement and the per-design rule).

    Raises:
        KeyError: a design in the mapping is not one of the declared worlds.
        CampaignErrorSetError: a design does not count toward the campaign error estimate or is not
            a principal null design: the decision refuses it rather than letting a pooled pass
            rescue (or dilute) a failing design (PD38; [G p.25]). Pooling never decides.
    """
    require_principal_design_set(failure_counts)
    designs = tuple(
        design_bound(design, failures, campaigns_per_design, parameters=parameters)
        for design, failures in failure_counts.items()
    )
    pooled = pooled_row(
        sum(row.failures for row in designs),
        sum(row.campaigns for row in designs),
        parameters=parameters,
    )
    failing = tuple(row.design for row in designs if not row.passes)
    return PerDesignDecision(
        designs=designs,
        pooled=pooled,
        passes=not failing,
        failing_designs=failing,
        decided_per_design=parameters.decided_per_design,
        pooled_reported_for_information_only=True,
        failure_counts=dict(failure_counts),
    )


def on_failure_path(failing_designs: Sequence[str]) -> dict[str, object]:
    """The [G p.25] on-failure path, stated with the designs that triggered it.

    "On failure, freeze real search, diagnose the earliest incorrect gate, repair it and recertify
    with untouched seeds": an observed failure is neither an automatic pass nor an automatic fail,
    and the recertification uses the **same** certification block (PD39), never a redrawn one.
    """
    return {
        "triggered": bool(failing_designs),
        "designs": list(failing_designs),
        "steps": [
            "freeze the real search: no Phase 1 campaign starts while the certification is failing",
            "diagnose the earliest incorrect gate in the frozen decision function (stage 0 "
            "admission through stage 7 shortlist), not the loudest symptom",
            "repair the gate and the code path the runner and Phase 1 share (the proposer is the "
            "only swappable component)",
            "recertify on untouched seeds: the same certification block, never a redrawn one "
            "(PD39: a reused or redrawn block invalidates the certification)",
        ],
        "not_automatic": "an observed failure is neither an automatic pass nor an automatic fail: "
        "the bound is computed first ([G p.25]); 1 failure in 100 still passes the bound while "
        "failing the on-failure diagnosis path",
    }
