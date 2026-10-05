"""Parsers for the SEC EDGAR JSON APIs (submissions, companyfacts, companyconcept). Offline, pure.

Guide basis: [G p.5] ("identify the accession and filing acceptance time, and inspect the filed
statement/XBRL context. Store accession, tag, unit, period start/end, form, value and acceptance
timestamp") and [G p.7] ("Use decimals or checked precision"; "Keep a reason code" for missing
values). Design: ``specs/wp6_design.md`` sections 2 and 4.3.

Every JSON number is read from its text into an exact ``Decimal`` (never through a binary float).
Any layout deviation raises :class:`ParseError` (reason code ``schema_error``); nothing is
guessed. ``acceptanceDateTime`` offset-bearing values are taken as written (the live API writes
UTC with a trailing ``Z``); only a zone-less value is read as America/New_York with DST applied.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Final, Literal, NoReturn
from zoneinfo import ZoneInfo

from aiquant.adapters.errors import AdapterError, ParseError
from aiquant.storage.reasons import MissingReason

__all__ = [
    "ACCESSION_RE",
    "EDGAR_LOCAL_ZONE",
    "SHARD_NAME_RE",
    "CompanyFactsDocument",
    "ConceptNotFoundError",
    "FilingRecord",
    "ReportedFact",
    "ShardRef",
    "SubmissionsIndex",
    "canonical_cik",
    "is_placeholder_midnight_et",
    "parse_acceptance_datetime",
    "parse_company_concept",
    "parse_company_facts",
    "parse_submissions",
    "parse_submissions_shard",
]

EDGAR_LOCAL_ZONE: Final = ZoneInfo("America/New_York")
"""EDGAR business hours and the filing-date cutoff are in this zone (guidance page)."""

ACCESSION_RE: Final = re.compile(r"^\d{10}-\d{2}-\d{6}$")
SHARD_NAME_RE: Final = re.compile(r"^CIK\d{10}-submissions-\d{3}\.json$")
_DATE_RE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_INSTANT_RE: Final = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?"
    r"(Z|[+-]\d{2}:\d{2})?$"
)
_COMPACT_INSTANT_RE: Final = re.compile(r"^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})$")
_CIK_RE: Final = re.compile(r"^\d{1,10}$")
_SUBMISSION_COLUMNS: Final = (
    "accessionNumber",
    "filingDate",
    "reportDate",
    "acceptanceDateTime",
    "form",
)


class ConceptNotFoundError(AdapterError):
    """The requested taxonomy/tag/unit is not present in the SEC response."""


def canonical_cik(cik: int | str) -> str:
    """The 10-digit zero-padded CIK string.

    Raises:
        ValueError: if ``cik`` is not an int or a string of 1..10 ASCII digits, or is zero.
    """
    if isinstance(cik, bool):
        raise ValueError("cik must be an int or a digit string, not a bool")
    text = str(cik) if isinstance(cik, int) else cik
    if not isinstance(text, str) or not _CIK_RE.match(text) or int(text) == 0:
        raise ValueError("cik must be a positive integer of at most 10 digits")
    return f"{int(text):010d}"


def _fail(message: str) -> NoReturn:
    raise ParseError(message)


def _reject_constant(name: str) -> NoReturn:
    raise ParseError(f"non-finite JSON constant {name!r} is not a valid value")


def _loads(data: bytes, what: str) -> object:
    try:
        text = data.decode("utf-8")
        return json.loads(text, parse_float=Decimal, parse_int=int, parse_constant=_reject_constant)
    except ParseError:
        raise
    except UnicodeDecodeError:
        _fail(f"{what}: not valid UTF-8")
    except (ValueError, RecursionError):
        _fail(f"{what}: malformed JSON")


def _as_dict(value: object, what: str) -> dict[str, object]:
    if not isinstance(value, dict):
        _fail(f"{what}: expected a JSON object, got {type(value).__name__}")
    return value


def _as_list(value: object, what: str) -> list[object]:
    if not isinstance(value, list):
        _fail(f"{what}: expected a JSON array, got {type(value).__name__}")
    return value


def _req(mapping: Mapping[str, object], key: str, what: str) -> object:
    if key not in mapping:
        _fail(f"{what}: missing key {key!r}")
    return mapping[key]


def _text(value: object, what: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not value and not allow_empty):
        _fail(f"{what}: expected a non-empty string")
    return value


def _date(value: object, what: str) -> date:
    text = _text(value, what)
    if not _DATE_RE.match(text):
        _fail(f"{what}: expected YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError:
        _fail(f"{what}: not a calendar date")


def _int(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(f"{what}: expected an integer")
    return value


def _cik_from_json(value: object, what: str) -> str:
    if isinstance(value, bool) or not isinstance(value, int | str):
        _fail(f"{what}: expected an integer or digit string")
    try:
        return canonical_cik(value)
    except ValueError:
        _fail(f"{what}: not a valid CIK")


def _check_cik(found: str, expected_cik: str, what: str) -> None:
    if found != canonical_cik(expected_cik):
        _fail(f"{what}: the response is for another entity than the requested CIK")


# --------------------------------------------------------------------------------------------
# Acceptance timestamps
# --------------------------------------------------------------------------------------------


def _new_york_local_to_utc(naive: datetime) -> datetime:
    first = naive.replace(tzinfo=EDGAR_LOCAL_ZONE, fold=0)
    second = naive.replace(tzinfo=EDGAR_LOCAL_ZONE, fold=1)
    if first.utcoffset() != second.utcoffset():
        # Fall-back repeats a wall time (ambiguous); spring-forward skips one (nonexistent).
        raise ParseError(
            "acceptance time: the New York local time is ambiguous or does not exist (DST)"
        )
    return first.astimezone(UTC)


def parse_acceptance_datetime(text: str) -> datetime:
    """An EDGAR acceptance timestamp as a timezone-aware UTC ``datetime``.

    Formats: ISO-8601 with ``Z`` or a numeric offset (taken as written and converted to UTC;
    the live submissions API writes UTC with ``Z``), or zone-less ``YYYY-MM-DD[T ]HH:MM:SS[.f]``
    and compact ``YYYYMMDDHHMMSS`` (EDGAR index/header style), which are New York local times
    converted with DST applied. A New York local time that is ambiguous (fall-back) or does not
    exist (spring-forward) is refused, not resolved.

    Raises:
        ParseError: for any other format, an impossible date or time, or a DST-ambiguous or
            nonexistent local time.
    """
    if not isinstance(text, str):
        raise ParseError("acceptance time: expected a string")
    stripped = text.strip()
    match = _ISO_INSTANT_RE.match(stripped)
    tz_text: str | None
    if match is not None:
        year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
        fraction = match.group(7) or ""
        micro = int(fraction.ljust(6, "0")) if fraction else 0
        tz_text = match.group(8)
    else:
        compact = _COMPACT_INSTANT_RE.match(stripped)
        if compact is None:
            raise ParseError("acceptance time: unrecognised format")
        year, month, day, hour, minute, second = (int(compact.group(i)) for i in range(1, 7))
        micro = 0
        tz_text = None
    try:
        naive = datetime(year, month, day, hour, minute, second, micro)
        if tz_text is None:
            return _new_york_local_to_utc(naive)
        if tz_text == "Z":
            return naive.replace(tzinfo=UTC)
        sign = 1 if tz_text[0] == "+" else -1
        offset = timedelta(hours=int(tz_text[1:3]), minutes=int(tz_text[4:6]))
        return naive.replace(tzinfo=timezone(sign * offset)).astimezone(UTC)
    except ParseError:
        raise
    except ValueError:
        raise ParseError("acceptance time: impossible date, time or offset") from None


def is_placeholder_midnight_et(instant_utc: datetime) -> bool:
    """True if the New York local time is exactly 00:00:00.

    EDGAR does not accept filings at that instant (it accepts 6:00 a.m. to 10:00 p.m. ET), so
    such a value is a date stored in a timestamp field (old filings), not a precise acceptance
    time.
    """
    local = instant_utc.astimezone(EDGAR_LOCAL_ZONE)
    return (local.hour, local.minute, local.second, local.microsecond) == (0, 0, 0, 0)


# --------------------------------------------------------------------------------------------
# Submissions
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FilingRecord:
    """One filing from the submissions API.

    ``acceptance_at_utc`` is ``None`` (reason ``unknown``) when the field is empty or a
    placeholder midnight; ``acceptance_note`` says which. ``report_date`` is ``None`` for an
    empty ``reportDate``.
    """

    accession: str
    form: str
    filing_date: date
    report_date: date | None
    acceptance_at_utc: datetime | None
    acceptance_missing_reason: MissingReason | None
    acceptance_note: str | None

    def __post_init__(self) -> None:
        if (self.acceptance_at_utc is None) != (self.acceptance_missing_reason is not None):
            raise ValueError("acceptance_at_utc is None if and only if a reason code is given")


@dataclass(frozen=True)
class ShardRef:
    """An older-filings shard listed in ``filings.files``."""

    name: str
    filing_count: int
    filing_from: date
    filing_to: date


@dataclass(frozen=True)
class SubmissionsIndex:
    """Parsed submissions: filings by accession, the shard list and the entity name."""

    cik10: str
    entity_name: str
    filings: Mapping[str, FilingRecord]
    recent_count: int
    shard_files: tuple[ShardRef, ...]
    filing_date_min: date | None
    filing_date_max: date | None

    def with_shard(self, shard_filings: Mapping[str, FilingRecord]) -> SubmissionsIndex:
        """A new index with the shard's filings added.

        Raises:
            ParseError: if an accession already present has different content.
        """
        merged = dict(self.filings)
        for accession, record in shard_filings.items():
            existing = merged.get(accession)
            if existing is not None and existing != record:
                _fail(f"accession {accession}: conflicting duplicate records across files")
            merged[accession] = record
        dates = [r.filing_date for r in merged.values()]
        return SubmissionsIndex(
            cik10=self.cik10,
            entity_name=self.entity_name,
            filings=merged,
            recent_count=self.recent_count,
            shard_files=self.shard_files,
            filing_date_min=min(dates) if dates else None,
            filing_date_max=max(dates) if dates else None,
        )


def _filing_records(columns: Mapping[str, object], what: str) -> dict[str, FilingRecord]:
    arrays: dict[str, list[object]] = {}
    for key in _SUBMISSION_COLUMNS:
        arrays[key] = _as_list(_req(columns, key, what), f"{what}.{key}")
    lengths = {len(a) for a in arrays.values()}
    if len(lengths) != 1:
        _fail(f"{what}: parallel arrays have different lengths")
    records: dict[str, FilingRecord] = {}
    for i in range(lengths.pop()):
        where = f"{what}[{i}]"
        accession = _text(arrays["accessionNumber"][i], f"{where}.accessionNumber")
        if not ACCESSION_RE.match(accession):
            _fail(f"{where}.accessionNumber: not an accession number")
        form = _text(arrays["form"][i], f"{where}.form")
        filing_date = _date(arrays["filingDate"][i], f"{where}.filingDate")
        report_raw = _text(arrays["reportDate"][i], f"{where}.reportDate", allow_empty=True)
        report_date = _date(report_raw, f"{where}.reportDate") if report_raw else None
        accepted_raw = _text(
            arrays["acceptanceDateTime"][i], f"{where}.acceptanceDateTime", allow_empty=True
        )
        accepted: datetime | None
        reason: MissingReason | None
        note: str | None
        if not accepted_raw:
            accepted, reason, note = None, MissingReason.UNKNOWN, "empty"
        else:
            parsed = parse_acceptance_datetime(accepted_raw)
            if is_placeholder_midnight_et(parsed):
                accepted, reason, note = None, MissingReason.UNKNOWN, "placeholder_midnight_et"
            else:
                accepted, reason, note = parsed, None, None
        record = FilingRecord(
            accession=accession,
            form=form,
            filing_date=filing_date,
            report_date=report_date,
            acceptance_at_utc=accepted,
            acceptance_missing_reason=reason,
            acceptance_note=note,
        )
        existing = records.get(accession)
        if existing is not None and existing != record:
            _fail(f"{where}: accession {accession} appears twice with different content")
        records[accession] = record
    return records


def parse_submissions_shard(data: bytes) -> dict[str, FilingRecord]:
    """Parse an older-filings shard file (the parallel arrays are at the top level).

    Raises:
        ParseError: on any layout deviation.
    """
    top = _as_dict(_loads(data, "submissions shard"), "submissions shard")
    return _filing_records(top, "submissions shard")


def parse_submissions(data: bytes, *, expected_cik: str) -> SubmissionsIndex:
    """Parse ``https://data.sec.gov/submissions/CIK##########.json``.

    Raises:
        ParseError: on any layout deviation, a shard name that is not
            ``CIK##########-submissions-###.json``, or a response for another CIK.
    """
    what = "submissions"
    top = _as_dict(_loads(data, what), what)
    cik10 = _cik_from_json(_req(top, "cik", what), f"{what}.cik")
    _check_cik(cik10, expected_cik, what)
    name = _text(_req(top, "name", what), f"{what}.name", allow_empty=True)
    filings = _as_dict(_req(top, "filings", what), f"{what}.filings")
    recent = _as_dict(_req(filings, "recent", what), f"{what}.filings.recent")
    records = _filing_records(recent, f"{what}.filings.recent")
    shards: list[ShardRef] = []
    for i, raw in enumerate(_as_list(_req(filings, "files", what), f"{what}.filings.files")):
        entry = _as_dict(raw, f"{what}.filings.files[{i}]")
        shard_name = _text(_req(entry, "name", what), f"{what}.filings.files[{i}].name")
        if not SHARD_NAME_RE.match(shard_name):
            _fail(f"{what}.filings.files[{i}].name: not a submissions shard file name")
        shards.append(
            ShardRef(
                name=shard_name,
                filing_count=_int(_req(entry, "filingCount", what), f"{what}.files[{i}].count"),
                filing_from=_date(_req(entry, "filingFrom", what), f"{what}.files[{i}].from"),
                filing_to=_date(_req(entry, "filingTo", what), f"{what}.files[{i}].to"),
            )
        )
    dates = [r.filing_date for r in records.values()]
    return SubmissionsIndex(
        cik10=cik10,
        entity_name=name,
        filings=records,
        recent_count=len(records),
        shard_files=tuple(shards),
        filing_date_min=min(dates) if dates else None,
        filing_date_max=max(dates) if dates else None,
    )


# --------------------------------------------------------------------------------------------
# XBRL facts
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReportedFact:
    """One fact as reported in one filing (companyfacts / companyconcept fact object).

    ``fy_of_filing`` and ``fp_of_filing`` are the FILING's fiscal year and period as the API
    gives them (``fy``/``fp``); they are NOT the fact's own period, which is
    ``(period_start, period_end)`` (a balance-sheet instant has no start).
    """

    cik10: str
    taxonomy: str
    tag: str
    unit: str
    period_start: date | None
    period_end: date
    value: Decimal
    accession: str
    fy_of_filing: int | None
    fp_of_filing: str | None
    form: str
    filed: date
    frame: str | None


def _fact(
    raw: object, *, cik10: str, taxonomy: str, tag: str, unit: str, where: str
) -> ReportedFact:
    entry = _as_dict(raw, where)
    accession = _text(_req(entry, "accn", where), f"{where}.accn")
    if not ACCESSION_RE.match(accession):
        _fail(f"{where}.accn: not an accession number")
    period_end = _date(_req(entry, "end", where), f"{where}.end")
    start_raw = entry.get("start")
    period_start = None if start_raw is None else _date(start_raw, f"{where}.start")
    if period_start is not None and period_start > period_end:
        _fail(f"{where}: start is after end")
    raw_value = _req(entry, "val", where)
    if isinstance(raw_value, bool) or not isinstance(raw_value, int | Decimal):
        _fail(f"{where}.val: expected a JSON number")
    value = Decimal(raw_value)
    if not value.is_finite():
        _fail(f"{where}.val: not finite")
    fy_raw = entry.get("fy")
    fp_raw = entry.get("fp")
    frame_raw = entry.get("frame")
    return ReportedFact(
        cik10=cik10,
        taxonomy=taxonomy,
        tag=tag,
        unit=unit,
        period_start=period_start,
        period_end=period_end,
        value=value,
        accession=accession,
        fy_of_filing=None if fy_raw is None else _int(fy_raw, f"{where}.fy"),
        fp_of_filing=None if fp_raw is None else _text(fp_raw, f"{where}.fp"),
        form=_text(_req(entry, "form", where), f"{where}.form"),
        filed=_date(_req(entry, "filed", where), f"{where}.filed"),
        frame=None if frame_raw is None else _text(frame_raw, f"{where}.frame"),
    )


@dataclass(frozen=True)
class CompanyFactsDocument:
    """A parsed companyfacts or companyconcept response (facts converted lazily per concept)."""

    cik10: str
    entity_name: str
    kind: Literal["companyfacts", "companyconcept"]
    fact_count: int
    taxonomies: tuple[str, ...]
    concept_count: int
    _units: Mapping[tuple[str, str], Mapping[str, list[object]]]

    def facts(self, taxonomy: str, tag: str, unit: str) -> tuple[ReportedFact, ...]:
        """All facts of one ``(taxonomy, tag, unit)``, validated and converted.

        Raises:
            ConceptNotFoundError: the tag or the unit is absent.
            ParseError: a fact of this concept has a bad layout.
        """
        by_unit = self._units.get((taxonomy, tag))
        if by_unit is None:
            raise ConceptNotFoundError(f"{taxonomy}:{tag} is not present in the response")
        rows = by_unit.get(unit)
        if rows is None:
            raise ConceptNotFoundError(
                f"{taxonomy}:{tag} has no unit {unit!r}; units present: {sorted(by_unit)}"
            )
        return tuple(
            _fact(
                raw,
                cik10=self.cik10,
                taxonomy=taxonomy,
                tag=tag,
                unit=unit,
                where=f"{taxonomy}:{tag}[{unit}][{i}]",
            )
            for i, raw in enumerate(rows)
        )


def _units_of(concept: object, where: str) -> dict[str, list[object]]:
    body = _as_dict(concept, where)
    units = _as_dict(_req(body, "units", where), f"{where}.units")
    return {
        name: _as_list(rows, f"{where}.units.{name}")
        for name, rows in units.items()
        if _text(name, f"{where}.units key")
    }


def parse_company_facts(data: bytes, *, expected_cik: str) -> CompanyFactsDocument:
    """Parse ``.../api/xbrl/companyfacts/CIK##########.json``.

    Raises:
        ParseError: on any layout deviation or a response for another CIK.
    """
    what = "companyfacts"
    top = _as_dict(_loads(data, what), what)
    cik10 = _cik_from_json(_req(top, "cik", what), f"{what}.cik")
    _check_cik(cik10, expected_cik, what)
    entity = _text(_req(top, "entityName", what), f"{what}.entityName", allow_empty=True)
    facts = _as_dict(_req(top, "facts", what), f"{what}.facts")
    units: dict[tuple[str, str], Mapping[str, list[object]]] = {}
    count = 0
    for taxonomy, tags in facts.items():
        for tag, concept in _as_dict(tags, f"{what}.facts.{taxonomy}").items():
            by_unit = _units_of(concept, f"{what}.facts.{taxonomy}.{tag}")
            units[(taxonomy, tag)] = by_unit
            count += sum(len(rows) for rows in by_unit.values())
    return CompanyFactsDocument(
        cik10=cik10,
        entity_name=entity,
        kind="companyfacts",
        fact_count=count,
        taxonomies=tuple(sorted(facts)),
        concept_count=len(units),
        _units=units,
    )


def parse_company_concept(
    data: bytes, *, expected_cik: str, taxonomy: str, tag: str
) -> CompanyFactsDocument:
    """Parse ``.../api/xbrl/companyconcept/CIK##########/<taxonomy>/<tag>.json``.

    Raises:
        ParseError: on any layout deviation, a response for another CIK, or a taxonomy/tag that
            differs from the request.
    """
    what = "companyconcept"
    top = _as_dict(_loads(data, what), what)
    cik10 = _cik_from_json(_req(top, "cik", what), f"{what}.cik")
    _check_cik(cik10, expected_cik, what)
    if _text(_req(top, "taxonomy", what), f"{what}.taxonomy") != taxonomy:
        _fail(f"{what}: taxonomy differs from the request")
    if _text(_req(top, "tag", what), f"{what}.tag") != tag:
        _fail(f"{what}: tag differs from the request")
    entity = _text(_req(top, "entityName", what), f"{what}.entityName", allow_empty=True)
    by_unit = _units_of(top, what)
    return CompanyFactsDocument(
        cik10=cik10,
        entity_name=entity,
        kind="companyconcept",
        fact_count=sum(len(rows) for rows in by_unit.values()),
        taxonomies=(taxonomy,),
        concept_count=1,
        _units={(taxonomy, tag): by_unit},
    )
