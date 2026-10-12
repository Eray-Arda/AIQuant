"""Calibration vs certification seed manifests (PD39; [G p.25]).

[G p.25]: "Separate calibration seeds from certification seeds. Use calibration worlds to fix leaks
and choose the frozen procedure. Then evaluate untouched certification seeds. Reusing the same
worlds while tightening gates overfits the test harness." PD39 fixes the counts (20 calibration
campaigns per design, then exactly 100 certification campaigns per design on a **frozen
certification seed manifest drawn after the procedure is frozen**), and PD39's rule is
"any seed shared across blocks invalidates the certification".

The manifest is the frozen artefact the certification runs draw from; its canonical JSON and SHA-256
follow the fixture's declared procedure exactly (``01_seeds_calibration_power.yaml``
``small_hand_built_manifest``: keys sorted at every level, separators ``(",", ":")``, ``ensure_ascii
false``, arrays in declared order). The **draw procedure itself** is a `FROZEN_v1` spec leaf
(``seeds.certification_draw_procedure``, C6-A3): this module reads it and refuses with
``DRAW_PROCEDURE_MISSING`` when the spec does not carry one, so no draw procedure is ever invented
here.

Nothing in this module reads a clock, a file or the network: the freeze instant is a declared input.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from aiquant.campaigns.errors import CampaignError, CampaignRefusal

__all__ = [
    "CALIBRATION",
    "CERTIFICATION",
    "DRAW_PROCEDURE_PATH",
    "FROZEN_MANIFEST_PATH",
    "FROZEN_MANIFEST_PATHS",
    "SEED_BLOCK_CONSTRUCTION",
    "SEED_BLOCK_SEPARATION",
    "FrozenManifestIdentity",
    "ManifestShape",
    "SeedBlock",
    "SeedManifest",
    "draw_manifest",
    "frozen_manifest_identity",
    "require_manifest_identity",
    "unused_seed_probe",
]

#: The two block names of PD39.
CALIBRATION: Final = "calibration"
CERTIFICATION: Final = "certification"

#: The spec leaf the C6-A3 draw procedure is frozen in (C0b fills it at ``FROZEN_v1``).
DRAW_PROCEDURE_PATH: Final = "seeds.certification_draw_procedure"

#: The spec leaves that pin the **frozen certification manifest's identity** (C0b fills them at
#: ``FROZEN_v1``; the same read-and-refuse pattern as the draw procedure): the manifest's id, its
#: freeze instant and its canonical SHA-256 — the digest of the manifest the certification must
#: draw (plan C6; PD39: the manifest is frozen after the procedure freeze).
FROZEN_MANIFEST_PATHS: Final[tuple[tuple[str, str], ...]] = (
    ("manifest_id", "seeds.certification_manifest_id"),
    ("frozen_at", "seeds.certification_manifest_frozen_at"),
    ("sha256", "seeds.certification_manifest_sha256"),
)
#: The first of the three leaves (the name in the refusal messages).
FROZEN_MANIFEST_PATH: Final = FROZEN_MANIFEST_PATHS[0][1]

#: The separation between a design's calibration and certification blocks in the shaped manifest
#: (the fixture's own construction: 100000..103019 calibration, 200000..203099 certification).
SEED_BLOCK_SEPARATION: Final[int] = 100_000

#: The name of the block construction this module uses when the spec's draw procedure is present.
SEED_BLOCK_CONSTRUCTION: Final = "disjoint_arithmetic_progressions_separated_by_100000"


def _canonical_json(payload: Mapping[str, Any]) -> str:
    """The fixture's canonical JSON: sorted keys, no whitespace, non-ASCII preserved."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class SeedBlock:
    """One block of a design's seed space: an arithmetic progression ``first + i*step``.

    ``count`` is the block's campaign count (PD39/PD38), ``step`` the progression step; ``last`` is
    derived, never stored, so ``last = first + (count - 1) * step`` cannot disagree with the block.
    """

    block: str
    design: str
    first: int
    count: int
    step: int = 1

    def __post_init__(self) -> None:
        if self.count < 1:
            raise CampaignError(
                f"a seed block holds at least one campaign, got {self.count}",
                CampaignRefusal.SEED_MANIFEST_MISMATCH,
            )
        if self.step < 1:
            raise CampaignError(
                f"a seed block's step is positive, got {self.step}",
                CampaignRefusal.SEED_MANIFEST_MISMATCH,
            )

    @property
    def last(self) -> int:
        """``first + (count - 1) * step``: the block's last seed."""
        return self.first + (self.count - 1) * self.step

    @property
    def seeds(self) -> tuple[int, ...]:
        """Every seed of the block, in draw order."""
        return tuple(self.first + index * self.step for index in range(self.count))


@dataclass(frozen=True, slots=True)
class ManifestShape:
    """The shape of a manifest: the designs and the three counts (PD38, PD39, [G p.35])."""

    designs: tuple[str, ...]
    certification_campaigns_per_design: int
    calibration_campaigns_per_design: int
    first_seed: int = 100_000
    separation: int = SEED_BLOCK_SEPARATION


@dataclass(frozen=True, slots=True)
class SeedManifest:
    """A frozen seed manifest: both blocks per design, its hash and its construction."""

    manifest_id: str
    frozen_at: str
    blocks: Mapping[str, Mapping[str, tuple[int, ...]]]
    campaigns_per_design: int
    calibration_campaigns_per_design: int
    designs: tuple[str, ...]
    construction: str = SEED_BLOCK_CONSTRUCTION

    def seeds(self, block: str, design: str) -> tuple[int, ...]:
        """The seeds of one block of one design (PD39's blocks are per design).

        Raises:
            KeyError: the block or the design is not in this manifest.
        """
        return tuple(self.blocks[block][design])

    def block(self, block: str, design: str) -> SeedBlock:
        """The arithmetic progression of one block, derived from its seeds.

        Raises:
            KeyError: the block or the design is not in this manifest.
            CampaignError: the seeds are not a single arithmetic progression (then the block is not
                a manifest this module builds and the canonical shape is not claimable).
        """
        seeds = self.seeds(block, design)
        if not seeds:
            raise CampaignError(
                f"{block}/{design}: an empty seed block",
                CampaignRefusal.SEED_MANIFEST_MISMATCH,
            )
        step = 1 if len(seeds) == 1 else seeds[1] - seeds[0]
        if tuple(seeds[0] + index * step for index in range(len(seeds))) != seeds:
            raise CampaignError(
                f"{block}/{design}: the seeds are not one arithmetic progression",
                CampaignRefusal.SEED_MANIFEST_MISMATCH,
            )
        return SeedBlock(block=block, design=design, first=seeds[0], count=len(seeds), step=step)

    def disjointness(self) -> tuple[int, int, int, int, int]:
        """``(calibration_min, calibration_max, certification_min, certification_max, union)``.

        Raises:
            CampaignError: the two blocks intersect (PD39: the reuse invalidates the
                certification, and the scope of the refusal is the whole certification).
        """
        calibration = sorted(
            seed for design in self.designs for seed in self.seeds(CALIBRATION, design)
        )
        certification = sorted(
            seed for design in self.designs for seed in self.seeds(CERTIFICATION, design)
        )
        if not calibration or not certification:
            raise CampaignError(
                "a manifest carries both blocks (PD39: calibration seeds separated from "
                "certification seeds)",
                CampaignRefusal.SEED_MANIFEST_MISSING,
            )
        shared = sorted(set(calibration) & set(certification))
        if shared:
            raise CampaignError(
                f"the seed {shared[0]} appears in the calibration block and in the certification "
                "block; PD39: any seed shared across blocks invalidates the whole certification "
                "(re-drawing requires a new freeze, never a quiet substitution)",
                CampaignRefusal.SEED_REUSED_ACROSS_BLOCKS,
            )
        union = len(set(calibration) | set(certification))
        if union != len(calibration) + len(certification):
            raise CampaignError(
                "the union-size identity |cal| + |cert| = |cal UNION cert| fails: the blocks are "
                "not disjoint",
                CampaignRefusal.SEED_REUSED_ACROSS_BLOCKS,
            )
        return (calibration[0], calibration[-1], certification[0], certification[-1], union)

    def block_of(self, seed: int) -> tuple[str, str] | None:
        """Which ``(block, design)`` a seed belongs to, or ``None`` when no block holds it."""
        for block in (CALIBRATION, CERTIFICATION):
            for design in self.designs:
                if seed in self.blocks[block][design]:
                    return (block, design)
        return None

    def to_mapping(self) -> dict[str, object]:
        """The manifest as the mapping its canonical JSON is built from (sorted keys).

        The field set is the fixture's declared one: ``manifest_id``, ``schema_version``,
        ``frozen_at``, ``designs``, ``campaigns_per_design``,
        ``calibration_campaigns_per_design`` and ``blocks``. ``construction`` is deliberately
        not part of the hashed mapping: the fixture's pinned digest covers the declared fields,
        and the construction names the code path that built the blocks, so it travels in the
        reproducibility receipt beside the digest rather than inside it.
        """
        return {
            "manifest_id": self.manifest_id,
            "schema_version": 1,
            "frozen_at": self.frozen_at,
            "designs": list(self.designs),
            "campaigns_per_design": self.campaigns_per_design,
            "calibration_campaigns_per_design": self.calibration_campaigns_per_design,
            "blocks": {
                block: {design: list(self.blocks[block][design]) for design in self.designs}
                for block in (CALIBRATION, CERTIFICATION)
            },
        }

    def canonical_json(self) -> str:
        """The manifest's canonical JSON (the fixture's exact procedure)."""
        return _canonical_json(self.to_mapping())

    def sha256(self) -> str:
        """SHA-256 over the canonical bytes (the digest the frozen spec and the record carry)."""
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


def _blocks_for_shape(shape: ManifestShape) -> dict[str, dict[str, tuple[int, ...]]]:
    """The fixture's declared block shape: disjoint arithmetic progressions per design."""
    calibration: dict[str, tuple[int, ...]] = {}
    certification: dict[str, tuple[int, ...]] = {}
    for index, design in enumerate(shape.designs):
        calibration[design] = tuple(
            shape.first_seed + index * 1_000 + offset
            for offset in range(shape.calibration_campaigns_per_design)
        )
        certification[design] = tuple(
            shape.first_seed + shape.separation + index * 1_000 + offset
            for offset in range(shape.certification_campaigns_per_design)
        )
    return {CALIBRATION: calibration, CERTIFICATION: certification}


def draw_manifest(
    spec: Any,
    shape: ManifestShape,
    *,
    frozen_at: str,
    manifest_id: str,
) -> SeedManifest:
    """Draw the manifest from the spec's declared draw procedure (C6-A3).

    The procedure text is read from :data:`DRAW_PROCEDURE_PATH`, recorded in the manifest's
    construction, and the blocks are built by the declared
    :data:`SEED_BLOCK_CONSTRUCTION`; the manifest is then validated (disjointness).

    Args:
        spec: the loaded ``SearchSpec`` (any status: the freeze gate is the caller's).
        shape: the declared shape (designs and counts, from the spec's frozen leaves).
        frozen_at: the declared freeze instant (a quoted UTC instant; never a clock read).
        manifest_id: the manifest's identity.

    Raises:
        CampaignError: the spec carries no draw procedure (``DRAW_PROCEDURE_MISSING``), or the
            blocks are not disjoint (``SEED_REUSED_ACROSS_BLOCKS``).
    """
    try:
        procedure = spec.value(DRAW_PROCEDURE_PATH)
    except KeyError:
        raise CampaignError(
            f"the search spec carries no {DRAW_PROCEDURE_PATH}: the certification seed manifest's "
            "draw procedure must be frozen in the spec at FROZEN_v1 (C6-A3); no draw procedure is "
            "invented here",
            CampaignRefusal.DRAW_PROCEDURE_MISSING,
        ) from None
    if not isinstance(procedure, str) or not procedure.strip():
        raise CampaignError(
            f"{DRAW_PROCEDURE_PATH} must be a non-empty procedure description, got {procedure!r}",
            CampaignRefusal.DRAW_PROCEDURE_MISSING,
        )
    manifest = SeedManifest(
        manifest_id=manifest_id,
        frozen_at=frozen_at,
        blocks=_blocks_for_shape(shape),
        campaigns_per_design=shape.certification_campaigns_per_design,
        calibration_campaigns_per_design=shape.calibration_campaigns_per_design,
        designs=shape.designs,
        construction=f"{SEED_BLOCK_CONSTRUCTION} (spec procedure: {procedure})",
    )
    manifest.disjointness()
    return manifest


@dataclass(frozen=True, slots=True)
class FrozenManifestIdentity:
    """The frozen certification seed manifest's identity, as the spec pins it (C0b)."""

    manifest_id: str
    frozen_at: str
    sha256: str


def frozen_manifest_identity(spec: Any) -> FrozenManifestIdentity:
    """Read the frozen manifest's identity from the spec (the C6-A3 read-and-refuse pattern).

    Until C0b fills the three leaves at ``FROZEN_v1``, **every** run of a campaign path refuses
    here: a manifest whose id, freeze instant and canonical digest are not pinned by the frozen
    spec is not the frozen manifest of PD39, and an unpinned identity is never invented from a CLI
    default.

    Raises:
        CampaignError: a leaf is absent, unresolved or empty (``MANIFEST_NOT_FROZEN``).
    """
    fields: dict[str, str] = {}
    missing: list[str] = []
    for name, path in FROZEN_MANIFEST_PATHS:
        try:
            value = spec.value(path)
        except KeyError:
            missing.append(path)
            continue
        text = "" if value is None else str(value)
        if not text.strip():
            missing.append(path)
            continue
        fields[name] = text
    if missing:
        raise CampaignError(
            f"the search spec carries no {missing}: the certification seed manifest's identity "
            "(its id, its freeze instant and its canonical sha256) is frozen in the spec at "
            "FROZEN_v1 (C6-A3's pattern; plan C6; PD39) and a campaign never runs against an "
            "unpinned manifest",
            CampaignRefusal.MANIFEST_NOT_FROZEN,
        )
    return FrozenManifestIdentity(
        manifest_id=fields["manifest_id"],
        frozen_at=fields["frozen_at"],
        sha256=fields["sha256"],
    )


def require_manifest_identity(
    manifest: SeedManifest, identity: FrozenManifestIdentity
) -> SeedManifest:
    """The drawn manifest must be exactly the frozen one: id, freeze instant and canonical digest.

    Raises:
        CampaignError: any of the three differs from the spec's pin (``SEED_MANIFEST_MISMATCH``);
            a redrawn or mutated manifest is never presented as the frozen one.
    """
    drawn = {
        "manifest_id": manifest.manifest_id,
        "frozen_at": manifest.frozen_at,
        "sha256": manifest.sha256(),
    }
    pinned = {
        "manifest_id": identity.manifest_id,
        "frozen_at": identity.frozen_at,
        "sha256": identity.sha256,
    }
    differing = sorted(name for name in pinned if pinned[name] != drawn[name])
    if differing:
        raise CampaignError(
            "the drawn manifest differs from the frozen spec pins "
            f"{[path for name, path in FROZEN_MANIFEST_PATHS if name in differing]} in "
            f"{differing}: pinned {pinned}, drawn {drawn}; the certification runs the frozen "
            "manifest, never a redrawn one (PD39)",
            CampaignRefusal.SEED_MANIFEST_MISMATCH,
        )
    return manifest


def unused_seed_probe(manifest: SeedManifest, seed: int, *, expects: str | None = None) -> str:
    """The seed's ``(block, design)``, or a refusal when it belongs to no block.

    This is how a campaign proves its seed came from the frozen manifest (plan C6: "a campaign
    manifest seeded from the frozen seed block"):

    Raises:
        CampaignError: the seed is in no block, or it is in the block the caller did not expect.
    """
    found = manifest.block_of(seed)
    if found is None:
        raise CampaignError(
            f"the seed {seed} is in no block of the frozen manifest {manifest.manifest_id}",
            CampaignRefusal.SEED_MANIFEST_MISMATCH,
        )
    if expects is not None and found[0] != expects:
        raise CampaignError(
            f"the seed {seed} belongs to the {found[0]} block, not to {expects}",
            CampaignRefusal.SEED_MANIFEST_MISMATCH,
        )
    return f"{found[0]}/{found[1]}"


def seed_blocks_from_spec(spec: Any, *, first_seed: int = 100_000) -> ManifestShape:
    """The manifest shape read from the spec's frozen leaves (no count is invented).

    ``nulls.principal_designs`` (PD38), ``nulls.campaigns_per_design`` ([G p.25, 35]) and
    ``seeds.calibration_campaigns_per_design`` (PD39) supply the design set and the two counts.

    Raises:
        KeyError: a leaf is missing or unresolved.
    """
    designs: Any = spec.value("nulls.principal_designs")
    per_design: Any = spec.value("nulls.campaigns_per_design")
    calibration: Any = spec.value("seeds.calibration_campaigns_per_design")
    if not isinstance(designs, (list, tuple)) or not all(isinstance(d, str) for d in designs):
        raise CampaignError(
            f"nulls.principal_designs must be a list of design ids, got {designs!r}",
            CampaignRefusal.SEED_MANIFEST_MISMATCH,
        )
    return ManifestShape(
        designs=tuple(str(design) for design in designs),
        certification_campaigns_per_design=int(per_design),
        calibration_campaigns_per_design=int(calibration),
        first_seed=first_seed,
    )


def as_mapping(manifest: SeedManifest) -> Mapping[str, Any]:
    """The manifest mapping (a convenience for a caller that stores the receipt)."""
    return manifest.to_mapping()


def from_mapping(document: Mapping[str, Any]) -> SeedManifest:
    """Rebuild a manifest from its mapping (the fixture's own small manifest included).

    Raises:
        CampaignError: the mapping's blocks are not the two declared blocks of every design.
    """
    designs = tuple(str(design) for design in document["designs"])
    blocks_document = document["blocks"]
    if not isinstance(blocks_document, Mapping):
        raise CampaignError(
            "a manifest's blocks are a mapping of block -> design -> seeds",
            CampaignRefusal.SEED_MANIFEST_MISMATCH,
        )
    blocks: dict[str, dict[str, tuple[int, ...]]] = {}
    for block in (CALIBRATION, CERTIFICATION):
        block_document = blocks_document.get(block)
        if not isinstance(block_document, Mapping):
            raise CampaignError(
                f"the manifest carries no {block} block",
                CampaignRefusal.SEED_MANIFEST_MISSING,
            )
        blocks[block] = {
            design: tuple(int(seed) for seed in block_document[design]) for design in designs
        }
    return SeedManifest(
        manifest_id=str(document["manifest_id"]),
        frozen_at=str(document["frozen_at"]),
        blocks=blocks,
        campaigns_per_design=int(document["campaigns_per_design"]),
        calibration_campaigns_per_design=int(document["calibration_campaigns_per_design"]),
        designs=designs,
        construction=str(document.get("construction", SEED_BLOCK_CONSTRUCTION)),
    )


def sequence_of(seeds: Sequence[int]) -> tuple[int, ...]:
    """A seed sequence as a tuple (the manifest's stored order is the draw order)."""
    return tuple(int(seed) for seed in seeds)
