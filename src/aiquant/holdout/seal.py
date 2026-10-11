"""The sealed holdout boundary: region-named access, role tags, typed redaction, one-time receipt.

Guide basis: [G p.7] ("Give holdout files a separate storage boundary unavailable to the search
worker"), [G p.21] ("Store a one-time access receipt when results are exposed. Access-control tests
should verify that search queries, report generators and caches cannot fetch sealed returns.") and
[G p.26] ("Limit access by role even in a solo project: the proposer reads permitted discovery
summaries; the evaluator reads declared data; the final reviewer can inspect sealed results only
after freeze. The registry may display holdout access status to the proposer, but not holdout
performance. Hidden screenshots, notebooks and cached plots can leak as readily as a database
query.").

Design: ``specs/c1_design.md`` section 5.5; PD51 in ``docs/plan_phase0c.md`` section 5.

**Threat list** [G p.26] — every one of these is data under the same rules and fails closed here:

* *hidden screenshots* — a screenshot of a sealed plot cannot be produced from a sealed read without
  that read's receipt, because :meth:`SealedReader.expose` returns nothing before the receipt lands;
* *notebooks* — a cell addressing the sealed path is a path-addressed read and hits the same gate as
  :func:`search_query`;
* *cached plots* — a cached artefact embedding a post-cut-off input date inherits the region of its
  inputs (``docs/future_info_access_policy.md`` section 6), which is what
  :func:`plot_cache_writer` and :func:`feature_cache_builder` enforce;
* *ad-hoc queries* — a raw ad-hoc query through a search-context connection is a search query
  (:func:`search_query`).

**Row-level seal** (PD51): the sealed region is the **holdout-period rows of every real store**, not
a directory. :class:`RegionCalendar` turns the frozen partition (`specs/search_spec.yaml`
``partition.*``, PD30) into a region per date, and every store routes through
:func:`require_in_region`, which fails closed on any out-of-region read. The *sealed-results store*
additionally lives outside the repository working tree: the root is held by this module alone
(:data:`SEALED_RESULTS_ROOT`), an explicit repo root is checked **in addition to** the working tree
derived from this module's own location (:func:`module_repository_root`), so the boundary can never
be configured away, and a repo-wide AST/static test asserts that no module outside
``aiquant/holdout/`` references it (the ``SEALED_ROOT_REFERENCE`` refusal).

**Role-governed access** `[G p.26]`: the role — not the declared string — decides which region a
context may address (:data:`ROLE_REGION_CAPABILITIES`; the proposer is discovery-only, the evaluator
reads declared discovery/validation data, the final reviewer's sealed reads are holdout-only under
the freeze and receipt gates). A context whose ``(role, declared_region)`` pair is outside the role
limits cannot be built, :func:`require_in_region` and the sealed-path checks re-refuse such a pair
even if one is forged, and a static guard keeps search-side modules on the role-specific
constructors.

**Typed redaction**: :class:`ProposerContext` has a closed field set and its one holdout field is
typed :class:`HoldoutAccessStatus`, so holdout **performance** has no slot to occupy — a
proposer-context object carrying a validation or holdout field raises
``PROPOSER_HOLDOUT_PERFORMANCE_REFUSED``. The scan is **recursive** over mappings, sequences and
strings (including formatted strings), so a nested mapping, a list element or a rendered
``"holdout_net_sharpe=1.9"`` cannot smuggle a holdout value past the top-level field set.

**C2-A3, the universe-exclusion marker.** A per-decision universe exclusion is a *scope* condition,
not a missing observation: it carries no `[G p.7]` missing-data code. **The PB2
``universe_member.exclusions`` row is the authority** for the exclusion codes, and this module
exposes the single typed marker (:data:`~aiquant.registry.codes.UNIVERSE_EXCLUSION_MARKER`) that C2
and C3 name it by, so no caller invents a mapping between the two vocabularies.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, NoReturn, Protocol

from aiquant.registry.codes import UNIVERSE_EXCLUSION_MARKER, RefusalCode
from aiquant.registry.sqlite_events import Registry, canonical_json
from aiquant.search.spec import SearchSpec

__all__ = [
    "ALLOWED_PROPOSER_HOLDOUT_KEY",
    "FORBIDDEN_PROPOSER_KEY_PREFIXES",
    "RECEIPT_SCHEMA_VERSION",
    "ROLE_REGION_CAPABILITIES",
    "SEALED_RESULTS_DIR_NAME",
    "SEALED_RESULTS_ROOT",
    "UNIVERSE_EXCLUSION_MARKER",
    "AccessContext",
    "AccessRole",
    "HoldoutAccessStatus",
    "HoldoutUseCounter",
    "ProposerContext",
    "ReceiptManifest",
    "ReceiptStore",
    "Region",
    "RegionCalendar",
    "RegionRead",
    "RegistryReceiptStore",
    "SealedAccessError",
    "SealedArtefact",
    "SealedReader",
    "Store",
    "build_proposer_context",
    "build_receipt_manifest",
    "canonical_manifest_json",
    "feature_cache_builder",
    "holdout_access_status",
    "module_repository_root",
    "plot_cache_writer",
    "proposer_holdout_performance",
    "receipt_timestamp",
    "report_generator",
    "require_in_region",
    "require_role_region",
    "sealed_root_is_outside_repo",
    "search_query",
]

#: The directory (under the user's home, outside any repository working tree) that holds the
#: sealed-results store. Named here so the static guard has one literal to look for.
SEALED_RESULTS_DIR_NAME: Final = ".aiquant-sealed"

#: The sealed-results root. Held by this module **only**: a repo-wide AST/static test asserts
#: that no module outside ``aiquant/holdout/`` references this name
#: (PD51, ``SEALED_ROOT_REFERENCE``).
SEALED_RESULTS_ROOT: Final = Path.home() / SEALED_RESULTS_DIR_NAME / "sealed-results"

#: The receipt manifest's format version (the C1 fixture pins ``schema_version: 1``).
RECEIPT_SCHEMA_VERSION: Final = 1

#: Proposer-context keys that may never be carried. A key starting with one of these is refused,
#: which is how `[G p.21]` "It receives no validation ranking or holdout metrics" becomes
#: structural.
FORBIDDEN_PROPOSER_KEY_PREFIXES: Final = ("validation", "holdout", "sealed")

_TIME_RE: Final = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


class SealedAccessError(RuntimeError):
    """A sealed or out-of-region read was refused; ``code`` is the fixture's refusal code."""

    def __init__(self, message: str, code: RefusalCode) -> None:
        super().__init__(message)
        self.code = code


class Region(StrEnum):
    """The four `[G p.21]` information regions."""

    DISCOVERY = "discovery"
    VALIDATION = "validation"
    HOLDOUT = "holdout"
    PROSPECTIVE = "prospective"


class Store(StrEnum):
    """Every store whose **rows** are region-scoped by PD51."""

    RAW_ARCHIVE = "raw_archive"
    NORMALIZED_BARS = "normalized_bars"
    DERIVED_DAILY_BARS = "derived_daily_bars"
    FEATURE_CACHE = "feature_cache"
    REPORT_OUTPUTS = "report_outputs"
    SEALED_RESULTS_STORE = "sealed_results_store"


class AccessRole(StrEnum):
    """The `[G p.26]` access roles."""

    PROPOSER = "proposer"
    EVALUATOR = "evaluator"
    FINAL_REVIEWER = "final_reviewer"


class HoldoutAccessStatus(StrEnum):
    """Holdout **status** — the only holdout field a proposer-context object may carry.

    Performance has no member here and no slot in :class:`ProposerContext`, which is what makes the
    redaction a property of the type rather than of a caller's discipline.
    """

    NEVER_USED = "never_used"
    USED = "used"
    EXHAUSTED = "exhausted"


#: The `[G p.26]` role limits as a capability table: the regions a role's access context may
#: declare. *The role governs, not the declared string*: any access whose ``(role, region)`` pair is
#: outside this table refuses before the row's region is even compared. The **proposer** reads
#: permitted discovery summaries (its holdout information is the typed *status* counter, never a
#: row); the **evaluator** reads declared data — the discovery and validation regions of the frozen
#: protocol; the **final reviewer** inspects sealed results — the holdout region — only after
#: freeze, through :class:`SealedReader`. The prospective region is defined but never populated in
#: 0C (PD51), so no role declares it: an undeclared region refuses rather than defaulting.
ROLE_REGION_CAPABILITIES: Final[Mapping[AccessRole, frozenset[Region]]] = {
    AccessRole.PROPOSER: frozenset({Region.DISCOVERY}),
    AccessRole.EVALUATOR: frozenset({Region.DISCOVERY, Region.VALIDATION}),
    AccessRole.FINAL_REVIEWER: frozenset({Region.HOLDOUT}),
}


def require_role_region(role: AccessRole, declared_region: Region, *, what: str) -> None:
    """Refuse a ``(role, declared region)`` pair outside the `[G p.26]` role limits.

    Args:
        role: the acting role.
        declared_region: the region the access declares.
        what: a description of the access, for the refusal message.

    Raises:
        SealedAccessError: with ``REGION_OUT_OF_SCOPE`` — for a foreign role or region, or a pair
            outside :data:`ROLE_REGION_CAPABILITIES`.
    """
    if not isinstance(role, AccessRole):
        raise SealedAccessError(
            f"{what} names the role {role!r}; the roles are the closed [G p.26] set "
            f"{[member.value for member in AccessRole]}",
            RefusalCode.REGION_OUT_OF_SCOPE,
        )
    if not isinstance(declared_region, Region):
        raise SealedAccessError(
            f"{what} declares {declared_region!r}; a region-named access names one of the four "
            f"regions {[member.value for member in Region]}",
            RefusalCode.REGION_OUT_OF_SCOPE,
        )
    allowed = ROLE_REGION_CAPABILITIES[role]
    if declared_region not in allowed:
        raise SealedAccessError(
            f"{what} declares the {declared_region.value} region for the {role.value} role, "
            f"outside its [G p.26] limits {sorted(region.value for region in allowed)}; the role "
            "governs the reachable region, not the caller's declared string",
            RefusalCode.REGION_OUT_OF_SCOPE,
        )


def receipt_timestamp(ts_utc: datetime) -> str:
    """Render an injected clock as the receipt's ``YYYY-MM-DDTHH:MM:SSZ`` string.

    The receipt manifest is hashed, so its timestamp format is part of the pinned construction (the
    C1 fixture's manifest carries second precision). Sub-second precision is **refused**, never
    silently truncated: inject a second-precision clock.

    Raises:
        ValueError: the value is naive, not UTC, or carries microseconds.
    """
    if not isinstance(ts_utc, datetime):
        raise ValueError(f"a receipt timestamp must be a datetime, got {type(ts_utc).__name__}")
    offset = ts_utc.utcoffset()
    if ts_utc.tzinfo is None or offset is None:
        raise ValueError("a receipt timestamp must be timezone-aware UTC")
    if offset.total_seconds() != 0:
        raise ValueError(f"a receipt timestamp must be UTC, got offset {offset}")
    if ts_utc.microsecond:
        raise ValueError(
            "the receipt timestamp format is second precision; inject a second-precision clock "
            "instead of truncating the value"
        )
    return ts_utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def second_precision_clock() -> datetime:
    """The default seal clock: UTC, floored to the second explicitly (never silently)."""
    return datetime.now(UTC).replace(microsecond=0)


@dataclass(frozen=True)
class RegionCalendar:
    """The frozen partition as a region per date (PD30; `[G p.21]`).

    Built from the five ``specs/search_spec.yaml`` ``partition.*`` dates: discovery through
    ``discovery_end``, validation from ``validation_start`` through ``validation_end``, holdout from
    ``holdout_start`` through ``holdout_end``, and the prospective region after ``holdout_end``.
    """

    discovery_end: str
    validation_start: str
    validation_end: str
    holdout_start: str
    holdout_end: str

    @classmethod
    def from_search_spec(cls, spec: SearchSpec) -> RegionCalendar:
        """Read the five partition dates from the search spec (PD30)."""
        return cls(
            discovery_end=str(spec.value("partition.discovery_end")),
            validation_start=str(spec.value("partition.validation_start")),
            validation_end=str(spec.value("partition.validation_end")),
            holdout_start=str(spec.value("partition.holdout_start")),
            holdout_end=str(spec.value("partition.holdout_end")),
        )

    def region_of_date(self, day: date) -> Region:
        """The region a row dated ``day`` belongs to."""
        text = day.isoformat()
        if text <= self.discovery_end:
            return Region.DISCOVERY
        if self.validation_start <= text <= self.validation_end:
            return Region.VALIDATION
        if self.holdout_start <= text <= self.holdout_end:
            return Region.HOLDOUT
        return Region.PROSPECTIVE

    def region_of_text(self, day_iso: str) -> Region:
        """The region of a quoted ``YYYY-MM-DD`` date (the fixture's date encoding)."""
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day_iso):
            raise ValueError(f"not a quoted YYYY-MM-DD date: {day_iso!r}")
        return self.region_of_date(date.fromisoformat(day_iso))


@dataclass(frozen=True)
class AccessContext:
    """Who is reading, which region their **role** permits, and the calendar that decides regions.

    The ``(role, declared_region)`` pair is validated against :data:`ROLE_REGION_CAPABILITIES`, so a
    context whose declared region exceeds its role's `[G p.26]` limit cannot be built — a proposer
    context can never hold ``holdout`` and a reviewer context can never hold ``discovery``, whatever
    string a caller passes. Search-side code builds contexts through the role-specific constructors
    (:meth:`for_proposer`, :meth:`for_evaluator`, :meth:`for_final_reviewer`); a repo-wide static
    guard keeps it that way.
    """

    role: AccessRole
    declared_region: Region
    calendar: RegionCalendar

    def __post_init__(self) -> None:
        require_role_region(self.role, self.declared_region, what="an access context")

    @classmethod
    def for_proposer(cls, calendar: RegionCalendar) -> AccessContext:
        """The proposer's context: permitted discovery summaries, never validation or holdout rows.

        Holdout **status** reaches a proposer through :func:`holdout_access_status` and
        :class:`HoldoutUseCounter`, never through a region read here.
        """
        return cls(role=AccessRole.PROPOSER, declared_region=Region.DISCOVERY, calendar=calendar)

    @classmethod
    def for_evaluator(
        cls, calendar: RegionCalendar, *, declared_region: Region = Region.DISCOVERY
    ) -> AccessContext:
        """The evaluator's context: declared discovery or validation data (`[G p.26]`).

        The region stays a caller choice only *within* the role's capability; ``holdout`` refuses.
        """
        return cls(role=AccessRole.EVALUATOR, declared_region=declared_region, calendar=calendar)

    @classmethod
    def for_final_reviewer(cls, calendar: RegionCalendar) -> AccessContext:
        """The final reviewer's context: sealed (holdout) results only, after freeze.

        The freeze, one-use and receipt gates live in :meth:`SealedReader.expose`; this context only
        carries the role's region capability.
        """
        return cls(
            role=AccessRole.FINAL_REVIEWER, declared_region=Region.HOLDOUT, calendar=calendar
        )


@dataclass(frozen=True)
class RegionRead:
    """One region-gated, named read: the descriptor a caller may act on after the gate passed."""

    store: Store
    day_iso: str
    region: Region
    declared_region: Region


def require_in_region(context: AccessContext, *, store: Store, day_iso: str) -> RegionRead:
    """Gate a region-named row read; fails closed when it is outside the role's reach.

    Every store routes through here: the raw archives, the normalized bars, the derived daily bars,
    the feature cache, the report outputs and the sealed-results store. Two checks apply, in order:
    the ``(role, declared region)`` pair must be inside the `[G p.26]` role limits (checked again
    here, so a forged context cannot pass), and the row's own region must equal the declared region.
    A ``discovery``-region read of a holdout row refuses, and a proposer context cannot even declare
    holdout — the seal is a property of the **row**, not of a directory (PD51).

    Args:
        context: the role's access context (its declared region and calendar).
        store: which store the read addresses.
        day_iso: the row's date, quoted ``YYYY-MM-DD``.

    Returns:
        The :class:`RegionRead` descriptor, once the gate has passed.

    Raises:
        SealedAccessError: with ``REGION_OUT_OF_SCOPE``.
    """
    require_role_region(context.role, context.declared_region, what=f"the {store.value} read")
    row_region = context.calendar.region_of_text(day_iso)
    if row_region is not context.declared_region:
        raise SealedAccessError(
            f"the {store.value} row dated {day_iso} is in the {row_region.value} region but the "
            f"{context.role.value} read declares {context.declared_region.value}: a region-named "
            "read fails closed",
            RefusalCode.REGION_OUT_OF_SCOPE,
        )
    return RegionRead(
        store=store, day_iso=day_iso, region=row_region, declared_region=context.declared_region
    )


def sealed_root_is_outside_repo(root: Path, repo_root: Path) -> bool:
    """Whether ``root`` lies outside the repository working tree ``repo_root``."""
    resolved_root = Path(root).resolve()
    resolved_repo = Path(repo_root).resolve()
    return resolved_repo not in resolved_root.parents and resolved_root != resolved_repo


def module_repository_root() -> Path | None:
    """The repository working tree that holds this module, or ``None`` when it is installed.

    The sealed-results root may never lie inside the working tree that holds the seal code (c1
    design section 5.5), and that guard is **not** opt-in: :class:`SealedReader` derives the tree
    from this module's own location and checks it in addition to any caller-supplied ``repo_root``,
    so passing no root (or a different one) cannot configure the boundary away. The tree is found by
    walking up to the nearest ``.git`` entry — which also covers a linked worktree, where ``.git``
    is a file — with a source-layout fallback (``<repo>/src/aiquant/holdout/seal.py``) for a
    checkout whose ``.git`` lives elsewhere. Returns ``None`` for an installed (non-repository)
    copy, where there is no working tree to protect.
    """
    module_file = Path(__file__).resolve()
    for candidate in module_file.parents:
        if (candidate / ".git").exists():
            return candidate
    parents = module_file.parents
    if (
        len(parents) >= 4
        and parents[0].name == "holdout"
        and parents[1].name == "aiquant"
        and parents[2].name == "src"
    ):
        return parents[3]
    return None


def _is_under(path: Path, root: Path) -> bool:
    resolved = path.resolve()
    resolved_root = root.resolve()
    return resolved == resolved_root or resolved_root in resolved.parents


def _refuse_sealed_target(
    target: Path, sealed_root: Path, context: AccessContext, code: RefusalCode, what: str
) -> None:
    """Gate a search-side path address on the role's reach, not on the declared string.

    The ``(role, declared region)`` pair is checked first: a pair outside the `[G p.26]` role limits
    refuses regardless of what the context declares, so the decision is a property of the role. Only
    the final reviewer's holdout context may address the sealed path — and its actual sealed read
    goes through :meth:`SealedReader.expose`, where the freeze, one-use and receipt gates apply.
    """
    require_role_region(context.role, context.declared_region, what=f"the {what}")
    if context.role is AccessRole.FINAL_REVIEWER and context.declared_region is Region.HOLDOUT:
        return
    if _is_under(target, sealed_root):
        raise SealedAccessError(
            f"a {what} addressed the sealed path {str(target)!r} from the "
            f"{context.role.value}/{context.declared_region.value} context; sealed returns are "
            "unreachable from it ([G p.21] search queries, report generators and caches cannot "
            "fetch sealed returns)",
            code,
        )


def search_query(context: AccessContext, target: Path, *, sealed_root: Path) -> Path:
    """Gate a search query (`[G p.21]` "search queries ... cannot fetch sealed returns").

    Returns:
        The target, once the gate has passed.

    Raises:
        SealedAccessError: with ``SEALED_READ_REFUSED_SEARCH_QUERY``.
    """
    _refuse_sealed_target(
        target,
        sealed_root,
        context,
        RefusalCode.SEALED_READ_REFUSED_SEARCH_QUERY,
        "search query",
    )
    return target


def report_generator(context: AccessContext, target: Path, *, sealed_root: Path) -> Path:
    """Gate a report generator (`[G p.21]` "report generators ... cannot fetch sealed returns").

    Raises:
        SealedAccessError: with ``SEALED_READ_REFUSED_REPORT_GENERATOR``.
    """
    _refuse_sealed_target(
        target,
        sealed_root,
        context,
        RefusalCode.SEALED_READ_REFUSED_REPORT_GENERATOR,
        "report generator",
    )
    return target


def _refuse_embedded_out_of_region(
    context: AccessContext, input_dates: Sequence[str], what: str
) -> None:
    for day_iso in input_dates:
        region = context.calendar.region_of_text(day_iso)
        if region is not context.declared_region:
            raise SealedAccessError(
                f"a {what} embeds the input {day_iso} from the {region.value} region while "
                f"declaring {context.declared_region.value}; a cached artefact inherits the region "
                "of its inputs (docs/future_info_access_policy.md section 6)",
                RefusalCode.SEALED_READ_REFUSED_CACHE,
            )


def feature_cache_builder(
    context: AccessContext, target: Path, *, input_dates: Sequence[str], sealed_root: Path
) -> Path:
    """Gate a feature-cache build or read.

    A cache embedding a post-cut-off input date is refused, and so is a cache addressed on the
    sealed path: the feature cache is one of the stores whose **rows** are region-scoped (PD51).

    Raises:
        SealedAccessError: with ``SEALED_READ_REFUSED_CACHE``.
    """
    _refuse_sealed_target(
        target,
        sealed_root,
        context,
        RefusalCode.SEALED_READ_REFUSED_CACHE,
        "feature-cache builder",
    )
    _refuse_embedded_out_of_region(context, input_dates, "feature cache")
    return target


def plot_cache_writer(
    context: AccessContext, target: Path, *, input_dates: Sequence[str], sealed_root: Path
) -> Path:
    """Gate a plot or cached-plot write (`[G p.26]` "cached plots can leak ...").

    Raises:
        SealedAccessError: with ``SEALED_READ_REFUSED_CACHE``.
    """
    _refuse_sealed_target(
        target,
        sealed_root,
        context,
        RefusalCode.SEALED_READ_REFUSED_CACHE,
        "plot/cache writer",
    )
    _refuse_embedded_out_of_region(context, input_dates, "cached plot")
    return target


# ---------------------------------------------------------------------------
# Typed redaction for a proposer context
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProposerContext:
    """The discovery-only summary a proposer may see (`[G p.21, 26]`).

    The field set is closed and the one holdout field is typed: there is no key a holdout *metric*
    could be assigned to. ``[G p.26]`` "The registry may display holdout access status to the
    proposer, but not holdout performance".

    The redaction is recursive: every mapping key, every sequence element and every string is
    scanned, so a nested mapping or a rendered ``"holdout_net_sharpe=1.9"`` refuses exactly like a
    top-level ``holdout_net_sharpe`` key.
    """

    missingness: Mapping[str, object] = field(default_factory=dict)
    exposure: Mapping[str, object] = field(default_factory=dict)
    costs: Mapping[str, object] = field(default_factory=dict)
    scorecard: Mapping[str, object] = field(default_factory=dict)
    rejection_reasons: tuple[str, ...] = ()
    holdout_access_status: HoldoutAccessStatus | None = None

    def __post_init__(self) -> None:
        for name in ("missingness", "exposure", "costs", "scorecard"):
            value = getattr(self, name)
            if not isinstance(value, Mapping):
                raise SealedAccessError(
                    f"the proposer context field {name!r} must be a mapping, got "
                    f"{type(value).__name__}",
                    RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED,
                )
            _refuse_proposer_payload(value, where=f"ProposerContext.{name}")
        _refuse_proposer_payload(self.rejection_reasons, where="ProposerContext.rejection_reasons")
        if self.holdout_access_status is not None and not isinstance(
            self.holdout_access_status, HoldoutAccessStatus
        ):
            raise SealedAccessError(
                "the proposer context's holdout field is typed HoldoutAccessStatus (status only, "
                f"never performance); got {self.holdout_access_status!r}",
                RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED,
            )


#: The one holdout field a proposer-context payload may carry: the typed access **status**. The
#: exemption is the field **slot** (the top level of a payload or of :class:`ProposerContext`); at
#: any other depth a holdout-named key is refused like every other validation/holdout name.
ALLOWED_PROPOSER_HOLDOUT_KEY: Final = "holdout_access_status"

#: The identifier-boundary scan for a validation/holdout/sealed name inside free-form text. A
#: rendered string (``"holdout_net_sharpe=1.9"``) leaks as readily as a nested key, so strings are
#: part of the recursive redaction. The boundary keeps the token from matching inside an unrelated
#: identifier (``cross_validation`` is not a validation *field* name), while a name at the start of
#: a token, after a separator, or inside a formatted string is caught.
_FORBIDDEN_PROPOSER_TEXT_RE: Final = re.compile(r"(?<![A-Za-z0-9_])(validation|holdout|sealed)")

#: The one token exempted in free-form text: a rendered holdout **status** line, which `[G p.26]`
#: permits the registry to display to the proposer.
_ALLOWED_STATUS_TEXT_RE: Final = re.compile(
    re.escape(ALLOWED_PROPOSER_HOLDOUT_KEY),
    re.IGNORECASE,
)


def _refuse_proposer_key(key: str, *, where: str) -> None:
    lowered = key.lower()
    if any(lowered.startswith(prefix) for prefix in FORBIDDEN_PROPOSER_KEY_PREFIXES):
        raise SealedAccessError(
            f"{where} carries the field {key!r}, which is validation/holdout information; "
            "a proposer context is discovery-only and its holdout field is the typed status",
            RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED,
        )


def _refuse_proposer_text(value: str, *, where: str) -> None:
    """Refuse free-form text that names validation/holdout information at any depth.

    An exact ``holdout_access_status`` mention is the permitted status display; every other
    validation/holdout/sealed token in the string is refused.
    """
    masked = _ALLOWED_STATUS_TEXT_RE.sub("", value)
    if _FORBIDDEN_PROPOSER_TEXT_RE.search(masked) is not None:
        raise SealedAccessError(
            f"{where} carries the text {value!r}, which names validation/holdout information; "
            "a proposer context is discovery-only and its holdout field is the typed status",
            RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED,
        )


def _refuse_proposer_payload(value: object, *, where: str, allow_status_key: bool = False) -> None:
    """Recursively refuse validation/holdout names anywhere in a proposer-shaped value.

    Mappings are scanned key by key, sequences element by element (list indices are part of the
    reported path) and strings token by token, so a nested mapping, a list element or a formatted
    string cannot smuggle a holdout value past the closed top-level field set. ``allow_status_key``
    admits the one typed status slot at *this* level only; nested holders of that name refuse.

    Raises:
        SealedAccessError: with ``PROPOSER_HOLDOUT_PERFORMANCE_REFUSED``.
    """
    if isinstance(value, str):
        _refuse_proposer_text(value, where=where)
        return
    if isinstance(value, Mapping):
        for key, child in value.items():
            text = str(key)
            if not (allow_status_key and text.lower() == ALLOWED_PROPOSER_HOLDOUT_KEY):
                _refuse_proposer_key(text, where=where)
            _refuse_proposer_payload(child, where=f"{where}.{text}")
        return
    if isinstance(value, (list, tuple, set, frozenset)):
        for index, child in enumerate(value):
            _refuse_proposer_payload(child, where=f"{where}[{index}]")


def build_proposer_context(payload: Mapping[str, object]) -> ProposerContext:
    """Build a :class:`ProposerContext` from a payload, refusing any forbidden field.

    Every depth of the payload is scanned (mappings, sequences and strings), not only the top level.

    Raises:
        SealedAccessError: with ``PROPOSER_HOLDOUT_PERFORMANCE_REFUSED``.
    """
    _refuse_proposer_payload(payload, where="the proposer payload", allow_status_key=True)
    status = payload.get("holdout_access_status")
    if status is not None and not isinstance(status, str):
        raise SealedAccessError(
            f"holdout_access_status must be one of the status values "
            f"{[member.value for member in HoldoutAccessStatus]}, got {status!r}; the holdout "
            "field of a proposer context is the typed status, never a payload",
            RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED,
        )
    if isinstance(status, str) and status not in {member.value for member in HoldoutAccessStatus}:
        raise SealedAccessError(
            f"holdout_access_status {status!r} is not a status value; holdout performance must not "
            "reach a proposer context",
            RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED,
        )
    rejection_reasons = payload.get("rejection_reasons") or ()
    if not isinstance(rejection_reasons, (list, tuple)):
        raise SealedAccessError(
            "rejection_reasons must be a sequence of reason codes",
            RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED,
        )
    return ProposerContext(
        missingness=_as_mapping(payload.get("missingness")),
        exposure=_as_mapping(payload.get("exposure")),
        costs=_as_mapping(payload.get("costs")),
        scorecard=_as_mapping(payload.get("scorecard")),
        rejection_reasons=tuple(str(reason) for reason in rejection_reasons),
        holdout_access_status=(None if status is None else HoldoutAccessStatus(str(status))),
    )


def _as_mapping(value: object) -> Mapping[str, object]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise SealedAccessError(
            f"a proposer-context section must be a mapping, got {type(value).__name__}",
            RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED,
        )
    return {str(k): v for k, v in value.items()}


def proposer_holdout_performance(*_args: object, **_kwargs: object) -> NoReturn:
    """Refuse holdout performance to a proposer context, unconditionally.

    `[G p.26]`: "The registry may display holdout access status to the proposer, but not holdout
    performance." This function exists so the refusal is a named, tested path, not an absence.

    Raises:
        SealedAccessError: always, with ``PROPOSER_HOLDOUT_PERFORMANCE_REFUSED``.
    """
    raise SealedAccessError(
        "holdout performance must not reach a proposer-context process ([G p.26]); the registry "
        "answers holdout access status only",
        RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED,
    )


def holdout_access_status(
    used: int, *, uses_per_pair: int = 1, pair_seen: bool = True
) -> HoldoutAccessStatus:
    """The status of a ``(holdout_id, freeze_id)`` pair: how many of its uses are gone.

    Args:
        used: how many accesses the pair has recorded.
        uses_per_pair: ``historical_holdout_uses`` from the search spec (`[G p.35]`).
        pair_seen: whether the pair is under a recorded freeze.

    Returns:
        The status, never a performance value.
    """
    if not pair_seen:
        return HoldoutAccessStatus.NEVER_USED
    if used <= 0:
        return HoldoutAccessStatus.NEVER_USED
    if used < uses_per_pair:
        return HoldoutAccessStatus.USED
    return HoldoutAccessStatus.EXHAUSTED


# ---------------------------------------------------------------------------
# The receipt: written before any read is returned
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SealedArtefact:
    """A sealed artefact, addressed relative to the sealed root."""

    artefact_id: str
    store: Store
    relative_path: str
    region: Region
    holdout_id: str

    def resolved(self, sealed_root: Path) -> Path:
        """The absolute path, refusing a relative path that could escape the root."""
        if self.relative_path.startswith("/") or ".." in Path(self.relative_path).parts:
            raise SealedAccessError(
                f"the sealed artefact path {self.relative_path!r} must be relative and must not "
                "escape the sealed root",
                RefusalCode.SEALED_READ_REFUSED_SEARCH_QUERY,
            )
        return Path(sealed_root) / self.relative_path


@dataclass(frozen=True)
class ReceiptManifest:
    """The one-time access receipt: 11 fields, hashed over their canonical JSON.

    The field set and the canonical-JSON construction are the C1 fixture's
    (``03_receipt_and_seal.yaml`` ``receipt_manifest``); the digest is **recorded, not
    cryptographically signed** (plan C1).
    """

    access_id: str
    access_index: int
    artefact_bytes: int
    artefact_path: str
    artefact_sha256: str
    freeze_id: str
    holdout_id: str
    requested_at: str
    roles: tuple[str, ...]
    schema_version: int
    written_at: str

    def to_mapping(self) -> dict[str, object]:
        """The manifest as the mapping the canonical JSON is built from."""
        return {
            "access_id": self.access_id,
            "access_index": self.access_index,
            "artefact_bytes": self.artefact_bytes,
            "artefact_path": self.artefact_path,
            "artefact_sha256": self.artefact_sha256,
            "freeze_id": self.freeze_id,
            "holdout_id": self.holdout_id,
            "requested_at": self.requested_at,
            "roles": list(self.roles),
            "schema_version": self.schema_version,
            "written_at": self.written_at,
        }

    def canonical_json(self) -> str:
        """The canonical JSON the digest is taken over (sorted keys, no whitespace)."""
        return canonical_json(self.to_mapping())

    def sha256(self) -> str:
        """SHA-256 of the canonical JSON, lowercase hex."""
        return hashlib.sha256(self.canonical_json().encode()).hexdigest()


def canonical_manifest_json(manifest: ReceiptManifest) -> str:
    """The canonical JSON of a receipt manifest (the pinned construction)."""
    return manifest.canonical_json()


def build_receipt_manifest(
    *,
    access_id: str,
    access_index: int,
    artefact_bytes: int,
    artefact_path: str,
    artefact_sha256: str,
    freeze_id: str,
    holdout_id: str,
    requested_at: str,
    roles: Sequence[str],
    written_at: str,
    schema_version: int = RECEIPT_SCHEMA_VERSION,
) -> ReceiptManifest:
    """Build a receipt manifest, validating the two timestamps' format.

    Raises:
        ValueError: a timestamp is not the canonical ``YYYY-MM-DDTHH:MM:SSZ`` form, the access index
            is below 1, or ``roles`` is empty.
    """
    for name, value in (("requested_at", requested_at), ("written_at", written_at)):
        if not isinstance(value, str) or _TIME_RE.fullmatch(value) is None:
            raise ValueError(
                f"{name} must be the receipt's canonical UTC form YYYY-MM-DDTHH:MM:SSZ, got "
                f"{value!r}"
            )
    if access_index < 1:
        raise ValueError(f"access_index must be >= 1, got {access_index}")
    if not roles:
        raise ValueError("a receipt names at least one role:['role:actor', ...]")
    return ReceiptManifest(
        access_id=access_id,
        access_index=access_index,
        artefact_bytes=artefact_bytes,
        artefact_path=artefact_path,
        artefact_sha256=artefact_sha256,
        freeze_id=freeze_id,
        holdout_id=holdout_id,
        requested_at=requested_at,
        roles=tuple(roles),
        schema_version=schema_version,
        written_at=written_at,
    )


class ReceiptStore(Protocol):
    """Where holdout-access receipts live (append-only)."""

    def used(self, holdout_id: str, freeze_id: str) -> int:
        """How many receipts exist for the pair."""
        ...

    def record(self, manifest: ReceiptManifest, *, code_commit: str) -> None:
        """Append the receipt (and its ``holdout_access`` event)."""
        ...

    def exists(self, access_id: str) -> bool:
        """Whether the receipt is present."""
        ...


class RegistryReceiptStore:
    """The registry-backed receipt store: one ``holdout_access`` event plus one receipt row.

    Both are written in the same transaction, so a read cannot observe an event without its receipt.
    """

    def __init__(self, registry: Registry) -> None:
        self._registry = registry

    def used(self, holdout_id: str, freeze_id: str) -> int:
        """Receipts already recorded for the pair (the one-use counter, R5)."""
        row = self._registry._conn.execute(
            "SELECT count(*) FROM holdout_access_receipt WHERE holdout_id = ? AND freeze_id = ?",
            (holdout_id, freeze_id),
        ).fetchone()
        return int(row[0])

    def next_index(self, holdout_id: str, freeze_id: str) -> int:
        """The next 1-based access index for the pair."""
        row = self._registry._conn.execute(
            "SELECT coalesce(max(access_index), 0) FROM holdout_access_receipt "
            "WHERE holdout_id = ? AND freeze_id = ?",
            (holdout_id, freeze_id),
        ).fetchone()
        return int(row[0]) + 1

    def record(self, manifest: ReceiptManifest, *, code_commit: str) -> None:
        """Append the receipt row and the ``holdout_access`` event atomically."""
        with self._registry.transaction():
            self._registry._conn.execute(
                "INSERT INTO holdout_access_receipt (access_id, access_index, holdout_id, "
                "freeze_id, artefact_path, artefact_sha256, artefact_bytes, roles_json, "
                "requested_at, written_at, manifest_json, manifest_sha256, recorded_at_utc, "
                "code_commit) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    manifest.access_id,
                    manifest.access_index,
                    manifest.holdout_id,
                    manifest.freeze_id,
                    manifest.artefact_path,
                    manifest.artefact_sha256,
                    manifest.artefact_bytes,
                    canonical_json(list(manifest.roles)),
                    manifest.requested_at,
                    manifest.written_at,
                    manifest.canonical_json(),
                    manifest.sha256(),
                    self._registry.now_utc().strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                    code_commit,
                ),
            )
            self._registry.append_event(
                entity_type="holdout_access",
                entity_id=manifest.access_id,
                from_state=None,
                to_state="exposed",
                payload={
                    "access_index": manifest.access_index,
                    "artefact_sha256": manifest.artefact_sha256,
                    "freeze_id": manifest.freeze_id,
                    "holdout_id": manifest.holdout_id,
                    "manifest_sha256": manifest.sha256(),
                    "roles": list(manifest.roles),
                },
                code_commit=code_commit,
            )

    def exists(self, access_id: str) -> bool:
        """Whether the receipt row is present."""
        row = self._registry._conn.execute(
            "SELECT 1 FROM holdout_access_receipt WHERE access_id = ?", (access_id,)
        ).fetchone()
        return row is not None


class HoldoutUseCounter:
    """Answers holdout-access **status** for a pair (never performance).

    The pair is ``(holdout_id, freeze_id)``.
    """

    def __init__(self, store: ReceiptStore, *, uses_per_pair: int) -> None:
        self._store = store
        self._uses_per_pair = uses_per_pair

    @property
    def uses_per_pair(self) -> int:
        """``historical_holdout_uses`` (`[G p.35]`)."""
        return self._uses_per_pair

    def remaining(self, holdout_id: str, freeze_id: str) -> int:
        """Uses left for the pair (never negative)."""
        return max(0, self._uses_per_pair - self._store.used(holdout_id, freeze_id))

    def status(self, holdout_id: str, freeze_id: str) -> HoldoutAccessStatus:
        """The pair's status."""
        return holdout_access_status(
            self._store.used(holdout_id, freeze_id), uses_per_pair=self._uses_per_pair
        )


class SealedReader:
    """Exposes a sealed artefact exactly once per ``(holdout_id, freeze_id)``, receipt first.

    Order of operations (nothing is returned before step 5):

    1. the caller's role must be the final reviewer, the artefact's region must be ``holdout``
       and the read must declare ``holdout`` (a region-named read, PD51);
    2. the ``(holdout_id, freeze_id)`` pair must be under a recorded freeze and must have a use left
       (``historical_holdout_uses`` read from the **spec**, `[G p.35]`; R5);
    3. the artefact's bytes are read and hashed;
    4. the 11-field receipt manifest is built and its canonical-JSON digest computed;
    5. the receipt row and the ``holdout_access`` event are appended;
    6. the receipt is re-read; only if it is present does the call return the artefact — otherwise
       ``RECEIPT_NOT_WRITTEN`` and no read.
    """

    def __init__(
        self,
        *,
        root: Path,
        calendar: RegionCalendar,
        receipts: ReceiptStore,
        frozen: Set[str],
        spec: SearchSpec,
        repo_root: Path | None = None,
        clock: object = second_precision_clock,
    ) -> None:
        self._root = Path(root)
        self._calendar = calendar
        self._receipts = receipts
        self._frozen = set(frozen)
        self._clock = clock
        # The guard is unconditional (c1 design section 5.5): the working tree that holds this
        # module is always checked, so a caller cannot configure the boundary away by omitting
        # ``repo_root``; an explicit ``repo_root`` adds a second tree to check (tests build
        # synthetic repositories this way).
        guard_roots = [
            guard for guard in (module_repository_root(), repo_root) if guard is not None
        ]
        for guard_root in guard_roots:
            if not sealed_root_is_outside_repo(self._root, guard_root):
                raise SealedAccessError(
                    f"the sealed-results root {self._root} is inside the repository working tree "
                    f"{guard_root}; the sealed store lives outside it (PD51)",
                    RefusalCode.SEALED_READ_REFUSED_SEARCH_QUERY,
                )
        try:
            uses = spec.value("search.historical_holdout_uses")
        except KeyError:  # pragma: no cover - the spec always carries the [G p.35] block
            raise ValueError(
                "the search spec has no search.historical_holdout_uses; the one-use count is a "
                "spec value and is never supplied at runtime"
            ) from None
        if not isinstance(uses, int) or isinstance(uses, bool) or uses < 1:
            raise ValueError(f"search.historical_holdout_uses must be a positive int, got {uses!r}")
        self._counter = HoldoutUseCounter(receipts, uses_per_pair=uses)

    @property
    def root(self) -> Path:
        """The sealed-results root this reader was given."""
        return self._root

    @property
    def counter(self) -> HoldoutUseCounter:
        """The one-use counter (status only)."""
        return self._counter

    def expose(
        self,
        *,
        artefact: SealedArtefact,
        holdout_id: str,
        freeze_id: str,
        role: AccessRole,
        declared_region: Region,
        access_id: str,
        requested_at: str,
        roles: Sequence[str],
        code_commit: str,
    ) -> SealedArtefact:
        """Expose the artefact, writing exactly one receipt before any read is returned.

        Raises:
            SealedAccessError: ``REGION_OUT_OF_SCOPE`` for an out-of-region read,
                ``HOLDOUT_USE_EXHAUSTED`` for a second access under the same freeze (or a freeze
                that is not recorded), and ``RECEIPT_NOT_WRITTEN`` when the receipt did not land.
        """
        require_role_region(role, declared_region, what="the sealed-exposure read")
        if artefact.region is not Region.HOLDOUT or declared_region is not Region.HOLDOUT:
            raise SealedAccessError(
                f"the artefact {artefact.artefact_id!r} is in the {artefact.region.value} region "
                f"and the read declares {declared_region.value}; exposing it needs a holdout-"
                "region read",
                RefusalCode.REGION_OUT_OF_SCOPE,
            )
        if role is not AccessRole.FINAL_REVIEWER:
            raise SealedAccessError(
                f"the {role.value} role may not inspect sealed results; [G p.26] reserves that for "
                "the final reviewer, after freeze",
                RefusalCode.HOLDOUT_USE_EXHAUSTED,
            )
        if freeze_id not in self._frozen:
            raise SealedAccessError(
                f"no freeze {freeze_id!r} is recorded, so the pair ({holdout_id!r}, {freeze_id!r}) "
                "has no use assigned; the final reviewer inspects sealed results only after freeze "
                "([G p.26])",
                RefusalCode.HOLDOUT_USE_EXHAUSTED,
            )
        if holdout_id != artefact.holdout_id:
            raise SealedAccessError(
                f"the artefact belongs to holdout {artefact.holdout_id!r}, not {holdout_id!r}",
                RefusalCode.REGION_OUT_OF_SCOPE,
            )
        if self._counter.remaining(holdout_id, freeze_id) < 1:
            raise SealedAccessError(
                f"no use remains for ({holdout_id!r}, {freeze_id!r}): the historical holdout has "
                "exactly one use per freeze ([G p.35] historical_holdout_uses)",
                RefusalCode.HOLDOUT_USE_EXHAUSTED,
            )
        path = artefact.resolved(self._root)
        if not path.is_file():
            raise SealedAccessError(
                f"the sealed artefact {artefact.relative_path!r} does not exist under the sealed "
                "root",
                RefusalCode.REGION_OUT_OF_SCOPE,
            )
        data = path.read_bytes()
        manifest = build_receipt_manifest(
            access_id=access_id,
            access_index=self._next_index(holdout_id, freeze_id),
            artefact_bytes=len(data),
            artefact_path=artefact.relative_path,
            artefact_sha256=hashlib.sha256(data).hexdigest(),
            freeze_id=freeze_id,
            holdout_id=holdout_id,
            requested_at=requested_at,
            roles=roles,
            written_at=receipt_timestamp(self._now()),
        )
        self._receipts.record(manifest, code_commit=code_commit)
        if not self._receipts.exists(manifest.access_id):
            raise SealedAccessError(
                f"the receipt {manifest.access_id!r} was not written; a sealed read is never "
                "returned before its receipt exists ([G p.21])",
                RefusalCode.RECEIPT_NOT_WRITTEN,
            )
        return artefact

    def _next_index(self, holdout_id: str, freeze_id: str) -> int:
        next_index = getattr(self._receipts, "next_index", None)
        if callable(next_index):
            return int(next_index(holdout_id, freeze_id))
        return self._receipts.used(holdout_id, freeze_id) + 1

    def _now(self) -> datetime:
        clock = self._clock
        if callable(clock):
            value = clock()
            if isinstance(value, datetime):
                return value
        raise TypeError("the seal clock must be callable and return a datetime")
