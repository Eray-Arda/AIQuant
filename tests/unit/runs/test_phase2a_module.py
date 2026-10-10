"""The structural boundary of the two paths: the phase-1 entry point never reaches phase 2a.

``specs/runner_design.md`` section 1 states the guarantee for phase 1: ``runs.phase1.run_phase1``
and every module it imports never use ``holding_period_returns``, ``academic_holding_result``,
``StaleMark``, ``TerminalEvent``, ``TerminalScenario``, ``LegReturns``, ``total_return``,
``daily_total_return``, ``monthly_returns`` or any engine module, and no phase-1 result type holds a
return. The phase-2a work package adds return code in ``runs.phase2a`` (and its CLI), so the
package-wide scan alone would be too coarse to say WHICH path a name belongs to: this test computes
the import closure of ``runs.phase1`` and asserts that it excludes both phase-2a modules and that no
module of the closure mentions a phase-1-forbidden identifier.

It does not replace or weaken the package-wide scan of ``test_runner_fixtures.py`` (which stays in
force for every ``runs/*.py`` file, phase 2a included).
"""

from __future__ import annotations

import ast
from pathlib import Path

import aiquant.runs as runs_package

FORBIDDEN = frozenset(
    {
        "holding_period_returns",
        "academic_holding_result",
        "StaleMark",
        "TerminalEvent",
        "TerminalScenario",
        "LegReturns",
        "HoldingPeriodReturns",
        "total_return",
        "daily_total_return",
        "monthly_returns",
        "one_period_total_return",
        "freeze_targets",
        "run_vector",
        "simulate",
    }
)
PACKAGE = "aiquant.runs"
PHASE1_ENTRY = f"{PACKAGE}.phase1"
PHASE2A_MODULES = (f"{PACKAGE}.phase2a", f"{PACKAGE}.performance_cli")

RUNS_DIR = Path(runs_package.__file__).parent
MODULE_PATHS = {f"{PACKAGE}.{path.stem}": path for path in sorted(RUNS_DIR.glob("*.py"))}


def _imported_runs_modules(tree: ast.Module) -> set[str]:
    """The ``aiquant.runs.*`` modules imported by one parsed module."""
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            if node.module == PACKAGE:
                imported.update(f"{PACKAGE}.{alias.name}" for alias in node.names)
            elif node.module.startswith(f"{PACKAGE}."):
                imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(
                alias.name for alias in node.names if alias.name.startswith(f"{PACKAGE}.")
            )
    return imported


def _closure(entry: str) -> tuple[set[str], list[str]]:
    """The import closure of ``entry`` inside the runs package and every engine import found."""
    seen: set[str] = set()
    engine_imports: list[str] = []
    pending = [entry]
    while pending:
        module = pending.pop()
        if module in seen or module not in MODULE_PATHS:
            continue
        seen.add(module)
        text = MODULE_PATHS[module].read_text(encoding="utf-8")
        tree = ast.parse(text)
        for node in ast.walk(tree):
            module_name = node.module if isinstance(node, ast.ImportFrom) else ""
            if module_name is not None and module_name.startswith("aiquant.engine"):
                engine_imports.append(f"{module}: {node.module}")
            elif isinstance(node, ast.Import):
                engine_imports.extend(
                    f"{module}: {alias.name}"
                    for alias in node.names
                    if alias.name.startswith("aiquant.engine")
                )
        pending.extend(_imported_runs_modules(tree))
    return seen, engine_imports


def _identifiers(path: Path) -> set[str]:
    """Every imported name, ``Name`` and ``Attribute`` of one module (the phase-1 scan rule)."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, (ast.ImportFrom, ast.Import)):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
    return found


def test_the_phase_2a_modules_exist_in_the_package() -> None:
    for module in PHASE2A_MODULES:
        assert module in MODULE_PATHS, f"{module} is not in the runs package"


def test_phase1_closure_does_not_reach_phase_2a() -> None:
    closure, engine_imports = _closure(PHASE1_ENTRY)
    assert PHASE1_ENTRY in closure
    assert f"{PACKAGE}.gate" in closure  # the closure is real, not empty
    assert engine_imports == []
    for module in PHASE2A_MODULES:
        assert module not in closure, f"{module} is reachable from the phase-1 entry point"


def test_no_module_of_the_phase1_closure_mentions_a_return_identifier() -> None:
    closure, _engine = _closure(PHASE1_ENTRY)
    offenders: dict[str, list[str]] = {}
    for module in sorted(closure):
        hit = _identifiers(MODULE_PATHS[module]) & FORBIDDEN
        if hit:
            offenders[module] = sorted(hit)
    assert offenders == {}
