"""The PD51 read-region discipline of the 0C family statistics.

Guide basis: [G p.21] ("The proposer sees discovery-only summaries…"; the access-control obligation)
and PD51 in ``docs/plan_phase0c.md`` section 5: *"every family statistic here (PSR/DSR, PBO, CPCV,
bootstrap, IC, the primary test's family) is computed on the discovery region only; one named test
asserts no family-statistic code path reads a post-discovery artefact."*

Mechanism: every public family-statistic entry point of :mod:`aiquant.search.stats` declares a
**required keyword-only** ``region: Region`` and calls :func:`require_discovery_region` before any
arithmetic. A caller therefore cannot compute a family statistic without naming its region, and a
``validation``/``holdout``/``prospective`` region fails closed with the C1 seal's
:class:`~aiquant.holdout.seal.SealedAccessError` (``REGION_OUT_OF_SCOPE``) instead of returning a
number. No module of this sub-package opens a store, a path or a sealed artefact: the statistics are
pure functions of the series they are handed, which is what makes the discovery-only property
checkable by a source scan rather than by discipline alone (see
``tests/unit/search/test_c4_region.py``).

This module imports the C1 seal's *types* and its capability table (the role governs the reachable
region, `[G p.26]`); it never builds an access context and never reads a row."""

from __future__ import annotations

from typing import Final

from aiquant.holdout.seal import (
    AccessRole,
    Region,
    SealedAccessError,
    require_role_region,
)
from aiquant.registry.codes import RefusalCode

__all__ = ["FAMILY_STATISTIC_ROLE", "require_discovery_region"]

#: The [G p.26] role every family statistic acts as: the evaluator reads *declared* data. The role
#: capability table then refuses ``holdout`` for this role even before the discovery check below,
#: so a forged context cannot reach a sealed read through a statistic.
FAMILY_STATISTIC_ROLE: Final[AccessRole] = AccessRole.EVALUATOR


def require_discovery_region(region: Region, *, what: str) -> Region:
    """Gate a family statistic to the discovery region (PD51; [G p.21]).

    Two checks, in order: the ``(role, region)`` pair must be inside the `[G p.26]` capability table
    for the evaluator role (which alone already refuses ``holdout``), and the region must be
    ``discovery`` -- a family statistic computed on validation or prospective data would leak
    post-discovery information into the search's own family statistics.

    Args:
        region: the region the caller names for this statistic.
        what: a description of the statistic, for the refusal message.

    Returns:
        ``region`` (always ``Region.DISCOVERY``) once the gate has passed.

    Raises:
        SealedAccessError: with ``REGION_OUT_OF_SCOPE`` for any other region, and for a value that
            is not a :class:`~aiquant.holdout.seal.Region` at all.
    """
    require_role_region(FAMILY_STATISTIC_ROLE, region, what=what)
    if region is not Region.DISCOVERY:
        raise SealedAccessError(
            f"{what} is a family statistic and must be computed on the discovery region (PD51); "
            f"it declares the {region.value} region. In 0C no family statistic reads a "
            "post-discovery artefact",
            RefusalCode.REGION_OUT_OF_SCOPE,
        )
    return region
