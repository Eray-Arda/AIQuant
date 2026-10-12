"""C6 acceptance: the PD50 power cells and the C6-A2 ratification.

The fixture's grid, its decision boundary (the point rule needs k >= 80; LB(80) = 0.7227997503290864
so the 0.65 floor cannot bind) and its fully worked CI exemplar (k = 84) are reproduced exactly, and
one fixture-scale power run over the C5 planted world recovers a strong plant while recovering
nothing at the zero plant ("a detector that finds every tiny effect probably leaks").
"""

from __future__ import annotations

import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import frozen_fixture_spec, limits_for

from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.phases import POWER_PHASE, PhaseConfig, run_phase
from aiquant.campaigns.power import (
    PowerRule,
    clopper_pearson_interval,
    clopper_pearson_lower,
    clopper_pearson_upper,
    power_cell,
    power_grid_from_spec,
    render_interval_end,
    render_recovery,
)
from aiquant.campaigns.runner import CampaignSettings
from aiquant.campaigns.seeds import ManifestShape, draw_manifest
from aiquant.search.stats.numeric import StatisticInputError
from aiquant.search.stats.spec import C4Parameters

COMMIT = "0" * 40


def _settings() -> CampaignSettings:
    spec = frozen_fixture_spec()
    return CampaignSettings.from_spec(
        spec,
        spec_path="specs/search_spec.yaml",
        code_commit=COMMIT,
        limits=limits_for(spec),
        parameters=C4Parameters.from_search_spec(spec),
        scale="fixture_scale",
    )


def _manifest(designs: tuple[str, ...] = ("planted_edge",)) -> Any:
    spec = frozen_fixture_spec()
    return draw_manifest(
        spec,
        ManifestShape(
            designs=designs,
            certification_campaigns_per_design=100,
            calibration_campaigns_per_design=20,
        ),
        frozen_at="2026-10-12T00:00:00Z",
        manifest_id="SEED-C6-POWER-0001",
    )


# ------------------------------------------------------------------------------- the cell rule
def test_the_grid_shape_is_the_fixture_grid(c6: dict[str, Any]) -> None:
    """PD46/PD50: 5 multipliers x 2 horizons = 10 cells, 100 runs each, Clopper-Pearson."""
    shape = c6["01_seeds_calibration_power"]["power_cells"]["shape"]["values"]
    assert shape["multipliers"] == ["0", "1/2", "1", "2", "4"]
    assert shape["horizons_days"] == ["1", "5"]
    assert shape["cells"] == 10
    assert shape["runs_per_cell"] == 100
    assert shape["planted_runs_total"] == 1000
    assert shape["ci_method"] == "clopper_pearson"
    assert shape["recovery_measured"] is None
    spec = frozen_fixture_spec()
    grid = power_grid_from_spec(
        spec,
        {(text, int(horizon)): 50 for text in ("0", "0.5", "1", "2", "4") for horizon in (1, 5)},
    )
    assert len(grid.cells) == 10
    applicable = [cell for cell in grid.cells if cell.pass_rule_applies]
    assert [(cell.planted_multiple_of_merne, cell.horizon_days) for cell in applicable] == [
        ("1", 1),
        ("1", 5),
    ]


def test_the_decision_boundary_at_100_runs(c6: dict[str, Any]) -> None:
    """C6-A2: the point rule decides; the interval's floor cannot bind at 100 runs."""
    boundary = c6["01_seeds_calibration_power"]["power_cells"][
        "recovery_decision_boundary_at_n_100"
    ]["values"]
    assert boundary["point_rule_min_k"] == 80
    assert render_interval_end(clopper_pearson_lower(80, 100)) == boundary["lb_at_80"]
    assert render_interval_end(clopper_pearson_lower(79, 100)) == boundary["lb_at_79"]
    for k in (72, 73, 74):
        assert render_interval_end(clopper_pearson_lower(k, 100)) == boundary[f"lb_at_{k}"]
    smallest = next(k for k in range(1, 101) if clopper_pearson_lower(k, 100) >= Decimal("0.65"))
    assert smallest == boundary["smallest_k_with_lb_at_least_0_65"]
    assert boundary["ci_floor_is_slack_at_n_100"] is True
    rule = PowerRule(
        point_recovery_min=Fraction(4, 5),
        ci_lower_bound_min=Fraction(13, 20),
        applies_at="1x MERNE",
        weaker_cells_informational=True,
    )
    assert power_cell("1", 1, 80, 100, rule=rule).passes is True
    assert power_cell("1", 1, 79, 100, rule=rule).passes is False
    assert power_cell("0.5", 1, 100, 100, rule=rule).passes is False  # weaker cell: informational


def test_the_worked_ci_exemplar(c6: dict[str, Any]) -> None:
    """The fixture's one fully worked cell: k = 84 of 100, both bounds re-solved exactly."""
    exemplar = c6["01_seeds_calibration_power"]["power_cells"]["worked_ci_exemplar"]
    values = exemplar["values"]
    lower, upper = clopper_pearson_interval(values["recovered_k"], values["runs"])
    assert render_interval_end(lower) == values["ci_lower"]
    assert render_interval_end(upper) == values["ci_upper"]
    assert render_recovery(values["recovered_k"], values["runs"]) == values["recovery"]
    assert render_interval_end(lower) == values["ci_lower"]
    assert clopper_pearson_lower(0, 100) == 0
    assert render_interval_end(clopper_pearson_upper(0, 100)) == "0.0295130496070399"
    assert render_interval_end(clopper_pearson_lower(100, 100)) == "0.9704869503929601"
    assert clopper_pearson_upper(100, 100) == 1
    assert render_interval_end(Decimal(0)) == "0.00"
    assert render_interval_end(Decimal(1)) == "1.00"


def test_an_impossible_count_is_refused() -> None:
    """A cell with more recoveries than runs is not a measurement (C4's numeric rule)."""
    with pytest.raises(StatisticInputError, match="not an observable count"):
        clopper_pearson_interval(101, 100)


# ------------------------------------------------------------------- a real fixture-scale run
@pytest.mark.parametrize(
    ("multiplier", "expected_recovery"),
    [("0", "0.00"), ("1", "1.00")],
)
def test_the_power_cells_recover_a_strong_plant_and_not_a_zero_plant(
    tmp_path: Path, multiplier: str, expected_recovery: str
) -> None:
    """A run at 1x MERNE promotes; a run at the zero plant does not ([G p.25]; PD50)."""
    settings = _settings()
    manifest = _manifest()
    result = run_phase(
        PhaseConfig(
            settings=settings,
            phase=POWER_PHASE,
            seed_manifest=manifest,
            designs=("planted_edge",),
            out_dir=tmp_path,
            campaigns_per_design=2,
            power_runs_per_cell=2,
            merne=Fraction(1, 100),
            workers=1,
            scale="fixture_scale",
        )
    )
    assert result.power is not None
    cells = {
        (cell.planted_multiple_of_merne, cell.horizon_days): cell for cell in result.power.cells
    }
    strong = cells[(multiplier, 1)]
    assert strong.recovery == expected_recovery
    weak = cells[(multiplier, 5)]
    assert weak.recovery == expected_recovery
    assert strong.pass_rule_applies is (multiplier == "1")
    # the floor is reported as context, never applied (C6-A2)
    context = result.power.floor_context()
    assert context["ci_lower_bound_min_is_the_test"] is False
    assert context["ratification"] == "C6-A2"
    if multiplier == "1":
        assert result.power.pass_at_1x_merne is True
    # the zero cell promotes nothing: the campaign error stays empty
    if multiplier == "0":
        zero_cells = [cell for cell in result.power.cells if cell.planted_multiple_of_merne == "0"]
        assert zero_cells
        assert all(cell.recovered == 0 for cell in zero_cells)


def test_a_power_run_without_merne_refuses(tmp_path: Path) -> None:
    """PD46: the grid is sized against the measured effect, never against an invented one."""
    spec = frozen_fixture_spec()
    settings = CampaignSettings.from_spec(
        spec,
        spec_path="specs/search_spec.yaml",
        code_commit=COMMIT,
        limits=limits_for(spec),
        parameters=C4Parameters.from_search_spec(spec),
        scale="fixture_scale",
    )
    config = PhaseConfig(
        settings=settings,
        phase=POWER_PHASE,
        seed_manifest=_manifest(),
        designs=("planted_edge",),
        out_dir=tmp_path,
        campaigns_per_design=1,
        power_runs_per_cell=1,
        merne=None,
        workers=1,
        scale="fixture_scale",
    )

    class _NoMerne:
        """A spec whose MERNE leaf is unresolved (the DRAFT shape), for the refusal test."""

        def __init__(self, inner: Any) -> None:
            self._inner = inner
            self.sha256 = inner.sha256

        def value(self, dotted: str) -> Any:
            if dotted.startswith("merne.merne_value") or dotted.startswith(
                "merne.measured_daily_cost_drag"
            ):
                raise KeyError(dotted)
            return self._inner.value(dotted)

    settings_without_merne = CampaignSettings.from_spec(
        _NoMerne(spec),  # type: ignore[arg-type]
        spec_path="specs/search_spec.yaml",
        code_commit=COMMIT,
        limits=limits_for(spec),
        parameters=C4Parameters.from_search_spec(spec),
        scale="fixture_scale",
    )
    with pytest.raises(CampaignError) as excinfo:
        run_phase(
            PhaseConfig(
                settings=settings_without_merne,
                phase=config.phase,
                seed_manifest=config.seed_manifest,
                designs=config.designs,
                out_dir=config.out_dir,
                campaigns_per_design=1,
                power_runs_per_cell=1,
                merne=None,
                workers=1,
                scale="fixture_scale",
            )
        )
    assert excinfo.value.code == CampaignRefusal.MERNE_NOT_FROZEN
