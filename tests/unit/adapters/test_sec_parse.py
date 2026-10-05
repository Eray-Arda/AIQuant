"""SEC JSON parsers: exact values, ET to UTC across DST, malformed input -> ParseError."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from aiquant.adapters.errors import AdapterError, ParseError
from aiquant.adapters.sec_parse import (
    ConceptNotFoundError,
    canonical_cik,
    is_placeholder_midnight_et,
    parse_acceptance_datetime,
    parse_company_concept,
    parse_company_facts,
    parse_submissions,
    parse_submissions_shard,
)
from aiquant.storage.reasons import MissingReason

from .test_sec_support import (
    A_8K,
    A_10K,
    A_10K_1999,
    A_10K_2019,
    A_10KA,
    CIK,
    fixture_bytes,
)


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


# ----------------------------------------------------------------------------------------------
# Acceptance timestamps: ET -> UTC across DST
# ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Offset-bearing values are taken as written (the live API writes UTC with Z).
        ("2024-02-20T15:30:00.000Z", utc(2024, 2, 20, 15, 30)),
        ("2024-02-20T15:30:00Z", utc(2024, 2, 20, 15, 30)),
        ("2024-02-20T10:30:00-05:00", utc(2024, 2, 20, 15, 30)),
        ("2024-08-15T10:00:00-04:00", utc(2024, 8, 15, 14, 0)),
        ("2024-08-15T16:00:00+02:00", utc(2024, 8, 15, 14, 0)),
        # Zone-less values are New York local times with DST applied.
        ("2024-02-20 10:30:00", utc(2024, 2, 20, 15, 30)),  # EST, UTC-5
        ("2024-08-15T10:00:00", utc(2024, 8, 15, 14, 0)),  # EDT, UTC-4
        ("20240815100000", utc(2024, 8, 15, 14, 0)),
        ("20240220103000", utc(2024, 2, 20, 15, 30)),
        ("2024-08-15T10:00:00.250", utc(2024, 8, 15, 14, 0).replace(microsecond=250_000)),
        # The 2024 spring-forward day: before 02:00 EST, after 03:00 EDT.
        ("2024-03-09 06:00:00", utc(2024, 3, 9, 11, 0)),  # the day before: EST
        ("2024-03-10 01:59:59", utc(2024, 3, 10, 6, 59, 59)),  # last second of EST
        ("2024-03-10 03:00:00", utc(2024, 3, 10, 7, 0)),  # first second of EDT, +1 s of UTC
        ("2024-03-10 06:00:00", utc(2024, 3, 10, 10, 0)),  # EDGAR opens 6 a.m.: now EDT
        # The 2024 fall-back day.
        ("2024-11-02 06:00:00", utc(2024, 11, 2, 10, 0)),  # EDT
        ("2024-11-03 00:59:59", utc(2024, 11, 3, 4, 59, 59)),  # EDT
        ("2024-11-03 02:00:00", utc(2024, 11, 3, 7, 0)),  # EST
        ("2024-11-03 06:00:00", utc(2024, 11, 3, 11, 0)),  # EST
        # 2023 transition days too.
        ("2023-03-12 06:00:00", utc(2023, 3, 12, 10, 0)),
        ("2023-11-05 06:00:00", utc(2023, 11, 5, 11, 0)),
    ],
)
def test_acceptance_datetime_to_utc(text: str, expected: datetime) -> None:
    parsed = parse_acceptance_datetime(text)
    assert parsed == expected
    assert parsed.utcoffset().total_seconds() == 0  # type: ignore[union-attr]


def test_the_two_utc_hours_of_edgar_opening_differ_by_one_across_dst() -> None:
    summer = parse_acceptance_datetime("2024-07-01 06:00:00")
    winter = parse_acceptance_datetime("2024-01-02 06:00:00")
    assert (summer.hour, winter.hour) == (10, 11)


@pytest.mark.parametrize("text", ["2024-03-10 02:30:00", "20240310023000"])
def test_a_nonexistent_local_time_is_refused(text: str) -> None:
    with pytest.raises(ParseError, match="ambiguous or does not exist"):
        parse_acceptance_datetime(text)


@pytest.mark.parametrize("text", ["2024-11-03 01:30:00", "20241103013000"])
def test_an_ambiguous_local_time_is_refused(text: str) -> None:
    with pytest.raises(ParseError, match="ambiguous or does not exist"):
        parse_acceptance_datetime(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "yesterday",
        "2024-02-30T10:00:00Z",
        "2024-13-01T10:00:00Z",
        "2024-02-20T25:00:00Z",
        "2024-02-20T10:00:00+25:00",
        "2024-02-20",
        "20240220",
        "2024-02-20T10:00Z",
    ],
)
def test_malformed_acceptance_datetime_raises(text: str) -> None:
    with pytest.raises(ParseError):
        parse_acceptance_datetime(text)


def test_non_string_acceptance_datetime_raises() -> None:
    with pytest.raises(ParseError):
        parse_acceptance_datetime(20240220)  # type: ignore[arg-type]


def test_placeholder_midnight_is_detected_in_both_dst_regimes() -> None:
    assert is_placeholder_midnight_et(utc(1999, 3, 30, 5, 0))  # 00:00 EST
    assert is_placeholder_midnight_et(utc(2024, 8, 15, 4, 0))  # 00:00 EDT
    assert not is_placeholder_midnight_et(utc(2024, 8, 15, 5, 0))  # 01:00 EDT
    assert not is_placeholder_midnight_et(utc(2024, 8, 15, 4, 0, 1))


# ----------------------------------------------------------------------------------------------
# CIK
# ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (320193, "0000320193"),
        ("320193", "0000320193"),
        ("0000320193", "0000320193"),
        (1, "0000000001"),
    ],
)
def test_canonical_cik(raw: int | str, expected: str) -> None:
    assert canonical_cik(raw) == expected


@pytest.mark.parametrize("raw", ["", "abc", "12345678901", 0, "0", True, "-1", "1e3", "../1", " 1"])
def test_canonical_cik_rejects(raw: object) -> None:
    with pytest.raises(ValueError, match="cik"):
        canonical_cik(raw)  # type: ignore[arg-type]


# ----------------------------------------------------------------------------------------------
# Submissions
# ----------------------------------------------------------------------------------------------


def _submissions_json() -> dict[str, object]:
    loaded: dict[str, object] = json.loads(fixture_bytes(f"submissions_CIK{CIK}.json"))
    return loaded


def _dump(obj: object) -> bytes:
    return json.dumps(obj).encode()


def test_submissions_fixture_parses() -> None:
    index = parse_submissions(fixture_bytes(f"submissions_CIK{CIK}.json"), expected_cik=CIK)
    assert index.cik10 == CIK
    assert index.entity_name == "Fictional Widgets Corp"
    assert index.recent_count == 5
    assert (index.filing_date_min, index.filing_date_max) == (date(2024, 2, 15), date(2025, 2, 18))
    assert [s.name for s in index.shard_files] == [f"CIK{CIK}-submissions-001.json"]
    original = index.filings[A_10K]
    assert original.form == "10-K"
    assert original.filing_date == date(2024, 2, 20)
    assert original.report_date == date(2023, 12, 31)
    assert original.acceptance_at_utc == utc(2024, 2, 20, 15, 30)
    assert original.acceptance_missing_reason is None
    assert index.filings[A_10KA].acceptance_at_utc == utc(2024, 8, 15, 14, 0)
    assert index.filings[A_8K].form == "8-K"


def test_shard_parses_and_marks_the_placeholder_midnight_as_missing_with_a_reason() -> None:
    shard = parse_submissions_shard(fixture_bytes(f"CIK{CIK}-submissions-001.json"))
    assert shard[A_10K_2019].acceptance_at_utc == utc(2019, 2, 14, 20, 45, 11)
    old = shard[A_10K_1999]
    assert old.acceptance_at_utc is None
    assert old.acceptance_missing_reason is MissingReason.UNKNOWN
    assert old.acceptance_note == "placeholder_midnight_et"
    assert old.filing_date == date(1999, 3, 30)  # the filing date is still known


def test_empty_acceptance_and_report_date_are_missing_with_a_reason_not_zero() -> None:
    doc = _submissions_json()
    recent = doc["filings"]["recent"]  # type: ignore[index]
    recent["acceptanceDateTime"][0] = ""
    recent["reportDate"][0] = ""
    index = parse_submissions(_dump(doc), expected_cik=CIK)
    record = index.filings["0009990010-25-000001"]
    assert record.acceptance_at_utc is None
    assert record.acceptance_missing_reason is MissingReason.UNKNOWN
    assert record.acceptance_note == "empty"
    assert record.report_date is None


def test_submissions_for_another_cik_is_refused() -> None:
    with pytest.raises(ParseError, match="another entity"):
        parse_submissions(fixture_bytes(f"submissions_CIK{CIK}.json"), expected_cik="320193")


def test_with_shard_merges_and_updates_the_date_range() -> None:
    index = parse_submissions(fixture_bytes(f"submissions_CIK{CIK}.json"), expected_cik=CIK)
    shard = parse_submissions_shard(fixture_bytes(f"CIK{CIK}-submissions-001.json"))
    merged = index.with_shard(shard)
    assert len(merged.filings) == 7
    assert merged.filing_date_min == date(1999, 3, 30)
    assert merged.recent_count == 5
    assert merged.with_shard(shard) == merged  # identical duplicates are collapsed


def test_with_shard_conflicting_duplicate_raises() -> None:
    index = parse_submissions(fixture_bytes(f"submissions_CIK{CIK}.json"), expected_cik=CIK)
    shard = parse_submissions_shard(fixture_bytes(f"CIK{CIK}-submissions-001.json"))
    conflicting = dict(shard)
    conflicting[A_10K] = shard[A_10K_2019]
    with pytest.raises(ParseError, match="conflicting duplicate"):
        index.with_shard(conflicting)


def _mutate_submissions(mutator: object) -> bytes:
    doc = _submissions_json()
    mutator(doc)  # type: ignore[operator]
    return _dump(doc)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"{",
        b"[]",
        b"null",
        b'"text"',
        b'{"cik": "0000999001"}',
        b"\xff\xfe",
        b'{"cik": NaN}',
        b'{"cik": 1' + b"[" * 100000,
    ],
    ids=["empty", "truncated", "list", "null", "string", "missing-keys", "not-utf8", "nan", "deep"],
)
def test_malformed_submissions_raise_parse_error(payload: bytes) -> None:
    with pytest.raises(ParseError):
        parse_submissions(payload, expected_cik=CIK)


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d["filings"]["recent"].pop("form"),
        lambda d: d["filings"]["recent"].__setitem__("form", d["filings"]["recent"]["form"][:-1]),
        lambda d: d["filings"]["recent"].__setitem__("accessionNumber", "not-a-list"),
        lambda d: d["filings"]["recent"]["accessionNumber"].__setitem__(0, "bad-accession"),
        lambda d: d["filings"]["recent"]["filingDate"].__setitem__(0, "2025-02-30"),
        lambda d: d["filings"]["recent"]["filingDate"].__setitem__(0, "20250218"),
        lambda d: d["filings"]["recent"]["filingDate"].__setitem__(0, 20250218),
        lambda d: d["filings"]["recent"]["acceptanceDateTime"].__setitem__(0, "garbage"),
        lambda d: d["filings"]["recent"]["form"].__setitem__(0, ""),
        lambda d: d["filings"]["files"][0].__setitem__("name", "../../etc/passwd"),
        lambda d: d["filings"]["files"][0].__setitem__(
            "name", "CIK0000999001-submissions-001.json/x"
        ),
        lambda d: d["filings"]["files"][0].__setitem__("filingCount", True),
        lambda d: d["filings"]["files"][0].__setitem__("filingFrom", "soon"),
        lambda d: d["filings"].pop("files"),
        lambda d: d.pop("name"),
        lambda d: d.__setitem__("cik", True),
        lambda d: d.__setitem__("cik", "abc"),
        lambda d: d["filings"]["recent"]["accessionNumber"].__setitem__(
            1, d["filings"]["recent"]["accessionNumber"][0]
        ),
    ],
    ids=[
        "missing-column",
        "ragged-columns",
        "column-not-list",
        "bad-accession",
        "impossible-date",
        "compact-date",
        "date-not-string",
        "bad-acceptance",
        "empty-form",
        "shard-traversal",
        "shard-suffix",
        "count-bool",
        "shard-date",
        "no-files",
        "no-name",
        "cik-bool",
        "cik-text",
        "duplicate-accession-different-content",
    ],
)
def test_submissions_layout_violations_raise_parse_error(mutator: object) -> None:
    with pytest.raises(ParseError):
        parse_submissions(_mutate_submissions(mutator), expected_cik=CIK)


def test_shard_layout_violation_raises_parse_error() -> None:
    with pytest.raises(ParseError):
        parse_submissions_shard(b'{"accessionNumber": []}')
    with pytest.raises(ParseError):
        parse_submissions_shard(b"[1, 2]")


def test_parse_error_is_an_adapter_error_and_a_value_error() -> None:
    assert issubclass(ParseError, AdapterError)
    assert issubclass(ParseError, ValueError)


# ----------------------------------------------------------------------------------------------
# Facts
# ----------------------------------------------------------------------------------------------


def _facts_json() -> dict[str, object]:
    loaded: dict[str, object] = json.loads(fixture_bytes(f"companyfacts_CIK{CIK}.json"))
    return loaded


def _facts_doc_with(fact_text: str) -> bytes:
    """A minimal companyfacts document holding one StockholdersEquity fact given as JSON text."""
    return (
        '{"cik": 999001, "entityName": "X", "facts": {"us-gaap": {"StockholdersEquity": '
        '{"label": "l", "units": {"USD": [' + fact_text + "]}}}}}"
    ).encode()


GOOD_FACT = (
    '{"end": "2023-12-31", "val": 5, "accn": "0009990010-24-000002", "fy": 2023, "fp": "FY", '
    '"form": "10-K", "filed": "2024-02-20"}'
)


def test_companyfacts_fixture_parses_with_counts() -> None:
    doc = parse_company_facts(fixture_bytes(f"companyfacts_CIK{CIK}.json"), expected_cik=CIK)
    assert doc.cik10 == CIK
    assert doc.entity_name == "Fictional Widgets Corp"
    assert doc.kind == "companyfacts"
    assert doc.taxonomies == ("dei", "us-gaap")
    assert doc.concept_count == 5
    assert doc.fact_count == 1 + 1 + 1 + 3 + 8
    facts = doc.facts("us-gaap", "StockholdersEquity", "USD")
    assert len(facts) == 8
    first_2023 = [f for f in facts if f.accession == A_10K]
    assert len(first_2023) == 1
    fact = first_2023[0]
    assert (fact.cik10, fact.taxonomy, fact.tag, fact.unit) == (
        CIK,
        "us-gaap",
        "StockholdersEquity",
        "USD",
    )
    assert fact.period_start is None  # a balance-sheet instant
    assert fact.period_end == date(2023, 12, 31)
    assert fact.value == Decimal(100_000_000)
    assert (fact.form, fact.filed, fact.fy_of_filing, fact.fp_of_filing) == (
        "10-K",
        date(2024, 2, 20),
        2023,
        "FY",
    )
    assert fact.frame is None
    assert next(f for f in facts if f.frame is not None).frame == "CY2023Q4I"


def test_values_are_exact_decimals_from_json_text_never_binary_floats() -> None:
    doc = parse_company_facts(fixture_bytes(f"companyfacts_CIK{CIK}.json"), expected_cik=CIK)
    (eps,) = doc.facts("us-gaap", "EarningsPerShareBasic", "USD/shares")
    assert eps.value == Decimal("1.10")
    assert str(eps.value) == "1.10"  # the trailing zero of the JSON text survives
    assert eps.period_start == date(2023, 1, 1)
    (assets,) = doc.facts("us-gaap", "Assets", "USD")
    assert assets.value == Decimal("123456789012345678")
    assert assets.value != Decimal(float(123456789012345678))  # a float would round this
    assert isinstance(assets.value, Decimal)


def test_a_long_fraction_keeps_every_digit() -> None:
    text = GOOD_FACT.replace('"val": 5', '"val": 0.1234567890123456789012345')
    (fact,) = parse_company_facts(_facts_doc_with(text), expected_cik=CIK).facts(
        "us-gaap", "StockholdersEquity", "USD"
    )
    assert str(fact.value) == "0.1234567890123456789012345"


def test_duration_facts_carry_a_start() -> None:
    doc = parse_company_facts(fixture_bytes(f"companyfacts_CIK{CIK}.json"), expected_cik=CIK)
    starts = {f.period_start for f in doc.facts("us-gaap", "Revenues", "USD")}
    assert starts == {date(2023, 1, 1), date(2023, 10, 1), date(2024, 1, 1)}


def test_missing_concept_and_unit_raise_concept_not_found() -> None:
    doc = parse_company_facts(fixture_bytes(f"companyfacts_CIK{CIK}.json"), expected_cik=CIK)
    with pytest.raises(ConceptNotFoundError, match="us-gaap:Nope"):
        doc.facts("us-gaap", "Nope", "USD")
    with pytest.raises(ConceptNotFoundError, match="units present"):
        doc.facts("us-gaap", "StockholdersEquity", "EUR")
    with pytest.raises(ConceptNotFoundError):
        doc.facts("ifrs-full", "StockholdersEquity", "USD")


def test_companyfacts_for_another_cik_is_refused() -> None:
    with pytest.raises(ParseError, match="another entity"):
        parse_company_facts(fixture_bytes(f"companyfacts_CIK{CIK}.json"), expected_cik="320193")


@pytest.mark.parametrize(
    "payload",
    [b"", b"{", b"[]", b"1", b'{"cik": 999001}', b'{"cik": 999001, "entityName": "X"}'],
    ids=["empty", "truncated", "list", "number", "no-facts-no-name", "no-facts"],
)
def test_malformed_companyfacts_raise_parse_error(payload: bytes) -> None:
    with pytest.raises(ParseError):
        parse_company_facts(payload, expected_cik=CIK)


@pytest.mark.parametrize(
    "fact_text",
    [
        GOOD_FACT.replace('"val": 5', '"val": true'),
        GOOD_FACT.replace('"val": 5', '"val": "5"'),
        GOOD_FACT.replace('"val": 5', '"val": null'),
        GOOD_FACT.replace('"val": 5', '"val": NaN'),
        GOOD_FACT.replace('"val": 5', '"val": Infinity'),
        GOOD_FACT.replace('"end": "2023-12-31"', '"end": "2023-02-30"'),
        GOOD_FACT.replace('"end": "2023-12-31"', '"end": "20231231"'),
        GOOD_FACT.replace('"end": "2023-12-31"', '"end": "2023-12-31", "start": "2024-01-01"'),
        GOOD_FACT.replace("0009990010-24-000002", "bad"),
        GOOD_FACT.replace('"form": "10-K", ', ""),
        GOOD_FACT.replace('"filed": "2024-02-20"', '"filed": "soon"'),
        GOOD_FACT.replace('"fy": 2023', '"fy": "2023"'),
        GOOD_FACT.replace('"fp": "FY"', '"fp": 1'),
        "[1]",
        '"text"',
        GOOD_FACT.replace('"accn": "0009990010-24-000002", ', ""),
    ],
    ids=[
        "val-bool",
        "val-string",
        "val-null",
        "val-nan",
        "val-infinity",
        "impossible-date",
        "compact-date",
        "start-after-end",
        "bad-accession",
        "missing-form",
        "bad-filed",
        "fy-string",
        "fp-number",
        "fact-not-object",
        "fact-string",
        "missing-accn",
    ],
)
def test_malformed_facts_raise_parse_error(fact_text: str) -> None:
    with pytest.raises(ParseError):
        parse_company_facts(_facts_doc_with(fact_text), expected_cik=CIK).facts(
            "us-gaap", "StockholdersEquity", "USD"
        )


def test_structure_errors_in_units_raise_parse_error() -> None:
    doc = _facts_json()
    doc["facts"]["us-gaap"]["Assets"]["units"] = {"USD": "not-a-list"}  # type: ignore[index]
    with pytest.raises(ParseError):
        parse_company_facts(_dump(doc), expected_cik=CIK)
    doc = _facts_json()
    del doc["facts"]["us-gaap"]["Assets"]["units"]  # type: ignore[attr-defined]
    with pytest.raises(ParseError):
        parse_company_facts(_dump(doc), expected_cik=CIK)
    doc = _facts_json()
    doc["facts"]["us-gaap"] = ["x"]  # type: ignore[index]
    with pytest.raises(ParseError):
        parse_company_facts(_dump(doc), expected_cik=CIK)


# ----------------------------------------------------------------------------------------------
# companyconcept
# ----------------------------------------------------------------------------------------------


def test_companyconcept_fixture_parses() -> None:
    doc = parse_company_concept(
        fixture_bytes(f"companyconcept_StockholdersEquity_CIK{CIK}.json"),
        expected_cik=CIK,
        taxonomy="us-gaap",
        tag="StockholdersEquity",
    )
    assert doc.kind == "companyconcept"
    assert doc.fact_count == 8
    assert doc.concept_count == 1
    assert len(doc.facts("us-gaap", "StockholdersEquity", "USD")) == 8
    with pytest.raises(ConceptNotFoundError):
        doc.facts("us-gaap", "Assets", "USD")


def test_companyconcept_must_match_the_request() -> None:
    payload = fixture_bytes(f"companyconcept_StockholdersEquity_CIK{CIK}.json")
    with pytest.raises(ParseError, match="tag differs"):
        parse_company_concept(payload, expected_cik=CIK, taxonomy="us-gaap", tag="Assets")
    with pytest.raises(ParseError, match="taxonomy differs"):
        parse_company_concept(payload, expected_cik=CIK, taxonomy="dei", tag="StockholdersEquity")
    with pytest.raises(ParseError, match="another entity"):
        parse_company_concept(
            payload, expected_cik="320193", taxonomy="us-gaap", tag="StockholdersEquity"
        )
    with pytest.raises(ParseError):
        parse_company_concept(b"{", expected_cik=CIK, taxonomy="us-gaap", tag="StockholdersEquity")
