"""The reconciliation packet regenerates bit-identically (plan WP12; D117/D118, [G p.12]).

Two builds on the same inputs must give byte-identical files: the committed artifacts were produced
by the same code path, and the CLI prints their SHA-256 so a regeneration can be compared. Nothing
here reads the wall clock, a float or an unseeded random draw.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest

from aiquant.equity.calibration import load_frozen_calibration_spec
from aiquant.recon import packet as pk

REPO_ROOT = Path(__file__).resolve().parents[2]
PERFORMANCE = REPO_ROOT / "reports" / "runner" / "performance.json"
ACCOUNT = REPO_ROOT / "reports" / "runner" / "account_performance.json"
ACCOUNTING = REPO_ROOT / "reports" / "wp11" / "accounting_factors.json"
COMMITTED = REPO_ROOT / "reports" / "wp12"

#: An ISO-8601 timestamp with a time part: a deterministic artifact never records when it ran.
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _benchmark_present() -> dict[str, bool]:
    """The presence the CLI would detect at this checkout (the benchmarks are gitignored)."""
    return {name: (REPO_ROOT / path).exists() for name, path in sorted(pk.BENCHMARK_PATHS.items())}


def _build() -> dict[str, Any]:
    return pk.build_packet(
        _read(PERFORMANCE),
        _read(ACCOUNT),
        spec=load_frozen_calibration_spec(REPO_ROOT / "specs" / "calibration_spec.yaml"),
        accounting=_read(ACCOUNTING),
        header={"code_commit": "repro", "run_kind": "repro"},
        benchmark_present=_benchmark_present(),
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_two_builds_are_byte_identical(tmp_path: Path) -> None:
    """Two runs on the same inputs give the same bytes and the same printed digests."""
    first_hashes = pk.write_packet_outputs(_build(), tmp_path / "first")
    second_hashes = pk.write_packet_outputs(_build(), tmp_path / "second")
    assert first_hashes == second_hashes
    for name, key in (("packet.json", "json"), ("packet.md", "md")):
        left = (tmp_path / "first" / name).read_bytes()
        right = (tmp_path / "second" / name).read_bytes()
        assert left == right, name
        assert _sha256(left) == first_hashes[key]


def test_the_markdown_is_a_function_of_the_document(tmp_path: Path) -> None:
    """One document, two renderings: the markdown adds no number the JSON does not carry."""
    packet = _build()
    pk.write_packet_outputs(packet, tmp_path)
    assert (tmp_path / "packet.md").read_text(encoding="utf-8") == pk.render_markdown(packet)
    assert pk.render_markdown(packet) == pk.render_markdown(_build())


def test_no_wall_clock_reaches_the_packet() -> None:
    """A deterministic artifact never records when it ran: no timestamp and no clock key."""
    text = pk.canonical_json(_build())
    assert _TIMESTAMP.search(text) is None
    for forbidden in ("generated_at", "timestamp", "utc_now", "wall_clock", "elapsed"):
        assert forbidden not in text


def test_the_committed_packet_matches_a_fresh_build() -> None:
    """The committed artifacts are what this code produces from the committed reports.

    The header carries the code commit, the digest of every input file and the resolved repository
    root, all of which are properties of the CHECKOUT rather than of the reconciliation, so the
    comparison is made with the header removed: every other byte must match. The committed packet
    was produced in a checkout where the gitignored benchmark series were present; in a checkout
    without them the member statuses legitimately differ, so the test is data-gated like the
    repository's other data-dependent tests.
    """
    if not all(_benchmark_present().values()):
        pytest.skip("the gitignored benchmark data/ is absent in this checkout")
    assert (COMMITTED / "packet.json").is_file(), "make recon-packet has not been run"
    committed = dict(_read(COMMITTED / "packet.json"))
    fresh = _build()
    committed.pop("header")
    fresh.pop("header")
    assert pk.canonical_json(committed) == pk.canonical_json(fresh)
    committed_markdown = (COMMITTED / "packet.md").read_text(encoding="utf-8")
    assert committed_markdown == pk.render_markdown(_read(COMMITTED / "packet.json"))
