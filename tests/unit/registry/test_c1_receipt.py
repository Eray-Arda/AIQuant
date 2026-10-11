"""C1 acceptance: the per-campaign reproducibility receipt ([G p.26], plan C1).

"Each campaign produces a manifest resolving every dependency and a machine-readable decision table"
and "Re-running a deterministic fixture should reproduce its hash".
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aiquant.registry.sqlite_events import Registry, canonical_json
from aiquant.registry.trials import (
    CampaignReceipt,
    canonical_mapping_sha256,
    get_campaign_receipt,
    record_campaign,
    record_campaign_receipt,
    uv_lock_sha256,
)

COMMIT = "cccccccccccccccccccccccccccccccccccccccc"
CLOCK = datetime(2026, 10, 11, 9, 0, 46, tzinfo=UTC)


def _registry(tmp_path: Path) -> Registry:
    return Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)


def _receipt() -> CampaignReceipt:
    return CampaignReceipt(
        campaign_id="CAMP-C1EX",
        snapshot_ids=("src_a-aaaaaaaaaaaaaaaa", "src_b-bbbbbbbbbbbbbbbb"),
        release_ids=("crypto_bar@1",),
        uv_lock_sha256="1" * 64,
        calendar_version="cal-v1",
        schema_mappings_sha256=canonical_mapping_sha256({"crypto_bar": "v1", "funding": "v2"}),
        spec_sha256="2" * 64,
        code_commit=COMMIT,
        decision_table={
            "stages": ["admission", "feasibility", "cost", "neighborhood", "primary_test"],
            "family_size_m": 1,
            "promotions": 0,
        },
    )


def test_the_manifest_resolves_every_dependency(tmp_path: Path) -> None:
    """The manifest names snapshots, releases, the lockfile, calendar, mappings, spec and commit."""
    receipt = _receipt()
    manifest = receipt.manifest()
    assert set(manifest) == {
        "calendar_version",
        "campaign_id",
        "code_commit",
        "decision_table",
        "release_ids",
        "schema_mappings_sha256",
        "snapshot_ids",
        "spec_sha256",
        "uv_lock_sha256",
    }
    assert canonical_json(manifest) == canonical_json(receipt.manifest())
    assert (
        receipt.manifest_sha256() == hashlib.sha256(canonical_json(manifest).encode()).hexdigest()
    )
    registry = _registry(tmp_path)
    try:
        digest = record_campaign_receipt(registry, receipt, code_commit=COMMIT)
        assert digest == receipt.manifest_sha256()
        stored = get_campaign_receipt(registry, "CAMP-C1EX")
        assert stored == receipt
        assert stored is not None
        assert stored.manifest_sha256() == digest
    finally:
        registry.close()


def test_a_rerun_reproduces_the_recorded_hash(tmp_path: Path) -> None:
    """Two recordings of a campaign produce the same digest: the recording time is a table column,
    not part of the hashed evidence."""
    receipt = _receipt()
    first = _registry(tmp_path / "a")
    second = _registry(tmp_path / "b")
    try:
        assert record_campaign_receipt(first, receipt, code_commit=COMMIT) == (
            record_campaign_receipt(second, receipt, code_commit=COMMIT)
        )
    finally:
        first.close()
        second.close()


def test_the_decision_table_is_machine_readable(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        record_campaign_receipt(registry, _receipt(), code_commit=COMMIT)
        raw = registry._conn.execute(
            "SELECT decision_table_json FROM campaign_receipt WHERE campaign_id = ?",
            ("CAMP-C1EX",),
        ).fetchone()[0]
        import json

        table = json.loads(str(raw))
        assert table["stages"][0] == "admission"
        assert table["family_size_m"] == 1
    finally:
        registry.close()


def test_a_second_receipt_for_one_campaign_is_refused(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    try:
        record_campaign_receipt(registry, _receipt(), code_commit=COMMIT)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            record_campaign_receipt(registry, _receipt(), code_commit=COMMIT)
    finally:
        registry.close()


def test_uv_lock_hash_is_of_the_real_lockfile() -> None:
    """The receipt's lockfile field hashes the repository's ``uv.lock``."""
    lock = Path("uv.lock")
    assert lock.is_file()
    digest = uv_lock_sha256(lock)
    assert len(digest) == 64
    assert digest == hashlib.sha256(lock.read_bytes()).hexdigest()
    assert set(digest) <= set("0123456789abcdef")


def test_a_receipt_without_a_recorded_campaign_is_still_stored(tmp_path: Path) -> None:
    """The receipt is evidence in its own right, but the counts require the campaign row."""
    registry = _registry(tmp_path)
    try:
        record_campaign_receipt(registry, _receipt(), code_commit=COMMIT)
        assert get_campaign_receipt(registry, "CAMP-C1EX") is not None
        record_campaign(registry, campaign_id="CAMP-C1EX", code_commit=COMMIT)
        assert get_campaign_receipt(registry, "CAMP-OTHER") is None
    finally:
        registry.close()
