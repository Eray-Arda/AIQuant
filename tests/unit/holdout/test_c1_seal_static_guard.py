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


def _access_context_constructions(source: str) -> list[int]:
    """The line numbers of direct ``AccessContext(...)`` calls in ``source``."""
    tree = ast.parse(source)
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        named = (isinstance(func, ast.Name) and func.id == "AccessContext") or (
            isinstance(func, ast.Attribute) and func.attr == "AccessContext"
        )
        if named:
            lines.append(node.lineno)
    return lines


def test_search_side_modules_build_contexts_through_the_role_constructors() -> None:
    """Role governance is structural: search-side code never builds a context directly.

    The role-specific constructors (:meth:`AccessContext.for_proposer`, ``for_evaluator``,
    ``for_final_reviewer``) and the ``(role, declared region)`` capability table are the only
    sanctioned way to obtain a context, so a search-side module cannot hand-pick a region string
    for a role that the `[G p.26]` limits do not grant.
    """
    offenders = [
        f"{path.relative_to(SRC)}:{line} calls AccessContext(...)"
        for path in _modules()
        for line in _access_context_constructions(path.read_text(encoding="utf-8"))
    ]
    assert offenders == [], (
        "modules outside aiquant/holdout/ must use AccessContext.for_proposer / for_evaluator / "
        f"for_final_reviewer, not construct a context directly: {offenders}"
    )


def test_the_context_constructor_guard_is_not_vacuous() -> None:
    """A planted direct construction is detected; the sanctioned constructors are not."""
    planted = "ctx = AccessContext(role=AccessRole.PROPOSER, declared_region=Region.DISCOVERY)\n"
    assert _access_context_constructions(planted) == [1]
    sanctioned = "ctx = AccessContext.for_proposer(calendar)\n"
    assert _access_context_constructions(sanctioned) == []


def test_the_sealed_module_is_the_only_holder() -> None:
    """``holdout/seal.py`` itself defines the root, and it is the only definition."""
    definitions = [
        path.relative_to(SRC)
        for path in SRC.rglob("*.py")
        if "SEALED_RESULTS_ROOT: Final" in path.read_text(encoding="utf-8")
    ]
    assert definitions == [Path("holdout") / "seal.py"]
    assert str(SEALED_RESULTS_ROOT).endswith("sealed-results")
