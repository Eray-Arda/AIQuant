"""The PB5 real-run input builder (``scripts/build_pb5_real_inputs.py``): the klines merge.

The PB1 per-pass manifests are not committed (``data/`` is gitignored), so these tests build
synthetic per-pass manifests in the PB1 shape and assert the merged document's contract: the
provider, the entries and the failures survive the merge, the output is byte-identical across
runs, and a contradiction (an unexpected feed, a repeated snapshot id, a malformed entry) is
refused - never resolved by preference.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "build_pb5_real_inputs.py"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_pb5_real_inputs", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["build_pb5_real_inputs"] = module
    spec.loader.exec_module(module)
    return module


SCRIPT_MODULE = _load_script()


def _entry(
    symbol: str, period: str, snapshot_id: str, feed: str, sha256: str = "a" * 64
) -> dict[str, object]:
    return {
        "symbol": symbol,
        "period": period,
        "snapshot_id": snapshot_id,
        "feed": feed,
        "sha256": sha256,
        "byte_size": 10,
        "row_count": 1,
    }


def _pass_document(entries: list[dict[str, object]], failures: list[object] | None = None) -> dict:
    return {
        "schema": "pb1_archive_manifest_v1",
        "provider": "binance",
        "adapter_commit": COMMIT,
        "generated_at_utc": "2026-10-11T00:00:00.000000Z",
        "entries": entries,
        "failures": [] if failures is None else failures,
    }


def _write_passes(root: Path, passes: dict[str, dict]) -> None:
    for name, document in passes.items():
        directory = root / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "archive_manifest.json").write_text(
            json.dumps(document, sort_keys=True), encoding="utf-8"
        )


def _standard_passes() -> dict[str, dict]:
    return {
        "klines": _pass_document(
            [
                _entry("ETHUSDT", "2024-01", "binance-eth-2024-01", "um_klines"),
                _entry("BTCUSDT", "2023-12", "binance-btc-2023-12", "um_klines"),
            ]
        ),
        "daily": _pass_document(
            [_entry("BTCUSDT", "2026-10-01", "binance-btc-2026-10-01", "um_klines")]
        ),
        "spot": _pass_document(
            [_entry("BTCUSDT", "2018-03", "binance-btc-spot-2018-03", "spot_klines")],
            failures=[{"label": "spot_klines/BTCUSDT/2017-08", "error_type": "ParseError"}],
        ),
        "backfill": _pass_document(
            [_entry("ETHUSDT", "2022-02-26", "binance-eth-2022-02-26", "um_klines")]
        ),
    }


def test_the_default_run_leaves_the_staged_backfill_pass_out(tmp_path: Path) -> None:
    """D155: the default merge reproduces the identity the chain and the freeze pin."""
    root = tmp_path / "pb1"
    _write_passes(root, _standard_passes())
    out = tmp_path / "inputs" / "klines_manifest.json"
    merged = SCRIPT_MODULE.build(root, out)
    assert merged["schema"] == "pb1_archive_manifest_v1"
    assert merged["provider"] == "binance"
    assert merged["_counts"]["feeds"] == {"um_klines": 3, "spot_klines": 1}
    assert [entry["feed"] for entry in merged["entries"]] == [
        "spot_klines",
        "um_klines",
        "um_klines",
        "um_klines",
    ], "entries are sorted by feed, then symbol/period (chronological within a symbol)"
    assert merged["failures"] == [
        {"label": "spot_klines/BTCUSDT/2017-08", "error_type": "ParseError"}
    ]
    assert [source["pass"] for source in merged["sources"]] == ["klines", "daily", "spot"]
    assert "backfill" not in {entry["snapshot_id"] for entry in merged["entries"]}
    for source in merged["sources"]:
        assert source["entries"] >= 1
        assert len(str(source["sha256"])) == 64
    first = out.read_bytes()
    SCRIPT_MODULE.build(root, out)
    assert out.read_bytes() == first, "the merged manifest is a pure function of its inputs"


def test_include_backfill_adds_the_staged_pass(tmp_path: Path) -> None:
    """The staged pass is merged only when named, and then it is evidence like any other."""
    root = tmp_path / "pb1"
    _write_passes(root, _standard_passes())
    out = tmp_path / "inputs" / "klines_manifest.json"
    default = SCRIPT_MODULE.build(root, out).copy()
    merged = SCRIPT_MODULE.build(root, out, include_backfill=True)
    assert [source["pass"] for source in merged["sources"]] == [
        "klines",
        "daily",
        "spot",
        "backfill",
    ]
    assert merged["_counts"]["feeds"] == {"um_klines": 4, "spot_klines": 1}
    assert "binance-eth-2022-02-26" in {entry["snapshot_id"] for entry in merged["entries"]}
    assert default["_counts"]["entries"] == merged["_counts"]["entries"] - 1
    with_backfill = out.read_bytes()
    SCRIPT_MODULE.build(root, out, include_backfill=True)
    assert out.read_bytes() == with_backfill, "the staged merge is deterministic too"


def test_a_named_pass_that_is_absent_refuses_in_both_modes(tmp_path: Path) -> None:
    """Neither mode may silently merge a subset of the evidence it declares."""
    root = tmp_path / "pb1"
    passes = _standard_passes()
    del passes["backfill"]
    _write_passes(root, passes)
    with pytest.raises(SCRIPT_MODULE.MergeError, match="backfill pass manifest is missing"):
        SCRIPT_MODULE.build(root, tmp_path / "out.json", include_backfill=True)
    # the default mode does not name the staged pass at all, so it merges the other three
    assert SCRIPT_MODULE.build(root, tmp_path / "out.json")["_counts"]["entries"] == 4


def test_merge_refuses_a_feed_the_klines_reader_would_skip(tmp_path: Path) -> None:
    passes = _standard_passes()
    passes["klines"]["entries"].append(
        _entry("BTCUSDT", "2024-01", "binance-btc-mark-2024-01", "um_mark_price_klines")
    )
    root = tmp_path / "pb1"
    _write_passes(root, passes)
    with pytest.raises(SCRIPT_MODULE.MergeError, match="not one of"):
        SCRIPT_MODULE.build(root, tmp_path / "out.json")


def test_merge_refuses_a_repeated_snapshot_id(tmp_path: Path) -> None:
    passes = _standard_passes()
    passes["daily"]["entries"].append(
        _entry("BTCUSDT", "2023-12", "binance-btc-2023-12", "um_klines")
    )
    root = tmp_path / "pb1"
    _write_passes(root, passes)
    with pytest.raises(SCRIPT_MODULE.MergeError, match="appears in two passes"):
        SCRIPT_MODULE.build(root, tmp_path / "out.json")


def test_merge_refuses_malformed_entries_providers_and_missing_passes(tmp_path: Path) -> None:
    passes = _standard_passes()
    passes["spot"]["entries"] = [{"period": "2018-03"}]
    root = tmp_path / "pb1"
    _write_passes(root, passes)
    with pytest.raises(SCRIPT_MODULE.MergeError, match="has no symbol"):
        SCRIPT_MODULE.build(root, tmp_path / "out.json")

    passes = _standard_passes()
    passes["spot"]["provider"] = "kraken"
    _write_passes(root, passes)
    with pytest.raises(SCRIPT_MODULE.MergeError, match="disagree on provider"):
        SCRIPT_MODULE.build(root, tmp_path / "out.json")

    root = tmp_path / "missing"
    _write_passes(root, {"daily": _standard_passes()["daily"]})
    with pytest.raises(SCRIPT_MODULE.MergeError, match="klines pass manifest is missing"):
        SCRIPT_MODULE.build(root, tmp_path / "out.json")


def test_main_prints_the_merged_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "pb1"
    _write_passes(root, _standard_passes())
    out = tmp_path / "inputs" / "klines_manifest.json"
    assert SCRIPT_MODULE.main(["--pb1-dir", str(root), "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "entries=4" in printed
    assert "spot_klines" in printed
    assert "passes=['klines', 'daily', 'spot']" in printed
    assert f"sha256={SCRIPT_MODULE._sha256_file(out)}" in printed
    default_digest = SCRIPT_MODULE._sha256_file(out)
    staged = ["--pb1-dir", str(root), "--out", str(out), "--include-backfill"]
    assert SCRIPT_MODULE.main(staged) == 0
    printed = capsys.readouterr().out
    assert "entries=5" in printed
    assert "passes=['klines', 'daily', 'spot', 'backfill']" in printed
    assert SCRIPT_MODULE._sha256_file(out) != default_digest
    assert SCRIPT_MODULE.main(["--pb1-dir", str(tmp_path / "nope"), "--out", str(out)]) == 1
    assert "FAILED" in capsys.readouterr().err
