"""WP8 real-data driver on a tiny synthetic world (fictional ids, no vendor data)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path

import polars as pl
import pytest

from aiquant.adapters.sec_submissions import FetchIndex
from aiquant.audit import universe_counts as uc
from aiquant.calendar import nyse
from aiquant.equity.corporate_actions import detect_splits, reconstruct_raw_close
from aiquant.equity.security_types import AnnualFiling, SecProfile
from aiquant.equity.universe import decision_window

DECISION = date(2024, 2, 29)
FIRST = date(2023, 9, 1)
LAST = date(2024, 3, 28)
SESSIONS = nyse.sessions(FIRST, LAST)

# id -> (cik, industry, close, volume base, first session offset)
WORLD = {
    1: (101, 100001, 20.0, 150_000, 0),  # passes everything
    2: (102, 100001, 3.0, 400_000, 0),  # price below 5
    3: (103, 104002, 20.0, 150_000, 0),  # bank by industry, passes
    4: (None, 100001, 20.0, 150_000, 0),  # no CIK -> etf/trust
    5: (105, 100001, 20.0, 150_000, 0),  # SEC fund
    6: (106, 100001, 20.0, 150_000, 70),  # first row 70 sessions in: later than the window start
    7: (107, 100001, 20.0, 1_000, 0),  # dollar volume far below 1 million
}
MAIN_FILING = AnnualFiling(date(2023, 2, 20), "10-K")


def profiles() -> dict[int, SecProfile | None]:
    out: dict[int, SecProfile | None] = {}
    for cik in (101, 102, 103, 106, 107):
        out[cik] = SecProfile(cik, "3990", "DE", (MAIN_FILING,))
    out[105] = SecProfile(105, "6726", "DE", (MAIN_FILING,))
    return out


def bars(last: date = LAST) -> pl.DataFrame:
    rows = []
    for sid, (_cik, _ind, close, vol, offset) in WORLD.items():
        for i, s in enumerate(SESSIONS):
            if s > last or i < offset:
                continue
            rows.append(
                {
                    "SimFinId": sid,
                    "Ticker": f"T{sid}",
                    "Date": s,
                    "Close": close,
                    "Volume": vol + i,  # consecutive integers: gcd 1, no split signature
                    "quote_status": "ok",
                    "missing_reason": None,
                    "missing_detail": None,
                }
            )
    return pl.DataFrame(
        rows, schema_overrides={"missing_reason": pl.Utf8, "missing_detail": pl.Utf8}
    )


def world_from(b: pl.DataFrame) -> uc.WorldInputs:
    raw = reconstruct_raw_close(b, detect_splits(b, min_run=20))
    companies = pl.DataFrame(
        {
            "SimFinId": list(WORLD),
            "CIK": [w[0] for w in WORLD.values()],
            "IndustryId": [w[1] for w in WORLD.values()],
        },
        schema={"SimFinId": pl.Int64, "CIK": pl.Int64, "IndustryId": pl.Int64},
    )
    return uc.WorldInputs(
        bars=b,
        raw_close=raw,
        companies=companies,
        identifier_exclusion=dict.fromkeys(WORLD),
        profiles=profiles(),
        bank_first_publish={},
        insurer_first_publish={4: date(2023, 6, 1)},
        export_first_date=FIRST,
    )


def first_rows(b: pl.DataFrame) -> dict[int, date]:
    return {int(r[0]): r[1] for r in b.group_by("SimFinId").agg(pl.col("Date").min()).iter_rows()}


def test_compute_month_applies_every_condition() -> None:
    b = bars()
    month, extra = uc.compute_month(world_from(b), DECISION, first_rows(b))
    by_id = {r.security_id: r for r in month.records}
    assert by_id["simfin:1"].eligible
    assert by_id["simfin:2"].primary_reason == "price_below_min"
    assert by_id["simfin:3"].eligible
    assert by_id["simfin:3"].accounting_recipes_reason == "financial_statement_meaning_bank"
    assert by_id["simfin:4"].base_exclusion_reason == "security_type_etf"
    assert by_id["simfin:5"].base_exclusion_reason == "security_type_fund"
    assert by_id["simfin:6"].primary_reason == "dollar_volume_window_incomplete"
    assert by_id["simfin:7"].primary_reason == "dollar_volume_below_min"
    assert month.universe_count == 5
    assert month.eligible_count == 2
    assert extra == {
        "split_date_uncertain_in_U": 0,
        "split_date_uncertain_in_N": 0,
        "window_starts_before_export": False,
        # the fund (SIC) and the no-CIK id are decided before the state test: no basis
        "type_basis_outcomes": {"state_of_incorporation": {"ordinary_common": 5}},
    }
    assert dict(month.type_basis_in_universe) == {"state_of_incorporation": 5}
    doc = uc.month_json(month, extra)
    assert doc["fraction_excluded"] == {"fraction": "3/5", "decimal": "0.6"}
    assert doc["preview_100_20_rule"]["status"] == "unavailable"
    assert doc["no_quote_data_reasons"] == {}
    assert sum(doc["primary_reason_breakdown"].values()) == doc["excluded_count"]


def test_statement_family_flag_uses_dates_strictly_before_the_decision() -> None:
    b = bars()
    base = world_from(b)
    later = uc.WorldInputs(**{**base.__dict__, "bank_first_publish": {1: DECISION}})
    month, _ = uc.compute_month(later, DECISION, first_rows(b))
    assert dict(month.financial_flags_in_universe)["bank"] == (
        "simfin:3",
    )  # not simfin:1: filed on d
    earlier = uc.WorldInputs(**{**base.__dict__, "bank_first_publish": {1: date(2024, 2, 28)}})
    month, _ = uc.compute_month(earlier, DECISION, first_rows(b))
    assert dict(month.financial_flags_in_universe)["bank"] == ("simfin:1", "simfin:3")
    insurer = uc.WorldInputs(**{**base.__dict__, "insurer_first_publish": {2: date(2020, 1, 1)}})
    month, _ = uc.compute_month(insurer, DECISION, first_rows(b))
    assert dict(month.financial_flags_in_universe)["insurer"] == ("simfin:2",)


def test_prefix_vs_full_through_the_driver() -> None:
    """Rows after the decision session (prices, volumes, a later listing) change nothing at d."""
    full = bars()
    prefix = bars(last=DECISION)
    month_full, extra_full = uc.compute_month(world_from(full), DECISION, first_rows(full))
    month_prefix, extra_prefix = uc.compute_month(world_from(prefix), DECISION, first_rows(prefix))
    assert uc.month_json(month_full, extra_full) == uc.month_json(month_prefix, extra_prefix)
    assert month_full.records == month_prefix.records
    # an extra, extremely liquid security that lists AFTER d never enters
    late = pl.DataFrame(
        [
            {
                "SimFinId": 99,
                "Ticker": "T99",
                "Date": s,
                "Close": 50.0,
                "Volume": 9_000_000 + i,
                "quote_status": "ok",
                "missing_reason": None,
                "missing_detail": None,
            }
            for i, s in enumerate(nyse.sessions(date(2024, 3, 1), LAST))
        ]
    )
    both = pl.concat([full, late])
    world = world_from(full)
    companies = pl.concat(
        [
            world.companies,
            pl.DataFrame(
                {"SimFinId": [99], "CIK": [199], "IndustryId": [100001]},
                schema=world.companies.schema,
            ),
        ]
    )
    profs = {**profiles(), 199: SecProfile(199, "3990", "DE", (MAIN_FILING,))}
    bigger = uc.WorldInputs(
        **{
            **world_from(both).__dict__,
            "companies": companies,
            "profiles": profs,
            "identifier_exclusion": {**world.identifier_exclusion, 99: None},
        }
    )
    month, _ = uc.compute_month(bigger, DECISION, first_rows(both))
    rec = {r.security_id: r for r in month.records}["simfin:99"]
    assert not rec.in_universe
    assert rec.base_exclusion_data_reason is not None
    assert rec.base_exclusion_data_reason.reason_code == "pre_listing"
    assert month.eligible_count == month_full.eligible_count


def test_left_censored_first_month_has_no_eligible_names_for_a_data_reason() -> None:
    b = bars()
    d = nyse.last_session_of_month(2023, 9)
    month, extra = uc.compute_month(world_from(b), d, first_rows(b))
    assert extra["window_starts_before_export"] is True
    assert month.eligible_count == 0
    first = next(r for r in month.records if r.in_universe)
    assert first.dollar_volume is not None
    assert {m.detail for m in first.dollar_volume.missing_sessions} == {"before_export_start"}


def test_cross_check_agrees_with_the_liquidity_helper_and_detects_a_difference() -> None:
    b = bars()
    world = world_from(b)
    dates = [DECISION]
    month, _ = uc.compute_month(world, DECISION, first_rows(b))
    compared = uc.cross_check_liquidity(b, [month], dates)
    assert compared == month.universe_count
    # a volume that the exact path did not see changes the float median: the check must fail
    tampered = b.with_columns(
        pl.when((pl.col("SimFinId") == 1) & (pl.col("Date") == DECISION))
        .then(pl.col("Volume") * 1_000)
        .otherwise(pl.col("Volume"))
        .alias("Volume")
    )
    # same exact median unless the tampered row is in the middle; force it with a big shift
    shifted = tampered.with_columns(
        pl.when(pl.col("SimFinId") == 1)
        .then(pl.col("Volume") * 1_000)
        .otherwise(pl.col("Volume"))
        .alias("Volume")
    )
    with pytest.raises(uc.InvariantViolationError):
        uc.cross_check_liquidity(shifted, [month], dates)


def test_fraction_json_and_report_structure() -> None:
    from fractions import Fraction

    assert uc._fraction_json(None) is None
    assert uc._fraction_json(Fraction(1, 3)) == {"fraction": "1/3", "decimal": "0.333333333333333"}
    assert uc._fraction_json(Fraction(0)) == {"fraction": "0", "decimal": "0"}
    b = bars()
    world = world_from(b)
    docs = [
        uc.month_json(*uc.compute_month(world, d, first_rows(b))) for d in decision_window_dates()
    ]
    report = uc.build_report(docs, {"a": 1}, {"b": 2})
    assert report["summary"]["n_months"] == len(docs)
    totals = report["summary"]["totals_primary_reason_breakdown"]
    assert sum(totals.values()) == sum(m["excluded_count"] for m in docs)
    text = uc.render_markdown(report)
    assert "No return, signal or performance" in text
    assert docs[0]["decision_date"] in text


def decision_window_dates() -> list[date]:
    return [d for d in nyse.month_end_sessions(FIRST, LAST) if len(decision_window(d)) == 60]


# --------------------------------------------------------------------------- end to end (main)
def write_release(
    root: Path, table: str, frame: pl.DataFrame, version: str, published: str
) -> None:
    folder = root / table / version
    folder.mkdir(parents=True)
    path = folder / f"{table}.parquet"
    frame.write_parquet(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {
        "published_at_utc": published,
        "files": [
            {
                "path": path.name,
                "sha256": digest,
                "byte_size": path.stat().st_size,
                "row_count": frame.height,
            }
        ],
        "release_id": f"{table}@{version}",
    }
    (folder / "release.json").write_text(json.dumps(manifest), encoding="utf-8")


def make_normalized(root: Path) -> None:
    b = bars().with_columns(
        pl.lit(None, dtype=pl.Utf8).alias("Ticker"),
    )
    world = world_from(bars())
    write_release(root, "simfin_equity_bar", b, "v1-aaaa", "2026-10-04T00:00:00Z")
    write_release(root, "simfin_company", world.companies, "v1-aaaa", "2026-10-04T00:00:00Z")
    write_release(root, "simfin_equity_bar", b, "v1-old", "2026-01-01T00:00:00Z")
    write_release(root, "simfin_company", world.companies, "v1-old", "2026-01-01T00:00:00Z")
    id_map = pl.DataFrame(
        {"simfin_id": list(WORLD), "exclusion_reason": [None] * len(WORLD)},
        schema={"simfin_id": pl.Int64, "exclusion_reason": pl.Utf8},
    )
    write_release(root, "simfin_identifier_map", id_map, "v1-aaaa", "2026-10-04T00:00:00Z")
    write_release(root, "simfin_identifier_map", id_map, "v1-old", "2026-01-01T00:00:00Z")
    industry = pl.DataFrame({"IndustryId": [100001], "Industry": ["x"], "Sector": ["y"]})
    write_release(root, "simfin_industry", industry, "v1-aaaa", "2026-10-04T00:00:00Z")
    write_release(root, "simfin_industry", industry, "v1-old", "2026-01-01T00:00:00Z")
    statements = pl.DataFrame(
        {
            "simfin_id": [3, 4, 1],
            "source_family": ["income-banks", "balance-insurance", "income"],
            "publish_date": [date(2023, 3, 1), date(2023, 3, 1), date(2023, 3, 1)],
        }
    )
    write_release(root, "simfin_statement_version", statements, "v1-aaaa", "2026-10-04T00:00:00Z")
    write_release(root, "simfin_statement_version", statements, "v1-old", "2026-01-01T00:00:00Z")


def run_main(tmp_path: Path, out: str) -> tuple[str, str]:
    root = tmp_path / "normalized"
    if not root.exists():
        make_normalized(root)
    index_path = tmp_path / "idx.json"
    FetchIndex().save(index_path)
    code = uc.main(
        [
            "--normalized-root",
            str(root),
            "--sec-index",
            str(index_path),
            "--registry",
            str(tmp_path / "reg.sqlite"),
            "--raw-root",
            str(tmp_path / "raw"),
            "--out-dir",
            str(tmp_path / out),
            "--detail-dir",
            str(tmp_path / (out + "_detail")),
        ]
    )
    assert code == 0
    base = tmp_path / out
    return (
        hashlib.sha256((base / "universe_counts.json").read_bytes()).hexdigest(),
        hashlib.sha256((base / "universe_counts.md").read_bytes()).hexdigest(),
    )


def test_main_is_deterministic_and_records_the_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(uc, "load_profiles", lambda _index, _store: profiles())
    first = run_main(tmp_path, "r1")
    second = run_main(tmp_path, "r2")
    assert first == second  # identical report hashes
    report = json.loads((tmp_path / "r1" / "universe_counts.json").read_text("utf-8"))
    assert report["schema"] == uc.REPORT_SCHEMA
    assert report["inputs"]["release_simfin_company"] == "simfin_company@v1-aaaa"  # the newest
    assert len(report["inputs"]["calibration_spec_sha256"]) == 64
    assert report["inputs"]["sec_submissions_complete"] is False  # no CIK was fetched here
    assert report["inputs"]["liquidity_cross_check_pairs"] > 0
    assert report["parameters"]["price_minimum_usd"] == "5"
    months = report["months"]
    assert months[0]["decision_date"] == "2023-09-29"
    assert months[-1]["decision_date"] == "2024-03-28"
    assert (tmp_path / "r1_detail" / "universe_security_months.parquet").is_file()
    # no timestamps and no secrets anywhere in the report
    text = (tmp_path / "r1" / "universe_counts.json").read_text("utf-8")
    assert str(datetime.now(UTC).year + 5) not in text


def test_latest_common_version_requires_every_table(tmp_path: Path) -> None:
    root = tmp_path / "normalized"
    make_normalized(root)
    assert uc._latest_common_version(root) == "v1-aaaa"
    with pytest.raises(FileNotFoundError):
        uc._latest_common_version(tmp_path / "empty")


def test_release_digest_mismatch_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "normalized"
    make_normalized(root)
    parquet = root / "simfin_industry" / "v1-aaaa" / "simfin_industry.parquet"
    parquet.write_bytes(parquet.read_bytes() + b"x")
    with pytest.raises(uc.InvariantViolationError, match="digest"):
        uc._release_digest(root, "simfin_industry", "v1-aaaa")


# --------------------------------------------------------------------------- error and edge paths
def test_industry_insurer_flag_and_zero_ohlc_and_non_session_rows() -> None:
    b = bars()
    zero = pl.DataFrame(
        {
            "SimFinId": [1, 1],
            "Ticker": ["T1", "T1"],
            "Date": [date(2024, 2, 20), date(2024, 2, 24)],  # a session and a Saturday
            "Close": [0.0, 20.0],
            "Volume": [0, 5],
            "quote_status": ["missing", "ok"],
            "missing_reason": ["no_trade", None],
            "missing_detail": ["zero_ohlc_zero_volume", None],
        }
    )
    b = pl.concat(
        [b.filter(~((pl.col("SimFinId") == 1) & (pl.col("Date") == date(2024, 2, 20)))), zero]
    )
    world = world_from(b)
    companies = world.companies.with_columns(
        pl.when(pl.col("SimFinId") == 2)
        .then(104004)
        .otherwise(pl.col("IndustryId"))
        .alias("IndustryId")
    )
    world = uc.WorldInputs(**{**world.__dict__, "companies": companies})
    month, _ = uc.compute_month(world, DECISION, first_rows(b))
    by_id = {r.security_id: r for r in month.records}
    assert by_id["simfin:2"].financial_class == "insurer"
    assert (
        by_id["simfin:1"].primary_reason == "dollar_volume_window_incomplete"
    )  # the zero-OHLC row
    missing = by_id["simfin:1"].dollar_volume
    assert missing is not None
    assert [(m.session, m.reason_code) for m in missing.missing_sessions] == [
        (date(2024, 2, 20), "no_trade")
    ]  # the Saturday row is outside every window


def test_missing_raw_close_row_is_an_invariant_violation() -> None:
    b = bars()
    world = world_from(b)
    broken = uc.WorldInputs(
        **{**world.__dict__, "raw_close": world.raw_close.filter(pl.col("Date") != DECISION)}
    )
    with pytest.raises(uc.InvariantViolationError, match="no raw-close row"):
        uc.compute_month(broken, DECISION, first_rows(b))


def test_split_date_uncertain_members_are_excluded_d65() -> None:
    b = bars()
    world = world_from(b)
    flagged = world.raw_close.with_columns(
        pl.when((pl.col("simfin_id") == 1) & (pl.col("Date") == DECISION))
        .then(True)
        .otherwise(pl.col("split_date_uncertain"))
        .alias("split_date_uncertain")
    )
    month, extra = uc.compute_month(
        uc.WorldInputs(**{**world.__dict__, "raw_close": flagged}), DECISION, first_rows(b)
    )
    assert extra["split_date_uncertain_in_U"] == 1
    assert extra["split_date_uncertain_in_N"] == 0  # D65 (U8): excluded, never ranked
    assert "simfin:1" not in month.eligible_ids
    rec = {r.security_id: r for r in month.records}["simfin:1"]
    assert rec.in_universe  # stays in U and counts in the excluded fraction
    assert (rec.primary_reason, rec.failing_reasons) == (
        "price_split_date_uncertain",
        ("price_split_date_uncertain",),
    )
    assert month.primary_reason_breakdown["price_split_date_uncertain"] == 1
    doc = uc.month_json(month, extra)
    assert doc["primary_reason_breakdown"]["price_split_date_uncertain"] == 1
    assert sum(doc["primary_reason_breakdown"].values()) == doc["excluded_count"]


def test_d62_fallback_basis_is_counted_per_month() -> None:
    b = bars()
    world = world_from(b)
    no_state = {
        101: SecProfile(101, "3990", None, (MAIN_FILING,), business_state_or_country="PR"),
        102: SecProfile(102, "3990", None, (MAIN_FILING,), business_state_or_country="D0"),
        103: SecProfile(103, "3990", None, (MAIN_FILING,), business_state_or_country=None),
        107: SecProfile(107, "3990", "DC", (MAIN_FILING,)),
    }
    profs = {**profiles(), **no_state}
    month, extra = uc.compute_month(
        uc.WorldInputs(**{**world.__dict__, "profiles": profs}), DECISION, first_rows(b)
    )
    by_id = {r.security_id: r for r in month.records}
    assert by_id["simfin:1"].type_basis == "business_address_fallback"
    assert by_id["simfin:1"].in_universe  # PR business address, 10-K filer: ordinary common
    assert by_id["simfin:2"].base_exclusion_reason == "security_type_foreign"  # Bermuda D0
    assert by_id["simfin:3"].base_exclusion_reason == "security_type_unresolved"  # no address
    assert by_id["simfin:7"].in_universe  # DC incorporation counts as US (state basis)
    assert by_id["simfin:7"].type_basis == "state_of_incorporation"
    assert extra["type_basis_outcomes"] == {
        "business_address_fallback": {
            "ordinary_common": 1,
            "security_type_foreign": 1,
            "security_type_unresolved": 1,
        },
        "state_of_incorporation": {"ordinary_common": 2},
    }
    doc = uc.month_json(month, extra)
    assert doc["security_type_basis_in_U"] == {
        "business_address_fallback": 1,
        "state_of_incorporation": 2,
    }
    assert doc["security_type_basis_outcomes_all_ids"] == extra["type_basis_outcomes"]
    report = uc.build_report(
        [doc], {"calibration_spec_sha256": "x"}, {"decision_dates": "last session of each month"}
    )
    assert report["summary"]["totals_security_type_basis_in_U"] == doc["security_type_basis_in_U"]
    text = uc.render_markdown(report)
    assert "U via address fallback (D62)" in text
    assert "price_split_date_uncertain" in text


def test_cross_check_detects_usable_count_difference(tmp_path: Path) -> None:
    b = bars()
    world = world_from(b)
    month, _ = uc.compute_month(world, DECISION, first_rows(b))
    # the helper sees one more missing quote for security 1 than the exact path
    altered = b.with_columns(
        pl.when((pl.col("SimFinId") == 1) & (pl.col("Date") == date(2024, 1, 10)))
        .then(pl.lit("missing"))
        .otherwise(pl.col("quote_status"))
        .alias("quote_status")
    )
    with pytest.raises(uc.InvariantViolationError, match="usable"):
        uc.cross_check_liquidity(altered, [month], [DECISION])


def test_main_refuses_duplicate_price_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "normalized"
    make_normalized(root)
    path = root / "simfin_equity_bar" / "v1-aaaa" / "simfin_equity_bar.parquet"
    frame = pl.read_parquet(path)
    pl.concat([frame, frame.head(1)]).write_parquet(path)
    manifest = root / "simfin_equity_bar" / "v1-aaaa" / "release.json"
    doc = json.loads(manifest.read_text("utf-8"))
    doc["files"][0]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(doc), encoding="utf-8")
    index_path = tmp_path / "idx.json"
    FetchIndex().save(index_path)
    monkeypatch.setattr(uc, "load_profiles", lambda _index, _store: profiles())
    with pytest.raises(uc.InvariantViolationError, match="duplicate"):
        uc.main(
            [
                "--normalized-root",
                str(root),
                "--sec-index",
                str(index_path),
                "--registry",
                str(tmp_path / "reg.sqlite"),
                "--out-dir",
                str(tmp_path / "o"),
                "--detail-dir",
                str(tmp_path / "d"),
            ]
        )
