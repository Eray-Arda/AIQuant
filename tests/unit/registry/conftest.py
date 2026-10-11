"""Shared loader for the C1 fixture-backed tests.

The fixtures live in ``tests/fixtures/hand/c1/`` and are owned by the fixture author: this WP never
edits them. Loading them here (rather than restating any value) is what makes these tests a
reproduction rather than a second copy.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

C1_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "c1"

C1_FILE_NAMES = (
    "00_inputs",
    "01_state_machine",
    "02_record_groups",
    "03_receipt_and_seal",
    "04_counts_and_budget",
    "05_migration_invariant",
)


def load_c1(name: str) -> dict[str, Any]:
    """Load one C1 fixture document by its base name."""
    text = (C1_DIR / f"{name}.yaml").read_text(encoding="utf-8")
    loaded = yaml.safe_load(text)
    assert isinstance(loaded, dict)
    return loaded


@pytest.fixture(scope="session")
def c1() -> dict[str, dict[str, Any]]:
    """Every C1 fixture document, keyed by base name."""
    return {name: load_c1(name) for name in C1_FILE_NAMES}
