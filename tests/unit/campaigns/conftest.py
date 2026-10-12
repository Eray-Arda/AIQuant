"""Shared fixtures of the C6 tests (the fixture spec, the fixture documents and a registry).

``pyproject.toml`` sets ``--import-mode=importlib``, under which a sibling helper module is not
importable by name, so this conftest makes its own directory importable (the only path it adds) and
then imports :mod:`support`; the helper holds the fixture-spec builder the test modules share.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import C6_FIXTURES, fixtures, frozen_fixture_spec

from aiquant.registry.sqlite_events import Registry
from aiquant.search.spec import SearchSpec

CLOCK = datetime(2026, 10, 12, 9, 0, 46, tzinfo=UTC)


@pytest.fixture(scope="session")
def c6() -> dict[str, dict[str, Any]]:
    """Every C6 fixture document (the checked artefacts; never edited by this work package)."""
    return dict(fixtures())


@pytest.fixture(scope="session")
def fixture_dir() -> Path:
    """The C6 hand-fixture directory."""
    return C6_FIXTURES


@pytest.fixture(scope="session")
def frozen_spec() -> SearchSpec:
    """The FROZEN fixture spec (the real tree with the declared overrides)."""
    return frozen_fixture_spec()


@pytest.fixture
def registry(tmp_path: Path) -> Registry:
    """An in-temporary-file registry with an injected clock (C1's own test pattern)."""
    return Registry(tmp_path / "campaigns.sqlite3", clock=lambda: CLOCK)
