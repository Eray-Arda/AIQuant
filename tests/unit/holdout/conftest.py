"""Shared loader for the C1 holdout/seal tests (the same fixtures the registry tests use)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

C1_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "c1"


def load_c1(name: str) -> dict[str, Any]:
    """Load one C1 fixture document by its base name."""
    loaded = yaml.safe_load((C1_DIR / f"{name}.yaml").read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


@pytest.fixture(scope="session")
def c1() -> dict[str, dict[str, Any]]:
    """The C1 fixtures the seal suite reproduces (inputs, receipts, counts, migration)."""
    return {
        name: load_c1(name)
        for name in (
            "00_inputs",
            "01_state_machine",
            "02_record_groups",
            "03_receipt_and_seal",
            "04_counts_and_budget",
            "05_migration_invariant",
        )
    }
