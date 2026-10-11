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

from aiquant.equity.calibration import load_frozen_calibration_spec
from aiquant.recon import packet as pk
from aiquant.recon.benchmarks import BENCHMARK_SPECS, load_benchmark

REPO_ROOT = Path(__file__).resolve().parents[2]
PERFORMANCE = REPO_ROOT / "reports" / "runner" / "performance.json"
ACCOUNT = REPO_ROOT / "reports" / "runner" / "account_performance.json"
ACCOUNTING = REPO_ROOT / "reports" / "wp11" / "accounting_factors.json"
COMMITTED = REPO_ROOT / "reports" / "wp12"

#: An ISO-8601 timestamp with a time part: a deterministic artifact never records when it ran.
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _loads() -> dict[str, Any]:
    """The benchmark loads of this checkout: loaded where ``data/`` carries the snapshot."""
    return {factor: load_benchmark(REPO_ROOT, factor) for factor in sorted(BENCHMARK_SPECS)}


def _build(*, benchmarks: dict[str, Any] | None = None) -> dict[str, Any]:
    return pk.build_packet(
        _read(PERFORMANCE),
        _read(ACCOUNT),
        spec=load_frozen_calibration_spec(REPO_ROOT / "specs" / "calibration_spec.yaml"),
        accounting=_read(ACCOUNTING),
        header={"code_commit": "repro", "run_kind": "repro"},
        benchmarks=benchmarks,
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
    """The committed artifacts are what this code produces from the committed inputs.

    The header carries the code commit, the digest of every input file and the resolved repository
    root, all of which are properties of the CHECKOUT rather than of the reconciliation, so the
    comparison is made with the header removed: every other byte must match.

    The BENCHMARK-DEPENDENT blocks consume the snapshots, which live in the gitignored
    ``data/raw``: when this checkout carries them, every byte of the committed artifact is
    reproduced; when it does not, the benchmark-independent part of the artifact is still
    reproduced exactly and the two dependent blocks (``comparison`` AND ``triage``, whose
    ``flag_status`` is ``per_series`` only when a snapshot is loaded and ``not_computable``
    without one) are excluded from the byte comparison and asserted to be the fresh build's
    honest refusal instead (never silently different numbers). The test never skips.
    """
    assert (COMMITTED / "packet.json").is_file(), "make recon-packet has not been run"
    committed = dict(_read(COMMITTED / "packet.json"))
    loads = _loads()
    fresh = _build(benchmarks=loads)
    committed.pop("header")
    fresh.pop("header")
    if all(load.series is None for load in loads.values()):
        # The committed artifacts were produced in a checkout WITH the snapshots
        # (comparison=computed, triage=per_series); this build has neither, so both
        # presence-dependent blocks are compared by their contract, not byte-for-byte.
        committed.pop("comparison")
        committed.pop("triage")
        refused = fresh.pop("comparison")
        refused_triage = fresh.pop("triage")
        assert pk.canonical_json(committed) == pk.canonical_json(fresh)
        assert refused["status"] == "not_computable"
        assert refused["benchmark_present"] == {
            factor: load.present for factor, load in sorted(loads.items())
        }
        for member, node in refused["members"].items():
            assert node["status"] == "not_computable", member
            assert node["code"], member
        assert refused_triage["flag_status"] == "not_computable"
        assert refused_triage["corr_below_0.7"] is None
        assert refused_triage["vol_ratio_outside_0.5_2.0"] is None
        assert refused_triage["per_series"] == {}
        assert refused_triage["alerts"] == []
    else:
        assert pk.canonical_json(committed) == pk.canonical_json(fresh)
    committed_markdown = (COMMITTED / "packet.md").read_text(encoding="utf-8")
    assert committed_markdown == pk.render_markdown(_read(COMMITTED / "packet.json"))
