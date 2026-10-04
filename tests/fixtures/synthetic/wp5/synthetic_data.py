"""Synthetic (fictional) vendor-format data for the WP5 adapter tests.

Every number here is invented. The files reproduce the LAYOUT quirks of the French Data Library
CSVs (preamble, blank lines, left-padded keys, annual block with a title, several titled blocks,
trailing copyright line, missing codes, ragged equal-weight rows) without containing any real
French, OSAP or JKP row. Run this file as a script to rewrite the committed ``*.zip`` files.

CSV text uses CRLF line endings like the real files. Only ZIPs are committed (git normalizes
text files, which would silently turn CRLF into LF; ZIPs are binary and stay byte-stable).
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

HERE = Path(__file__).parent
RELEASE = "209901"
_CRLF = "\r\n"
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)


def crlf(text: str) -> str:
    """Join lines with CRLF and end with one."""
    return _CRLF.join(text.split("\n")) + _CRLF


def make_zip(member_name: str, text: str) -> bytes:
    """Deterministic single-member ZIP (stored, fixed timestamp): its SHA-256 is stable."""
    info = zipfile.ZipInfo(member_name, date_time=_ZIP_DATE)
    info.compress_type = zipfile.ZIP_STORED
    info.external_attr = 0o644 << 16
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()


def three_factor_csv(*, code_sentence: bool = False, with_code_cell: bool = True) -> str:
    """3-factor-like layout: 3 preamble lines, untitled monthly block, annual block."""
    preamble = (
        f"This file was created using the {RELEASE} CRSP database.\n"
        "Synthetic fixture with fictional numbers, not Fama/French data.\n"
        "The annual rows are fictional too. \n"
    )
    if code_sentence:
        preamble += "Missing data are indicated by -99.99 or -999.\n"
    hml_second = "-99.99" if with_code_cell else "  2.50"
    body = (
        "\n"
        ",Mkt-RF,SMB,HML,RF\n"
        "209801,   1.00,  -2.00,   3.00,   0.10\n"
        f"209802,   4.00,   5.00,  {hml_second:>5},   0.20\n"
        "209803, -10.00,   0.50,   1.50,   0.30\n"
        "209805,   2.00,   1.00,   0.50,   0.10\n"
        "\n"
        " Annual Factors: January-December \n"
        ",Mkt-RF,SMB,HML,RF\n"
        "  2098,  10.00,   1.00,   2.00,   1.00\n"
        "  2099,  -5.00,   2.00,  -1.00,   2.00\n"
        "\n"
        "Copyright 2099 Synthetic Fixture Author\n"
    )
    return crlf(preamble + body)


def five_factor_csv() -> str:
    """5-factor-like layout (column names only; fictional numbers), no code sentence."""
    text = (
        f"This file was created using the {RELEASE} CRSP database.\n"
        "Synthetic fixture with fictional numbers.\n"
        "\n"
        ",Mkt-RF,SMB,HML,RMW,CMA,RF\n"
        "209801,   1.00,  -2.00,   3.00,   0.40,  -0.50,   0.10\n"
        "209802,   2.00,   1.00,  -1.00,   0.20,   0.30,   0.10\n"
        "\n"
        " Annual Factors: January-December \n"
        ",Mkt-RF,SMB,HML,RMW,CMA,RF\n"
        "  2098,   3.00,  -1.00,   2.00,   0.60,  -0.20,   0.20\n"
        "\n"
        "Copyright 2099 Synthetic Fixture Author\n"
    )
    return crlf(text)


def momentum_csv() -> str:
    """Mom-like layout: 12-line preamble with the missing-code sentence, two-line annual title."""
    text = (
        f"This file was created using the {RELEASE} CRSP database.  It\n"
        "contains a fictional momentum factor, built from invented portfolios.\n"
        "Mom    is the average of two fictional high portfolios\n"
        "minus the average of two fictional low portfolios.\n"
        "\n"
        "Missing data are indicated by -99.99 or -999.\n"
        "\n"
        ",Mom\n"
        "209801,   0.50\n"
        "209802,  -1.25\n"
        "209803,  -999\n"
        "209804,   3.00\n"
        "209805,  -2.00\n"
        "\n"
        "Annual Factors:\n"
        "January-December \n"
        ",Mom\n"
        "  2098,   7.00\n"
        "\n"
        "Copyright 2099 Synthetic Fixture Author\n"
    )
    return crlf(text)


_SIX_COLUMNS = ",SMALL LoPRIOR,ME1 PRIOR2,SMALL HiPRIOR,BIG LoPRIOR,ME2 PRIOR2,BIG HiPRIOR"


def six_portfolio_csv() -> str:
    """6-portfolio-like layout: 8 titled blocks incl. ragged equal-weight rows and counts."""
    text = (
        f"This file was created by using the {RELEASE} CRSP database.\n"
        "It contains fictional value-weighted returns.\n"
        "\n"
        "Missing data are indicated by -99.99 or -999.\n"
        "\n"
        "\n"
        "  Average Value Weighted Returns -- Monthly\n"
        f"{_SIX_COLUMNS}\n"
        "209801,   1.00,   2.00,   3.00,   4.00,   5.00,   6.00\n"
        "209802,  -1.00,  -2.00,  -3.00,  -4.00,  -5.00,  -6.00\n"
        "209803,   0.10,   0.20,   0.30,   0.40,   0.50,   0.60\n"
        "209804,   7.00,   8.00,   9.00,  10.00,  11.00,  12.00\n"
        "\n"
        "\n"
        "  Average Equal Weighted Returns -- Monthly\n"
        f"{_SIX_COLUMNS}\n"
        "209801,   1.10,   2.10,   3.10,   4.10,   5.10,   6.10,   7.10,   8.10\n"
        "209802,  -1.10,  -2.10,  -3.10,  -4.10,  -5.10,  -6.10,  -7.10,  -8.10\n"
        "209803,   0.11,   0.21,   0.31,   0.41,   0.51,   0.61,   0.71\n"
        "209804,   7.10,   8.10,   9.10,  10.10,  11.10,  12.10,  13.10\n"
        "\n"
        "\n"
        "  Average Value Weighted Returns -- Annual\n"
        f"{_SIX_COLUMNS}\n"
        "  2098,  10.00,  20.00,  30.00,  40.00,  50.00,  60.00\n"
        "\n"
        "\n"
        "  Average Equal Weighted Returns -- Annual\n"
        f"{_SIX_COLUMNS}\n"
        "  2098,  11.00,  21.00,  31.00,  41.00,  51.00,  61.00,  71.00,  81.00\n"
        "\n"
        "\n"
        "  Number of Firms in Portfolios\n"
        f"{_SIX_COLUMNS}\n"
        "209801,    111,     78,     42,     31,    110,    100\n"
        "209802,    112,   -999,     43,     32,    111,    101\n"
        "209803,    113,     80,     44,     33,    112,    102\n"
        "209804,    114,     81,     45,     34,    113,    103\n"
        "\n"
        "\n"
        "  Average Firm Size\n"
        f"{_SIX_COLUMNS}\n"
        "209801,      4.32,      7.56,      6.89,     48.98,    105.24,    134.10\n"
        "209802,      4.61,      7.83,      7.62,     46.78,     89.30,    147.48\n"
        "209803,      4.40,      7.60,      7.00,     47.00,     90.00,    140.00\n"
        "209804,      4.50,      7.70,      7.10,     47.50,     91.00,    141.00\n"
        "\n"
        "\n"
        "  Equally-Weighted Average of Prior Returns\n"
        f"{_SIX_COLUMNS}\n"
        "209801,    -40.62,     -6.72,     48.76,    -32.25,     -1.72,     29.43\n"
        "209802,    -39.13,     -4.81,     42.57,    -32.47,     -0.38,     28.16\n"
        "209803,    -34.69,      0.10,     52.83,    -23.78,      6.12,     36.87\n"
        "209804,    -30.00,      1.00,     50.00,    -20.00,      5.00,     35.00\n"
        "\n"
        "\n"
        "  Value-Weighted Average of Prior Returns\n"
        f"{_SIX_COLUMNS}\n"
        "209801,    -35.46,     -6.67,     51.00,    -30.24,     -0.50,     30.19\n"
        "209802,    -32.86,     -4.20,     46.05,    -30.08,      0.24,     30.40\n"
        "209803,    -29.61,      1.21,     54.30,    -21.85,      7.57,     42.27\n"
        "209804,    -28.00,      2.00,     50.00,    -20.00,      6.00,     40.00\n"
        "\n"
        "\n"
        "Copyright 2099 Synthetic Fixture Author\n"
    )
    return crlf(text)


def committed_zips() -> dict[str, bytes]:
    """The ZIPs committed next to this file (name -> bytes), rebuilt deterministically."""
    return {
        "SYN_ThreeFactors.zip": make_zip(
            "SYN_ThreeFactors.csv", three_factor_csv(code_sentence=False)
        ),
        "SYN_Momentum.zip": make_zip("SYN_Momentum.csv", momentum_csv()),
        "SYN_SixPortfolios.zip": make_zip("SYN_SixPortfolios.csv", six_portfolio_csv()),
    }


# ---------------------------------------------------------------- French library page

_DETAIL_PATHS = {
    "F-F_Momentum_Factor_CSV.zip": "Data_Library/det_mom_factor.html",
    "F-F_Research_Data_Factors_CSV.zip": "Data_Library/f-f_factors.html",
    "F-F_Research_Data_5_Factors_2x3_CSV.zip": "Data_Library/f-f_5_factors_2x3.html",
    "6_Portfolios_ME_Prior_12_2_CSV.zip": "Data_Library/det_6_port_form_sz_pr_12_2.html",
}


def library_html(*, omit_details_for: str | None = None, omit_zip: str | None = None) -> str:
    """A synthetic data-library page with the listing structure of the real one."""
    rows = []
    for zip_name, detail in _DETAIL_PATHS.items():
        if zip_name == omit_zip:
            continue
        txt = zip_name.replace("_CSV", "_TXT")
        details = (
            ""
            if zip_name == omit_details_for
            else f'&nbsp;<a href="{detail}"><font size="1">Details</font></a>\n'
            f'&nbsp;<a href="{detail[:-5]}_archive.html"><font size="1">Archive</font></a>'
        )
        rows.append(
            f'<b>Listing for {zip_name}</b>\n<a href="ftp/{txt}"><font>TXT</font></a>\n'
            f'<a href="ftp/{zip_name}"><font>CSV</font></a>\n{details}\n<br />\n'
        )
    note = (
        "<p>CRSP's Stock and Indexes Legacy Format (FIZ) files were discontinued after the "
        "December 2099 data release. Beginning with the January 2100 data release, we use the "
        "new CIZ files.</p>\n"
        "<p>We reconstruct the full history of returns each month when we update the portfolios. "
        "(Historical returns can change, for example, if CRSP revises its database.) Missing data "
        "are\n indicated by -99.99 or -999.</p>\n"
    )
    return (
        "<html><head><style>.x{color:red}</style></head><body>\n"
        + note
        + "".join(rows)
        + ("</body></html>")
    )


def detail_html(zip_name: str) -> str:
    """A synthetic detail page."""
    return f"<html><body><p>Synthetic detail page for {zip_name}</p></body></html>"


# ---------------------------------------------------------------- OSAP

OSAP_SIGNALS = (
    "Mom12m",
    "Mom6m",
    "IdioVol3F",
    "RealizedVol",
    "BetaFP",
    "Beta",
    "BM",
    "BMdec",
    "OperProf",
    "GP",
    "AssetGrowth",
    "Investment",
)


def osap_page_html(release: str = "2.0.0", *, omit: str | None = None) -> str:
    """A synthetic OSAP data page with the three Drive links."""
    links = {
        "signal_doc": ("Signal Documentation csv file", "SYNSIGDOC"),
        "ls_wide": (
            "Monthly long-short returns of 212 predictors following OPs (wide csv)",
            "SYNLSWIDE",
        ),
        "ports_full": (
            "All 212 predictor portfolio sort csvs in a single file (still following OPs)",
            "SYNPORTS",
        ),
    }
    anchors = "".join(
        f'<a href="https://drive.google.com/file/d/{fid}/view?usp=drive_link">{text}</a>\n'
        for key, (text, fid) in links.items()
        if key != omit
    )
    return (
        f"<html><body><p>The current data release is version {release} (created with the "
        f"latest code release)</p>\n{anchors}</body></html>"
    )


def osap_signal_doc_csv() -> str:
    """SignalDoc-like CSV with the selected signals plus one extra row."""
    header = (
        "Acronym,Cat.Signal,Predictability in OP,Signal Rep Quality,Authors,Year,LongDescription,"
        "Journal,Cat.Form,Cat.Data,Cat.Economic,SampleStartYear,SampleEndYear,Acronym2,"
        "Evidence Summary,Key Table in OP,Test in OP,Sign,Return,T-Stat,Stock Weight,"
        "LS Quantile,Quantile Filter,Portfolio Period,Start Month,Filter,Notes,Detailed Definition"
    )
    lines = [header]
    for i, acronym in enumerate((*OSAP_SIGNALS, "ExtraSignal")):
        sign = "-1" if i % 2 else "1"
        lines.append(
            f"{acronym},Predictor,x,y,Fictional,2000,Fictional {acronym},J,f,d,e,1990,1999,"
            f"{acronym},s,t,u,{sign},1.0,2.0,EW,0.2,NA,1,6,NA,n,Definition of {acronym}"
        )
    return "\n".join(lines) + "\n"


def osap_ls_wide_csv() -> str:
    """Wide long-short CSV: 3 months, NA for the first month of two signals."""
    cols = (*OSAP_SIGNALS, "ExtraSignal")
    lines = ["date," + ",".join(cols)]
    rows = [("2098-01-30", "NA"), ("2098-02-27", "1.50"), ("2098-03-31", "-2.50")]
    for day, value in rows:
        cells = [value if i < 2 else "0.50" for i in range(len(cols))]
        lines.append(day + "," + ",".join(cells))
    return "\n".join(lines) + "\n"


def osap_ports_csv() -> str:
    """Long-format portfolio CSV with two signals."""
    lines = ["signalname,port,date,ret,signallag,Nlong,Nshort"]
    lines.extend(
        f"{name},01,{day},1.25,0.5,10,0"
        for name in ("AM", "BM")
        for day in ("2098-01-30", "2098-02-27")
    )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- JKP


def jkp_availability_json(*, drop: str | None = None) -> bytes:
    """A synthetic availability manifest listing the names the adapter needs for ``usa``."""
    names = [
        "momentum", "low_risk", "value", "profitability", "investment",
        "ret_12_1", "betabab_1260d", "ivol_capm_252d", "rvol_21d", "be_me", "ope_be", "at_gr1",
        "extra_name",
    ]  # fmt: skip
    if drop is not None:
        names.remove(drop)
    return json.dumps({"factors": {"usa": names, "all_regions": names}}, sort_keys=True).encode()


def jkp_csv(name: str, kind: str, *, label_name: str | None = None, blank_ret: bool = False) -> str:
    """A JKP-like CSV for one theme or factor with three monthly rows."""
    label = label_name or name
    if kind == "theme":
        lines = ["location,name,freq,weighting,n_factors,date,ret"]
        for i, day in enumerate(("2098-01-30", "2098-02-27", "2098-03-31")):
            ret = "" if blank_ret and i == 1 else f"{0.01 * (i + 1):.4f}"
            lines.append(f"usa,{label},monthly,vw_cap,{i + 1},{day},{ret}")
    else:
        lines = ["location,name,freq,weighting,direction,n_stocks,n_stocks_min,date,ret"]
        for i, day in enumerate(("2098-01-30", "2098-02-27", "2098-03-31")):
            ret = "" if blank_ret and i == 1 else f"{-0.02 * (i + 1):.4f}"
            lines.append(f"usa,{label},monthly,vw_cap,1,{300 + i},{100 + i},{day},{ret}")
    return "\n".join(lines) + "\n"


def jkp_zip(name: str, kind: str, **kwargs: object) -> bytes:
    """A deterministic JKP-style ZIP (member name ``[usa]_[name]_[monthly]_[vw_cap].csv``)."""
    text = jkp_csv(name, kind, **kwargs)  # type: ignore[arg-type]
    return make_zip(f"[usa]_[{name}]_[monthly]_[vw_cap].csv", text)


if __name__ == "__main__":
    for file_name, payload in committed_zips().items():
        (HERE / file_name).write_bytes(payload)
