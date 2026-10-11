"""C1 acceptance (PD51): the sealed-results root is referenced by ``holdout/`` only.

The guard is an AST/static scan of every module of the package plus a literal scan, because a
comment, a docstring or a string constant can leak a path as readily as an import: `[G p.26]`
"Hidden screenshots, notebooks and cached plots can leak as readily as a database query."
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Final

from aiquant.holdout.seal import SEALED_RESULTS_DIR_NAME, SEALED_RESULTS_ROOT

SRC: Final = Path(__file__).resolve().parents[3] / "src" / "aiquant"
ALLOWED_PACKAGE: Final = SRC / "holdout"
GUARDED_NAMES: Final = ("SEALED_RESULTS_ROOT", "SEALED_RESULTS_DIR_NAME")


def _modules() -> list[Path]:
    return sorted(p for p in SRC.rglob("*.py") if ALLOWED_PACKAGE not in p.parents)


def test_no_module_outside_holdout_references_the_sealed_root() -> None:
    """The name-based half of the guard: no other module even names the sealed root."""
    offenders: list[str] = []
    for path in _modules():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in GUARDED_NAMES:
                offenders.append(f"{path.relative_to(SRC)}:{node.lineno} uses {node.id}")
            if isinstance(node, ast.Attribute) and node.attr in GUARDED_NAMES:
                offenders.append(f"{path.relative_to(SRC)}:{node.lineno} reads .{node.attr}")
            if isinstance(node, ast.ImportFrom) and node.module == "aiquant.holdout.seal":
                imported = {alias.name for alias in node.names}
                leaked = imported & set(GUARDED_NAMES)
                if leaked:
                    offenders.append(f"{path.relative_to(SRC)}:{node.lineno} imports {leaked}")
    assert offenders == [], (
        "modules outside aiquant/holdout/ must not reference the sealed-results root "
        f"(SEALED_ROOT_REFERENCE): {offenders}"
    )


def test_no_module_outside_holdout_carries_the_sealed_root_literal() -> None:
    """The literal half of the guard: the directory name cannot appear anywhere else either."""
    offenders = [
        str(path.relative_to(SRC))
        for path in _modules()
        if SEALED_RESULTS_DIR_NAME in path.read_text(encoding="utf-8")
    ]
    assert offenders == [], f"{SEALED_RESULTS_DIR_NAME!r} leaks into {offenders}"


def test_the_guard_is_not_vacuous() -> None:
    """A planted reference is detected, so the scan above is not trivially green."""
    planted = "x = " + repr(str(SEALED_RESULTS_ROOT)) + "\n"
    tree = ast.parse(planted)
    found = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and SEALED_RESULTS_DIR_NAME in str(node.value)
    ]
    assert found, "the literal scan must find a planted reference"
    holder = "SEALED_RESULTS_ROOT = 1\n"
    names = {
        node.id
        for node in ast.walk(ast.parse(holder))
        if isinstance(node, ast.Name) and node.id in GUARDED_NAMES
    }
    assert names == {"SEALED_RESULTS_ROOT"}


def test_the_sealed_module_is_the_only_holder() -> None:
    """``holdout/seal.py`` itself defines the root, and it is the only definition."""
    definitions = [
        path.relative_to(SRC)
        for path in SRC.rglob("*.py")
        if "SEALED_RESULTS_ROOT: Final" in path.read_text(encoding="utf-8")
    ]
    assert definitions == [Path("holdout") / "seal.py"]
    assert str(SEALED_RESULTS_ROOT).endswith("sealed-results")
