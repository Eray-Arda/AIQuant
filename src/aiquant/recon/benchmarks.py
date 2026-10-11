"""The published benchmark series of the WP12 comparison ([G p.5, p.12]; FR11, D117).

The [G p.12] comparison needs the published reference factor of each reconstructed factor: the
French momentum factor for ``momentum`` and the JKP ``low_risk`` theme for ``lowvol`` (WP5,
``specs/wp5_design.md`` section 2.3; ``docs/status.md`` section 7 names the "JKP low-vol zips").
WP5 acquires them into the gitignored ``data/raw/{french,jkp}``; this module reads the frozen
snapshot from that raw zone when it is present and never downloads anything.

**Exactness (FR11).** The loader reads the vendor decimal TEXT (never a float), so the comparison
inherits no binary rounding. The French file publishes PERCENT (the Ken French convention: the
monthly rows read ``0.57`` for ``+0.57 percent``) and is converted to decimal exactly once at load
(``/100``, exact rational text); the JKP ``ret`` column publishes a decimal fraction and is read
as-is (``conversions_applied = 0``), a scale WP5 corroborated against the French momentum factor in
decimal space (``specs/wp5_design.md`` section 2.3: correlation 0.964, slope 0.959; a percent scale
would show a slope of about 0.01 or 100).

**Layouts, handled exactly as the frozen releases have them.**

* French ``F-F_Momentum_Factor_CSV.zip`` -> one member ``F-F_Momentum_Factor.csv``: a prose
  preamble stating the missing-data codes, a ``,Mom`` monthly header with ``YYYYMM`` rows (strictly
  increasing), a blank line, an ``Annual Factors:`` block, and a trailing ``Copyright`` line. Only
  the monthly block is read; a sentinel month is missing (reason ``unknown``), never 0.
* JKP ``[usa]_[low_risk]_[monthly]_[vw_cap].zip`` -> one member with the same stem: the header
  ``location,name,freq,weighting,n_factors,date,ret``, every row ``usa,low_risk,monthly,vw_cap``
  with a month-end ``YYYY-MM-DD`` date and a decimal ``ret``. An empty ``ret`` is missing, never 0.

A present-but-unreadable snapshot is a refusal carrying ``BENCHMARK_READ_FAILED`` with the path and
the error; it is never reported as absence. Multiple matching snapshots refuse too: [G p.12] says
freeze the release, so the loader never guesses which archive to compare against. The series are
comparison material only and never feed decision logic (``aiquant.adapters`` docstring).
"""

from __future__ import annotations

import calendar
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, Final, Literal

from aiquant.adapters.errors import ParseError
from aiquant.adapters.ziputil import read_single_member_text
from aiquant.recon import compare

__all__ = [
    "BENCHMARK_INPUT_ABSENT",
    "BENCHMARK_READ_FAILED",
    "BENCHMARK_SPECS",
    "BenchmarkLoad",
    "BenchmarkSeries",
    "BenchmarkSpec",
    "load_benchmark",
]

#: No archive of the factor exists under its raw-zone root: the honest absence of an input.
BENCHMARK_INPUT_ABSENT: Final = "BENCHMARK_INPUT_ABSENT"
#: The archive exists but cannot be read as the frozen release: never reported as absence.
BENCHMARK_READ_FAILED: Final = "BENCHMARK_READ_FAILED"

SourceStatus = Literal["loaded", "absent", "failed"]


@dataclass(frozen=True, slots=True)
class BenchmarkSpec:
    """One published comparator: where WP5 freezes it and how its file is laid out."""

    factor: str
    source: str
    root: str
    archive_name: str
    member_name: str
    comparator: str
    published_unit: Literal["percent", "decimal"]
    unit_convention: str
    expected_metadata: Mapping[str, str] | None = None


#: The comparator of each reconstructed factor ([G p.5, p.10, p.12]; spec WP12).
BENCHMARK_SPECS: Final[Mapping[str, BenchmarkSpec]] = {
    "momentum": BenchmarkSpec(
        factor="momentum",
        source="french",
        root="data/raw/french",
        archive_name="F-F_Momentum_Factor_CSV.zip",
        member_name="F-F_Momentum_Factor.csv",
        comparator=(
            "the French momentum factor (Mom): the average of the two big/small high prior-return "
            "portfolios minus the average of the two low prior-return portfolios [G p.5]; a "
            "zero-cost long-short factor, already RF-free, never RF-adjusted again [G p.12]"
        ),
        published_unit="percent",
        unit_convention=(
            "PERCENT (Ken French convention: the monthly rows read 0.57 for +0.57 percent) "
            "converted to decimal exactly once at load (value / 100; FR11, [G p.12])"
        ),
    ),
    "lowvol": BenchmarkSpec(
        factor="lowvol",
        source="jkp",
        root="data/raw/jkp",
        archive_name="[usa]_[low_risk]_[monthly]_[vw_cap].zip",
        member_name="[usa]_[low_risk]_[monthly]_[vw_cap].csv",
        comparator=(
            "the JKP low-risk theme (usa, monthly, capped value weighted): the low-volatility "
            "comparator of this project [G p.10] names the external comparator as OSAP/JKP read at "
            "the closest definition (docs/plan_phase0a.md; specs/wp10_conventions.md U-L8); WP5 "
            "acquired the low_risk theme for it (specs/wp5_design.md section 2.3)"
        ),
        published_unit="decimal",
        unit_convention=(
            "DECIMAL (JKP publishes decimal excess returns, for example -0.0096; corroborated "
            "against the French momentum factor in decimal space, correlation 0.964, slope 0.959, "
            "specs/wp5_design.md section 2.3) read as published: zero conversions"
        ),
        expected_metadata={
            "location": "usa",
            "name": "low_risk",
            "freq": "monthly",
            "weighting": "vw_cap",
        },
    ),
}

_LINE_SPLIT_RE: Final = re.compile(r"\r\n|\n|\r")
_MISSING_CODES_RE: Final = re.compile(
    r"Missing\s+data\s+are\s+indicated\s+by\s+(-?\d+(?:\.\d+)?)\s+or\s+(-?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_DECIMAL_RE: Final = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
_MONTH_ROW_RE: Final = re.compile(r"^\s*(\d{6})\s*,\s*([^,]*?)\s*$")
_YEAR_ROW_RE: Final = re.compile(r"^\s*(\d{4})\s*,\s*([^,]*?)\s*$")
_DATE_RE: Final = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_JKP_HEADER: Final = ("location", "name", "freq", "weighting", "n_factors", "date", "ret")


@dataclass(frozen=True, slots=True)
class BenchmarkSeries:
    """One loaded comparator series: monthly decimal values of the frozen release.

    ``months`` lists every month the release publishes, ascending; ``values`` holds the months with
    a value (decimals, FR11 applied once where the file publishes percent) and ``missing`` the
    months the release itself marks as missing, with the reason code of [G p.7].
    """

    spec: BenchmarkSpec
    archive_path: str
    archive_sha256: str
    first_month: str
    last_month: str
    months: tuple[str, ...]
    values: Mapping[str, Fraction]
    missing: Mapping[str, str]

    @property
    def conversions_applied(self) -> int:
        """How many percent->decimal conversions the load applied (FR11: at most one)."""
        return 1 if self.spec.published_unit == "percent" else 0

    def observation(self, month: str) -> compare.Observation:
        """The benchmark side of one month: a value, or ``None`` with a reason code, never 0.

        A month before the release's first month is ``pre_listing``; a month it does not cover
        (after the last month, or a gap inside the range) is ``unknown``. Both are reason codes of
        [G p.7]; the month is skipped by the alignment and never filled (FR2, U21).
        """
        value = self.values.get(month)
        if value is not None:
            return compare.Observation(month=month, value=value)
        if month in self.missing:
            return compare.Observation(month=month, value=None, reason=self.missing[month])
        if month < self.months[0]:
            return compare.Observation(month=month, value=None, reason="pre_listing")
        return compare.Observation(month=month, value=None, reason="unknown")

    def describe(self) -> dict[str, Any]:
        """The packet's record of this series (path, digest, convention, coverage)."""
        return {
            "source": self.spec.source,
            "member": self.spec.member_name,
            "comparator": self.spec.comparator,
            "published_unit": self.spec.published_unit,
            "unit_convention": self.spec.unit_convention,
            "percent_to_decimal_conversions": self.conversions_applied,
            "months_published": len(self.months),
            "n_values": len(self.values),
            "n_missing_markers": len(self.missing),
            "first_month": self.first_month,
            "last_month": self.last_month,
        }


@dataclass(frozen=True, slots=True)
class BenchmarkLoad:
    """The outcome of looking for and reading one factor's frozen benchmark snapshot.

    ``status`` is ``loaded``, ``absent`` (no archive under the root) or ``failed`` (an archive
    exists but cannot be read as the frozen release). ``present`` is true for ``failed`` as well:
    a present-but-unreadable input is never misreported as absence.
    """

    factor: str
    status: SourceStatus
    code: str | None
    reason: str
    searched_root: str
    candidate_archives: tuple[str, ...]
    series: BenchmarkSeries | None

    @property
    def present(self) -> bool:
        """Whether a benchmark archive of this factor exists on disk."""
        return self.status != "absent"

    def describe(self) -> dict[str, Any]:
        """The packet's record of this load (status, path, digest, convention)."""
        out: dict[str, Any] = {
            "status": self.status,
            "code": self.code,
            "reason": self.reason,
            "searched_root": self.searched_root,
            "candidate_archives": list(self.candidate_archives),
            "archive": None if self.series is None else self.series.archive_path,
            "archive_sha256": None if self.series is None else self.series.archive_sha256,
        }
        out["series"] = None if self.series is None else self.series.describe()
        return out


def _skip_blank(lines: Sequence[str], index: int) -> int:
    while index < len(lines) and not lines[index].strip():
        index += 1
    return index


def _month_of_key(key: str, line_number: int) -> str:
    """``"YYYY-MM"`` of a ``YYYYMM`` key, with the month ranges checked (no date objects)."""
    month = int(key[4:6])
    if not 1 <= month <= 12:
        raise ParseError(f"line {line_number}: invalid month key {key!r}")
    return f"{key[:4]}-{key[4:]}"


def _append_month(months: list[str], month: str, line_number: int) -> None:
    if months and month <= months[-1]:
        raise ParseError(f"line {line_number}: months not strictly increasing at {month!r}")
    months.append(month)


def _exact_decimal(token: str, line_number: int, column: str) -> Fraction:
    """The exact rational of a decimal cell; never a float, never a rounded value."""
    if _DECIMAL_RE.fullmatch(token) is None:
        raise ParseError(f"line {line_number}, column {column!r}: non-numeric cell {token!r}")
    return Fraction(token)


def _french_missing_codes(text: str) -> tuple[Fraction, ...]:
    """The missing-data codes the French file states; absent statement is a refusal."""
    match = _MISSING_CODES_RE.search(text)
    if match is None:
        raise ParseError(
            "the French file does not state its missing-data codes ('Missing data are indicated "
            "by ... or ...'); a sentinel cannot be trusted without that statement"
        )
    return (Fraction(match.group(1)), Fraction(match.group(2)))


def _parse_french_momentum(
    text: str,
) -> tuple[tuple[str, ...], dict[str, Fraction], dict[str, str]]:
    """The monthly block of the French momentum file, percent converted exactly once.

    The full layout is checked: the ``,Mom`` monthly header, strictly increasing ``YYYYMM`` rows,
    the ``Annual Factors:`` block and the trailing ``Copyright`` line. Only the monthly block is
    read; the annual block exists to prove the file is the layout this reader was written for.
    """
    lines = _LINE_SPLIT_RE.split(text)
    header_index = next((index for index, line in enumerate(lines) if line.startswith(",")), None)
    if header_index is None:
        raise ParseError("the French CSV has no block header (a line starting with ',')")
    columns = [field.strip() for field in lines[header_index].split(",")][1:]
    if columns != ["Mom"]:
        raise ParseError(f"the French monthly block names {columns}, expected ['Mom']")
    codes = _french_missing_codes(text)
    months: list[str] = []
    values: dict[str, Fraction] = {}
    missing: dict[str, str] = {}
    index = header_index + 1
    while index < len(lines) and lines[index].strip():
        match = _MONTH_ROW_RE.match(lines[index])
        if match is None:
            raise ParseError(f"line {index + 1}: not a YYYYMM monthly row: {lines[index]!r}")
        key, token = match.group(1), match.group(2)
        month = _month_of_key(key, index + 1)
        _append_month(months, month, index + 1)
        value = _exact_decimal(token, index + 1, "Mom")
        if value in codes:
            missing[month] = "unknown"
        else:
            values[month] = value / 100  # FR11: percent -> decimal, exactly once
        index += 1
    if not months:
        raise ParseError("the French monthly block has no data rows")
    _check_french_tail(lines, index)
    return tuple(months), values, missing


def _check_french_tail(lines: Sequence[str], index: int) -> None:
    """Require the ``Annual Factors:`` block and the trailing ``Copyright`` line."""
    index = _skip_blank(lines, index)
    if index >= len(lines) or lines[index].strip().lower() != "annual factors:":
        raise ParseError(
            "the French file does not carry an 'Annual Factors:' block after the monthly rows"
        )
    index = _skip_blank(lines, index + 1)
    while index < len(lines) and lines[index].strip() and not lines[index].startswith(","):
        index += 1  # block title lines ('January-December') sit between heading and header
    if index >= len(lines) or not lines[index].startswith(","):
        raise ParseError("the French annual block has no ',Mom' header")
    columns = [field.strip() for field in lines[index].split(",")][1:]
    if columns != ["Mom"]:
        raise ParseError(f"the French annual block names {columns}, expected ['Mom']")
    index += 1
    years = 0
    while index < len(lines) and lines[index].strip():
        if _YEAR_ROW_RE.match(lines[index]) is None:
            raise ParseError(f"line {index + 1}: not a YYYY annual row: {lines[index]!r}")
        years += 1
        index += 1
    if years == 0:
        raise ParseError("the French annual block has no data rows")
    index = _skip_blank(lines, index)
    if index >= len(lines) or not lines[index].strip().lower().startswith("copyright"):
        raise ParseError("the French file has no trailing 'Copyright' line")
    if any(line.strip() for line in lines[index + 1 :]):
        raise ParseError("the French file carries text after the trailing 'Copyright' line")


def _parse_jkp(
    text: str, spec: BenchmarkSpec
) -> tuple[tuple[str, ...], dict[str, Fraction], dict[str, str]]:
    """The JKP theme CSV: decimal ``ret`` as published (zero conversions), month-end dates."""
    lines = _LINE_SPLIT_RE.split(text)
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        raise ParseError("the JKP CSV is empty")
    header = [field.strip() for field in lines[0].split(",")]
    if tuple(header) != _JKP_HEADER:
        raise ParseError(f"the JKP CSV header is {header}, expected {list(_JKP_HEADER)}")
    required = dict(spec.expected_metadata or {})
    months: list[str] = []
    values: dict[str, Fraction] = {}
    missing: dict[str, str] = {}
    for number, line in enumerate(lines[1:], start=2):
        if not line.strip():
            raise ParseError(f"line {number}: blank line inside the JKP data block")
        fields = [field.strip() for field in line.split(",")]
        if len(fields) != len(_JKP_HEADER):
            raise ParseError(f"line {number}: {len(fields)} fields, expected {len(_JKP_HEADER)}")
        row = dict(zip(_JKP_HEADER, fields, strict=True))
        for key, expected in required.items():
            if row[key] != expected:
                raise ParseError(f"line {number}: {key} is {row[key]!r}, expected {expected!r}")
        if not row["n_factors"].isdigit() or int(row["n_factors"]) < 1:
            raise ParseError(f"line {number}: invalid n_factors {row['n_factors']!r}")
        month = _month_of_date(row["date"], number)
        _append_month(months, month, number)
        if row["ret"] == "":
            missing[month] = "unknown"
        else:
            values[month] = _exact_decimal(row["ret"], number, "ret")
    if not months:
        raise ParseError("the JKP CSV has no data rows")
    return tuple(months), values, missing


def _month_of_date(date_text: str, line_number: int) -> str:
    """``"YYYY-MM"`` of a month-end ``YYYY-MM-DD`` cell; a non-month-end date refuses."""
    match = _DATE_RE.match(date_text)
    if match is None:
        raise ParseError(f"line {line_number}: invalid date {date_text!r}")
    year, month, day = (int(part) for part in match.groups())
    try:
        last_day = calendar.monthrange(year, month)[1]
    except ValueError:
        raise ParseError(f"line {line_number}: invalid date {date_text!r}") from None
    if day != last_day:
        raise ParseError(
            f"line {line_number}: {date_text!r} is not the last day of its month; the JKP "
            "monthly rows are month-end observations"
        )
    return f"{year:04d}-{month:02d}"


def _snapshot_manifest_digest(archive: Path) -> str | None:
    """The ``sha256`` the snapshot manifest records for the archive, when it records one."""
    manifest = archive.parent / "manifest.json"
    if not manifest.is_file():
        return None
    try:
        document: Any = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ParseError(f"{manifest.name} cannot be read: {exc}") from None
    if not isinstance(document, Mapping):
        raise ParseError(f"{manifest.name} must hold a JSON object")
    digest = document.get("sha256")
    if digest is None:
        return None
    if not isinstance(digest, str):
        raise ParseError(f"{manifest.name}: 'sha256' must be a string")
    return digest


def load_benchmark(repo_root: Path, factor: str) -> BenchmarkLoad:
    """Find and read one factor's frozen benchmark snapshot under the raw zone.

    The archive is looked up at ``<repo_root>/<root>/*/<archive_name>``; zero matches is
    ``absent`` and more than one is ``failed`` ([G p.12] freezes the release; the loader never
    guesses). A present archive is read in memory through the shared ZIP hardening and its bytes
    are pinned by SHA-256, checked against the snapshot manifest when the manifest records one.
    Every failure is a ``failed`` load with the path and the error, never an absence.

    Raises:
        KeyError: for a factor that has no comparator spec.
    """
    spec = BENCHMARK_SPECS[factor]
    root = repo_root / spec.root
    archives: list[str] = []
    if root.is_dir():
        try:
            archives.extend(
                f"{spec.root}/{child.name}/{spec.archive_name}"
                for child in sorted(root.iterdir())
                if child.is_dir() and (child / spec.archive_name).is_file()
            )
        except OSError as exc:
            return BenchmarkLoad(
                factor=factor,
                status="failed",
                code=BENCHMARK_READ_FAILED,
                reason=f"the benchmark root {spec.root} cannot be listed: {exc}",
                searched_root=spec.root,
                candidate_archives=(),
                series=None,
            )
    if not archives:
        return BenchmarkLoad(
            factor=factor,
            status="absent",
            code=BENCHMARK_INPUT_ABSENT,
            reason=(
                f"no snapshot of {spec.archive_name} exists under {spec.root}: that raw zone is "
                "gitignored, so the frozen benchmark is absent from this checkout until WP5 "
                "acquires it (`make acquire-benchmarks`)"
            ),
            searched_root=spec.root,
            candidate_archives=(),
            series=None,
        )
    candidates = tuple(archives)
    if len(candidates) > 1:
        return BenchmarkLoad(
            factor=factor,
            status="failed",
            code=BENCHMARK_READ_FAILED,
            reason=(
                f"{len(candidates)} snapshot archives match {spec.archive_name}: "
                f"{list(candidates)}; [G p.12] freezes the release, so the comparison refuses to "
                "guess which snapshot to compare against"
            ),
            searched_root=spec.root,
            candidate_archives=candidates,
            series=None,
        )
    archive_path = candidates[0]
    archive = repo_root / archive_path
    digest: str
    try:
        raw = archive.read_bytes()
        text = read_single_member_text(raw, spec.member_name, spec.archive_name)
        digest = hashlib.sha256(raw).hexdigest()
        recorded = _snapshot_manifest_digest(archive)
        if recorded is not None and recorded != digest:
            raise ParseError(
                f"the archive digest {digest} does not match the snapshot manifest {recorded}; "
                "raw snapshots are immutable"
            )
        if spec.published_unit == "percent":
            months, values, missing = _parse_french_momentum(text)
        else:
            months, values, missing = _parse_jkp(text, spec)
    except (ParseError, OSError) as exc:
        return BenchmarkLoad(
            factor=factor,
            status="failed",
            code=BENCHMARK_READ_FAILED,
            reason=f"{archive_path} exists but cannot be read: {type(exc).__name__}: {exc}",
            searched_root=spec.root,
            candidate_archives=candidates,
            series=None,
        )
    series = BenchmarkSeries(
        spec=spec,
        archive_path=archive_path,
        archive_sha256=digest,
        first_month=months[0],
        last_month=months[-1],
        months=months,
        values=values,
        missing=missing,
    )
    return BenchmarkLoad(
        factor=factor,
        status="loaded",
        code=None,
        reason=(
            f"loaded {len(months)} months ({months[0]}..{months[-1]}) from {archive_path}; "
            f"{spec.published_unit} -> decimal conversions applied: {series.conversions_applied}"
        ),
        searched_root=spec.root,
        candidate_archives=candidates,
        series=series,
    )
