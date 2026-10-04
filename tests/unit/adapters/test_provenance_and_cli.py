"""Adapter commit string and the benchmark CLI's refusal to run unidentified."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from aiquant.adapters import acquire_benchmarks
from aiquant.adapters.acquire_benchmarks import main
from aiquant.adapters.errors import AdapterError, ParseError
from aiquant.adapters.jkp import JkpAcquisition
from aiquant.adapters.provenance import PROVENANCE_PATHS, adapter_commit, utc_now


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), "-c", "user.email=t@example.test", "-c", "user.name=t", *args],  # noqa: S607
        check=True,
        capture_output=True,
    )


def _repo(root: Path) -> Path:
    """A repo with one committed file inside every provenance-scoped directory and one outside."""
    root.mkdir()
    _git(root, "init", "-q")
    for rel in (*PROVENANCE_PATHS, "docs"):
        (root / rel).mkdir(parents=True)
        (root / rel / "f.txt").write_text("a")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    return root


def test_adapter_commit_clean_is_the_plain_sha(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "r")
    assert re.fullmatch(r"[0-9a-f]{40}", adapter_commit(repo))
    assert adapter_commit(repo, allow_dirty=True) == adapter_commit(repo)  # clean: no suffix


@pytest.mark.parametrize("scoped", PROVENANCE_PATHS)
def test_dirty_adapter_code_is_refused_unless_explicitly_allowed(
    tmp_path: Path, scoped: str
) -> None:
    repo = _repo(tmp_path / "r")
    clean = adapter_commit(repo)
    (repo / scoped / "f.txt").write_text("changed")
    with pytest.raises(AdapterError, match="--allow-dirty") as info:
        adapter_commit(repo)
    assert f"{scoped}/f.txt" in str(info.value)
    assert adapter_commit(repo, allow_dirty=True) == clean + "-dirty"


def test_untracked_and_staged_files_in_scope_count_as_dirty(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "r")
    (repo / PROVENANCE_PATHS[0] / "new.py").write_text("x = 1")
    with pytest.raises(AdapterError, match="not committed"):
        adapter_commit(repo)
    _git(repo, "add", ".")
    with pytest.raises(AdapterError, match="not committed"):
        adapter_commit(repo)


def test_changes_outside_the_scope_do_not_make_the_commit_dirty(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "r")
    clean = adapter_commit(repo)
    (repo / "docs" / "f.txt").write_text("changed")
    (repo / "src" / "aiquant" / "engine").mkdir(parents=True)
    (repo / "src" / "aiquant" / "engine" / "e.py").write_text("y = 2")
    assert adapter_commit(repo) == clean
    assert adapter_commit(repo, allow_dirty=True) == clean


def test_provenance_scope_is_adapters_storage_registry() -> None:
    assert PROVENANCE_PATHS == (
        "src/aiquant/adapters",
        "src/aiquant/storage",
        "src/aiquant/registry",
    )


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


def _cli_args(tmp_path: Path, repo: Path, *extra: str) -> list[str]:
    return [
        "--user-agent",
        "aiquant-tests (offline)",
        "--registry",
        str(tmp_path / "reg.sqlite"),
        "--raw-root",
        str(tmp_path / "raw"),
        "--repo-root",
        str(repo),
        "--min-interval-s",
        "0",
        *extra,
    ]


def test_cli_refuses_dirty_adapter_code_without_allow_dirty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "r")
    (repo / PROVENANCE_PATHS[0] / "f.txt").write_text("changed")
    called: list[str] = []
    monkeypatch.setattr(acquire_benchmarks, "acquire_jkp", lambda *a, **k: called.append("jkp"))
    assert main(_cli_args(tmp_path, repo, "--only", "jkp")) == 2
    assert "--allow-dirty" in capsys.readouterr().err
    assert called == []  # nothing was acquired


def test_cli_allow_dirty_records_the_dirty_suffix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "r")
    (repo / PROVENANCE_PATHS[0] / "f.txt").write_text("changed")
    monkeypatch.setattr(acquire_benchmarks, "acquire_jkp", lambda *a, **k: JkpAcquisition((), ()))
    assert main(_cli_args(tmp_path, repo, "--only", "jkp", "--allow-dirty")) == 0
    assert re.search(r"adapter_commit=[0-9a-f]{40}-dirty", capsys.readouterr().out)


def test_cli_continues_after_a_failed_source_and_exits_nonzero_at_the_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "r")
    order: list[str] = []

    def french_fails(*args: object, **kwargs: object) -> None:
        order.append("french")
        raise ParseError("bad layout")

    def osap_crashes(*args: object, **kwargs: object) -> None:
        order.append("osap")
        raise RuntimeError("unexpected crash")  # not an AdapterError: must not stop the run

    def jkp_succeeds(*args: object, **kwargs: object) -> JkpAcquisition:
        order.append("jkp")
        return JkpAcquisition((), ())

    monkeypatch.setattr(acquire_benchmarks, "acquire_french", french_fails)
    monkeypatch.setattr(acquire_benchmarks, "acquire_osap", osap_crashes)
    monkeypatch.setattr(acquire_benchmarks, "acquire_jkp", jkp_succeeds)
    status = main(_cli_args(tmp_path, repo))
    captured = capsys.readouterr()
    assert order == ["french", "osap", "jkp"]  # every source was attempted
    assert status == 1
    assert "FAILED french: ParseError: bad layout" in captured.err
    assert "FAILED osap: RuntimeError" in captured.err
    assert "== jkp" in captured.out


def test_cli_exit_is_zero_when_every_selected_source_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "r")
    monkeypatch.setattr(acquire_benchmarks, "acquire_jkp", lambda *a, **k: JkpAcquisition((), ()))
    assert main(_cli_args(tmp_path, repo, "--only", "jkp")) == 0
