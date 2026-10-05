"""The hindsight audit (W06 layer 2, the only code allowed to read the future) is isolated.

The join path (``aiquant.pit.statement_versions`` and everything it imports inside ``aiquant``)
must never import ``aiquant.pit.hindsight``; a decision, a factor or a portfolio built on the join
therefore cannot depend on the audit by accident. The graph is checked statically (``ast``) and at
runtime (a fresh interpreter).
"""

from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
from pathlib import Path

HINDSIGHT = "aiquant.pit.hindsight"
JOIN_ENTRY = "aiquant.pit.statement_versions"
PIT_DIR = Path(__file__).resolve().parents[2] / "src" / "aiquant" / "pit"


def _source_of(module: str) -> Path | None:
    """File of an ``aiquant`` module (a package resolves to its ``__init__.py``)."""
    relative = Path(*module.split("."))
    base = PIT_DIR.parents[1] / relative
    if (base / "__init__.py").is_file():
        return base / "__init__.py"
    if base.with_suffix(".py").is_file():
        return base.with_suffix(".py")
    return None


def _direct_imports(module: str) -> set[str]:
    """``aiquant`` modules imported by ``module`` (any statement, also inside functions)."""
    path = _source_of(module)
    assert path is not None, module
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    is_package = path.name == "__init__.py"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name.split(".")[0] == "aiquant")
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = module.split(".")
                anchor = parts if is_package else parts[:-1]
                base_parts = anchor[: len(anchor) - (node.level - 1)]
                base = ".".join([*base_parts, *(node.module.split(".") if node.module else [])])
            else:
                base = node.module or ""
            if base.split(".")[0] != "aiquant":
                continue
            found.add(base)
            # ``from pkg import sub`` may import the submodule ``pkg.sub``
            found.update(
                f"{base}.{a.name}" for a in node.names if _source_of(f"{base}.{a.name}") is not None
            )
    return found


def _closure(entry: str) -> set[str]:
    """Every ``aiquant`` module executed when ``entry`` is imported (parent packages included)."""
    seen: set[str] = set()
    todo = [entry]
    while todo:
        module = todo.pop()
        if module in seen or _source_of(module) is None:
            continue
        seen.add(module)
        parts = module.split(".")
        todo.extend(".".join(parts[:i]) for i in range(1, len(parts)))  # parent packages
        todo.extend(_direct_imports(module))
    return seen


def test_the_join_path_never_imports_the_hindsight_audit() -> None:
    closure = _closure(JOIN_ENTRY)
    assert JOIN_ENTRY in closure  # the walk is not vacuous
    assert "aiquant.pit.model" in closure
    assert "aiquant.pit" in closure  # the package __init__ runs too
    assert HINDSIGHT not in closure, sorted(closure)


def test_no_other_module_of_the_pit_package_imports_the_hindsight_audit() -> None:
    importers = [
        path.name
        for path in sorted(PIT_DIR.glob("*.py"))
        if path.name not in {"hindsight.py"}
        and HINDSIGHT in _direct_imports(f"aiquant.pit.{path.stem}".removesuffix(".__init__"))
    ]
    assert importers == []


def test_the_static_walk_sees_the_audit_when_it_is_imported() -> None:
    """Teeth: the same walk from the audit module does reach the join (and itself)."""
    closure = _closure(HINDSIGHT)
    assert JOIN_ENTRY in closure
    assert HINDSIGHT in closure
    # ... and a module that does import the audit is detected as an importer.
    assert JOIN_ENTRY in _direct_imports(HINDSIGHT)


def test_importing_the_join_in_a_fresh_interpreter_does_not_load_the_audit() -> None:
    code = (
        "import sys\n"
        "import aiquant.pit\n"
        "import aiquant.pit.statement_versions\n"
        f"assert {HINDSIGHT!r} not in sys.modules, 'the join path imported the audit'\n"
        "import aiquant.pit.hindsight\n"
        f"assert {HINDSIGHT!r} in sys.modules\n"
    )
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


def test_the_package_does_not_re_export_the_audit() -> None:
    import aiquant.pit as pit

    for name in ("hindsight_audit", "HindsightAudit", "HindsightCause"):
        assert not hasattr(pit, name), name
    assert importlib.util.find_spec(HINDSIGHT) is not None
