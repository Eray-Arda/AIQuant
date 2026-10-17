"""The decision panel and the versioned feature cache ([G p.7, p.27]; fixture R17, `05`).

Design: ``specs/c3_design.md`` sections 3 (stage 3) and 7; the funding panel (the ``funding_rate``
and ``ret_1d`` columns and the published vocabulary) is designed in
``specs/funding_panel_design.md``.

The panel is one row per decision day and one column per instrument, built **through the
region-named world readers**: the close of the newest bar strictly before the decision instant
(D86), the membership flag of the row keyed **at** the decision instant (PB2,
MEMBERSHIP_AT_DECISION), the
completed prior day's realized funding total (PD19), and the daily return derived from the panel's
own closes (PD2/PD23, `derive_returns`). A bar that is present but unusable contributes its own
reason; a funding day with no settlement row carries ``pre_listing``/``terminated``/``outage`` from
the world's own tables; a slot before the panel's first row is ``pre_listing``. Nothing is
forward-filled and nothing is invented.

The cache is keyed by the :mod:`~aiquant.search.eval.cachekeys` construction. A stale cache **fails
visibly** in the three senses the fixture pins: a presented key that the request's own material does
not derive refuses; an entry stored under the derived key whose recorded components differ refuses;
and a different revision's key is a different entry, so it is a miss that computes fresh features,
never a hit.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

from aiquant.holdout.seal import AccessContext, Store, require_in_region
from aiquant.search.dsl import Missing, MissingReason, Panel
from aiquant.search.dsl.library import Value, derive_returns
from aiquant.search.eval.cachekeys import CacheKeyComponents, CacheKeyRequest
from aiquant.search.eval.errors import EvaluationInputError, StaleFeatureCacheError
from aiquant.search.eval.world import MemberRow, WorldTables, decision_instant_text

__all__ = [
    "PANEL_COLUMNS",
    "PANEL_FIELDS",
    "CacheEntry",
    "CacheLookup",
    "FeatureCache",
    "PanelBuild",
    "build_decision_panel",
    "score_key_request",
]

#: The physical columns the decision panel builds from the world's own declared rows. ``ret_1d`` is
#: stored equal to ``derive_returns(close)`` (the reference engine keeps deriving it from ``close``,
#: so an edited input column can never hide behind a stale derived one); ``funding_rate`` is the
#: completed prior day's exact settlement sum (``world.funding_day_cells``).
PANEL_COLUMNS: Final = ("close", "eligible", "quote_volume", "funding_rate", "ret_1d")

#: The **readable vocabulary** the evaluator offers a compiled program: the physical columns plus
#: the two windowed fields the reference engine evaluates from them
#: (``past_funding_sum`` reads ``funding_rate``, ``volatility`` reads ``ret_1d``; R13,
#: ``specs/funding_panel_design.md`` §2.4). The pipeline's pre-evaluation screen publishes the same
#: set; ``dollar_volume`` is the one declared grammar field the panel does not carry.
PANEL_FIELDS: Final = (*PANEL_COLUMNS, "past_funding_sum", "volatility")


@dataclass(frozen=True, slots=True)
class PanelBuild:
    """The built panel plus the world facts a decision record needs to explain itself.

    A panel row is one **day of the world** — index ``i`` carries the closes available at the
    day-``i`` decision, so a window operator's index arithmetic is the world's own day arithmetic.
    The decision days are a subset of the rows (the last ``k``, for a daily 00:00 convention).
    """

    panel: Panel
    days: tuple[str, ...]
    assets: tuple[str, ...]
    #: ``(instrument, decision instant) -> membership row`` (``None`` = no row at that decision).
    membership: Mapping[tuple[str, str], MemberRow | None]
    #: Every date the panel read through a region-gated reader: the derived-daily-bar dates of the
    #: closes it consumed, and the completed prior days its funding cells read.
    read_days: tuple[str, ...]

    def row_index(self, day_iso: str) -> int:
        """The panel row of one day.

        Raises:
            KeyError: the day is not a row of this panel.
        """
        return self.days.index(day_iso)

    def decision_instant(self, day_iso: str) -> str:
        """The decision instant of one day (its 00:00 UTC)."""
        return decision_instant_text(day_iso)

    def member(self, instrument_id: str, decision_iso: str) -> MemberRow | None:
        """The membership row used for one cell (``None`` = the instrument is not in the ledger)."""
        return self.membership[(instrument_id, decision_iso)]


def build_decision_panel(
    world: WorldTables, decision_days: Sequence[str] | None = None
) -> PanelBuild:
    """Build the decision panel from the world's gated rows.

    Args:
        world: the loaded, region-gated world.
        decision_days: the decision days, ISO dates (each decision instant is that day's 00:00).
            ``None`` builds a row for **every** day the world declares, ordered by day index, which
            is what a window operator needs when the first decision is not the world's first day.

    Raises:
        EvaluationInputError: the decision days are empty, out of the world's span, or a bar needed
            by a cell contradicts the strict-availability rule (D86).
    """
    if decision_days is None:
        rows = tuple(world.day_dates[index] for index in sorted(world.day_dates))
    else:
        if not decision_days:
            raise EvaluationInputError("a panel needs at least one day")
        rows = tuple(decision_days)
    instants = tuple(decision_instant_text(day) for day in rows)
    assets = world.instrument_ids()
    if not assets:
        raise EvaluationInputError("the world declares no instruments")

    close_rows: list[tuple[Value, ...]] = []
    eligible_rows: list[tuple[Value, ...]] = []
    volume_rows: list[tuple[Value, ...]] = []
    funding_rows: list[tuple[Value, ...]] = []
    membership: dict[tuple[str, str], MemberRow | None] = {}
    bar_read_days: set[str] = set()
    funding_read_days: set[str] = set()
    first_world_day = min(world.day_dates.values()) if world.day_dates else None
    for day_iso, decision_iso in zip(rows, instants, strict=True):
        members = {row.instrument_id: row for row in world.membership_at(decision_iso)}
        close_row: list[Value] = []
        eligible_row: list[Value] = []
        volume_row: list[Value] = []
        for asset in assets:
            row = members.get(asset)
            membership[(asset, decision_iso)] = row
            eligible_row.append(row is not None and row.eligible)
            bar = world.newest_bar_before(asset, decision_iso)
            if isinstance(bar, Missing):
                close_row.append(bar)
                volume_row.append(bar)
            else:
                close_row.append(bar.close)
                volume_row.append(bar.quote_volume)
                bar_read_days.add(bar.date_iso)
        # the completed day strictly before the decision day (PD19): its realized settlement total
        # is the cell ``past_funding_sum`` sums over a window. A panel row whose prior day lies
        # before the world's first day is a slot before the panel's first completed funding day:
        # ``pre_listing`` for every instrument, and no read outside the region is attempted.
        prior_day = (date.fromisoformat(day_iso) - timedelta(days=1)).isoformat()
        if first_world_day is None or prior_day < first_world_day:
            funding_row: tuple[Value, ...] = tuple(
                Missing(MissingReason.PRE_LISTING) for _asset in assets
            )
        else:
            cells = world.funding_day_cells(prior_day)
            funding_row = tuple(cells[asset] for asset in assets)
            funding_read_days.add(prior_day)
        close_rows.append(tuple(close_row))
        eligible_rows.append(tuple(eligible_row))
        volume_rows.append(tuple(volume_row))
        funding_rows.append(funding_row)
    for day_iso in sorted(bar_read_days):
        world.daily_day(day_iso)  # the region-named read of every bar date the panel consumed
    read_days = bar_read_days | funding_read_days
    ret_rows = derive_returns(tuple(close_rows))
    panel = Panel(
        decisions=instants,
        assets=assets,
        columns=(
            ("close", tuple(close_rows)),
            ("eligible", tuple(eligible_rows)),
            ("quote_volume", tuple(volume_rows)),
            ("funding_rate", tuple(funding_rows)),
            ("ret_1d", ret_rows),
        ),
    )
    return PanelBuild(
        panel=panel,
        days=rows,
        assets=assets,
        membership=membership,
        read_days=tuple(sorted(read_days)),
    )


def score_key_request(
    world: WorldTables,
    *,
    program_hash: str,
    canonical_node: str,
    required_history_days: int,
    resolved_universe: str | None,
    operator_set: str,
    split: str,
    spec_block: Mapping[str, str],
) -> CacheKeyRequest:
    """The cache-key request of one compiled node over one world (fixture R17/R18).

    The split component is the run's declared region; the data version is the world's own digest
    (with its explicit price variant when the world is an injection, so different data keys
    differently).
    """
    return CacheKeyRequest(
        program_hash=program_hash,
        release_tables=_versioned_tables(world),
        membership_bytes=world.membership_bytes,
        split=split,
        spec_block=spec_block,
        canonical_node=canonical_node,
        required_history_days=required_history_days,
        resolved_universe=resolved_universe,
        operator_set=operator_set,
    )


def _versioned_tables(world: WorldTables) -> tuple[tuple[str, bytes], ...]:
    """The release tables the data version digests, with the world's price variant folded in.

    The declared world takes the fixture's own R18 construction unchanged (so the pinned key strings
    reproduce bit-exactly); an injected world marks the first table's payload so its key cannot
    collide with the declared world's key.
    """
    tables = world.release_tables
    if world.price_variant == "as_declared":
        return tables
    marker = f"variant={world.price_variant}".encode()
    first_name, first_payload = tables[0]
    return ((first_name, first_payload + b"\n" + marker), *tables[1:])


@dataclass(frozen=True, slots=True)
class CacheEntry:
    """One cached node array: its recorded components and the values themselves."""

    components: CacheKeyComponents
    values: tuple[tuple[Value, ...], ...]


@dataclass(frozen=True, slots=True)
class CacheLookup:
    """The outcome of a lookup: the derived key, the components and the values when it hit."""

    key: str
    components: CacheKeyComponents
    hit: bool
    values: tuple[tuple[Value, ...], ...] | None


class FeatureCache:
    """The versioned feature cache of one evaluation ([G p.7]).

    The cache holds node arrays keyed by the derived key together with the components they were
    derived from. It performs **no file IO**, but its rows are region-scoped like every other
    store: the cache holds the run's :class:`AccessContext` and every lookup and store gates each
    row-day through ``seal.require_in_region(..., store=Store.FEATURE_CACHE)`` **before** a value is
    served or written, so a cache addressed to another region fails closed rather than returning an
    array (PD51; design section 5).
    """

    def __init__(
        self, context: AccessContext, *, entries: Mapping[str, CacheEntry] | None = None
    ) -> None:
        self._context = context
        self._entries: dict[str, CacheEntry] = dict(entries or {})

    def _gate_rows(self, row_days: Sequence[str], *, what: str) -> None:
        """Gate every row-day the array covers ([G p.21]; PD51), before any value is touched."""
        if not row_days:
            raise EvaluationInputError(
                f"a feature-cache {what} needs the days of the rows it covers; the region gate is "
                "per row-day and is never skipped"
            )
        for day_iso in row_days:
            require_in_region(self._context, store=Store.FEATURE_CACHE, day_iso=day_iso)

    def __len__(self) -> int:
        """The number of cached entries."""
        return len(self._entries)

    def keys(self) -> tuple[str, ...]:
        """Every key the cache holds, sorted (for a receipt or a diagnostic)."""
        return tuple(sorted(self._entries))

    def lookup(
        self,
        request: CacheKeyRequest,
        *,
        row_days: Sequence[str],
        presented_key: str | None = None,
    ) -> CacheLookup:
        """Look one request up, refusing anything that would serve a stale feature.

        Args:
            request: the cache-key request; the key is derived from the request's own inputs.
            row_days: the day of every array row the lookup covers (one per panel row), each gated
                through ``seal.require_in_region(..., store=Store.FEATURE_CACHE)`` first.
            presented_key: the key a caller claims to read. ``None`` means "derive it yourself";
                any other value must equal the derived key.

        Returns:
            A hit carrying the stored values, or a miss (callers compute fresh features).

        Raises:
            EvaluationInputError: no row-day was named (an ungated read is not allowed).
            SealedAccessError: a row-day lies outside the context's declared region (fails closed).
            StaleFeatureCacheError: the presented key differs from the derived one (a superseded
                revision's key, the `[G p.7]` "changed mask or vendor revision" case), or an entry
                stored under the derived key records other components (a mutated cache).
        """
        self._gate_rows(row_days, what="lookup")
        components = request.components()
        key = components.key()
        if presented_key is not None and presented_key != key:
            raise StaleFeatureCacheError(
                f"the presented cache key {presented_key} is not the key this request derives "
                f"({key}); a cache entry from a changed mask or vendor revision is never served "
                "([G p.7])"
            )
        entry = self._entries.get(key)
        if entry is None:
            return CacheLookup(key=key, components=components, hit=False, values=None)
        if entry.components != components:
            raise StaleFeatureCacheError(
                f"the cache entry under {key} records the components "
                f"{entry.components} while this request derives {components}; the entry is stale "
                "and is not served ([G p.7])"
            )
        return CacheLookup(key=key, components=components, hit=True, values=entry.values)

    def store(
        self,
        request: CacheKeyRequest,
        values: Sequence[Sequence[Value]],
        *,
        row_days: Sequence[str],
    ) -> CacheEntry:
        """Store one node array under the request's own key.

        Raises:
            EvaluationInputError: no row-day was named, or a different number of row-days and rows
                (the region gate must cover every row written).
            SealedAccessError: a row-day lies outside the context's declared region (fails closed).
            StaleFeatureCacheError: an entry exists under the key with other components (a key must
                describe exactly one input revision).
        """
        self._gate_rows(row_days, what="store")
        if len(row_days) != len(values):
            raise EvaluationInputError(
                f"the cache stores one row per row-day: {len(row_days)} row-days but "
                f"{len(values)} rows"
            )
        components = request.components()
        key = components.key()
        existing = self._entries.get(key)
        if existing is not None and existing.components != components:
            raise StaleFeatureCacheError(
                f"the cache already holds {key} with components {existing.components}; refusing to "
                "overwrite it with a different revision"
            )
        entry = CacheEntry(
            components=components,
            values=tuple(tuple(row) for row in values),
        )
        self._entries[key] = entry
        return entry
