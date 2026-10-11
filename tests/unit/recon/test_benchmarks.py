"""The WP12 benchmark loader: real-shaped synthetic zips, percent discipline, refusals.

The tests build tiny ZIPs with the EXACT conventions of the frozen releases (the Ken French
momentum CSV: prose preamble, ``,Mom`` monthly header, ``Annual Factors:`` block, ``Copyright``
footer, PERCENT values with a stated sentinel; the JKP theme CSV: the seven column names,
``usa,low_risk,monthly,vw_cap`` rows, month-end dates, DECIMAL ``ret``), so no test needs the
gitignored ``data/``. The loader's percent->decimal conversion is proven exactly once (FR11): the
percent series and its decimal twin give identical metrics through the fixture-pinned functions.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Iterable, Sequence
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.recon import compare
from aiquant.recon.benchmarks import (
    BENCHMARK_INPUT_ABSENT,
    BENCHMARK_READ_FAILED,
    BENCHMARK_SPECS,
    load_benchmark,
)


def french_csv(rows: Sequence[tuple[str, str]]) -> str:
    """A momentum CSV with the frozen release's layout (percent values, sentinel statement)."""
    lines = [
        "This file was created using the 202608 CRSP database.  It",
        "contains a momentum factor, constructed from six value-weight portfolios formed",
        "using independent sorts on size and prior return of NYSE, AMEX, and NASDAQ stocks",
        "",
        "Missing data are indicated by -99.99 or -999.",
        "",
        ",Mom",
    ]
    lines += [f"{key},   {value}" for key, value in rows]
    years = sorted({key[:4] for key, _ in rows})
    lines += ["", "Annual Factors:", "January-December ", ",Mom"]
    lines += [f"  {year},   0.00" for year in years]
    lines += ["", "Copyright 2026 Eugene F. Fama and Kenneth R. French"]
    return "\n".join(lines) + "\n"


def jkp_csv(rows: Sequence[tuple[str, str]]) -> str:
    """A JKP theme CSV with the frozen release's layout (decimal ``ret``, month-end dates)."""
    lines = ["location,name,freq,weighting,n_factors,date,ret"]
    lines += [f"usa,low_risk,monthly,vw_cap,9,{date},{value}" for date, value in rows]
    return "\n".join(lines) + "\n"


def write_snapshot(
    repo_root: Path, factor: str, member: str, text: str, *, snapshot: str = "snap-1"
) -> Path:
    """Write one raw-zone snapshot (archive + manifest) and return the archive path."""
    spec = BENCHMARK_SPECS[factor]
    directory = repo_root / spec.root / snapshot
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / spec.archive_name
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(member, text)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (directory / "manifest.json").write_text(
        json.dumps({"snapshot_id": snapshot, "sha256": digest, "provider": spec.source}) + "\n",
        encoding="utf-8",
    )
    return archive


@pytest.fixture
def french_rows() -> tuple[tuple[str, str], ...]:
    return (("202301", "2.5"), ("202302", "-1"), ("202303", "0.5"), ("202304", "-99.99"))


def test_the_french_loader_converts_percent_to_decimal_exactly_once(
    tmp_path: Path, french_rows: tuple[tuple[str, str], ...]
) -> None:
    """FR11: ``2.5`` -> ``1/40``; the conversion count is recorded (one, never two)."""
    spec = BENCHMARK_SPECS["momentum"]
    archive = write_snapshot(tmp_path, "momentum", spec.member_name, french_csv(french_rows))
    load = load_benchmark(tmp_path, "momentum")
    assert load.status == "loaded"
    assert load.series is not None
    series = load.series
    assert dict(series.values) == {
        "2023-01": Fraction("2.5") / 100,
        "2023-02": Fraction("-1") / 100,
        "2023-03": Fraction("0.5") / 100,
    }
    assert series.values["2023-01"] == Fraction(1, 40)
    assert series.conversions_applied == 1
    assert "PERCENT" in series.spec.published_unit.upper()
    assert "PERCENT" in series.spec.unit_convention
    assert series.first_month == "2023-01"
    assert series.last_month == "2023-04"
    assert series.missing == {"2023-04": "unknown"}
    assert load.present is True
    assert load.series.archive_path == f"{spec.root}/snap-1/{spec.archive_name}"
    assert load.series.archive_sha256 == hashlib.sha256(archive.read_bytes()).hexdigest()


def test_the_french_loader_marks_the_stated_sentinel_months_missing(tmp_path: Path) -> None:
    """A month whose value is the file's own missing code is missing with a reason, never 0."""
    spec = BENCHMARK_SPECS["momentum"]
    rows = (("202301", "1.00"), ("202302", "-999"), ("202303", "-99.99"))
    write_snapshot(tmp_path, "momentum", spec.member_name, french_csv(rows))
    load = load_benchmark(tmp_path, "momentum")
    assert load.status == "loaded"
    assert load.series is not None
    assert dict(load.series.values) == {"2023-01": Fraction(1, 100)}
    assert load.series.missing == {"2023-02": "unknown", "2023-03": "unknown"}
    assert load.series.observation("2023-02").value is None
    assert load.series.observation("2023-02").reason == "unknown"


def test_the_jkp_loader_reads_the_decimal_ret_column_and_month_end_dates(tmp_path: Path) -> None:
    """JKP publishes decimals: read as-is (zero conversions), dates must be month ends."""
    spec = BENCHMARK_SPECS["lowvol"]
    rows = (
        ("2023-01-31", "0.025"),
        ("2023-02-28", "-0.01"),
        ("2023-03-31", "0.005"),
    )
    write_snapshot(tmp_path, "lowvol", spec.member_name, jkp_csv(rows))
    load = load_benchmark(tmp_path, "lowvol")
    assert load.status == "loaded"
    assert load.series is not None
    assert dict(load.series.values) == {
        "2023-01": Fraction("0.025"),
        "2023-02": Fraction("-0.01"),
        "2023-03": Fraction("0.005"),
    }
    assert load.series.conversions_applied == 0
    assert "DECIMAL" in load.series.spec.unit_convention


def test_a_non_month_end_jkp_date_is_a_read_failure(tmp_path: Path) -> None:
    """The monthly rows are month-end observations; anything else refuses, never guesses."""
    spec = BENCHMARK_SPECS["lowvol"]
    write_snapshot(tmp_path, "lowvol", spec.member_name, jkp_csv((("2023-01-30", "0.01"),)))
    load = load_benchmark(tmp_path, "lowvol")
    assert load.status == "failed"
    assert load.code == BENCHMARK_READ_FAILED
    assert load.present is True
    assert "month-end" in load.reason


def test_the_percent_series_and_its_decimal_twin_give_identical_metrics(tmp_path: Path) -> None:
    """FR11's conversion-once proof at the LOADER boundary: identical metrics from both files."""
    rows_percent = (("202301", "2.5"), ("202302", "-1"), ("202303", "0.5"), ("202304", "1"))
    rows_decimal = (
        ("2023-01-31", "0.025"),
        ("2023-02-28", "-0.01"),
        ("2023-03-31", "0.005"),
        ("2023-04-30", "0.01"),
    )
    write_snapshot(
        tmp_path,
        "momentum",
        BENCHMARK_SPECS["momentum"].member_name,
        french_csv(rows_percent),
    )
    write_snapshot(tmp_path, "lowvol", BENCHMARK_SPECS["lowvol"].member_name, jkp_csv(rows_decimal))
    percent = load_benchmark(tmp_path, "momentum")
    twin = load_benchmark(tmp_path, "lowvol")
    assert percent.series is not None
    assert twin.series is not None
    candidate = [percent.series.values[f"2023-0{month}"] for month in (1, 2, 3, 4)]
    twin_values = [twin.series.values[f"2023-0{month}"] for month in (1, 2, 3, 4)]
    assert candidate == twin_values
    benchmark = [Fraction(3, 100), Fraction(-2, 100), Fraction(1, 100), Fraction(1, 50)]
    for values in (candidate, twin_values):
        assert compare.mean_ratio(values, benchmark) == compare.mean_ratio(candidate, benchmark)
        assert compare.vol_ratio(values, benchmark) == compare.vol_ratio(candidate, benchmark)
        assert compare.correlation(values, benchmark) == compare.correlation(candidate, benchmark)
        assert compare.ols(values, benchmark) == compare.ols(candidate, benchmark)
    # a second conversion is detectable and would differ: exactly once, never twice
    assert list(compare.percent_to_decimal(candidate)) != twin_values


def test_a_missing_snapshot_is_absent_and_never_a_read_failure(tmp_path: Path) -> None:
    """No archive under the root: BENCHMARK_INPUT_ABSENT, ``present`` false, path recorded."""
    load = load_benchmark(tmp_path, "momentum")
    assert load.status == "absent"
    assert load.code == BENCHMARK_INPUT_ABSENT
    assert load.present is False
    assert load.series is None
    assert BENCHMARK_SPECS["momentum"].root in load.reason
    assert BENCHMARK_SPECS["momentum"].archive_name in load.reason


def test_a_present_but_unreadable_snapshot_is_a_read_failure_not_an_absence(tmp_path: Path) -> None:
    """A garbage archive and a wrong CSV layout both refuse with the path, never as absence."""
    spec = BENCHMARK_SPECS["momentum"]
    archive = write_snapshot(tmp_path, "momentum", spec.member_name, "not a csv")
    load = load_benchmark(tmp_path, "momentum")
    assert load.status == "failed"
    assert load.code == BENCHMARK_READ_FAILED
    assert load.present is True
    assert load.series is None
    assert spec.archive_name in load.reason
    assert archive.parent.name in load.reason

    garbage = tmp_path / spec.root / "snap-2"
    garbage.mkdir(parents=True)
    (garbage / spec.archive_name).write_bytes(b"not a zip at all")
    second = load_benchmark(tmp_path, "momentum")
    assert second.status == "failed"
    assert second.code == BENCHMARK_READ_FAILED
    # two snapshots now match: the release is ambiguous and the loader refuses to guess
    assert "freezes the release" in second.reason


def test_a_manifest_digest_mismatch_is_a_read_failure(tmp_path: Path) -> None:
    """Raw snapshots are immutable: a digest that disagrees with its manifest refuses."""
    spec = BENCHMARK_SPECS["momentum"]
    archive = write_snapshot(tmp_path, "momentum", spec.member_name, french_csv((("202301", "1"),)))
    manifest = archive.parent / "manifest.json"
    manifest.write_text(json.dumps({"sha256": "0" * 64}) + "\n", encoding="utf-8")
    load = load_benchmark(tmp_path, "momentum")
    assert load.status == "failed"
    assert load.code == BENCHMARK_READ_FAILED
    assert "immutable" in load.reason


def test_a_broken_french_layout_is_a_read_failure(tmp_path: Path) -> None:
    """A missing Copyright footer or annual block refuses: the layout must be the frozen one."""
    spec = BENCHMARK_SPECS["momentum"]
    text = "\n".join(
        line for line in french_csv((("202301", "1"),)).splitlines() if "Copyright" not in line
    )
    write_snapshot(tmp_path, "momentum", spec.member_name, text + "\n")
    load = load_benchmark(tmp_path, "momentum")
    assert load.status == "failed"
    assert load.code == BENCHMARK_READ_FAILED
    assert "Copyright" in load.reason


@pytest.mark.parametrize(
    ("month", "reason"),
    [
        ("2020-12", "pre_listing"),  # before the release's first month
        ("2023-02", "unknown"),  # a month the release itself marks missing (its sentinel)
        ("2024-01", "unknown"),  # past the release's last month: a gap, never filled
    ],
)
def test_the_benchmark_observation_reason_semantics(
    tmp_path: Path, month: str, reason: str
) -> None:
    """Every missing benchmark month carries a reason code from [G p.7], never a zero."""
    text = french_csv((("202212", "1"), ("202301", "1"), ("202302", "-99.99")))
    write_snapshot(tmp_path, "momentum", BENCHMARK_SPECS["momentum"].member_name, text)
    load = load_benchmark(tmp_path, "momentum")
    assert load.series is not None
    observation = load.series.observation(month)
    assert observation.value is None
    assert observation.reason == reason


def test_the_specs_designate_the_french_momentum_and_the_jkp_low_risk_theme() -> None:
    """The comparator of each factor is the documented one (specs/wp12_design.md section 9.1)."""
    assert set(BENCHMARK_SPECS) == {"momentum", "lowvol"}
    momentum = BENCHMARK_SPECS["momentum"]
    lowvol = BENCHMARK_SPECS["lowvol"]
    assert momentum.source == "french"
    assert momentum.archive_name == "F-F_Momentum_Factor_CSV.zip"
    assert momentum.root == "data/raw/french"
    assert momentum.published_unit == "percent"
    assert lowvol.source == "jkp"
    assert lowvol.archive_name == "[usa]_[low_risk]_[monthly]_[vw_cap].zip"
    assert lowvol.root == "data/raw/jkp"
    assert lowvol.published_unit == "decimal"
    assert "low-risk theme" in lowvol.comparator
    assert "OSAP/JKP" in lowvol.comparator


def test_a_load_is_deterministic(tmp_path: Path, french_rows: tuple[tuple[str, str], ...]) -> None:
    """Two loads of the same frozen snapshot agree byte for byte on every published value."""
    write_snapshot(
        tmp_path, "momentum", BENCHMARK_SPECS["momentum"].member_name, french_csv(french_rows)
    )
    first = load_benchmark(tmp_path, "momentum")
    second = load_benchmark(tmp_path, "momentum")
    assert first == second
    assert first.series is not None
    assert second.series is not None
    assert dict(first.series.values) == dict(second.series.values)
    assert _as_list(first.series.months) == _as_list(second.series.months)


def _as_list(months: Iterable[str]) -> list[str]:
    return list(months)
