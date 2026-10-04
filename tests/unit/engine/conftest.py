"""Builders for small valid WP3 scenario documents (parsed-YAML shape: numbers are ``Decimal``)."""

from __future__ import annotations

import copy
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

DATES = ("2024-01-31", "2024-02-01", "2024-02-02", "2024-02-05")


def num(text: str) -> Decimal:
    """A number as the exact YAML loader would produce it."""
    return Decimal(text)


def quote(open_px: str, close_px: str) -> dict[str, Any]:
    return {"open": num(open_px), "close": num(close_px)}


def missing(reason: str = "no_trade") -> dict[str, Any]:
    return {"open": None, "close": None, "missing_reason": reason}


def base_doc() -> dict[str, Any]:
    """One asset ``A``, four sessions, 50 percent target decided on the first session."""
    prices = [("100", "100"), ("100", "110"), ("110", "105"), ("104", "120")]
    return {
        "schema_version": num("1"),
        "scenario": "t",
        "inputs": {
            "currency": "USD",
            "starting_cash": num("1000"),
            "cost_rate": {
                "fee": num("0.0005"),
                "half_spread": num("0.0002"),
                "slippage": num("0.0003"),
                "total": num("0.001"),
            },
            "borrow_rate_daily": num("0"),
            "cash_rate_daily": num("0"),
            "assets": [{"id": "A", "price_basis": "raw"}],
            "sessions": [
                {"date": d, "quotes": {"A": quote(o, c)}}
                for d, (o, c) in zip(DATES, prices, strict=False)
            ],
            "dividends": [],
            "splits": [],
            "terminal_events": [],
            "targets": [{"decision_date": DATES[0], "weights": {"A": num("0.5")}}],
            "fill_overrides": [],
        },
    }


def two_asset_doc() -> dict[str, Any]:
    """Assets ``A`` and ``B``; B trades at 20-ish. Targets 0.4 / 0.3 at the first decision."""
    doc = base_doc()
    inputs = doc["inputs"]
    inputs["assets"].append({"id": "B", "price_basis": "raw"})
    b_prices = [("20", "20"), ("20", "18"), ("19", "24"), ("25", "26")]
    for session, (o, c) in zip(inputs["sessions"], b_prices, strict=False):
        session["quotes"]["B"] = quote(o, c)
    inputs["targets"] = [{"decision_date": DATES[0], "weights": {"A": num("0.4"), "B": num("0.3")}}]
    return doc


@pytest.fixture(scope="session")
def builders() -> SimpleNamespace:
    """Namespace of builder functions (a session fixture so hypothesis tests may use it too)."""
    return SimpleNamespace(
        num=num,
        quote=quote,
        missing=missing,
        base_doc=base_doc,
        two_asset_doc=two_asset_doc,
        copy=copy.deepcopy,
        DATES=DATES,
    )
