"""The P2 real-data campaign path: the locked panel's site, the roles and the one bounded campaign.

Design: ``specs/p2_design.md`` (written before this package). Authority: ``docs/plan_phase1.md`` P2
(FROZEN, D147), PD51/PD52/PD55/PD56 and [G p.28-32, 35-36].

Two public surfaces:

* :mod:`aiquant.phase1.site` — the real site: the PB2 gate's ledger, the PB5 klines and the PB1
  funding/mark archives turned into the evaluator's five M2 tables over the locked discovery region,
  the region-gated context, the manifest and the build accounting (plus a synthetic real-shaped
  generator so tests and the dry run exercise the real reader without reading ``data/``);
* :mod:`aiquant.phase1.campaign` — the campaign entry: the frozen runner driven with the Phase-1
  LLM proposer/critic, the discovery-only summary, the printed cost bound, C1's registry budget,
  the attempt/trial rows and return arrays, the [G p.26] counts, the reproducibility receipt and the
  accounting check (the runner's count == the registry's).

:mod:`aiquant.phase1.benchmark` is the **D148** declared venue baseline (the frozen PB5
``venue_benchmark`` artefact read, verified and aligned against the campaign's covered grid, never
re-derived), and :mod:`aiquant.phase1.cli` is the operator entry (``make p2``). The controller's
rulings on this package's escalations (``specs/p2_design.md`` §13) are the only changes this
package makes outside itself: the declared real-world index row (``nulls/manifest.py``), the
runner's declared-baseline parameter and the record's declared-baseline block
(``campaigns/runner.py``, ``campaigns/baseline.py``), and the real-panel site's own grid and limits
(here). Everything else of ``aiquant.campaigns``, ``aiquant.nulls`` and the C3 evaluator is
untouched, and no real campaign is run by this package: the controller launches P2 ([G p.32]: the
moment real discovery performance is first viewed).
"""

from __future__ import annotations

from aiquant.phase1.benchmark import (
    BenchmarkAlignment,
    DeclaredVenueBaseline,
    FrozenBenchmark,
    alignment_of,
    declared_venue_baseline,
    read_frozen_benchmark,
)
from aiquant.phase1.campaign import (
    P2CampaignConfig,
    P2CampaignResult,
    TrialRecording,
    campaign_limits,
    campaign_receipt,
    discovery_summary,
    run_p2_campaign,
)
from aiquant.phase1.site import (
    ArchiveEntry,
    P2Error,
    P2Refusal,
    P2Site,
    PanelAccounting,
    PanelSources,
    PanelTables,
    SyntheticFixture,
    build_panel_tables,
    discovery_context,
    real_site,
    synthetic_sources,
)

__all__ = [
    "ArchiveEntry",
    "BenchmarkAlignment",
    "DeclaredVenueBaseline",
    "FrozenBenchmark",
    "P2CampaignConfig",
    "P2CampaignResult",
    "P2Error",
    "P2Refusal",
    "P2Site",
    "PanelAccounting",
    "PanelSources",
    "PanelTables",
    "SyntheticFixture",
    "TrialRecording",
    "alignment_of",
    "build_panel_tables",
    "campaign_limits",
    "campaign_receipt",
    "declared_venue_baseline",
    "discovery_context",
    "discovery_summary",
    "read_frozen_benchmark",
    "real_site",
    "run_p2_campaign",
    "synthetic_sources",
]
