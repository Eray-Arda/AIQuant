"""The 0C statistics: PSR/DSR, PBO, CPCV, the block bootstrap and the declared primary test.

Guide basis: [G pp.20, 22, 23] (the formulas and the procedures) with [G p.21] for purging/embargo
and [G p.25, 35] for the campaign bound; PD31/PD33-PD38/PD49/PD51 in ``docs/plan_phase0c.md``
section 5; the fixture readings R1-R15 of ``tests/fixtures/hand/c4/SCHEMA.md`` as ratified. The
design is frozen in ``specs/c4_design.md``.

Module map:

* :mod:`~aiquant.search.stats.region` -- the PD51 read-region discipline every entry point applies;
* :mod:`~aiquant.search.stats.spec` -- the frozen values (``specs/search_spec.yaml``), the only file
of the package that reads anything; * :mod:`~aiquant.search.stats.numeric` -- exact-or-float
arithmetic and the nearest-rank quantile; * :mod:`~aiquant.search.stats.psr_dsr` -- PSR/DSR, the
declared-benchmark variant, the refusal list and PD36's counts with the clustering curve; *
:mod:`~aiquant.search.stats.pbo` -- the Bailey et al. PBO over the complete family matrix; *
:mod:`~aiquant.search.stats.cpcv` -- PD35's frozen split component and the path report; *
:mod:`~aiquant.search.stats.bootstrap` -- the two distinct moving-block operations; *
:mod:`~aiquant.search.stats.primary` -- the one declared family-wise primary test (Holm); *
:mod:`~aiquant.search.stats.bounds` -- the computed one-sided 95 % binomial upper bound.

The sub-package is pure: no global state, no clock, no randomness outside an explicit seed, and no
store or path read except :mod:`~aiquant.search.stats.spec`'s single spec read."""

from __future__ import annotations

from aiquant.search.stats.bootstrap import (
    MC_NOTE,
    RESAMPLED_PATHS_NOTE,
    BlockChoice,
    BlockSpec,
    ExhaustivePlan,
    IntervalResult,
    PValueResult,
    SeededPlan,
    block_length_for_holding_horizon,
    confidence_interval,
    default_block_spec,
    hypothesis_test,
    mean_statistic,
    resample_indices,
    synchronized_hypothesis_test,
    zero_variance_columns,
)
from aiquant.search.stats.bounds import (
    CampaignBound,
    campaign_error_bound,
    closed_form_bound_zero_failures,
    pooled_bound,
)
from aiquant.search.stats.cpcv import (
    CalendarGroup,
    CpcvLayout,
    CpcvPath,
    CpcvSplit,
    LabelIntersectionError,
    PathReport,
    assert_no_label_intersection,
    calendar_groups,
    cpcv_layout,
    cpcv_paths,
    cpcv_splits,
    equal_groups,
    feature_lookback_days,
    label_intersection_violations,
    path_report,
)
from aiquant.search.stats.numeric import (
    Number,
    Series,
    SeriesMap,
    StatisticInputError,
    percentile_index,
    quantile,
)
from aiquant.search.stats.pbo import (
    CommonOverlap,
    FamilyMatrix,
    MatrixMember,
    PboPlan,
    PboResult,
    PboUnavailableReason,
    PboValue,
    SplitOutcome,
    Unavailable,
    blocks_plan,
    members_without_vectors,
    pbo,
)
from aiquant.search.stats.primary import (
    HolmOutcome,
    PrimaryTestReport,
    daily_net_excess,
    holm_correction,
    primary_test,
)
from aiquant.search.stats.psr_dsr import (
    CLOSED_REFUSAL_REASONS,
    DSR_DIAGNOSTIC_GATE,
    DSR_DIAGNOSTIC_STATEMENT,
    GAMMA_DEFAULT,
    ClusterPoint,
    DsrReference,
    DsrReport,
    DsrSensitivity,
    Phi,
    PhiInv,
    PsrResult,
    PsrValue,
    Refused,
    SensitivityRow,
    StatisticRefusalReason,
    TrialCountReport,
    TrialCountsLike,
    count_sensitivity,
    denominator_radicand,
    dsr,
    dsr_reference_s0,
    dsr_sensitivity,
    psr,
    psr_declared_benchmark,
    psr_from_returns,
    trial_count_report,
)
from aiquant.search.stats.region import FAMILY_STATISTIC_ROLE, require_discovery_region
from aiquant.search.stats.spec import C4Parameters, load_c4_parameters

__all__ = [
    "CLOSED_REFUSAL_REASONS",
    "DSR_DIAGNOSTIC_GATE",
    "DSR_DIAGNOSTIC_STATEMENT",
    "FAMILY_STATISTIC_ROLE",
    "GAMMA_DEFAULT",
    "MC_NOTE",
    "RESAMPLED_PATHS_NOTE",
    "BlockChoice",
    "BlockSpec",
    "C4Parameters",
    "CalendarGroup",
    "CampaignBound",
    "ClusterPoint",
    "CommonOverlap",
    "CpcvLayout",
    "CpcvPath",
    "CpcvSplit",
    "DsrReference",
    "DsrReport",
    "DsrSensitivity",
    "ExhaustivePlan",
    "FamilyMatrix",
    "HolmOutcome",
    "IntervalResult",
    "LabelIntersectionError",
    "MatrixMember",
    "Number",
    "PValueResult",
    "PathReport",
    "PboPlan",
    "PboResult",
    "PboUnavailableReason",
    "PboValue",
    "Phi",
    "PhiInv",
    "PrimaryTestReport",
    "PsrResult",
    "PsrValue",
    "Refused",
    "SeededPlan",
    "SensitivityRow",
    "Series",
    "SeriesMap",
    "SplitOutcome",
    "StatisticInputError",
    "StatisticRefusalReason",
    "TrialCountReport",
    "TrialCountsLike",
    "Unavailable",
    "assert_no_label_intersection",
    "block_length_for_holding_horizon",
    "blocks_plan",
    "calendar_groups",
    "campaign_error_bound",
    "closed_form_bound_zero_failures",
    "confidence_interval",
    "count_sensitivity",
    "cpcv_layout",
    "cpcv_paths",
    "cpcv_splits",
    "daily_net_excess",
    "default_block_spec",
    "denominator_radicand",
    "dsr",
    "dsr_reference_s0",
    "dsr_sensitivity",
    "equal_groups",
    "feature_lookback_days",
    "holm_correction",
    "hypothesis_test",
    "label_intersection_violations",
    "load_c4_parameters",
    "mean_statistic",
    "members_without_vectors",
    "path_report",
    "pbo",
    "percentile_index",
    "pooled_bound",
    "primary_test",
    "psr",
    "psr_declared_benchmark",
    "psr_from_returns",
    "quantile",
    "require_discovery_region",
    "resample_indices",
    "synchronized_hypothesis_test",
    "trial_count_report",
    "zero_variance_columns",
]
