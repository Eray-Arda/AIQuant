"""The versioned decision-panel cache: one world's panel built once, reused by later campaigns.

Authority: [G p.32] ("cache shared primitives by versioned keys"); design ``specs/p2_design.md``
§13.16. The panel is a **candidate-independent** derived primitive — it is a pure function of the
loaded world (its rows, its day grid and its membership link) and of the builder's own conventions —
so every candidate of a campaign, and every later campaign **on the same world**, may reuse it.
The walks themselves are not cacheable this way (each candidate's book is its own); the panel is.

Two layers, one key:

* the **in-process** layer is a dictionary keyed by the versioned key, so the parent builds the
  panel once per campaign and the fork pool inherits it copy-on-write (the same reason the workers
  inherit the world);
* the **on-disk** layer is a JSON document per key under a declared cache directory, so a later
  campaign on the same world starts warm. The document carries the version, the world's own digest
  (:meth:`~aiquant.search.eval.world.WorldTables.cache_data_version`, which is the release tables'
  R18 digest plus the explicit price variant) and the payload's SHA-256 over the exact bytes.

The honesty rules are the same everywhere: **a hit is byte-identical to a cold build** (the panel
is a pure function, and the stored values are exact text, never floats); **a version, world or
payload digest mismatch is a MISS** — the panel is rebuilt and the reason recorded, never served
stale; and the run publishes the provenance (key, version, world digest, hits, misses, reasons) so a
reader sees exactly what was reused. Nothing here changes any arithmetic: the cache stores the
primitive the certified builder produced, and the builder is still the only producer.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from aiquant.search.dsl import Missing, MissingReason
from aiquant.search.eval.features import PANEL_COLUMNS, PanelBuild, build_decision_panel
from aiquant.search.eval.world import MemberRow, WorldTables

__all__ = ["PANEL_CACHE_VERSION", "PanelCache", "panel_key"]

#: The cache format's own version: bump it whenever the builder's conventions change (the key's
#: "versioned digest of the conventions that produced the primitive", [G p.32]).
#:
#: v2 carries the funding panel's two new columns (``funding_rate``: the completed prior day's
#: exact settlement sum; ``ret_1d``: ``derive_returns(close)``) — the builder's conventions changed,
#: so every world's key changes and an old v1 panel is never served under it.
PANEL_CACHE_VERSION: Final = "p2panel:v2"
#: The file name suffix of one stored panel.
_PANEL_FILE: Final = "panel.json"


def panel_key(world: WorldTables) -> str:
    """The versioned cache key of one world's panel: ``(version, the world's own digest)``."""
    digest = hashlib.sha256(f"{PANEL_CACHE_VERSION}:{world.cache_data_version()}".encode())
    return digest.hexdigest()


@dataclass
class PanelCache:
    """One campaign's panel cache: the in-process layer, the on-disk layer, and its own receipt."""

    cache_dir: Path | None = None
    hits: int = 0
    misses: int = 0
    reasons: list[str] = field(default_factory=list)
    _memory: dict[str, PanelBuild] = field(default_factory=dict, repr=False)
    #: The key each hit/miss was taken under, in order (published with the counts).
    keys: list[str] = field(default_factory=list)

    def load_or_build(self, world: WorldTables) -> PanelBuild:
        """The world's panel: from the in-process layer, the disk layer, or the builder.

        The builder is always the producer: a loaded panel is accepted only when its version, the
        world's digest and the payload's own SHA-256 all match, so a stale or foreign entry can
        never be served (it is a miss that rebuilds and records why).
        """
        key = panel_key(world)
        self.keys.append(key)
        cached = self._memory.get(key)
        if cached is not None:
            self.hits += 1
            return cached
        if self.cache_dir is not None:
            loaded, reason = _read_panel(self.cache_dir, key, world)
            if loaded is not None:
                self._memory[key] = loaded
                self.hits += 1
                return loaded
            if reason is not None:
                self.reasons.append(reason)
        self.misses += 1
        build = build_decision_panel(world)
        self._memory[key] = build
        if self.cache_dir is not None:
            _write_panel(self.cache_dir, key, world, build)
        return build

    def block(self, world: WorldTables) -> dict[str, Any]:
        """The provenance the record publishes: what was reused, under which key and version."""
        return {
            "version": PANEL_CACHE_VERSION,
            "world_digest": world.cache_data_version(),
            "keys": list(dict.fromkeys(self.keys)),
            "hits": self.hits,
            "misses": self.misses,
            "reasons": sorted(set(self.reasons)),
            "disk": None if self.cache_dir is None else str(self.cache_dir),
            "rule": (
                "the decision panel is a pure function of the world; a mismatch of version, world "
                "digest or payload digest is a miss that rebuilds (never a stale hit)"
            ),
        }


def _read_panel(
    cache_dir: Path, key: str, world: WorldTables
) -> tuple[PanelBuild | None, str | None]:
    """Load one stored panel, or ``(None, reason)`` when it cannot be trusted."""
    path = cache_dir / f"{key}.{_PANEL_FILE}"
    if not path.is_file():
        return None, None  # a cold cache is not a reason, it is the first run
    try:
        document = json.loads(path.read_text(encoding="ascii"))
    except (OSError, ValueError):
        return None, "panel_cache_unreadable"
    if not isinstance(document, dict):
        return None, "panel_cache_unreadable"
    if document.get("version") != PANEL_CACHE_VERSION:
        return None, "panel_cache_version_mismatch"
    if document.get("world_digest") != world.cache_data_version():
        return None, "panel_cache_world_digest_mismatch"
    payload = document.get("payload")
    if not isinstance(payload, dict):
        return None, "panel_cache_unreadable"
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
    ).hexdigest()
    if digest != document.get("payload_sha256"):
        return None, "panel_cache_payload_digest_mismatch"
    try:
        return _decode_panel(payload), None
    except (KeyError, TypeError, ValueError):
        return None, "panel_cache_unreadable"


def _write_panel(cache_dir: Path, key: str, world: WorldTables, build: PanelBuild) -> None:
    """Store one panel under its key (best effort: a read-only cache dir never fails a campaign)."""
    payload = _encode_panel(build)
    document = {
        "version": PANEL_CACHE_VERSION,
        "world_digest": world.cache_data_version(),
        "payload": payload,
        "payload_sha256": hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        ).hexdigest(),
    }
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        path = cache_dir / f"{key}.{_PANEL_FILE}"
        text = json.dumps(document, sort_keys=True, separators=(",", ":"))
        temporary = path.with_suffix(".tmp")
        temporary.write_text(text, encoding="ascii")
        temporary.replace(path)
    except OSError:
        return  # a cache that cannot be written is a miss, never a failure


def _encode_value(value: Any) -> Any:
    """One panel cell as exact JSON: a Fraction as a string, a bool as a bool, Missing by reason."""
    if isinstance(value, Missing):
        return {"missing": value.reason.value}
    if isinstance(value, bool):
        return value
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(f"a panel cell is not encodable: {value!r}")


def _decode_value(value: Any) -> Any:
    """The inverse of :func:`_encode_value` (exact text back into the exact type)."""
    if isinstance(value, dict):
        return Missing(MissingReason(str(value["missing"])))
    if isinstance(value, bool):
        return value
    return Fraction(str(value))


def _encode_panel(build: PanelBuild) -> dict[str, Any]:
    """One panel build as exact, sorted JSON (the values are text, never floats)."""
    panel = build.panel
    membership = [
        [
            asset,
            decision,
            None
            if row is None
            else {
                "universe_id": row.universe_id,
                "decision_time_iso": row.decision_time_iso,
                "instrument_id": row.instrument_id,
                "eligible": row.eligible,
                "lagged_rank": row.lagged_rank,
                "lagged_median_daily_quote_volume": str(row.lagged_median_daily_quote_volume),
                "exclusion_reasons": row.exclusion_reasons,
                "supporting_information_cutoff_iso": row.supporting_information_cutoff_iso,
            },
        ]
        for (asset, decision), row in sorted(build.membership.items())
    ]
    return {
        "decisions": list(panel.decisions),
        "assets": list(panel.assets),
        "columns": [
            [name, [[_encode_value(cell) for cell in row] for row in rows]]
            for name, rows in panel.columns
        ],
        "days": list(build.days),
        "build_assets": list(build.assets),
        "membership": membership,
        "read_days": list(build.read_days),
    }


def _decode_panel(payload: dict[str, Any]) -> PanelBuild:
    """One stored payload back into the panel build the evaluator accepts."""
    from aiquant.search.dsl import Panel

    columns = tuple(
        (str(name), tuple(tuple(_decode_value(cell) for cell in row) for row in rows))
        for name, rows in payload["columns"]
    )
    panel = Panel(
        decisions=tuple(str(day) for day in payload["decisions"]),
        assets=tuple(str(asset) for asset in payload["assets"]),
        columns=columns,
    )
    if not set(PANEL_COLUMNS).issubset({name for name, _rows in columns}):
        raise ValueError("a stored panel is missing a declared column")
    membership: dict[tuple[str, str], MemberRow | None] = {}
    for asset, decision, row in payload["membership"]:
        membership[(str(asset), str(decision))] = (
            None
            if row is None
            else MemberRow(
                universe_id=str(row["universe_id"]),
                decision_time_iso=str(row["decision_time_iso"]),
                instrument_id=str(row["instrument_id"]),
                eligible=bool(row["eligible"]),
                lagged_rank=int(row["lagged_rank"]),
                lagged_median_daily_quote_volume=Fraction(
                    str(row["lagged_median_daily_quote_volume"])
                ),
                exclusion_reasons=str(row["exclusion_reasons"]),
                supporting_information_cutoff_iso=str(row["supporting_information_cutoff_iso"]),
            )
        )
    return PanelBuild(
        panel=panel,
        days=tuple(str(day) for day in payload["days"]),
        assets=tuple(str(asset) for asset in payload["build_assets"]),
        membership=membership,
        read_days=tuple(str(day) for day in payload["read_days"]),
    )
