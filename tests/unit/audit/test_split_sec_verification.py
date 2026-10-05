"""SEC verification of detected split factors (offline: synthetic company-facts documents)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from aiquant.adapters.sec_parse import CompanyFactsDocument, parse_company_facts
from aiquant.audit import split_sec_verification as ssv
from aiquant.audit.split_sec_verification import (
    CONTRADICTED,
    NOT_VERIFIABLE,
    VERIFIED,
    EventTarget,
    verify_split_event,
)

FIRST = date(2020, 11, 5)
LAST = date(2025, 10, 9)
DOWNLOAD = date(2026, 10, 4)
EVENT = date(2024, 6, 10)


def _accn(n: int) -> str:
    return f"0000000001-24-{n:06d}"


def _fact(
    val: float, end: str, n: int, form: str = "10-Q", filed: str | None = None
) -> dict[str, object]:
    return {"end": end, "val": val, "accn": _accn(n), "form": form, "filed": filed or end}


def _doc(
    ratio: list[dict[str, object]] | None = None, cover: list[dict[str, object]] | None = None
) -> CompanyFactsDocument:
    facts: dict[str, dict[str, object]] = {}
    if ratio is not None:
        facts["us-gaap"] = {
            "StockholdersEquityNoteStockSplitConversionRatio1": {"units": {"pure": ratio}}
        }
    if cover is not None:
        facts["dei"] = {"EntityCommonStockSharesOutstanding": {"units": {"shares": cover}}}
    body = json.dumps({"cik": 1, "entityName": "Synthetic Corp", "facts": facts}).encode()
    return parse_company_facts(body, expected_cik="0000000001")


def _target(
    factor: int = 10, effective: date | None = EVENT, kind: str = "forward_split"
) -> EventTarget:
    return EventTarget(
        simfin_id=1,
        ticker="SYN",
        cik=1,
        event_kind=kind,
        factor=factor,
        effective_date=effective,
        uncertain_from_date=None if effective is None else date(2024, 6, 5),
    )


def _verify(doc: CompanyFactsDocument, target: EventTarget, others: tuple[date, ...] = ()):  # type: ignore[no-untyped-def]
    return verify_split_event(
        doc,
        target,
        other_event_dates=others,
        export_first_date=FIRST,
        export_last_date=LAST,
        download_date=DOWNLOAD,
    )


PRE = _fact(2_460_000_000, "2024-05-24", 1, filed="2024-05-29")
POST = _fact(24_530_000_000, "2024-08-23", 2, filed="2024-08-28")


def test_reported_ratio_and_share_count_verify() -> None:
    result = _verify(_doc([_fact(10, "2024-05-31", 3)], [PRE, POST]), _target())
    assert result.status == VERIFIED
    assert result.method == "reported_ratio+share_count"
    assert result.evidence["reported_ratio_matches"][0]["accession"] == _accn(3)  # type: ignore[index]
    share = result.evidence["share_count_across_split"]
    assert share["rounds_to"] == 10  # type: ignore[index]
    assert share["pre_accession"] == _accn(1)  # type: ignore[index]
    assert share["post_accession"] == _accn(2)  # type: ignore[index]


def test_a_filer_reporting_the_reciprocal_matches() -> None:
    result = _verify(_doc([_fact(0.1, "2024-05-31", 3)], None), _target())
    assert (result.status, result.method) == (VERIFIED, "reported_ratio")


def test_share_counts_alone_verify_when_no_ratio_is_reported() -> None:
    result = _verify(_doc(None, [PRE, POST]), _target())
    assert (result.status, result.method) == (VERIFIED, "share_count")


def test_a_different_reported_ratio_without_a_match_is_contradicted() -> None:
    result = _verify(_doc([_fact(4, "2024-05-31", 3)], None), _target())
    assert result.status == CONTRADICTED
    assert result.evidence["reported_ratio_disagreements"][0]["value"] == "4"  # type: ignore[index]


def test_cover_counts_that_jump_by_another_factor_are_contradicted() -> None:
    post = _fact(12_300_000_000, "2024-08-23", 2)  # 5x, not 10x
    result = _verify(_doc(None, [PRE, post]), _target())
    assert result.status == CONTRADICTED
    assert result.method == "share_count"


def test_adjacent_integer_cannot_be_told_from_organic_drift() -> None:
    # 24.46x for a detected 25-for-1: buybacks between the filings move the ratio by a unit
    pre = _fact(100_000_000, "2024-05-24", 1)
    post = _fact(2_446_470_000, "2024-08-23", 2)
    result = _verify(_doc(None, [pre, post]), _target(25))
    assert result.status == NOT_VERIFIABLE
    assert "adjacent" in result.detail


def test_flat_counts_across_a_dated_split_are_inconclusive_not_a_pass() -> None:
    post = _fact(2_461_000_000, "2024-08-23", 2)
    result = _verify(_doc(None, [PRE, post]), _target())
    assert result.status == NOT_VERIFIABLE


def test_reported_ratio_against_flat_counts_is_inconsistent_not_verified() -> None:
    post = _fact(2_461_000_000, "2024-08-23", 2)
    result = _verify(_doc([_fact(10, "2024-05-31", 3)], [PRE, post]), _target())
    assert (result.status, result.method) == (NOT_VERIFIABLE, "reported_ratio_vs_share_count")


def test_no_facts_at_all_is_not_verifiable() -> None:
    result = _verify(_doc(None, None), _target())
    assert (result.status, result.method) == (NOT_VERIFIABLE, "none")
    assert result.evidence["reported_ratio_matches"] == []


def test_foreign_issuer_cover_counts_are_not_used() -> None:
    pre = _fact(2_460_000_000, "2024-05-24", 1, form="20-F")
    post = _fact(24_530_000_000, "2024-08-23", 2, form="20-F")
    assert _verify(_doc(None, [pre, post]), _target()).status == NOT_VERIFIABLE


def test_classes_of_one_filing_are_summed() -> None:
    pre = [_fact(1_000_000_000, "2024-05-24", 1), _fact(460_000_000, "2024-05-24", 1)]
    post = [_fact(10_000_000_000, "2024-08-23", 2), _fact(4_600_000_000, "2024-08-23", 2)]
    result = _verify(_doc(None, pre + post), _target())
    assert result.status == VERIFIED
    assert result.evidence["share_count_across_split"]["ratio"] == 10.0  # type: ignore[index]


def test_covers_inside_the_uncertainty_window_are_ignored() -> None:
    inside = _fact(24_530_000_000, "2024-06-07", 9)  # after uncertain_from, before the date
    result = _verify(_doc(None, [PRE, inside, POST]), _target())
    assert result.evidence["share_count_across_split"]["pre_accession"] == _accn(1)  # type: ignore[index]
    assert result.evidence["share_count_across_split"]["post_accession"] == _accn(2)  # type: ignore[index]


def test_ratio_facts_are_attributed_to_the_nearest_detected_event() -> None:
    other = date(2021, 7, 22)
    doc = _doc([_fact(4, "2021-07-19", 5), _fact(10, "2024-05-31", 3)], [PRE, POST])
    result = _verify(doc, _target(), (other,))
    assert result.status == VERIFIED
    assert result.evidence["reported_ratio_disagreements"] == []  # the 4:1 belongs to 2021
    earlier = _verify(doc, _target(4, other), (EVENT,))
    assert earlier.evidence["reported_ratio_disagreements"] == []


def test_facts_outside_the_export_window_are_ignored() -> None:
    result = _verify(_doc([_fact(2, "2014-04-02", 7)], None), _target())
    assert result.evidence["reported_ratio_disagreements"] == []
    assert result.status == NOT_VERIFIABLE


# --- undated (post-export) events ---------------------------------------------------------------


def test_post_export_event_verified_by_a_later_reported_ratio() -> None:
    result = _verify(
        _doc([_fact(0.2, "2026-05-05", 3)], None), _target(5, None, "post_export_split")
    )
    assert (result.status, result.method) == (VERIFIED, "reported_ratio")


def test_post_export_event_verified_by_a_jump_between_consecutive_covers() -> None:
    covers = [
        _fact(100_000_000, "2025-07-21", 1),
        _fact(99_000_000, "2025-10-20", 2),
        _fact(990_000_000, "2026-02-10", 3),
        _fact(985_000_000, "2026-04-20", 4),
    ]
    result = _verify(_doc(None, covers), _target(10, None, "post_export_split"))
    assert (result.status, result.method) == (VERIFIED, "share_count")
    assert result.evidence["largest_cover_jump_after_export"]["rounds_to"] == 10  # type: ignore[index]


def test_post_export_event_with_flat_covers_is_not_excluded_but_not_verified() -> None:
    covers = [_fact(100_000_000, "2025-07-21", 1), _fact(101_000_000, "2026-07-20", 2)]
    result = _verify(_doc(None, covers), _target(2, None, "post_export_split"))
    assert result.status == NOT_VERIFIABLE
    assert "split after the latest filed cover" in result.detail


def test_post_export_event_with_a_different_jump_is_contradicted() -> None:
    covers = [_fact(100_000_000, "2025-07-21", 1), _fact(500_000_000, "2026-07-20", 2)]
    result = _verify(_doc(None, covers), _target(2, None, "post_export_split"))
    assert result.status == CONTRADICTED


def test_strict_parser_rejection_is_not_a_pass() -> None:
    bad = {
        "end": "2024-05-24",
        "val": 5,
        "accn": _accn(1),
        "form": "10-Q",
        "filed": "2024-05-29",
        "fp": "",
    }
    result = _verify(_doc(None, [bad]), _target())
    assert result.status == NOT_VERIFIABLE
    assert "strict parser" in result.detail


# --- table and CLI helpers ----------------------------------------------------------------------


def _events_frame() -> pl.DataFrame:
    rows = [
        # simfin_id, status, kind, factor, effective_date, uncertain_from_date
        (1, "accepted", "forward_split", 10, date(2024, 6, 10), date(2024, 6, 5)),
        (1, "unsupported_split_pattern", "forward_split", 3, date(2022, 1, 3), date(2022, 1, 3)),
        (2, "accepted", "post_export_split", 4, None, None),
        (3, "accepted", "forward_split", 2, date(2023, 1, 3), date(2023, 1, 2)),
    ]
    return pl.DataFrame(
        rows,
        schema={
            "simfin_id": pl.Int64,
            "status": pl.Utf8,
            "event_kind": pl.Utf8,
            "factor": pl.Int64,
            "effective_date": pl.Date,
            "uncertain_from_date": pl.Date,
        },
        orient="row",
    )


def _id_map() -> pl.DataFrame:
    return pl.DataFrame(
        {"simfin_id": [1, 2, 3], "cik": [11, 22, None], "ticker": ["AAA", "BBB", "CCC"]},
        schema={"simfin_id": pl.Int64, "cik": pl.Int64, "ticker": pl.Utf8},
    )


def test_targets_pick_accepted_events_of_the_chosen_tickers_with_a_cik() -> None:
    targets, dated = ssv._targets(_events_frame(), _id_map(), ["AAA", "BBB", "CCC"])
    assert [(t.ticker, t.factor, t.effective_date) for t in targets] == [
        ("AAA", 10, date(2024, 6, 10)),
        ("BBB", 4, None),
    ]  # CCC has no CIK: skipped; the unsupported 3:1 is not verified
    # every dated event of the security (any status) is a neighbour for the attribution of facts
    assert sorted(dated[1]) == [date(2022, 1, 3), date(2024, 6, 10)]
    assert 2 not in dated
    only, _ = ssv._targets(_events_frame(), _id_map(), ["BBB"])
    assert [t.ticker for t in only] == ["BBB"]
    every, _ = ssv._targets(_events_frame(), _id_map(), None)
    assert [t.ticker for t in every] == ["AAA", "BBB"]


def test_cli_refuses_without_a_user_agent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    code = ssv.main(
        [
            "--export-first",
            "2020-11-05",
            "--export-last",
            "2025-10-09",
            "--download-date",
            "2026-10-04",
            "--out",
            str(tmp_path / "out.json"),
        ]
    )
    assert code == 2
    assert not (tmp_path / "out.json").exists()


def test_cli_refuses_a_user_agent_without_a_contact(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SEC_USER_AGENT", "no-contact-token")
    code = ssv.main(
        [
            "--export-first",
            "2020-11-05",
            "--export-last",
            "2025-10-09",
            "--download-date",
            "2026-10-04",
            "--out",
            str(tmp_path / "out.json"),
        ]
    )
    assert code == 2
    assert "no-contact-token" not in capsys.readouterr().err  # the value is never echoed
