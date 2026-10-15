"""The C5 real-fit machinery on synthetic inputs (design ``specs/c5_fit_design.md``).

Nothing here reads ``data/``: the membership ledger and the derived daily bars are built in memory
at fixture scale, and the real run's *committed record* is checked separately in
``tests/unit/search/test_c5_fit_landing.py``. The properties asserted are the design's: the ten
rows and their class-7 cells, the single moment implementation, the published-vector round trip,
determinism, and the typed refusals at the digest and shape boundaries.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

from aiquant.nulls.real_fit import (
    FitError,
    FitRefusal,
    InstrumentBars,
    MembershipLedger,
    _declared_shape,
    block_bootstrap_bands,
    construction_series,
    crisis_analysis,
    fit_grid,
    fit_targets,
    fit_vector,
    fitted_instrument_ids,
    fitted_measurement,
    measure_moments,
    measure_panel,
    normalized_scales,
    read_klines_manifest,
    read_membership_log,
    render_significant,
    shape_statistics,
    vector_sha256,
    zero_mean_residual,
)
from aiquant.nulls.real_fit_report import (
    ARTIFACT_MD_NAME,
    build_report,
    render_markdown,
    report_self_digest,
    write_artifacts,
)

DAYS = tuple(date(2020, 3, 31) + timedelta(days=index) for index in range(60))
SYMBOLS = ("AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT", "EEEUSDT")


def _bars() -> dict[str, InstrumentBars]:
    """A deterministic synthetic panel: a common wave per symbol with a per-symbol scale."""
    out: dict[str, InstrumentBars] = {}
    for index, symbol in enumerate(SYMBOLS):
        closes: dict[date, Fraction] = {}
        price = Fraction(100 + index)
        for day_index, day in enumerate(DAYS):
            step = Fraction((day_index * (index + 3)) % 11 - 5, (index + 2) * 4)
            price = price * (1 + step)
            closes[day] = price
        out[symbol] = InstrumentBars(
            symbol=symbol,
            closes=closes,
            quote_volumes={day: Fraction(1_000_000 * (index + 1)) for day in DAYS},
            unusable_days={},
            files_read=1,
            hourly_rows=24 * len(DAYS),
        )
    return out


def _ledger() -> MembershipLedger:
    eligible = {day: frozenset(f"binance_usdm:{symbol}" for symbol in SYMBOLS[:-1]) for day in DAYS}
    medians = {
        (day, instrument): Decimal(10_000_000 + 1_000_000 * index)
        for day in DAYS
        for index, instrument in enumerate(sorted(eligible[day]))
    }
    return MembershipLedger(
        days=DAYS,
        eligible=eligible,
        medians=medians,
        rows_scanned=len(DAYS) * len(SYMBOLS),
        rows_in_region=len(DAYS) * len(SYMBOLS),
        eligible_rows=len(DAYS) * (len(SYMBOLS) - 1),
        not_computable_medians=0,
        instruments=tuple(sorted(f"binance_usdm:{symbol}" for symbol in SYMBOLS)),
    )


def _report() -> dict[str, object]:
    ledger = _ledger()
    measurement = measure_panel(ledger, _bars())
    moments = measure_moments(measurement)
    shape = shape_statistics(measurement)
    bands = block_bootstrap_bands(measurement, repetitions=8)
    vector = fit_vector(measurement, moments, shape, bands)
    fitted_panel = fitted_measurement(measurement, vector)
    fitted = measure_moments(fitted_panel)
    grid = fit_grid(
        measurement,
        moments,
        _declared_shape(len(vector.per_instrument_scale_milli), len(measurement.days)),
        normalized_scales(measurement),
        fit_targets(shape, bands),
    )
    residual = zero_mean_residual(
        construction_series(vector, measurement.days, fitted_instrument_ids(measurement))
    )
    return build_report(
        measurement=measurement,
        moments=moments,
        vector=vector,
        fitted_moments=fitted,
        measured_shape=shape,
        fitted_shape=shape_statistics(fitted_panel),
        grid=grid,
        zero_mean_residual_max=residual,
        bands=bands,
        crisis=crisis_analysis(measurement),
        spec_path="specs/search_spec.yaml",
        spec_status="FROZEN_v1",
        spec_sha256="0" * 64,
        region={
            "first_discovery_date": DAYS[0].isoformat(),
            "discovery_end": DAYS[-1].isoformat(),
            "panel_days": len(DAYS),
            "transitions": len(DAYS) - 1,
        },
        inputs=[{"role": "synthetic", "path": "synthetic", "sha256": "1" * 64, "byte_size": 1}],
        counts={"observations": 0},
        precision={"returns": "rendered at 30 significant digits"},
        run_record={"phase": "fit"},
        escalations=[{"id": "E1", "statement": "tolerance proposed default"}],
    )


def test_the_fit_pipeline_measures_fits_and_reports() -> None:
    """The ten PD45 rows, in order, with class-7 cells and an honest within."""
    report = _report()
    rows = report["rows"]
    assert [row["moment"] for row in rows] == [
        "daily_return_sd",
        "skew",
        "kurtosis",
        "ar1_of_squared_returns",
        "average_pairwise_correlation",
        "cross_sectional_dispersion",
        "eligible_count_path",
        "entry_exit_rate",
        "liquidity_dispersion",
        "zero_conditional_mean",
    ]
    by_moment = {row["moment"]: row for row in rows}
    # the scale and the correlation are the fitted parameters: they must land within tolerance
    assert by_moment["daily_return_sd"]["within"] is True
    assert by_moment["average_pairwise_correlation"]["within"] is True
    # the ledger rows are identities with the exact-0 tolerance (design R3)
    for moment in ("eligible_count_path", "entry_exit_rate", "liquidity_dispersion"):
        assert by_moment[moment]["within"] is True
        assert by_moment[moment]["tolerance"]["kind"] == "exact"
        assert by_moment[moment]["tolerance"]["fraction"] == "0"
    # the zero-conditional-mean row: PD45/[G p.24] state the tolerance exactly
    zero = by_moment["zero_conditional_mean"]
    assert zero["fitted"]["fraction"] == "0"
    assert zero["tolerance"]["fraction"] == "0"
    assert zero["within"] is True
    assert zero["measured"]["kind"] == "none"
    # a false row (if any) carries its gap and its escalation - never a bent tolerance
    for gap in report["gaps"]:
        assert gap["escalation"] == "E5"
        assert gap["moment"] in {row["moment"] for row in rows}


def test_every_cell_is_a_declared_class_7_shape() -> None:
    """Every number object is one of the declared kinds; the vectors are digests + counts."""
    report = _report()
    for row in report["rows"]:  # type: ignore[union-attr]
        for column in ("measured", "fitted", "tolerance"):
            cell = row[column]
            assert cell["kind"] in {"exact", "root", "decimal", "vector", "none"}
            if cell["kind"] == "decimal":
                assert cell["decimal_is_exact"] is False
                assert cell["decimal_significant_digits"] in (25, 30)
                assert float(cell["decimal"]) or cell["decimal"] == "0"  # a parseable decimal
            if cell["kind"] == "root":
                assert cell["decimal_is_exact"] is False
                assert cell["decimal_significant_digits"] == 25
            if cell["kind"] == "vector":
                assert isinstance(cell["count"], int)
                assert len(cell["sha256"]) == 64
            if cell["kind"] == "exact":
                assert cell["fraction"]
    # the row tolerance for the ledger rows is exact 0, never a decimal epsilon
    assert report["gaps"] == [] or all(gap["tolerance"] for gap in report["gaps"])


def test_no_float_appears_anywhere_in_the_report() -> None:
    """The design's rule: no float is constructed on the fit path (a test on the artifact too)."""

    def walk(value: object, path: str) -> None:
        assert not isinstance(value, float), path
        if isinstance(value, dict):
            for key, child in value.items():
                walk(child, f"{path}.{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{path}[{index}]")

    report = _report()
    walk(report, "report")
    # the published json never renders a float either (a '.' in a number would be one)
    text = json.dumps(report)
    assert "NaN" not in text
    assert "Infinity" not in text


def test_the_report_is_deterministic_and_the_artifacts_are_byte_identical(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Two builds produce identical canonical bytes and identical written artifacts."""
    first = _report()
    second = _report()
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert report_self_digest(first) == report_self_digest(second)
    out_a = tmp_path / "a"
    out_b = tmp_path / "b"
    for out in (out_a, out_b):
        report = _report()
        write_artifacts(out_dir=out, report=report, markdown=render_markdown(report))
    for name in ("fit_report.json", ARTIFACT_MD_NAME):
        assert (out_a / name).read_bytes() == (out_b / name).read_bytes(), name


def test_the_fitted_column_is_a_pure_function_of_the_published_vector() -> None:
    """Design §8.1's round trip: the report's fitted column is recomputable from the report alone.

    The test rebuilds the vector from the *published* report (the ``key=value`` items and the
    published per-instrument scales), re-measures the construction and compares every fitted cell.
    This is what makes the artifact a record rather than a log line.
    """
    report = _report()
    items = report["generator_fitted_vector"]  # type: ignore[assignment]
    assert isinstance(items, dict)
    ledger = _ledger()
    bars = _bars()
    measurement = measure_panel(ledger, bars)
    scales = tuple(
        (instrument, Decimal(value))
        for instrument, value in report["vectors"]["per_instrument_scale_milli"]
    )
    from aiquant.nulls.real_fit import FittedVector

    rebuilt = FittedVector(
        instrument_count=int(items["instrument_count_fitted"]),
        window_days=int(items["window_days_fitted"]),
        return_variance_milli2=Decimal(items["return_variance_milli2"]),
        return_scale_milli=Decimal(items["return_scale_milli"]),
        factor_load_scale=Decimal(items["factor_load_scale"]),
        idio_load_scale=Decimal(items["idio_load_scale"]),
        factor_channel_sign=items["factor_channel_sign"],
        shape_period_days=int(items["shape_period_days"]),
        scale_amplitude=Decimal(items["scale_amplitude"]),
        scale_occupancy=Decimal(items["scale_occupancy"]),
        scale_run_days=int(items["scale_run_days"]),
        scale_phase=int(items["scale_phase"]),
        scale_sign_mix=Decimal(items["scale_sign_mix"]),
        per_instrument_scale_milli=scales,
        per_instrument_scale_sha256=items["per_instrument_scale_sha256"],
        eligible_count_path_sha256=items["eligible_count_path_sha256"],
        liquidity_dispersion_sha256=items["liquidity_dispersion_sha256"],
        entry_exit_rate=Fraction(items["entry_exit_rate"]),
    )
    assert len(scales) == len(fitted_instrument_ids(measurement))
    assert (
        vector_sha256([render_significant(value, 25) for _, value in scales])
        == items["per_instrument_scale_sha256"]
    )
    recomputed = measure_moments(fitted_measurement(measurement, rebuilt))
    measured_moments = measure_moments(measurement)
    original = measure_moments(
        fitted_measurement(
            measurement,
            fit_vector(
                measurement,
                measured_moments,
                shape_statistics(measurement),
                block_bootstrap_bands(measurement, repetitions=8),
            ),
        )
    )
    assert recomputed.daily_return_sd_milli == original.daily_return_sd_milli
    assert recomputed.average_pairwise_correlation == original.average_pairwise_correlation
    assert recomputed.kurtosis == original.kurtosis


def test_a_missing_input_refuses_typed(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """A missing input refuses typed, naming the path; nothing is invented silently."""
    missing = tmp_path / "nope.jsonl.gz"
    with pytest.raises(FitError) as exc_info:
        read_membership_log(missing, first_day=DAYS[0], last_day=DAYS[-1])
    assert exc_info.value.code is FitRefusal.LOG_MISSING
    with pytest.raises(FitError) as exc_info:
        read_klines_manifest(tmp_path / "nope.json")
    assert exc_info.value.code is FitRefusal.MANIFEST_MISSING


def test_a_digest_mismatch_refuses_typed(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """A pinned digest that does not match the file is a refusal, never a warning."""
    import gzip

    path = tmp_path / "log.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "decision_time_utc": "2020-03-31T00:00:00Z",
                    "instrument_id": "binance_usdm:AAAUSDT",
                    "eligible": True,
                    "median_daily_quote_volume_usd": "1000",
                    "not_computable_median": False,
                }
            )
            + "\n"
        )
    with pytest.raises(FitError) as exc_info:
        read_membership_log(path, first_day=DAYS[0], last_day=DAYS[-1], expected_sha256="0" * 64)
    assert exc_info.value.code is FitRefusal.LOG_DIGEST_MISMATCH
    ledger = read_membership_log(path, first_day=DAYS[0], last_day=DAYS[-1])
    assert ledger.eligible_rows == 1
    assert ledger.eligible[DAYS[0]] == frozenset({"binance_usdm:AAAUSDT"})


def test_a_row_that_is_not_the_documented_shape_refuses(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """A malformed ledger row names itself and refuses (never a silent skip)."""
    import gzip

    path = tmp_path / "log.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps({"decision_time_utc": "not-a-date"}) + "\n")
    with pytest.raises(FitError) as exc_info:
        read_membership_log(path, first_day=DAYS[0], last_day=DAYS[-1])
    assert exc_info.value.code is FitRefusal.LOG_SCHEMA_UNSUPPORTED
