"""WP5 acceptance: parser round-trip on rows hand-copied from the French Data Library files.

Oracle: ``tests/fixtures/hand/wp5/french_rows.yaml`` (never edited here). Each row carries the
verbatim ``raw_line``, its block title and header lines, the printed value per column and the
exact ``expected_fraction``. Two layers:

* always-run: the fixture manifest hash, the fixture's internal consistency, and the real parser
  (``parse_french_zip``) applied to a minimal synthetic French-format ZIP built in memory around
  each verbatim row (CRLF terminators, as the members use);
* snapshot layer: the same assertions on the real ZIP under ``data/raw/french/<snapshot_id>/``
  (``data/`` is gitignored). When a snapshot is absent the test skips, an environment condition.

Values are compared as the parser computes them: ``float(printed) / 100.0`` for percent rows
(exact equality), and additionally within 1e-12 of the exact rational ``expected_fraction``.
Number-of-firms rows are integer counts (no ``/100``).
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any

import polars as pl
import pytest
import yaml

from aiquant.adapters.french import (
    FRENCH_FILES,
    FrenchBlock,
    FrenchFileSpec,
    ParsedFrenchFile,
    parse_french_zip,
)

_ROOT = Path(__file__).resolve().parents[3]
_FIXTURE_DIR = _ROOT / "tests" / "fixtures" / "hand" / "wp5"
_FIXTURE = _FIXTURE_DIR / "french_rows.yaml"
_MANIFEST = _FIXTURE_DIR / "MANIFEST.sha256"
_RAW_FRENCH = _ROOT / "data" / "raw" / "french"
_REGISTER = _ROOT / "docs" / "data_license_register.md"
_VERIFICATION_LOG = _ROOT / "docs" / "verification_log.md"

_PREAMBLE = "This file was created using the 202608 CRSP database."
_COPYRIGHT = "Copyright 2026 Eugene F. Fama and Kenneth R. French"
_SKIP_REASON = (
    "local snapshot not present (data/ is gitignored); always-run layer still covers the parser"
)
_ABS_TOL = 1e-12
_LINE_SPLIT = re.compile(r"\r\n|\n|\r")


@dataclass(frozen=True)
class Row:
    """One fixture row plus the file-level fields it refers to."""

    raw: dict[str, Any]
    file: dict[str, Any]

    @property
    def id(self) -> str:
        return str(self.raw["id"])


def _load() -> tuple[dict[str, Any], list[Row]]:
    doc = yaml.safe_load(_FIXTURE.read_text(encoding="utf-8"))
    rows = [Row(raw=r, file=doc["files"][r["file_key"]]) for r in doc["rows"]]
    return doc, rows


_DOC, _ROWS = _load()
_ROW_PARAMS = [pytest.param(r, id=r.id) for r in _ROWS]


def _spec_for(row: Row) -> FrenchFileSpec:
    matches = [s for s in FRENCH_FILES if s.zip_name == row.file["zip_name"]]
    assert len(matches) == 1, row.file["zip_name"]
    return matches[0]


def _synthetic_zip(row: Row) -> bytes:
    """A minimal valid single-block French CSV (CRLF) in an in-memory ZIP.

    The preamble line, the exact block title lines, header line and data line come from the
    fixture. The block is preceded and followed by a blank line and closed by the one trailing
    Copyright line the parser requires. The parser needs only the first block to carry the
    spec's columns, so no other blocks are needed (the parser is not weakened).
    """
    lines = [
        _PREAMBLE,
        "",
        *row.raw["block_title_lines"],
        row.raw["header_line"],
        row.raw["raw_line"],
        "",
        _COPYRIGHT,
    ]
    text = "\r\n".join(lines) + "\r\n"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(row.raw["member"], text.encode("utf-8"))
    return buffer.getvalue()


def _locate(parsed: ParsedFrenchFile, line_number_1based: int | None) -> FrenchBlock:
    """The block holding the row: the sole block, or the last header above ``line_number``."""
    if line_number_1based is None:
        assert len(parsed.blocks) == 1
        return parsed.blocks[0]
    above = [b for b in parsed.blocks if b.header_line < line_number_1based]
    assert above, f"no block header above line {line_number_1based}"
    return max(above, key=lambda b: b.header_line)


def _key_filter(block: FrenchBlock, key: str) -> pl.DataFrame:
    frame = block.get_frame()
    if len(key) == 6:
        assert block.frequency == "monthly"
        return frame.filter(pl.col("month") == date(int(key[:4]), int(key[4:]), 1))
    assert block.frequency == "annual"
    return frame.filter(pl.col("year") == int(key))


def _assert_row_values(row: Row, block: FrenchBlock) -> None:
    """Assert title, header and every column of the row against the fixture oracle."""
    assert block.title == " ".join(t.strip() for t in row.raw["block_title_lines"])
    assert block.header_columns == tuple(row.raw["columns"])
    assert block.columns == tuple(row.raw["columns"])
    assert not block.quarantined
    is_count = row.raw["unit"] == "count"
    assert block.unit_kind == ("count" if is_count else "return_percent")

    selected = _key_filter(block, row.raw["date_field_trimmed"])
    assert selected.height == 1
    assert [e["column"] for e in row.raw["expected"]] == list(row.raw["columns"])
    for expected in row.raw["expected"]:
        parsed = selected[expected["column"]].item()
        exact = Fraction(expected["expected_fraction"])
        if is_count:
            assert isinstance(parsed, int)
            assert parsed == int(Fraction(expected["printed"]))
            assert exact.denominator == 1
            assert parsed == exact
        else:
            # The parser converts once, by plain IEEE division of the parsed double by 100.0.
            assert parsed == float(Fraction(expected["printed"])) / 100.0
            assert abs(Fraction(parsed) - exact) <= Fraction(_ABS_TOL)


# ------------------------------------------------------------------ fixture integrity


def test_manifest_matches_fixture_bytes() -> None:
    entries = [ln.split() for ln in _MANIFEST.read_text(encoding="utf-8").splitlines() if ln]
    assert entries == [[hashlib.sha256(_FIXTURE.read_bytes()).hexdigest(), _FIXTURE.name]]


def test_fixture_covers_all_four_files_and_expected_row_count() -> None:
    assert _DOC["release"] == "202608 CRSP database"
    assert {r.raw["file_key"] for r in _ROWS} == {"mom", "ff3", "ff5", "p6"}
    assert {s.zip_name for s in FRENCH_FILES} == {f["zip_name"] for f in _DOC["files"].values()}
    assert len(_ROWS) == 8
    assert len({r.id for r in _ROWS}) == len(_ROWS)


@pytest.mark.parametrize("row", _ROW_PARAMS)
def test_fixture_row_is_internally_consistent(row: Row) -> None:
    """raw_line fields equal the printed values; expected_fraction follows from printed."""
    key, *fields = (f.strip() for f in row.raw["raw_line"].split(","))
    assert key == row.raw["date_field_trimmed"]
    assert fields == [e["printed"] for e in row.raw["expected"]]
    assert row.raw["header_line"].split(",") == ["", *row.raw["columns"]]
    assert row.raw["snapshot_id"] == row.file["snapshot_id"]
    assert row.raw["zip_sha256"] == row.file["zip_sha256"]
    assert row.raw["member"] == row.file["member"]
    assert row.raw["snapshot_id"] == "french-" + row.raw["zip_sha256"][:16]
    scale = Fraction(1) if row.raw["unit"] == "count" else Fraction(1, 100)
    for expected in row.raw["expected"]:
        assert Fraction(expected["printed"]) * scale == Fraction(expected["expected_fraction"])


def test_fixture_hashes_match_recorded_snapshot_ids() -> None:
    """The docs record the ZIP hashes only as snapshot-id prefixes (``french-<sha256[:16]>``).

    The license register lists all four ZIP snapshot ids; the verification log records the
    Momentum and 5-factor ids. Each recorded id must equal ``french-`` plus the first 16 hex
    digits of the fixture's full sha256.
    """
    register = _REGISTER.read_text(encoding="utf-8")
    log = _VERIFICATION_LOG.read_text(encoding="utf-8")
    for key, file in _DOC["files"].items():
        recorded_id = "french-" + file["zip_sha256"][:16]
        assert file["snapshot_id"] == recorded_id, key
        assert recorded_id in register, key
    for key in ("mom", "ff5"):
        assert _DOC["files"][key]["snapshot_id"] in log, key


# ------------------------------------------------------------------ always-run parser layer


@pytest.mark.parametrize("row", _ROW_PARAMS)
def test_parser_round_trip_on_synthetic_zip_around_verbatim_row(row: Row) -> None:
    spec = _spec_for(row)
    assert spec.csv_name == row.raw["member"]
    parsed = parse_french_zip(_synthetic_zip(row), spec)
    assert parsed.release_id == "202608"
    assert parsed.copyright_line == _COPYRIGHT
    block = _locate(parsed, None)
    assert block.row_count == 1
    _assert_row_values(row, block)


def test_synthetic_layer_detects_a_changed_printed_value() -> None:
    """Oracle sensitivity: altering one printed digit makes the exact comparison fail."""
    row = next(r for r in _ROWS if r.id == "ff3_monthly_200810")
    tampered = Row(
        raw={**row.raw, "raw_line": row.raw["raw_line"].replace("-17.20", "-17.21")},
        file=row.file,
    )
    parsed = parse_french_zip(_synthetic_zip(tampered), _spec_for(row))
    with pytest.raises(AssertionError):
        _assert_row_values(row, _locate(parsed, None))


# ------------------------------------------------------------------ snapshot layer


def _snapshot_zip(row: Row) -> Path:
    directory = _RAW_FRENCH / row.file["snapshot_id"]
    if not directory.is_dir():
        pytest.skip(_SKIP_REASON)
    path = directory / row.file["zip_name"]
    assert path.is_file(), f"snapshot directory exists but {path.name} is missing"
    return path


@pytest.mark.parametrize("row", _ROW_PARAMS)
def test_real_snapshot_row_round_trip(row: Row) -> None:
    path = _snapshot_zip(row)
    zip_bytes = path.read_bytes()
    assert hashlib.sha256(zip_bytes).hexdigest() == row.file["zip_sha256"]

    manifest_path = path.parent / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["sha256"] == row.file["zip_sha256"]
        assert manifest["snapshot_id"] == row.file["snapshot_id"]

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        assert archive.namelist() == [row.raw["member"]]
        member_text = archive.read(row.raw["member"]).decode("latin-1")
    # Members use CRLF terminators (fixture header); raw_line is verbatim without terminator.
    assert "\r\n" in member_text
    lines = _LINE_SPLIT.split(member_text)
    line_number = int(row.raw["line_number_1based"])
    assert lines[line_number - 1] == row.raw["raw_line"]

    parsed = parse_french_zip(zip_bytes, _spec_for(row))
    assert parsed.release_id == "202608"
    block = _locate(parsed, line_number)
    # The block header sits where the fixture says: right above the (optional) title lines.
    assert lines[block.header_line - 1] == row.raw["header_line"]
    for offset, title_line in enumerate(reversed(row.raw["block_title_lines"]), start=1):
        assert lines[block.header_line - 1 - offset] == title_line
    _assert_row_values(row, block)
