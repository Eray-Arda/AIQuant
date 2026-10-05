"""WP7 test wiring: bind the shared persistent-release store (``tests/conftest.py``) to each
test module as the module attribute ``PIT`` (D35)."""

from __future__ import annotations

from typing import Any

import pytest


@pytest.fixture(scope="module", autouse=True)
def _bind_pit_store(request: pytest.FixtureRequest, pit_store: Any) -> Any:
    """Expose the session store to each test module as ``PIT``."""
    request.module.PIT = pit_store
    return pit_store
