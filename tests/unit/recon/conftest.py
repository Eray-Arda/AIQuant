"""Shared loading of the WP12 hand fixtures for the reconciliation tests (read-only).

``tests/fixtures/hand/wp12/`` is manifest-locked and owned by the fixture author (D46, D118): the
tests never write to it. The helper module is registered in ``sys.modules`` here (the house
importlib convention, ``tests/unit/factors/test_wp11_*.py``) so every test in this directory can
``import wp12_fixture`` without a package ``__init__.py``.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load(name: str, path: Path) -> None:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)


_load("wp12_fixture", Path(__file__).resolve().with_name("wp12_fixture.py"))
