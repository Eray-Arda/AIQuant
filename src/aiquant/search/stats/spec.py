"""The frozen C4 values, read from ``specs/search_spec.yaml`` (no number is invented in code).

Every threshold the statistics use is a leaf of the 0C search spec with its own ``source`` string
([G] page or the ``PDn`` label). This module reads them through :mod:`aiquant.search.spec`, so a
receipt resolves the exact spec bytes (canonical-JSON SHA-256) that produced a statistic's
parameters. The module performs **no other I/O** -- it is the one file of the sub-package allowed to
read anything, which ``tests/unit/search/test_c4_region.py`` pins by name.

Campaign use requires ``FROZEN_v1``; the loader's own refusal
(:func:`aiquant.search.spec.require_frozen`) owns that gate, and C6 calls it. A DRAFT spec may be
read here for tests and diagnostics: the values are the same leaves in either status."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from aiquant.search.spec import DEFAULT_SPEC_PATH, SearchSpec, load_search_spec

__all__ = ["C4Parameters", "load_c4_parameters"]


def _fraction(value: object, *, what: str) -> Fraction:
    """A quoted decimal or ``a/b`` string as an exact :class:`~fractions.Fraction`."""
    if isinstance(value, bool):
        raise TypeError(f"{what}: a boolean is not a fraction")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        return Fraction(value)
    raise TypeError(f"{what}: expected a quoted decimal string, got {type(value).__name__}")


def _int(value: object, *, what: str) -> int:
    """A quoted or plain integer as an ``int`` (the spec's non-integer rule forbids floats)."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise TypeError(f"{what}: expected an integer, got {type(value).__name__}")
    if isinstance(value, str):
        if not value.lstrip("-").isdigit():
            raise TypeError(f"{what}: {value!r} is not an integer")
        return int(value)
    return value


def _int_tuple(value: object, *, what: str) -> tuple[int, ...]:
    """A sequence of integers (a list or tuple leaf) as a tuple."""
    if isinstance(value, (list, tuple)):
        return tuple(_int(item, what=what) for item in value)
    raise TypeError(f"{what}: expected a sequence, got {type(value).__name__}")


def _fraction_tuple(value: object, *, what: str) -> tuple[Fraction, ...]:
    """A sequence of exact fractions (the clustering thresholds) as a tuple."""
    if isinstance(value, (list, tuple)):
        return tuple(_fraction(item, what=what) for item in value)
    raise TypeError(f"{what}: expected a sequence, got {type(value).__name__}")


def _bool(value: object, *, what: str) -> bool:
    """A boolean leaf (the spec writes ``true``/``false``)."""
    if not isinstance(value, bool):
        raise TypeError(f"{what}: expected a boolean, got {type(value).__name__}")
    return value


def _text_tuple(value: object, *, what: str) -> tuple[str, ...]:
    """A sequence of strings (the ``cpcv.stored_per_split`` field names) as a tuple."""
    if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
        return tuple(str(item) for item in value)
    raise TypeError(f"{what}: expected a sequence of strings, got {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class C4Parameters:
    """The C4 statistics' frozen parameters, each from ``specs/search_spec.yaml`` with a source."""

    spec_status: str
    spec_sha256: str
    block_lengths_days: tuple[int, ...]
    diagnostic_repetitions: int
    finalist_repetitions: int
    alpha_one_sided: Fraction
    pbo_blocks: int
    pbo_half_splits: int
    pbo_expand_blocks: int
    pbo_expand_half_splits: int
    pbo_expand_min_block_days: int
    pbo_warning_gate: Fraction
    cpcv_groups: int
    cpcv_test_groups: int
    cpcv_splits: int
    cpcv_paths: int
    cpcv_min_group_months: int
    cpcv_stored_per_split: tuple[str, ...]
    cpcv_dispersion: str
    clustering_thresholds: tuple[Fraction, ...]
    primary_family_definition: str
    pooled_bound_role: str
    decided_per_design: bool
    pilot_label_horizon_days: int
    embargo_fraction: Fraction
    embargo_floor_days: int
    campaign_error_upper_95_max: Fraction
    fresh_null_campaigns_per_design: int
    final_bootstrap_repetitions: int

    @classmethod
    def from_search_spec(cls, spec: SearchSpec) -> C4Parameters:
        """Read every C4 leaf from a validated spec (any status; the freeze gate is C6's).

        Raises:
            KeyError: a required leaf is missing or unresolved.
            TypeError: a leaf has the wrong shape (a YAML float where the spec requires a quoted
                decimal, for instance).
        """
        value = spec.value
        return cls(
            spec_status=str(value("metadata.status")),
            spec_sha256=spec.sha256,
            block_lengths_days=_int_tuple(
                value("bootstrap.block_lengths_days"), what="bootstrap.block_lengths_days"
            ),
            diagnostic_repetitions=_int(
                value("bootstrap.diagnostic_repetitions"), what="bootstrap.diagnostic_repetitions"
            ),
            finalist_repetitions=_int(
                value("bootstrap.finalist_repetitions"), what="bootstrap.finalist_repetitions"
            ),
            alpha_one_sided=_fraction(
                value("primary_test.alpha_one_sided"), what="primary_test.alpha_one_sided"
            ),
            pbo_blocks=_int(value("pbo.blocks"), what="pbo.blocks"),
            pbo_half_splits=_int(value("pbo.half_splits"), what="pbo.half_splits"),
            pbo_expand_blocks=_int(value("pbo.expand_blocks"), what="pbo.expand_blocks"),
            pbo_expand_half_splits=_int(
                value("pbo.expand_half_splits"), what="pbo.expand_half_splits"
            ),
            pbo_expand_min_block_days=_int(
                value("pbo.expand_only_if_min_block_days"), what="pbo.expand_only_if_min_block_days"
            ),
            pbo_warning_gate=_fraction(value("pbo.warning_gate"), what="pbo.warning_gate"),
            cpcv_groups=_int(value("cpcv.groups"), what="cpcv.groups"),
            cpcv_test_groups=_int(value("cpcv.test_groups"), what="cpcv.test_groups"),
            cpcv_splits=_int(value("cpcv.splits"), what="cpcv.splits"),
            cpcv_paths=_int(value("cpcv.paths"), what="cpcv.paths"),
            cpcv_min_group_months=_int(
                value("cpcv.min_group_months"), what="cpcv.min_group_months"
            ),
            cpcv_stored_per_split=_text_tuple(
                value("cpcv.stored_per_split"), what="cpcv.stored_per_split"
            ),
            cpcv_dispersion=str(value("cpcv.dispersion")),
            clustering_thresholds=_fraction_tuple(
                value("dsr.clustering_thresholds"), what="dsr.clustering_thresholds"
            ),
            primary_family_definition=str(value("primary_test.family_definition_0c")),
            pooled_bound_role=str(value("nulls.pooled_bound_role")),
            decided_per_design=_bool(
                value("certification.decided_per_design"), what="decided_per_design"
            ),
            pilot_label_horizon_days=_int(
                value("purge_embargo.pilot_label_horizon_days"),
                what="purge_embargo.pilot_label_horizon_days",
            ),
            embargo_fraction=_fraction(
                value("purge_embargo.embargo_fraction"), what="purge_embargo.embargo_fraction"
            ),
            embargo_floor_days=_int(
                value("purge_embargo.embargo_floor_days"), what="purge_embargo.embargo_floor_days"
            ),
            campaign_error_upper_95_max=_fraction(
                value("certification.campaign_error_upper_95_max"),
                what="certification.campaign_error_upper_95_max",
            ),
            fresh_null_campaigns_per_design=_int(
                value("nulls.campaigns_per_design"), what="nulls.campaigns_per_design"
            ),
            final_bootstrap_repetitions=_int(
                value("certification.final_bootstrap_repetitions"),
                what="certification.final_bootstrap_repetitions",
            ),
        )

    def frozen_values_hash(self) -> str:
        """The artifact name of the values' origin, for a receipt (spec bytes + sha256)."""
        return f"specs/search_spec.yaml@{self.spec_sha256}"


def load_c4_parameters(path: Path | str = DEFAULT_SPEC_PATH) -> C4Parameters:
    """Read the C4 parameters from a spec file (default: ``specs/search_spec.yaml``)."""
    return C4Parameters.from_search_spec(load_search_spec(path))
