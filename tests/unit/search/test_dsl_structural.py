"""The structural guards: the DSL refuses host-language surfaces, and the compiler is pure.

[G p.27]: "Reject ... unrestricted code execution, filesystem/network access". The refusal is
**structural**, not a runtime sandbox: the grammar has no production for host constructs, the
operator vocabulary is a closed table, the compile path calls no dynamic code and performs no I/O,
and the one module that reads a file is the limits loader (which reads the frozen spec and nothing
else). These tests assert the properties on the source tree and at run time.
"""

from __future__ import annotations

import ast
import builtins
import importlib
import pkgutil
import socket
from pathlib import Path

import pytest

from aiquant.search.dsl import (
    DslRefusalError,
    Refusal,
    RefusalCode,
    load_limits,
    try_compile_source,
)

REPO = Path(__file__).resolve().parents[3]
PACKAGE_DIR = REPO / "src" / "aiquant" / "search" / "dsl"
SPEC = REPO / "specs" / "search_spec.yaml"

#: Builtins a DSL compiler must never reach for.
FORBIDDEN_CALLS = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "open",
        "getattr",
        "setattr",
        "globals",
        "locals",
        "input",
        "breakpoint",
    }
)
#: Modules that would open a filesystem or network surface.
FORBIDDEN_IMPORTS = frozenset(
    {
        "os",
        "socket",
        "subprocess",
        "shutil",
        "tempfile",
        "urllib",
        "http",
        "requests",
        "ftplib",
        "ctypes",
        "importlib",
        "pickle",
        "shelve",
    }
)
#: Attribute names that read or write a file handle.
FORBIDDEN_ATTRIBUTES = frozenset(
    {"read_text", "read_bytes", "write_text", "write_bytes", "open", "urlopen", "connect"}
)
#: The one module of the package that may touch a file (it reads the frozen spec for the limits).
FILE_IO_MODULE = "limits.py"


def dsl_modules() -> list[Path]:
    """Every module of the DSL sub-package."""
    return sorted(PACKAGE_DIR.glob("*.py"))


def test_the_package_has_the_expected_modules() -> None:
    """The layout the design doc fixes (grammar, types, canonical, compiler, limits, library)."""
    names = {path.name for path in dsl_modules()}
    assert names == {
        "__init__.py",
        "canonical.py",
        "compiler.py",
        "errors.py",
        "grammar.py",
        "library.py",
        "limits.py",
        "types.py",
    }


def test_no_module_calls_a_dynamic_code_builtin() -> None:
    """No module calls ``eval``/``exec``/``__import__``/``open``/``compile``/``getattr``."""
    offenders: list[str] = []
    for path in dsl_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in FORBIDDEN_CALLS
            ):
                offenders.extend([f"{path.name}:{node.lineno} calls {node.func.id}"])
    assert offenders == []


def test_no_module_imports_a_filesystem_or_network_module() -> None:
    """No module imports a filesystem or network module."""
    offenders: list[str] = []
    for path in dsl_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in FORBIDDEN_IMPORTS:
                        offenders.append(f"{path.name}: imports {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                if root in FORBIDDEN_IMPORTS:
                    offenders.append(f"{path.name}: imports from {node.module}")
    assert offenders == []


def test_only_the_limits_module_reads_a_file() -> None:
    """``limits.load_limits`` is the single file-reading entry point (design doc section 6.2)."""
    offenders: list[str] = []
    for path in dsl_modules():
        if path.name == FILE_IO_MODULE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRIBUTES:
                offenders.append(f"{path.name}:{node.lineno} calls .{node.attr}")  # noqa: PERF401
    assert offenders == []
    limits_source = (PACKAGE_DIR / FILE_IO_MODULE).read_text(encoding="utf-8")
    assert "load_search_spec" in limits_source


def test_every_module_imports_without_side_effects() -> None:
    """Importing the sub-package exposes the whole public surface (no import-time I/O)."""
    package = importlib.import_module("aiquant.search.dsl")
    for module in pkgutil.iter_modules([str(PACKAGE_DIR)]):
        importlib.import_module(f"aiquant.search.dsl.{module.name}")
    assert callable(package.compile_source)
    assert package.CompiledProgram is not None


def test_the_compile_path_performs_no_io(monkeypatch: pytest.MonkeyPatch) -> None:
    """With ``open`` and sockets disabled, compiling still works -- so nothing is accessed."""
    limits = load_limits(SPEC)

    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("the compile path must not touch the filesystem or the network")

    monkeypatch.setattr(builtins, "open", boom)
    monkeypatch.setattr(socket, "socket", boom)
    from aiquant.search.dsl import compile_source

    program = compile_source("strategy: s\nscore: rank(momentum(close, days=30))\n", limits=limits)
    assert program.canonical_hash.startswith("sha256:")


def test_dsl_sources_cannot_reach_a_host_surface() -> None:
    """Every host surface of the reject table is refused with its class code."""
    limits = load_limits(SPEC)
    cases = {
        'score: read_csv("/etc/passwd")': RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
        'score: http_get("https://example.com/p")': RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
        "score: os.system('ls')": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
        "score: eval('1')": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
        "mask: join(a, on=b, direction=forward) > 0": RefusalCode.FUTURE_DEPENDENT_JOIN,
        'score: "literal"': RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    }
    for source, code in cases.items():
        outcome = try_compile_source(source, limits=limits)
        assert isinstance(outcome, Refusal), source
        assert outcome.code is code, source
        assert outcome.refused_at.value == "parse"


def test_a_refusal_produces_no_object_and_is_repeatable() -> None:
    """No partial compiled object; two refusals of one source are identical."""
    limits = load_limits(SPEC)
    first = try_compile_source("score: trailing_mean(close, days=45)", limits=limits)
    second = try_compile_source("score: trailing_mean(close, days=45)", limits=limits)
    assert isinstance(first, Refusal)
    assert first == second
    from aiquant.search.dsl import compile_source

    with pytest.raises(DslRefusalError) as caught:
        compile_source("score: trailing_mean(close, days=45)", limits=limits)
    assert caught.value.refusal == first
