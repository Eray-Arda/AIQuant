"""Loading and comparison helpers for the WP12 hand fixtures (read-only; never edited).

``tests/fixtures/hand/wp12/`` is written by the fixture author and locked by its ``MANIFEST.sha256``
(D46, D118). The metric functions are built to its values, so every test here compares on the EXACT
fraction or the exact square (``SCHEMA.md`` section 1): never on a float, never with a tolerance.
The fixtures are hand values, so a mismatch is a code defect, not a reason to loosen anything.
"""

from __future__ import annotations

import pathlib
from fractions import Fraction
from typing import Any

import yaml

from aiquant.recon import compare

FIXTURE_DIR = pathlib.Path(__file__).resolve().parents[2] / "fixtures" / "hand" / "wp12"

FILES = (
    "00_inputs.yaml",
    "01_alignment.yaml",
    "02_metrics.yaml",
    "03_rolling.yaml",
    "04_bootstrap.yaml",
    "05_portfolio_conventions.yaml",
    "06_constituents.yaml",
    "07_units.yaml",
)


def load(name: str) -> dict[str, Any]:
    """Parse one fixture file (YAML safe subset; months stay quoted strings, SCHEMA section 1)."""
    document = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise TypeError(f"{name} must hold a mapping")
    return document


def fraction(node: Any) -> Fraction:
    """The exact fraction of a fixture number node (``fraction`` or ``exact_square``)."""
    if isinstance(node, str):
        return Fraction(node)
    if isinstance(node, dict):
        for key in ("fraction", "exact_square"):
            if key in node:
                return Fraction(str(node[key]))
    raise TypeError(f"not a fixture number: {node!r}")


def is_refusal(node: Any) -> bool:
    """Whether a fixture node is a refusal (``{status: not_computable, code: ...}``)."""
    return isinstance(node, dict) and node.get("status") == "not_computable"


def observations(
    months: dict[str, Any], *, with_state: bool = True
) -> dict[str, compare.Observation]:
    """The fixture's month records as :class:`compare.Observation` values."""
    out: dict[str, compare.Observation] = {}
    for month, record in months.items():
        value = record.get("value")
        state = record.get("state", "labelled_defined") if with_state else "labelled_defined"
        out[month] = compare.Observation(
            month=month,
            value=None if value is None else fraction(value),
            reason=record.get("reason"),
            label=record.get("label"),
            state=state,
        )
    return out


def series(nodes: list[Any]) -> list[Fraction]:
    """A list of fixture number nodes as exact fractions."""
    return [fraction(node) for node in nodes]


def refusal_code(value: Any) -> str:
    """The code of a fixture refusal node, failing loudly on anything else."""
    if not isinstance(value, compare.Refusal):
        raise AssertionError(f"expected a refusal, got {value!r}")
    return value.code


def assert_sd(label: str, variance: Any, node: Any) -> None:
    """Assert an exact VARIANCE against an ``sd_*`` fixture node.

    ``SCHEMA.md`` section 1 gives a standard deviation as ``exact_square`` (the variance itself,
    when the square is not rational) or in the rational form when the sd is rational. The function
    under test returns the variance, so the rational form is compared through its square.
    """
    if is_refusal(node):
        assert refusal_code(variance) == node["code"], f"{label}: {variance!r} != {node['code']}"
        return
    if "exact_square" in node:
        assert variance == Fraction(node["exact_square"]), f"{label}: {variance!r}"
        return
    want = fraction(node)
    assert variance == want * want, f"{label}: {variance!r} != {want}**2"


def assert_metric(label: str, got: Any, node: Any) -> None:
    """Assert a metric against its fixture node on the exact value or the exact refusal code.

    A rational node (``fraction``) is compared to the value itself; a ``SignedSquare`` is compared
    through its exact square and its sign; an ``exact_square`` node is the square of the value, so a
    plain rational metric (a variance) is compared to it directly.
    """
    if is_refusal(node):
        assert refusal_code(got) == node["code"], f"{label}: {got!r} != {node['code']}"
        return
    if "exact_square" in node:
        want = Fraction(node["exact_square"])
        if isinstance(got, compare.SignedSquare):
            assert got.square == want, f"{label}.square: {got.square} != {want}"
            assert got.negative == (node.get("sign") == "negative"), f"{label}: wrong sign"
        else:
            assert got == want, f"{label}: {got!r} != {want}"
        return
    want = fraction(node)
    if isinstance(got, compare.SignedSquare):
        assert got.square == want * want, f"{label}.square: {got.square} != {want}**2"
        assert got.negative == (want < 0), f"{label}: wrong sign"
        return
    assert got == want, f"{label}: {got!r} != {want}"
