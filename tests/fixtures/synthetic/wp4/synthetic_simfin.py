"""Deterministic SYNTHETIC SimFin tables for the offline WP4 tests (fictional values only).

The layout mimics the real FREE-tier export measured on 2026-10-04 (``real_headers.json``):
semicolon separator, CRLF line endings, empty field = no value, ISO dates, integer statement
values, quoted multi-line Business Summary in the companies file, one single-member ZIP per
table. Every name, identifier and number below is invented; none is a vendor value.

Run ``python synthetic_simfin.py --write`` to regenerate the committed CSV files (a test checks
that they equal the builder output).

Fictional universe (SimFinId, ticker): 9000001 ZZAA, 9000002 ZZBB, 9000003 ZZCC (two missing
quotes), 9000004 ZZBK (bank), 9000005 ZZIN (insurer), 9000006 ZZDA and 9000007 ZZDB (two share
classes, one CIK), 9000008 ZZOLD and 9000009 ZZNEW (renamed: identical closes on common dates),
9000010 ZZGONE (price series ends early), 9000011 ZZLATE (starts late), 9000012 ZZNOPX (statements
only; its FY2022 Publish Date precedes the period end by a month), 9000013 (no ticker),
9000014 ZZNCA and 9000015 ZZNCB (one CIK, interleaved dates, no common date).
"""

from __future__ import annotations

import csv
import io
import json
import sys
import zipfile
from collections.abc import Callable
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
_SESSIONS_2024 = [
    date(2024, 1, d)
    for d in (2, 3, 4, 5, 8, 9, 10, 11, 12, 16, 17, 18, 19, 22, 23, 24, 25, 26, 29, 30, 31)
] + [date(2024, 2, d) for d in (1, 2, 5, 6)]
SESSIONS: list[date] = _SESSIONS_2024
FIRST_DATE = SESSIONS[0]
LAST_DATE = SESSIONS[-1]

#: logical table name -> csv member name (the real vendor names)
MEMBERS: dict[str, str] = {
    "companies": "us-companies.csv",
    "industries": "industries.csv",
    "shareprices_daily": "us-shareprices-daily.csv",
    "income_annual": "us-income-annual.csv",
    "balance_annual": "us-balance-annual.csv",
    "income_banks_annual": "us-income-banks-annual.csv",
    "balance_banks_annual": "us-balance-banks-annual.csv",
    "income_insurance_annual": "us-income-insurance-annual.csv",
    "balance_insurance_annual": "us-balance-insurance-annual.csv",
}


def real_headers() -> dict[str, list[str]]:
    """Headers of the real export (measured), keyed by logical table name."""
    data = json.loads((HERE / "real_headers.json").read_text("utf-8"))
    return {name: list(entry["header"]) for name, entry in data["tables"].items()}


def _csv_text(header: list[str], rows: list[list[str]]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue()


def _fmt_price(value: float) -> str:
    return f"{value:.2f}"


# --- companies and industries -----------------------------------------------------------------

_INDUSTRIES = [
    ["100001", "Industrial Products", "Industrials"],
    ["100003", "Banks", "Financial Services"],
    ["100004", "Insurance", "Financial Services"],
    ["100005", "Software", "Technology"],
]

# (simfin_id, ticker, name, cik, industry id, isin)
_COMPANIES: list[tuple[int, str | None, str, int | None, int, str | None]] = [
    (9000001, "ZZAA", "Fictional Alpha Corp", 9100001, 100001, "FICT00000001"),
    (9000002, "ZZBB", "Fictional Beta Industries", 9100002, 100005, "FICT00000002"),
    (9000003, "ZZCC", "Fictional Gamma Works", 9100003, 100001, "FICT00000003"),
    (9000004, "ZZBK", "Fictional Bank Holdings", 9100004, 100003, "FICT00000004"),
    (9000005, "ZZIN", "Fictional Insurance Group", 9100005, 100004, "FICT00000005"),
    (9000006, "ZZDA", "Fictional Dual Class A", 9100006, 100001, "FICT00000006"),
    (9000007, "ZZDB", "Fictional Dual Class B", 9100006, 100001, "FICT00000007"),
    (9000008, "ZZOLD", "Fictional Old Name Inc", 9100008, 100005, "FICT00000008"),
    (9000009, "ZZNEW", "Fictional New Name Inc", 9100008, 100005, "FICT00000009"),
    (9000010, "ZZGONE", "Fictional Gone Corp", 9100010, 100001, "FICT00000010"),
    (9000011, "ZZLATE", "Fictional Late Listing", 9100011, 100005, "FICT00000011"),
    (9000012, "ZZNOPX", "Fictional No Price Ltd", 9100012, 100001, "FICT00000012"),
    (9000013, None, "Fictional Tickerless", 9100013, 100001, None),
    (9000014, "ZZNCA", "Fictional Interleaved A", 9100014, 100001, "FICT00000014"),
    (9000015, "ZZNCB", "Fictional Interleaved B", 9100014, 100001, "FICT00000015"),
]


def companies_rows() -> list[list[str]]:
    rows: list[list[str]] = []
    for sid, ticker, name, cik, industry, isin in _COMPANIES:
        summary = (
            f'{name} is a fictional company.\r\nIt makes nothing; it serves tests; quotes "ok".'
        )
        rows.append(
            [
                ticker or "",
                str(sid),
                name,
                str(industry),
                isin or "",
                "12",
                str(100 + sid % 1000),
                summary,
                "us",
                "" if cik is None else str(cik),
                "USD",
            ]
        )
    return rows


# --- prices -----------------------------------------------------------------------------------


def _bars(
    sid: int,
    ticker: str,
    *,
    base_cents: int,
    step_cents: int,
    dates: list[date],
    dividends: dict[date, str] | None = None,
    zero_no_trade: date | None = None,
    zero_with_volume: date | None = None,
    shares: int | None = None,
) -> list[list[str]]:
    rows: list[list[str]] = []
    for i, day in enumerate(dates):
        close = (base_cents + step_cents * i) / 100.0
        open_ = close - 0.05
        high = close + 0.50
        low = close - 0.60
        volume = 1000 + 10 * i
        if day == zero_no_trade:
            open_ = high = low = close = 0.0
            volume = 0
        if day == zero_with_volume:
            open_ = high = low = close = 0.0
        adj = close * 0.99
        rows.append(
            [
                ticker,
                str(sid),
                day.isoformat(),
                _fmt_price(open_),
                _fmt_price(high),
                _fmt_price(low),
                _fmt_price(close),
                _fmt_price(adj),
                str(volume),
                (dividends or {}).get(day, ""),
                "" if shares is None else str(shares),
            ]
        )
    return rows


def shareprices_rows() -> list[list[str]]:
    full = SESSIONS
    rows: list[list[str]] = []
    rows += _bars(
        9000001,
        "ZZAA",
        base_cents=2000,
        step_cents=11,
        dates=full,
        dividends={date(2024, 1, 18): "0.25"},
        shares=5000000,
    )
    rows += _bars(9000002, "ZZBB", base_cents=3500, step_cents=-7, dates=full, shares=7000000)
    rows += _bars(
        9000003,
        "ZZCC",
        base_cents=1500,
        step_cents=5,
        dates=full,
        zero_no_trade=date(2024, 1, 10),
        zero_with_volume=date(2024, 1, 11),
        shares=3000000,
    )
    rows += _bars(9000004, "ZZBK", base_cents=4000, step_cents=3, dates=full, shares=9000000)
    rows += _bars(9000005, "ZZIN", base_cents=5000, step_cents=-2, dates=full, shares=2000000)
    rows += _bars(9000006, "ZZDA", base_cents=2500, step_cents=4, dates=full, shares=1000000)
    rows += _bars(9000007, "ZZDB", base_cents=2300, step_cents=6, dates=full, shares=1500000)
    # renamed: the old id is the first 13 sessions, the new id the whole window, identical closes
    old_dates = full[:13]
    rows += _bars(9000008, "ZZOLD", base_cents=800, step_cents=9, dates=old_dates)
    rows += _bars(9000009, "ZZNEW", base_cents=800, step_cents=9, dates=full)
    rows += _bars(9000010, "ZZGONE", base_cents=1200, step_cents=-15, dates=full[:9])
    rows += _bars(9000011, "ZZLATE", base_cents=2200, step_cents=2, dates=full[13:])
    # interleaved CIK: A on sessions 0-2 and 17-19, B on sessions 4-8 (no common date, but the
    # observation spans overlap)
    rows += _bars(9000014, "ZZNCA", base_cents=1000, step_cents=1, dates=full[0:3] + full[17:20])
    rows += _bars(9000015, "ZZNCB", base_cents=1100, step_cents=1, dates=full[4:9])
    rows.sort(key=lambda r: (r[0], r[2]))
    return rows


# --- statements -------------------------------------------------------------------------------

_GENERAL_IDS = (9000001, 9000002, 9000003, 9000006, 9000010, 9000012)
_PERIODS = [
    # (fiscal year, report date, publish date, restated date)
    (2022, date(2022, 12, 31), date(2023, 2, 15), date(2024, 2, 14)),
    (2023, date(2023, 12, 31), date(2024, 2, 14), date(2024, 2, 14)),
]


def _period_dates(sid: int, index: int) -> tuple[int, date, date, date]:
    fiscal_year, report, publish, restated = _PERIODS[index]
    if sid == 9000012 and index == 0:
        publish = date(2022, 12, 1)  # before the period end: a vendor data error
    if sid == 9000010 and index == 0:
        restated = date(2023, 2, 1)  # restated date before the publish date
    return fiscal_year, report, publish, restated


def _int(value: int) -> str:
    return str(value)


def _income_general(sid: int, k: int) -> list[str]:
    revenue = 1_000_000 * (sid % 100 + 10) * (k + 1)
    cogs = -(revenue * 6 // 10)
    gross = revenue + cogs
    sga = -(gross // 4)
    rnd = -(gross // 10)
    opex = sga + rnd
    op_inc = gross + opex
    interest = -(revenue // 100)
    pretax = op_inc + interest
    tax = -(pretax // 5)
    income = pretax + tax
    blank = "" if (sid == 9000003 and k == 0) else _int(rnd)  # one blank cell on purpose
    return [
        _int(5_000_000 + k),
        _int(5_100_000 + k),
        _int(revenue),
        _int(cogs),
        _int(gross),
        _int(opex),
        _int(sga),
        blank,
        "",
        _int(op_inc),
        "",
        _int(interest),
        _int(pretax),
        "",
        _int(pretax),
        _int(tax),
        _int(income),
        "",
        _int(income),
        _int(income),
    ]


def _balance_general(sid: int, k: int) -> list[str]:
    assets = 5_000_000 * (sid % 100 + 10) * (k + 1)
    liabilities = assets * 6 // 10
    equity = assets - liabilities
    return [
        _int(5_000_000 + k),
        _int(5_100_000 + k),
        _int(assets // 10),
        _int(assets // 8),
        _int(assets // 9),
        _int(assets // 2),
        _int(assets // 3),
        _int(assets // 20),
        _int(assets // 15),
        _int(assets // 2),
        _int(assets),
        _int(liabilities // 5),
        "",
        _int(liabilities // 2),
        _int(liabilities // 4),
        _int(liabilities // 2),
        _int(liabilities),
        _int(equity // 2),
        "",
        _int(equity // 2),
        _int(equity),
        _int(assets),
    ]


def _statement_rows(
    sids: tuple[int, ...], label: str, lines: Callable[[int, int], list[str]]
) -> list[list[str]]:
    ticker_of = {sid: t for sid, t, *_ in _COMPANIES}
    rows: list[list[str]] = []
    for sid in sids:
        for k in range(2):
            fiscal_year, report, publish, restated = _period_dates(sid, k)
            rows.append(
                [
                    ticker_of[sid] or "",
                    str(sid),
                    "USD",
                    str(fiscal_year),
                    label,
                    report.isoformat(),
                    publish.isoformat(),
                    restated.isoformat(),
                    *lines(sid, k),
                ]
            )
    return rows


def _income_bank(sid: int, k: int) -> list[str]:
    revenue = 40_000_000 * (k + 1)
    return [
        "9000000",
        "9100000",
        _int(revenue),
        _int(-revenue // 20),
        _int(revenue - revenue // 20),
        _int(-revenue // 2),
        _int(revenue // 3),
        "",
        _int(revenue // 3),
        _int(-revenue // 12),
        _int(revenue // 4),
        "",
        _int(revenue // 4),
        _int(revenue // 4),
    ]


def _balance_bank(sid: int, k: int) -> list[str]:
    assets = 900_000_000 * (k + 1)
    liabilities = assets * 9 // 10
    return [
        "9000000",
        "9100000",
        _int(assets // 20),
        _int(assets // 10),
        _int(assets // 5),
        "",
        _int(assets // 2),
        _int(assets // 100),
        _int(assets),
        _int(liabilities * 8 // 10),
        "",
        _int(liabilities // 20),
        _int(liabilities),
        "",
        _int((assets - liabilities) // 2),
        _int(-(assets // 200)),
        _int((assets - liabilities) // 2),
        _int(assets - liabilities),
        _int(assets),
    ]


def _income_insurance(sid: int, k: int) -> list[str]:
    revenue = 25_000_000 * (k + 1)
    return [
        "2000000",
        "2100000",
        _int(revenue),
        _int(-revenue // 2),
        _int(revenue // 5),
        _int(revenue // 5),
        _int(-revenue // 25),
        "",
        _int(revenue // 6),
        "",
        _int(revenue // 6),
        _int(revenue // 6),
    ]


def _balance_insurance(sid: int, k: int) -> list[str]:
    assets = 300_000_000 * (k + 1)
    liabilities = assets * 8 // 10
    return [
        "2000000",
        "2100000",
        _int(assets // 2),
        _int(assets // 10),
        _int(assets // 20),
        _int(assets // 50),
        _int(assets),
        _int(liabilities // 2),
        "",
        _int(liabilities // 10),
        _int(liabilities),
        "",
        "",
        _int(assets // 4),
        _int(-(assets // 100)),
        _int(assets // 10),
        _int(assets - liabilities),
        _int(assets),
    ]


def build_tables() -> dict[str, str]:
    """CSV text per logical table (CRLF, semicolons)."""
    headers = real_headers()
    out: dict[str, str] = {
        "companies": _csv_text(headers["companies"], companies_rows()),
        "industries": _csv_text(headers["industries"], _INDUSTRIES),
        "shareprices_daily": _csv_text(headers["shareprices_daily"], shareprices_rows()),
        "income_annual": _csv_text(
            headers["income_annual"], _statement_rows(_GENERAL_IDS, "FY", _income_general)
        ),
        "balance_annual": _csv_text(
            headers["balance_annual"], _statement_rows(_GENERAL_IDS, "Q4", _balance_general)
        ),
        "income_banks_annual": _csv_text(
            headers["income_banks_annual"], _statement_rows((9000004,), "FY", _income_bank)
        ),
        "balance_banks_annual": _csv_text(
            headers["balance_banks_annual"], _statement_rows((9000004,), "Q4", _balance_bank)
        ),
        "income_insurance_annual": _csv_text(
            headers["income_insurance_annual"], _statement_rows((9000005,), "FY", _income_insurance)
        ),
        "balance_insurance_annual": _csv_text(
            headers["balance_insurance_annual"],
            _statement_rows((9000005,), "Q4", _balance_insurance),
        ),
    }
    return out


def make_zip(member_name: str, text: str) -> bytes:
    """A single-member, deterministic ZIP (fixed timestamp) holding ``text`` as UTF-8."""
    buffer = io.BytesIO()
    info = zipfile.ZipInfo(member_name, date_time=(2026, 10, 4, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()


def write_files() -> None:
    for name, text in build_tables().items():
        (HERE / MEMBERS[name]).write_bytes(text.encode("utf-8"))


if __name__ == "__main__":
    if "--write" in sys.argv:
        write_files()
    else:
        sys.stdout.write("pass --write to regenerate the committed synthetic CSV files\n")
