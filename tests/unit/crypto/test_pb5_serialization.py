# ruff: noqa: S311 - seeded random.Random builds synthetic corpora only (reproducible, not security)
"""The class-7 full-span serialization rule: exact text under the limit, the published form above.

The real full-span PB5 run compounds price ratios day after day, so a late-span exact value is a
fraction whose terms run to hundreds of thousands of digits: ``str(Fraction)`` raised
``ValueError: Exceeds the limit (200000 digits)`` on the 2,376th-day venue-benchmark equity (both
concurrent runs, while serializing the daily records for the digest), and the quadratic text
conversion made a 634-day probe's report phase run for hours. These tests pin the properties the
fix must have:

* every value under :data:`~aiquant.crypto.baselines.exact.MAX_FRACTION_CHARS` renders exactly what
  it rendered before — the fixtures' and the earlier runs' bytes cannot move (the fixture-level
  byte comparison is the integration test's job; here the rule itself is pinned);
* every value above it takes its site's documented form, quickly, and never raises — including a
  >300,000-digit value, which is never converted to text anywhere in these tests;
* the **encoded readable** form (the controller's ruling of 2026-10-12, option (b)) is used exactly
  where a consumed series needs numbers — the packet's ``daily_net_account_returns``,
  ``no_cost_daily_net_returns``, ``funding``, ``trading_costs`` and every ``cost_scenarios``
  scenario, and the daily record's ``equity_start_usd``/``equity_end_usd`` — and it is parseable,
  correctly rounded, injective and as cheap as the opaque digest.
* a **cross-day aggregate** whose operand exceeds the declared digit limit is a bounded reading
  (``aiquant.crypto.baselines.aggregate``): the decimal plus its ``aggregation`` record, matching
  the exact value to the declared precision (the aggregation-gate tests live beside this file).
"""

from __future__ import annotations

import gzip
import json
import random
import time
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from aiquant.crypto.baselines import daily as daily_module
from aiquant.crypto.baselines import report as report_module
from aiquant.crypto.baselines.exact import (
    MAX_FRACTION_CHARS,
    _significant_decimal,
    exact_number,
    exact_number_list,
    exact_text,
    exact_text_list,
    exact_text_map,
)
from aiquant.crypto.baselines_cli import FixtureRun, _write_detail
from aiquant.engine.canonical import events_hash
from aiquant.runs.numbers import (
    _digit_bounds,
    decimal_text,
    fraction_bytes_sha256,
    fraction_sha256,
    sha256_text,
)

#: A numerator with >300,000 decimal digits (built by exponentiation; never rendered as text).
HUGE: Fraction = Fraction(3**628_000, 7**210_000)
#: Above CPython's int-to-str digit guard (4,300 digits) with the **magnitude** of a real return:
#: the report/packet/detail tests still do exact arithmetic on this value (a variance's square
#: root, a drawdown ratio), which a return-scale value keeps tractable.
PAST_THE_GUARD: Fraction = Fraction(3**10_000 + 1, 3**10_001)


def _bounded_reading(entry: object) -> Decimal:
    """The reading of one published bounded aggregate, with its record checked structurally."""
    assert isinstance(entry, dict), entry
    assert list(entry) == ["decimal", "aggregation"], entry
    record = entry["aggregation"]
    assert record["mode"] == "bounded"
    assert record["precision"] == 30
    assert isinstance(record["note"], str)
    assert record["note"]
    return Decimal(entry["decimal"])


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


# ------------------------------------------------------------------- the encoded readable form
def test_exact_number_under_the_limit_is_still_the_plain_text() -> None:
    """The encoded form is value-dependent exactly like the opaque one (no fixture byte moves)."""
    for value in (Fraction(0), Fraction(8), Fraction(-5, 42), Fraction(10**199)):
        assert exact_number(value) == str(value)
        assert exact_number(value) == exact_text(value)
    above = Fraction(10**200)
    assert exact_number(above) == exact_number_list([above])[0]
    assert not isinstance(exact_number(above), str)


def test_the_encoded_form_is_the_documented_encoding_and_parseable() -> None:
    """``{decimal, decimal_is_exact, fraction_chars, fraction_sha256}``: the C0b-18 item shape."""
    producible = Fraction(10**200)  # a 201-character text: the count is checkable directly
    encoded = exact_number(producible)
    assert isinstance(encoded, dict)
    assert list(encoded) == ["decimal", "decimal_is_exact", "fraction_chars", "fraction_sha256"]
    assert encoded["fraction_chars"] == len(str(producible)) == 201
    assert encoded["fraction_sha256"] == fraction_sha256(producible) == sha256_text(str(producible))
    assert Fraction(encoded["decimal"]) == producible  # a terminating expansion: the exact value
    assert encoded["decimal_is_exact"] is True

    encoded = exact_number(PAST_THE_GUARD)  # past the int-str guard: the byte digest, no text
    assert isinstance(encoded, dict)
    assert list(encoded) == ["decimal", "decimal_is_exact", "fraction_chars", "fraction_sha256"]
    assert encoded["fraction_sha256"] == fraction_bytes_sha256(PAST_THE_GUARD)
    assert encoded["decimal_is_exact"] is False
    # the count is bracketed by the bit-length bounds, independently of the count itself
    numerator_low, numerator_high = _digit_bounds(PAST_THE_GUARD.numerator)
    denominator_low, denominator_high = _digit_bounds(PAST_THE_GUARD.denominator)
    assert numerator_low + 1 + denominator_low <= encoded["fraction_chars"]
    assert encoded["fraction_chars"] <= numerator_high + 1 + denominator_high
    rendered = Fraction(encoded["decimal"])  # the C0b MERNE reader's own operation
    # 15 significant digits: the relative error is below one unit in the last kept place
    within_one_unit = abs(rendered - PAST_THE_GUARD) * 10**14 <= abs(PAST_THE_GUARD)
    assert within_one_unit


def test_the_encoded_form_uses_only_the_readers_key_vocabulary() -> None:
    """No additional keys: C0b's reader refuses any key outside its documented vocabulary.

    The vocabulary is ``aiquant.search.merne.ENCODED_ITEM_KEYS`` (C0b-18, committed in the C0b
    workstream): ``fraction`` / ``fraction_sha256`` + ``fraction_chars`` with ``decimal`` and
    ``decimal_is_exact``. This writer emits the four-key digest branch, nothing else.
    """
    reader_keys = {"fraction", "fraction_sha256", "fraction_chars", "decimal", "decimal_is_exact"}
    for value in (PAST_THE_GUARD, Fraction(1, 2**800), Fraction(10**200)):
        encoded = exact_number(value)
        assert isinstance(encoded, dict)
        assert set(encoded) <= reader_keys, value
        assert set(encoded) == {"decimal", "decimal_is_exact", "fraction_chars", "fraction_sha256"}


def test_a_terminating_value_above_the_limit_encodes_its_exact_decimal() -> None:
    """``decimal_is_exact: true`` iff the expansion terminates; the decimal then IS the value.

    This is the property C0b's reader re-derives: for an exact flag it computes
    ``fraction_sha256(Fraction(decimal))`` and refuses a mismatch — so the writer's digest must be
    ``fraction_sha256`` of that decimal's value, which is the exact value itself.
    """
    terminating = Fraction(1, 2**800)  # 243 characters of text, exactly representable
    assert len(str(terminating)) > MAX_FRACTION_CHARS
    encoded = exact_number(terminating)
    assert isinstance(encoded, dict)
    assert encoded["decimal_is_exact"] is True
    assert Fraction(encoded["decimal"]) == terminating
    assert encoded["fraction_sha256"] == fraction_sha256(Fraction(encoded["decimal"]))
    assert encoded["fraction_chars"] == len(str(terminating))
    assert encoded["fraction_sha256"] == fraction_sha256(Fraction(str(terminating)))
    # the documented renderer's own terminating branch truncates this expansion at the ambient
    # decimal precision while still flagging it exact; the encoded form must not (the reader
    # refuses such an item), which is why the writer renders the terminating case itself
    truncated, flagged_exact = decimal_text(terminating)
    assert flagged_exact is True
    assert Fraction(truncated) != terminating
    significant = str(truncated).replace("-", "").replace(".", "").lstrip("0")
    assert len(significant) <= 28  # the ambient decimal context precision


def test_the_encoded_form_is_injective() -> None:
    """Two different exact values never share an entry: the digest part separates them.

    Two values with identical 15-significant-digit decimals (they differ far below the reading's
    resolution) still differ in ``fraction_sha256`` — the pair is injective, so the frozen report's
    entries identify their exact values and two runs can byte-compare.
    """
    first = Fraction(3**300 + 1, 7 * 3**300)
    second = Fraction(3**300 + 2, 7 * 3**300)
    one, two = exact_number(first), exact_number(second)
    assert isinstance(one, dict)
    assert isinstance(two, dict)
    assert one["decimal"] == two["decimal"]  # below the reading's resolution
    assert one["fraction_sha256"] != two["fraction_sha256"]
    assert one != two
    assert one == exact_number(first)
    assert two == exact_number(second)
    # equal values always render equal entries (a reduced and an unreduced spelling)
    assert exact_number(PAST_THE_GUARD) == exact_number(PAST_THE_GUARD * Fraction(3, 3))


def test_the_encoded_decimal_is_the_documented_rendering() -> None:
    """The fast integer rendering equals ``runs.numbers.decimal_text`` on a broad corpus.

    Sizes, signs, terminating and non-terminating expansions, exact ties at the 15th digit,
    magnitudes from ``1e-25`` to ``1e+25``, and one >100,000-digit value (where the documented
    renderer takes seconds and the integer one milliseconds).

    The corpus holds only terminating expansions **shorter than the ambient decimal context
    precision**: longer ones differ by design (the documented renderer truncates them at 28
    significant digits, the encoded form stays exact — see
    ``test_a_terminating_value_above_the_limit_encodes_its_exact_decimal``).
    """
    random.seed(20261012)
    cases = [
        Fraction(2, 3),
        Fraction(1, 7),
        Fraction(-22, 7),
        Fraction(1, 3),
        Fraction(-1, 3),
        Fraction(10**40 + 1, 3),
        Fraction(10**40, 7),
        Fraction(1, 3 * 10**25),
        Fraction(7, 3 * 10**30),
        Fraction(-1, 7 * 10**25),
        Fraction(1, 2**3 * 5**7),  # a short terminating expansion: both renderers exact
        Fraction(5, 9 * 10**120),
        Fraction(2 * 10**15 + 1, 4 * 10**15),  # an exact half at the 16th digit
        Fraction(10**15, 3),  # a rounding carry into a new digit
        Fraction(-(10**15), 3),
    ]
    for _ in range(600):
        size = random.choice([1, 2, 3, 5, 8, 12, 40, 200, 800])
        numerator = random.randint(1, 10**size) * random.choice([1, -1])
        denominator = random.randint(1, 10**size) * random.choice(
            [2, 3, 7, 11, 13, 10 ** random.randint(0, 5)]
        )
        cases.append(Fraction(numerator, denominator))
    for value in cases:
        assert _significant_decimal(value) == decimal_text(value), value
    large = Fraction(3**90_000, 7**20_000)
    assert _significant_decimal(large) == decimal_text(large)
    # long terminating expansions: the encoded form is exact (the contract), whatever the size
    for value in (Fraction(1, 2**500), Fraction(1, 2**800), Fraction(-3, 2**300)):
        text, is_exact = _significant_decimal(value)
        assert is_exact is True
        assert Fraction(text) == value


def test_the_encoded_form_of_a_full_span_value_is_fast_and_never_raises() -> None:
    """The 300,000-digit case through the encoded route: quick, no raise, no text conversion.

    This value's *magnitude* is astronomically large too (the synthetic fraction is ~1e122,162),
    so the fixed-point reading is a long string of digits; nothing here converts it to an integer
    (the shape and the printable text are all the test looks at), and the real sites' values are
    account-scale (magnitudes ~1e-3..1e6, so their readings are ~20 characters).
    """
    started = time.perf_counter()
    encoded = exact_number(HUGE)
    elapsed = time.perf_counter() - started
    assert isinstance(encoded, dict)
    assert list(encoded) == ["decimal", "decimal_is_exact", "fraction_chars", "fraction_sha256"]
    assert encoded["decimal_is_exact"] is False
    assert encoded["fraction_sha256"] == fraction_bytes_sha256(HUGE)
    digits_only = encoded["decimal"].replace("-", "").replace(".", "")
    assert digits_only.isdigit()  # fixed-point text, never the fraction text
    assert len(digits_only) >= 15
    assert elapsed < 1.0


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
    """The crash site: ``as_mapping`` on a >200,000-digit equity, then the book digest.

    The equity pair is the enumerated encoded site: above the limit it carries the readable
    ``{decimal, decimal_is_exact, fraction_sha256}`` form, and every other field of the record
    keeps the opaque digest form (or plain text under the limit).
    """
    record = _huge_record(HUGE)
    mapping = dict(record.as_mapping())
    assert mapping["equity_end_usd"] == exact_number(HUGE)
    assert mapping["equity_start_usd"] == "100000"
    assert mapping["turnover"] == "1/50"
    assert mapping["turnover_equity_usd"] == exact_text(HUGE)  # not an enumerated encoded site
    assert mapping["gross_pnl_usd"] == exact_text(HUGE - Fraction(100_000))
    assert mapping["pretrade_weights"] == {"binance_usdm:BTCUSDT": "1/2"}
    assert mapping["cost_scenarios"] == {"no_cost": "1/100", "x1": "1/100"}
    digest = events_hash([mapping])
    assert len(digest) == 64
    assert digest == events_hash([dict(record.as_mapping())])  # deterministic


def _huge_source(days: int = 3) -> report_module.BaselineSource:
    """A source whose consumed series, costs and maps carry the full-span values.

    The four enumerated series (``daily_net_account_returns``, ``no_cost_daily_net_returns``,
    ``funding``, ``trading_costs``) and every ``cost_scenarios`` scenario hold the full-span values
    — they are the encoded readable sites; the turnover, the equity path, the cost components and
    the per-instrument maps hold them too, to pin that those sites keep the opaque digest form.
    The [G p.17] identity closes on every record (gross P&L is the equity step plus the day's
    charges), so the constructor's own reconciliation check passes.
    """
    start = Fraction(100_000)
    equity = [start]
    steps = [Fraction(1, 1000 + index) for index in range(days)]
    for step in steps:
        equity.append(equity[-1] * (1 + step))
    first_day = date(2026, 9, 1)
    day_list = tuple(first_day + timedelta(days=index) for index in range(days))
    huge_returns = tuple(PAST_THE_GUARD + Fraction(index, 10**6) for index in range(days))
    huge_funding = tuple(PAST_THE_GUARD for _ in range(days))
    huge_costs = tuple(PAST_THE_GUARD for _ in range(days))
    return report_module.BaselineSource(
        name="venue_benchmark",
        label="test",
        denominator_usd=Fraction(1),
        denominator_label="1.0 (a return-space comparator; [G p.15])",
        precision_text="exact",
        starting_equity_usd=start,
        equity_usd=tuple(equity[1:]),
        days=day_list,
        net_returns=huge_returns,
        no_cost_returns=tuple(PAST_THE_GUARD for _ in range(days)),
        gross_pnl_usd=tuple(
            equity[index + 1] - equity[index] + huge_funding[index] + huge_costs[index]
            for index in range(days)
        ),
        funding_usd=huge_funding,
        trading_costs_usd=huge_costs,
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
        cost_scenarios={
            "x1": huge_returns,
            "x2": tuple(PAST_THE_GUARD * 2 for _ in range(days)),
            "no_cost": tuple(PAST_THE_GUARD for _ in range(days)),
        },
        contributions={day_list[-1]: {"binance_usdm:BTCUSDT": PAST_THE_GUARD}},
        signed_exposure={day_list[-1]: {"binance_usdm:BTCUSDT": PAST_THE_GUARD}},
        eligible_counts=dict.fromkeys(day_list, 3),
    )


def test_the_published_report_publishes_the_enumerated_sites_as_encoded_numbers(
    tmp_path: Path,
) -> None:
    """The report path: the consumed series encoded, every other site opaque, nothing raises."""
    source = _huge_source()
    report = report_module.baseline_report(
        header={"report": "pb5_crypto_baselines"}, sources=[source]
    )
    mapping = dict(report.sources["venue_benchmark"].as_mapping())
    # the enumerated consumed series: the encoded readable form above the limit
    for name in (
        "daily_net_account_returns",
        "no_cost_daily_net_returns",
        "funding",
        "trading_costs",
    ):
        for entry in mapping[name]:
            assert isinstance(entry, dict), name
            assert list(entry) == [
                "decimal",
                "decimal_is_exact",
                "fraction_chars",
                "fraction_sha256",
            ], name
            assert entry["decimal_is_exact"] is False
    assert mapping["daily_net_account_returns"] == exact_number_list(source.net_returns)
    # the same value renders the same shape in both series the reader compares (its 1x guard)
    assert mapping["cost_scenarios"]["x1"] == mapping["daily_net_account_returns"]
    for scenario, values in mapping["cost_scenarios"].items():
        assert values == exact_number_list(source.cost_scenarios[scenario]), scenario
        assert isinstance(values[0], dict)
    # every other published site keeps the opaque digest (or the exact text under the limit)
    assert mapping["turnover"][-1] == exact_text(PAST_THE_GUARD)
    assert list(mapping["turnover"][-1]) == ["fraction_sha256"]
    assert mapping["equity_usd"][-1] == exact_text(source.equity_usd[-1])
    assert mapping["gross_pnl"][-1] == exact_text(source.gross_pnl_usd[-1])
    assert mapping["eligible_count"] == {day.isoformat(): 3 for day in source.days}
    packet = dict(report.packets["venue_benchmark"].as_mapping())
    # every cross-day aggregate whose operand exceeds the digit limit is a bounded reading: the
    # decimal plus the record naming the mode and the declared precision (never an exact value and
    # never the opaque digest it used to be), and the reading matches the exact value to the
    # declared precision (the values here are ~1/3, so one unit in the 30th significant digit is
    # 10^-30; a same-sign fold of n terms rounds at most n half-units off)
    three = PAST_THE_GUARD * 3
    assert abs(Fraction(_bounded_reading(packet["turnover"]["total"])) - three) <= Fraction(
        2, 10**30
    )
    assert abs(Fraction(_bounded_reading(packet["costs_by_component"]["fee"])) - three) <= Fraction(
        2, 10**30
    )
    assert abs(
        Fraction(
            _bounded_reading(
                packet["instrument_concentration"]["binance_usdm:BTCUSDT"]["contribution"]
            )
        )
        - PAST_THE_GUARD
    ) <= Fraction(1, 10**30)
    assert abs(
        Fraction(_bounded_reading(packet["long_only_and_short_only_contributions"]["long"]))
        - PAST_THE_GUARD
    ) <= Fraction(1, 10**30)
    # the mode is per aggregate and comes from its OWN operands: this source has no negative
    # contribution, so the short total's operand set is empty and it stays the exact zero while
    # the long total (whose operand is the huge value) is a bounded reading
    assert packet["long_only_and_short_only_contributions"]["short"] == "0"
    # the report-level note appears because a bounded aggregate exists, and names both thresholds
    document = dict(report.as_mapping())
    assert document["aggregation"]["mode"] == "bounded"
    assert document["aggregation"]["max_exact_aggregation_digits"] == 2000
    assert document["aggregation"]["precision"] == 30
    json_hash, md_hash = report_module.write_report(report, tmp_path)
    assert len(json_hash) == len(md_hash) == 64
    payload = json.loads((tmp_path / "baselines.json").read_text(encoding="utf-8"))
    baseline = payload["baselines"]["venue_benchmark"]
    assert baseline["daily_net_account_returns"] == mapping["daily_net_account_returns"]
    return_entries = baseline["daily_net_account_returns"]
    assert all(
        list(entry) == ["decimal", "decimal_is_exact", "fraction_chars", "fraction_sha256"]
        for entry in return_entries
    )
    # the parseable reading round-trips: the reader's own operation gives a number, not a string
    assert Fraction(return_entries[0]["decimal"]) > 0
    assert list(baseline["turnover"][-1]) == ["fraction_sha256"]
    # the bounded records survive the JSON round trip with the same bytes
    assert payload["aggregation"] == document["aggregation"]
    assert payload["packets"]["venue_benchmark"]["turnover"]["total"] == packet["turnover"]["total"]
    # the published numbers are all short: the published forms replace thousands of digits of text
    size = (tmp_path / "baselines.json").stat().st_size
    # each published item is a short object, never the exact text it stands for
    published = list(mapping["daily_net_account_returns"]) + [
        item for values in mapping["cost_scenarios"].values() for item in values
    ]
    assert all(len(json.dumps(item, sort_keys=True)) < 200 for item in published)
    assert size < 20_000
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
