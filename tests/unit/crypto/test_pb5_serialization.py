"""The class-7 full-span serialization rule: exact text under the limit, the digest above it.

The real full-span PB5 run compounds price ratios day after day, so a late-span exact value is a
fraction whose terms run to hundreds of thousands of digits: ``str(Fraction)`` raised
``ValueError: Exceeds the limit (200000 digits)`` on the 2,376th-day venue-benchmark equity (both
concurrent runs, while serializing the daily records for the digest), and the quadratic text
conversion made a 634-day probe's report phase run for hours. These tests pin the two properties
the fix must have:

* every value under :data:`~aiquant.crypto.baselines.exact.MAX_FRACTION_CHARS` renders exactly what
  it rendered before — the fixtures' and the earlier runs' bytes cannot move (the fixture-level
  byte comparison is the integration test's job; here the rule itself is pinned);
* every value above it routes to the documented digest form, quickly, and never raises — including
  a >300,000-digit value, which is never converted to text anywhere in these tests.
"""

from __future__ import annotations

import gzip
import json
import time
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

from aiquant.crypto.baselines import daily as daily_module
from aiquant.crypto.baselines import report as report_module
from aiquant.crypto.baselines.exact import (
    MAX_FRACTION_CHARS,
    exact_text,
    exact_text_list,
    exact_text_map,
)
from aiquant.crypto.baselines_cli import FixtureRun, _write_detail
from aiquant.engine.canonical import events_hash
from aiquant.runs.numbers import fraction_bytes_sha256, fraction_sha256, sha256_text

#: A numerator with >300,000 decimal digits (built by exponentiation; never rendered as text).
HUGE: Fraction = Fraction(3**628_000, 7**210_000)
#: Above CPython's int-to-str digit guard (4,300 digits) with the **magnitude** of a real return:
#: the report/packet/detail tests still do exact arithmetic on this value (a variance's square
#: root, a drawdown ratio), which a return-scale value keeps tractable.
PAST_THE_GUARD: Fraction = Fraction(3**10_000 + 1, 3**10_001)


def test_the_threshold_is_the_established_report_convention() -> None:
    assert MAX_FRACTION_CHARS == 200


def test_exact_text_under_the_limit_is_byte_for_byte_the_old_rendering() -> None:
    for value in (Fraction(0), Fraction(8), Fraction(-5, 42), Fraction(33, 130)):
        assert exact_text(value) == str(value)
    # and the boundary itself: exactly 200 characters stays text, 201 switches
    assert len(str(Fraction(10**199))) == MAX_FRACTION_CHARS
    assert exact_text(Fraction(10**199)) == str(Fraction(10**199))
    assert exact_text(Fraction(10**200)) == {"fraction_sha256": fraction_sha256(Fraction(10**200))}


def test_exact_text_above_the_limit_is_the_documented_digest() -> None:
    """A producible-but-long value takes the text digest; an unproducible one the byte digest."""
    long_but_producible = Fraction(10**200)
    assert exact_text(long_but_producible) == {
        "fraction_sha256": sha256_text(str(long_but_producible))
    }
    assert exact_text(PAST_THE_GUARD) == {"fraction_sha256": fraction_bytes_sha256(PAST_THE_GUARD)}


def test_the_route_of_a_full_span_value_is_fast_and_never_raises() -> None:
    """The 300,000-digit case: the routing returns the digest form quickly, and nothing raises."""
    started = time.perf_counter()
    rendered = exact_text(HUGE)
    elapsed = time.perf_counter() - started
    assert isinstance(rendered, dict)  # a str would mean the huge text was built
    assert list(rendered) == ["fraction_sha256"]
    assert len(str(rendered["fraction_sha256"])) == 64
    assert rendered == {"fraction_sha256": fraction_bytes_sha256(HUGE)}
    assert elapsed < 1.0


def test_two_renders_of_one_value_are_identical() -> None:
    """Determinism: the digest form is a pure function of the value (the pair byte-compares)."""
    assert exact_text(HUGE) == exact_text(HUGE)
    assert exact_text_list([HUGE, Fraction(1, 2)]) == [exact_text(HUGE), "1/2"]
    assert exact_text_map({"b": HUGE, "a": Fraction(1, 2)}) == {
        "a": "1/2",
        "b": exact_text(HUGE),
    }


def test_exact_text_map_sorts_its_keys_like_the_rendering_it_replaces() -> None:
    assert list(exact_text_map({"b": Fraction(2), "a": Fraction(1)})) == ["a", "b"]


def _huge_record(equity: Fraction) -> daily_module.DailyBaselineRecord:
    """A benchmark-style daily record whose closing equity is the full-span value."""
    return daily_module.DailyBaselineRecord(
        day=date(2026, 9, 30),
        equity_start_usd=Fraction(100_000),
        equity_end_usd=equity,
        net_return=Fraction(1, 100),
        no_cost_return=Fraction(1, 100),
        gross_pnl_usd=equity - Fraction(100_000),
        funding_usd=Fraction(0),
        trading_costs_usd=Fraction(0),
        fee_usd=Fraction(0),
        half_spread_usd=Fraction(0),
        slippage_impact_usd=Fraction(0),
        gross_exposure=Fraction(1),
        net_exposure=Fraction(1),
        turnover=Fraction(1, 50),
        pretrade_weights={"binance_usdm:BTCUSDT": Fraction(1, 2)},
        turnover_equity_usd=equity,
        cost_scenarios={"x1": Fraction(1, 100), "no_cost": Fraction(1, 100)},
    )


def test_the_daily_record_digest_step_survives_a_full_span_equity() -> None:
    """The crash site: ``as_mapping`` on a >200,000-digit equity, then the book digest."""
    record = _huge_record(HUGE)
    mapping = dict(record.as_mapping())
    assert mapping["equity_end_usd"] == exact_text(HUGE)  # the digest form, never str()
    assert mapping["equity_start_usd"] == "100000"
    assert mapping["turnover"] == "1/50"
    assert mapping["turnover_equity_usd"] == exact_text(HUGE)
    assert mapping["gross_pnl_usd"] == exact_text(HUGE - Fraction(100_000))
    assert mapping["pretrade_weights"] == {"binance_usdm:BTCUSDT": "1/2"}
    assert mapping["cost_scenarios"] == {"no_cost": "1/100", "x1": "1/100"}
    digest = events_hash([mapping])
    assert len(digest) == 64
    assert digest == events_hash([dict(record.as_mapping())])  # deterministic


def _huge_source(days: int = 3) -> report_module.BaselineSource:
    """A source whose turnover, costs and contributions carry the full-span values.

    The return/equity series stays at ordinary return scale (the packet's statistics are taken on
    it); the full-span values ride in the fields a real run fills with compounded-equity terms —
    the turnover, the cost components and the contribution / signed-exposure maps.
    """
    start = Fraction(100_000)
    equity = [start]
    returns: list[Fraction] = []
    for index in range(days):
        step = Fraction(1, 1000 + index)
        returns.append(step)
        equity.append(equity[-1] * (1 + step))
    first_day = date(2026, 9, 1)
    day_list = tuple(first_day + timedelta(days=index) for index in range(days))
    return report_module.BaselineSource(
        name="venue_benchmark",
        label="test",
        denominator_usd=Fraction(1),
        denominator_label="1.0 (a return-space comparator; [G p.15])",
        precision_text="exact",
        starting_equity_usd=start,
        equity_usd=tuple(equity[1:]),
        days=day_list,
        net_returns=tuple(returns),
        no_cost_returns=tuple(returns),
        # the [G p.17] identity closes on every record: gross P&L is the equity step plus the
        # day's charges, so the constructor's own reconciliation check passes
        gross_pnl_usd=tuple(
            equity[index + 1] - equity[index] + PAST_THE_GUARD for index in range(days)
        ),
        funding_usd=tuple(Fraction(0) for _ in range(days)),
        trading_costs_usd=tuple(PAST_THE_GUARD for _ in range(days)),
        gross_exposure=tuple(Fraction(1) for _ in range(days)),
        net_exposure=tuple(Fraction(1) for _ in range(days)),
        turnover=tuple(PAST_THE_GUARD for _ in range(days)),
        cost_components={
            day: {
                "fee": PAST_THE_GUARD,
                "half_spread": Fraction(0),
                "impact": Fraction(0),
            }
            for day in day_list
        },
        contributions={day_list[-1]: {"binance_usdm:BTCUSDT": PAST_THE_GUARD}},
        signed_exposure={day_list[-1]: {"binance_usdm:BTCUSDT": PAST_THE_GUARD}},
        eligible_counts=dict.fromkeys(day_list, 3),
    )


def test_the_published_report_publishes_digest_forms_and_stays_small(tmp_path: Path) -> None:
    """The report path: the source mapping, the packet mapping, ``write_report``, no raise."""
    source = _huge_source()
    report = report_module.baseline_report(
        header={"report": "pb5_crypto_baselines"}, sources=[source]
    )
    mapping = dict(report.sources["venue_benchmark"].as_mapping())
    assert mapping["turnover"][-1] == exact_text(PAST_THE_GUARD)
    assert mapping["daily_net_account_returns"][0] == "1/1000"
    assert mapping["equity_usd"][-1] == exact_text(source.equity_usd[-1])
    packet = dict(report.packets["venue_benchmark"].as_mapping())
    assert packet["turnover"]["total"] == exact_text(PAST_THE_GUARD * 3)
    assert packet["costs_by_component"]["fee"] == exact_text(PAST_THE_GUARD * 3)
    assert packet["instrument_concentration"]["binance_usdm:BTCUSDT"]["contribution"] == (
        exact_text(PAST_THE_GUARD)
    )
    assert packet["long_only_and_short_only_contributions"]["long"] == exact_text(PAST_THE_GUARD)
    json_hash, md_hash = report_module.write_report(report, tmp_path)
    assert len(json_hash) == len(md_hash) == 64
    payload = json.loads((tmp_path / "baselines.json").read_text(encoding="utf-8"))
    baseline = payload["baselines"]["venue_benchmark"]
    assert list(baseline["turnover"][-1]) == ["fraction_sha256"]
    assert baseline["turnover"][-1] == exact_text(PAST_THE_GUARD)
    # the published numbers are all short: a digest replaces thousands of digits of text
    assert (tmp_path / "baselines.json").stat().st_size < 10_000
    assert "fraction_sha256" not in (tmp_path / "baselines.md").read_text(encoding="utf-8")


def test_the_gitignored_detail_rows_publish_digest_forms(tmp_path: Path) -> None:
    """``_write_detail`` (the site near the published report's own loop) renders digests too."""
    source = _huge_source()
    report = report_module.baseline_report(
        header={"report": "pb5_crypto_baselines"}, sources=[source]
    )
    run = FixtureRun(
        report=report,
        baseline_hashes={},
        digest=events_hash([dict(report.as_mapping())]),
    )
    digest, rows = _write_detail(run, tmp_path)
    assert len(digest) == 64
    assert rows == 3  # one row per day and instrument
    with gzip.open(tmp_path / "baselines_detail.jsonl.gz", "rt", encoding="utf-8") as handle:
        lines = [json.loads(line) for line in handle]
    last = lines[-1]
    assert last["instrument_id"] == "binance_usdm:BTCUSDT"
    assert last["contribution"] == exact_text(PAST_THE_GUARD)
    assert last["signed_exposure"] == exact_text(PAST_THE_GUARD)
    assert [line["contribution"] for line in lines[:2]] == [None, None]
