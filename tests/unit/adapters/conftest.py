"""Shared fixtures for the WP5 adapter tests (offline; synthetic data only)."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest

from aiquant.adapters.http import HttpClient, HttpClientConfig
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.snapshot import SnapshotStore

_SYNTHETIC = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic" / "wp5"
_PB1_SYNTHETIC = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic" / "pb1"


def _load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_synthetic() -> ModuleType:
    return _load_module("wp5_synthetic_data", _SYNTHETIC / "synthetic_data.py")


@pytest.fixture(scope="session")
def syn() -> ModuleType:
    """The synthetic-data builder module."""
    return _load_synthetic()


@pytest.fixture(scope="session")
def pb1_syn() -> ModuleType:
    """Deterministic builders and recorded samples for the PB1 Binance archive tests."""
    return _load_module("pb1_synthetic_data", _PB1_SYNTHETIC / "synthetic_data.py")


@pytest.fixture
def synthetic_dir() -> Path:
    return _SYNTHETIC


class FakeClock:
    """Deterministic monotonic clock whose ``sleep`` advances time and records the delay."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def fixed_now() -> datetime:
    return datetime(2026, 10, 4, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def make_client(clock: FakeClock) -> Iterator[object]:
    """Factory: ``make_client(handler, **config_overrides)`` -> HttpClient on a MockTransport."""
    created: list[HttpClient] = []

    def factory(handler: object, **overrides: object) -> HttpClient:
        params: dict[str, object] = {"user_agent": "aiquant-tests (offline)", "min_interval_s": 0.0}
        params.update(overrides)
        config = HttpClientConfig(**params)  # type: ignore[arg-type]
        client = HttpClient(
            config,
            transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )
        created.append(client)
        return client

    yield factory
    for client in created:
        client.close()


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SnapshotStore]:
    registry = Registry(tmp_path / "registry.sqlite")
    yield SnapshotStore(registry, tmp_path / "raw")
    registry.close()


@pytest.fixture(scope="module", autouse=True)
def _bind_pit_store(request: pytest.FixtureRequest, pit_store: Any) -> Any:
    """Expose the session persistent-release store (``tests/conftest.py``) as ``PIT`` (D35)."""
    request.module.PIT = pit_store
    return pit_store
