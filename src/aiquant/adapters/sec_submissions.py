"""SEC submissions records per CIK for the security-type classification (WP8, decision D57).

[G p.5]: "SEC offers submissions and XBRL APIs, but the API is not a ready-made PIT security
master." [G p.9]: "Use US ordinary common shares". D57 emulates the CRSP share-code 10/11 custom
from the SEC company record: SIC, state of incorporation and the DATED filing history (which
annual-report forms the issuer filed, and when).

This module fetches ``https://data.sec.gov/submissions/CIK##########.json`` (and every older-filings
shard that the record lists) once per CIK through the existing HTTP client, the SEC fair-access rate
read from the guidance page (``sec_policy``) and the identifying-User-Agent guard
(``sec_edgar.open_sec_session``), and stores each response as an immutable raw snapshot with a
registry row (``SnapshotStore``). It does not edit or duplicate ``sec_edgar``; it only uses its
public session functions.

The User-Agent comes ONLY from the environment variable ``SEC_USER_AGENT`` (the ``make
acquire-sec-submissions`` recipe extracts it from the gitignored ``.env`` the same way ``make
acquire-sec`` does; ``.env`` is never sourced). It is never printed, logged, stored in a snapshot,
the index or a report. The vendor key of SimFin is never read here.

Failures are recorded, not dropped ("failed results are kept", [G p.12]): a CIK that answers 404 or
whose record does not parse gets an index entry with its status and, when bytes arrived, a raw
snapshot. A rerun fetches only CIKs that are not ``ok`` yet.

LIMITATION (D57): ``sic`` and ``stateOfIncorporation`` are the CURRENT SEC values at fetch time,
not point-in-time values; the annual-form test uses the dated filing history.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import httpx

from aiquant.adapters.errors import AdapterError, ParseError
from aiquant.adapters.http import HttpStatusError
from aiquant.adapters.provenance import adapter_commit as compute_adapter_commit
from aiquant.adapters.provenance import utc_now
from aiquant.adapters.sec_edgar import (
    SEC_API_HOST,
    SecSession,
    open_sec_session,
    require_identifying_user_agent,
    shard_url,
    submissions_url,
)
from aiquant.adapters.sec_parse import (
    FilingRecord,
    canonical_cik,
    parse_submissions,
    parse_submissions_shard,
)
from aiquant.equity.security_types import AnnualFiling, SecProfile, annual_form_family
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.snapshot import SnapshotStore
from aiquant.utc import to_utc_iso_z

__all__ = [
    "DEFAULT_INDEX_PATH",
    "INDEX_SCHEMA",
    "SCHEMA_VERSION",
    "FetchIndex",
    "FetchRecord",
    "FetchSummary",
    "fetch_submissions",
    "load_profiles",
    "main",
    "parse_company_profile",
]

INDEX_SCHEMA: Final = "wp8_sec_submissions_index_v1"
SCHEMA_VERSION: Final = "sec-submissions-json-v1"
DEFAULT_INDEX_PATH: Final = Path("data/work/wp8/sec_submissions_index.json")
STATUS_OK: Final = "ok"
STATUS_404: Final = "http_404"
_USER_AGENT_ENV: Final = "SEC_USER_AGENT"
_SOURCE: Final = "sec"
_NOT_FOUND: Final = 404


# --------------------------------------------------------------------------------------------
# Parsing (offline, pure)
# --------------------------------------------------------------------------------------------


def _text_or_none(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ParseError("submissions: expected a string or null")
    stripped = value.strip()
    return stripped or None


def _business_state_or_country(top: Mapping[str, object]) -> str | None:
    """``addresses.business.stateOrCountry`` (D62 fallback); ``None`` when the record has none.

    An absent or null ``addresses`` / ``business`` block is "no address"; a block of the wrong
    type is a layout deviation.
    """
    addresses = top.get("addresses")
    if addresses is None:
        return None
    if not isinstance(addresses, dict):
        raise ParseError("submissions: addresses must be an object or null")
    business = addresses.get("business")
    if business is None:
        return None
    if not isinstance(business, dict):
        raise ParseError("submissions: addresses.business must be an object or null")
    return _text_or_none(business.get("stateOrCountry"))


def parse_company_profile(
    main_json: bytes, shard_jsons: Sequence[bytes], *, cik: int
) -> SecProfile:
    """The classifier input of one CIK: SIC, state of incorporation, the SEC business address
    (``addresses.business.stateOrCountry``, the D62 fallback) and the dated annual forms.

    Args:
        main_json: bytes of ``CIK##########.json``.
        shard_jsons: bytes of every older-filings shard listed by that record (any order).
        cik: the expected CIK; a response for another CIK is rejected.

    Raises:
        ParseError: layout deviation (reused strict parsers of ``sec_parse``), a top-level field
            of the wrong type, or a response for another CIK.
    """
    cik10 = canonical_cik(cik)
    index = parse_submissions(main_json, expected_cik=cik10)
    try:
        top = json.loads(main_json.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ParseError("submissions: malformed JSON") from None
    if not isinstance(top, dict):
        raise ParseError("submissions: expected a JSON object")
    sic = _text_or_none(top.get("sic"))
    state = _text_or_none(top.get("stateOfIncorporation"))
    business = _business_state_or_country(top)
    records: dict[str, FilingRecord] = dict(index.filings)
    for shard in shard_jsons:
        for accession, record in parse_submissions_shard(shard).items():
            existing = records.get(accession)
            if existing is not None and existing != record:
                raise ParseError(f"accession {accession}: conflicting duplicate records")
            records[accession] = record
    annual: list[AnnualFiling] = []
    for record in records.values():
        family = annual_form_family(record.form)
        if family is not None:
            annual.append(AnnualFiling(record.filing_date, family))
    annual.sort(key=lambda f: (f.filing_date, f.family))
    return SecProfile(
        cik=cik,
        sic=sic,
        state_of_incorporation=state,
        annual_filings=tuple(annual),
        business_state_or_country=business,
    )


# --------------------------------------------------------------------------------------------
# The fetch index (a log of what was fetched: no secrets, no response content)
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FetchRecord:
    """Outcome of one CIK: ``status`` is ``ok``, ``http_404`` or ``error:<ExceptionName>``."""

    status: str
    snapshot_id: str | None
    sha256: str | None
    shard_snapshot_ids: tuple[str, ...]
    fetched_at_utc: str

    def as_json(self) -> dict[str, object]:
        """JSON form (sorted keys at dump time)."""
        return {
            "status": self.status,
            "snapshot_id": self.snapshot_id,
            "sha256": self.sha256,
            "shard_snapshot_ids": list(self.shard_snapshot_ids),
            "fetched_at_utc": self.fetched_at_utc,
        }

    @staticmethod
    def from_json(raw: Mapping[str, object]) -> FetchRecord:
        """Inverse of :meth:`as_json`."""
        status = raw["status"]
        snapshot_id = raw["snapshot_id"]
        sha256 = raw["sha256"]
        shards = raw["shard_snapshot_ids"]
        fetched = raw["fetched_at_utc"]
        if not (
            isinstance(status, str)
            and isinstance(fetched, str)
            and isinstance(shards, list)
            and (snapshot_id is None or isinstance(snapshot_id, str))
            and (sha256 is None or isinstance(sha256, str))
        ):
            raise ValueError("malformed index entry")
        return FetchRecord(
            status=status,
            snapshot_id=snapshot_id,
            sha256=sha256,
            shard_snapshot_ids=tuple(str(s) for s in shards),
            fetched_at_utc=fetched,
        )


@dataclass
class FetchIndex:
    """CIK (10 digits) -> :class:`FetchRecord`, plus the guidance snapshot and the request count."""

    entries: dict[str, FetchRecord] = field(default_factory=dict)
    policy_snapshot_id: str | None = None
    logical_requests: int = 0

    def is_done(self, cik10: str) -> bool:
        """True if the CIK has an ``ok`` entry (it is never refetched)."""
        entry = self.entries.get(cik10)
        return entry is not None and entry.status == STATUS_OK

    def to_json_text(self) -> str:
        """Canonical text: sorted keys, no secrets, no response content."""
        payload: dict[str, object] = {
            "schema": INDEX_SCHEMA,
            "policy_snapshot_id": self.policy_snapshot_id,
            "logical_requests": self.logical_requests,
            "entries": {k: v.as_json() for k, v in sorted(self.entries.items())},
        }
        return json.dumps(payload, sort_keys=True, indent=1) + "\n"

    def save(self, path: Path) -> None:
        """Atomic write (temp file in the same directory, then rename)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".index-")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(self.to_json_text())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def load(path: Path) -> FetchIndex:
        """Read an index; a missing file is an empty index.

        Raises:
            ValueError: the file is not a WP8 index.
        """
        if not path.is_file():
            return FetchIndex()
        raw: Any = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("schema") != INDEX_SCHEMA:
            raise ValueError(f"{path} is not a {INDEX_SCHEMA} file")
        entries_raw = raw["entries"]
        if not isinstance(entries_raw, dict):
            raise ValueError("malformed index entries")
        policy = raw.get("policy_snapshot_id")
        requests = raw.get("logical_requests", 0)
        if not isinstance(requests, int) or not (policy is None or isinstance(policy, str)):
            raise ValueError("malformed index header")
        return FetchIndex(
            entries={str(k): FetchRecord.from_json(v) for k, v in entries_raw.items()},
            policy_snapshot_id=policy,
            logical_requests=requests,
        )


@dataclass(frozen=True)
class FetchSummary:
    """Counts of one fetch run (no content)."""

    requested: int
    skipped_already_ok: int
    ok: int
    http_404: int
    errors: int
    logical_requests: int


# --------------------------------------------------------------------------------------------
# Fetch
# --------------------------------------------------------------------------------------------

_LICENSE_NOTE: Final = (
    "SEC EDGAR public data accessed under the SEC fair-access guidance; redistribution and "
    "quotation terms not verified in [G] or by this adapter; raw data not committed ([G p.4], "
    "register)."
)


def _ingest_response(
    store: SnapshotStore,
    session: SecSession,
    content: bytes,
    *,
    url: str,
    file_name: str,
    transfer_note: str,
    adapter_commit: str,
    fetched_at_utc: datetime,
    note: str,
    row_count: int | None,
) -> str:
    snapshot = store.ingest_file(
        _SOURCE,
        content,
        url=url,
        fetched_at_utc=fetched_at_utc,
        schema_version=SCHEMA_VERSION,
        license_note=_LICENSE_NOTE,
        adapter_commit=adapter_commit,
        coverage_note=f"{note}; {session.rate_note()}; {transfer_note}",
        original_filename=file_name,
        row_count=row_count,
    )
    return snapshot.snapshot_id


def _fetch_one(
    cik: int,
    store: SnapshotStore,
    session: SecSession,
    index: FetchIndex,
    *,
    adapter_commit: str,
    now: Callable[[], datetime],
) -> FetchRecord:
    cik10 = canonical_cik(cik)
    stamp = to_utc_iso_z(now())
    main_url = submissions_url(cik10)
    main_snapshot: str | None = None
    main_sha: str | None = None
    shard_ids: list[str] = []
    try:
        index.logical_requests += 1
        response = session.client.get(main_url, allowed_hosts=(SEC_API_HOST,))
        fetched_at = now()
        try:
            parsed = parse_submissions(response.content, expected_cik=cik10)
        except ParseError as exc:
            main_snapshot = _ingest_response(
                store,
                session,
                response.content,
                url=main_url,
                file_name=f"CIK{cik10}.json",
                transfer_note=response.transfer_note(),
                adapter_commit=adapter_commit,
                fetched_at_utc=fetched_at,
                note=f"PARSE FAILED: {exc}; coverage not measured",
                row_count=None,
            )
            main_sha = store.get_snapshot(main_snapshot).sha256
            return FetchRecord(f"error:{type(exc).__name__}", main_snapshot, main_sha, (), stamp)
        main_snapshot = _ingest_response(
            store,
            session,
            response.content,
            url=main_url,
            file_name=f"CIK{cik10}.json",
            transfer_note=response.transfer_note(),
            adapter_commit=adapter_commit,
            fetched_at_utc=fetched_at,
            note=(
                f"submissions record of CIK {cik10}: {parsed.recent_count} filings in the recent "
                f"block, {len(parsed.shard_files)} older-filings shard(s) listed; SIC and state "
                "of incorporation are the CURRENT SEC values (not point in time)"
            ),
            row_count=parsed.recent_count,
        )
        main_sha = store.get_snapshot(main_snapshot).sha256
        for shard in parsed.shard_files:
            index.logical_requests += 1
            shard_response = session.client.get(
                shard_url(shard.name), allowed_hosts=(SEC_API_HOST,)
            )
            shard_filings = parse_submissions_shard(shard_response.content)
            shard_ids.append(
                _ingest_response(
                    store,
                    session,
                    shard_response.content,
                    url=shard_url(shard.name),
                    file_name=shard.name,
                    transfer_note=shard_response.transfer_note(),
                    adapter_commit=adapter_commit,
                    fetched_at_utc=now(),
                    note=(
                        f"older-filings shard of CIK {cik10}: {len(shard_filings)} filings "
                        f"({shard.filing_from.isoformat()} to {shard.filing_to.isoformat()})"
                    ),
                    row_count=len(shard_filings),
                )
            )
    except HttpStatusError as exc:
        status = STATUS_404 if exc.status_code == _NOT_FOUND else f"error:{type(exc).__name__}"
        return FetchRecord(status, main_snapshot, main_sha, tuple(shard_ids), stamp)
    except AdapterError as exc:
        return FetchRecord(
            f"error:{type(exc).__name__}", main_snapshot, main_sha, tuple(shard_ids), stamp
        )
    return FetchRecord(STATUS_OK, main_snapshot, main_sha, tuple(shard_ids), stamp)


def fetch_submissions(
    ciks: Iterable[int],
    store: SnapshotStore,
    session: SecSession,
    index: FetchIndex,
    *,
    adapter_commit: str,
    index_path: Path | None = None,
    now: Callable[[], datetime] = utc_now,
    save_every: int = 50,
    progress: Callable[[int, int], object] | None = None,
) -> FetchSummary:
    """Fetch the record (and shards) of every CIK that is not ``ok`` in ``index``.

    CIKs are processed in ascending order (deterministic). The index is saved every
    ``save_every`` CIKs and at the end when ``index_path`` is given, so an interrupted run resumes.
    """
    unique = sorted(set(ciks))
    skipped = ok = not_found = errors = 0
    index.policy_snapshot_id = session.policy.snapshot_id
    todo = [c for c in unique if not index.is_done(canonical_cik(c))]
    skipped = len(unique) - len(todo)
    for position, cik in enumerate(todo, start=1):
        record = _fetch_one(cik, store, session, index, adapter_commit=adapter_commit, now=now)
        index.entries[canonical_cik(cik)] = record
        if record.status == STATUS_OK:
            ok += 1
        elif record.status == STATUS_404:
            not_found += 1
        else:
            errors += 1
        if index_path is not None and position % save_every == 0:
            index.save(index_path)
        if progress is not None:
            progress(position, len(todo))
    if index_path is not None:
        index.save(index_path)
    return FetchSummary(
        requested=len(unique),
        skipped_already_ok=skipped,
        ok=ok,
        http_404=not_found,
        errors=errors,
        logical_requests=index.logical_requests,
    )


def load_profiles(index: FetchIndex, store: SnapshotStore) -> dict[int, SecProfile | None]:
    """Parse the stored snapshots of every CIK of the index (verifying their checksums).

    Returns CIK (int) -> :class:`SecProfile`, or ``None`` when the entry is not ``ok`` or its
    record does not parse (the id is then classified ``security_type_unresolved``).
    """
    out: dict[int, SecProfile | None] = {}
    for cik10, record in sorted(index.entries.items()):
        cik = int(cik10)
        if record.status != STATUS_OK or record.snapshot_id is None:
            out[cik] = None
            continue
        main = store.verify_snapshot(record.snapshot_id)
        main_bytes = store.snapshot_path(main.snapshot_id).read_bytes()
        shard_bytes = []
        for shard_id in record.shard_snapshot_ids:
            store.verify_snapshot(shard_id)
            shard_bytes.append(store.snapshot_path(shard_id).read_bytes())
        try:
            out[cik] = parse_company_profile(main_bytes, shard_bytes, cik=cik)
        except ParseError:
            out[cik] = None
    return out


# --------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------


def _ciks_from_company_release(path: Path) -> list[int]:
    import polars as pl

    frame = pl.read_parquet(path, columns=["CIK"])
    # a CIK below 1 is the vendor's placeholder for "none" (missing is never a value)
    return sorted({int(c) for c in frame["CIK"].drop_nulls().to_list() if int(c) >= 1})


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
    now: Callable[[], datetime] = utc_now,
) -> int:
    """Fetch the SEC submissions of every CIK of a normalized company table.

    Exit status: 0 every CIK ok (or 404 recorded), 1 at least one error recorded or a failure,
    2 usage error / missing or non-identifying ``SEC_USER_AGENT`` / refused commit.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-parquet", type=Path, required=True)
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX_PATH)
    parser.add_argument("--requests-per-second", type=float, default=None)
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--allow-dirty", action="store_true")
    parser.add_argument("--limit", type=int, default=None, help="fetch at most N CIKs (testing)")
    args = parser.parse_args(argv)

    environment = os.environ if env is None else env
    user_agent = environment.get(_USER_AGENT_ENV, "")
    if not user_agent.strip():
        sys.stderr.write(f"error: environment variable {_USER_AGENT_ENV} is required\n")
        return 2
    try:
        require_identifying_user_agent(user_agent)
        commit = compute_adapter_commit(args.repo_root, allow_dirty=args.allow_dirty)
        ciks = _ciks_from_company_release(args.company_parquet)
    except (ValueError, TypeError, AdapterError, OSError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if args.limit is not None:
        ciks = ciks[: args.limit]

    out = sys.stdout.write
    kwargs: dict[str, Any] = {}
    if args.requests_per_second is not None:
        kwargs["requests_per_second"] = args.requests_per_second
    try:
        index = FetchIndex.load(args.index)
        with Registry(args.registry) as registry:
            store = SnapshotStore(registry, args.raw_root)
            out(f"adapter_commit={commit}\n")
            with open_sec_session(
                store,
                user_agent,
                adapter_commit=commit,
                transport=transport,
                monotonic=monotonic,
                sleep=sleep,
                now=now,
                **kwargs,
            ) as session:
                out(f"guidance snapshot: {session.policy.snapshot_id}\n")
                out(f"stated (verbatim): {session.policy.text.stated_rate_text}\n")
                out(f"{session.rate_note()}\n")
                summary = fetch_submissions(
                    ciks,
                    store,
                    session,
                    index,
                    adapter_commit=commit,
                    index_path=args.index,
                    now=now,
                    progress=lambda done, total: (
                        out(f"progress {done}/{total}\n") if done % 250 == 0 else None
                    ),
                )
    except Exception as exc:
        sys.stderr.write(f"FAILED: {type(exc).__name__}: {exc}\n")
        return 1
    out(
        f"requested={summary.requested} skipped_already_ok={summary.skipped_already_ok} "
        f"ok={summary.ok} http_404={summary.http_404} errors={summary.errors} "
        f"logical_requests={summary.logical_requests}\n"
    )
    return 1 if summary.errors else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
