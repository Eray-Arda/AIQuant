# ruff: noqa: PT018  (compound asserts narrow Optional values for the checks that follow)
"""WP7 (Gate A2): the independent hand-fixture oracle against the PIT join ([G p.6, 7, 11]).

The oracle is ``tests/fixtures/hand/wp7`` (never edited here). ``MANIFEST.sha256`` is verified
before any YAML is loaded. Every expected value, selection, reason, detail, route and error
code is compared exactly; values are ``Decimal`` (no binary floats in the comparison path).

Invariant tests on top of the fixtures:

* (a) future perturbation (fixture 02), (b) append-later-version replay (fixture 03),
* (c) prefix-vs-full equality for every fixture, every decision, both panels.
The hypothesis property (d) is in ``test_wp7_properties.py``.
"""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.calendar import nyse
from aiquant.pit import (
    JoinResult,
    JoinStatus,
    Panel,
    PeriodRule,
    PublishedAtPrecision,
    Query,
    RejectionCode,
    ReleaseSource,
    StatementVersion,
    VintageStatus,
    as_of_join,
    derive_clocks_from_acceptance_timestamp,
    derive_clocks_from_filing_date,
    derive_clocks_reconstructed,
    event_time_from_period_end,
    is_stale,
    june_formation_join,
    june_formation_rule,
    local_date_new_york,
    shift_months,
    staleness_cutoff,
    validate_dataset,
    write_statement_version_parquet,
)
from aiquant.pit.hindsight import hindsight_audit
from aiquant.pit.model import FiscalPeriod
from aiquant.pit.periods import PeriodRuleError
from aiquant.storage.reasons import MissingReason

PIT: Any = None  # the session PitStore, bound per module by tests/pit/conftest.py
RELEASE_PREFIX = "statement_version@"

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "hand" / "wp7"
FIXTURE_FILES = (
    "01_worked_example.yaml",
    "02_future_perturbation.yaml",
    "03_append_later_version.yaml",
    "04_latest_period_trap.yaml",
    "05_off_calendar_fye.yaml",
    "06_delayed_filing.yaml",
    "07_same_day_versions.yaml",
    "08_weekend_holiday_filing.yaml",
    "09_timestamp_delay_cases.yaml",
)
ROW_KEYS = frozenset(
    {
        "row_id",
        "entity",
        "concept",
        "period",
        "version",
        "value",
        "units",
        "form",
        "form_missing_reason",
        "accession",
        "accession_missing_reason",
        "fiscal_period",
        "vintage_status",
        "event_time",
        "published_at",
        "published_at_precision",
        "available_at",
        "ingested_at",
    }
)


# ---------------------------------------------------------------------------------------------
# Manifest verification (before any fixture is loaded) and YAML loading
# ---------------------------------------------------------------------------------------------


@cache
def _verified_manifest() -> tuple[str, ...]:
    """Verify ``MANIFEST.sha256`` against the files on disk; return the verified names."""
    manifest = FIXTURE_DIR / "MANIFEST.sha256"
    entries: dict[str, str] = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, name = line.partition("  ")
        entries[name.strip()] = digest.strip()
    on_disk = {
        p.name
        for p in FIXTURE_DIR.iterdir()
        if p.is_file() and p.name not in {"MANIFEST.sha256", "SCHEMA.md"}
    }
    if on_disk != set(entries):
        raise AssertionError(
            f"MANIFEST.sha256 does not list exactly the fixture files: "
            f"missing={sorted(on_disk - set(entries))} extra={sorted(set(entries) - on_disk)}"
        )
    for name, digest in sorted(entries.items()):
        actual = hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest()
        if actual != digest:
            raise AssertionError(f"fixture {name} differs from MANIFEST.sha256 (edited?)")
    return tuple(sorted(entries))


@cache
def _doc(name: str) -> dict[str, Any]:
    _verified_manifest()  # always before the first load
    loaded = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _instant(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _date(text: str) -> date:
    return date.fromisoformat(text)


def _decimal(raw: Any) -> Decimal:
    assert isinstance(raw, int | str) and not isinstance(raw, bool), (
        f"fixture numbers must load as int/str, got {type(raw).__name__}"
    )
    return Decimal(str(raw))


def _row(raw: dict[str, Any]) -> StatementVersion:
    unknown = set(raw) - ROW_KEYS
    assert not unknown, f"unknown row keys {sorted(unknown)} (schema drift)"
    fp = raw["fiscal_period"]
    return StatementVersion(
        row_id=raw["row_id"],
        entity=raw["entity"],
        concept=raw["concept"],
        period=raw["period"],
        version=raw["version"],
        value=_decimal(raw["value"]),
        units=raw["units"],
        form=raw["form"],
        accession=raw["accession"],
        fiscal_period=FiscalPeriod(fp["type"], _date(fp["period_start"]), _date(fp["period_end"])),
        vintage_status=VintageStatus(raw["vintage_status"]),
        event_time=_instant(raw["event_time"]),
        published_at=_instant(raw["published_at"]),
        published_at_precision=PublishedAtPrecision(raw["published_at_precision"]),
        available_at=_instant(raw["available_at"]),
        ingested_at=_instant(raw["ingested_at"]),
        form_missing_reason=(
            MissingReason(raw["form_missing_reason"]) if "form_missing_reason" in raw else None
        ),
        accession_missing_reason=(
            MissingReason(raw["accession_missing_reason"])
            if "accession_missing_reason" in raw
            else None
        ),
    )


def _rows(raw_rows: list[dict[str, Any]]) -> tuple[StatementVersion, ...]:
    return validate_dataset(_row(r) for r in raw_rows)


def _rule(raw: dict[str, Any]) -> PeriodRule:
    assert raw["annual"] is True
    return PeriodRule(calendar_year=raw["calendar_year"], max_age_months=raw["max_age_months"])


# ---------------------------------------------------------------------------------------------
# Checks: one per expected record, plus scenarios for prefix-vs-full
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RuleSpec:
    """How a decision derives its period rule: June formation offset or an explicit rule."""

    june_offset: int | None
    rule: PeriodRule | None


@dataclass(frozen=True)
class Scenario:
    sid: str
    rows: tuple[StatementVersion, ...]
    release_version: str | None  # fixture-local snapshot label -> the WP1 release version
    decisions: tuple[tuple[str, datetime, RuleSpec], ...]
    pairs: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Check:
    check_id: str
    scenario: Scenario
    decision_time: datetime
    spec: RuleSpec
    expected: dict[str, Any]
    primary: bool = True


def _spec(decision: dict[str, Any], default: PeriodRule | None) -> RuleSpec:
    kind = decision.get("period_rule")
    if kind == "june_formation_offset_1":
        return RuleSpec(1, None)
    if kind == "june_formation_offset_2":
        return RuleSpec(2, None)
    if kind == "explicit":
        return RuleSpec(None, _rule(decision["rule"]))
    assert kind is None, f"unknown period_rule {kind!r}"
    assert default is not None
    return RuleSpec(None, default)


def _pairs(
    rows: tuple[StatementVersion, ...], expected: list[dict[str, Any]]
) -> tuple[tuple[str, str], ...]:
    found = {(r.entity, r.concept) for r in rows} | {(e["entity"], e["concept"]) for e in expected}
    return tuple(sorted(found))


def _build(
    sid: str,
    rows: tuple[StatementVersion, ...],
    decisions: list[dict[str, Any]],
    expected: list[dict[str, Any]],
    default: PeriodRule | None,
    *,
    release_version: str | None = None,
    spec_of: Callable[[dict[str, Any], dict[str, Any]], RuleSpec] | None = None,
    primary: bool = True,
) -> tuple[Scenario, list[Check]]:
    by_id = {d["id"]: d for d in decisions}
    assert len(by_id) == len(decisions), "decision ids must be unique"
    spec_fn: Callable[[dict[str, Any], dict[str, Any]], RuleSpec] = spec_of or (
        lambda _exp, decision: _spec(decision, default)
    )
    scenario_decisions = tuple(
        (d["id"], _instant(d["time_utc"]), spec_fn({}, d)) for d in decisions
    )
    scenario = Scenario(sid, rows, release_version, scenario_decisions, _pairs(rows, expected))
    checks = []
    for idx, exp in enumerate(expected):
        decision = by_id[exp["decision"]]
        if "entity" in decision:
            assert decision["entity"] == exp["entity"]
        checks.append(
            Check(
                check_id=_check_id(sid, exp, idx),
                scenario=scenario,
                decision_time=_instant(decision["time_utc"]),
                spec=spec_fn(exp, decision),
                expected=exp,
                primary=primary,
            )
        )
    return scenario, checks


def _check_id(sid: str, exp: dict[str, Any], idx: int) -> str:
    panel = exp.get("panel", "pit")
    return f"{sid}::{exp['decision']}::{exp['entity']}::{exp['concept']}::{panel}::{idx}"


def _case_scenarios(name: str) -> tuple[list[Scenario], list[Check]]:
    scenarios: list[Scenario] = []
    checks: list[Check] = []
    for case in _doc(name)["cases"]:
        default = _rule(case["period_rule_default"])
        s, c = _build(
            f"{name[:2]}/{case['case_id']}",
            _rows(case["rows"]),
            case["decisions"],
            case["expected"],
            default,
        )
        scenarios.append(s)
        checks.extend(c)
    return scenarios, checks


def _fixture_02() -> tuple[list[Scenario], list[Check]]:
    doc = _doc("02_future_perturbation.yaml")
    default = _rule(doc["period_rule_default"])
    base_rows = _rows(doc["datasets"]["base"]["rows"])
    p1_rows = _p1_rows(doc, base_rows)
    p2_rows = _p2_rows(doc, base_rows)
    decisions = doc["decisions"]
    cut = _instant(doc["cut_time_utc"])
    time_of = {d["id"]: _instant(d["time_utc"]) for d in decisions}
    assert time_of[doc["cut_decision_id"]] == cut

    scenarios: list[Scenario] = []
    checks: list[Check] = []

    def add(
        sid: str, rows: tuple[StatementVersion, ...], expected: list[dict[str, Any]], primary: bool
    ) -> None:
        s, c = _build(sid, rows, decisions, expected, default, primary=primary)
        scenarios.append(s)
        checks.extend(c)

    add("02/base", base_rows, doc["expected_base"], True)
    add("02/P1_after_d", p1_rows, doc["expected_P1_after_d"], True)
    # P1 through d: identical to the base records, except the layer-2 hindsight of ENT_C.
    overrides = {
        (h["decision"], h["entity"], h["concept"]): h["hindsight"]
        for h in doc["expected_P1_hindsight_differences_through_d"]
    }
    through: list[dict[str, Any]] = []
    for base_rec in doc["expected_base"]:
        if time_of[base_rec["decision"]] <= cut:
            rec = dict(base_rec)
            key = (rec["decision"], rec["entity"], rec["concept"])
            if key in overrides:
                rec["hindsight"] = overrides[key]
            through.append(rec)
    add("02/P1_through_d", p1_rows, through, False)
    add("02/P2_ingestion_only", p2_rows, doc["expected_base"], False)
    return scenarios, checks


def _p1_rows(
    doc: dict[str, Any], base: tuple[StatementVersion, ...]
) -> tuple[StatementVersion, ...]:
    spec = doc["datasets"]["P1_future_changes"]
    rows = {r.row_id: r for r in base}
    for mod in spec["modify"]:
        assert set(mod["set"]) == {"value"}, "this fixture only modifies value in P1"
        rows[mod["row_id"]] = dataclasses.replace(
            rows[mod["row_id"]], value=_decimal(mod["set"]["value"])
        )
    for raw in spec["add"]:
        rows[raw["row_id"]] = _row(raw)
    return validate_dataset(rows.values())


def _p2_rows(
    doc: dict[str, Any], base: tuple[StatementVersion, ...]
) -> tuple[StatementVersion, ...]:
    rows = {r.row_id: r for r in base}
    for mod in doc["datasets"]["P2_ingestion_only"]["modify"]:
        assert set(mod["set"]) == {"ingested_at"}
        rows[mod["row_id"]] = dataclasses.replace(
            rows[mod["row_id"]], ingested_at=_instant(mod["set"]["ingested_at"])
        )
    return validate_dataset(rows.values())


def _snapshots_03() -> dict[str, tuple[StatementVersion, ...]]:
    doc = _doc("03_append_later_version.yaml")
    snaps: dict[str, tuple[StatementVersion, ...]] = {}
    for sid, spec in doc["snapshots"].items():
        if "rows" in spec:
            snaps[sid] = _rows(spec["rows"])
        else:
            snaps[sid] = validate_dataset(
                [*snaps[spec["derived_from"]], *(_row(r) for r in spec["append"])]
            )
    return snaps


def _fixture_03() -> tuple[list[Scenario], list[Check]]:
    doc = _doc("03_append_later_version.yaml")
    default = _rule(doc["period_rule_default"])
    scenarios: list[Scenario] = []
    checks: list[Check] = []
    for sid, rows in _snapshots_03().items():
        expected = doc[f"expected_{sid}"]
        assert {e["snapshot_id"] for e in expected} == {sid}
        s, c = _build(
            f"03/{sid}",
            rows,
            doc["decisions"],
            expected,
            default,
            release_version=sid,
        )
        scenarios.append(s)
        checks.extend(c)
    return scenarios, checks


def _fixture_04() -> tuple[list[Scenario], list[Check]]:
    doc = _doc("04_latest_period_trap.yaml")
    rows = _rows(doc["rows"])
    scenarios: list[Scenario] = []
    checks: list[Check] = []
    spec_by_key: dict[tuple[str, int], RuleSpec] = {}
    for did, offsets in doc["period_rules"].items():
        for label, spec in offsets.items():
            offset = int(label.removeprefix("offset"))
            if spec["source"].startswith("june_formation_offset_"):
                spec_by_key[(did, offset)] = RuleSpec(int(spec["source"][-1]), None)
                assert june_formation_rule(
                    _instant(next(d for d in doc["decisions"] if d["id"] == did)["time_utc"]),
                    offset,
                ) == _rule(spec["derived"])
            else:
                spec_by_key[(did, offset)] = RuleSpec(None, _rule(spec["rule"]))

    def spec_of(exp: dict[str, Any], decision: dict[str, Any]) -> RuleSpec:
        return spec_by_key[(decision["id"], exp["offset"])]

    # Scenario decisions: each decision under each offset.
    s_decisions = tuple(
        (
            f"{did}/offset{off}",
            _instant(next(d for d in doc["decisions"] if d["id"] == did)["time_utc"]),
            spec,
        )
        for (did, off), spec in sorted(spec_by_key.items())
    )
    scenario = Scenario(
        "04/latest_period_trap", rows, None, s_decisions, _pairs(rows, doc["expected"])
    )
    scenarios.append(scenario)
    by_id = {d["id"]: d for d in doc["decisions"]}
    for idx, exp in enumerate(doc["expected"]):
        decision = by_id[exp["decision"]]
        checks.append(
            Check(
                check_id=f"04::{exp['decision']}::offset{exp['offset']}::{exp['entity']}::{idx}",
                scenario=scenario,
                decision_time=_instant(decision["time_utc"]),
                spec=spec_of(exp, decision),
                expected=exp,
            )
        )
    return [scenario], checks


def _fixture_05() -> tuple[list[Scenario], list[Check]]:
    doc = _doc("05_off_calendar_fye.yaml")
    s, c = _build("05/off_calendar", _rows(doc["rows"]), doc["decisions"], doc["expected"], None)
    return [s], c


def _fixture_08() -> tuple[list[Scenario], list[Check]]:
    sub = _doc("08_weekend_holiday_filing.yaml")["join_subcase"]
    s, c = _build(
        "08/join_subcase",
        _rows(sub["rows"]),
        sub["decisions"],
        sub["expected"],
        _rule(sub["period_rule_default"]),
    )
    return [s], c


def _fixture_09() -> tuple[list[Scenario], list[Check]]:
    sub = _doc("09_timestamp_delay_cases.yaml")["join_subcase"]
    default = _rule(sub["period_rule_default"])
    scenarios: list[Scenario] = []
    checks: list[Check] = []
    for name, spec in sub["datasets"].items():
        expected = [e for e in sub["expected"] if e["dataset"] == name]
        s, c = _build(f"09/{name}", _rows(spec["rows"]), sub["decisions"], expected, default)
        scenarios.append(s)
        checks.extend(c)
    assert sum(1 for e in sub["expected"]) == sum(
        len([x for x in sub["expected"] if x["dataset"] == n]) for n in sub["datasets"]
    )
    return scenarios, checks


@cache
def _all() -> tuple[tuple[Scenario, ...], tuple[Check, ...]]:
    scenarios: list[Scenario] = []
    checks: list[Check] = []
    builders = (
        lambda: _case_scenarios("01_worked_example.yaml"),
        _fixture_02,
        _fixture_03,
        _fixture_04,
        _fixture_05,
        lambda: _case_scenarios("06_delayed_filing.yaml"),
        lambda: _case_scenarios("07_same_day_versions.yaml"),
        _fixture_08,
        _fixture_09,
    )
    for build in builders:
        s, c = build()
        scenarios.extend(s)
        checks.extend(c)
    return tuple(scenarios), tuple(checks)


def _count_expected_in_doc(name: str) -> int:
    """Independent count of primary expected records, straight from the YAML structure."""
    doc = _doc(name)
    if name.startswith(("01", "06", "07")):
        return sum(len(case["expected"]) for case in doc["cases"])
    if name.startswith("02"):
        return len(doc["expected_base"]) + len(doc["expected_P1_after_d"])
    if name.startswith("03"):
        return sum(len(doc[f"expected_{s}"]) for s in doc["snapshots"])
    if name.startswith(("04", "05")):
        return len(doc["expected"])
    return len(doc["join_subcase"]["expected"])  # 08, 09


# ---------------------------------------------------------------------------------------------
# Running a check and comparing exactly
# ---------------------------------------------------------------------------------------------


def _run(
    rows: tuple[StatementVersion, ...],
    when: datetime,
    spec: RuleSpec,
    panel: Panel,
    entity: str,
    concept: str,
    *,
    release_version: str | None = None,
) -> JoinResult:
    """Join against a persistent release holding exactly ``rows`` (D35)."""
    source = PIT.source(rows, version=release_version)
    query = [Query(entity, concept)]
    if spec.june_offset is not None:
        (result,) = june_formation_join(
            source, when, offset=spec.june_offset, queries=query, panel=panel
        )
        return result
    assert spec.rule is not None
    (result,) = as_of_join(source, when, queries=query, panel=panel, period_rule=spec.rule)
    return result


def _run_plain(*args: Any, **kwargs: Any) -> JoinResult:
    """:func:`_run` with the release identity neutralised: datasets that differ (a prefix, a
    perturbed copy) necessarily live in different releases, and only the decision is compared."""
    return dataclasses.replace(_run(*args, **kwargs), snapshot_id="-", snapshot_digest=None)


def _run_check(check: Check) -> JoinResult:
    sc = check.scenario
    return _run(
        sc.rows,
        check.decision_time,
        check.spec,
        Panel(check.expected.get("panel", "pit")),
        check.expected["entity"],
        check.expected["concept"],
        release_version=sc.release_version,
    )


def _assert_matches(
    result: JoinResult, exp: dict[str, Any], rows: tuple[StatementVersion, ...]
) -> None:
    where = f"{exp['decision']} {exp['entity']} {exp['concept']} {exp.get('panel', 'pit')}"
    assert result.entity == exp["entity"], where
    assert result.concept == exp["concept"], where
    assert result.panel.value == exp.get("panel", "pit"), where
    assert result.status.value == exp["status"], f"{where}: {result}"
    if "snapshot_id" in exp:
        # The fixture-local label is the version of the persistent WP1 release (D35).
        assert result.snapshot_id == RELEASE_PREFIX + exp["snapshot_id"], where
    if "step1_row_ids" in exp:
        assert result.step1_row_ids == frozenset(exp["step1_row_ids"]), where
    if exp["status"] == "rejected":
        assert "step2" not in exp
        assert result.step2 is None, where
    else:
        assert result.step2_map() == exp["step2"], where
    for forbidden in exp.get("forbidden_values", []):
        assert result.value != _decimal(forbidden), f"{where}: returned forbidden {forbidden}"
    if exp["status"] == "selected":
        assert result.period == exp["period"], where
        assert result.version == exp["version"], where
        assert result.value == _decimal(exp["value"]), where
        assert result.row_id == exp["row_id"], where
        assert result.reason_code is None and result.detail is None and result.error_code is None
        if "exclude_from_PIT_claim" in exp:
            assert result.exclude_from_pit_claim is exp["exclude_from_PIT_claim"], where
        elif result.panel is Panel.PIT:
            assert result.exclude_from_pit_claim is None, where
    elif exp["status"] == "missing":
        assert exp["value"] is None
        assert result.value is None, where
        assert result.reason_code is MissingReason(exp["reason_code"]), where
        assert result.detail is not None and result.detail.value == exp["detail"], where
        expected_route = exp.get("route")
        assert (None if result.route is None else result.route.value) == expected_route, where
        assert result.period is None and result.version is None and result.row_id is None
        if "hindsight" in exp:
            audit = hindsight_audit(result, rows)
            assert audit.reason_code.value == exp["hindsight"]["reason_code"], where
            assert audit.cause.value == exp["hindsight"]["cause"], where
    else:
        assert result.value is None, where
        assert result.error_code is not None and result.error_code.value == exp["error_code"], where
        assert result.message is not None
        for needle in exp["error_message_must_contain"]:
            assert needle.lower() in result.message.lower(), f"{where}: {needle!r} not in message"
        assert result.period is None and result.row_id is None
        with pytest.raises(ValueError, match=exp["error_code"]):
            result.raise_if_rejected()
    if "derived_period_rule" in exp:
        assert result.period_rule == _rule(exp["derived_period_rule"]), where


# ---------------------------------------------------------------------------------------------
# Month-end close schedule: ILLUSTRATIVE (the project schedule is a WP8 choice)
# ---------------------------------------------------------------------------------------------


def month_end_close_schedule(instant_utc: datetime) -> datetime:
    """First close of the last NYSE session of a month at or after the instant (illustrative)."""
    year, month = instant_utc.year, instant_utc.month
    while True:
        close = nyse.session_close_utc(nyse.last_session_of_month(year, month))
        if close >= instant_utc:
            return close
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


# ---------------------------------------------------------------------------------------------
# Availability cases
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AvailCase:
    case_id: str
    method: str
    filing_date_local: date | None
    accepted_at: datetime | None
    delay_hours: int | None
    lag_date_local: date | None
    expected_published_at: datetime | None
    expected_available_at: datetime
    ready_utc: datetime | None
    row: StatementVersion | None


def _avail_from_block(prefix: str, block: dict[str, Any], row: StatementVersion) -> AvailCase:
    method = block["method"]
    accepted = _instant(block["accepted_at_utc"]) if "accepted_at_utc" in block else None
    return AvailCase(
        case_id=f"{prefix}/{block['row_id']}",
        method=method,
        filing_date_local=_date(block["filing_date_local"])
        if "filing_date_local" in block
        else None,
        accepted_at=accepted,
        delay_hours=block.get("operational_delay_hours"),
        lag_date_local=_date(block["lag_date_local"]) if "lag_date_local" in block else None,
        expected_published_at=(
            _instant(block["expected_published_at"])
            if "expected_published_at" in block
            else accepted
        ),
        expected_available_at=_instant(block["expected_available_at"]),
        ready_utc=_instant(block["ready_utc"]) if "ready_utc" in block else None,
        row=row,
    )


def _availability_cases() -> list[AvailCase]:
    cases: list[AvailCase] = []
    # 01, 06, 07: blocks inside cases.
    for name in ("01_worked_example.yaml", "06_delayed_filing.yaml", "07_same_day_versions.yaml"):
        for case in _doc(name)["cases"]:
            rows = {r.row_id: r for r in _rows(case["rows"])}
            cases.extend(
                _avail_from_block(f"{name[:2]}/{case['case_id']}", block, rows[block["row_id"]])
                for block in case["availability"]
            )
    # 02: availability_derivations across base + added rows. 03: across all snapshots.
    doc02 = _doc("02_future_perturbation.yaml")
    rows02 = {r.row_id: r for r in _p1_rows(doc02, _rows(doc02["datasets"]["base"]["rows"]))}
    cases.extend(
        _avail_from_block("02", block, rows02[block["row_id"]])
        for block in doc02["availability_derivations"]
    )
    rows03 = {r.row_id: r for rs in _snapshots_03().values() for r in rs}
    cases.extend(
        _avail_from_block("03", block, rows03[block["row_id"]])
        for block in _doc("03_append_later_version.yaml")["availability_derivations"]
    )
    for name, prefix in (("04_latest_period_trap.yaml", "04"), ("05_off_calendar_fye.yaml", "05")):
        doc = _doc(name)
        rows = {r.row_id: r for r in _rows(doc["rows"])}
        cases.extend(
            _avail_from_block(prefix, block, rows[block["row_id"]])
            for block in doc["availability_derivations"]
        )
    # 08: availability_cases (pure) and the join subcase rows.
    doc08 = _doc("08_weekend_holiday_filing.yaml")
    by_case08: dict[int, AvailCase] = {}
    for raw in doc08["availability_cases"]:
        case = AvailCase(
            case_id=f"08/case{raw['case']}",
            method="filing_date_only",
            filing_date_local=_date(raw["filing_date_local"]),
            accepted_at=None,
            delay_hours=None,
            lag_date_local=None,
            expected_published_at=_instant(raw["expected_published_at"]),
            expected_available_at=_instant(raw["expected_available_at"]),
            ready_utc=None,
            row=None,
        )
        by_case08[raw["case"]] = case
        cases.append(case)
    sub08 = doc08["join_subcase"]
    for row in _rows(sub08["rows"]):
        ref = by_case08[sub08["availability_rows"][row.row_id]["case"]]
        cases.append(dataclasses.replace(ref, case_id=f"08/join/{row.row_id}", row=row))
    # 09: pure cases with several delays, and the join subcase rows.
    doc09 = _doc("09_timestamp_delay_cases.yaml")
    by_case09: dict[tuple[int, int], AvailCase] = {}
    for raw in doc09["availability_cases"]:
        for res in raw["results"]:
            accepted = _instant(raw["accepted_at_utc"])
            case = AvailCase(
                case_id=f"09/case{raw['case']}/delay{res['delay_hours']}",
                method="acceptance_timestamp",
                filing_date_local=None,
                accepted_at=accepted,
                delay_hours=res["delay_hours"],
                lag_date_local=None,
                expected_published_at=accepted,
                expected_available_at=_instant(res["expected_available_at"]),
                ready_utc=_instant(res["ready_utc"]),
                row=None,
            )
            by_case09[(raw["case"], res["delay_hours"])] = case
            cases.append(case)
    for name, spec in doc09["join_subcase"]["datasets"].items():
        for row in _rows(spec["rows"]):
            ref_spec = spec["availability_rows"][row.row_id]
            ref = by_case09[(ref_spec["case"], ref_spec["delay_hours"])]
            cases.append(dataclasses.replace(ref, case_id=f"09/join/{name}/{row.row_id}", row=row))
    return cases


AVAILABILITY_CASES = _availability_cases()


@pytest.mark.parametrize("case", AVAILABILITY_CASES, ids=[c.case_id for c in AVAILABILITY_CASES])
def test_availability_matches_oracle(case: AvailCase) -> None:
    if case.method == "filing_date_only":
        assert case.filing_date_local is not None
        derived = derive_clocks_from_filing_date(case.filing_date_local)
        assert derived.published_at_precision is PublishedAtPrecision.DATE
    elif case.method == "acceptance_timestamp":
        assert case.accepted_at is not None and case.delay_hours is not None
        delay = timedelta(hours=case.delay_hours)
        if case.ready_utc is not None:
            assert case.accepted_at + delay == case.ready_utc
        derived = derive_clocks_from_acceptance_timestamp(
            case.accepted_at, operational_delay=delay, decision_schedule=month_end_close_schedule
        )
        assert derived.published_at_precision is PublishedAtPrecision.INSTANT
    else:
        assert case.method == "reconstruction_lag_then_filing_date_rule"
        assert case.lag_date_local is not None
        derived = derive_clocks_reconstructed(case.lag_date_local)
        assert derived.published_at_precision is PublishedAtPrecision.RECONSTRUCTED
    assert derived.available_at == case.expected_available_at
    if case.expected_published_at is not None:
        assert derived.published_at == case.expected_published_at
    if case.row is not None:
        assert derived.available_at == case.row.available_at
        assert derived.published_at == case.row.published_at
        assert derived.published_at_precision is case.row.published_at_precision
        assert case.row.event_time == event_time_from_period_end(case.row.fiscal_period.period_end)


# ---------------------------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------------------------


def test_manifest_sha256_is_verified_first() -> None:
    """Every fixture file matches ``MANIFEST.sha256`` exactly (no accidental edits)."""
    assert _verified_manifest() == tuple(sorted((*FIXTURE_FILES, "verify_oracle.py")))


def test_all_nine_fixture_files_load() -> None:
    for name in FIXTURE_FILES:
        assert _doc(name)["schema_version"] == 1


def test_every_expected_record_has_a_check() -> None:
    """No expected record is skipped by the harness (independent count from the YAML)."""
    _, checks = _all()
    for name in FIXTURE_FILES:
        prefix = name[:2]
        primary = [c for c in checks if c.check_id.startswith(f"{prefix}") and c.primary]
        assert len(primary) == _count_expected_in_doc(name), name
    assert len({c.check_id for c in checks}) == len(checks)


_CHECKS = _all()[1]


@pytest.mark.parametrize("check", _CHECKS, ids=[c.check_id for c in _CHECKS])
def test_expected_record(check: Check) -> None:
    """Every expected selection / missing reason / rejection code matches exactly."""
    result = _run_check(check)
    _assert_matches(result, check.expected, check.scenario.rows)


def test_worked_example_june_100_september_80() -> None:
    """[G p.6]: June may use 100 and not 80, September can use 80 (fixture 01 A, B, C)."""
    for case in _doc("01_worked_example.yaml")["cases"][:3]:
        rows = _rows(case["rows"])
        default = _rule(case["period_rule_default"])
        ids = {d["id"]: _instant(d["time_utc"]) for d in case["decisions"]}
        june_id = next(d["id"] for d in case["decisions"] if d.get("period_rule"))
        june = _run(rows, ids[june_id], RuleSpec(1, None), Panel.PIT, "ENT_A", "StockholdersEquity")
        assert june.value == Decimal(100) and june.value != Decimal(80)
        sep_id = max(ids, key=lambda k: ids[k])
        sep = _run(
            rows, ids[sep_id], RuleSpec(None, default), Panel.PIT, "ENT_A", "StockholdersEquity"
        )
        assert sep.value == Decimal(80)


def test_june_query_with_only_the_revised_value_never_returns_80() -> None:
    """[G p.6]: a database with only the revised value must not feed a PIT factor."""
    case = next(c for c in _doc("01_worked_example.yaml")["cases"] if c["case_id"].startswith("D_"))
    rows = _rows(case["rows"])
    assert [r.vintage_status for r in rows] == [VintageStatus.RESTATED_UNKNOWN_VINTAGE]
    for decision in case["decisions"]:
        when = _instant(decision["time_utc"])
        for spec in (RuleSpec(1, None), RuleSpec(None, _rule(case["period_rule_default"]))):
            if spec.june_offset is not None and local_date_new_york(when).month != 6:
                continue
            res = _run(rows, when, spec, Panel.PIT, "ENT_A", "StockholdersEquity")
            assert res.status is JoinStatus.MISSING and res.value is None
            assert res.step1_row_ids == frozenset()


# (c) prefix-vs-full ----------------------------------------------------------------------------

_SCENARIOS = _all()[0]


@pytest.mark.parametrize("scenario", _SCENARIOS, ids=[s.sid for s in _SCENARIOS])
def test_prefix_equals_full(scenario: Scenario) -> None:
    """Truncating to rows published at or before d never changes the output at d (every d)."""
    for _did, when, spec in scenario.decisions:
        prefix = tuple(r for r in scenario.rows if r.published_at <= when)
        for panel in Panel:
            for entity, concept in scenario.pairs:
                full = _run_plain(scenario.rows, when, spec, panel, entity, concept)
                cut = _run_plain(prefix, when, spec, panel, entity, concept)
                assert full == cut, (scenario.sid, _did, panel, entity, concept)


def test_prefix_truncation_is_not_vacuous() -> None:
    """At least some decisions drop rows in the prefix (otherwise (c) proves nothing)."""
    dropped = 0
    for scenario in _SCENARIOS:
        for _did, when, _ in scenario.decisions:
            dropped += sum(1 for r in scenario.rows if r.published_at > when)
    assert dropped > 50


# (a) future perturbation (fixture 02) -----------------------------------------------------------


def _fixture02_bundle() -> tuple[
    dict[str, Any],
    tuple[StatementVersion, ...],
    tuple[StatementVersion, ...],
    tuple[StatementVersion, ...],
]:
    doc = _doc("02_future_perturbation.yaml")
    base = _rows(doc["datasets"]["base"]["rows"])
    return doc, base, _p1_rows(doc, base), _p2_rows(doc, base)


def test_invariant1_future_perturbation_through_d_and_visible_after_d() -> None:
    doc, base, p1, _ = _fixture02_bundle()
    default = _rule(doc["period_rule_default"])
    cut = _instant(doc["cut_time_utc"])
    # P1 differs from the base only in rows with published_at and available_at after d.
    changed = {r.row_id for r in p1} ^ {r.row_id for r in base}
    changed |= {r.row_id for r in p1 if r.row_id in {b.row_id for b in base} and r not in base}
    assert changed == {"r2", "r6", "r7", "r8"}
    for row in p1:
        if row.row_id in changed:
            assert row.published_at > cut and row.available_at > cut
    pairs = [(q["entity"], q["concept"]) for q in doc["queries"]]
    differing_after = 0
    for dec in doc["decisions"]:
        when = _instant(dec["time_utc"])
        spec = RuleSpec(1, None) if dec.get("period_rule") else RuleSpec(None, default)
        for entity, concept in pairs:
            res_base = _run_plain(base, when, spec, Panel.PIT, entity, concept)
            res_p1 = _run_plain(p1, when, spec, Panel.PIT, entity, concept)
            if when <= cut:
                assert res_p1 == res_base, (dec["id"], entity, concept)
            else:
                differing_after += res_p1 != res_base
    # Non-vacuity: the perturbation is visible after d
    # (ENT_A Df, Dg; ENT_B De, Df, Dg; ENT_C De, Df, Dg).
    assert differing_after == 8
    for rec in doc["expected_P1_after_d"]:
        when = _instant(next(d for d in doc["decisions"] if d["id"] == rec["decision"])["time_utc"])
        res_base = _run_plain(
            base, when, RuleSpec(None, default), Panel.PIT, rec["entity"], rec["concept"]
        )
        res_p1 = _run_plain(
            p1, when, RuleSpec(None, default), Panel.PIT, rec["entity"], rec["concept"]
        )
        assert (res_base != res_p1) is rec["differs_from_base"], rec["decision"]


def test_invariant1_ingested_at_is_provenance_only() -> None:
    doc, base, _, p2 = _fixture02_bundle()
    assert p2 != base  # the perturbation exists
    default = _rule(doc["period_rule_default"])
    for dec in doc["decisions"]:
        when = _instant(dec["time_utc"])
        spec = RuleSpec(1, None) if dec.get("period_rule") else RuleSpec(None, default)
        for q in doc["queries"]:
            res_base = _run_plain(base, when, spec, Panel.PIT, q["entity"], q["concept"])
            res_p2 = _run_plain(p2, when, spec, Panel.PIT, q["entity"], q["concept"])
            assert res_base == res_p2
            if res_base.status is JoinStatus.MISSING:
                assert hindsight_audit(res_base, base) == hindsight_audit(res_p2, p2)


def test_hindsight_is_not_part_of_invariant1() -> None:
    """Layer 2 may differ through d because it reads the future (excluded by W06)."""
    doc, base, p1, _ = _fixture02_bundle()
    default = _rule(doc["period_rule_default"])
    for h in doc["expected_P1_hindsight_differences_through_d"]:
        when = _instant(next(d for d in doc["decisions"] if d["id"] == h["decision"])["time_utc"])
        spec = RuleSpec(1, None) if h["decision"] == "Dd" else RuleSpec(None, default)
        res_base = _run_plain(base, when, spec, Panel.PIT, h["entity"], h["concept"])
        res_p1 = _run_plain(p1, when, spec, Panel.PIT, h["entity"], h["concept"])
        assert res_base == res_p1  # layer 1 identical
        assert hindsight_audit(res_base, base) != hindsight_audit(res_p1, p1)


# (b) append-later-version replay (fixture 03) ---------------------------------------------------


def _replay(rows: tuple[StatementVersion, ...], sid: str) -> list[JoinResult]:
    doc = _doc("03_append_later_version.yaml")
    default = _rule(doc["period_rule_default"])
    out: list[JoinResult] = []
    for dec in doc["decisions"]:
        spec = _spec(dec, default)
        out.extend(
            _run(
                rows,
                _instant(dec["time_utc"]),
                spec,
                Panel.PIT,
                q["entity"],
                q["concept"],
                release_version=sid,
            )
            for q in doc["queries"]
        )
    return out


def _unsnapshot(results: list[JoinResult]) -> list[JoinResult]:
    return [dataclasses.replace(r, snapshot_id="-", snapshot_digest=None) for r in results]


def test_invariant2_append_later_version_replay() -> None:
    doc = _doc("03_append_later_version.yaml")
    snaps = _snapshots_03()
    before = _replay(snaps["SNAP_S1"], "SNAP_S1")
    s2 = _replay(snaps["SNAP_S2"], "SNAP_S2")
    s3 = _replay(snaps["SNAP_S3"], "SNAP_S3")
    after = _replay(snaps["SNAP_S1"], "SNAP_S1")
    # R1: replay of SNAP_S1 is unchanged after SNAP_S2 and SNAP_S3 exist.
    assert before == after
    for res in before:
        _assert_matches(
            res,
            next(
                e
                for e in doc["expected_SNAP_S1"]
                if e["decision"] == _decision_id(res.decision_utc, doc)
                and e["entity"] == res.entity
            ),
            snaps["SNAP_S1"],
        )
    # R5: every record carries its snapshot id.
    assert {r.snapshot_id for r in before} == {RELEASE_PREFIX + "SNAP_S1"}
    assert {r.snapshot_id for r in s2} == {RELEASE_PREFIX + "SNAP_S2"}
    assert {r.snapshot_id for r in s3} == {RELEASE_PREFIX + "SNAP_S3"}
    labels = [(dec["id"], q["entity"]) for dec in doc["decisions"] for q in doc["queries"]]
    s1_plain, s2_plain, s3_plain = _unsnapshot(before), _unsnapshot(s2), _unsnapshot(s3)
    for idx, (decision_id, entity) in enumerate(labels):
        early = decision_id in {"T1", "T2", "T3", "T4"}
        if entity == "ENT_A":
            # R2 / R3: S2 equals S1 until the appended version is available, then differs.
            assert (s2_plain[idx] == s1_plain[idx]) is early, (decision_id, entity)
            # R4 (ENT_A part): S3 equals S1.
            assert s3_plain[idx] == s1_plain[idx]
        else:
            assert s2_plain[idx] == s1_plain[idx]
            # R4: the back-filled row changes ENT_B at every decision (the snapshot id changed).
            assert s3_plain[idx] != s1_plain[idx], (decision_id, entity)
    # equals_S1 flags of the oracle agree with the computed comparison.
    for name, results in (("SNAP_S2", s2_plain), ("SNAP_S3", s3_plain)):
        for exp in doc[f"expected_{name}"]:
            idx = labels.index((exp["decision"], exp["entity"]))
            assert (results[idx] == s1_plain[idx]) is exp["equals_S1"], (name, exp["decision"])


def _decision_id(when: datetime, doc: dict[str, Any]) -> str:
    return next(d["id"] for d in doc["decisions"] if _instant(d["time_utc"]) == when)


def test_same_snapshot_id_with_different_content_fails_visibly() -> None:
    """Fixture 03 integration case: the bytes behind release SNAP_S1 now hold SNAP_S2's rows."""
    doc = _doc("03_append_later_version.yaml")
    neg = doc["integration_negative_case"]
    snaps = _snapshots_03()
    req = neg["request"]
    source = PIT.source(snaps["SNAP_S1"], version=req["snapshot_id"])
    when = _instant(next(d for d in doc["decisions"] if d["id"] == req["decision"])["time_utc"])
    rule = _rule(doc["period_rule_default"])

    def run() -> JoinResult:
        (res,) = as_of_join(
            source,
            when,
            queries=[Query(req["entity"], req["concept"])],
            panel=Panel.PIT,
            period_rule=rule,
        )
        return res

    assert run().status is not JoinStatus.REJECTED  # intact release: a decision
    (target,) = sorted(PIT.release_dir(source).glob("*.parquet"))
    target.chmod(0o644)
    write_statement_version_parquet(snaps["SNAP_S2"], target)  # different content, same id
    result = run()
    exp = neg["expected"]
    assert result.status is JoinStatus.REJECTED
    assert result.error_code is RejectionCode.SNAPSHOT_CONTENT_MISMATCH
    assert result.error_code.value == exp["error_code"]
    assert result.value is None and result.value != Decimal(exp["must_not_return_value"])
    assert result.message is not None
    for needle in exp["error_message_must_contain"]:
        assert needle in result.message
    # A published release cannot be re-published under the same id with other content either.
    with pytest.raises(AssertionError, match="immutable"):
        PIT.source(snaps["SNAP_S2"], version=req["snapshot_id"])


# ---------------------------------------------------------------------------------------------


def test_manifest_sha256_is_verified_first() -> None:
    """Every fixture file matches ``MANIFEST.sha256`` exactly (no accidental edits)."""
    assert _verified_manifest() == tuple(sorted((*FIXTURE_FILES, "verify_oracle.py")))


def test_all_nine_fixture_files_load() -> None:
    for name in FIXTURE_FILES:
        assert _doc(name)["schema_version"] == 1


def test_every_expected_record_has_a_check() -> None:
    """No expected record is skipped by the harness (independent count from the YAML)."""
    _, checks = _all()
    for name in FIXTURE_FILES:
        prefix = name[:2]
        primary = [c for c in checks if c.check_id.startswith(f"{prefix}") and c.primary]
        assert len(primary) == _count_expected_in_doc(name), name
    assert len({c.check_id for c in checks}) == len(checks)


_CHECKS = _all()[1]


@pytest.mark.parametrize("check", _CHECKS, ids=[c.check_id for c in _CHECKS])
def test_expected_record(check: Check) -> None:
    """Every expected selection / missing reason / rejection code matches exactly."""
    result = _run_check(check)
    _assert_matches(result, check.expected, check.scenario.rows)


def test_worked_example_june_100_september_80() -> None:
    """[G p.6]: June may use 100 and not 80, September can use 80 (fixture 01 A, B, C)."""
    for case in _doc("01_worked_example.yaml")["cases"][:3]:
        rows = _rows(case["rows"])
        default = _rule(case["period_rule_default"])
        ids = {d["id"]: _instant(d["time_utc"]) for d in case["decisions"]}
        june_id = next(d["id"] for d in case["decisions"] if d.get("period_rule"))
        june = _run(rows, ids[june_id], RuleSpec(1, None), Panel.PIT, "ENT_A", "StockholdersEquity")
        assert june.value == Decimal(100) and june.value != Decimal(80)
        sep_id = max(ids, key=lambda k: ids[k])
        sep = _run(
            rows, ids[sep_id], RuleSpec(None, default), Panel.PIT, "ENT_A", "StockholdersEquity"
        )
        assert sep.value == Decimal(80)


def test_june_query_with_only_the_revised_value_never_returns_80() -> None:
    """[G p.6]: a database with only the revised value must not feed a PIT factor."""
    case = next(c for c in _doc("01_worked_example.yaml")["cases"] if c["case_id"].startswith("D_"))
    rows = _rows(case["rows"])
    assert [r.vintage_status for r in rows] == [VintageStatus.RESTATED_UNKNOWN_VINTAGE]
    for decision in case["decisions"]:
        when = _instant(decision["time_utc"])
        for spec in (RuleSpec(1, None), RuleSpec(None, _rule(case["period_rule_default"]))):
            if spec.june_offset is not None and local_date_new_york(when).month != 6:
                continue
            res = _run(rows, when, spec, Panel.PIT, "ENT_A", "StockholdersEquity")
            assert res.status is JoinStatus.MISSING and res.value is None
            assert res.step1_row_ids == frozenset()


# (c) prefix-vs-full ----------------------------------------------------------------------------

_SCENARIOS = _all()[0]


@pytest.mark.parametrize("scenario", _SCENARIOS, ids=[s.sid for s in _SCENARIOS])
def test_prefix_equals_full(scenario: Scenario) -> None:
    """Truncating to rows published at or before d never changes the output at d (every d)."""
    for _did, when, spec in scenario.decisions:
        prefix = tuple(r for r in scenario.rows if r.published_at <= when)
        for panel in Panel:
            for entity, concept in scenario.pairs:
                full = _run(scenario.rows, when, spec, panel, entity, concept)
                cut = _run(prefix, when, spec, panel, entity, concept)
                assert full == cut, (scenario.sid, _did, panel, entity, concept)


def test_prefix_truncation_is_not_vacuous() -> None:
    """At least some decisions drop rows in the prefix (otherwise (c) proves nothing)."""
    dropped = 0
    for scenario in _SCENARIOS:
        for _did, when, _ in scenario.decisions:
            dropped += sum(1 for r in scenario.rows if r.published_at > when)
    assert dropped > 50


# (a) future perturbation (fixture 02) -----------------------------------------------------------


def _fixture02_bundle() -> tuple[
    dict[str, Any],
    tuple[StatementVersion, ...],
    tuple[StatementVersion, ...],
    tuple[StatementVersion, ...],
]:
    doc = _doc("02_future_perturbation.yaml")
    base = _rows(doc["datasets"]["base"]["rows"])
    return doc, base, _p1_rows(doc, base), _p2_rows(doc, base)


def test_invariant1_future_perturbation_through_d_and_visible_after_d() -> None:
    doc, base, p1, _ = _fixture02_bundle()
    default = _rule(doc["period_rule_default"])
    cut = _instant(doc["cut_time_utc"])
    # P1 differs from the base only in rows with published_at and available_at after d.
    changed = {r.row_id for r in p1} ^ {r.row_id for r in base}
    changed |= {r.row_id for r in p1 if r.row_id in {b.row_id for b in base} and r not in base}
    assert changed == {"r2", "r6", "r7", "r8"}
    for row in p1:
        if row.row_id in changed:
            assert row.published_at > cut and row.available_at > cut
    pairs = [(q["entity"], q["concept"]) for q in doc["queries"]]
    differing_after = 0
    for dec in doc["decisions"]:
        when = _instant(dec["time_utc"])
        spec = RuleSpec(1, None) if dec.get("period_rule") else RuleSpec(None, default)
        for entity, concept in pairs:
            res_base = _run(base, when, spec, Panel.PIT, entity, concept)
            res_p1 = _run(p1, when, spec, Panel.PIT, entity, concept)
            if when <= cut:
                assert res_p1 == res_base, (dec["id"], entity, concept)
            else:
                differing_after += res_p1 != res_base
    # Non-vacuity: the perturbation is visible after d
    # (ENT_A Df, Dg; ENT_B De, Df, Dg; ENT_C De, Df, Dg).
    assert differing_after == 8
    for rec in doc["expected_P1_after_d"]:
        when = _instant(next(d for d in doc["decisions"] if d["id"] == rec["decision"])["time_utc"])
        res_base = _run(
            base, when, RuleSpec(None, default), Panel.PIT, rec["entity"], rec["concept"]
        )
        res_p1 = _run(p1, when, RuleSpec(None, default), Panel.PIT, rec["entity"], rec["concept"])
        assert (res_base != res_p1) is rec["differs_from_base"], rec["decision"]


def test_invariant1_ingested_at_is_provenance_only() -> None:
    doc, base, _, p2 = _fixture02_bundle()
    assert p2 != base  # the perturbation exists
    default = _rule(doc["period_rule_default"])
    for dec in doc["decisions"]:
        when = _instant(dec["time_utc"])
        spec = RuleSpec(1, None) if dec.get("period_rule") else RuleSpec(None, default)
        for q in doc["queries"]:
            res_base = _run(base, when, spec, Panel.PIT, q["entity"], q["concept"])
            res_p2 = _run(p2, when, spec, Panel.PIT, q["entity"], q["concept"])
            assert res_base == res_p2
            if res_base.status is JoinStatus.MISSING:
                assert hindsight_audit(res_base, base) == hindsight_audit(res_p2, p2)


def test_hindsight_is_not_part_of_invariant1() -> None:
    """Layer 2 may differ through d because it reads the future (excluded by W06)."""
    doc, base, p1, _ = _fixture02_bundle()
    default = _rule(doc["period_rule_default"])
    for h in doc["expected_P1_hindsight_differences_through_d"]:
        when = _instant(next(d for d in doc["decisions"] if d["id"] == h["decision"])["time_utc"])
        spec = RuleSpec(1, None) if h["decision"] == "Dd" else RuleSpec(None, default)
        res_base = _run(base, when, spec, Panel.PIT, h["entity"], h["concept"])
        res_p1 = _run(p1, when, spec, Panel.PIT, h["entity"], h["concept"])
        assert res_base == res_p1  # layer 1 identical
        assert hindsight_audit(res_base, base) != hindsight_audit(res_p1, p1)


# (b) append-later-version replay (fixture 03) ---------------------------------------------------


def _replay(rows: tuple[StatementVersion, ...], sid: str) -> list[JoinResult]:
    doc = _doc("03_append_later_version.yaml")
    default = _rule(doc["period_rule_default"])
    out: list[JoinResult] = []
    for dec in doc["decisions"]:
        spec = _spec(dec, default)
        out.extend(
            _run(
                rows,
                _instant(dec["time_utc"]),
                spec,
                Panel.PIT,
                q["entity"],
                q["concept"],
                release_version=sid,
            )
            for q in doc["queries"]
        )
    return out


def _unsnapshot(results: list[JoinResult]) -> list[JoinResult]:
    return [dataclasses.replace(r, snapshot_id="-", snapshot_digest=None) for r in results]


def test_invariant2_append_later_version_replay() -> None:
    doc = _doc("03_append_later_version.yaml")
    snaps = _snapshots_03()
    before = _replay(snaps["SNAP_S1"], "SNAP_S1")
    s2 = _replay(snaps["SNAP_S2"], "SNAP_S2")
    s3 = _replay(snaps["SNAP_S3"], "SNAP_S3")
    after = _replay(snaps["SNAP_S1"], "SNAP_S1")
    # R1: replay of SNAP_S1 is unchanged after SNAP_S2 and SNAP_S3 exist.
    assert before == after
    for res in before:
        _assert_matches(
            res,
            next(
                e
                for e in doc["expected_SNAP_S1"]
                if e["decision"] == _decision_id(res.decision_utc, doc)
                and e["entity"] == res.entity
            ),
            snaps["SNAP_S1"],
        )
    # R5: every record carries its snapshot id.
    assert {r.snapshot_id for r in before} == {RELEASE_PREFIX + "SNAP_S1"}
    assert {r.snapshot_id for r in s2} == {RELEASE_PREFIX + "SNAP_S2"}
    assert {r.snapshot_id for r in s3} == {RELEASE_PREFIX + "SNAP_S3"}
    labels = [(dec["id"], q["entity"]) for dec in doc["decisions"] for q in doc["queries"]]
    s1_plain, s2_plain, s3_plain = _unsnapshot(before), _unsnapshot(s2), _unsnapshot(s3)
    for idx, (decision_id, entity) in enumerate(labels):
        early = decision_id in {"T1", "T2", "T3", "T4"}
        if entity == "ENT_A":
            # R2 / R3: S2 equals S1 until the appended version is available, then differs.
            assert (s2_plain[idx] == s1_plain[idx]) is early, (decision_id, entity)
            # R4 (ENT_A part): S3 equals S1.
            assert s3_plain[idx] == s1_plain[idx]
        else:
            assert s2_plain[idx] == s1_plain[idx]
            # R4: the back-filled row changes ENT_B at every decision (the snapshot id changed).
            assert s3_plain[idx] != s1_plain[idx], (decision_id, entity)
    # equals_S1 flags of the oracle agree with the computed comparison.
    for name, results in (("SNAP_S2", s2_plain), ("SNAP_S3", s3_plain)):
        for exp in doc[f"expected_{name}"]:
            idx = labels.index((exp["decision"], exp["entity"]))
            assert (results[idx] == s1_plain[idx]) is exp["equals_S1"], (name, exp["decision"])


def _decision_id(when: datetime, doc: dict[str, Any]) -> str:
    return next(d["id"] for d in doc["decisions"] if _instant(d["time_utc"]) == when)


def test_same_snapshot_id_with_different_content_fails_visibly() -> None:
    doc = _doc("03_append_later_version.yaml")
    neg = doc["integration_negative_case"]
    snaps = _snapshots_03()
    registry = SnapshotContentRegistry()
    registry.register("SNAP_S1", snaps["SNAP_S1"])
    req = neg["request"]
    when = _instant(next(d for d in doc["decisions"] if d["id"] == req["decision"])["time_utc"])
    result = _run(
        snaps["SNAP_S2"],  # the rows of SNAP_S2 supplied under the id SNAP_S1
        when,
        RuleSpec(None, _rule(doc["period_rule_default"])),
        Panel.PIT,
        req["entity"],
        req["concept"],
        snapshot_id=req["snapshot_id"],
        registry=registry,
    )
    exp = neg["expected"]
    assert result.status is JoinStatus.REJECTED
    assert result.error_code is RejectionCode.SNAPSHOT_CONTENT_MISMATCH
    assert result.error_code.value == exp["error_code"]
    assert result.value is None and result.value != Decimal(exp["must_not_return_value"])
    assert result.message is not None
    for needle in exp["error_message_must_contain"]:
        assert needle in result.message
    # Registering the changed content under the same id is refused as well.
    with pytest.raises(ValueError, match="SNAPSHOT_CONTENT_MISMATCH"):
        registry.register("SNAP_S1", snaps["SNAP_S2"])


# Fixture 04: wrong strategies as mutation checks, exact investment ratios -------------------------


def _wrong_w1_global_latest_period(
    rows: tuple[StatementVersion, ...], entity: str
) -> Decimal | None:
    latest_end = max(r.fiscal_period.period_end for r in rows)  # over the whole unfiltered table
    cands = [r for r in rows if r.entity == entity and r.fiscal_period.period_end == latest_end]
    return max(cands, key=lambda r: r.version).value if cands else None


def _wrong_w2_latest_available_period(
    rows: tuple[StatementVersion, ...], entity: str, when: datetime
) -> Decimal | None:
    avail = [r for r in rows if r.entity == entity and r.available_at <= when]
    if not avail:
        return None
    last_end = max(r.fiscal_period.period_end for r in avail)
    return max(
        (r for r in avail if r.fiscal_period.period_end == last_end), key=lambda r: r.version
    ).value


def _wrong_w3_latest_version_ignoring_availability(
    rows: tuple[StatementVersion, ...], entity: str, year: int
) -> Decimal | None:
    cands = [r for r in rows if r.entity == entity and r.fiscal_period.period_end.year == year]
    return max(cands, key=lambda r: r.version).value if cands else None


def test_known_wrong_strategies_differ_from_the_join() -> None:
    doc = _doc("04_latest_period_trap.yaml")
    rows = _rows(doc["rows"])
    d1 = _instant(next(d for d in doc["decisions"] if d["id"] == "d1")["time_utc"])
    ids = {s["id"]: s for s in doc["known_wrong_strategies"]}
    assert set(ids) == {
        "W1_global_latest_period_first",
        "W2_per_company_latest_available_no_calendar_rule",
        "W3_latest_version_ignoring_availability",
    }
    x1 = _run(rows, d1, RuleSpec(1, None), Panel.PIT, "ENT_X", "Assets")
    z2 = _run(rows, d1, RuleSpec(2, None), Panel.PIT, "ENT_Z", "Assets")
    # W1 wrong output 1000 for X at offset 1.
    assert _wrong_w1_global_latest_period(rows, "ENT_X") == Decimal(
        ids["W1_global_latest_period_first"]["wrong_outputs_at_d1"][0]["wrong_value"]
    )
    # W2 wrong output 800.
    assert _wrong_w2_latest_available_period(rows, "ENT_X", d1) == Decimal(
        ids["W2_per_company_latest_available_no_calendar_rule"]["wrong_outputs_at_d1"][0][
            "wrong_value"
        ]
    )
    # W3 wrong outputs: Z offset 2 -> 360, X offset 1 -> 1000.
    w3 = ids["W3_latest_version_ignoring_availability"]["wrong_outputs_at_d1"]
    assert _wrong_w3_latest_version_ignoring_availability(rows, "ENT_Z", 2022) == Decimal(
        w3[0]["wrong_value"]
    )
    assert _wrong_w3_latest_version_ignoring_availability(rows, "ENT_X", 2023) == Decimal(
        w3[1]["wrong_value"]
    )
    # The join differs from every wrong strategy.
    assert x1.status is JoinStatus.MISSING and x1.value is None
    assert z2.value == Decimal(300)
    for wrong in (Decimal(1000), Decimal(800), Decimal(360)):
        assert x1.value != wrong
        assert z2.value != wrong


def test_investment_ratios_are_exact_fractions() -> None:
    """Assets_(y-1)/Assets_(y-2) - 1 from the join's selections, compared as exact Fractions."""
    doc = _doc("04_latest_period_trap.yaml")
    rows = _rows(doc["rows"])
    times = {d["id"]: _instant(d["time_utc"]) for d in doc["decisions"]}
    specs = {
        "d1": (RuleSpec(1, None), RuleSpec(2, None)),
        "d2": (
            RuleSpec(None, PeriodRule(2023, 18)),
            RuleSpec(None, PeriodRule(2022, None)),
        ),
    }
    for exp in doc["investment_check"]:
        recent, older = (
            _run(rows, times[exp["decision"]], s, Panel.PIT, exp["entity"], "Assets")
            for s in specs[exp["decision"]]
        )
        if exp["status"] == "missing":
            assert recent.status is JoinStatus.MISSING
            assert recent.detail is not None and recent.detail.value == exp["detail"]
            assert exp["value"] is None
            continue
        assert recent.value is not None and older.value is not None
        ratio = Fraction(recent.value) / Fraction(older.value) - 1
        assert ratio == Fraction(exp["value_fraction"]), exp
        assert float(ratio) == pytest.approx(
            exp["value"], abs=1e-12
        )  # decimal shown for humans only


# Fixture 05: staleness predicate and June rule unit cases ---------------------------------------


_NOON_NEW_YORK = (12, 0)


def _noon_new_york(local: date) -> datetime:
    from zoneinfo import ZoneInfo

    return datetime(
        local.year, local.month, local.day, *_NOON_NEW_YORK, tzinfo=ZoneInfo("America/New_York")
    ).astimezone(UTC)


_STALE_CASES = _doc("05_off_calendar_fye.yaml")["staleness_predicate_cases"]


@pytest.mark.parametrize(
    "case",
    _STALE_CASES,
    ids=[f"{c['decision_local_date']}:{c['period_end']}" for c in _STALE_CASES],
)
def test_staleness_predicate_cases(case: dict[str, Any]) -> None:
    when = _noon_new_york(_date(case["decision_local_date"]))
    assert staleness_cutoff(when, case["max_age_months"]).isoformat() == case["cutoff"]
    assert is_stale(_date(case["period_end"]), when, case["max_age_months"]) is case["stale"]


_JUNE_CASES = _doc("05_off_calendar_fye.yaml")["june_rule_cases"]


@pytest.mark.parametrize(
    "case", _JUNE_CASES, ids=[f"{c['d_utc']}:offset{c['offset']}" for c in _JUNE_CASES]
)
def test_june_rule_cases(case: dict[str, Any]) -> None:
    when = _instant(case["d_utc"])
    assert local_date_new_york(when).isoformat() == case["local_date"]
    if case["outcome"] == "rule":
        assert june_formation_rule(when, case["offset"]) == _rule(case["rule"])
    else:
        with pytest.raises(PeriodRuleError) as info:
            june_formation_rule(when, case["offset"])
        assert info.value.code.value == case["error_code"]
        # The join surfaces the same code as a rejected record and reads no release content.
        ghost = ReleaseSource(
            PIT.registry, "statement_version@never_published", PIT.normalized_root
        )
        (result,) = june_formation_join(
            ghost,
            when,
            offset=case["offset"],
            queries=[Query("ENT_C", "StockholdersEquity")],
            panel=Panel.PIT,
        )
        assert result.status is JoinStatus.REJECTED
        assert result.error_code is not None and result.error_code.value == case["error_code"]


def test_shift_months_clamps_to_month_end() -> None:
    assert shift_months(date(2024, 5, 31), -18) == date(2022, 11, 30)
    assert shift_months(date(2024, 8, 30), -18) == date(2023, 2, 28)
    assert shift_months(date(2023, 12, 31), 6) == date(2024, 6, 30)  # fixture 01 F lag date
