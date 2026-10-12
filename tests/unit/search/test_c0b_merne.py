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
    freeze_document,
    synth_report_document,
    write_json,
    write_report_and_freeze,
)

from aiquant.search.merne import (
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
        pytest.param({"net": ["0.01", 0.02, "0.03", "0.0", "0.04"]}, id="float_in_series"),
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


def test_the_published_x1_arm_must_be_the_net_arm(tmp_path: Path) -> None:
    drifting = list(SYNTH_NET)
    drifting[0] = "0.02"  # a report whose own 1x scenario disagrees with its net series
    with pytest.raises(MerneError) as exc_info:
        _measure(tmp_path, cost_scenarios={"x1": drifting})
    assert _refusal_code(exc_info) is MerneRefusal.X1_ARM_MISMATCH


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
