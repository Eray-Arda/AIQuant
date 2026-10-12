"""crypto_spec v3 (FROZEN_v3): format rules, the [G p.35] values verbatim, freeze discipline."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from aiquant.crypto.spec import (
    DEFAULT_SPEC_PATH,
    FROZEN_STATUS,
    CryptoSpecError,
    CryptoSpecNotFrozenError,
    canonical_json,
    iter_parameters,
    load_crypto_spec,
    load_frozen_crypto_spec,
    parse_crypto_spec,
    require_frozen,
    spec_hash,
)

REPO = Path(__file__).resolve().parents[3]
SPEC = REPO / DEFAULT_SPEC_PATH

#: Every section the loader requires, each with one valid leaf.
_MINIMAL_SECTIONS = (
    "metadata",
    "venue",
    "acquisition",
    "bars",
    "decision",
    "eligibility",
    "accounting",
    "costs",
    "capacity",
    "risk",
    "baselines",
    "comparators",
    "report",
    "records",
    "labels",
    "tolerance",
    "gates",
    "missing_data",
    "dates",
)
_MINIMAL_LEAF = '{a: {value: 1, source: "[G p.13]"}}'
MINIMAL = "".join(f"{section}: {_MINIMAL_LEAF}\n" for section in _MINIMAL_SECTIONS) + (
    "unresolved: {a: {unresolved: true, source: PD1, note: n}}\n"
)


def test_the_real_spec_loads_and_every_leaf_has_a_source() -> None:
    spec = load_crypto_spec(SPEC)
    leaves = list(iter_parameters(spec.tree))
    assert len(leaves) > 200
    for path, node in leaves:
        assert isinstance(node["source"], str), path
        assert node["source"].strip(), path
        assert re.search(r"\[G p\.\d+|\bPD\d+\b|\bD\d+\b|\bE\d+\b", node["source"]), path
        # a parameter always carries a value; an unresolved item never does
        assert ("value" in node) != ("unresolved" in node), path


def test_the_guide_values_are_carried_verbatim() -> None:
    """[G p.35] crypto block, unchanged; see docs/traceability.md H36-H46."""
    spec = load_crypto_spec(SPEC)
    assert spec.value("venue.venue_adapter") == "binance_usdm_linear"
    assert spec.value("acquisition.source_bars") == "1h"
    assert spec.value("decision.decision") == "daily_00_UTC"
    assert spec.value("eligibility.max_contracts") == 50
    assert spec.value("eligibility.min_observed_days") == 90
    assert spec.value("eligibility.liquidity_window_days") == 30
    assert spec.value("eligibility.median_daily_quote_volume_min") == 10000000
    assert spec.value("risk.gross_exposure_max") == "1.0"
    assert spec.value("risk.instrument_weight_max") == "0.10"
    assert spec.value("capacity.hourly_volume_participation_max") == "0.001"
    assert spec.value("acquisition.funding") == "actual_settlement_events"
    # [G p.14] and [G pp.16-19] numbers the baselines and the ledger need
    assert spec.value("eligibility.min_qualifying_contracts") == 20
    assert spec.value("baselines.trend_lookback_days") == 90
    assert spec.value("baselines.xsmom_lookback_days") == 30
    assert spec.value("baselines.xsmom_min_instruments_per_leg") == 4
    assert spec.value("capacity.impact_scenario_coefficients_Y") == ["0.5", "1", "2"]
    assert spec.value("tolerance.small_fixture_cash_abs_usd") == "0.01"
    assert spec.value("risk.trend_volatility_target_annualized") == "0.10"
    assert spec.value("baselines.baseline_annualization") == (
        "arithmetic_annual_mean_is_daily_mean_times_365_in_crypto"
    )
    assert spec.value("accounting.event_order").startswith("observe_available_data_settle_due")


def test_the_pd_defaults_carry_their_frozen_label() -> None:
    spec = load_crypto_spec(SPEC)
    label = (
        "frozen by the controller 2026-10-11, user review pending; docs/plan_phase0b.md section 5"
    )
    pd_paths = [p for p, node in iter_parameters(spec.tree) if "PD" in node["source"]]
    assert len(pd_paths) >= 25  # PD1-PD29 are all carried
    for path, node in iter_parameters(spec.tree):
        if re.search(r"\bPD\d+\b", node["source"]):
            assert label in node["source"], path
    # the values the later work packages consume
    assert spec.value("risk.target_gross_exposure_max") == "0.98"
    assert spec.value("risk.starting_equity_usd") == 100000
    assert spec.value("risk.cash_buffer_fraction") == "0.02"
    assert spec.value("baselines.carry_condition_window_hours") == 168
    assert spec.value("accounting.baseline_fill_instant").startswith("open_of_the_first_hourly_bar")
    assert spec.value("tolerance.parity_total_cap_bp_of_mean_equity") == 1
    assert spec.value("costs.cost_scenario_label") == "declared conservative cost scenario"
    assert spec.value("eligibility.instrument_id_scheme") == "binance_usdm:<SYMBOL>"
    assert spec.value("eligibility.coverage_missing_reason") == "mark_or_funding_coverage_missing"


def test_unresolved_items_have_no_value() -> None:
    spec = load_crypto_spec(SPEC)
    unresolved = {p for p, node in iter_parameters(spec.tree) if "unresolved" in node}
    assert "dates.sample_start_utc" not in unresolved  # [G p.35]: FILLED by the D105 freeze
    assert spec.value("dates.sample_start_utc") == "2020-01-01T00:00:00.000Z"
    assert spec.value("dates.sample_end_utc") == "2026-09-30T23:59:59.999Z"
    assert "unresolved.exact_ltw_replication" in unresolved  # E4
    assert "unresolved.fine_grained_execution_replay" in unresolved  # E5
    for path in unresolved:
        with pytest.raises(KeyError):
            spec.value(path)


def test_a_missing_parameter_path_raises() -> None:
    spec = load_crypto_spec(SPEC)
    with pytest.raises(KeyError):
        spec.value("eligibility.no_such_parameter")
    with pytest.raises(KeyError):
        spec.value("eligibility")  # a section is not a parameter
    with pytest.raises(KeyError):
        spec.value("no_such_section.value")


def test_hash_is_stable_and_independent_of_presentation() -> None:
    first = load_crypto_spec(SPEC)
    second = load_crypto_spec(SPEC)
    assert first.sha256 == second.sha256
    assert first.sha256 == hashlib.sha256(canonical_json(first.tree).encode("ascii")).hexdigest()
    assert re.fullmatch(r"[0-9a-f]{64}", first.sha256)
    text = SPEC.read_text(encoding="utf-8")
    # comments, CRLF line endings and trailing blank lines do not change the hash
    noisy = "# another comment\n" + text.replace("\n", "\r\n") + "\n\n# tail\n"
    assert parse_crypto_spec(noisy).sha256 == first.sha256


def test_hash_does_not_depend_on_key_order_or_quoting() -> None:
    a = parse_crypto_spec(MINIMAL)
    reordered = MINIMAL.replace(
        'metadata: {a: {value: 1, source: "[G p.13]"}}',
        'metadata: {a: {source: "[G p.13]", value: 1}}',
    ).replace("source: PD1", 'source: "PD1"')
    assert reordered != MINIMAL
    assert parse_crypto_spec(reordered).sha256 == a.sha256
    assert spec_hash(a.tree) == a.sha256


def test_a_value_change_changes_the_hash() -> None:
    text = SPEC.read_text(encoding="utf-8")
    changed = text.replace("  max_contracts:\n    value: 50", "  max_contracts:\n    value: 51")
    assert changed != text
    assert parse_crypto_spec(changed).sha256 != load_crypto_spec(SPEC).sha256


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda t: t.replace("value: 1,", "value: 1.5,"), "float"),
        (
            lambda t: t.replace('{value: 1, source: "[G p.13]"}', "{value: [1.5], source: PD1}"),
            "float",
        ),
        (lambda t: t.replace('{value: 1, source: "[G p.13]"}', "7"), "bare"),
        (lambda t: t.replace('{value: 1, source: "[G p.13]"}', "{value: 1}"), "source"),
        (lambda t: t.replace('source: "[G p.13]"}', 'source: "my own idea"}'), "cite"),
        (lambda t: t.replace('{value: 1, source: "[G p.13]"}', "{value: 1, source: X1}"), "cite"),
        (
            lambda t: t.replace(
                '{value: 1, source: "[G p.13]"}', "{value: 1, source: PD1, extra: 1}"
            ),
            "unexpected",
        ),
        (
            lambda t: t.replace("unresolved: true, source: PD1", "unresolved: false, source: PD1"),
            "true",
        ),
        (
            lambda t: t.replace(
                "unresolved: true, source: PD1", "unresolved: true, value: 1, source: PD1"
            ),
            "unexpected",
        ),
        (lambda t: t.replace("unresolved: {a:", "unknown_section: {a:"), "missing sections"),
        (lambda t: t + "\nextra_section: {a: {value: 1, source: PD1}}\n", "unknown sections"),
        (
            lambda t: t.replace(
                f"eligibility: {_MINIMAL_LEAF}", "eligibility: {a: {value: 1, source: PD1}, a: 2}"
            ),
            "duplicate",
        ),
        (lambda t: t.replace('costs: {a: {value: 1, source: "[G p.13]"}}', "costs: {}"), "empty"),
        (lambda t: "- a\n- b\n", "mapping"),
        (lambda t: "a: [unclosed", "YAML"),
    ],
)
def test_format_violations_are_rejected(edit, message: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(CryptoSpecError, match=message):
        parse_crypto_spec(edit(MINIMAL))


def test_minimal_document_is_valid() -> None:
    assert parse_crypto_spec(MINIMAL).value("metadata.a") == 1


# --------------------------------------------------------------- the freeze discipline (v3)
def test_the_real_spec_is_frozen_v3_and_v2_is_refused(tmp_path: Path) -> None:
    spec = load_frozen_crypto_spec(SPEC)
    assert spec.value("metadata.status") == FROZEN_STATUS == "FROZEN_v3"
    assert spec.value("metadata.spec_version") == 3
    assert spec.value("metadata.changes_need_new_version") is True
    assert "frozen after PB1's coverage audit" in spec.value("metadata.freeze_rule")
    # the v2 reason is written into the spec (the TRADIFI_PERPETUAL classification)
    assert "TRADIFI_PERPETUAL" in str(spec.value("metadata.version_2_change_reason"))
    # the v3 reason is written into the spec too (the records-section addendum, E7)
    assert "records" in str(spec.value("metadata.version_3_change_reason"))
    assert spec.value("records.manifest_form")[0] == "spec_path"
    assert "FROZEN_v2" in str(spec.value("records.manifest_prior_version_provenance"))
    assert require_frozen(spec) is spec
    # a v2 copy (the prior frozen status) is refused
    text = SPEC.read_text(encoding="utf-8")
    edited = text.replace('value: "FROZEN_v3"', 'value: "FROZEN_v2"', 1)
    assert edited != text
    path = tmp_path / "v2.yaml"
    path.write_text(edited, encoding="utf-8")
    with pytest.raises(CryptoSpecNotFrozenError, match="FROZEN_v3"):
        load_frozen_crypto_spec(path)


def frozen_spec(tmp_path: Path, status: str | None) -> Path:
    """A COPY of the real spec with its status replaced (None renames the key away)."""
    text = SPEC.read_text(encoding="utf-8")
    if status is None:
        edited = text.replace("  status:\n", "  status_renamed:\n")
    else:
        edited = text.replace('value: "FROZEN_v3"', f"value: {status}")
    assert edited != text
    path = tmp_path / "frozen.yaml"
    path.write_text(edited, encoding="utf-8")
    return path


def test_a_status_flip_changes_the_hash(tmp_path: Path) -> None:
    path = frozen_spec(tmp_path, '"DRAFT_v1"')
    with pytest.raises(CryptoSpecNotFrozenError, match="FROZEN_v3"):
        load_frozen_crypto_spec(path)
    # flipping only the status changes the hash: the status is part of the canonical tree
    assert load_crypto_spec(path).sha256 != load_crypto_spec(SPEC).sha256


@pytest.mark.parametrize(
    "status",
    ['"FROZEN_v1"', '"frozen_v2"', '"DRAFT_v2"', "1", "true"],
)
def test_a_status_that_is_not_frozen_v3_is_refused(tmp_path: Path, status: str) -> None:
    path = frozen_spec(tmp_path, status)
    assert load_crypto_spec(path).sha256  # an unfrozen copy still loads
    with pytest.raises(CryptoSpecNotFrozenError, match="FROZEN_v3"):
        load_frozen_crypto_spec(path)


def test_a_spec_without_a_status_is_refused(tmp_path: Path) -> None:
    path = frozen_spec(tmp_path, None)
    with pytest.raises(CryptoSpecNotFrozenError, match="missing"):
        load_frozen_crypto_spec(path)


def test_not_frozen_error_is_a_crypto_spec_error() -> None:
    assert issubclass(CryptoSpecNotFrozenError, CryptoSpecError)
