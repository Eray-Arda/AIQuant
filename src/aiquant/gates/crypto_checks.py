"""The checks the Gate B record runs ([G p.2] "checks performed"; plan PB6).

Seven checks, in the record's fixed order:

* the four committed, manifest-locked crypto fixture oracles (pb2 eligibility/universe, pb3 ledger,
  pb4 cost/risk/stress, pb5 baselines), each run exactly as ``make oracles`` runs them, so a broken
  oracle fails the record the same way it fails the gate; and
* two **independent replays** ([G p.34] B2's "independent replay"): ``python -m
  aiquant.crypto.ledger_cli --fixture pb3`` (the slow event reference against the fast engine over
  every pb3 program) and ``--fixture pb4`` (the PD13 v2 larger-ledger tolerance application); and
* one **read-out**: ``python -m aiquant.gates.tolerance_readout`` prints the pb4 report's own
  published tolerance block, so the record's materiality-cap arithmetic is a parsed measurement
  (F3) rather than an assumption about the fixture's equity.

The replays publish their readings on standard output, so this module parses them into exact
:class:`~fractions.Fraction` values (:func:`parse_pb3_replay`, :func:`parse_pb4_replay`) instead of
recomputing anything. Every printed decimal is parsed via :class:`decimal.Decimal`, so "inside the
applied tolerance" is evaluated on the published digits themselves.

The manifest guard, the subprocess discipline (constant argument vector, no shell, a hang timeout)
and the published :class:`~aiquant.gates.checks.CheckResult` form are the Gate A machinery,
unchanged: :func:`run_replay_check` calls
:func:`aiquant.gates.checks.execute_check`, which returns the captured stdout beside the same
``CheckResult`` the Gate A record serializes.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Final, TypeVar

from aiquant.gates import checks as ck
from aiquant.gates.errors import GateBError
from aiquant.gates.tolerance_readout import READOUT_MARKER
from aiquant.runs.numbers import decimal_text

__all__ = [
    "ACCEPTED_REPLAY_DIGESTS",
    "CRYPTO_CHECKS",
    "CRYPTO_CHECK_BY_ID",
    "DECOMPOSITION_COMPONENTS",
    "REPLAY_CHECKS",
    "REQUIRED_CHECK_IDS",
    "LedgerProgramReading",
    "LedgerReplayReadings",
    "ToleranceApplicationReadings",
    "ToleranceBlockReadings",
    "parse_pb3_replay",
    "parse_pb4_replay",
    "parse_tolerance_readout",
    "require_overall_consistency",
    "run_replay_check",
]

#: The five [G p.19] decomposition components, in the record's order, plus the residual term the
#: parity module publishes beside them (``difference_decomposition``).
DECOMPOSITION_COMPONENTS: Final[tuple[str, ...]] = (
    "timing",
    "fills",
    "rounding",
    "costs",
    "margin_events",
    "unexplained",
)

#: One ``<program>  <sha256>`` line of the pb3 replay; the id never carries two spaces (the
#: formatter pads nothing: ``f"{program_id}  {digest}"``).
_PROGRAM_LINE: Final = re.compile(r"^(\S+)  ([0-9a-f]{64})$")
_PARITY_LINE: Final = re.compile(
    r"^    parity (small_fixture|pd13_v2): largest single-event residual (.+?) "
    r"\(event (\d+|None)\), total (.+?), applied tolerance (.+?), (PASS|BLOCKED)$"
)
_DECOMPOSITION_LINE: Final = re.compile(r"^    decomposition (.+)$")
_ASSIGNMENT: Final = re.compile(r"(\w+)=(-?[0-9]+(?:\.[0-9]+)?)")
_OVERALL_LINE: Final = re.compile(r"^OVERALL  ([0-9a-f]{64})$")

_PB4_DIGEST_LINE: Final = re.compile(r"^pb4  ([0-9a-f]{64})$")

#: The replay digests the verifier accepted: D121's ``OVERALL`` for the pb3 replay (its event
#: hashes carry no spec field, so a spec version move does not touch it), and the pb4 report digest
#: **as of the v3 spec addendum** — the D121 reading
#: ``c8c8fb431e58f63aea574c6aee639fd4d227d09b309beab89de43e0aec3a04e7`` was the v2-era value, and
#: that report publishes ``spec_status``/``spec_sha256``, so its digest is a function of the spec
#: version by construction (specs/pb6_design.md escalation 4). A replay that prints anything else
#: refuses at build time: ``make gate-b`` alone catches a moved digest.
ACCEPTED_REPLAY_DIGESTS: Final[Mapping[str, Mapping[str, str]]] = MappingProxyType(
    {
        "pb3_ledger_replay": MappingProxyType(
            {"overall_sha256": "8707a61990479bc462f29fc393746977353c34411eba7d82f86b42cecf45ed98"}
        ),
        "pb4_tolerance_replay": MappingProxyType(
            {"report_digest": "ef92f4260ab442092f41c46119f3ddf80fd0a96148d6bc1d367c08f464d86d4f"}
        ),
    }
)
_PB4_TOLERANCE_LINE: Final = re.compile(
    r"^    tolerance (\d+) events: applied (.+?), verdict (PASS|FAIL|BLOCK)$"
)
_PB4_COST_LINE: Final = re.compile(r"^    cost scenario (.+)$")
_PB4_CAPACITY_LINE: Final = re.compile(r"^    capacity (.+)$")
_PB4_CLASS_III_LINE: Final = re.compile(r"^    class-\(iii\) equity (.+)$")
_PB4_CARRY_LINE: Final = re.compile(
    r"^    carry stress (survives|FAILS) with transfer_from_spot (.+)$"
)
_PB4_TREND_LINE: Final = re.compile(r"^    trend: (.+)$")


@dataclass(frozen=True, slots=True)
class LedgerProgramReading:
    """One pb3 program's parity and decomposition readings, exactly as the replay printed them."""

    program: str
    digest: str
    largest_single_event_residual: Fraction
    largest_single_event_index: int | None
    total_residual: Fraction
    applied_tolerance: Fraction
    verdict: str
    decomposition: Mapping[str, Fraction]

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record (exact decimal strings, the decomposition sorted by name)."""
        return MappingProxyType(
            {
                "program": self.program,
                "digest": self.digest,
                "largest_single_event_residual": _decimal_text(self.largest_single_event_residual),
                "largest_single_event_index": self.largest_single_event_index,
                "total_residual": _decimal_text(self.total_residual),
                "applied_tolerance": _decimal_text(self.applied_tolerance),
                "verdict": self.verdict,
                "decomposition": {
                    name: _decimal_text(value) for name, value in sorted(self.decomposition.items())
                },
            }
        )


@dataclass(frozen=True, slots=True)
class LedgerReplayReadings:
    """The pb3 replay's structured output: the regime, the programs and the overall digest."""

    family: str
    regime: str
    overall_sha256: str
    programs: tuple[LedgerProgramReading, ...]

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the replay."""
        return MappingProxyType(
            {
                "family": self.family,
                "regime": self.regime,
                "overall_sha256": self.overall_sha256,
                "programs": [dict(row.as_mapping()) for row in self.programs],
            }
        )


@dataclass(frozen=True, slots=True)
class ToleranceBlockReadings:
    """The pb4 report's published tolerance block (the materiality-cap arithmetic, measured)."""

    digest: str
    events: int
    sum_of_per_event_bounds: Fraction
    materiality_cap: Fraction
    mean_account_equity: Fraction
    applied_total_tolerance: Fraction
    per_event_bounds_satisfied: bool
    cap_exceeded: bool
    unexplained_events: tuple[int, ...]
    verdict: str

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the block (exact decimal strings)."""
        return MappingProxyType(
            {
                "digest": self.digest,
                "events": self.events,
                "sum_of_per_event_bounds": _decimal_text(self.sum_of_per_event_bounds),
                "materiality_cap": _decimal_text(self.materiality_cap),
                "mean_account_equity": _decimal_text(self.mean_account_equity),
                "applied_total_tolerance": _decimal_text(self.applied_total_tolerance),
                "per_event_bounds_satisfied": self.per_event_bounds_satisfied,
                "cap_exceeded": self.cap_exceeded,
                "unexplained_events": list(self.unexplained_events),
                "verdict": self.verdict,
            }
        )


@dataclass(frozen=True, slots=True)
class ToleranceApplicationReadings:
    """The pb4 replay's structured output (the PD13 v2 application and the load-bearing lines)."""

    digest: str
    events: int
    applied_total_tolerance: Fraction
    verdict: str
    cost_scenario: str
    capacity: str
    class_iii: str
    carry_stress_survives: bool
    carry_transfer_from_spot: Fraction
    trend: str

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the smaller-ledger application."""
        return MappingProxyType(
            {
                "digest": self.digest,
                "events": self.events,
                "applied_total_tolerance": _decimal_text(self.applied_total_tolerance),
                "verdict": self.verdict,
                "cost_scenario": self.cost_scenario,
                "capacity": self.capacity,
                "class_iii": self.class_iii,
                "carry_stress_survives": self.carry_stress_survives,
                "carry_transfer_from_spot": _decimal_text(self.carry_transfer_from_spot),
                "trend": self.trend,
            }
        )


def _decimal_text(value: Fraction) -> str:
    """The decimal text of an exact value, rendered exactly as the replay rendered it.

    The replay prints ``aiquant.runs.numbers.decimal_text`` of its own values, so re-rendering the
    parsed exact value with the same function reproduces the published digits character for
    character (and never rounds a residual to a friendlier-looking number).
    """
    return decimal_text(value)[0]


def _exact(text: str, where: str) -> Fraction:
    """Parse a printed decimal into an exact :class:`Fraction` (never a float)."""
    try:
        return Fraction(Decimal(text))
    except (ArithmeticError, ValueError) as error:
        raise GateBError(f"{where}: {text!r} is not a printed decimal") from error


def parse_pb3_replay(stdout: str) -> LedgerReplayReadings:
    """The pb3 replay's programs, residuals, applied tolerances and decomposition.

    Raises:
        GateBError: a program, parity, decomposition or ``OVERALL`` line is missing or malformed
            (the record never publishes a partial reading of a replay).
    """
    programs: list[LedgerProgramReading] = []
    regime: str | None = None
    overall: str | None = None
    current: dict[str, object] | None = None
    for line in stdout.splitlines():
        overall_match = _OVERALL_LINE.match(line)
        if overall_match is not None:
            overall = overall_match.group(1)
            continue
        program_match = _PROGRAM_LINE.match(line)
        if program_match is not None:
            current = {"program": program_match.group(1), "digest": program_match.group(2)}
            continue
        parity_match = _PARITY_LINE.match(line)
        if parity_match is not None:
            if current is None:
                raise GateBError("the pb3 replay printed a parity line before any program")
            regime = parity_match.group(1)
            current["largest_single_event_residual"] = _exact(
                parity_match.group(2), "largest single-event residual"
            )
            index = parity_match.group(3)
            current["largest_single_event_index"] = None if index == "None" else int(index)
            current["total_residual"] = _exact(parity_match.group(4), "total residual")
            current["applied_tolerance"] = _exact(parity_match.group(5), "applied tolerance")
            current["verdict"] = parity_match.group(6)
            continue
        decomposition_match = _DECOMPOSITION_LINE.match(line)
        if decomposition_match is not None:
            body = decomposition_match.group(1)
            values = {name: _exact(text, name) for name, text in _ASSIGNMENT.findall(body)}
            missing = [name for name in (*DECOMPOSITION_COMPONENTS, "total") if name not in values]
            if missing:
                raise GateBError(f"the decomposition line is missing {missing}: {body!r}")
            if current is None:
                raise GateBError("the pb3 replay printed a decomposition before any program")
            current["decomposition"] = MappingProxyType(values)
            programs.append(
                LedgerProgramReading(
                    program=str(current["program"]),
                    digest=str(current["digest"]),
                    largest_single_event_residual=_as_fraction(
                        current["largest_single_event_residual"]
                    ),
                    largest_single_event_index=_as_index(current["largest_single_event_index"]),
                    total_residual=_as_fraction(current["total_residual"]),
                    applied_tolerance=_as_fraction(current["applied_tolerance"]),
                    verdict=str(current["verdict"]),
                    decomposition=_as_decomposition(current["decomposition"]),
                )
            )
            current = None
    if overall is None:
        raise GateBError("the pb3 replay printed no OVERALL line")
    if regime is None:
        raise GateBError("the pb3 replay printed no parity line")
    if not programs:
        raise GateBError("the pb3 replay printed no program reading")
    return LedgerReplayReadings(
        family="pb3", regime=regime, overall_sha256=overall, programs=tuple(programs)
    )


def _as_fraction(node: object) -> Fraction:
    if not isinstance(node, Fraction):
        raise GateBError("the pb3 replay reading is incomplete")
    return node


def _as_index(node: object) -> int | None:
    if node is None or isinstance(node, int):
        return node
    raise GateBError("the pb3 replay reading carries a malformed event index")


def _as_decomposition(node: object) -> Mapping[str, Fraction]:
    if not isinstance(node, Mapping):
        raise GateBError("the pb3 replay reading carries no decomposition")
    out: dict[str, Fraction] = {}
    for name, value in node.items():
        if not isinstance(name, str) or not isinstance(value, Fraction):
            raise GateBError("the pb3 replay reading carries a malformed decomposition")
        out[name] = value
    return MappingProxyType(out)


def parse_pb4_replay(stdout: str) -> ToleranceApplicationReadings:
    """The pb4 replay's PD13 v2 application and its load-bearing lines.

    Raises:
        GateBError: any expected line is missing or malformed.
    """
    digest: str | None = None
    tolerance: tuple[int, Fraction, str] | None = None
    cost_scenario: str | None = None
    capacity: str | None = None
    class_iii: str | None = None
    carry: tuple[bool, Fraction] | None = None
    trend: str | None = None
    for line in stdout.splitlines():
        if (match := _PB4_DIGEST_LINE.match(line)) is not None:
            digest = match.group(1)
        elif (match := _PB4_TOLERANCE_LINE.match(line)) is not None:
            tolerance = (
                int(match.group(1)),
                _exact(match.group(2), "applied total tolerance"),
                match.group(3),
            )
        elif (match := _PB4_COST_LINE.match(line)) is not None:
            cost_scenario = match.group(1)
        elif (match := _PB4_CAPACITY_LINE.match(line)) is not None:
            capacity = match.group(1)
        elif (match := _PB4_CLASS_III_LINE.match(line)) is not None:
            class_iii = match.group(1)
        elif (match := _PB4_CARRY_LINE.match(line)) is not None:
            carry = (
                match.group(1) == "survives",
                _exact(match.group(2), "carry transfer from spot"),
            )
        elif (match := _PB4_TREND_LINE.match(line)) is not None:
            trend = match.group(1)
    if digest is None or tolerance is None or cost_scenario is None or capacity is None:
        raise GateBError("the pb4 replay printed no digest/tolerance/cost/capacity reading")
    if class_iii is None or carry is None or trend is None:
        raise GateBError("the pb4 replay printed no class-(iii)/carry/trend reading")
    return ToleranceApplicationReadings(
        digest=digest,
        events=tolerance[0],
        applied_total_tolerance=tolerance[1],
        verdict=tolerance[2],
        cost_scenario=cost_scenario,
        capacity=capacity,
        class_iii=class_iii,
        carry_stress_survives=carry[0],
        carry_transfer_from_spot=carry[1],
        trend=trend,
    )


def parse_tolerance_readout(stdout: str) -> ToleranceBlockReadings:
    """The pb4 report's tolerance block, parsed from the read-out's JSON line.

    Raises:
        GateBError: the marker or the JSON object is missing, or a value is malformed.
    """
    lines = [line for line in stdout.splitlines() if line.strip()]
    if READOUT_MARKER not in lines:
        raise GateBError(f"the tolerance read-out printed no {READOUT_MARKER} marker")
    index = lines.index(READOUT_MARKER)
    if index + 1 >= len(lines):
        raise GateBError("the tolerance read-out printed no JSON payload")
    try:
        payload = json.loads(lines[index + 1])
    except json.JSONDecodeError as error:
        raise GateBError(f"the tolerance read-out payload is not JSON: {error}") from error
    if not isinstance(payload, Mapping):
        raise GateBError("the tolerance read-out payload must be an object")
    block = payload.get("tolerance")
    if not isinstance(block, Mapping):
        raise GateBError("the tolerance read-out payload carries no tolerance block")
    for key in (
        "events",
        "sum_of_per_event_bounds",
        "materiality_cap",
        "mean_account_equity",
        "applied_total_tolerance",
        "per_event_bounds_satisfied",
        "cap_exceeded",
        "unexplained_events",
        "verdict",
    ):
        if key not in block:
            raise GateBError(f"the tolerance block is missing {key!r}")
    digest = _text_of(payload.get("digest"), "digest")
    if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise GateBError(f"the tolerance read-out digest {digest!r} is not a SHA-256")
    unexplained = block["unexplained_events"]
    if not isinstance(unexplained, list):
        raise GateBError("unexplained_events must be a list")
    return ToleranceBlockReadings(
        digest=digest,
        events=int(block["events"]),
        sum_of_per_event_bounds=_exact(str(block["sum_of_per_event_bounds"]), "sum of bounds"),
        materiality_cap=_exact(str(block["materiality_cap"]), "materiality cap"),
        mean_account_equity=_exact(str(block["mean_account_equity"]), "mean account equity"),
        applied_total_tolerance=_exact(
            str(block["applied_total_tolerance"]), "applied total tolerance"
        ),
        per_event_bounds_satisfied=bool(block["per_event_bounds_satisfied"]),
        cap_exceeded=bool(block["cap_exceeded"]),
        unexplained_events=tuple(int(item) for item in unexplained),
        verdict=_text_of(block["verdict"], "verdict"),
    )


def _text_of(node: object, where: str) -> str:
    if not isinstance(node, str) or not node:
        raise GateBError(f"the tolerance read-out {where} must be a non-empty string")
    return node


_Readings = TypeVar("_Readings")


def run_replay_check(
    spec: ck.CheckSpec,
    repo_root: Path,
    parser: Callable[[str], _Readings],
    python: str | None = None,
) -> tuple[ck.CheckResult, _Readings]:
    """Run one replay and parse its standard output; publish the same ``CheckResult``.

    Args:
        spec: the check (a constant argv over the committed ledger CLI).
        repo_root: the repository root the manifests and the subprocess are resolved against.
        parser: the pure ``stdout -> readings`` function of this module.
        python: the interpreter (defaults to the running interpreter).

    Raises:
        GateAError: the check-level refusals of :func:`aiquant.gates.checks.execute_check` (a
            manifest mismatch, a non-zero exit — which is how a blocking parity surfaces — an absent
            marker, or a pattern mismatch).
        GateBError: the printed output cannot be parsed.
    """
    result, stdout = ck.execute_check(spec, repo_root, python)
    readings = parser(stdout)
    _require_accepted_digests(spec.id, result)
    if isinstance(readings, LedgerReplayReadings):
        require_overall_consistency(readings)
    return result, readings


def require_overall_consistency(readings: LedgerReplayReadings) -> None:
    """The published per-program digests must reproduce the replay's own ``OVERALL`` digest.

    The pb3 command hashes ``"<program>:<digest>"`` per program (``aiquant.crypto.ledger_cli``),
    so a reading whose program list was truncated or edited cannot carry the accepted overall
    digest. This is the check that makes a mangled reading impossible to publish as the replay's.

    Raises:
        GateBError: the recomputed digest differs from the parsed ``OVERALL``.
    """
    joined = "\n".join(f"{row.program}:{row.digest}" for row in readings.programs)
    recomputed = hashlib.sha256(joined.encode("utf-8")).hexdigest()
    if recomputed != readings.overall_sha256:
        raise GateBError(
            f"the pb3 replay reading's {len(readings.programs)} program digests reproduce "
            f"{recomputed}, not its published OVERALL {readings.overall_sha256}: the reading is "
            "not the replay's own output"
        )


def _require_accepted_digests(check_id: str, result: ck.CheckResult) -> None:
    """Refuse a replay whose printed digest is not the one the verifier accepted (F5).

    Raises:
        GateBError: the pin moved, naming the check, the pin and both digests.
    """
    accepted = ACCEPTED_REPLAY_DIGESTS.get(check_id)
    if accepted is None:
        return
    printed = dict(result.pins)
    for name, expected in accepted.items():
        live = printed.get(name)
        if live != expected:
            raise GateBError(
                f"the {check_id} replay printed {name}={live!r}, not the accepted {expected!r}: "
                "the record never rebases a replay digest (a re-recorded digest is a controller "
                "decision and this pin is updated deliberately with the reason)"
            )


#: The checks, in the record's fixed order: the four fixture oracles, then the two replays.
CRYPTO_CHECKS: Final[tuple[ck.CheckSpec, ...]] = (
    ck.CheckSpec(
        id="pb2_universe_fixtures",
        argv=("tests/fixtures/hand/pb2/verify_oracle.py",),
        success_marker="ALL AGREE",
        evidence=(
            "tests/fixtures/hand/pb2/verify_oracle.py",
            "tests/fixtures/hand/pb2/MANIFEST.sha256",
        ),
        manifests=("tests/fixtures/hand/pb2",),
        count_pattern=r"^checks: (\d+)$",
    ),
    ck.CheckSpec(
        id="pb3_ledger_fixtures",
        argv=("tests/fixtures/hand/pb3/verify_oracle.py",),
        success_marker="RESULT: ALL AGREE",
        evidence=(
            "tests/fixtures/hand/pb3/verify_oracle.py",
            "tests/fixtures/hand/pb3/MANIFEST.sha256",
        ),
        manifests=("tests/fixtures/hand/pb3",),
        count_pattern=r"^PB3 oracle: (\d+) checks, 0 failures$",
    ),
    ck.CheckSpec(
        id="pb4_report_fixtures",
        argv=("tests/fixtures/hand/pb4/verify_oracle.py",),
        success_marker="RESULT: ALL AGREE",
        evidence=(
            "tests/fixtures/hand/pb4/verify_oracle.py",
            "tests/fixtures/hand/pb4/MANIFEST.sha256",
        ),
        manifests=("tests/fixtures/hand/pb4",),
        count_pattern=r"^PB4 oracle: (\d+) checks, 0 failures$",
    ),
    ck.CheckSpec(
        id="pb5_baseline_fixtures",
        argv=("tests/fixtures/hand/pb5/verify_oracle.py",),
        success_marker="RESULT: ALL AGREE",
        evidence=(
            "tests/fixtures/hand/pb5/verify_oracle.py",
            "tests/fixtures/hand/pb5/MANIFEST.sha256",
        ),
        manifests=("tests/fixtures/hand/pb5",),
        count_pattern=r"^PB5 oracle: (\d+) checks, 0 failures$",
    ),
    ck.CheckSpec(
        id="pb3_ledger_replay",
        argv=("-m", "aiquant.crypto.ledger_cli", "--fixture", "pb3"),
        success_marker="OVERALL",
        evidence=(
            "src/aiquant/crypto/ledger_cli.py",
            "tests/fixtures/hand/pb3/MANIFEST.sha256",
        ),
        manifests=("tests/fixtures/hand/pb3",),
        pins=(("overall_sha256", r"^OVERALL  ([0-9a-f]{64})$"),),
    ),
    ck.CheckSpec(
        id="pb4_tolerance_block",
        argv=("-m", "aiquant.gates.tolerance_readout"),
        success_marker=READOUT_MARKER,
        evidence=(
            "src/aiquant/gates/tolerance_readout.py",
            "tests/fixtures/hand/pb4/MANIFEST.sha256",
        ),
        manifests=("tests/fixtures/hand/pb4",),
        pins=(("report_digest", r'^\{"digest": "([0-9a-f]{64})"'),),
    ),
    ck.CheckSpec(
        id="pb4_tolerance_replay",
        argv=("-m", "aiquant.crypto.ledger_cli", "--fixture", "pb4"),
        success_marker="verdict PASS",
        evidence=(
            "src/aiquant/crypto/ledger_cli.py",
            "tests/fixtures/hand/pb4/MANIFEST.sha256",
        ),
        manifests=("tests/fixtures/hand/pb4",),
        pins=(("report_digest", r"^pb4  ([0-9a-f]{64})$"),),
    ),
)

#: The checks by id (a caller names a check; an unknown id raises).
CRYPTO_CHECK_BY_ID: Final[Mapping[str, ck.CheckSpec]] = {spec.id: spec for spec in CRYPTO_CHECKS}

#: The replay/read-out checks whose stdout this module parses (the oracles publish no readings).
REPLAY_CHECKS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "pb3_ledger_replay": "pb3",
        "pb4_tolerance_replay": "pb4",
        "pb4_tolerance_block": "pb4_block",
    }
)

#: The checks a run must produce, in order (the record refuses a bundle that omits one).
REQUIRED_CHECK_IDS: Final[Sequence[str]] = tuple(spec.id for spec in CRYPTO_CHECKS)
