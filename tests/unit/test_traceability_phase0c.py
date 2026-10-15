"""Phase 0C traceability acceptance (plan_phase0a section 3.3, extended by C0a).

The WP0 acceptance test requires every threshold in later work packages to appear in
``docs/traceability.md`` with a page reference or the frozen-default label, and every provision to
map to a module and a test. This module extends the check to the 0C rows:

* the 0C threshold block (H91+) is contiguous, every row's source is a ``[G p.N]`` citation, a
  ``PDn`` label carrying "user review pending", or a ``Dn``/``En`` id;
* every dotted path in an H91+ parameter cell resolves to a leaf of ``specs/search_spec.yaml``, and
  **every number-valued leaf** of the spec is listed by some 0C row;
* the 0C provision block (T140+) is contiguous, every row carries a page, a module and a test
  location, the cited pages cover every [G] page used by C0 (20-28 and 32-35), and the section-2 C3
  row (the [G p.3] per-trial-rate correction) is discharged by a page-3 0C row;
* the two C0b blocks (H123/H124) carry the measured values C0b froze on 2026-10-15 - each row
  cites its spec leaves' values verbatim - and T140 records the completed lock.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from aiquant.search.spec import iter_parameters, load_search_spec

REPO = Path(__file__).resolve().parents[2]
TRACEABILITY = REPO / "docs/traceability.md"
SPEC = REPO / "specs/search_spec.yaml"

_H_ROW = re.compile(r"(?m)^\|\s*(H\d+)\s*\|(.*)$")
_T_ROW = re.compile(r"(?m)^\|\s*(T\d+)\s*\|(.*)$")
_PATH_TOKEN = re.compile(r"[a-z_][a-z_0-9]*(?:\.[a-z_0-9]+)+")
_PAGE = re.compile(r"(?<![\w.])(\d{1,2})(?![\w.])")

_H0C_MARKER = "Phase 0C rows (H91+)"
_T0C_MARKER = "## 5. Phase 0C provisions (C0a"
_C0_PAGES = frozenset(range(20, 29)) | frozenset(range(32, 36))


def _cells(rest: str, width: int) -> list[str]:
    """The markdown cells of one register row (``rest`` is the text after the id cell)."""
    parts = [cell.strip() for cell in rest.split("|")]
    assert parts, f"row has no cells: {rest!r}"
    assert parts[-1] == "", f"row does not end with a table pipe: {rest!r}"
    cells = parts[:-1]
    assert len(cells) == width, f"expected {width} cells, got {len(cells)}: {rest!r}"
    return cells


def _rows(
    pattern: re.Pattern[str], text: str, skip_before: str, width: int
) -> list[tuple[int, list[str]]]:
    """Rows of one register block, taken after the marker that introduces it."""
    start = text.index(skip_before)
    return [
        (int(match.group(1)[1:]), _cells(match.group(2), width))
        for match in pattern.finditer(text, start)
    ]


def _is_number(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, str):
        return re.fullmatch(r"-?\d+(\.\d+)?", value) is not None
    if isinstance(value, list):
        return bool(value) and all(_is_number(item) for item in value)
    return False


@pytest.fixture(scope="module")
def text() -> str:
    return TRACEABILITY.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def h0c(text: str) -> list[tuple[int, list[str]]]:
    return _rows(_H_ROW, text, _H0C_MARKER, width=5)


@pytest.fixture(scope="module")
def t0c(text: str) -> list[tuple[int, list[str]]]:
    return _rows(_T_ROW, text, _T0C_MARKER, width=6)


def test_the_registers_stay_contiguous_and_continue_at_the_pd48_re_read(
    text: str, h0c: list[tuple[int, list[str]]], t0c: list[tuple[int, list[str]]]
) -> None:
    h_ids = [int(m.group(1)[1:]) for m in _H_ROW.finditer(text)]
    t_ids = [int(m.group(1)[1:]) for m in _T_ROW.finditer(text)]
    assert h_ids == list(range(1, len(h_ids) + 1)), "threshold ids are not contiguous"
    assert t_ids == list(range(1, len(t_ids) + 1)), "provision ids are not contiguous"
    # PD48: the continuation was re-read against the registers when PB0 landed (T139/H90 held)
    assert next(row[0] for row in h0c) == 91
    assert next(row[0] for row in t0c) == 140
    assert len(h0c) >= 30  # PD30-PD52 all appear
    assert len(t0c) >= 20


def test_the_p3_campaign_error_correction_is_discharged(
    text: str, t0c: list[tuple[int, list[str]]]
) -> None:
    """The plan requires the C3 [G p.3] correction (per-trial rate is not FDR) to be discharged."""
    rows: list[str] = []
    start = text.index("## 2. [G] versus [O] conflicts")
    for line in text[start:].splitlines():
        if line.startswith("| C3 |"):
            rows.append(line)
        elif rows and not line.startswith("|"):
            break
    assert len(rows) == 1, rows
    assert "Discharged in Phase 0C" in rows[0]
    page_3 = [row_id for row_id, cells in t0c if "3" in _PAGE.findall(cells[1])]
    assert page_3, "no 0C provision row cites [G p.3]"
    discharged = [row_id for row_id, cells in t0c if row_id in page_3 and "per-trial" in cells[0]]
    assert discharged, "the [G p.3] row does not carry the per-trial-rate provision"


def test_every_0c_threshold_source_is_cited_or_labelled(h0c: list[tuple[int, list[str]]]) -> None:
    for row_id, cells in h0c:
        parameter, value, source, owner, status = cells
        assert parameter, row_id
        assert value, row_id
        assert owner, row_id
        assert status, row_id
        cited = re.search(r"\[G p\.\d+", source) is not None
        labelled = re.search(r"\bPD\d+\b", source) is not None and ("user review pending" in source)
        decided = re.search(r"\b[DE]\d+\b", source) is not None
        assert cited or labelled or decided, f"H{row_id}: uncited source {source!r}"


def test_every_0c_h_row_path_resolves_and_every_number_leaf_is_covered(
    h0c: list[tuple[int, list[str]]],
) -> None:
    spec = load_search_spec(SPEC)
    leaves = {path for path, _ in iter_parameters(spec.tree)}
    covered: set[str] = set()
    for row_id, cells in h0c:
        paths = _PATH_TOKEN.findall(cells[0])
        assert paths, f"H{row_id}: the parameter cell lists no spec path: {cells[0]!r}"
        for path in paths:
            assert path in leaves, f"H{row_id}: {path!r} is not a leaf of specs/search_spec.yaml"
            covered.add(path)
    number_leaves = {
        path
        for path, node in iter_parameters(spec.tree)
        if "value" in node and _is_number(node["value"])
    }
    missing = sorted(number_leaves - covered)
    assert not missing, f"0C numbers without an H-row: {missing}"


def test_the_two_c0b_rows_carry_the_measured_values_the_spec_holds(
    h0c: list[tuple[int, list[str]]],
    t0c: list[tuple[int, list[str]]],
) -> None:
    """The phase-2 fill (2026-10-15): H123/H124 cite their leaves' frozen values; T140 is done.

    The rows are read against the **spec itself**, not a copy of the numbers: every leaf the row
    names must be resolved and its value must appear verbatim in the row's value cell, so a
    register that drifts from the frozen spec fails here.
    """
    c0b_rows = {row_id: cells for row_id, cells in h0c if row_id in (123, 124)}
    assert sorted(c0b_rows) == [123, 124]
    spec = load_search_spec(SPEC)
    unresolved_marks: set[str] = set()
    for row_id, cells in c0b_rows.items():
        parameter, value, _source, _owner, status = cells
        assert "C0B-MEASURED (no value)" not in value, row_id
        paths = _PATH_TOKEN.findall(parameter)
        assert paths, row_id
        for path in paths:
            node: Any = spec.tree
            for part in path.split("."):
                node = node[part]
            assert "unresolved" not in node, f"H{row_id}: {path} is still unresolved"
            assert str(node["value"]) in value, f"H{row_id}: {path}'s value is not in the row"
        assert "measured" in status, row_id
        assert "C0b" in status, row_id
    # the spec carries no C0B-MEASURED note any more (the marker is history, not state)
    for path, node in iter_parameters(spec.tree):
        if "C0B-MEASURED" in str(node.get("note", "")):
            unresolved_marks.add(path)
    assert unresolved_marks == set()
    # T140 records the completed lock
    t140 = [cells for row_id, cells in t0c if row_id == 140]
    assert len(t140) == 1
    assert t140[0][5].startswith("done (C0b)")


def test_every_0c_provision_row_has_page_module_and_test_and_covers_the_c0_pages(
    t0c: list[tuple[int, list[str]]],
) -> None:
    pages: set[int] = set()
    for row_id, cells in t0c:
        provision, page, wp, module, test, status = cells
        assert provision, row_id
        assert page, row_id
        assert wp, row_id
        assert module, row_id
        assert test, row_id
        assert status, row_id
        row_pages = {int(number) for number in _PAGE.findall(page)}
        assert row_pages, f"T{row_id}: no [G] page in {page!r}"
        pages |= row_pages
    missing = sorted(_C0_PAGES - pages)
    assert not missing, f"C0 uses [G] pages {missing} with no 0C provision row"
