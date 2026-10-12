"""The C5 null worlds against the hand fixtures (``tests/fixtures/hand/c5``).

Order of assurance:

1. ``MANIFEST.sha256``: every fixture file is the one the independent author locked (a modified,
   added or removed file fails loudly before anything else).
2. ``00_worlds.yaml``: the eight worlds, their roles and seeds, the M2 header contract, the reason
   vocabularies, the campaign-error treatment and the runtime sizing.
3. ``01_zero_edge.yaml``: the generator (channels, tape), the moments, the price path and the
   mean-adjustment identity, the pairwise structure, the four coherence gates, the two witnesses,
   the exhaustive single-row shuffle enumeration, the broken-link IC tables and the moment-fit
   report (the C0b placeholders included).
4. ``02_planted_edge.yaml``: the PD46 grid and MERNE algebra, the plant construction and the
   leakage-trap injection list.
5. ``03_funding_friction.yaml``: the funding null, the friction scenario and the campaign-error
   exclusion.
6. ``04_traps.yaml``: the six mandatory traps and the execution-delay sensitivity.
7. ``05_holdout_receipt.yaml``: the synthetic sealed artefact, the receipt manifest (rebuilt with
   C1's own builder) and the one-use protocol.
8. The CSV tables: every published row of ``ze_bars_daily.csv``, ``ze_funding.csv``,
   ``ze_universe_member.csv`` and ``ze_bars_hourly.csv`` is reproduced cell for cell (the funding
   and hourly files are declared windows of a larger world — the world is asserted to be a superset,
   never a contradiction).

Comparisons are exact (``Fraction``) or at the fixture's published precision (25 or 12 significant
digits); nothing is loosened, skipped or xfailed.
"""

from __future__ import annotations

import csv
import hashlib
from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.holdout.seal import build_receipt_manifest
from aiquant.nulls import generator as gen
from aiquant.nulls import traps as trap_module
from aiquant.nulls.manifest import (
    CampaignErrorSetError,
    runtime_sizing,
    world_index,
)
from aiquant.nulls.tables import render_12_significant
from aiquant.nulls.worlds.broken_link import broken_link_world
from aiquant.nulls.worlds.friction import friction_world
from aiquant.nulls.worlds.funding import funding_null_world
from aiquant.nulls.worlds.planted import planted_edge_world
from aiquant.nulls.worlds.zero_edge import zero_edge_world
from aiquant.search.dsl import load_limits
from aiquant.search.spec import load_search_spec

REPO = Path(__file__).resolve().parents[2]
C5 = REPO / "tests" / "fixtures" / "hand" / "c5"
SPEC = REPO / "specs" / "search_spec.yaml"
WORKING = Context(prec=80, rounding=ROUND_HALF_EVEN)


def load_yaml(name: str) -> dict[str, Any]:
    """Read one fixture YAML file (the fixtures are the authority; nothing is rewritten here)."""
    document = yaml.safe_load((C5 / name).read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def values_of(node: Mapping[str, Any], *path: str) -> Mapping[str, Any]:
    """Walk to a ``values:`` block and return it."""
    current: Any = node
    for step in path:
        current = current[step]
    block = current["values"]
    assert isinstance(block, Mapping)
    return block


def list_values(node: Mapping[str, Any], *path: str) -> list[Any]:
    """Walk to a ``values:`` block whose value is a list (never a mapping)."""
    current: Any = node
    for step in path:
        current = current[step]
    block = current["values"]
    assert isinstance(block, list)
    return block


def frac(text: str) -> Fraction:
    """An exact value from the fixture's string form (never through a float)."""
    return Fraction(text)


def instant_cells(text: str) -> list[str]:
    """A fixture bracket-list cell (``'[2026-07-03T00:00:00.000Z]'``) as its instant strings."""
    body = text.strip()
    assert body.startswith("[")
    assert body.endswith("]")
    return [cell.strip() for cell in body[1:-1].split(",") if cell.strip()]


def published_decimal(cell: Any) -> Decimal:
    """The published decimal of an irrational cell (a mapping or a plain number string)."""
    if isinstance(cell, Mapping):
        return Decimal(cell["decimal"])
    return Decimal(str(cell))


def close_decimal(cell: Any, exact: Decimal, *, tol: str = "1e-22") -> None:
    """Assert a published decimal against an exact rendering at the fixture's own precision."""
    assert abs(published_decimal(cell) - exact) <= Decimal(tol)


def read_csv(name: str) -> tuple[list[str], list[dict[str, str]]]:
    """Read a fixture CSV exactly (the raw cells, never re-parsed)."""
    with (C5 / name).open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        return fieldnames, [dict(row) for row in reader]


def tables_as_dicts(tables: Any, table: str) -> list[dict[str, str]]:
    """One emitted M2 table as ``{column: cell}`` rows."""
    header = list(tables.header(table))
    return [dict(zip(header, row, strict=True)) for row in tables.rows(table)]


# --------------------------------------------------------------------------- 1. the manifest guard
def test_manifest_guard_covers_every_fixture_file() -> None:
    """The manifest lists every file (and only those) and every digest recomputes."""
    listed: dict[str, str] = {}
    for line in (C5 / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split()
            listed[name.lstrip("*")] = digest
    on_disk = {path.name for path in C5.iterdir() if not path.name.startswith(".")}
    assert set(listed) == on_disk - {"MANIFEST.sha256"}
    for name, digest in listed.items():
        assert hashlib.sha256((C5 / name).read_bytes()).hexdigest() == digest, name


# ------------------------------------------------------------------------ 2. the worlds and roles
def test_world_index_roles_and_seeds_match_the_fixture() -> None:
    """``00_worlds.yaml``'s world index: eight worlds, their roles, error flags and seeds."""
    fixture = values_of(load_yaml("00_worlds.yaml"), "world_index")
    assert sorted(fixture) == ["W-ACC", "W-BL", "W-FN", "W-FR", "W-LK", "W-PE", "W-XS", "W-ZE"]
    for world_id, row in fixture.items():
        declared = world_index(world_id)
        assert declared.guide_name == row["guide_name"]
        assert str(declared.design_role) == row["role"]
        assert declared.counts_toward_campaign_error is row["error_estimate"]
        assert declared.base_tape == row["base_tape"]
        if row["seed"] is None:
            assert declared.seed is None
            assert declared.seed_null_reason == row["seed_null_reason"]
        else:
            assert str(declared.seed) == row["seed"]
    principal = list_values(load_yaml("00_worlds.yaml"), "world_index", "principal_design_set")
    assert principal == ["W-ZE", "W-BL", "W-XS", "W-FN"]


def test_m2_headers_are_the_c3_contract_verbatim() -> None:
    """Each world emits the five tables with the fixture's declared headers, verbatim."""
    contract = values_of(load_yaml("00_worlds.yaml"), "m2_table_contract", "tables")
    world = zero_edge_world()
    by_file = {
        "bars_daily_csv": ("bars_daily", "ze_bars_daily.csv"),
        "bars_hourly_csv": ("bars_hourly", "ze_bars_hourly.csv"),
        "funding_csv": ("funding", "ze_funding.csv"),
        "universe_member_csv": ("universe_member", "ze_universe_member.csv"),
    }
    for key, (table, name) in by_file.items():
        assert ",".join(world.tables().header(table)) == contract[key]
        fixture_header, _ = read_csv(name)
        assert fixture_header == list(world.tables().header(table))


def test_reason_code_vocabulary_is_the_declared_closed_set() -> None:
    """Every reason the worlds publish is one of the fixture's declared codes."""
    document = load_yaml("00_worlds.yaml")
    data_missing = set(list_values(document, "reason_codes", "data_missing"))
    named = set(list_values(document, "reason_codes", "non_missing_named"))
    pb2 = set(list_values(document, "reason_codes", "pb2_exclusion_reasons"))
    assert len(pb2) == 11
    used: set[str] = set()
    world = zero_edge_world()
    for row in tables_as_dicts(world.tables(), "universe_member"):
        if row["exclusion_reasons"]:
            used.add(row["exclusion_reasons"])
    assert used <= pb2
    reasons = {
        world_index("W-ACC").seed_null_reason,
        gen.C0B_MEASURED_NOT_AVAILABLE,
        gen.TOLERANCE_BOUND_TO_MEASURED_VALUE,
    }
    assert reasons <= (data_missing | named)


def test_campaign_error_exclusion_matches_the_fixture() -> None:
    """The friction world's manifest row and the bound reader's refusal (fixture 00 and 03)."""
    exclusion = load_yaml("00_worlds.yaml")["campaign_error_exclusion"]
    expression = values_of(exclusion, "expression_in_the_manifest")
    friction = friction_world()
    manifest = friction.manifest()
    assert (
        str(manifest.counts_toward_campaign_error).lower()
        == expression["counts_toward_campaign_error"]
    )
    assert str(manifest.design_role) == expression["design_role"]
    cardinality = int(expression["cardinality_used_by_the_bound"])
    assert cardinality == 4
    assert str(world_index("W-FR").design_role) == "scenario_only"


def test_runtime_sizing_matches_the_fixture() -> None:
    """The S28 counts: 400 certification campaigns, 80 calibration campaigns, 1,000 power runs."""
    expected = values_of(load_yaml("00_worlds.yaml"), "runtime_sizing")
    sizing = runtime_sizing(load_search_spec(SPEC))
    assert str(sizing.certification_campaigns) == expected["certification_campaigns"]
    assert str(sizing.calibration_campaigns) == expected["calibration_campaigns"]
    assert str(sizing.power_runs) == expected["power_runs"]
    assert str(sizing.world_tape_cells_wze) == expected["world_tape_cells_wze"]
    assert str(sizing.world_tape_cells_wpe) == expected["world_tape_cells_wpe"]


def test_accounting_world_replay_chain_targets_exist() -> None:
    """The accounting world is a replay: every referenced c3 artefact exists and is unmodified."""
    document = load_yaml("00_worlds.yaml")["accounting_world_replay"]
    chain = document["replay_chain"]["values"]
    assert len(chain) == 6
    for step in chain:
        assert (REPO / step["c3_artifact"]).is_file(), step["c3_artifact"]
    classes = [row["failure_class"] for row in document["failure_classes"]["values"]]
    assert classes == ["sign", "units", "time_alignment", "cash"]
    assert world_index("W-ACC").seed is None
    assert world_index("W-ACC").seed_null_reason == "deterministic_replay_no_rng"
    assert "MUST NOT introduce a second copy" in document["acceptance"]


# ------------------------------------------------------------------- 3. the zero-edge fixture
def test_zero_edge_generator_channels_and_tape() -> None:
    """The declared channels, the tape, the row sums, the day sums and the cross-sectional means."""
    document = load_yaml("01_zero_edge.yaml")
    tape = gen.zero_edge_tape()
    parameters = values_of(document, "generator", "parameters")
    assert [str(v) for v in tape.parameters.factor_channel_u] == parameters["factor_channel_u"]
    assert [str(v) for v in tape.parameters.channel_b] == parameters["channel_b"]
    assert [str(v) for v in tape.parameters.channel_e] == parameters["channel_e"]
    assert [str(v) for v in tape.parameters.loading_a] == parameters["loading_a"]
    assert [str(v) for v in tape.parameters.loading_c] == parameters["loading_c"]
    assert [str(v) for v in tape.parameters.lambda_loadings] == parameters["lambda_loadings"]
    assert str(tape.parameters.seed) == parameters["seed"]
    channels = values_of(document, "generator", "channels")
    for index, symbol in enumerate(tape.instrument_symbols):
        published = [str(value) for value in channels[f"w_{symbol}"]]
        assert [str(value) for value in tape.parameters.channels()[index]] == published
    published_tape = values_of(document, "generator", "tape")
    for index, symbol in enumerate(tape.instrument_symbols):
        assert [str(value) for value in tape.row(index)] == [
            str(frac(cell)) for cell in published_tape[symbol]
        ]
        assert tape.row_sums()[index] == 0
    assert [str(value) for value in tape.day_sums()] == [
        str(frac(cell)) for cell in published_tape["day_sums"]
    ]
    assert [str(value) for value in tape.cross_sectional_means()] == [
        str(frac(cell)) for cell in published_tape["cross_sectional_means"]
    ]
    assert values_of(document, "generator", "tape")["row_sums"] == dict.fromkeys(
        tape.instrument_symbols, "0"
    )


def test_zero_edge_moments_of_the_tape() -> None:
    """Every per-instrument and pooled moment the fixture pins, exactly."""
    document = load_yaml("01_zero_edge.yaml")
    moments = values_of(document, "moments_of_the_tape")
    tape = gen.zero_edge_tape()
    for index, symbol in enumerate(tape.instrument_symbols):
        row = moments[symbol]
        actual = gen.moments_of(tape.row(index), with_ar1=True)
        assert actual.mean == frac(row["mean"])
        assert actual.variance == frac(row["variance"])
        assert actual.skewness == frac(row["skewness"])
        assert actual.kurtosis_raw == frac(row["kurtosis_raw"])
        assert actual.excess_kurtosis == frac(row["excess_kurtosis"])
        assert actual.ar1_of_squared_returns == frac(row["ar1_of_squared_returns"])
        assert frac(row["sd"]["exact_square"]) == actual.variance
        close_decimal(
            row["sd"],
            Decimal(actual.variance.numerator).sqrt() if False else _sqrt(actual.variance),
        )
    pooled = gen.moments_of([value for row in tape.tape for value in row], with_ar1=False)
    published = moments["pooled"]
    assert pooled.n == int(published["n"])
    assert pooled.mean == frac(published["mean"])
    assert pooled.variance == frac(published["variance"])
    assert pooled.skewness == frac(published["skewness"])
    assert pooled.kurtosis_raw == frac(published["kurtosis_raw"])
    assert pooled.excess_kurtosis == frac(published["excess_kurtosis"])
    assert pooled.kurtosis_raw > 3  # the realized fat tail


def _sqrt(value: Fraction) -> Decimal:
    with localcontext(WORKING):
        return +Context(prec=25, rounding=ROUND_HALF_EVEN).create_decimal(
            Context(prec=60, rounding=ROUND_HALF_EVEN).sqrt(
                Decimal(value.numerator) / Decimal(value.denominator)
            )
        )


def test_zero_edge_price_path_and_mean_adjustment_identity() -> None:
    """The martingale price path to 25 digits, the identity's cells and the counterfactual."""
    document = load_yaml("01_zero_edge.yaml")
    identity = values_of(document, "mean_adjustment_identity")
    tape = gen.zero_edge_tape()
    prices = gen.price_path(tape, 0)
    for day in range(9):
        close_decimal(identity[f"p_{day}"], prices[day])
    assert Decimal(identity["p_8"]["decimal"]) == Decimal(100)
    assert prices[8] == Decimal(100)
    assert frac(identity["log_innovation_sum_AAA"]) == 0
    simples = gen.implied_simple_returns(tape, 0)
    for day in range(8):
        close_decimal(identity["implied_simple_returns_AAA_milli"][day], simples[day], tol="1e-21")
    with localcontext(WORKING):
        mean = sum(simples, Decimal(0)) / Decimal(len(simples))
    close_decimal(identity["implied_simple_mean_AAA_milli"], mean)
    assert mean > 0  # the lognormal convexity term, correct for a martingale
    close_decimal(
        identity["max_abs_m_minus_r_milli"], gen.max_abs_simple_minus_log(tape), tol="1e-22"
    )
    block = gen.mean_adjustment_identity(tape, 0)
    for index, symbol in enumerate(tape.instrument_symbols):
        expected = identity["counterfactual_centering_simple_returns_total"][symbol]
        close_decimal(
            expected, gen.counterfactual_centered_simple_returns_total(tape, index), tol="1e-21"
        )
        assert gen.counterfactual_centered_simple_returns_total(tape, index) < 0
    assert block["log_innovation_sum"] == 0
    round_trip = values_of(document, "price_path_round_trip")
    for index, symbol in enumerate(tape.instrument_symbols):
        assert gen.price_path(tape, index)[-1] == Decimal(100)
        assert frac(round_trip[symbol]) == 100


def test_zero_edge_pairwise_structure() -> None:
    """The six covariances, rho^2 values and correlations of the tape."""
    document = load_yaml("01_zero_edge.yaml")
    structure = values_of(document, "pairwise_structure")
    tape = gen.zero_edge_tape()
    computed = gen.pairwise_structure(tape)
    for (i, j), (covariance, squared, rho) in computed.items():
        key = f"{tape.instrument_symbols[i]}_{tape.instrument_symbols[j]}"
        published = structure[key]
        assert covariance == frac(published["covariance"])
        assert squared == frac(published["correlation_squared"])
        close_decimal(published["correlation"], rho, tol="1e-23")
        assert covariance > 0


def test_zero_edge_coherence_gates_and_witnesses() -> None:
    """The four gates pass on W-ZE; the zero-factor and shuffle witnesses are detected."""
    document = load_yaml("01_zero_edge.yaml")
    gates = values_of(document, "coherence_gates", "gates")
    verdict = values_of(document, "coherence_gates", "world_verdict")
    tape = gen.zero_edge_tape()
    actual = gen.coherence_gates(tape, tape.parameters.declared_factor_path())
    moments = values_of(document, "moments_of_the_tape")
    for index, symbol in enumerate(tape.instrument_symbols):
        assert actual.ar1_by_instrument[index] == frac(moments[symbol]["ar1_of_squared_returns"])
    assert actual.g1_zero_mean
    assert actual.g2_factor_path
    assert actual.g3_clustering
    assert actual.g4_risk_structure
    assert verdict["gates_passed"] == "4"
    assert verdict["verdict"] == "coherent_with_the_generator_record"
    assert [str(value) for value in tape.parameters.declared_factor_path()] == [
        str(frac(cell)) for cell in gates["declared_factor_path"]
    ]
    assert gates["G3_band"]["lo"] == str(gen.G3_BAND_LO)
    assert gates["G3_band"]["hi"] == str(gen.G3_BAND_HI)

    zero_factor_fixture = values_of(document, "zero_factor_witness")
    zero_factor = gen.zero_factor_witness()
    zero_verdict = gen.coherence_gates(zero_factor, tape.parameters.declared_factor_path())
    assert zero_verdict.g1_zero_mean
    assert not zero_verdict.g2_factor_path
    assert not zero_verdict.g3_clustering
    assert not zero_verdict.g4_risk_structure
    assert zero_verdict.gates_passed == int(zero_factor_fixture["gates_passed"])
    assert [str(value) for value in zero_verdict.ar1_by_instrument] == [
        str(frac(cell)) for cell in zero_factor_fixture["ar1_squared"]
    ]
    for index, symbol in enumerate(zero_factor.instrument_symbols):
        assert [str(value) for value in zero_factor.row(index)] == [
            str(frac(cell)) for cell in zero_factor_fixture[f"tape_{symbol}"]
        ]

    shuffle_fixture = values_of(document, "independent_shuffle_witness")
    shuffled = gen.ZeroEdgeTape(
        instrument_symbols=tape.instrument_symbols,
        parameters=tape.parameters,
        tape=tuple(
            tuple(frac(cell) for cell in shuffle_fixture[f"tape_{symbol}"])
            for symbol in tape.instrument_symbols
        ),
    )
    shuffle_verdict = gen.coherence_gates(shuffled, tape.parameters.declared_factor_path())
    assert shuffle_verdict.g1_zero_mean
    assert shuffle_verdict.g2_factor_path
    assert not shuffle_verdict.g3_clustering
    assert shuffle_verdict.g4_risk_structure
    # The fixture's four gate rows (G1 pass, G2 pass, G3 fail, G4 pass) say three gates passed, and
    # the published count is now derived from those rows (fixture SCHEMA section 10 item 2), so the
    # code's computed count and the published cell agree (design section 11 item 4, closed).
    assert shuffle_verdict.gates_passed == int(shuffle_fixture["gates_passed"]) == 3
    assert [str(value) for value in shuffle_verdict.ar1_by_instrument] == [
        str(frac(cell)) for cell in shuffle_fixture["ar1_squared"]
    ]
    assert [str(value) for value in shuffled.day_sums()] == [
        str(frac(cell)) for cell in shuffle_fixture["day_sums"]
    ]


def test_zero_edge_single_row_shuffle_enumeration() -> None:
    """The exhaustive family: 26,880 arrangements, 26,876 detected, 0 undetected alternatives."""
    document = load_yaml("01_zero_edge.yaml")
    published = values_of(document, "shuffle_enumeration")
    enumeration = zero_edge_world().shuffle_enumeration()
    assert str(enumeration.arrangements_per_row) == published["arrangements_per_row"]
    assert str(enumeration.gates_passing_per_row) == published["gates_passing_per_row"]
    assert str(enumeration.detected_per_row) == published["detected_per_row"]
    assert str(enumeration.rows_enumerated) == published["rows_enumerated"]
    assert str(enumeration.total_arrangements) == published["total_arrangements"]
    assert str(enumeration.total_detected) == published["total_detected"]
    assert (
        str(enumeration.total_undetected_alternatives) == published["total_undetected_alternatives"]
    )
    assert enumeration.tolerance == frac(published["tolerance"])
    assert not enumeration.detection_failed


def test_broken_link_alignment_tables() -> None:
    """The IC tables (K = 0..3), their sums and the +/- pair-set identity of the fixture."""
    document = load_yaml("01_zero_edge.yaml")
    published = values_of(document, "broken_link_alignment")
    world = broken_link_world()
    assert str(world.dependence_horizon_days) == published["dependence_horizon_days"]
    assert str(world.shift_days) == published["shift_days_K"]
    assert world.beyond_horizon() is True
    aligned = published["ic_K0_aligned"]
    for decision_text, cell in aligned.items():
        assert world.ic(int(decision_text), shift=0) == frac(cell["ic"])
    for shift in (1, 2, 3):
        table = published[f"ic_K{shift}"]
        for decision_text, ic in table.items():
            assert world.ic(int(decision_text), shift=shift) == frac(ic)
        assert world.ic_sum(shift=shift) == frac(published["ic_sums"][f"K{shift}"])
    assert world.pair_products(forward=True) == world.pair_products(forward=False)
    assert world.pair_products(forward=True) == frac(published["pair_set_identity_AAA"]["forward"])
    assert published["pair_set_identity_AAA"]["identical"] == "true"


def test_zero_edge_moment_fit_report_reproduces_the_fixture() -> None:
    """Every fit-report cell: the C0b placeholders, the fitted values and the exact zero row."""
    document = load_yaml("01_zero_edge.yaml")
    published = list_values(document, "moment_fit_report", "rows")
    rows = {row["moment"]: row for row in published}
    world = zero_edge_world()
    report = {row.moment: row for row in world.fit_report()}
    assert set(report) == set(rows)
    for moment, row in report.items():
        fixture_row = rows[moment]
        assert row.measured is None
        assert row.measured_null_reason == fixture_row["measured_null_reason"]
        fitted = fixture_row.get("fitted_milli", fixture_row.get("fitted"))
        if moment == "liquidity_dispersion":
            # The corrected fixture (SCHEMA section 10 item 3) publishes the cited
            # ze_universe_member.csv ledger's eligible set in lagged-rank order; the world derives
            # the row from the same ledger (one source of truth, PD45), so the cells are equal
            # (design section 11 item 5, closed).
            assert row.fitted == "[21600000, 18000000, 14400000]"
            assert str(fitted) == row.fitted
            continue
        if isinstance(fitted, Mapping):
            assert row.fitted == fitted["decimal"]
        else:
            assert row.fitted == str(fitted)
        if moment == "zero_conditional_mean":
            assert row.tolerance == fixture_row["tolerance"] == "0"
            assert row.tolerance_null_reason is None
            assert row.within is True
        else:
            assert row.tolerance is None
            assert row.tolerance_null_reason == fixture_row["tolerance_null_reason"]
            assert row.within is None


# ------------------------------------------------------------------ 4. the planted-edge fixture
def test_planted_edge_power_grid_and_merne_algebra() -> None:
    """The PD46 grid coefficients, the break-evens, the pinned cell and the plant constants."""
    document = load_yaml("02_planted_edge.yaml")
    grid = values_of(document, "power_grid")
    multipliers = [frac(value) for value in grid["multipliers"]]
    assert [str(value) for value in multipliers] == grid["multipliers"]
    coefficients_1d = [gen_fraction(value) for value in grid["daily_net_1day_coefficients_of_c"]]
    coefficients_5d = [gen_fraction(value) for value in grid["daily_net_5day_coefficients_of_c"]]
    from aiquant.nulls.worlds.planted import break_even_multiplier, daily_net_units_of_c

    assert [daily_net_units_of_c(m, 1) for m in multipliers] == coefficients_1d
    assert [daily_net_units_of_c(m, 5) for m in multipliers] == coefficients_5d
    assert break_even_multiplier(1) == frac(grid["break_even_multiplier_1day"])
    assert break_even_multiplier(5) == frac(grid["break_even_multiplier_5day"])
    assert (
        str(daily_net_units_of_c(frac(grid["pinned_cell_daily_net_coefficient"]), 1))
        == grid["pinned_cell_daily_net_coefficient"]
    )
    world = planted_edge_world(Fraction(1, 20), multiplier=Fraction(1), merne=Fraction(1, 100))
    assert world.daily_net_units_of_c() == Fraction(1)
    assert world.gross_plant_per_day() == Fraction(2, 10) * Fraction(1, 20)
    assert values_of(document, "symbols")["M_relation"] == "M = 2*c"


def gen_fraction(text: str) -> Fraction:
    """An exact fixture fraction (never through a float)."""
    return Fraction(text)


def test_planted_edge_world_values_and_plant_rule() -> None:
    """The realized weights, the delta coefficient and the plant-before-dataset rule."""
    document = load_yaml("02_planted_edge.yaml")
    published = values_of(document, "world_W_PE")
    from aiquant.nulls.worlds.planted import (
        BOOK_WEIGHT_SUM_ABS,
        DELTA_COEFFICIENT,
        PE_DECISION_DAY_INDICES,
        PLANTED_DAY_INDICES,
    )

    assert published["names_per_leg"] == "1"
    assert frac(published["book_weight_sum_abs"]) == BOOK_WEIGHT_SUM_ABS
    assert str(DELTA_COEFFICIENT) == published["delta_coefficient"]
    assert len(PLANTED_DAY_INDICES) == 5 * 6 // 5
    assert len(PE_DECISION_DAY_INDICES) == 5
    world = planted_edge_world(Fraction(1, 100))
    table = world.tables()
    daily = tables_as_dicts(table, "bars_daily")
    # the plant is applied before the dataset: the long name's every planted close is higher
    long_rows = [row for row in daily if row["symbol"] == "P1USDT"]
    closes = [Decimal(row["close"]) for row in long_rows]
    assert closes == sorted(closes)
    assert closes[-1] > closes[0]
    short_rows = [row for row in daily if row["symbol"] == "P5USDT"]
    short_closes = [Decimal(row["close"]) for row in short_rows]
    assert short_closes == sorted(short_closes, reverse=True)
    # the label-free names stay flat
    flat_rows = [row for row in daily if row["symbol"] == "P3USDT"]
    assert {row["close"] for row in flat_rows} == {"100"}


def test_leakage_trap_injection_list_matches_the_fixture() -> None:
    """The five injected columns, their declared availability instants and their expected code."""
    from aiquant.nulls.worlds.leakage import (
        DECISION_INSTANT,
        INJECTED_COLUMNS,
        injected_column_refusals,
    )

    document = load_yaml("02_planted_edge.yaml")["leakage_trap"]
    published = document["injected_columns"]["values"]
    assert len(INJECTED_COLUMNS) == len(published) == 5
    by_column = {column.column: column for column in INJECTED_COLUMNS}
    for row in published:
        column = by_column[row["column"]]
        assert column.table == row["table"]
        assert column.available_at() in row["declared_available_at"]
        assert str(column.expected) == row["expected"]
        assert column.refused_at == row["refused_at"]
    assert DECISION_INSTANT in document["decision_instant"]
    refusals = injected_column_refusals()
    assert [str(refusal.code) for refusal in refusals] == [row["code"] for row in published]
    assert all(str(refusal.refused_at) == "type_check" for refusal in refusals)
    projection = values_of(document, "declared_field_projection")
    assert projection["injected_columns_read_by_the_evaluator"] == "0"
    assert values_of(document, "whole_pipeline_requirement")["trap_runs_through_the_full_pipeline"]


# ---------------------------------------------------------------- 5. funding and the friction case
def test_funding_null_values_match_the_fixture() -> None:
    """The zero-rate funding null: the counts, the zero cash flows and the mark rule."""
    document = load_yaml("03_funding_friction.yaml")
    published = values_of(document, "W_FN_funding_null")
    world = funding_null_world()
    assert str(world.rate) == published["rate_every_settlement"]
    assert str(len(world.settlement_instants())) == published["settlements_total"]
    assert str(len(world.tables().rows("funding"))) == published["funding_rows"]
    assert world.predictable_component() == frac(published["predictable_component_milli"])
    from aiquant.nulls.worlds.funding import settlement_cash_flow

    assert settlement_cash_flow(
        contracts=Fraction(100), mark=Fraction(100), rate=world.rate
    ) == frac(published["funding_cash_flow_p1_long"])
    assert settlement_cash_flow(
        contracts=Fraction(-100), mark=Fraction(100), rate=world.rate
    ) == frac(published["funding_cash_flow_p1_short"])
    mark_rule = values_of(document, "W_FN_funding_null", "settlement_mark_rule")
    tables = world.tables()
    first_mark = tables.rows_matching(
        "funding", instrument_id="binance_usdm:AAAUSDT", calc_time="2026-06-07T00:00:00.000Z"
    )[0][4]
    close_decimal(mark_rule["first_settlement_mark_AAA"], Decimal(first_mark), tol="1e-11")
    alternative = tables.rows_matching(
        "funding", instrument_id="binance_usdm:AAAUSDT", calc_time="2026-06-07T00:00:00.000Z"
    )[0][5]
    close_decimal(
        mark_rule["d86_alternative_first_settlement_AAA"], Decimal(alternative), tol="1e-11"
    )
    assert frac(mark_rule["d86_alternative_offset"]) == Fraction(1, 4)


def test_friction_world_values_match_the_fixture() -> None:
    """The deterministic positive carry: the rate, the cash flows, the window and the net."""
    document = load_yaml("03_funding_friction.yaml")
    published = values_of(document, "W_FR_friction_world")
    world = friction_world()
    from aiquant.nulls.worlds.friction import (
        COST_PER_SIDE_BP,
        FRICTION_EQUITY_START,
        FRICTION_INSTRUMENT_CAP,
        FRICTION_MARK,
        FRICTION_RATE_F,
        carry_net_bp,
        holding_window_carry_bp,
        round_trip_cost_bp,
    )

    assert str(FRICTION_RATE_F) == published["rate_f"]
    assert str(FRICTION_EQUITY_START) == published["equity_start"]
    assert str(FRICTION_INSTRUMENT_CAP) == published["instrument_cap_weight"]
    assert str(FRICTION_MARK) == published["mark_M"]
    assert world.contracts_per_name() == frac(published["contracts_q"])
    assert world.contracts_per_name() * FRICTION_MARK == frac(published["notional_per_name"])
    assert world.settlement_cash_flow(short=False) == frac(published["settlement_cash_flow_long"])
    assert world.settlement_cash_flow(short=True) == frac(published["settlement_cash_flow_short"])
    assert world.daily_carry_bp_of_notional() == frac(published["daily_carry_bp_of_notional"])
    assert holding_window_carry_bp() == frac(published["holding_window_carry_bp_of_notional"])
    assert round_trip_cost_bp() == frac(published["holding_window_round_trip_cost_bp"])
    assert frac(published["cost_per_side_bp"]) == COST_PER_SIDE_BP
    assert carry_net_bp() == frac(published["holding_window_net_bp"]) == -8
    is_not_a_null = values_of(document, "W_FR_friction_world", "is_not_a_null")
    assert is_not_a_null["counts_toward_campaign_error"] == "false"
    assert is_not_a_null["predictable_funding_present"] == "true"
    assert is_not_a_null["exploitable_structure_present"] == "true"


def test_friction_world_is_refused_by_the_campaign_error_reader() -> None:
    """The exclusion is a refusal: a design set containing W-FR cannot compute a bound."""
    document = load_yaml("03_funding_friction.yaml")
    published = values_of(document, "campaign_error_exclusion", "manifest_expression")
    from aiquant.nulls.manifest import require_campaign_error_set

    friction = friction_world().manifest()
    with pytest.raises(CampaignErrorSetError) as error:
        require_campaign_error_set((friction,))
    assert error.value.code == published["refusal_code"] == "DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET"
    assert published["bound_reader_rule"].startswith("refuse any design set")
    violation = values_of(
        document, "campaign_error_exclusion", "arithmetic_if_the_exclusion_were_violated"
    )
    bound_400 = Decimal(1) - (Decimal(1) / Decimal(20)) ** (Decimal(1) / Decimal(400))
    bound_500 = Decimal(1) - (Decimal(1) / Decimal(20)) ** (Decimal(1) / Decimal(500))
    assert violation["principal_campaigns"] == "400"
    assert violation["with_friction"] == "500"
    assert (
        str(+Context(prec=15, rounding=ROUND_HALF_EVEN).create_decimal(bound_400))
        == violation["bound_0_failures_over_400"]
    )
    assert (
        str(+Context(prec=15, rounding=ROUND_HALF_EVEN).create_decimal(bound_500))
        == violation["bound_0_failures_over_500"]
    )
    assert bound_500 < bound_400


# ----------------------------------------------------------------------------- 6. the traps
def test_traps_fixture_expectations() -> None:
    """T1-T4's pinned values: the windows, the eligibility moves, the codes and the delay."""
    document = load_yaml("04_traps.yaml")
    world = zero_edge_world()
    t1 = trap_module.future_row_modification(world)
    published_t1 = values_of(document, "T1_future_row_modification")
    for day, window in t1.feature_window_index_set.items():
        assert published_t1["feature_window_index_set"][f"d{day}"] == str(list(window))
    assert str(list(t1.affected_feature_days)) == published_t1["affected_feature_days"]
    assert str(list(t1.unaffected_feature_days)) == published_t1["unaffected_feature_days"]
    assert t1.trail3_before[7] == frac(published_t1["trail3_AAA_d7_before"])
    assert t1.trail3_after[7] == frac(published_t1["trail3_AAA_d7_after"])
    assert t1.trail3_before[8] == frac(published_t1["trail3_AAA_d8_before"])
    assert t1.trail3_after[8] == frac(published_t1["trail3_AAA_d8_after"])
    assert t1.trail3_after[8] - t1.trail3_before[8] == frac(published_t1["trail3_AAA_d8_change"])
    with localcontext(WORKING):
        assert abs(frac(published_t1["trail3_AAA_d7_before"]).numerator / 1000) >= 0
    close_decimal(
        published_t1["trail3_AAA_d7_price_form_before"],
        _exp_minus_one(Fraction(1, 1000)),
    )
    close_decimal(
        published_t1["trail3_AAA_d8_price_form_before"],
        _exp_minus_one(Fraction(14, 1000)),
    )
    close_decimal(
        published_t1["trail3_AAA_d8_price_form_after"],
        _exp_minus_one(Fraction(24, 1000)),
    )

    published_t2 = values_of(document, "T2_delayed_funding_forecast")
    t2 = trap_module.delayed_funding_forecast(
        decisions=(
            published_t2["decision_d04"][:10],
            published_t2["decision_d05"][:10],
            published_t2["decision_d06"][:10],
        ),
        expected_publication=published_t2["forecast_expected_publication"],
        actual_publication=published_t2["forecast_actual_publication"],
    )
    assert (
        str(t2.eligible_before[published_t2["decision_d04"][:10]]).lower()
        == published_t2["eligible_d04_before_delay"]
    )
    assert (
        str(t2.eligible_after[published_t2["decision_d04"][:10]]).lower()
        == published_t2["eligible_d04_after_delay"]
    )
    assert (
        str(t2.eligible_after[published_t2["decision_d05"][:10]]).lower()
        == published_t2["eligible_d05_after_delay"]
    )
    assert (
        str(t2.eligible_after[published_t2["decision_d06"][:10]]).lower()
        == published_t2["eligible_d06_after_delay"]
    )
    assert (
        t2.first_decision_seeing_the_delayed_forecast + "T00:00:00.000Z"
        == published_t2["first_decision_seeing_the_delayed_forecast"]
    )
    assert t2.exclusion_reason == published_t2["exclusion_reason"]
    # The corrected fixture (SCHEMA section 10 item 4) declares both sets: the changed decisions are
    # the trap's own, and the earlier decisions -- the declared universe strictly before the first
    # change -- are the witnesses whose rows never move (design section 11 item 6, closed).
    assert [f"{decision}T00:00:00.000Z" for decision in t2.changed_decisions] == instant_cells(
        published_t2["changed_decisions"]
    )
    declared_universe = [published_t2[f"decision_d0{day}"][:10] for day in (3, 4, 5, 6)]
    assert [
        f"{decision}T00:00:00.000Z"
        for decision in declared_universe
        if decision < t2.changed_decisions[0]
    ] == instant_cells(published_t2["earlier_decisions_unchanged"])

    limits = load_limits(SPEC)
    rows = {row["trap"]: row for row in list_values(document, "T3_reject_traps", "rows")}
    assert (
        str(trap_module.negative_shift_refusal(limits=limits).code)
        == rows["T3a_negative_shift"]["code"]
    )
    assert (
        str(trap_module.centered_window_refusal(limits=limits).code)
        == rows["T3b_centered_window"]["code"]
    )
    scaler = trap_module.full_sample_scaler_refusal(limits=limits)
    assert str(scaler.code) == rows["T3c_full_sample_scaler"]["code"] == "SCALER_NOT_FOLD_SCOPED"
    assert str(scaler.refused_at) == rows["T3c_full_sample_scaler"]["stage"] == "limit_check"

    published_t4 = values_of(document, "T4_execution_delay_sensitivity")
    delay = trap_module.execution_delay_sensitivity(decision_day="2026-06-05")
    assert delay.primary_fill_instant == "2026-06-05T01:00:00.000Z"
    assert delay.sensitivity_fill_instant == "2026-06-05T02:00:00.000Z"
    assert str(delay.delay_increase_hours) == published_t4["delay_increase_hours"]
    assert delay.assert_smooth_decay is False
    assert published_t4["monotonicity_required"] == "false"
    close_decimal(
        published_t4["d5_signal_price"],
        gen.price_path(world.tape, 0)[4],
    )
    close_decimal(
        published_t4["d5_primary_fill_price"],
        gen.price_path(world.tape, 0)[4] * Decimal(1001) / Decimal(1000),
    )
    assert frac(published_t4["fill_price_difference"]) == 0


def _exp_minus_one(value: Fraction) -> Decimal:
    with localcontext(WORKING):
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
        return decimal.exp() - 1


# ------------------------------------------------------------------ 7. the synthetic holdout
def test_holdout_receipt_manifest_matches_the_fixture() -> None:
    """The sealed synthetic artefact and its receipt digest, rebuilt with C1's own builder."""
    document = load_yaml("05_holdout_receipt.yaml")
    artefact = document["sealed_artefact"]
    raw = (C5 / artefact["file_in_this_directory"]).read_bytes()
    assert str(len(raw)) == artefact["bytes"]
    assert hashlib.sha256(raw).hexdigest() == artefact["sha256"]
    rows = raw.decode("utf-8").rstrip("\n").split("\n")
    assert str(len(rows) - 1) == artefact["row_count"]
    manifest_block = document["receipt_manifest"]
    manifest = build_receipt_manifest(
        access_id=str(manifest_block["access_id"]),
        access_index=int(manifest_block["access_index"]),
        artefact_bytes=int(manifest_block["artefact_bytes"]),
        artefact_path=str(manifest_block["artefact_path"]),
        artefact_sha256=str(manifest_block["artefact_sha256"]),
        freeze_id=str(manifest_block["freeze_id"]),
        holdout_id=str(manifest_block["holdout_id"]),
        requested_at=str(manifest_block["requested_at"]),
        roles=tuple(manifest_block["roles"]),
        written_at=str(manifest_block["written_at"]),
        schema_version=int(manifest_block["schema_version"]),
    )
    assert manifest.canonical_json() == manifest_block["canonical_json"]
    assert str(len(manifest.canonical_json().encode())) == manifest_block["canonical_bytes"]
    assert manifest.sha256() == manifest_block["manifest_sha256"]
    assert manifest_block["artefact_sha256"] == artefact["sha256"]


def test_holdout_regions_and_the_zero_real_uses() -> None:
    """Every world's declared synthetic holdout region; the real holdout is never consumed."""
    document = load_yaml("05_holdout_receipt.yaml")
    regions = values_of(document, "world_holdout_regions")
    worlds = load_yaml("00_worlds.yaml")
    holds = values_of(worlds, "holds", "rows")
    for world_id, row in holds.items():
        if world_id in regions:
            if "none" in str(row["holdout_region"]):
                assert world_index(world_id).holdout_days is None
            else:
                assert world_index(world_id).holdout_days is not None
    scope = values_of(document, "zero_c_scope")
    assert scope["real_holdout_uses_in_0c"] == "0"
    assert scope["synthetic_holdout_uses_here"] == "1"
    assert scope["worlds_with_a_declared_holdout_region"] == "6"
    assert scope["worlds_with_a_materialised_sealed_artefact"] == "1"
    assert (
        values_of(load_yaml("00_worlds.yaml"), "holds", "real_holdout_uses_in_0c")[
            "real_holdout_uses_in_0c"
        ]
        == "0"
    )


# ------------------------------------------------------------------------- 8. the CSV tables
def test_ze_bars_daily_reproduces_the_fixture_exactly() -> None:
    """All 36 published daily bars, cell for cell (values, and the closed row count)."""
    header, published = read_csv("ze_bars_daily.csv")
    emitted = tables_as_dicts(zero_edge_world().tables(), "bars_daily")
    assert header == list(zero_edge_world().tables().header("bars_daily"))
    assert len(published) == len(emitted) == 36
    for row in published:
        matches = [candidate for candidate in emitted if candidate == row]
        assert matches, row
    for row in published:
        assert row["close"] == row["close"].strip()


def test_ze_funding_and_hourly_reproduce_every_published_row() -> None:
    """The funding window (24 rows) and the hourly window (16 rows) are exact subsets of the world.

    Both files are declared windows of a larger world (the world carries 96 funding rows and the
    hourly bars of its whole tape); every published row must be reproduced exactly and the world
    must be a superset (design section 11 item 2).
    """
    tables = zero_edge_world().tables()
    for name, table, expected_rows in (
        ("ze_funding.csv", "funding", 24),
        ("ze_bars_hourly.csv", "bars_hourly", 16),
    ):
        _, published = read_csv(name)
        emitted = tables_as_dicts(tables, table)
        assert len(published) == expected_rows
        assert len(emitted) >= expected_rows
        for row in published:
            assert any(candidate == row for candidate in emitted), row
    _, funding = read_csv("ze_funding.csv")
    assert all(row["rate"] == "0" for row in funding)
    assert all(row["funding_interval_hours"] == "8" for row in funding)
    _, hourly = read_csv("ze_bars_hourly.csv")
    for row in hourly:
        if row["kind"] == "fill_bar":
            assert row["open_time"].endswith("T01:00:00.000Z")
        if row["kind"] == "signal_price_bar":
            assert row["open_time"].endswith("T23:00:00.000Z")


def test_ze_universe_member_reproduces_the_fixture_exactly() -> None:
    """All 16 published membership rows: 3 eligible at every decision, DDD the gate probe."""
    _, published = read_csv("ze_universe_member.csv")
    emitted = tables_as_dicts(zero_edge_world().tables(), "universe_member")
    assert len(published) == len(emitted) == 16
    for row in published:
        assert any(candidate == row for candidate in emitted), row
    for decision in sorted({row["decision_time"] for row in published}):
        rows = [row for row in published if row["decision_time"] == decision]
        assert len(rows) == 4
        assert sum(1 for row in rows if row["eligible"] == "true") == 3
        probe = next(row for row in rows if row["instrument_id"].endswith("DDDUSDT"))
        assert probe["eligible"] == "false"
        assert probe["exclusion_reasons"] == "below_median_daily_quote_volume"


def test_price_rendering_is_twelve_significant_digits() -> None:
    """The CSV price rendering: 12 significant digits, not a fixed number of decimals."""
    world = zero_edge_world()
    prices = world.price_levels("CCC")
    assert render_12_significant(prices[1]) == "100.050012502"
    assert render_12_significant(Decimal(100)) == "100"
    assert render_12_significant(prices[4]) == "99.3024442933"
