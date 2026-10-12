"""C0b MERNE: the discovery-region drag, the full-sample refusal and every typed refusal.

Covers ``specs/c0b_design.md`` §3/§5 C0b-5..C0b-9 against synthetic PB5 reports shaped exactly
like ``aiquant.crypto.baselines.report.write_report``'s output (the writers' schema), because the
frozen ``reports/pb5/baselines.json`` does not exist before C0b's phase 2 — and phase 1 must never
invent its numbers.
"""

from __future__ import annotations

import inspect
from datetime import date
from fractions import Fraction
from pathlib import Path

import pytest
from c0b_support import (
    SYNTH_COSTS,
    SYNTH_DAYS,
    SYNTH_FUNDING,
    SYNTH_NET,
    SYNTH_NO_COST,
    encoded_item,
    freeze_document,
    opaque_text_item,
    synth_report_document,
    write_json,
    write_report_and_freeze,
)

from aiquant.search.merne import (
    ITEM_KINDS,
    MerneError,
    MerneRefusal,
    compute_merne,
    decimal_text,
    discovery_region_drag,
    fraction_text,
    read_freeze,
    read_report,
    xsmom_daily_series,
)

#: The synthetic drag is 0.001 on the first three days (the discovery window) and 0.01 on the
#: last two, so a full-sample average (0.0043) can never masquerade as the discovery value.
DISCOVERY_FIRST = date(2020, 1, 1)
DISCOVERY_LAST = date(2020, 1, 3)


def _refusal_code(exc_info: pytest.ExceptionInfo[MerneError]) -> MerneRefusal:
    return exc_info.value.code


def _measure(tmp_path: Path, **overrides: object) -> object:
    report, freeze = write_report_and_freeze(tmp_path, **overrides)  # type: ignore[arg-type]
    return compute_merne(
        report_path=report,
        freeze_path=freeze,
        discovery_first_day=DISCOVERY_FIRST,
        discovery_last_day=DISCOVERY_LAST,
    )


def _report_with_item(
    tmp_path: Path, item: object, *, series: str = "funding", index: int = 4
) -> Path:
    """A report whose ``series`` carries ``item`` at ``index`` (the rest left as declared)."""
    document = synth_report_document()
    record = document["baselines"]["xsmom"]
    items = list(record[series])
    items[index] = item
    record[series] = items
    return write_json(tmp_path / "baselines.json", document)


def _refusal_for_item(
    tmp_path: Path, item: object, *, series: str = "funding", index: int = 4
) -> pytest.ExceptionInfo[MerneError]:
    path = _report_with_item(tmp_path, item, series=series, index=index)
    with pytest.raises(MerneError) as exc_info:
        xsmom_daily_series(read_report(path))
    return exc_info


# -------------------------------------------------------------------------------- the happy path
def test_the_discovery_region_drag_and_merne_are_exact(tmp_path: Path) -> None:
    measurement = _measure(tmp_path)
    drag = measurement.drag  # type: ignore[attr-defined]
    assert drag.days_covered == 3
    assert (drag.first_day, drag.last_day) == (DISCOVERY_FIRST, DISCOVERY_LAST)
    assert drag.drag_daily == Fraction(1, 1000)
    # the decomposition: mean(funding/denominator) and mean(costs/denominator) over the 3 days
    assert drag.funding_daily == Fraction(10 - 20 + 30, 100000 * 3)
    assert drag.trading_cost_daily == Fraction(90 + 180 + 0, 100000 * 3)
    assert measurement.merne_value == Fraction(1, 500)  # type: ignore[attr-defined]
    assert measurement.fills() == {  # type: ignore[attr-defined]
        "merne.measured_daily_cost_drag": "1/1000",
        "merne.merne_value": "1/500",
    }
    assert measurement.calendar_source == "eligible_count_keys"  # type: ignore[attr-defined]
    assert measurement.report_sha256 != measurement.freeze_sha256  # type: ignore[attr-defined]


def test_the_measurement_is_deterministic(tmp_path: Path) -> None:
    first = _measure(tmp_path)
    second = _measure(tmp_path)
    assert first.as_mapping() == second.as_mapping()  # type: ignore[attr-defined]
    assert first.fills() == second.fills()  # type: ignore[attr-defined]


def test_a_continent_header_span_resolves_the_calendar(tmp_path: Path) -> None:
    measurement = _measure(tmp_path, eligible_count={})
    assert measurement.calendar_source == "header_contiguous_span"  # type: ignore[attr-defined]
    assert measurement.drag.days_covered == 3  # type: ignore[attr-defined]


# ------------------------------------------------------------------- the full-sample refusals
def test_the_region_restriction_is_not_a_full_sample_average(tmp_path: Path) -> None:
    """A drag over the whole synthetic series would be 0.0046; the locked window must give 0.001."""
    measurement = _measure(tmp_path)
    full_sample = sum(
        (
            Fraction(no_cost) - Fraction(net)
            for no_cost, net in zip(SYNTH_NO_COST, SYNTH_NET, strict=True)
        ),
        Fraction(0),
    ) / len(SYNTH_NET)
    assert full_sample == Fraction(23, 5000)
    assert measurement.drag.drag_daily == Fraction(1, 1000)  # type: ignore[attr-defined]
    assert measurement.drag.drag_daily != full_sample  # type: ignore[attr-defined]


def test_an_unverifiable_calendar_refuses_never_full_sample(tmp_path: Path) -> None:
    """No date index at all: the drag is refused, not computed over every series entry."""
    with pytest.raises(MerneError) as exc_info:
        _measure(
            tmp_path,
            eligible_count={},
            header={"sample_dates": "2020-01-01 .. 2020-01-04", "decision_days": 5},
        )
    assert _refusal_code(exc_info) is MerneRefusal.CALENDAR_UNVERIFIABLE
    assert "never computed over the full sample" in str(exc_info.value)


def test_two_disagreeing_calendars_refuse(tmp_path: Path) -> None:
    """Both routes are available — a five-day span each — but they name different days."""
    with pytest.raises(MerneError) as exc_info:
        _measure(
            tmp_path,
            header={"sample_dates": "2020-02-01 .. 2020-02-05", "decision_days": 5},
        )
    assert _refusal_code(exc_info) is MerneRefusal.CALENDAR_UNVERIFIABLE


def test_there_is_no_full_sample_mode() -> None:
    """The drag's only signature takes the locked window: no flag can broaden it."""
    parameters = list(inspect.signature(discovery_region_drag).parameters)
    assert parameters == ["series", "discovery_first_day", "discovery_last_day"]
    compute_parameters = list(inspect.signature(compute_merne).parameters)
    assert compute_parameters == [
        "report_path",
        "freeze_path",
        "discovery_first_day",
        "discovery_last_day",
    ]


def test_a_window_outside_the_series_refuses(tmp_path: Path) -> None:
    report, freeze = write_report_and_freeze(tmp_path)
    with pytest.raises(MerneError) as exc_info:
        compute_merne(
            report_path=report,
            freeze_path=freeze,
            discovery_first_day=date(2021, 1, 1),
            discovery_last_day=date(2021, 1, 31),
        )
    assert _refusal_code(exc_info) is MerneRefusal.DISCOVERY_REGION_NOT_REPRESENTED


def test_an_inverted_window_refuses(tmp_path: Path) -> None:
    report, freeze = write_report_and_freeze(tmp_path)
    with pytest.raises(MerneError) as exc_info:
        compute_merne(
            report_path=report,
            freeze_path=freeze,
            discovery_first_day=date(2020, 1, 3),
            discovery_last_day=date(2020, 1, 1),
        )
    assert _refusal_code(exc_info) is MerneRefusal.DISCOVERY_REGION_NOT_REPRESENTED


# ------------------------------------------------------------------------------------- inputs
def test_a_missing_report_refuses_naming_the_path(tmp_path: Path) -> None:
    freeze = write_json(tmp_path / "baseline_freeze.json", freeze_document())
    with pytest.raises(MerneError) as exc_info:
        compute_merne(
            report_path=tmp_path / "absent.json",
            freeze_path=freeze,
            discovery_first_day=DISCOVERY_FIRST,
            discovery_last_day=DISCOVERY_LAST,
        )
    assert _refusal_code(exc_info) is MerneRefusal.REPORT_MISSING
    assert "absent.json" in str(exc_info.value)


def test_a_missing_freeze_refuses_naming_the_path(tmp_path: Path) -> None:
    report = write_json(tmp_path / "baselines.json", synth_report_document())
    with pytest.raises(MerneError) as exc_info:
        compute_merne(
            report_path=report,
            freeze_path=tmp_path / "absent_freeze.json",
            discovery_first_day=DISCOVERY_FIRST,
            discovery_last_day=DISCOVERY_LAST,
        )
    assert _refusal_code(exc_info) is MerneRefusal.FREEZE_MISSING
    assert "absent_freeze.json" in str(exc_info.value)


def test_a_freeze_from_another_run_refuses(tmp_path: Path) -> None:
    report = write_json(tmp_path / "baselines.json", synth_report_document())
    freeze = write_json(
        tmp_path / "baseline_freeze.json",
        freeze_document(spec_file_sha256="e" * 64),
    )
    with pytest.raises(MerneError) as exc_info:
        compute_merne(
            report_path=report,
            freeze_path=freeze,
            discovery_first_day=DISCOVERY_FIRST,
            discovery_last_day=DISCOVERY_LAST,
        )
    assert _refusal_code(exc_info) is MerneRefusal.FREEZE_REPORT_MISMATCH


def test_a_forged_report_freeze_pair_refuses(tmp_path: Path) -> None:
    """The reviewer's forgery: a report at commit 'a…' with a freeze at 'b…' must never measure."""
    report = write_json(tmp_path / "baselines.json", synth_report_document())
    freeze = write_json(tmp_path / "baseline_freeze.json", freeze_document(code_commit="b" * 40))
    with pytest.raises(MerneError) as exc_info:
        compute_merne(
            report_path=report,
            freeze_path=freeze,
            discovery_first_day=DISCOVERY_FIRST,
            discovery_last_day=DISCOVERY_LAST,
        )
    assert _refusal_code(exc_info) is MerneRefusal.FREEZE_REPORT_MISMATCH
    assert "code_commit" in str(exc_info.value)


@pytest.mark.parametrize(
    "commit",
    [
        pytest.param("a" * 40 + "-dirty", id="dirty"),
        pytest.param("a" * 7, id="short"),
        pytest.param("A" * 40, id="uppercase"),
        pytest.param("", id="empty"),
    ],
)
def test_a_freeze_without_a_clean_full_commit_refuses(tmp_path: Path, commit: str) -> None:
    """design C0b-8: a -dirty or abbreviated freeze can never be accepted ([G p.16])."""
    freeze = write_json(tmp_path / "baseline_freeze.json", freeze_document(code_commit=commit))
    with pytest.raises(MerneError) as exc_info:
        read_freeze(freeze)
    assert _refusal_code(exc_info) is MerneRefusal.FREEZE_SCHEMA_UNSUPPORTED


def test_a_freeze_not_before_search_refuses(tmp_path: Path) -> None:
    write_json(tmp_path / "baselines.json", synth_report_document())
    freeze = write_json(
        tmp_path / "baseline_freeze.json", freeze_document(frozen_before_search=False)
    )
    with pytest.raises(MerneError) as exc_info:
        read_freeze(freeze)
    assert _refusal_code(exc_info) is MerneRefusal.FREEZE_SCHEMA_UNSUPPORTED


def test_a_wrong_report_marker_refuses(tmp_path: Path) -> None:
    report = write_json(tmp_path / "baselines.json", synth_report_document(marker="not_pb5"))
    with pytest.raises(MerneError) as exc_info:
        read_report(report)
    assert _refusal_code(exc_info) is MerneRefusal.REPORT_SCHEMA_UNSUPPORTED


def test_an_absent_xsmom_refuses(tmp_path: Path) -> None:
    document = synth_report_document()
    document["baselines"] = {"trend": {"daily_net_account_returns": ["0.01"]}}
    report = write_json(tmp_path / "baselines.json", document)
    with pytest.raises(MerneError) as exc_info:
        xsmom_daily_series(read_report(report))
    assert _refusal_code(exc_info) is MerneRefusal.XSMOM_ABSENT


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"funding": ["10", "20"]}, id="unequal_lengths"),
        pytest.param({"denominator": "0"}, id="zero_denominator"),
        pytest.param({"denominator": "abc"}, id="unparseable_denominator"),
    ],
)
def test_a_malformed_report_refuses(tmp_path: Path, overrides: dict[str, object]) -> None:
    document = synth_report_document(**overrides)
    report = write_json(tmp_path / "baselines.json", document)
    with pytest.raises(MerneError) as exc_info:
        xsmom_daily_series(read_report(report))
    assert _refusal_code(exc_info) is MerneRefusal.REPORT_SCHEMA_UNSUPPORTED


def test_a_float_item_refuses_as_an_unsupported_shape(tmp_path: Path) -> None:
    """A float is neither documented item shape: refused loudly, never coerced (C0b-18)."""
    document = synth_report_document(net=["0.01", 0.02, "0.03", "0.0", "0.04"])
    report = write_json(tmp_path / "baselines.json", document)
    with pytest.raises(MerneError) as exc_info:
        xsmom_daily_series(read_report(report))
    assert _refusal_code(exc_info) is MerneRefusal.NUMBER_SHAPE_UNSUPPORTED
    assert "never silently skipped" in str(exc_info.value)


def test_the_published_x1_arm_must_be_the_net_arm(tmp_path: Path) -> None:
    drifting = list(SYNTH_NET)
    drifting[0] = "0.02"  # a report whose own 1x scenario disagrees with its net series
    with pytest.raises(MerneError) as exc_info:
        _measure(tmp_path, cost_scenarios={"x1": drifting})
    assert _refusal_code(exc_info) is MerneRefusal.X1_ARM_MISMATCH


def test_a_length_mismatched_x1_arm_refuses_typed(tmp_path: Path) -> None:
    """A shorter/longer 1x arm IS a disagreement — refused, never an untyped IndexError."""
    short = list(SYNTH_NET[:4])
    with pytest.raises(MerneError) as exc_info:
        _measure(tmp_path, cost_scenarios={"x1": short})
    assert _refusal_code(exc_info) is MerneRefusal.X1_ARM_MISMATCH
    assert "length mismatch" in str(exc_info.value)
    long = [*SYNTH_NET, "0.05"]
    with pytest.raises(MerneError) as exc_info:
        _measure(tmp_path, cost_scenarios={"x1": long})
    assert _refusal_code(exc_info) is MerneRefusal.X1_ARM_MISMATCH


def test_a_non_mapping_cost_scenarios_refuses(tmp_path: Path) -> None:
    document = synth_report_document()
    document["baselines"]["xsmom"]["cost_scenarios"] = ["x1"]
    report = write_json(tmp_path / "baselines.json", document)
    with pytest.raises(MerneError) as exc_info:
        xsmom_daily_series(read_report(report))
    assert _refusal_code(exc_info) is MerneRefusal.REPORT_SCHEMA_UNSUPPORTED
    assert "never silently ignored" in str(exc_info.value)


def test_a_matching_x1_arm_is_recorded_and_does_not_refuse(tmp_path: Path) -> None:
    report, freeze = write_report_and_freeze(tmp_path, cost_scenarios={"x1": list(SYNTH_NET)})
    series = xsmom_daily_series(read_report(report))
    assert series.x1_matches_net is True
    measurement = compute_merne(
        report_path=report,
        freeze_path=freeze,
        discovery_first_day=DISCOVERY_FIRST,
        discovery_last_day=DISCOVERY_LAST,
    )
    assert measurement.merne_value == Fraction(1, 500)


def test_an_absent_x1_arm_is_recorded_as_none(tmp_path: Path) -> None:
    report, _ = write_report_and_freeze(tmp_path)
    assert xsmom_daily_series(read_report(report)).x1_matches_net is None


# -------------------------------------------------------------------------- the drag's meaning
def test_a_zero_drag_refuses(tmp_path: Path) -> None:
    with pytest.raises(MerneError) as exc_info:
        _measure(tmp_path, no_cost=list(SYNTH_NET))
    assert _refusal_code(exc_info) is MerneRefusal.NON_POSITIVE_DRAG
    assert "meaningless" in str(exc_info.value)


def test_a_negative_drag_refuses(tmp_path: Path) -> None:
    lower = [str(Fraction(value) - Fraction(1, 1000)) for value in SYNTH_NET]
    with pytest.raises(MerneError) as exc_info:
        _measure(tmp_path, no_cost=lower)
    assert _refusal_code(exc_info) is MerneRefusal.NON_POSITIVE_DRAG


def test_the_artifact_body_carries_the_evidence(tmp_path: Path) -> None:
    measurement = _measure(tmp_path)
    body = measurement.as_mapping()  # type: ignore[attr-defined]
    assert body["merne_value"] == "1/500"
    assert body["merne_value_decimal"] == "0.002"
    assert body["drag"]["drag_daily"] == "1/1000"
    assert body["drag"]["days_covered"] == 3
    assert body["discovery_region"] == {"first_day": "2020-01-01", "last_day": "2020-01-03"}
    assert body["inputs"]["calendar_source"] == "eligible_count_keys"
    assert body["inputs"]["report_path"].endswith("baselines.json")


def test_fraction_and_decimal_texts_are_exact() -> None:
    assert fraction_text(Fraction(1, 1000)) == "1/1000"
    assert fraction_text(Fraction(2)) == "2"
    assert decimal_text(Fraction(1, 1000)) == "0.001"
    assert decimal_text(Fraction(1, 3), digits=12) == "0.333333333333"


def test_the_series_reader_exposes_the_report_fields(tmp_path: Path) -> None:
    report, _ = write_report_and_freeze(tmp_path)
    series = xsmom_daily_series(read_report(report))
    assert len(series.days) == len(SYNTH_DAYS)
    assert series.days[0] == DISCOVERY_FIRST
    assert series.denominator_usd == Fraction(100000)
    assert [fraction_text(Fraction(value)) for value in SYNTH_FUNDING] == [
        fraction_text(value) for value in series.funding_usd
    ]
    assert [fraction_text(Fraction(value)) for value in SYNTH_COSTS] == [
        fraction_text(value) for value in series.trading_costs_usd
    ]
    assert synth_report_document()["header"]["decision_days"] == len(SYNTH_DAYS)


# ------------------------------------------------- the encoded number form (runs.numbers; C0b-18)
def test_the_mixed_item_shapes_are_accepted_and_recorded(tmp_path: Path) -> None:
    """Early days plain, later days encoded — the shape the real report carries from ~day 71."""
    net = [
        "0.01",
        "-0.02",
        encoded_item(Fraction("0.03")),
        "0.0",
        encoded_item(Fraction("0.04")),
    ]
    no_cost = [
        "0.011",
        "-0.019",
        encoded_item(Fraction("0.031")),
        "0.01",
        encoded_item(Fraction("0.05")),
    ]
    measurement = _measure(tmp_path, net=net, no_cost=no_cost)
    drag = measurement.drag  # type: ignore[attr-defined]
    assert drag.days_covered == 3
    assert drag.drag_daily == Fraction(1, 1000)  # the same value as the all-plain series
    assert drag.drag_inputs_exact is True
    assert drag.decimal_rounded_items == 0
    net_precision = next(
        row for row in drag.precisions if row.series == "daily_net_account_returns"
    )
    assert net_precision.items == 3  # the window's days, never the whole series
    assert net_precision.count("plain_text") == 2
    assert net_precision.count("encoded_decimal_exact") == 1
    assert net_precision.exact_items == 3
    # every kind is one of the named item kinds (the provenance cannot invent a category)
    assert all(kind in ITEM_KINDS for row in drag.precisions for kind in row.kinds)


def test_an_encoded_rounded_item_is_used_as_published_and_recorded(tmp_path: Path) -> None:
    """A decimal_is_exact=false item enters the drag as its 15-digit decimal, recorded as such."""
    rounded = encoded_item(Fraction(1, 3))
    assert rounded["decimal"] == "0.333333333333333"
    assert rounded["decimal_is_exact"] is False
    funding = ["10", "-20", rounded, "0", "40"]  # the rounded item is INSIDE the window
    measurement = _measure(tmp_path, funding=funding)
    drag = measurement.drag  # type: ignore[attr-defined]
    # the published 15-digit reading enters the mean exactly as published (never re-derived)
    published = Fraction("0.333333333333333")
    assert drag.funding_daily == (Fraction(10) - 20 + published) / 100000 / 3
    assert drag.decimal_rounded_items == 1
    assert drag.drag_inputs_exact is False  # the funding decomposition is approximate
    funding_precision = next(row for row in drag.precisions if row.series == "funding")
    assert (funding_precision.items, funding_precision.exact_items) == (3, 2)
    assert funding_precision.count("encoded_decimal_rounded") == 1
    # the drag itself (no_cost - net, all plain here) stays exact and says so in the artifact
    body = measurement.as_mapping()  # type: ignore[attr-defined]
    precision = body["drag"]["precision"]
    assert precision["drag_inputs_exact"] is False
    assert precision["decimal_rounded_items"] == 1
    assert "15-significant-digit" in precision["note"]
    assert body["drag"]["drag_daily"] == "1/1000"


def test_a_rounded_item_outside_the_window_does_not_touch_the_drag(tmp_path: Path) -> None:
    rounded = encoded_item(Fraction(1, 3))
    sample = _measure(tmp_path, funding=["10", "-20", "30", "0", rounded])
    drag = sample.drag  # type: ignore[attr-defined]
    assert drag.drag_inputs_exact is True
    assert drag.decimal_rounded_items == 0
    # ... but the same report read over a wider window carries the approximation
    report, freeze = write_report_and_freeze(tmp_path, funding=["10", "-20", "30", "0", rounded])
    wider = compute_merne(
        report_path=report,
        freeze_path=freeze,
        discovery_first_day=DISCOVERY_FIRST,
        discovery_last_day=date(2020, 1, 5),
    )
    assert wider.drag.days_covered == 5
    assert wider.drag.decimal_rounded_items == 1
    assert wider.drag.drag_inputs_exact is False


def test_an_exact_decimal_item_is_digest_verified(tmp_path: Path) -> None:
    """decimal_is_exact=true: the digest is re-derived with the writer's own function."""
    item = encoded_item(Fraction("0.01"))
    assert set(item) == {"decimal", "decimal_is_exact", "fraction_chars", "fraction_sha256"}
    measurement = _measure(tmp_path, funding=["10", "-20", item, "0", "40"])
    drag = measurement.drag  # type: ignore[attr-defined]
    funding_precision = next(row for row in drag.precisions if row.series == "funding")
    assert funding_precision.count("encoded_decimal_exact") == 1
    assert funding_precision.count("encoded_decimal_rounded") == 0


def test_a_tampered_exact_digest_refuses(tmp_path: Path) -> None:
    item = encoded_item(Fraction("0.01"))
    tampered = dict(item)
    tampered["fraction_sha256"] = "0" * 64
    exc_info = _refusal_for_item(tmp_path, tampered)
    assert _refusal_code(exc_info) is MerneRefusal.NUMBER_DIGEST_MISMATCH
    assert "re-derived" in str(exc_info.value)


def test_the_fraction_carrying_item_is_accepted_as_exact_text(tmp_path: Path) -> None:
    item = {"fraction": "1/3", "decimal": "0.333333333333333", "decimal_is_exact": False}
    funding = ["10", "-20", "30", "0", item]
    report, _ = write_report_and_freeze(tmp_path, funding=funding)
    series = xsmom_daily_series(read_report(report))
    assert series.funding_usd[-1] == Fraction(1, 3)  # the exact text wins over the rounding
    assert series.precision("funding").count("encoded_fraction") == 1
    # a fraction and an "exact" decimal that disagree refuse
    bad = {"fraction": "1/3", "decimal": "0.3", "decimal_is_exact": True}
    exc_info = _refusal_for_item(tmp_path, bad)
    assert _refusal_code(exc_info) is MerneRefusal.NUMBER_SHAPE_UNSUPPORTED
    assert "disagrees" in str(exc_info.value)


def test_an_encoded_x1_arm_compares_and_is_recorded(tmp_path: Path) -> None:
    encoded_net = [encoded_item(Fraction(value)) for value in SYNTH_NET]
    report, freeze = write_report_and_freeze(tmp_path, cost_scenarios={"x1": encoded_net})
    series = xsmom_daily_series(read_report(report))
    assert series.x1_matches_net is True
    assert series.precision("cost_scenarios.x1").count("encoded_decimal_exact") == 5
    measurement = compute_merne(
        report_path=report,
        freeze_path=freeze,
        discovery_first_day=DISCOVERY_FIRST,
        discovery_last_day=DISCOVERY_LAST,
    )
    # the x1 arm is a comparison input, not a drag input: it never enters drag_inputs_exact
    assert measurement.drag.drag_inputs_exact is True
    assert any(row.series == "cost_scenarios.x1" for row in measurement.drag.precisions)
    assert measurement.drag.decimal_rounded_items == 0


@pytest.mark.parametrize(
    ("item", "message"),
    [
        pytest.param(
            {"exact_square": "1/4", "decimal": "0.5", "decimal_is_exact": True},
            "unknown keys",
            id="unknown_key",
        ),
        pytest.param(
            {"decimal": "0.01", "decimal_is_exact": True},
            "neither",
            id="decimal_only",
        ),
        pytest.param(
            {"fraction_sha256": "a" * 64},
            "no decimal",
            id="bare_digest",
        ),
        pytest.param(
            {"fraction_sha256": "a" * 64, "decimal": "0.01"},
            "not a bool",
            id="flag_missing",
        ),
        pytest.param(
            {"fraction_sha256": "a" * 64, "decimal": "0.01", "decimal_is_exact": "true"},
            "not a bool",
            id="flag_not_bool",
        ),
        pytest.param(
            {
                "fraction": "1/3",
                "fraction_sha256": "a" * 64,
                "decimal": "0.3",
                "decimal_is_exact": False,
            },
            "both",
            id="fraction_and_digest",
        ),
        pytest.param(
            {"fraction_chars": 5, "decimal": "0.01", "decimal_is_exact": True},
            "without 'fraction_sha256'",
            id="chars_without_digest",
        ),
        pytest.param(
            {"fraction_sha256": "abc", "decimal": "0.01", "decimal_is_exact": False},
            "64-hex",
            id="short_digest",
        ),
        pytest.param(
            {"fraction_sha256": "A" * 64, "decimal": "0.01", "decimal_is_exact": False},
            "64-hex",
            id="uppercase_digest",
        ),
        pytest.param(
            {
                "fraction_sha256": "a" * 64,
                "fraction_chars": "5",
                "decimal": "0.01",
                "decimal_is_exact": False,
            },
            "positive int",
            id="chars_string",
        ),
        pytest.param(
            {
                "fraction_sha256": "a" * 64,
                "fraction_chars": 0,
                "decimal": "0.01",
                "decimal_is_exact": False,
            },
            "positive int",
            id="chars_zero",
        ),
        pytest.param(
            {"decimal": 0.01, "decimal_is_exact": True, "fraction": "1/100"},
            "no decimal",
            id="decimal_not_string",
        ),
        pytest.param(
            {"fraction": "", "decimal": "0.3", "decimal_is_exact": False},
            "not the exact text",
            id="empty_fraction",
        ),
        pytest.param(["0.01"], "never silently skipped", id="list_item"),
        pytest.param(3, "never silently skipped", id="int_item"),
        pytest.param(None, "never silently skipped", id="null_item"),
        pytest.param(True, "never silently skipped", id="bool_item"),
    ],
)
def test_unsupported_item_shapes_refuse(tmp_path: Path, item: object, message: str) -> None:
    exc_info = _refusal_for_item(tmp_path, item)
    assert _refusal_code(exc_info) is MerneRefusal.NUMBER_SHAPE_UNSUPPORTED
    assert message in str(exc_info.value)
    assert "funding[4]" in str(exc_info.value)


def test_an_unparseable_item_refuses_naming_its_index(tmp_path: Path) -> None:
    """No item is ever skipped: the failure names the item, and the series keeps its length."""
    exc_info = _refusal_for_item(tmp_path, "not-a-number", index=3)
    assert _refusal_code(exc_info) is MerneRefusal.REPORT_SCHEMA_UNSUPPORTED
    assert "funding[3]" in str(exc_info.value)


def test_an_encoded_denominator_is_accepted(tmp_path: Path) -> None:
    """The readable encoded shape is accepted wherever a scalar carries it (recorded once)."""
    document = synth_report_document()
    document["baselines"]["xsmom"]["denominator_usd"] = encoded_item(Fraction(100000))
    report = write_json(tmp_path / "baselines.json", document)
    series = xsmom_daily_series(read_report(report))
    assert series.denominator_usd == Fraction(100000)
    assert series.precision("denominator_usd").items == 1
    assert series.precision("denominator_usd").count("encoded_decimal_exact") == 1
    measurement = _measure(tmp_path)
    assert measurement.drag.decimal_rounded_items == 0  # the denominator is exact


def test_the_opaque_denominator_digest_is_accepted_only_when_verified(tmp_path: Path) -> None:
    """The writer's scalar form (``exact_text``) carries no decimal: verified via the companion."""
    opaque = opaque_text_item(Fraction(100000))
    # the writer's scalar shape is the single-key digest (`fraction_chars` is deliberately absent
    # there: runs.numbers.exact_text documents the cost), so no readable value is published at all
    assert set(opaque) == {"fraction_sha256"}
    document = synth_report_document()
    record = document["baselines"]["xsmom"]
    record["denominator_usd"] = opaque
    source = record.get("starting_equity_usd", "100000")
    assert Fraction(str(source)) == Fraction(100000)  # the companion is the same value
    report = write_json(tmp_path / "baselines.json", document)
    series = xsmom_daily_series(read_report(report))
    assert series.denominator_usd == Fraction(100000)
    precision = series.precision("denominator_usd")
    assert precision.count("opaque_digest_verified") == 1
    assert precision.exact_items == 1
    # ... and the drag's precision summary counts it as exact (the digest proved the value)
    measurement = _measure(tmp_path)
    assert measurement.drag.decimal_rounded_items == 0
    assert measurement.drag.drag_inputs_exact is True


def test_an_opaque_denominator_that_no_readable_field_verifies_refuses(tmp_path: Path) -> None:
    """A digest is never taken on faith: without a matching readable field the run refuses."""
    document = synth_report_document()
    record = document["baselines"]["xsmom"]
    record["denominator_usd"] = opaque_text_item(Fraction(99999))  # the companion says 100000
    report = write_json(tmp_path / "baselines.json", document)
    with pytest.raises(MerneError) as exc_info:
        xsmom_daily_series(read_report(report))
    assert _refusal_code(exc_info) is MerneRefusal.NUMBER_SHAPE_UNSUPPORTED
    assert "never used" in str(exc_info.value)


def test_an_opaque_denominator_with_an_unreadable_companion_refuses(tmp_path: Path) -> None:
    """Two opaque digests carry no number: the denominator cannot be established, so it refuses."""
    document = synth_report_document()
    record = document["baselines"]["xsmom"]
    record["denominator_usd"] = opaque_text_item(Fraction(100000))
    record["starting_equity_usd"] = {"fraction_sha256": "a" * 64}  # opaque too
    report = write_json(tmp_path / "baselines.json", document)
    with pytest.raises(MerneError) as exc_info:
        xsmom_daily_series(read_report(report))
    assert _refusal_code(exc_info) is MerneRefusal.NUMBER_SHAPE_UNSUPPORTED
    assert "companion is unreadable" in str(exc_info.value)


@pytest.mark.parametrize(
    ("item", "message"),
    [
        pytest.param({"fraction_sha256": "a" * 64, "note": "x"}, "unknown keys", id="unknown_key"),
        pytest.param({"fraction_chars": 5}, "opaque digest form", id="chars_only"),
        pytest.param({"fraction_sha256": "abc"}, "64-hex", id="short_digest"),
        pytest.param(
            {"fraction_sha256": "a" * 64, "fraction_chars": "5"}, "positive int", id="chars_string"
        ),
    ],
)
def test_an_unsupported_opaque_denominator_refuses(
    tmp_path: Path, item: object, message: str
) -> None:
    document = synth_report_document()
    document["baselines"]["xsmom"]["denominator_usd"] = item
    report = write_json(tmp_path / "baselines.json", document)
    with pytest.raises(MerneError) as exc_info:
        xsmom_daily_series(read_report(report))
    assert _refusal_code(exc_info) is MerneRefusal.NUMBER_SHAPE_UNSUPPORTED
    assert message in str(exc_info.value)
