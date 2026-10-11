"""Package init for the PB5 baselines (docstring + re-exports; no rules live here).

[G p.16]: the three fixed crypto baselines (time-series trend, cross-sectional momentum, funding
carry) plus [G p.15]'s venue return benchmark, BTC buy-and-hold and cash, and the [G p.16] baseline
report and freeze. Every rule is frozen before this code existed: `tests/fixtures/hand/pb5/`
(D109) holds the expected values and no module here reads them.
"""

from __future__ import annotations

from aiquant.crypto.baselines.panels import (
    PRODUCTION_SIGNIFICANT_DIGITS,
    BaselineInputs,
    BaselineParameters,
    DailyBar,
    FundingRow,
    HourlyBar,
    InstrumentTerms,
    TargetPrecision,
)

__all__ = [
    "PRODUCTION_SIGNIFICANT_DIGITS",
    "BaselineInputs",
    "BaselineParameters",
    "DailyBar",
    "FundingRow",
    "HourlyBar",
    "InstrumentTerms",
    "TargetPrecision",
]
