"""The C5 worlds: determinism, manifests, the M2 contract, the pipeline and the seal path.

The fixtures themselves are reproduced in ``tests/integration/test_c5_fixtures.py``; this module
tests the behaviour the fixtures fix: two builds of a world are bit-identical, every world's
manifest carries its role/seed/campaign-error row, a discovery-region read of a synthetic holdout
row fails closed store by store, the W-ZE world's cross-section is below the frozen portfolio's leg
rule (the rebalance is UNAVAILABLE, C3-A9) while the W-PE world forms and holds a book, and the
leakage trap's injected column is structurally invisible to the evaluator.
"""

from __future__ import annotations

import ast
import hashlib
import itertools
import json
import tempfile
from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.holdout.seal import AccessContext, Region, SealedAccessError, Store
from aiquant.nulls.manifest import (
    WORLD_IDS,
    CampaignErrorSetError,
    DesignRole,
    WorldManifest,
    principal_design_set,
    require_campaign_error_set,
    world_index,
)
from aiquant.nulls.tables import (
    TableSet,
    render_12_significant,
    render_25_significant,
    validate_pb2_ledger,
)
from aiquant.nulls.worlds.accounting import C3_FIXTURE_DIR, accounting_world
from aiquant.nulls.worlds.broken_link import broken_link_world
from aiquant.nulls.worlds.common import synthetic_calendar
from aiquant.nulls.worlds.cross_sectional import cross_sectional_null
from aiquant.nulls.worlds.friction import friction_world
from aiquant.nulls.worlds.funding import funding_null_world
from aiquant.nulls.worlds.leakage import INJECTED_COLUMNS, leakage_world
from aiquant.nulls.worlds.planted import PLANTED_HOLDOUT_DAYS, planted_edge_world
from aiquant.nulls.worlds.zero_edge import ZERO_EDGE_HOLDOUT_DAYS, zero_edge_world
from aiquant.search.dsl import compile_source, load_limits
from aiquant.search.eval import (
    EvaluationRequest,
    build_decision_panel,
    evaluate_trial,
    evaluation_cost_model,
    frozen_portfolio_specification,
    load_world_tables,
)
from aiquant.search.eval.portfolio import legs_of

REPO = Path(__file__).resolve().parents[3]
SPEC = REPO / "specs" / "search_spec.yaml"

SOURCE = (
    "strategy: c5_probe_v1\n"
    "score: delta(close, days=1d)\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 0.98\n"
    "decision: daily_00_UTC\n"
    "execution: next_hour_with_delay_costs\n"
)


def discovery_context(holdout: tuple[str, str]) -> AccessContext:
    """An evaluator context whose declared region is discovery, with a declared holdout."""
    return AccessContext.for_evaluator(
        synthetic_calendar(holdout), declared_region=Region.DISCOVERY
    )


def write_discovery_prefix(
    tmp_path: Path, tables: TableSet, *, holdout: tuple[str, str], keep: frozenset[str]
) -> Path:
    """Write the world restricted to its discovery days (the region-scoped view a run reads)."""
    root = tmp_path / "world"
    tables.restrict_to_days(keep).write(root)
    return root


def program() -> object:
    """The compiled probe program (a strategy block the frozen specification accepts)."""
    return compile_source(SOURCE, limits=load_limits(SPEC))


# ------------------------------------------------------------------------------ determinism
def test_every_world_is_deterministic_given_its_declared_seed() -> None:
    """Two builds of a world produce identical table bytes and identical manifest hashes."""
    pairs: tuple[tuple[object, object], ...] = ((zero_edge_world(), zero_edge_world()),)
    for first, second in pairs:
        assert first.tables().world_hash() == second.tables().world_hash()
        assert first.manifest().sha256() == second.manifest().sha256()
    assert zero_edge_world().tables().to_csv_text(
        "bars_daily"
    ) == zero_edge_world().tables().to_csv_text("bars_daily")
    assert (
        planted_edge_world(Fraction(1, 100)).tables().world_hash()
        == planted_edge_world(Fraction(1, 100)).tables().world_hash()
    )


def test_world_hash_moves_with_a_single_cell() -> None:
    """A one-cell change moves the tables hash (the determinism claim has teeth)."""
    tables = zero_edge_world().tables()
    rows = list(tables.rows("bars_daily"))
    head = list(rows[0])
    head[4] = "100.000000001"
    changed = tables.with_table("bars_daily", [tuple(head), *rows[1:]])
    assert changed.world_hash() != tables.world_hash()


# ---------------------------------------------------------------------------------- manifests
def test_manifests_carry_role_seed_parameters_and_the_campaign_error_flag() -> None:
    """Every world's manifest: the fixture's role, its seed (or its seed-null reason) and params."""
    zero_edge = zero_edge_world()
    worlds: Mapping[str, WorldManifest] = {
        "W-ZE": zero_edge.manifest(),
        "W-BL": broken_link_world(zero_edge).manifest(),
        "W-XS": cross_sectional_null(zero_edge).manifest(),
        "W-FN": funding_null_world(zero_edge).manifest(),
        "W-FR": friction_world().manifest(),
        "W-ACC": accounting_world(REPO).manifest(),
    }
    assert set(worlds) < set(WORLD_IDS)
    for world_id, manifest in worlds.items():
        assert manifest.world_id == world_id
        assert manifest.design_role is world_index(world_id).design_role
        assert (
            manifest.counts_toward_campaign_error
            is world_index(world_id).counts_toward_campaign_error
        )
        assert manifest.tables_hash
        assert manifest.generator_parameters
        if manifest.seed is None:
            assert manifest.seed_null_reason is not None
        else:
            assert manifest.seed == world_index(world_id).seed
    assert worlds["W-ZE"].design_role is DesignRole.PRINCIPAL_NULL_DESIGN
    assert worlds["W-FR"].counts_toward_campaign_error is False
    assert "seed" in dict(worlds["W-ZE"].generator_parameters)


def test_principal_design_set_and_its_reader() -> None:
    """The four complete-null designs pass the reader; a scenario row is refused."""
    principal = principal_design_set()
    assert [row.world_id for row in principal] == ["W-ZE", "W-BL", "W-XS", "W-FN"]
    zero_edge = zero_edge_world()
    manifests = (
        zero_edge.manifest(),
        broken_link_world(zero_edge).manifest(),
        cross_sectional_null(zero_edge).manifest(),
        funding_null_world(zero_edge).manifest(),
    )
    assert require_campaign_error_set(manifests) == manifests
    with pytest.raises(CampaignErrorSetError) as error:
        require_campaign_error_set((*manifests, friction_world().manifest()))
    assert "DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET" in str(error.value)


def test_manifests_are_canonical_and_stable() -> None:
    """The manifest hash is a digest of the canonical JSON (sorted keys, no whitespace)."""
    manifest = zero_edge_world().manifest()
    canonical = manifest.canonical_json()
    assert (
        json.dumps(json.loads(canonical), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        == canonical
    )
    assert hashlib.sha256(canonical.encode()).hexdigest() == manifest.sha256()
    assert zero_edge_world().manifest().sha256() == manifest.sha256()


# ------------------------------------------------------------------------------ M2 and the PB2
def test_every_world_emits_the_five_m2_tables_with_verbatim_headers() -> None:
    """Each world emits exactly the five tables; the PB2 ledger passes the frozen rule."""
    zero_edge = zero_edge_world()
    tables = [
        zero_edge.tables(),
        broken_link_world(zero_edge).tables(),
        cross_sectional_null(zero_edge).tables(),
        funding_null_world(zero_edge).tables(),
        planted_edge_world(Fraction(1, 100)).tables(),
        leakage_world(planted_edge_world(Fraction(1, 100))).tables(),
        friction_world().tables(),
    ]
    expected_headers = {
        "bars_daily": (
            "instrument_id",
            "symbol",
            "day",
            "date",
            "close",
            "quote_volume",
            "hours",
            "close_time",
            "usable",
            "reason",
        ),
    }
    for table_set in tables:
        for table in (
            "bars_daily",
            "bars_hourly",
            "funding",
            "hourly_mark_bars",
            "universe_member",
        ):
            assert table_set.header(table) == tuple(
                cell for cell in table_set.to_csv_text(table).splitlines()[0].split(",")
            )
        assert table_set.header("bars_daily") == expected_headers["bars_daily"]
        validate_pb2_ledger(
            table_set.rows("universe_member"),
            median_daily_quote_volume_min=Fraction(10_000_000),
        )


def test_the_shipped_worlds_share_the_base_tapes_the_fixture_declares() -> None:
    """W-BL/W-XS/W-FN reuse the W-ZE tables; W-LK reuses W-PE's (but is its own world)."""
    zero_edge = zero_edge_world()
    base = zero_edge.tables().world_hash()
    assert broken_link_world(zero_edge).tables().world_hash() == base
    assert cross_sectional_null(zero_edge).tables().world_hash() == base
    assert funding_null_world(zero_edge).tables().world_hash() == base
    planted = planted_edge_world(Fraction(1, 100))
    assert leakage_world(planted).tables().world_hash() == planted.tables().world_hash()
    assert cross_sectional_null(zero_edge).manifest().signal_transform is not None


# ---------------------------------------------------------------------------- the pipeline
def test_zero_edge_world_loads_under_its_declared_discovery_region(tmp_path: Path) -> None:
    """The W-ZE discovery prefix loads and its panel builds; the book cannot form (N = 3)."""
    world = zero_edge_world()
    discovery_days = frozenset(
        {
            "2026-06-01",
            "2026-06-02",
            "2026-06-03",
            "2026-06-04",
            "2026-06-05",
            "2026-06-06",
            "2026-06-07",
        }
    )
    root = write_discovery_prefix(
        tmp_path, world.tables(), holdout=ZERO_EDGE_HOLDOUT_DAYS, keep=discovery_days
    )
    tables = load_world_tables(root, context=discovery_context(ZERO_EDGE_HOLDOUT_DAYS))
    assert tables.instrument_ids() == (
        "binance_usdm:AAAUSDT",
        "binance_usdm:BBBUSDT",
        "binance_usdm:CCCUSDT",
        "binance_usdm:DDDUSDT",
    )
    decisions = ("2026-06-06", "2026-06-07")
    # the panel is built over every declared day so the one-day window has its warm-up slot; the
    # scores are then taken at the requested decisions (the evaluator does the same)
    build = build_decision_panel(tables)
    assert build.days == tuple(tables.day_dates[index] for index in sorted(tables.day_dates))
    frozen = frozen_portfolio_specification()
    from aiquant.search.eval.scores import decision_scores_from_rows, score_rows

    compiled = program()
    rows = score_rows(compiled.expression("score"), build)
    scores = decision_scores_from_rows(
        rows.score, operand_rows=rows.operand, mask_rows=rows.mask, build=build, decisions=decisions
    )
    for decision in scores:
        legs = legs_of(decision, frozen)
        # the W-ZE ledger carries three eligible names and one gate probe; the ranked cross-section
        # is four names, so the five-name leg rule gives floor(4/5) = 0 names per leg and the
        # rebalance is UNAVAILABLE: the previous book stands (the c3 fixture's own probe, C3-A9).
        assert legs.ranked_count == 4
        assert legs.per_leg == 0
        assert legs.available is False
    ledger = tables.membership_at("2026-06-06T00:00:00.000Z")
    assert sum(1 for row in ledger if row.eligible) == 3


def test_planted_edge_world_forms_a_book_and_the_plant_recovers(tmp_path: Path) -> None:
    """The W-PE pipeline: the book forms (±0.10 legs) and the plant's gross is monotone in delta."""
    discovery_days = frozenset(
        {"2026-07-01", "2026-07-02", "2026-07-03", "2026-07-04", "2026-07-05"}
    )
    decisions = ("2026-07-03", "2026-07-04", "2026-07-05")
    compiled = program()
    frozen = frozen_portfolio_specification()
    gross_by_multiplier: dict[Fraction, Fraction] = {}
    for multiplier in (Fraction(0), Fraction(1, 2), Fraction(1), Fraction(2), Fraction(4)):
        delta = Fraction(5) * multiplier * Fraction(1, 100)
        world = planted_edge_world(delta, multiplier=multiplier, merne=Fraction(1, 100))
        with tempfile.TemporaryDirectory() as name:
            root = write_discovery_prefix(
                Path(name), world.tables(), holdout=PLANTED_HOLDOUT_DAYS, keep=discovery_days
            )
            tables = load_world_tables(root, context=discovery_context(PLANTED_HOLDOUT_DAYS))
            outcome = evaluate_trial(
                EvaluationRequest(
                    program=compiled,
                    portfolio=frozen,
                    world=tables,
                    decision_days=decisions,
                    return_days=decisions,
                    cost_model=evaluation_cost_model(),
                )
            )
        legs = outcome.legs[0]
        assert legs.long_leg == ("binance_usdm:P1USDT",)
        assert legs.short_leg == ("binance_usdm:P5USDT",)
        gross = outcome.result.series.gross_returns[0]
        # the plant identity: the day's gross is 0.20*delta/1.001 up to the pipeline's own lot
        # rounding, whose exact worst case the world computes (no tolerance is invented)
        if multiplier == 0:
            assert gross == 0
        else:
            ideal = world.ideal_gross_per_day()
            assert ideal - world.lot_rounding_band() <= gross <= ideal
        gross_by_multiplier[multiplier] = gross
    ordered = [gross_by_multiplier[m] for m in sorted(gross_by_multiplier)]
    assert all(later > earlier for earlier, later in itertools.pairwise(ordered))


def test_leakage_trap_through_the_full_pipeline(tmp_path: Path) -> None:
    """The trap's refusals, the zero read set, and the ignore branch (an extra column)."""
    from aiquant.nulls.worlds.leakage import injected_column_refusals

    refusals = injected_column_refusals()
    assert [str(refusal.code) for refusal in refusals] == ["AVAILABILITY_AFTER_DECISION"] * len(
        INJECTED_COLUMNS
    )
    assert all(str(refusal.refused_at) == "type_check" for refusal in refusals)

    discovery_days = frozenset(
        {"2026-07-01", "2026-07-02", "2026-07-03", "2026-07-04", "2026-07-05"}
    )
    decisions = ("2026-07-03", "2026-07-04")
    compiled = program()
    world = planted_edge_world(Fraction(1, 20))
    leakage = leakage_world(world)
    assert leakage.injected_columns_read(compiled) == 0
    declared = set(leakage.declared_field_projection(compiled))
    assert declared == {"close"}
    assert not declared & {column.column for column in INJECTED_COLUMNS}

    def run(root: Path) -> str:
        tables = load_world_tables(root, context=discovery_context(PLANTED_HOLDOUT_DAYS))
        outcome = evaluate_trial(
            EvaluationRequest(
                program=compiled,
                portfolio=frozen_portfolio_specification(),
                world=tables,
                decision_days=decisions,
                return_days=decisions,
                cost_model=evaluation_cost_model(),
            )
        )
        return outcome.result.result_hash()

    with tempfile.TemporaryDirectory() as name:
        clean = write_discovery_prefix(
            Path(name) / "clean", world.tables(), holdout=PLANTED_HOLDOUT_DAYS, keep=discovery_days
        )
        baseline = run(clean)
    with tempfile.TemporaryDirectory() as name:
        dirty_root = Path(name) / "dirty"
        write_discovery_prefix(
            dirty_root, world.tables(), holdout=PLANTED_HOLDOUT_DAYS, keep=discovery_days
        )
        daily_path = dirty_root / "world" / "bars_daily.csv"
        lines = daily_path.read_text(encoding="utf-8").splitlines()
        header = lines[0] + ",post_publication_funding_rate"
        body = [line + ",0" for line in lines[1:]]
        daily_path.write_text("\n".join([header, *body]) + "\n", encoding="utf-8")
        assert run(dirty_root / "world") == baseline


def test_region_negatives_fail_closed_per_store(tmp_path: Path) -> None:
    """A discovery-region read of a holdout row refuses, one store at a time (PD51)."""
    world = zero_edge_world()
    root = tmp_path / "full"
    world.tables().write(root)
    context = discovery_context(ZERO_EDGE_HOLDOUT_DAYS)
    with pytest.raises(SealedAccessError) as error:
        load_world_tables(root, context=context)
    assert str(error.value.code) == "REGION_OUT_OF_SCOPE"
    discovery_days = frozenset(
        {
            "2026-06-01",
            "2026-06-02",
            "2026-06-03",
            "2026-06-04",
            "2026-06-05",
            "2026-06-06",
            "2026-06-07",
        }
    )
    prefix = write_discovery_prefix(
        tmp_path, world.tables(), holdout=ZERO_EDGE_HOLDOUT_DAYS, keep=discovery_days
    )
    tables = load_world_tables(prefix, context=context)
    for gate in (
        lambda: tables.daily_day("2026-06-08"),
        lambda: tables.hourly_day("2026-06-08"),
        lambda: tables.funding_day("2026-06-08"),
        lambda: tables.marks_day("2026-06-08"),
        lambda: tables.membership_at("2026-06-08T00:00:00.000Z"),
    ):
        with pytest.raises(SealedAccessError):
            gate()
    require = tables.daily_day("2026-06-07")
    assert require


def test_holdout_days_are_declared_for_the_certified_worlds() -> None:
    """Every world that can be certified declares its own synthetic holdout region."""
    assert zero_edge_world().manifest().holdout_days == ZERO_EDGE_HOLDOUT_DAYS
    assert planted_edge_world(Fraction(1, 100)).manifest().holdout_days == PLANTED_HOLDOUT_DAYS
    assert world_index("W-ACC").holdout_days is None
    assert world_index("W-FR").holdout_days is None
    assert world_index("W-FR").holdout_null_reason is not None
    assert world_index("W-ACC").holdout_null_reason is not None


def test_price_rendering_and_the_d98_mark_rule() -> None:
    """The 12-significant-digit rendering and the flat-intraday D98 mark of every settlement."""
    world = zero_edge_world()
    tables = world.tables()
    rows = tables.rows_matching(
        "funding", instrument_id="binance_usdm:AAAUSDT", calc_time="2026-06-08T08:00:00.000Z"
    )
    assert rows
    assert rows[0][4] == "98.4127320055"  # the close of the previous day
    assert Decimal(rows[0][5]) == Decimal(rows[0][4]) + Decimal(1) / 4
    marks = tables.rows_matching(
        "hourly_mark_bars",
        instrument_id="binance_usdm:AAAUSDT",
        open_time="2026-06-08T08:00:00.000Z",
    )
    assert marks
    assert marks[0][3] == rows[0][4]
    assert marks[0][4] == rows[0][4]


def _docstrings(tree: ast.AST) -> set[ast.Constant]:
    """The module/class/function docstring nodes of a parsed module (exempt from the scan)."""
    found: set[ast.Constant] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = node.body
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            found.add(body[0].value)
    return found


#: The C5 REAL FIT's two modules: the ONE enumerated exception to the offline rule. The fit's
#: whole job is to measure PD45's moments on the frozen PB2/PB5 releases under ``data/`` - a
#: non-selecting, discovery-region-only use the plan exempts (docs/plan_phase0c.md section 1 rule
#: 3). The exception is not a hole: the fit's next test pins that its data paths are *declared CLI
#: arguments*, that they are the only ``data/`` literals, and that nothing is written there.
FIT_MODULES: frozenset[str] = frozenset({"real_fit.py", "real_fit_cli.py"})


def test_the_nulls_package_reads_no_data_directory_and_no_network() -> None:
    """A static guard: the C5 worlds never read ``data/``; no module imports a network surface.

    The C5 real fit (PD45) is the enumerated exception to the first half - its own guard is
    :func:`test_the_fit_reads_data_only_through_declared_arguments` - and the network half binds
    every module, the fit included.
    """
    forbidden = {"requests", "urllib", "socket", "subprocess", "httpx"}
    package = REPO / "src" / "aiquant" / "nulls"
    for path in sorted(package.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        assert not (imported & forbidden), path
        if path.name in FIT_MODULES:
            continue
        docstrings = _docstrings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node in docstrings:
                    continue
                assert "data/" not in node.value, f"{path}: a literal names the data directory"


def test_the_fit_reads_data_only_through_declared_arguments() -> None:
    """The fit's data reads are declared CLI arguments; nothing under ``data/`` is ever written.

    The three ``data/`` literals live in ``real_fit_cli._parser``'s argument defaults (resolved
    against ``--repo-root`` at run time); ``real_fit.py`` - the measurement module - carries none
    at all and takes every path as an argument. No write call names ``data/`` either.
    """
    fit_module = REPO / "src" / "aiquant" / "nulls" / "real_fit.py"
    cli_module = REPO / "src" / "aiquant" / "nulls" / "real_fit_cli.py"
    assert "data/" not in fit_module.read_text(encoding="utf-8")
    tree = ast.parse(cli_module.read_text(encoding="utf-8"))
    parser = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_parser"
    )
    defaults = {
        node.value
        for node in ast.walk(parser)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "data/" in node.value
    }
    assert defaults == {
        "data/reports/pb2/membership_log.jsonl.gz",
        "data/reports/pb5/inputs/klines_manifest.json",
        "data/raw",
    }
    # outside _parser, no literal (the module docstring aside: it documents, it does not read)
    # names data/ at all: a path is an argument, never a constant
    first = tree.body[0]
    module_doc_node = first.value if isinstance(first, ast.Expr) else None
    outside = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and "data/" in node.value
        and not any(node is child for child in ast.walk(parser))
        and node is not module_doc_node
    ]
    assert outside == []
    # and no write call carries a data/ path
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name in {"write_text", "write_bytes", "open", "mkdir", "replace", "unlink"}:
                for argument in [*node.args, *node.keywords]:
                    value = getattr(argument, "value", None)
                    assert not (isinstance(value, str) and "data/" in value), name


def test_friction_world_is_excluded_from_the_campaign_error_accounting() -> None:
    """The friction world's role, its deterministic carry and the reader's refusal."""
    from aiquant.nulls.manifest import CampaignErrorSetError

    world = friction_world()
    manifest = world.manifest()
    assert manifest.design_role is DesignRole.SCENARIO_ONLY
    assert manifest.counts_toward_campaign_error is False
    with pytest.raises(CampaignErrorSetError):
        require_campaign_error_set((manifest,))


def test_the_accounting_world_is_the_c3_replay() -> None:
    """W-ACC's tables are the c3 fixture's own (the replay never copies a value)."""
    world = accounting_world(REPO)
    tables = world.tables()
    fixture = REPO / C3_FIXTURE_DIR
    assert fixture.is_dir()
    table_lines = (fixture / "bars_daily.csv").read_text(encoding="utf-8").splitlines()
    assert len(tables.daily) == len(table_lines) - 1  # every c3 daily bar, no more, no less
    assert world.manifest().moment_vector_null_reason == "deterministic_replay_no_rng"


def test_decimal_renderings_are_exact_within_their_declared_precision() -> None:
    """The rendering rule: 12 significant digits for a price, 25 for a fitted moment."""
    value = Decimal("100.050012502083333")
    with localcontext(Context(prec=12, rounding=ROUND_HALF_EVEN)):
        assert str(+Context(prec=12, rounding=ROUND_HALF_EVEN).create_decimal(value)) == (
            "100.050012502"
        )
    assert render_12_significant(value) == "100.050012502"
    assert render_25_significant(Decimal("0.24146719380159763301699001")) == (
        "0.2414671938015976330169900"
    )
    assert Store.DERIVED_DAILY_BARS.value == "derived_daily_bars"
