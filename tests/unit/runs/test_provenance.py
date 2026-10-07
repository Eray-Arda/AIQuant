"""Code commit and source digest (a throw-away git repository, no network)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aiquant.runs.errors import RunnerError
from aiquant.runs.provenance import PROVENANCE_PATHS, code_commit, source_digest


def git(repo: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603  (constant argument vector, no shell)
        ["git", "-C", str(repo), *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "t@example.invalid")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / "src" / "aiquant").mkdir(parents=True)
    (tmp_path / "src" / "aiquant" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("x\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def test_scope_names_the_code_and_the_spec() -> None:
    assert "src/aiquant" in PROVENANCE_PATHS
    assert "specs/calibration_spec.yaml" in PROVENANCE_PATHS


def test_clean_tree_gives_the_head(repo: Path) -> None:
    assert code_commit(repo) == git(repo, "rev-parse", "HEAD")
    (repo / "README.md").write_text("changed outside the scope\n", encoding="utf-8")
    assert code_commit(repo) == git(repo, "rev-parse", "HEAD")


def test_dirty_code_is_refused_unless_allowed(repo: Path) -> None:
    (repo / "src" / "aiquant" / "mod.py").write_text("X = 2\n", encoding="utf-8")
    with pytest.raises(RunnerError, match="not committed"):
        code_commit(repo)
    assert code_commit(repo, allow_dirty=True) == git(repo, "rev-parse", "HEAD") + "-dirty"


def test_untracked_code_counts_as_dirty(repo: Path) -> None:
    (repo / "src" / "aiquant" / "new.py").write_text("Y = 1\n", encoding="utf-8")
    with pytest.raises(RunnerError, match=r"new\.py"):
        code_commit(repo)


def test_git_failure_is_an_error_not_a_placeholder(tmp_path: Path) -> None:
    with pytest.raises(RunnerError, match="cannot determine the code commit"):
        code_commit(tmp_path / "not-a-repo")


def test_source_digest_follows_the_content_and_not_the_order(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("A = 1\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("B = 1\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored\n", encoding="utf-8")
    first = source_digest(tmp_path)
    assert first == source_digest(tmp_path)
    (tmp_path / "notes.txt").write_text("still ignored\n", encoding="utf-8")
    assert source_digest(tmp_path) == first
    (tmp_path / "sub" / "b.py").write_text("B = 2\n", encoding="utf-8")
    assert source_digest(tmp_path) != first
    assert len(first) == 64
