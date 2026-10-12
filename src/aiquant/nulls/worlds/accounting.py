"""W-ACC: the accounting world — the c3 fixture world replayed, never duplicated.

Design: ``specs/c5_design.md`` section 5.1. [G p.24]: "Accounting world: Hand-specified prices,
positions, fees, funding and actions" — failure exposed: "Sign, units, time alignment and cash
errors". The C5 fixtures do not re-derive those values: the world is the c3 world **replayed end to
end** (the same `load_world_tables` contract), so the accounting world stays one source of truth and
the four failure classes are the ones c3 already catches.

``seed = None`` with reason ``deterministic_replay_no_rng`` (missing is never zero: the replay
carries no draw, so recording ``0`` would conflate "no RNG" with "seed zero").
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from aiquant.holdout.seal import AccessContext, Region
from aiquant.nulls.manifest import WorldManifest, make_manifest
from aiquant.nulls.worlds.common import ALL_DISCOVERY_END, synthetic_calendar
from aiquant.search.eval import load_world_tables
from aiquant.search.eval.world import WorldTables

__all__ = [
    "ACCOUNTING_REPLAY_CHAIN",
    "C3_FIXTURE_DIR",
    "FAILURE_CLASSES",
    "AccountingWorld",
    "accounting_world",
    "replay_source_ok",
]

#: The six c3 artefacts the replay consumes, in the fixture's declared order.
ACCOUNTING_REPLAY_CHAIN: Final[tuple[tuple[str, str], ...]] = (
    ("tests/fixtures/hand/c3/00_inputs.yaml", "the world, the compiled program, the frozen spec"),
    ("tests/fixtures/hand/c3/01_stages.yaml", "bars -> feature -> score -> portfolio -> execution"),
    ("tests/fixtures/hand/c3/02_end_to_end.yaml", "the 5-day trial and the [G p.20] packet"),
    ("tests/fixtures/hand/c3/funding.csv", "fees and funding cash flows with the D98 mark"),
    ("tests/fixtures/hand/c3/06_engine_agreement.yaml", "the same series from a second engine"),
    ("tests/fixtures/hand/c3/universe_member.csv", "the PB2 eligibility ledger, unchanged"),
)

#: The four [G p.24] failure classes, each mapped to the c3 artefact that already catches it.
FAILURE_CLASSES: Final[tuple[tuple[str, str, str, str], ...]] = (
    (
        "sign",
        "c3 01_stages execution/costs stages (a sign flip breaks the ledger identity)",
        "c3 SCHEMA R7",
        "G p.17",
    ),
    (
        "units",
        "c3 01_stages sizing/rounding stages (lot step, tick, min notional, bp)",
        "c3 SCHEMA R5/R11",
        "G p.17,18",
    ),
    (
        "time_alignment",
        "c3 04_no_lookahead (the 01:00 fill, the availability boundary)",
        "c3 SCHEMA R1/R8",
        "G p.17,27",
    ),
    (
        "cash",
        "c3 02_end_to_end cash column and the equity identity at every event",
        "c3 SCHEMA R7/R13",
        "G p.19",
    ),
)


def replay_source_ok(repo_root: Path) -> bool:
    """Whether every artefact of the replay chain exists (the c3 fixtures are the source)."""
    return all((repo_root / path).is_file() for path, _ in ACCOUNTING_REPLAY_CHAIN)


@dataclass(frozen=True, slots=True)
class AccountingWorld:
    """The W-ACC replay: the c3 world loaded through the same evaluator contract."""

    fixture_dir: Path

    @property
    def world_id(self) -> str:
        """``W-ACC``."""
        return "W-ACC"

    def tables(self) -> WorldTables:
        """The c3 world tables, loaded under a declared discovery context (the replay)."""
        context = AccessContext.for_evaluator(
            synthetic_calendar(None), declared_region=Region.DISCOVERY
        )
        return load_world_tables(self.fixture_dir, context=context)

    def manifest(self) -> WorldManifest:
        """The world's manifest: a deterministic replay with no RNG and no tables hash of its own.

        The tables hash is the c3 fixture directory's own data version (the replay emits nothing);
        the manifest records that identity so a campaign row resolves the artefact it replayed.
        """
        tables = self.tables()
        return make_manifest(
            "W-ACC",
            tables_hash=tables.data_version,
            generator_parameters={
                "replay_source": "tests/fixtures/hand/c3",
                "failure_classes": ",".join(row[0] for row in FAILURE_CLASSES),
                "declared_region": "discovery",
                "region_end": ALL_DISCOVERY_END,
            },
            moment_vector={},
            moment_vector_null_reason="deterministic_replay_no_rng",
        )


#: The c3 fixture directory inside the repository the replay consumes.
C3_FIXTURE_DIR: Final = "tests/fixtures/hand/c3"


def accounting_world(repo_root: Path | str) -> AccountingWorld:
    """Build the W-ACC replay over the repository's c3 fixture directory (never copied)."""
    root = Path(repo_root)
    if not replay_source_ok(root):
        raise ValueError(
            f"the accounting replay needs the six c3 artefacts; none found under {root}"
        )
    return AccountingWorld(fixture_dir=root / C3_FIXTURE_DIR)
