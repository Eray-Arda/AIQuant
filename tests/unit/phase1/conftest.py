"""Shared fixtures of the P2 tests: a short-span frozen spec, a synthetic panel and a registry.

``pyproject.toml`` sets ``--import-mode=importlib``, under which a sibling helper module is not
importable by name, so this conftest makes its own directory importable (the only path it adds) and
then imports :mod:`p2_support` (a uniquely named module: a bare ``support`` would collide with the
campaigns suite's own helper, whose conftest inserts its directory into the same ``sys.path``). The
helper holds the fixture-spec builder and the synthetic real-shaped panel the modules share, and no
test of this package reads ``data/``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p2_support import short_span_spec, synthetic_panel

from aiquant.phase1.site import PanelTables, SyntheticFixture
from aiquant.search.spec import SearchSpec


@pytest.fixture(scope="module")
def frozen_short_span(tmp_path_factory: pytest.TempPathFactory) -> tuple[SearchSpec, Path]:
    """The FROZEN fixture spec with the synthetic panel's own (short) locked span."""
    return short_span_spec(tmp_path_factory.mktemp("p2-spec"))


@pytest.fixture(scope="module")
def frozen_short_span_with_room(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[SearchSpec, Path]:
    """The same FROZEN spec with a declared hypothesis ceiling that can pay for three rounds.

    §16.1: the declared ceiling is hard, so a scenario that asks a campaign for three rounds of
    twelve proposals must **declare** room for 36 admissions (the override goes through the real
    loader; the ceiling is a spec value, never a runtime argument).
    """
    return short_span_spec(tmp_path_factory.mktemp("p2-spec-room"), max_hypotheses=60)


@pytest.fixture(scope="module")
def synthetic(
    tmp_path_factory: pytest.TempPathFactory, frozen_short_span: tuple[SearchSpec, Path]
) -> tuple[PanelTables, SyntheticFixture, Path]:
    """The built synthetic real-shaped panel, its input fixture and its written root."""
    spec, spec_path = frozen_short_span
    return synthetic_panel(tmp_path_factory.mktemp("p2-panel"), spec=spec, spec_path=spec_path)
