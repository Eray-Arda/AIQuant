"""Adapter commit string and the benchmark CLI's refusal to run unidentified."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from aiquant.adapters.acquire_benchmarks import main
from aiquant.adapters.errors import AdapterError
from aiquant.adapters.provenance import adapter_commit, utc_now


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), "-c", "user.email=t@example.test", "-c", "user.name=t", *args],  # noqa: S607
        check=True,
        capture_output=True,
    )


def test_adapter_commit_clean_and_dirty(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.txt").write_text("a")
    _git(tmp_path, "add", "a.txt")
    _git(tmp_path, "commit", "-q", "-m", "init")
    clean = adapter_commit(tmp_path)
    assert re.fullmatch(r"[0-9a-f]{40}", clean)
    (tmp_path / "a.txt").write_text("changed")
    dirty = adapter_commit(tmp_path)
    assert dirty == clean + "-dirty"


def test_adapter_commit_outside_a_repository_raises(tmp_path: Path) -> None:
    with pytest.raises(AdapterError, match="cannot determine adapter commit"):
        adapter_commit(tmp_path)


def test_utc_now_is_timezone_aware_utc() -> None:
    now = utc_now()
    assert now.tzinfo is not None
    assert now.utcoffset() is not None
    assert now.utcoffset().total_seconds() == 0  # type: ignore[union-attr]


def test_cli_refuses_without_user_agent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("AIQUANT_USER_AGENT", raising=False)
    assert main([]) == 2
    assert "--user-agent" in capsys.readouterr().err
