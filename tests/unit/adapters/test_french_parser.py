"""French CSV/ZIP parser: block boundaries, months, decimals, missing codes, release id."""

from __future__ import annotations

import re
import zipfile
from datetime import date
from pathlib import Path
from types import ModuleType

import polars as pl
import pytest

from aiquant.adapters import french
from aiquant.adapters.errors import ParseError, QuarantinedBlockError, UnitsError
from aiquant.adapters.french import (
    FrenchFileSpec,
    parse_french_csv,
    parse_french_zip,
    parse_missing_codes,
    parse_release_line,
)
from aiquant.adapters.units import ValueUnit, percent_to_decimal

CODES = (-99.99, -999.0)

THREE_SPEC = FrenchFileSpec(
    "SYN_ThreeFactors.zip", "SYN_ThreeFactors.csv", ("Mkt-RF", "SMB", "HML", "RF")
)
MOM_SPEC = FrenchFileSpec("SYN_Momentum.zip", "SYN_Momentum.csv", ("Mom",))
SIX_COLUMNS = (
    "SMALL LoPRIOR",
    "ME1 PRIOR2",
    "SMALL HiPRIOR",
    "BIG LoPRIOR",
    "ME2 PRIOR2",
    "BIG HiPRIOR",
)
SIX_SPEC = FrenchFileSpec("SYN_SixPortfolios.zip", "SYN_SixPortfolios.csv", SIX_COLUMNS)

MINIMAL = (
    "This file was created using the 209901 CRSP database.\n"
    "\n"
    ",A,B\n"
    "209801,   1.00,   2.00\n"
    "209802,   3.00,   4.00\n"
    "\n"
    "Copyright 2099 Synthetic\n"
)


# ------------------------------------------------------------------ section boundaries


def test_three_factor_layout_blocks(syn: ModuleType) -> None:
    parsed = parse_french_csv(syn.three_factor_csv(), fallback_missing_codes=CODES)
    assert [b.title for b in parsed.blocks] == ["", "Annual Factors: January-December"]
    monthly, annual = parsed.blocks
    assert (monthly.frequency, annual.frequency) == ("monthly", "annual")
    assert monthly.columns == ("Mkt-RF", "SMB", "HML", "RF")
    assert (monthly.first_key, monthly.last_key, monthly.row_count) == ("209801", "209805", 4)
    assert (annual.first_key, annual.last_key, annual.row_count) == ("2098", "2099", 2)
    assert monthly.frame.schema == pl.Schema(
        {
            "month": pl.Date,
            "Mkt-RF": pl.Float64,
            "SMB": pl.Float64,
            "HML": pl.Float64,
            "RF": pl.Float64,
        }
    )
    assert annual.frame.schema["year"] == pl.Int32
    assert parsed.row_count == 6
    assert parsed.copyright_line == "Copyright 2099 Synthetic Fixture Author"
    assert "fictional numbers" in parsed.preamble
    assert monthly.header_line == 5


def test_month_is_first_of_month_date(syn: ModuleType) -> None:
    monthly = parse_french_csv(syn.three_factor_csv(), fallback_missing_codes=CODES).blocks[0]
    assert monthly.frame["month"].to_list() == [
        date(2098, 1, 1),
        date(2098, 2, 1),
        date(2098, 3, 1),
        date(2098, 5, 1),
    ]


def test_gap_months_are_reported_not_filled(syn: ModuleType) -> None:
    monthly = parse_french_csv(syn.three_factor_csv(), fallback_missing_codes=CODES).blocks[0]
    assert monthly.gap_count == 1  # 209804 is absent: preserved as a gap, never invented
    assert monthly.frame.height == 4


def test_two_line_title_and_file_preamble(syn: ModuleType) -> None:
    parsed = parse_french_csv(syn.momentum_csv())
    assert [b.title for b in parsed.blocks] == ["", "Annual Factors: January-December"]
    assert "Missing data are indicated by -99.99 or -999." in parsed.preamble
    assert parsed.blocks[1].slug == "annual_factors_january_december"
    assert parsed.blocks[0].slug == "monthly"


def test_six_portfolio_layout_keeps_each_title_and_unit(syn: ModuleType) -> None:
    parsed = parse_french_csv(syn.six_portfolio_csv())
    titles = [b.title for b in parsed.blocks]
    assert titles == [
        "Average Value Weighted Returns -- Monthly",
        "Average Equal Weighted Returns -- Monthly",
        "Average Value Weighted Returns -- Annual",
        "Average Equal Weighted Returns -- Annual",
        "Number of Firms in Portfolios",
        "Average Firm Size",
        "Equally-Weighted Average of Prior Returns",
        "Value-Weighted Average of Prior Returns",
    ]
    assert [b.frequency for b in parsed.blocks] == ["monthly"] * 2 + ["annual"] * 2 + [
        "monthly"
    ] * 4
    assert [b.unit_kind for b in parsed.blocks] == [
        "return_percent",
        "return_percent",
        "return_percent",
        "return_percent",
        "count",
        "unspecified",
        "return_percent",
        "return_percent",
    ]
    assert [b.unit for b in parsed.blocks] == [
        ValueUnit.DECIMAL,
        ValueUnit.DECIMAL,
        ValueUnit.DECIMAL,
        ValueUnit.DECIMAL,
        ValueUnit.COUNT,
        ValueUnit.UNSPECIFIED,
        ValueUnit.DECIMAL,
        ValueUnit.DECIMAL,
    ]
    assert parsed.row_count == 4 + 4 + 1 + 1 + 4 + 4 + 4 + 4
    assert parsed.block("number_of_firms_in_portfolios").frame.schema["BIG HiPRIOR"] == pl.Int64
    assert parsed.release_id == "209901"


def test_equal_weight_blocks_with_ragged_rows_are_quarantined_positional_only(
    syn: ModuleType,
) -> None:
    parsed = parse_french_csv(syn.six_portfolio_csv())
    ew = parsed.block("average_equal_weighted_returns_monthly")
    assert ew.field_count_histogram == ((7, 2), (8, 2))
    assert ew.layout_anomaly is not None
    assert "UNKNOWN" in ew.layout_anomaly
    assert ew.quarantined
    # only raw positional columns: no header-derived names, no guessed mapping
    assert ew.columns == tuple(f"field_{k}" for k in range(1, 9))
    assert ew.header_columns == (
        "SMALL LoPRIOR",
        "ME1 PRIOR2",
        "SMALL HiPRIOR",
        "BIG LoPRIOR",
        "ME2 PRIOR2",
        "BIG HiPRIOR",
    )
    positional = ew.get_frame(allow_quarantined=True)
    assert positional.columns == ["month", *ew.columns]
    for header_name in ew.header_columns:
        assert header_name not in positional.columns
    # rows with 7 fields: the 8th value is null with reason schema_error, never 0
    assert positional["field_8"].to_list()[2:] == [None, None]
    structural = ew.missing.filter(pl.col("reason") == "schema_error")
    assert structural["column"].to_list() == ["field_8", "field_8"]
    assert structural["key"].to_list() == ["209803", "209804"]
    # positional field 1 is the first raw value (1.10 percent) converted exactly once
    assert positional["field_1"][0] == 1.10 / 100.0
    assert positional["field_8"][0] == 8.10 / 100.0
    annual = parsed.block("average_equal_weighted_returns_annual")
    assert annual.quarantined
    assert annual.columns == tuple(f"field_{k}" for k in range(1, 9))


def test_quarantined_block_cannot_be_read_by_header_name(syn: ModuleType) -> None:
    ew = parse_french_csv(syn.six_portfolio_csv()).block("average_equal_weighted_returns_monthly")
    with pytest.raises(QuarantinedBlockError, match="quarantined"):
        _ = ew.frame
    with pytest.raises(QuarantinedBlockError):
        _ = ew.values
    with pytest.raises(QuarantinedBlockError):
        ew.get_frame()
    with pytest.raises(QuarantinedBlockError):
        ew.get_values(allow_quarantined=False)
    # metadata that carries no values stays readable
    assert ew.unit is ValueUnit.DECIMAL
    assert ew.row_count == 4
    assert ew.get_values(allow_quarantined=True).unit is ValueUnit.DECIMAL
    # name-based access is impossible even with the explicit opt-in: only positions exist
    with pytest.raises(pl.exceptions.ColumnNotFoundError):
        ew.get_frame(allow_quarantined=True)["SMALL LoPRIOR"]


def test_other_blocks_are_unaffected_by_the_quarantine(syn: ModuleType) -> None:
    parsed = parse_french_csv(syn.six_portfolio_csv())
    for slug in (
        "average_value_weighted_returns_monthly",
        "average_value_weighted_returns_annual",
        "number_of_firms_in_portfolios",
        "average_firm_size",
        "equally_weighted_average_of_prior_returns",
        "value_weighted_average_of_prior_returns",
    ):
        block = parsed.block(slug)
        assert not block.quarantined
        assert block.columns == block.header_columns
        assert block.frame["BIG HiPRIOR"].len() == block.row_count
    assert parsed.coverage_note().count("QUARANTINED") == 1
    assert "average_equal_weighted_returns_monthly" in parsed.coverage_note()
    mom = parse_french_csv(syn.momentum_csv(), fallback_missing_codes=CODES)
    assert mom.blocks[0].frame["Mom"].len() == 5


def test_regular_equal_weight_block_keeps_its_header_names() -> None:
    text = (
        "This file was created using the 209901 CRSP database.\n"
        "\n"
        "  Average Equal Weighted Returns -- Monthly\n"
        ",SMALL LoPRIOR,ME1 PRIOR2,SMALL HiPRIOR,BIG LoPRIOR,ME2 PRIOR2,BIG HiPRIOR\n"
        "209801,   1.10,   2.10,   3.10,   4.10,   5.10,   6.10\n"
        "209802,  -1.10,  -2.10,  -3.10,  -4.10,  -5.10,  -6.10\n"
        "\n"
        "Copyright 2099 Synthetic\n"
    )
    ew = parse_french_csv(text).block("average_equal_weighted_returns_monthly")
    assert ew.field_count_histogram == ((6, 2),)
    assert not ew.quarantined
    assert ew.layout_anomaly is None
    assert ew.frame["SMALL LoPRIOR"][0] == 1.10 / 100.0  # named access when the layout is regular


def test_value_weight_block_is_not_flagged(syn: ModuleType) -> None:
    vw = parse_french_csv(syn.six_portfolio_csv()).block("average_value_weighted_returns_monthly")
    assert vw.columns == vw.header_columns
    assert not vw.quarantined
    assert vw.layout_anomaly is None
    assert vw.field_count_histogram == ((6, 4),)


def test_ragged_rows_elsewhere_raise() -> None:
    text = MINIMAL.replace("3.00,   4.00", "3.00,   4.00,   5.00")
    with pytest.raises(ParseError, match="3 fields, header has 2"):
        parse_french_csv(text)


def test_crlf_and_lf_parse_identically(syn: ModuleType) -> None:
    crlf = syn.three_factor_csv()
    lf = crlf.replace("\r\n", "\n")
    a = parse_french_csv(crlf, fallback_missing_codes=CODES)
    b = parse_french_csv(lf, fallback_missing_codes=CODES)
    assert a.preamble == b.preamble
    for x, y in zip(a.blocks, b.blocks, strict=True):
        assert x.frame.equals(y.frame)
        assert x.title == y.title


# ------------------------------------------------------------------ decimals


def test_decimal_conversion_happens_exactly_once(syn: ModuleType) -> None:
    monthly = parse_french_csv(syn.three_factor_csv(), fallback_missing_codes=CODES).blocks[0]
    assert monthly.values.unit is ValueUnit.DECIMAL
    assert monthly.frame["Mkt-RF"].to_list() == [
        1.0 / 100.0,
        4.0 / 100.0,
        -10.0 / 100.0,
        2.0 / 100.0,
    ]
    with pytest.raises(UnitsError):
        percent_to_decimal(monthly.values)


def test_counts_and_sizes_are_not_scaled(syn: ModuleType) -> None:
    parsed = parse_french_csv(syn.six_portfolio_csv())
    counts = parsed.block("number_of_firms_in_portfolios").frame
    assert counts["SMALL LoPRIOR"].to_list() == [111, 112, 113, 114]
    sizes = parsed.block("average_firm_size").frame
    assert sizes["BIG HiPRIOR"][0] == 134.10


# ------------------------------------------------------------------ missing codes


def test_missing_code_from_fallback_becomes_null_with_reason_unknown(syn: ModuleType) -> None:
    parsed = parse_french_csv(syn.three_factor_csv(), fallback_missing_codes=CODES)
    assert parsed.missing_codes_source == "data_library_note"
    monthly = parsed.blocks[0]
    assert monthly.frame["HML"].to_list() == [3.0 / 100.0, None, 1.5 / 100.0, 0.5 / 100.0]
    assert monthly.frame["HML"][1] is None  # missing is never zero
    assert monthly.missing.to_dicts() == [
        {"key": "209802", "column": "HML", "raw_value": -99.99, "reason": "unknown"}
    ]


def test_missing_code_from_file_preamble_both_codes(syn: ModuleType) -> None:
    parsed = parse_french_csv(syn.momentum_csv())
    assert parsed.missing_codes_source == "file_preamble"
    assert parsed.missing_codes == (-99.99, -999.0)
    mom = parsed.blocks[0]
    assert mom.frame["Mom"].to_list() == [
        0.5 / 100.0,
        -1.25 / 100.0,
        None,
        3.0 / 100.0,
        -2.0 / 100.0,
    ]
    assert mom.missing.to_dicts() == [
        {"key": "209803", "column": "Mom", "raw_value": -999.0, "reason": "unknown"}
    ]


def test_missing_code_in_count_block(syn: ModuleType) -> None:
    counts = parse_french_csv(syn.six_portfolio_csv()).block("number_of_firms_in_portfolios")
    assert counts.frame["ME1 PRIOR2"].to_list() == [78, None, 80, 81]
    assert counts.missing["raw_value"].to_list() == [-999.0]


def test_unconfirmed_code_raises_instead_of_being_guessed(syn: ModuleType) -> None:
    with pytest.raises(ParseError, match="not confirmed"):
        parse_french_csv(syn.three_factor_csv())  # no preamble sentence, no fallback


def test_preamble_codes_override_fallback_source() -> None:
    text = MINIMAL.replace("\n\n,A,B", "\nMissing data are indicated by -99.99 or -999.\n\n,A,B", 1)
    parsed = parse_french_csv(text, fallback_missing_codes=(-1.0,))
    assert parsed.missing_codes_source == "file_preamble"
    assert parsed.missing_codes == (-99.99, -999.0)


def test_no_codes_anywhere_means_source_none() -> None:
    parsed = parse_french_csv(MINIMAL)
    assert parsed.missing_codes == ()
    assert parsed.missing_codes_source == "none"


@pytest.mark.parametrize("token", ["-100.00", "-250.5"])
def test_return_at_or_below_minus_100_percent_raises(token: str) -> None:
    with pytest.raises(ParseError, match="-100"):
        parse_french_csv(MINIMAL.replace("3.00", token, 1))


def test_negative_count_raises(syn: ModuleType) -> None:
    text = syn.six_portfolio_csv().replace("   111,", "    -5,", 1)
    with pytest.raises(ParseError, match="negative"):
        parse_french_csv(text)


def test_parse_missing_codes_is_whitespace_insensitive() -> None:
    assert parse_missing_codes("Missing data are\n   indicated by -99.99 or -999.") == (
        -99.99,
        -999.0,
    )
    assert parse_missing_codes("nothing here") is None


# ------------------------------------------------------------------ release id and metadata


@pytest.mark.parametrize(
    "line",
    [
        "This file was created using the 202608 CRSP database.  It",
        "This file was created by using the 202608 CRSP database.",
    ],
)
def test_release_id_both_phrasings(line: str) -> None:
    assert parse_release_line("noise\n" + line + "\nmore") == ("202608", line)


def test_release_id_absent_raises() -> None:
    with pytest.raises(ParseError, match="release line"):
        parse_release_line("This file was created yesterday.")
    with pytest.raises(ParseError, match="release line"):
        parse_french_csv(MINIMAL.replace("209901 CRSP database", "unknown source"))


def test_release_id_in_coverage_note(syn: ModuleType) -> None:
    parsed = parse_french_csv(syn.three_factor_csv(), fallback_missing_codes=CODES)
    assert parsed.release_id == "209901"
    note = parsed.coverage_note()
    assert note.startswith("measured after parse: 2098-01..2098-05 monthly")
    assert "release 209901 CRSP database" in note
    assert "annual 2098..2099" in note


# ------------------------------------------------------------------ layout violations


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        ("209802,", "209813,", "invalid month"),
        ("209802,   3.00", "209802,   x.00", "non-numeric"),
        ("209802,   3.00", "209802,   nan", "non-finite"),
        ("209802,   3.00,   4.00", "209802,   3.00", "1 fields"),
        ("209802,", "209801,", "strictly increasing"),
    ],
)
def test_layout_violations_raise(old: str, new: str, match: str) -> None:
    with pytest.raises(ParseError, match=match):
        parse_french_csv(MINIMAL.replace(old, new, 1))


def test_unknown_block_title_raises_rather_than_guessing_units() -> None:
    text = MINIMAL.replace("\n\n,A,B", "\n\nSurprise Table\n,A,B", 1)
    with pytest.raises(ParseError, match="unknown block title"):
        parse_french_csv(text)


def test_untitled_block_after_the_first_raises() -> None:
    text = MINIMAL.replace("\nCopyright", "\n,A,B\n209901,   1.00,   2.00\n\nCopyright", 1).replace(
        "209802,   3.00,   4.00\n\n,A", "209802,   3.00,   4.00\n\n,A"
    )
    with pytest.raises(ParseError, match="untitled"):
        parse_french_csv(text)


def test_title_frequency_mismatch_raises(syn: ModuleType) -> None:
    text = syn.six_portfolio_csv().replace(
        "Average Value Weighted Returns -- Annual", "Average Value Weighted Returns -- Monthly"
    )
    with pytest.raises(ParseError, match="title says monthly"):
        parse_french_csv(text)


def test_duplicate_titles_raise(syn: ModuleType) -> None:
    text = syn.six_portfolio_csv().replace("Number of Firms in Portfolios", "Average Firm Size")
    with pytest.raises(ParseError, match="duplicate block title"):
        parse_french_csv(text)


def test_missing_copyright_line_means_truncated_file() -> None:
    with pytest.raises(ParseError, match="Copyright"):
        parse_french_csv(MINIMAL.replace("Copyright 2099 Synthetic\n", ""))


def test_unexpected_trailing_text_raises() -> None:
    with pytest.raises(ParseError, match="Copyright"):
        parse_french_csv(MINIMAL + "stray text\n")


def test_header_without_blank_line_after_data_raises() -> None:
    text = MINIMAL.replace("209802,   3.00,   4.00\n\n", "209802,   3.00,   4.00\n,A,B\n", 1)
    with pytest.raises(ParseError, match="header without a preceding blank"):
        parse_french_csv(text)


def test_text_directly_after_data_raises() -> None:
    text = MINIMAL.replace("209802,   3.00,   4.00\n\n", "209802,   3.00,   4.00\nnote\n\n", 1)
    with pytest.raises(ParseError, match="text directly after data"):
        parse_french_csv(text)


def test_data_row_outside_block_raises() -> None:
    with pytest.raises(ParseError, match="outside any block"):
        parse_french_csv("209801,   1.00\n")


def test_no_block_header_raises() -> None:
    with pytest.raises(ParseError, match="no block header"):
        parse_french_csv("just text\n")


def test_block_without_rows_raises() -> None:
    text = MINIMAL.replace("209801,   1.00,   2.00\n209802,   3.00,   4.00\n", "")
    with pytest.raises(ParseError, match="no data rows"):
        parse_french_csv(text)


@pytest.mark.parametrize("header", [",A,A", ",A,", "A,B"])
def test_bad_headers_raise(header: str) -> None:
    text = MINIMAL.replace(",A,B", header, 1)
    with pytest.raises(ParseError):
        parse_french_csv(text)


def test_column_named_like_key_raises() -> None:
    with pytest.raises(ParseError, match="collides"):
        parse_french_csv(MINIMAL.replace(",A,B", ",month,B", 1))


def test_key_width_change_inside_block_raises() -> None:
    with pytest.raises(ParseError, match="key width"):
        parse_french_csv(MINIMAL.replace("209802,", "  2098,", 1))


# ------------------------------------------------------------------ ZIP handling


def test_parse_zip_in_memory(syn: ModuleType) -> None:
    payload = syn.make_zip("SYN_Momentum.csv", syn.momentum_csv())
    parsed = parse_french_zip(payload, MOM_SPEC)
    assert parsed.zip_name == "SYN_Momentum.zip"
    assert parsed.csv_name == "SYN_Momentum.csv"
    assert parsed.row_count == 6


def test_committed_synthetic_zips_parse(synthetic_dir: Path) -> None:
    three = parse_french_zip(
        (synthetic_dir / "SYN_ThreeFactors.zip").read_bytes(),
        THREE_SPEC,
        fallback_missing_codes=CODES,
    )
    assert three.release_id == "209901"
    six = parse_french_zip((synthetic_dir / "SYN_SixPortfolios.zip").read_bytes(), SIX_SPEC)
    assert len(six.blocks) == 8


def test_zip_is_not_extracted_to_disk(
    syn: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = syn.make_zip("SYN_Momentum.csv", syn.momentum_csv())

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("ZipFile.extract/extractall must never be called")

    monkeypatch.setattr(zipfile.ZipFile, "extract", forbidden)
    monkeypatch.setattr(zipfile.ZipFile, "extractall", forbidden)
    monkeypatch.chdir(tmp_path)
    parse_french_zip(payload, MOM_SPEC)
    assert list(tmp_path.iterdir()) == []  # nothing written to the working directory


def test_source_never_calls_extract() -> None:
    source = Path(french.__file__).read_text(encoding="utf-8")
    assert re.search(r"\.extract(all)?\(", source) is None


def test_zip_with_wrong_member_name_is_rejected(syn: ModuleType) -> None:
    payload = syn.make_zip("other.csv", syn.momentum_csv())
    with pytest.raises(ParseError, match="unexpected member name"):
        parse_french_zip(payload, MOM_SPEC)


@pytest.mark.parametrize(
    "name", ["../SYN_Momentum.csv", "/abs/SYN_Momentum.csv", "dir/SYN_Momentum.csv"]
)
def test_zip_with_path_like_member_is_rejected(syn: ModuleType, name: str) -> None:
    spec = FrenchFileSpec("x.zip", name, ("Mom",))
    payload = syn.make_zip(name, syn.momentum_csv())
    with pytest.raises(ParseError, match="unexpected member name"):
        parse_french_zip(payload, spec)


def test_zip_with_two_members_is_rejected(syn: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "two.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("SYN_Momentum.csv", syn.momentum_csv())
        archive.writestr("extra.txt", "x")
    with pytest.raises(ParseError, match="exactly one member"):
        parse_french_zip(path.read_bytes(), MOM_SPEC)


def test_not_a_zip_is_rejected() -> None:
    with pytest.raises(ParseError, match="not a ZIP"):
        parse_french_zip(b"not a zip", MOM_SPEC)


def test_oversize_member_is_rejected(syn: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = syn.make_zip("SYN_Momentum.csv", syn.momentum_csv())
    monkeypatch.setattr(french, "MAX_UNCOMPRESSED_BYTES", 10)
    with pytest.raises(ParseError, match="too large"):
        parse_french_zip(payload, MOM_SPEC)


def test_non_text_member_is_rejected(syn: ModuleType) -> None:
    payload = syn.make_zip("SYN_Momentum.csv", "x")
    # replace the text by invalid UTF-8 bytes while keeping a valid archive
    import io

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("SYN_Momentum.csv", b"\xff\xfe\x00bad")
    assert payload != buffer.getvalue()
    with pytest.raises(ParseError, match="UTF-8"):
        parse_french_zip(buffer.getvalue(), MOM_SPEC)


def test_first_block_column_mismatch_is_rejected(syn: ModuleType) -> None:
    payload = syn.make_zip("SYN_Momentum.csv", syn.momentum_csv())
    spec = FrenchFileSpec("SYN_Momentum.zip", "SYN_Momentum.csv", ("Mkt-RF",))
    with pytest.raises(ParseError, match="first block columns"):
        parse_french_zip(payload, spec)
