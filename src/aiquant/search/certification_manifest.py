"""The certification seed-manifest drawer and its frozen identity (C0b; PD39; C6-A3/C6-R13).

PD39 fixes the certification seed block's discipline ("any seed shared across blocks invalidates
the certification") and [G p.25] fixes the freeze order ("Separate calibration seeds from
certification seeds … Then evaluate untouched certification seeds"). C6's
``aiquant.campaigns.seeds`` owns the mechanics: ``seed_blocks_from_spec`` reads the designs and
counts from the frozen leaves,
``draw_manifest`` reads the declared draw procedure from ``seeds.certification_draw_procedure``
(refusing with ``DRAW_PROCEDURE_MISSING`` when the spec carries none) and builds the manifest, and
``FrozenManifestIdentity``/``require_manifest_identity`` read and enforce the identity C0b pins.

This module is the C0b side of that contract and **forks nothing**: it calls those functions, adds
the two declared identity inputs (``manifest_id``, ``frozen_at`` — no default is ever invented),
composes the canonical draw-procedure text from C6's own construction constants, verifies that the
drawn blocks realize exactly what the procedure text promises, and renders the three spec-leaf
values. ``require_round_trip`` is the phase-2 self-check: C6's own readers must accept the filled
spec and re-derive the pinned identity.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from aiquant.campaigns.seeds import (
    CALIBRATION,
    CERTIFICATION,
    DRAW_PROCEDURE_PATH,
    FROZEN_MANIFEST_PATHS,
    SEED_BLOCK_CONSTRUCTION,
    FrozenManifestIdentity,
    ManifestShape,
    SeedManifest,
    draw_manifest,
    frozen_manifest_identity,
    require_manifest_identity,
    seed_blocks_from_spec,
)
from aiquant.search.spec import SearchSpec

__all__ = [
    "IDENTITY_LEAF_PATHS",
    "DrawnCertificationManifest",
    "draw_certification_manifest",
    "draw_procedure_text",
    "identity_fills",
    "require_round_trip",
]

#: The three spec leaves C6-R13 pins the manifest's identity in (C6's own paths).
IDENTITY_LEAF_PATHS: Final[tuple[str, ...]] = tuple(path for _, path in FROZEN_MANIFEST_PATHS)


class CertificationManifestError(ValueError):
    """A C0b drawer refusal: an identity input missing, or a drawn block contradicting the text."""


@dataclass(frozen=True, slots=True)
class DrawnCertificationManifest:
    """The drawn manifest, the shape it was drawn from and its frozen identity."""

    manifest: SeedManifest
    shape: ManifestShape
    identity: FrozenManifestIdentity

    def as_mapping(self) -> Mapping[str, Any]:
        """The artifact body: the shape, the identity and the manifest's canonical JSON."""
        blocks: dict[str, dict[str, list[int]]] = {}
        for block in (CALIBRATION, CERTIFICATION):
            rows: dict[str, list[int]] = {}
            for design in self.shape.designs:
                row = self.manifest.block(block, design)
                rows[design] = [row.first, row.last, row.step]
            blocks[block] = rows
        return {
            "schema": "c0b_certification_seed_manifest_v1",
            "identity": {
                "manifest_id": self.identity.manifest_id,
                "frozen_at": self.identity.frozen_at,
                "sha256": self.identity.sha256,
            },
            "shape": {
                "designs": list(self.shape.designs),
                "certification_campaigns_per_design": self.shape.certification_campaigns_per_design,
                "calibration_campaigns_per_design": self.shape.calibration_campaigns_per_design,
                "first_seed": self.shape.first_seed,
                "separation": self.shape.separation,
            },
            "canonical_json": self.manifest.canonical_json(),
            "blocks": blocks,
        }


def draw_procedure_text(shape: ManifestShape) -> str:
    """The declared draw-procedure text, composed from C6's own construction constants.

    The text names the construction C6's :data:`SEED_BLOCK_CONSTRUCTION` implements and the exact
    arithmetic progressions the shape produces, so the frozen spec's leaf cannot describe a
    construction other than the one the code draws; :func:`_verify_draw_matches_text` re-checks the
    drawn blocks against it.
    """
    return (
        f"{SEED_BLOCK_CONSTRUCTION} (C6-A3): for each design in the spec's nulls.principal_designs "
        "order (index i from 0), the calibration block is the "
        f"{shape.calibration_campaigns_per_design} seeds first_seed + i*1000 + k and the "
        f"certification block the {shape.certification_campaigns_per_design} seeds first_seed + "
        f"{shape.separation} + i*1000 + k (k = 0..count-1, step 1), first_seed = "
        f"{shape.first_seed}, step 1; the manifest is drawn once after the procedure freeze and "
        "its identity is pinned "
        "by seeds.certification_manifest_{id,frozen_at,sha256} (PD39)"
    )


def _verify_draw_matches_text(manifest: SeedManifest, shape: ManifestShape) -> None:
    """The drawn blocks must realize exactly the declared progressions (no silent C6 drift).

    Raises:
        CertificationManifestError: a block's seeds are not the declared arithmetic progression.
    """
    for index, design in enumerate(shape.designs):
        for block, base, count in (
            (CALIBRATION, shape.first_seed, shape.calibration_campaigns_per_design),
            (
                CERTIFICATION,
                shape.first_seed + shape.separation,
                shape.certification_campaigns_per_design,
            ),
        ):
            expected = tuple(base + index * 1000 + offset for offset in range(count))
            actual = manifest.seeds(block, design)
            if actual != expected:
                raise CertificationManifestError(
                    f"the drawn {block} block of {design!r} is {actual[:3]}… "
                    f"({len(actual)} seeds), not the declared progression starting {expected[0]} "
                    f"({len(expected)} seeds); the spec's draw-procedure text would be a lie and "
                    "the identity is refused rather than pinned (C6-A3)"
                )


def draw_certification_manifest(
    spec: SearchSpec, *, manifest_id: str, frozen_at: str
) -> DrawnCertificationManifest:
    """Draw the certification manifest from the spec's declared procedure and identity inputs.

    Args:
        spec: the loaded search spec (either status: the freeze gate is the caller's).
        manifest_id: the manifest's declared identity (CLI-required; never defaulted).
        frozen_at: the declared freeze instant (a quoted UTC instant; never a clock read).

    Raises:
        CertificationManifestError: an identity input is missing.
        CampaignError: C6's own refusals — ``DRAW_PROCEDURE_MISSING`` (the spec carries no draw
            procedure: the C6-A3 read-and-refuse) or ``SEED_REUSED_ACROSS_BLOCKS``.
    """
    if not isinstance(manifest_id, str) or not manifest_id.strip():
        raise CertificationManifestError(
            "the certification manifest's identity needs a declared manifest_id "
            "(C6-R13: the CLI has no default identity)"
        )
    if not isinstance(frozen_at, str) or not frozen_at.strip():
        raise CertificationManifestError(
            "the certification manifest's identity needs a declared frozen_at instant "
            "(C6-R13: the CLI has no default identity)"
        )
    shape = seed_blocks_from_spec(spec)
    manifest = draw_manifest(spec, shape, frozen_at=frozen_at, manifest_id=manifest_id)
    _verify_draw_matches_text(manifest, shape)
    identity = FrozenManifestIdentity(
        manifest_id=manifest.manifest_id, frozen_at=manifest.frozen_at, sha256=manifest.sha256()
    )
    return DrawnCertificationManifest(manifest=manifest, shape=shape, identity=identity)


def identity_fills(drawn: DrawnCertificationManifest) -> Mapping[str, str]:
    """The three identity leaf values (C6-R13's pins), keyed by their spec paths."""
    return {
        "seeds.certification_manifest_id": drawn.identity.manifest_id,
        "seeds.certification_manifest_frozen_at": drawn.identity.frozen_at,
        "seeds.certification_manifest_sha256": drawn.identity.sha256,
    }


def require_round_trip(spec: SearchSpec) -> FrozenManifestIdentity:
    """C6's own readers must accept the frozen spec and re-derive the pinned identity.

    This is the C0b self-check (``specs/c0b_design.md`` C0b-11): ``frozen_manifest_identity``
    reads the three pins (refusing ``MANIFEST_NOT_FROZEN`` when absent), the manifest is re-drawn
    from the **filled** spec and ``require_manifest_identity`` refuses any difference
    (``SEED_MANIFEST_MISMATCH``).

    Raises:
        CampaignError: C6's refusals, unchanged.
    """
    identity = frozen_manifest_identity(spec)
    shape = seed_blocks_from_spec(spec)
    drawn = draw_manifest(
        spec, shape, frozen_at=identity.frozen_at, manifest_id=identity.manifest_id
    )
    require_manifest_identity(drawn, identity)
    return identity


#: Re-exported so a caller reads the leaf path from C6's own constant, not a copy.
DRAW_PROCEDURE_LEAF: Final = DRAW_PROCEDURE_PATH
