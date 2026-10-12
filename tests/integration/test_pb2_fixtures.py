"""PB2 (instrument master + frozen starter eligibility ledger) against the hand fixtures.

Order of assurance (mirrors ``tests/integration/test_runner_fixtures.py``):

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything
   else runs (the fixtures are owned by the independent fixture author, D46/[G p.34]).
2. ``00_inputs.yaml`` binds every frozen parameter to ``specs/crypto_spec.yaml`` and the
   attribution order to the order this work package FREEZES (SCHEMA.md U-B2-1).
3. File 01: every per-instrument value of every decision (window, median, completeness, metadata,
   coverage, PD7, rank, eligible, primary reason, ALL failing reasons, the order-independent set,
   not-computable flags) and every decision count.
4. File 02: the PD5 ranking, the top-50 cut, the 4-way tie, the removal and permutation invariance
   probes, plus a later-listed instrument appended to the input ([G p.27]).
5. File 03: excluded notional (PD14 v2) with its contributors, the not-computable series and PD15
   rank turnover.
6. File 04: the boundary cases (90/89 bars, 23/24-hour day, the inclusive $10,000,000 median, the
   D86 instant both ways, the zero-volume day) and the PD4 median probes.
7. File 05: the min-20 suspension with the marked book, the PD22 warm-up skips, the PD17 entry
   stops.
8. File 06: the PD25 family classification, the never-concatenate rule, the PD7 structure bound to
   the FROZEN lists (not to the file's illustrative defaults) and the coverage matrix.
9. Determinism: the eligibility ledger is rebuilt from the same inputs and compared field by field;
   a look-ahead perturbation at and after the cutoff changes nothing.

The implementation never reads ``expected``; only this test does. Comparisons are exact
(``Fraction``); nothing is loosened.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from fnmatch import fnmatchcase
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.crypto.eligibility import (
    ATTRIBUTION_STAGES,
    STAGE_CODES,
    CoverageFlags,
    CryptoBar,
    EligibilityParameters,
    EligibilityRecord,
    InstrumentSpec,
    Position,
    UniverseResult,
    day_is_available,
    is_available,
    mark_book,
    median_of_slots,
    run_decisions,
)
from aiquant.crypto.instruments import (
    SymbolMetadata,
    build_instrument,
    classify_archive_family,
    instrument_id,
    split_base_quote,
)
from aiquant.crypto.spec import CryptoSpec, load_crypto_spec
from aiquant.runs.numbers import decimal_text

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "hand" / "pb2"
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"
EXPECTED_FILES = (
    "00_inputs.yaml",
    "01_eligibility.yaml",
    "02_top50_and_ties.yaml",
    "03_exclusions_notional_turnover.yaml",
    "04_boundaries.yaml",
    "05_suspension_and_stops.yaml",
    "06_families_and_coverage.yaml",
    "SCHEMA.md",
    "bars_daily.csv",
    "bars_daily_scenario_b.csv",
    "bars_hourly_probe.csv",
    "build_fixture.py",
    "verify_oracle.py",
)
_MISSING_REASONS = frozenset(
    {
        "pre_listing",
        "no_trade",
        "outage",
        "late_publication",
        "schema_error",
        "terminated",
        "unknown",
    }
)


# --------------------------------------------------------------------------- manifest guard
def _manifest_entries() -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            entries[name.strip().lstrip("*")] = digest
    return entries


def _manifest_problems() -> list[str]:
    """Equivalent of ``sha256sum -c MANIFEST.sha256`` plus a check that no file is unlisted."""
    entries = _manifest_entries()
    problems: list[str] = []
    for name, digest in sorted(entries.items()):
        path = FIXTURE_DIR / name
        if not path.is_file():
            problems.append(f"{name}: listed in the manifest but missing")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{name}: SHA-256 differs from MANIFEST.sha256 (fixture modified)")
    on_disk = {p.name for p in FIXTURE_DIR.iterdir() if p.name != MANIFEST.name}
    problems.extend(
        f"{n}: file not listed in MANIFEST.sha256" for n in sorted(on_disk - set(entries))
    )
    return problems


@pytest.fixture(scope="module", autouse=True)
def _manifest_guard() -> None:
    problems = _manifest_problems()
    if problems:
        pytest.fail("FIXTURE MANIFEST VIOLATED: " + "; ".join(problems), pytrace=False)


def test_manifest_intact() -> None:
    assert sorted(_manifest_entries()) == sorted(EXPECTED_FILES)
    assert _manifest_problems() == []


# --------------------------------------------------------------------------- helpers
def _load(name: str) -> dict[str, Any]:
    loaded = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def frac(node: dict[str, Any]) -> Fraction:
    """The exact value of a ``{fraction, decimal, decimal_is_exact}`` node."""
    return Fraction(str(node["fraction"]))


def d(text: str) -> date:
    return date.fromisoformat(text)


def dt_utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def check_number(node: dict[str, Any] | None, value: Fraction | None) -> None:
    """Exact fraction; the decimal flag and display string are those of the same value."""
    if value is None:
        assert node is None
        return
    assert node is not None
    assert frac(node) == value
    text, exact = decimal_text(value)
    assert node["decimal_is_exact"] is exact
    assert node["decimal"] == text


@dataclass(frozen=True)
class FixtureWorld:
    """The fixture world translated into production types."""

    specs: tuple[InstrumentSpec, ...]
    bars: dict[str, tuple[CryptoBar, ...]]
    absent: dict[str, dict[date, str]]
    table: dict[str, dict[str, Any]]
    decision_days: tuple[date, ...]
    first_day: date
    last_day: date


def _record_spec(row: dict[str, Any], params: EligibilityParameters) -> InstrumentSpec:
    symbol = str(row["symbol"])
    base, _quote = split_base_quote(symbol)
    metadata = SymbolMetadata(
        symbol=symbol,
        base_asset=base,
        quote_asset=row["quote_asset"],
        settlement_currency=row["settlement_currency"],
        contract_type=row["contract_type"],
        tick_size=Fraction(str(row["tick_size"])) if row["tick_size"] is not None else None,
        lot_step=Fraction(str(row["lot_step"])) if row["lot_step"] is not None else None,
        onboard_date_utc=(dt_utc(row["onboard_date"]) if row["onboard_date"] is not None else None),
        status=row["status"],
        margin_type=row["margin"],
        multiplier=row["multiplier"],
    )
    record = build_instrument(
        symbol,
        metadata,
        stablecoin_list=params.stablecoin_list,
        leveraged_pattern_list=params.leveraged_pattern_list,
        evidence_pointer=str(row["evidence_pointer"]),
    )
    coverage = row["coverage"]
    return InstrumentSpec(
        record=record,
        metadata=metadata,
        coverage=CoverageFlags(
            klines=bool(coverage["klines"]),
            marks=bool(coverage["marks"]),
            funding=bool(coverage["funding"]),
        ),
    )


def _read_bars(path: Path) -> dict[str, list[CryptoBar]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "instrument_id,symbol,day,close,quote_volume,hours"
    bars: dict[str, list[CryptoBar]] = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        iid, _symbol, day, close, quote_volume, hours = line.split(",")
        bars.setdefault(iid, []).append(
            CryptoBar(
                day=d(day),
                close=Fraction(close),
                quote_volume=Fraction(quote_volume),
                hours=int(hours),
            )
        )
    return bars


def build_world(
    inputs: dict[str, Any], params: EligibilityParameters, scenario: str
) -> FixtureWorld:
    """Translate one fixture scenario into production inputs (no rule is re-implemented here)."""
    if scenario == "a":
        table, bars_file, calendar = (
            inputs["instruments_scenario_a"],
            "bars_daily.csv",
            inputs["calendars"]["scenario_a"],
        )
    else:
        table, bars_file, calendar = (
            inputs["instruments_scenario_b"],
            "bars_daily_scenario_b.csv",
            inputs["calendars"]["scenario_b"],
        )
    specs = tuple(_record_spec(row, params) for row in table)
    bars = _read_bars(FIXTURE_DIR / bars_file)
    absent = {
        str(row["instrument_id"]): {
            d(day): str(code) for day, code in (row["absent_days"] or {}).items()
        }
        for row in table
    }
    return FixtureWorld(
        specs=specs,
        bars={k: tuple(v) for k, v in bars.items()},
        absent=absent,
        table={str(row["instrument_id"]): row for row in table},
        decision_days=tuple(d(day) for day in calendar["decision_dates"]),
        first_day=d(calendar["first_day"]),
        last_day=d(calendar["last_day"]),
    )


def run_world(
    world: FixtureWorld,
    params: EligibilityParameters,
    *,
    specs: tuple[InstrumentSpec, ...] | None = None,
    capture_marks: bool = False,
) -> UniverseResult:
    chosen = specs if specs is not None else world.specs
    chosen_ids = {spec.instrument_id for spec in chosen}
    return run_decisions(
        params,
        chosen,
        {k: v for k, v in world.bars.items() if k in chosen_ids},
        world.decision_days,
        in_scope_quote_assets=params.stablecoin_list,
        absent_by_instrument={k: v for k, v in world.absent.items() if k in chosen_ids},
        capture_marks=capture_marks,
    )


# --------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def spec() -> CryptoSpec:
    return load_crypto_spec(SPEC_PATH)


@pytest.fixture(scope="module")
def params(spec: CryptoSpec) -> EligibilityParameters:
    return EligibilityParameters.from_spec(spec)


@pytest.fixture(scope="module")
def inputs() -> dict[str, Any]:
    return _load("00_inputs.yaml")


@pytest.fixture(scope="module")
def world_a(inputs: dict[str, Any], params: EligibilityParameters) -> FixtureWorld:
    return build_world(inputs, params, "a")


@pytest.fixture(scope="module")
def world_b(inputs: dict[str, Any], params: EligibilityParameters) -> FixtureWorld:
    return build_world(inputs, params, "b")


@pytest.fixture(scope="module")
def result_a(world_a: FixtureWorld, params: EligibilityParameters) -> UniverseResult:
    return run_world(world_a, params)


@pytest.fixture(scope="module")
def result_b(world_b: FixtureWorld, params: EligibilityParameters) -> UniverseResult:
    return run_world(world_b, params, capture_marks=True)


@pytest.fixture(scope="module")
def fx01() -> dict[str, Any]:
    return _load("01_eligibility.yaml")


@pytest.fixture(scope="module")
def fx02() -> dict[str, Any]:
    return _load("02_top50_and_ties.yaml")


@pytest.fixture(scope="module")
def fx03() -> dict[str, Any]:
    return _load("03_exclusions_notional_turnover.yaml")


@pytest.fixture(scope="module")
def fx04() -> dict[str, Any]:
    return _load("04_boundaries.yaml")


@pytest.fixture(scope="module")
def fx05() -> dict[str, Any]:
    return _load("05_suspension_and_stops.yaml")


@pytest.fixture(scope="module")
def fx06() -> dict[str, Any]:
    return _load("06_families_and_coverage.yaml")


# --------------------------------------------------------------------------- 00: the binding
def test_frozen_parameters_bind_to_the_spec(
    spec: CryptoSpec, params: EligibilityParameters, inputs: dict[str, Any]
) -> None:
    frozen = inputs["frozen_parameters_used"]
    assert params.min_observed_days == frozen["min_observed_days"]
    assert params.liquidity_window_days == frozen["liquidity_window_days"]
    assert params.median_daily_quote_volume_min == Fraction(frozen["median_daily_quote_volume_min"])
    assert params.max_contracts == frozen["max_contracts"]
    assert params.min_qualifying_contracts == frozen["min_qualifying_contracts"]
    assert spec.value("eligibility.observed_history_unit") == frozen["observed_history_unit"]
    assert spec.value("eligibility.median_rule") == frozen["median_rule"]
    assert spec.value("eligibility.instrument_id_scheme") == frozen["instrument_id_scheme"]
    assert (
        spec.value("eligibility.liquidity_threshold_boundary")
        == frozen["liquidity_threshold_boundary"]
    )
    assert spec.value("decision.decision") == frozen["decision"]
    assert spec.value("decision.decision_cutoff") == frozen["decision_cutoff"]
    assert spec.value("bars.usable_daily_bar") == frozen["usable_daily_bar"]
    assert spec.value("bars.zero_volume_day") == frozen["zero_volume_day"]
    assert params.trend_warmup_closes == frozen["trend_warmup_closes"]
    assert params.xsmom_warmup_closes == frozen["xsmom_warmup_closes"]
    # the fixture recorded the spec status at authoring time (DRAFT_v1); the live spec has since
    # been frozen to v2 (the TRADIFI_PERPETUAL classification) and then v3 (the records-section
    # addendum that closes the PK5 escalation E7; both written reasons on the metadata rows)
    assert inputs["spec_status_at_authoring"]["status"] == "DRAFT_v1"
    assert spec.value("metadata.status") == "FROZEN_v3"
    assert spec.value("metadata.spec_version") == 3
    assert "non_crypto_contract_type" in spec.value("eligibility.exclusion_reason_codes")


def test_attribution_order_is_the_frozen_order(inputs: dict[str, Any]) -> None:
    proposed = inputs["attribution_order_proposed_plan_text_order"]
    assert tuple(proposed["stages"]) == ATTRIBUTION_STAGES
    assert proposed["codes"] == {stage: STAGE_CODES[stage] for stage in ATTRIBUTION_STAGES}
    assert set(proposed["secondary_codes"]) == {"archive_settled_artifact"}
    assert STAGE_CODES["archive_family"] == "not_perpetual_dated_delivery"
    assert "archive_settled_artifact" in set(proposed["secondary_codes"])
    assert proposed["status"] == "PROPOSED_BY_THIS_FIXTURE (SCHEMA.md U-B2-1)"
    assert str(proposed["rule"]).startswith(
        "the FIRST failing condition in this order is the primary reason"
    )


# --------------------------------------------------------------------------- 01
def _record_map(result: UniverseResult, day: date) -> dict[str, EligibilityRecord]:
    ledger = next(item for item in result.decisions if item.decision_day == day)
    return {record.instrument_id: record for record in ledger.records}


def test_eligibility_file_01(
    result_a: UniverseResult,
    world_a: FixtureWorld,
    fx01: dict[str, Any],
    params: EligibilityParameters,
) -> None:
    assert [item["decision_day"] for item in fx01["decisions"]] == [
        day.isoformat() for day in world_a.decision_days
    ]
    for decision in fx01["decisions"]:
        day = d(decision["decision_day"])
        ledger = next(item for item in result_a.decisions if item.decision_day == day)
        assert ledger.decision_utc == datetime.combine(day, datetime.min.time(), tzinfo=UTC)
        assert ledger.cutoff_day.isoformat() == decision["information_cutoff_day"]
        records = _record_map(result_a, day)
        assert set(records) == set(world_a.table)
        for fixture_record in decision["records"]:
            iid = fixture_record["instrument_id"]
            record = records[iid]
            row = world_a.table[iid]
            assert record.instrument_id == iid
            assert record.symbol == fixture_record["symbol"]
            assert str(record.archive_family) == fixture_record["archive_family"]
            assert record.archive_family_exclusion == fixture_record["archive_family_exclusion"]
            assert row["group"] == fixture_record["group"]
            # observed history and the liquidity window
            assert record.observed_usable_daily_bars == fixture_record["observed_usable_daily_bars"]
            window = fixture_record["liquidity_window"]
            assert record.window.first_day.isoformat() == window["first_day"]
            assert record.window.last_day.isoformat() == window["last_day"]
            assert (
                record.window.slots_required
                == window["slots_required"]
                == params.liquidity_window_days
            )
            assert record.window.usable_slots == window["usable_slots"]
            assert record.window.complete == window["complete"]
            check_number(window["median"], record.window.median)
            passes = (
                None
                if record.window.median is None
                else record.window.median >= params.median_daily_quote_volume_min
            )
            assert record.window.passes == passes
            assert window["passes"] == bool(passes)
            assert fixture_record["feature_window"]["complete"] == record.window.complete
            # metadata
            meta = fixture_record["instrument_metadata"]
            assert meta["base"] == record.pd7.base_asset
            assert meta["quote"] == world_a.table[iid]["quote_asset"]
            assert meta["settlement_currency"] == world_a.table[iid]["settlement_currency"]
            expected_contract = world_a.table[iid]["contract_type"]
            assert meta["contract_type"] == expected_contract
            assert meta["multiplier"] == record.pd7.multiplier
            assert meta["tick_size"] == world_a.table[iid]["tick_size"]
            assert meta["lot_step"] == world_a.table[iid]["lot_step"]
            assert meta["onboard_before_decision"] == record.metadata.onboard_before_decision
            assert meta["missing_fields"] == list(record.metadata.missing_fields)
            assert meta["valid"] == record.metadata.valid
            assert meta["current_spec_applied_to_history"] is True
            # coverage and PD7
            coverage = fixture_record["coverage"]
            assert coverage["klines"] == record.coverage.klines
            assert coverage["marks"] == record.coverage.marks
            assert coverage["funding"] == record.coverage.funding
            pd7 = fixture_record["pd7"]
            assert pd7["base_asset"] == record.pd7.base_asset
            assert pd7["stablecoin_underlying"] == record.pd7.stablecoin_underlying
            assert pd7["leveraged_token"] == record.pd7.leveraged_token
            # the outcome
            assert fixture_record["lagged_liquidity_rank"] == record.lagged_liquidity_rank
            assert fixture_record["eligible"] == record.eligible
            assert fixture_record["primary_reason"] == record.primary_reason
            assert tuple(fixture_record["failing_reasons"]) == record.failing_reasons
            assert tuple(fixture_record["failing_reasons_set"]) == record.failing_reasons_set
            assert fixture_record["not_computable_median"] == record.not_computable_median
            assert fixture_record["not_computable_reason"] == record.not_computable_reason
            if record.primary_reason is not None:
                assert record.primary_reason == record.failing_reasons[0]
            assert tuple(sorted(record.failing_reasons)) == record.failing_reasons_set
            for code in record.failing_reasons:
                assert code in set(STAGE_CODES.values()) | {"archive_settled_artifact"}
        assert list(decision["eligible_ids"]) == list(ledger.eligible_ids)
        expected_order_sensitive = sorted(
            record.instrument_id for record in ledger.records if len(record.failing_reasons) > 1
        )
        assert decision["order_sensitive"] == expected_order_sensitive
        assert list(ledger.order_sensitive) == expected_order_sensitive


def test_eligibility_file_01_counts(result_a: UniverseResult, fx01: dict[str, Any]) -> None:
    for decision in fx01["decisions"]:
        day = d(decision["decision_day"])
        ledger = next(item for item in result_a.decisions if item.decision_day == day)
        counts = decision["counts"]
        assert counts["instruments_screened"] == ledger.instruments_screened
        assert counts["eligible"] == ledger.eligible_count
        assert counts["excluded"] == ledger.excluded_count
        assert (
            counts["candidates_passing_every_condition_before_the_top_50_cut"]
            == ledger.candidates_before_cut
        )
        assert counts["excluded_by_the_top_50_cut"] == len(ledger.cut_ids)
        assert counts["not_computable_median_count"] == ledger.not_computable.count
        flat = sorted(
            iid for values in ledger.not_computable.by_reason_code.values() for iid in values
        )
        assert counts["not_computable_median_ids"] == flat
        assert counts["by_primary_reason"] == dict(ledger.by_primary_reason)
        assert counts["failing_reason_incidence"] == dict(ledger.failing_reason_incidence)
        assert sum(counts["by_primary_reason"].values()) == counts["excluded"]
        assert (
            sum(1 for record in ledger.records if record.primary_reason is not None)
            == counts["excluded"]
        )


# --------------------------------------------------------------------------- 02
def test_top50_and_ties(
    result_a: UniverseResult,
    world_a: FixtureWorld,
    fx02: dict[str, Any],
    params: EligibilityParameters,
) -> None:
    assert fx02["max_contracts"] == params.max_contracts
    for decision in fx02["decisions"]:
        day = d(decision["decision_day"])
        ledger = next(item for item in result_a.decisions if item.decision_day == day)
        assert decision["ranked_count"] == len(ledger.ranked)
        ranked = [
            {"rank": row.rank, "instrument_id": row.instrument_id, "median": row.median}
            for row in ledger.ranked
        ]
        assert len(decision["ranked"]) == len(ranked)
        for got, mine in zip(decision["ranked"], ranked, strict=True):
            assert got["rank"] == mine["rank"]
            assert got["instrument_id"] == mine["instrument_id"]
            check_number(got["median"], mine["median"])
        # PD5 order: median descending, id ascending by code point
        for left, right in zip(ledger.ranked, ledger.ranked[1:], strict=False):
            assert left.median > right.median or (
                left.median == right.median and left.instrument_id < right.instrument_id
            )
        cut_ids = [row.instrument_id for row in ledger.ranked if row.rank > params.max_contracts]
        assert decision["cut_at_50"]["cut_ids"] == cut_ids
        assert decision["cut_at_50"]["cut_count"] == len(cut_ids)
        assert decision["cut_at_50"]["surviving_count"] == params.max_contracts
        assert [row.rank for row in ledger.ranked[: params.max_contracts]] == list(
            range(1, params.max_contracts + 1)
        )
        # ties
        assert len(decision["ties"]) == len(ledger.ties)
        for fixture_tie, tie in zip(decision["ties"], ledger.ties, strict=True):
            check_number(fixture_tie["median"], tie.median)
            assert fixture_tie["members_in_code_point_id_order"] == list(tie.members)
            assert fixture_tie["ranks"] == list(tie.ranks)
            assert fixture_tie["straddles_the_top_50_cut"] == tie.straddles_cut
            assert fixture_tie["survive_the_cut"] == list(tie.survives_cut)
            assert fixture_tie["cut_by_the_cut"] == list(tie.cut_by_cut)
        # invariance probes: removing one instrument leaves every other rank unchanged
        for probe in decision["invariance_probes"]:
            removed = probe["removed_from_the_input"]
            subset = tuple(spec for spec in world_a.specs if spec.instrument_id != removed)
            sub_result = run_world(world_a, params, specs=subset)
            sub_ledger = next(item for item in sub_result.decisions if item.decision_day == day)
            sub_ranks = {row.instrument_id: row.rank for row in sub_ledger.ranked}
            unchanged = all(
                sub_ranks.get(row.instrument_id) == row.rank
                for row in ledger.ranked
                if row.instrument_id != removed
            )
            assert probe["ranks_of_every_other_ranked_instrument_unchanged"] == unchanged
            ranked_ids = {row.instrument_id for row in ledger.ranked}
            assert probe["absent_at_this_decision_under_the_rule"] == (removed not in ranked_ids)
        # permutation invariance
        reversed_specs = tuple(reversed(world_a.specs))
        reversed_result = run_world(world_a, params, specs=reversed_specs)
        reversed_ledger = next(
            item for item in reversed_result.decisions if item.decision_day == day
        )
        assert decision["permutation_probe"]["identical_ranking"] is True
        assert [(r.rank, r.instrument_id) for r in reversed_ledger.ranked] == [
            (r.rank, r.instrument_id) for r in ledger.ranked
        ]
        assert [record.instrument_id for record in reversed_ledger.records] == [
            record.instrument_id for record in ledger.records
        ]


def test_rank_invariance_with_a_later_listed_instrument(
    world_a: FixtureWorld, params: EligibilityParameters, result_a: UniverseResult
) -> None:
    """[G p.27]: adding a later-listed asset must not change earlier ranks."""
    late = world_a.specs[0]
    late_symbol = "NEWLATEUSDT"
    late_metadata = SymbolMetadata(
        symbol=late_symbol,
        base_asset="NEWLATE",
        quote_asset="USDT",
        settlement_currency="USDT",
        contract_type="PERPETUAL",
        tick_size=Fraction("0.01"),
        lot_step=Fraction("1"),
        onboard_date_utc=datetime(2024, 1, 25, tzinfo=UTC),
        status="TRADING",
        margin_type="linear",
        multiplier=1,
    )
    late_spec = InstrumentSpec(
        record=build_instrument(
            late_symbol,
            late_metadata,
            stablecoin_list=params.stablecoin_list,
            leveraged_pattern_list=params.leveraged_pattern_list,
            evidence_pointer="test-only later-listed instrument",
        ),
        metadata=late_metadata,
        coverage=late.coverage,
    )
    later_bars = tuple(
        CryptoBar(
            day=d("2024-01-31") + timedelta(days=offset),
            close=Fraction(5),
            quote_volume=Fraction("99000000"),
            hours=24,
        )
        for offset in range(2)
    )
    extended = (*world_a.specs, late_spec)
    bars = dict(world_a.bars)
    bars[late_spec.instrument_id] = later_bars
    absent = dict(world_a.absent)
    absent[late_spec.instrument_id] = {}
    extended_result = run_decisions(
        params,
        extended,
        bars,
        world_a.decision_days,
        in_scope_quote_assets=params.stablecoin_list,
        absent_by_instrument=absent,
    )
    for ledger, extended_ledger in zip(result_a.decisions, extended_result.decisions, strict=True):
        assert extended_ledger.eligible_ids == ledger.eligible_ids
        assert [(r.rank, r.instrument_id) for r in extended_ledger.ranked] == [
            (r.rank, r.instrument_id) for r in ledger.ranked
        ]
        assert extended_ledger.excluded_notional == ledger.excluded_notional
    first_record = extended_result.decisions[0].record_by_id(late_spec.instrument_id)
    assert first_record.observed_usable_daily_bars == 0
    assert first_record.primary_reason == STAGE_CODES["observed_history"]
    assert first_record.lagged_liquidity_rank is None


# --------------------------------------------------------------------------- 03
def test_exclusions_notional_turnover(result_a: UniverseResult, fx03: dict[str, Any]) -> None:
    for decision in fx03["decisions"]:
        day = d(decision["decision_day"])
        ledger = next(item for item in result_a.decisions if item.decision_day == day)
        check_number(decision["excluded_notional"], ledger.excluded_notional)
        contributors = dict(ledger.excluded_notional_contributions)
        fixture_contributors = {
            row["instrument_id"]: frac(row["median"])
            for row in decision["excluded_notional_contributions"]
        }
        assert contributors == fixture_contributors
        assert sum(contributors.values(), Fraction(0)) == ledger.excluded_notional
        series = decision["not_computable_series"]
        assert series["count"] == ledger.not_computable.count
        assert {k: list(v) for k, v in ledger.not_computable.by_reason_code.items()} == {
            k: list(v) for k, v in series["by_reason_code"].items()
        }
        assert {k: list(v) for k, v in ledger.not_computable.by_cause.items()} == {
            k: list(v) for k, v in series["by_cause"].items()
        }
        not_computable_ids = {iid for values in series["by_reason_code"].values() for iid in values}
        assert not (not_computable_ids & set(contributors))
    for entry in fx03["rank_turnover"]:
        from_day, to_day = d(entry["from_decision"]), d(entry["to_decision"])
        ledger = next(item for item in result_a.decisions if item.decision_day == to_day)
        assert ledger.turnover is not None
        assert ledger.turnover.from_decision == from_day
        check_number(entry["rank_turnover"], ledger.turnover.rank_turnover)
        assert entry["membership_prev"] == list(ledger.turnover.membership_prev)
        assert entry["membership_curr"] == list(ledger.turnover.membership_curr)
        assert entry["symmetric_difference_ids"] == list(ledger.turnover.symmetric_difference)
        assert entry["entered_ids"] == list(ledger.turnover.entered)
        assert entry["left_ids"] == list(ledger.turnover.left)
        assert entry["symmetric_difference_size"] == len(ledger.turnover.symmetric_difference)
        assert entry["union_size"] == ledger.turnover.union_size
        assert entry["intersection_size"] == len(ledger.turnover.intersection)


# --------------------------------------------------------------------------- 04
def test_boundaries(
    result_a: UniverseResult,
    world_a: FixtureWorld,
    fx04: dict[str, Any],
    params: EligibilityParameters,
) -> None:
    cases = {case["case"]: case for case in fx04["cases"]}
    assert len(cases) == 8
    d1 = world_a.decision_days[0]
    d2 = world_a.decision_days[1]
    records_d1 = _record_map(result_a, d1)
    records_d2 = _record_map(result_a, d2)

    case = cases["observed_history_exactly_90_daily_bars_is_eligible"]["values"]
    record = records_d1["binance_usdm:NEW90USDT"]
    assert case["observed_usable_daily_bars"] == record.observed_usable_daily_bars == 90
    assert case["eligible"] == record.eligible is True
    assert case["primary_reason"] == record.primary_reason is None

    case = cases["observed_history_89_daily_bars_is_not_eligible"]["values"]
    record = records_d1["binance_usdm:NEW89USDT"]
    assert case["observed_usable_daily_bars"] == record.observed_usable_daily_bars == 89
    assert case["eligible"] is False
    assert record.eligible is False
    assert case["primary_reason"] == record.primary_reason == STAGE_CODES["observed_history"]
    assert (
        case["at_next_decision"]["eligible"]
        is records_d2["binance_usdm:NEW89USDT"].eligible
        is True
    )
    assert (
        case["at_next_decision"]["observed_usable_daily_bars"]
        == records_d2["binance_usdm:NEW89USDT"].observed_usable_daily_bars
        == 90
    )

    case = cases["a_23_of_24_hour_day_makes_the_day_unusable"]["values"]
    part = records_d1["binance_usdm:PART23USDT"]
    assert case["hours_present"] == 23
    assert case["hours_required"] == 24
    assert case["derived_daily_bar_usable"] is False
    assert case["observed_usable_daily_bars_at_D1"] == part.observed_usable_daily_bars == 89
    assert case["primary_reason_at_D1"] == part.primary_reason
    assert case["at_next_decision"]["eligible"] is True
    bars = world_a.bars["binance_usdm:PART23USDT"]
    first = next(bar for bar in bars if bar.day == d("2023-11-02"))
    assert first.hours == 23
    assert first.is_usable is False
    second = next(bar for bar in bars if bar.day == d("2023-11-03"))
    assert second.is_usable is True

    case = cases["median_exactly_10_000_000_passes_inclusive"]["values"]
    medeq = records_d1["binance_usdm:MEDEQUSDT"]
    assert medeq.window.median == Fraction(10_000_000)
    check_number(case["median"], medeq.window.median)
    check_number(
        case["fifteenth"],
        sorted(
            bar.quote_volume
            for bar in world_a.bars["binance_usdm:MEDEQUSDT"]
            if d("2024-01-01") <= bar.day <= d("2024-01-30")
        )[14],
    )
    check_number(
        case["sixteenth"],
        sorted(
            bar.quote_volume
            for bar in world_a.bars["binance_usdm:MEDEQUSDT"]
            if d("2024-01-01") <= bar.day <= d("2024-01-30")
        )[15],
    )
    assert case["passes_liquidity"] == medeq.window.passes is True
    assert case["liquidity_code_present"] is False
    assert STAGE_CODES["liquidity_median"] not in medeq.failing_reasons
    assert case["primary_reason"] == medeq.primary_reason == STAGE_CODES["top_50_cut"]

    case = cases["median_one_cent_below_10_000_000_fails"]["values"]
    below = records_d1["binance_usdm:MEDBELOWUSDT"]
    check_number(case["median"], below.window.median)
    check_number(case["fifteenth"], Fraction("9999979.98"))
    check_number(case["sixteenth"], Fraction("10000020.00"))
    assert case["passes_liquidity"] == below.window.passes is False
    assert case["primary_reason"] == below.primary_reason == STAGE_CODES["liquidity_median"]
    assert below.window.median is not None
    assert below.window.median - params.median_daily_quote_volume_min == Fraction(-1, 100)

    case = cases["decision_cutoff_a_bar_closing_exactly_at_the_decision_is_invisible"]["values"]
    decision_ms = case["decision_instant_ms"]
    assert decision_ms == 1_706_659_200_000
    assert case["last_hour_of_2024_01_30_close_time_ms"] == 1_706_659_199_999
    assert is_available(1_706_659_199_999, decision_ms) is case["last_hour_available"] is True
    assert (
        is_available(case["hypothetical_equal_close_time_ms"], decision_ms)
        is case["hypothetical_equal_available"]
        is False
    )
    assert (
        is_available(1_706_659_199_999, decision_ms)
        is case["hypothetical_one_ms_earlier_available"]
        is True
    )
    assert day_is_available(d("2024-01-30"), decision_ms) is True
    assert day_is_available(d("2024-01-31"), decision_ms) is False

    case = cases["zero_volume_day_is_usable_and_contributes_zero"]["values"]
    zero = records_d1["binance_usdm:ZEROVOLUSDT"]
    day_bars = [
        bar for bar in world_a.bars["binance_usdm:ZEROVOLUSDT"] if bar.day == d("2024-01-20")
    ]
    assert len(day_bars) == 1
    assert day_bars[0].is_usable is True
    assert day_bars[0].quote_volume == 0
    assert day_bars[0].stale_reason == case["stale_reason_code"] == "no_trade"
    assert case["hours_present"] == 24
    assert case["close"] == "15.00"
    assert zero.observed_usable_daily_bars == case["observed_usable_daily_bars_at_D1"] == 90
    check_number(case["median_at_D1"], zero.window.median)
    assert case["eligible_at_D1"] is True
    assert zero.eligible is True

    case = cases["close_zero_makes_a_day_unusable"]["values"]["hypothetical_daily_bar"]
    occurs = cases["close_zero_makes_a_day_unusable"]["values"]["occurs_in_this_world"]
    hypothetical = CryptoBar(
        day=d("2024-01-20"), close=Fraction(0), quote_volume=Fraction(100), hours=24
    )
    assert hypothetical.is_usable is False
    assert case["usable"] is False
    assert occurs is False
    assert not any(bar.close == 0 for bars in world_a.bars.values() for bar in bars)

    probes = fx04["median_rule_probes"]["probes"]
    for probe in probes:
        values = [Fraction(i) for i in range(1, probe["n_slots"] + 1)]
        check_number(probe["median"], median_of_slots(values))
    assert [p["n_slots"] for p in probes] == [29, 30, 31]
    assert [frac(p["median"]) for p in probes] == [Fraction(15), Fraction(31, 2), Fraction(16)]
    counts = fx04["positions_and_slots"]["window_slot_counts"]
    assert set(counts.values()) == {params.liquidity_window_days}
    for ledger in result_a.decisions:
        assert all(record.window.slots_required == 30 for record in ledger.records)


def test_hourly_probes_and_d86(world_a: FixtureWorld, inputs: dict[str, Any]) -> None:
    probes = {probe["probe"]: probe for probe in inputs["hourly_probes"]}
    rows = (FIXTURE_DIR / "bars_hourly_probe.csv").read_text(encoding="utf-8").splitlines()
    assert (
        rows[0] == "probe,instrument_id,open_time_ms,close_time_ms,close,quote_volume,hypothetical"
    )
    by_probe: dict[str, list[dict[str, str]]] = {}
    for line in rows[1:]:
        if not line.strip():
            continue
        probe, iid, open_ms, close_ms, close, quote_volume, hypothetical = line.split(",")
        by_probe.setdefault(probe, []).append(
            {
                "instrument_id": iid,
                "open_time_ms": open_ms,
                "close_time_ms": close_ms,
                "close": close,
                "quote_volume": quote_volume,
                "hypothetical": hypothetical,
            }
        )
    for name, probe in probes.items():
        got = by_probe[name]
        assert len(got) == probe["hours"]
        if not probe["hypothetical"]:
            for row in got:
                assert int(row["close_time_ms"]) == int(row["open_time_ms"]) + 3_599_999
        for row in got:
            assert int(row["close_time_ms"]) >= int(row["open_time_ms"])
    # the hourly rows of a probed day reconcile with the daily aggregate of the same day
    for name in ("new90_last_complete_day", "part23_first_day", "zerovol_day"):
        probe = probes[name]
        iid = f"binance_usdm:{probe['symbol']}"
        day = d(probe["day"])
        daily = next(bar for bar in world_a.bars[iid] if bar.day == day)
        hourly = by_probe[name]
        assert len(hourly) == daily.hours
        assert (
            sum((Fraction(row["quote_volume"]) for row in hourly), Fraction(0))
            == daily.quote_volume
        )
        assert Fraction(hourly[0]["close"]) == daily.close
    # D86 both ways, at the 2024-01-31 decision instant
    decision_ms = 1_706_659_200_000
    equal = by_probe["hypothetical_equal_close_time"][0]
    before = by_probe["hypothetical_one_ms_before"][0]
    assert equal["hypothetical"] == "true"
    assert before["hypothetical"] == "true"
    assert int(equal["close_time_ms"]) == decision_ms
    assert int(before["close_time_ms"]) == decision_ms - 1
    assert is_available(int(equal["close_time_ms"]), decision_ms) is False
    assert is_available(int(before["close_time_ms"]), decision_ms) is True
    # the last complete hour of 2024-01-30 closes one millisecond before the decision
    last_hour = by_probe["new90_last_complete_day"][-1]
    assert int(last_hour["close_time_ms"]) == 1_706_659_199_999
    assert is_available(int(last_hour["close_time_ms"]), decision_ms) is True
    assert probes["new90_last_complete_day"]["day"] == "2024-01-30"


# --------------------------------------------------------------------------- 05
def test_suspension_scenario(
    result_b: UniverseResult,
    world_b: FixtureWorld,
    fx05: dict[str, Any],
    inputs: dict[str, Any],
    params: EligibilityParameters,
) -> None:
    decisions = fx05["min_20_suspension"]["decisions"]
    assert [item["decision_day"] for item in decisions] == [
        day.isoformat() for day in world_b.decision_days
    ]
    book = inputs["scenario_b_existing_book"]
    positions = [
        Position(
            instrument_id=entry["instrument_id"],
            signed_quantity=Fraction(entry["signed_quantity"]),
            entry_price_usd=Fraction(entry["entry_price"]),
        )
        for entry in book["positions"]
    ]
    starting_equity = Fraction(book["starting_equity_usd"])
    for fixture_decision in decisions:
        day = d(fixture_decision["decision_day"])
        ledger = next(item for item in result_b.decisions if item.decision_day == day)
        assert fixture_decision["qualifying_count"] == ledger.eligible_count
        assert fixture_decision["qualifying_ids"] == list(ledger.eligible_ids)
        assert fixture_decision["suspended"] == ledger.suspended
        benchmark = fixture_decision["cross_sectional_benchmark"]
        assert benchmark["status"] == ledger.benchmark_status
        assert benchmark["reason"] == ledger.suspension_reason
        assert ledger.suspended == (ledger.eligible_count < params.min_qualifying_contracts)
        assert fixture_decision["single_instrument_trend"]["status"] == "continues"
        assert fixture_decision["existing_holdings"]["reported_separately"] is True
        assert fixture_decision["existing_holdings"]["unchanged_by_the_suspension"] is True
        assert fixture_decision["new_positions"]["decided_separately"] is True
        assert fixture_decision["new_positions"]["status"] == "not_decided_by_this_fixture"
        marks = result_b.marks_by_decision[day]
        marked = mark_book(
            positions, marks, cutoff_day=ledger.cutoff_day, starting_equity_usd=starting_equity
        )
        holdings = fixture_decision["existing_holdings"]
        check_number(holdings["cash_usd"], marked.cash_usd)
        check_number(holdings["market_value_usd"], marked.market_value_usd)
        check_number(holdings["equity_usd"], marked.equity_usd)
        by_id = {entry.instrument_id: entry for entry in marked.positions}
        assert len(by_id) == len(book["positions"])
        for entry in holdings["positions"]:
            mine = by_id[entry["instrument_id"]]
            assert entry["mark_day"] == mine.mark_day.isoformat()
            assert Fraction(entry["signed_quantity"]) == mine.signed_quantity
            assert Fraction(entry["entry_price"]) == mine.entry_price_usd
            check_number(entry["mark_price"], mine.mark_price_usd)
            check_number(entry["mark_value"], mine.mark_value_usd)
    assert [item["qualifying_count"] for item in decisions] == [19, 20]
    assert [item["suspended"] for item in decisions] == [True, False]
    assert [item["existing_holdings"]["equity_usd"]["decimal"] for item in decisions] == [
        "1000250",
        "1000270",
    ]


def test_pd22_and_pd17(
    result_a: UniverseResult, fx05: dict[str, Any], world_a: FixtureWorld
) -> None:
    warmup = fx05["pd22_warmup"]
    assert [item["decision_day"] for item in warmup["decisions"]] == [
        day.isoformat() for day in world_a.decision_days
    ]
    for fixture_decision in warmup["decisions"]:
        day = d(fixture_decision["decision_day"])
        ledger = next(item for item in result_a.decisions if item.decision_day == day)
        assert fixture_decision["eligible_count"] == ledger.eligible_count
        assert fixture_decision["trend_signal_skipped_ids"] == list(ledger.trend_signal_skipped_ids)
        assert fixture_decision["trend_signal_skipped_count"] == len(
            ledger.trend_signal_skipped_ids
        )
        assert fixture_decision["trend_signal_starts_count"] == ledger.eligible_count - len(
            ledger.trend_signal_skipped_ids
        )
        assert fixture_decision["xsmom_signal_skipped_ids"] == list(ledger.xsmom_signal_skipped_ids)
        for iid in ledger.trend_signal_skipped_ids:
            assert ledger.record_by_id(iid).eligible is True  # skipped, never excluded
    assert [item["trend_signal_skipped_count"] for item in warmup["decisions"]] == [2, 2, 0]
    stops = fx05["pd17_entry_stops"]
    assert stops["count"] == 1
    fixture_stops = stops["stops"]
    mine = [stop for ledger in result_a.decisions for stop in ledger.entry_stops]
    assert len(mine) == len(fixture_stops) == 1
    assert mine[0].instrument_id == fixture_stops[0]["instrument_id"]
    assert mine[0].stop_decision_day.isoformat() == fixture_stops[0]["stop_decision_day"]
    assert list(mine[0].failing_reasons) == fixture_stops[0]["failing_reasons"]
    assert mine[0].primary_reason == fixture_stops[0]["primary_reason"]
    assert fixture_stops[0]["eligible_at_previous_decision"] is True
    previous = next(
        ledger
        for ledger in result_a.decisions
        if ledger.decision_day == mine[0].previous_decision_day
    )
    assert mine[0].instrument_id in previous.eligible_ids


# --------------------------------------------------------------------------- 06
def test_families_and_coverage(
    result_a: UniverseResult,
    world_a: FixtureWorld,
    fx06: dict[str, Any],
    params: EligibilityParameters,
) -> None:
    families = {row["instrument_id"]: row for row in fx06["family_classification"]}
    assert set(families) == set(world_a.table)
    for iid, row in world_a.table.items():
        classification = classify_archive_family(str(row["symbol"]))
        fixture_row = families[iid]
        assert fixture_row["declared_archive_family"] == row["archive_family"]
        assert fixture_row["classified_family"] == str(classification.family)
        assert fixture_row["reason_code"] == classification.reason_code
        evidence = str(fixture_row["evidence"]).lower()
        mine = classification.evidence.lower()
        if classification.family == "perpetual":
            assert "plain symbol" in evidence
            assert "plain symbol" in mine
        elif classification.family == "dated_delivery":
            assert "basequote_yymmdd" in evidence
            assert "basequote_yymmdd" in mine
        else:
            assert "settled" in evidence
            assert "settled" in mine
        assert fixture_row["first_archived_bar_day"] == row["first_bar_day"]
        assert fixture_row["last_archived_bar_day"] == row["last_bar_day"]
    counts: dict[str, int] = {}
    for fixture_row in families.values():
        family = str(fixture_row["classified_family"])
        counts[family] = counts.get(family, 0) + 1
    assert fx06["family_counts"] == counts
    assert counts == {"perpetual": 83, "dated_delivery": 2, "settled_artifact": 2}
    assert fx06["dated_delivery_pattern"]["matches_in_this_world"] == [
        "BTCUSDT_210625",
        "XYZUSDT_210625",
    ]
    assert fx06["settled_pattern"]["matches_in_this_world"] == [
        "AERGOUSDTSETTLED",
        "AERGOUSDTSETTLEDSETTLED",
    ]
    assert classify_archive_family("1000SHIBUSDT").reason_code is None
    # never concatenate
    never = fx06["never_concatenate_similarly_named_histories"]
    plain, settled = never["plain_instrument_id"], never["settled_instrument_id"]
    assert plain != settled
    assert never["concatenated"] is False
    plain_days = {bar.day for bar in world_a.bars[plain]}
    settled_days = {bar.day for bar in world_a.bars[settled]}
    assert never["rows_on_the_same_days"] == len(plain_days & settled_days)
    assert never["same_days_example"] == [
        day.isoformat() for day in sorted(plain_days & settled_days)[:3]
    ]
    assert never["distinct_instrument_ids"] is True
    assert instrument_id("AERGOUSDTSETTLED") != instrument_id("AERGOUSDT")
    assert never["doubled_instrument_id"] in world_a.table
    # PD7 structure and the FROZEN lists (the fixture's defaults are illustrative only)
    pd7 = fx06["pd7"]
    parameterisation = pd7["parameterisation"]
    assert parameterisation["input_parameter_status"]["status"] == (
        "input_parameter_not_decided_by_this_fixture"
    )
    thousand = parameterisation["thousand_x_assertions"]
    assert thousand["binding"] == "unconditional"
    for case in thousand["cases"]:
        iid = case["instrument_id"]
        record = result_a.decisions[0].record_by_id(iid)
        assert record.pd7.thousand_x_prefix is True
        assert record.pd7.multiplier == 1000
        assert record.pd7.leveraged_token is False
    conditional = parameterisation["conditional_assertions"]
    assert conditional["stablecoin_underlying"]["binding"] == (
        "conditional on specs/crypto_spec.yaml unresolved.stablecoin_underlying_list"
    )
    required_stable = conditional["stablecoin_underlying"]["required_for_the_default_case_to_hold"]
    assert len(required_stable) == 2
    assert any("USDC" in entry for entry in required_stable)
    assert any("TUSD" in entry for entry in required_stable)
    required_leveraged = conditional["leveraged_token"]["required_for_the_default_case_to_hold"]
    assert len(required_leveraged) == 3
    for symbol in ("BTCUPUSDT", "ETHDOWNUSDT", "ADADOWNUSDT"):
        assert any(symbol in entry for entry in required_leveraged)
    cases = {row["instrument_id"]: row for row in pd7["cases"]}
    assert set(cases) == {
        iid for iid, row in world_a.table.items() if row["archive_family"] == "perpetual"
    }
    for iid, case in cases.items():
        record = result_a.decisions[0].record_by_id(iid)
        assert case["base_asset"] == record.pd7.base_asset
        assert case["contract_multiplier"] == record.pd7.multiplier
        assert case["thousand_x_prefix"] == record.pd7.thousand_x_prefix
        assert case["stablecoin_underlying"] == record.pd7.stablecoin_underlying
        assert case["leveraged_token"] == record.pd7.leveraged_token
        assert case["classification"] == record.pd7.classification
        expected_stablecoin = record.pd7.base_asset in params.stablecoin_list
        assert record.pd7.stablecoin_underlying == expected_stablecoin
        if not record.pd7.thousand_x_prefix:
            expected_leveraged = any(
                fnmatchcase(record.symbol, pattern)
                for pattern in params.leveraged_pattern_list
                if not pattern.startswith("!")
            )
            assert record.pd7.leveraged_token == expected_leveraged
    # the frozen lists bind the fixture cases (not the file's illustrative defaults)
    assert params.stablecoin_list == ("USDT", "USDC", "BUSD", "DAI", "TUSD", "FDUSD", "USDP")
    assert params.leveraged_pattern_list[:4] == ("*UPUSDT", "*DOWNUSDT", "*BULLUSDT", "*BEARUSDT")
    for iid in ("binance_usdm:USDCUSDT", "binance_usdm:TUSDUSDT"):
        assert result_a.decisions[0].record_by_id(iid).pd7.stablecoin_underlying is True
    for iid in ("binance_usdm:BTCUPUSDT", "binance_usdm:ETHDOWNUSDT", "binance_usdm:ADADOWNUSDT"):
        assert result_a.decisions[0].record_by_id(iid).pd7.leveraged_token is True
    # coverage matrix
    coverage = {row["instrument_id"]: row for row in fx06["coverage_matrix"]}
    assert set(coverage) == set(world_a.table)
    for iid, row in world_a.table.items():
        fixture_row = coverage[iid]
        assert fixture_row["klines"] == row["coverage"]["klines"]
        assert fixture_row["marks"] == row["coverage"]["marks"]
        assert fixture_row["funding"] == row["coverage"]["funding"]
        assert fixture_row["first_bar_day"] == row["first_bar_day"]
        assert fixture_row["last_bar_day"] == row["last_bar_day"]
        bars = world_a.bars.get(iid, ())
        assert fixture_row["bar_count"] == len(bars)
        assert fixture_row["unusable_days"] == [
            bar.day.isoformat() for bar in bars if not bar.is_usable
        ]
        assert fixture_row["declared_absent_days"] == sorted(
            day.isoformat() for day in world_a.absent[iid]
        )


# --------------------------------------------------------------------------- cross-cutting
def test_look_ahead_perturbation_changes_nothing(
    world_a: FixtureWorld, params: EligibilityParameters, result_a: UniverseResult
) -> None:
    """[G p.27]: extreme values at and after the cutoff must not change the decision."""
    first_decision = world_a.decision_days[0]
    perturbed: dict[str, tuple[CryptoBar, ...]] = {}
    for iid, bars in world_a.bars.items():
        perturbed[iid] = tuple(
            CryptoBar(
                day=bar.day,
                close=Fraction("1e9") if bar.day >= first_decision else bar.close,
                quote_volume=(Fraction("1e12") if bar.day >= first_decision else bar.quote_volume),
                hours=24 if bar.day >= first_decision else bar.hours,
            )
            for bar in bars
        )
    result = run_decisions(
        params,
        world_a.specs,
        perturbed,
        world_a.decision_days,
        in_scope_quote_assets=params.stablecoin_list,
        absent_by_instrument=world_a.absent,
    )
    lhs = result.decisions[0]
    rhs = result_a.decisions[0]
    assert lhs.eligible_ids == rhs.eligible_ids
    assert lhs.cut_ids == rhs.cut_ids
    assert lhs.excluded_notional == rhs.excluded_notional
    assert [
        (r.instrument_id, r.observed_usable_daily_bars, r.window.median, r.failing_reasons)
        for r in lhs.records
    ] == [
        (r.instrument_id, r.observed_usable_daily_bars, r.window.median, r.failing_reasons)
        for r in rhs.records
    ]


def test_determinism_two_runs_are_identical(
    world_a: FixtureWorld, params: EligibilityParameters, result_a: UniverseResult
) -> None:
    again = run_world(world_a, params)
    assert len(again.decisions) == len(result_a.decisions)
    for left, right in zip(again.decisions, result_a.decisions, strict=True):
        assert left == right


def test_membership_log_answers_the_question(
    result_a: UniverseResult, world_a: FixtureWorld
) -> None:
    ledger = result_a.decisions[0]
    rows = ledger.membership_rows()
    assert len(rows) == ledger.instruments_screened
    assert {row["instrument_id"] for row in rows} == set(world_a.table)
    by_id = {row["instrument_id"]: row for row in rows}
    for member_id in ledger.eligible_ids:
        row = by_id[member_id]
        assert row["eligible"] is True
        assert row["primary_reason"] is None
        assert row["lagged_liquidity_rank"] is not None
        assert row["information_cutoff_day"] == ledger.cutoff_day.isoformat()
    record = ledger.record_by_id("binance_usdm:TIEB1USDT")
    row = by_id["binance_usdm:TIEB1USDT"]
    assert row["eligible"] is False
    assert row["primary_reason"] == record.primary_reason == STAGE_CODES["top_50_cut"]
    assert row["failing_reasons"] == list(record.failing_reasons)
    assert row["universe_id"] == "binance_usdm_starter_v1"
