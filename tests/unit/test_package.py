"""Smoke test: the package imports and exposes a version (WP0 scaffold)."""

import calendar
import importlib

import aiquant


def test_import_and_version() -> None:
    assert isinstance(aiquant.__version__, str)
    assert aiquant.__version__ == "0.0.1"


def test_calendar_subpackage_does_not_shadow_stdlib() -> None:
    """aiquant.calendar must coexist with the stdlib calendar module (plan section 4)."""
    ours = importlib.import_module("aiquant.calendar")
    assert ours.__name__ == "aiquant.calendar"
    assert ours is not calendar
    assert callable(calendar.monthrange)
