"""The funding vocabulary's evaluation wall: the windowed fields computed once per panel.

Authority: [G pp.25, 27, 32] (measure before committing; publish runtime; cache shared primitives
by versioned keys) and ``specs/funding_panel_design.md`` §10 (the measured wall of P1-REAL-0022:
a funding candidate's score stage spent 283 s under ``cProfile`` making 8,094,077 window
computations and 54,301,726 exact additions, because ``rank`` evaluates its operand once per asset
cell and each windowed-field read re-summed the window, while ``ret_1d`` re-derived the whole
panel on every read). The rules this module pins:

* the **values are the pre-change ones**: the memoised ``past_funding_sum``/``volatility`` rows and
  the memoised ``ret_1d`` column equal the pre-change per-cell formulations exactly, holes and
  ineligible assets included;
* the **cost is not**: the count of exact additions between large-denominator operands -- the
  funding tape's own scale -- is **zero** on a repeated read of one panel, and grows linearly with
  the cross-section on the fixed route where the per-cell control grows quadratically; the
  ``ret_1d`` derivation runs once per panel where the pre-change route ran it once per read. Both
  counts are digit-threshold counts, so the assertions are timing-independent: they cannot pass by
  being fast on a quiet host or fail by being slow on a busy one (the D162/D164 technique).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from fractions import Fraction
from typing import Any, cast

import pytest

from aiquant.search.dsl import (
    ExactRoot,
    Missing,
    MissingMarker,
    MissingReason,
    Panel,
    evaluate_all,
    library,
    parse_expression,
)
from aiquant.search.dsl.library import Value, _rational_sqrt

#: The synthetic funding cells' denominator: 10^7, the real tape's measured scale (cell
#: denominator digits: median 7.22, max 8.13 on P1-REAL-0009's world).
_DENOMINATOR = 10**7
#: A gcd call counts as "large" when both operands carry at least this many decimal digits: the
#: funding denominators' own scale, so the count is the wall's exact-addition count, not noise.
_LARGE_DIGITS = 6
#: The synthetic panels: eight rows so a three-day window has full and pre-listing rows.
_ROWS = 8
_WINDOW = 3
_SHORT_ASSETS = 20
_LONG_ASSETS = 40
_RET_SHORT_ASSETS = 8
_RET_LONG_ASSETS = 16


def _digits(value: int) -> int:
    """The decimal digit count of an integer (no ``str`` conversion)."""
    magnitude = abs(value)
    return 1 if magnitude == 0 else int(magnitude.bit_length() * 0.3010299956639812) + 1


class _GcdWatch:
    """A pass-through ``math`` proxy counting gcd calls whose **two** operands are large.

    ``Fraction._add`` reduces two denominators with ``math.gcd``; counting the calls whose two
    operands both carry >= ``threshold`` digits is the timing-independent form of the exact-
    addition work this module's memo removes (the same technique as ``test_c3_moment_cost.py``
    and ``test_c4_exact_cost.py``).
    """

    def __init__(self, real: Any, *, threshold: int) -> None:
        self._real = real
        self._threshold = threshold
        self.large_pairs = 0

    def gcd(self, left: int, right: int) -> int:
        """The real ``math.gcd``, counting the calls whose operands are both above the threshold."""
        if _digits(left) >= self._threshold and _digits(right) >= self._threshold:
            self.large_pairs += 1
        return self._real.gcd(left, right)  # type: ignore[no-any-return]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


@pytest.fixture
def watched_gcd(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Install the gcd watch where ``Fraction``'s own arithmetic reads ``math``."""

    def install(threshold: int) -> _GcdWatch:
        watch = _GcdWatch(math, threshold=threshold)
        monkeypatch.setattr("fractions.math", watch, raising=True)
        return watch

    return install


def _count_large_gcd(install: Any, function: Any) -> int:
    """Run one measurement under a fresh watch and return its large-operand gcd count."""
    watch = install(_LARGE_DIGITS)
    function()
    return int(watch.large_pairs)


# ---------------------------------------------------------------------------- the synthetic panels
def _funding_panel(assets: int) -> Panel:
    """Eight decisions x ``assets`` all-eligible instruments, funding cells at the tape's scale."""
    funding = tuple(
        tuple(
            Fraction(1_000_000 + (row * assets + asset) % 999_983, _DENOMINATOR)
            for asset in range(assets)
        )
        for row in range(_ROWS)
    )
    eligible = tuple(tuple(True for _asset in range(assets)) for _row in range(_ROWS))
    return Panel(
        decisions=tuple(f"d{row}" for row in range(_ROWS)),
        assets=tuple(f"A{asset:03d}" for asset in range(assets)),
        columns=(("funding_rate", funding), ("eligible", eligible)),
    )


def _close_panel(assets: int) -> Panel:
    """Eight decisions x ``assets`` all-eligible instruments with a strictly rising close tape."""
    closes = tuple(
        tuple(Fraction(100 + row + asset) for asset in range(assets)) for row in range(_ROWS)
    )
    eligible = tuple(tuple(True for _asset in range(assets)) for _row in range(_ROWS))
    return Panel(
        decisions=tuple(f"d{row}" for row in range(_ROWS)),
        assets=tuple(f"A{asset:03d}" for asset in range(assets)),
        columns=(("close", closes), ("eligible", eligible)),
    )


# ---------------------------------------------------------------- the pre-change formulations
def _naive_window_cell(
    source: Sequence[Sequence[Value]], decision: int, asset: int, window: int, field: str
) -> Value:
    """The pre-change ``_rolling`` body for one windowed-field cell, verbatim."""
    start = decision - window + 1
    if start < 0:
        return Missing(MissingReason.PRE_LISTING)
    cells = [source[offset][asset] for offset in range(start, decision + 1)]
    for cell in cells:
        if isinstance(cell, Missing):
            return cell
    values: list[Fraction] = []
    for cell in cells:
        assert isinstance(cell, Fraction), "a windowed-field slot must be a rational"
        values.append(cell)
    if field == "past_funding_sum":
        return sum(values, Fraction(0))
    mean = sum(values, Fraction(0)) / window
    squared = sum(((value - mean) ** 2 for value in values), Fraction(0))
    variance = squared / (window - 1)
    root = _rational_sqrt(variance)
    return root if root is not None else ExactRoot(radicand=variance)


def _naive_rank_cell(
    source: Sequence[Sequence[Value]],
    assets: Sequence[str],
    eligible: Sequence[Sequence[bool]],
    decision: int,
    asset_index: int,
    window: int,
) -> Value:
    """The pre-change ``_cross_sectional`` body, verbatim: one operand sum per asset read."""
    entries: list[tuple[Fraction, str, int]] = []
    own_reason: Missing | None = None
    for index, asset in enumerate(assets):
        member = eligible[decision][index]
        if not isinstance(member, bool):  # pragma: no cover - these panels carry booleans
            raise ValueError("the eligible column must carry booleans, not missing values")
        if not member:
            if index == asset_index:
                return Missing(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE)
            continue
        cell = _naive_window_cell(source, decision, index, window, "past_funding_sum")
        if isinstance(cell, Missing):
            if index == asset_index:
                own_reason = cell
            continue
        assert isinstance(cell, Fraction), "the naive window cell must be a rational here"
        entries.append((cell, asset, index))
    if own_reason is not None:
        return own_reason
    if all(entry[2] != asset_index for entry in entries):
        return Missing(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE)
    ordered = sorted(entries, key=lambda entry: (entry[0], entry[1]))
    count = len(ordered)
    position = next(pos for pos, entry in enumerate(ordered) if entry[2] == asset_index)
    if count == 1:
        return Fraction(0)
    return Fraction(position, count - 1)


def _naive_rank_table(
    source: Sequence[Sequence[Value]],
    assets: Sequence[str],
    eligible: Sequence[Sequence[bool]],
    window: int,
) -> tuple[tuple[Value, ...], ...]:
    """The pre-change rank array: the cell body called once per (decision, asset)."""
    return tuple(
        tuple(
            _naive_rank_cell(source, assets, eligible, decision, asset_index, window)
            for asset_index in range(len(assets))
        )
        for decision in range(len(source))
    )


# ------------------------------------------------------------------------- the cost structure
def test_the_windowed_field_is_computed_once_per_panel(watched_gcd: Any) -> None:
    """A repeated read of one panel adds **zero** exact work; the control recomputes every read.

    The wall's shape was 8,094,077 window sums where the panel has 305,349 cells: every asset
    cell of a ``rank`` re-evaluated the operand and re-summed its window. On the fixed route the
    first evaluation computes the whole row array once and every later evaluation is a lookup --
    the count of large-denominator additions is constant in the number of reads, while the
    pre-change formulation's grows by one full pass per evaluation.
    """
    panel = _funding_panel(_SHORT_ASSETS)
    expr = parse_expression("rank(past_funding_sum(days=3))")
    first = _count_large_gcd(watched_gcd, lambda: evaluate_all(expr, panel))
    second = _count_large_gcd(watched_gcd, lambda: evaluate_all(expr, panel))
    third = _count_large_gcd(watched_gcd, lambda: evaluate_all(expr, panel))
    assert first > 0, "the first read must exhibit the exact additions it computes"
    assert second == 0, (
        f"a repeated read of one panel made {second} large-denominator additions after the "
        f"first read's {first}: the window array is recomputed instead of served"
    )
    assert third == 0, (
        f"the third read made {third} large-denominator additions after the first read's {first}"
    )

    funding = dict(panel.columns)["funding_rate"]
    eligible = cast("tuple[tuple[bool, ...], ...]", dict(panel.columns)["eligible"])
    control_first = _count_large_gcd(
        watched_gcd,
        lambda: _naive_rank_table(funding, panel.assets, eligible, _WINDOW),
    )
    control_second = _count_large_gcd(
        watched_gcd,
        lambda: _naive_rank_table(funding, panel.assets, eligible, _WINDOW),
    )
    assert control_second == control_first, (
        "the control must recompute its window sums on every read: "
        f"{control_first} then {control_second}"
    )
    assert control_first > 10 * first, (
        f"the pre-change route made {control_first} large-denominator additions against the "
        f"fixed route's {first}: the per-cell recomputation must be the dominant term"
    )
    assert evaluate_all(expr, panel) == _naive_rank_table(
        funding, panel.assets, eligible, _WINDOW
    ), "the memoised values must be the pre-change formulation's, cell for cell"


def test_the_rank_cost_is_linear_in_the_cross_section_on_the_fixed_route(watched_gcd: Any) -> None:
    """Doubling the eligible cross-section: the fixed route ~2x, the per-cell control ~4x.

    ``rank``'s pre-change route is O(E^2) window sums per decision; the memo makes the window
    work O(E) per decision. The count of large-denominator additions is the measured axis, so the
    assertion cannot be satisfied by a faster host.
    """
    short = _funding_panel(_SHORT_ASSETS)
    long = _funding_panel(_LONG_ASSETS)
    expr = parse_expression("rank(past_funding_sum(days=3))")
    fixed_short = _count_large_gcd(watched_gcd, lambda: evaluate_all(expr, short))
    fixed_long = _count_large_gcd(watched_gcd, lambda: evaluate_all(expr, long))

    def control(panel: Panel) -> None:
        funding = dict(panel.columns)["funding_rate"]
        eligible = cast("tuple[tuple[bool, ...], ...]", dict(panel.columns)["eligible"])
        _naive_rank_table(funding, panel.assets, eligible, _WINDOW)

    control_short = _count_large_gcd(watched_gcd, lambda: control(short))
    control_long = _count_large_gcd(watched_gcd, lambda: control(long))

    assert fixed_short > 0
    assert control_short > 0
    assert fixed_long <= 2.5 * fixed_short, (
        f"the fixed route grew {fixed_long / fixed_short:.2f}x when the cross-section doubled "
        f"({fixed_short} -> {fixed_long}): the window work is still superlinear"
    )
    assert control_long >= 3.5 * control_short, (
        f"the per-cell control grew only {control_long / control_short:.2f}x when the "
        f"cross-section doubled ({control_short} -> {control_long}): it is not the quadratic "
        "control this guard needs"
    )
    assert fixed_long * 4 < control_long, (
        f"the fixed route made {fixed_long} large-denominator additions against the control's "
        f"{control_long}: the quadratic term must be gone, not shortened"
    )
    funding = dict(long.columns)["funding_rate"]
    eligible = cast("tuple[tuple[bool, ...], ...]", dict(long.columns)["eligible"])
    assert evaluate_all(expr, long) == _naive_rank_table(funding, long.assets, eligible, _WINDOW)


def test_the_ret_1d_column_is_derived_once_per_panel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``ret_1d`` derives from ``close`` once per panel; the pre-change route derived per read.

    The pre-change ``Panel.field_values("ret_1d")`` ran ``derive_returns`` over the whole panel on
    every read (0.25 s on the real 1,461 x 209 panel), and ``rank(ret_1d)`` reads it once per
    asset cell: ~21 hours for one array. The fixed route derives once and serves the same tuple;
    the control's derivation count is the number of reads (``decisions x E x E``).
    """
    real_derive = library.derive_returns
    calls: list[int] = []

    def counting(rows: tuple[tuple[Value, ...], ...]) -> tuple[tuple[Value, ...], ...]:
        calls.append(1)
        return real_derive(rows)

    monkeypatch.setattr("aiquant.search.dsl.library.derive_returns", counting)
    expr = parse_expression("rank(ret_1d)")
    panel = _close_panel(_RET_SHORT_ASSETS)
    table = evaluate_all(expr, panel)
    assert len(calls) == 1, (
        f"one evaluation derived ret_1d {len(calls)} times over one panel; the derivation is "
        "per read again"
    )
    evaluate_all(expr, panel)
    assert len(calls) == 1, "a second evaluation re-derived the panel's ret_1d column"

    # the values are the hand-derived returns' own ranks (close(t)/close(t-1) - 1, pre_listing
    # at row 0), never the stored-column shortcut
    closes = cast("tuple[tuple[Fraction, ...], ...]", dict(panel.columns)["close"])
    derived: list[tuple[Value, ...]] = [
        tuple(Missing(MissingReason.PRE_LISTING) for _ in closes[0])
    ]
    derived.extend(
        tuple(closes[row][asset] / closes[row - 1][asset] - 1 for asset in range(len(closes[row])))
        for row in range(1, len(closes))
    )
    eligible = cast("tuple[tuple[bool, ...], ...]", dict(panel.columns)["eligible"])
    assert table == _naive_rank_table(tuple(derived), panel.assets, eligible, window=1), (
        "the memoised ret_1d values must be the hand-derived returns' own ranks"
    )

    # the control: the pre-change derivation ran once per column read of the rank cross-section
    reads: list[int] = []

    def pre_change_read(rows: tuple[tuple[Value, ...], ...]) -> tuple[tuple[Value, ...], ...]:
        reads.append(1)
        return real_derive(rows)

    def pre_change_rank(panel_rows: Panel) -> int:
        before = len(reads)
        for _decision in range(panel_rows.n_decisions):
            for _asset_index in range(len(panel_rows.assets)):
                for _index in range(len(panel_rows.assets)):
                    pre_change_read(panel_rows.close_rows())
        return len(reads) - before

    short_control = pre_change_rank(_close_panel(_RET_SHORT_ASSETS))
    long_control = pre_change_rank(_close_panel(_RET_LONG_ASSETS))
    rows = _ROWS
    assert short_control == rows * _RET_SHORT_ASSETS**2
    assert long_control == rows * _RET_LONG_ASSETS**2
    assert long_control >= 3.5 * short_control, (
        "the per-read control must grow with the squared cross-section: "
        f"{short_control} -> {long_control}"
    )
    assert len(calls) == 1, "the control's reads must not have touched the panel's memo"


def test_the_windowed_memos_are_exact_with_holes_and_ineligible_assets() -> None:
    """Holes keep their first-slot reason; ineligible assets stay out; ``volatility`` is exact.

    The memo must reproduce the pre-change per-cell rules, not merely the all-present sums: a
    window touching a ``Missing`` slot carries that slot's own reason (0B PD3/R3), an ineligible
    asset is ``not_in_eligible_universe`` whatever its funding cell, and ``volatility`` keeps the
    exact sample standard deviation (an ``ExactRoot`` when the variance is not a square).
    """
    assets = ("A", "B", "C", "D")
    funding = (
        (Fraction(2, 10**7), Missing(MissingReason.OUTAGE), Fraction(3, 10**7), Fraction(1, 10**7)),
        (Fraction(5, 10**7), Fraction(7, 10**7), Fraction(11, 10**7), Fraction(13, 10**7)),
        (
            Missing(MissingReason.OUTAGE),
            Fraction(17, 10**7),
            Fraction(19, 10**7),
            Fraction(23, 10**7),
        ),
        (Fraction(29, 10**7), Fraction(31, 10**7), Fraction(37, 10**7), Fraction(41, 10**7)),
        (Fraction(43, 10**7), Fraction(47, 10**7), Fraction(53, 10**7), Fraction(59, 10**7)),
        (Fraction(61, 10**7), Fraction(67, 10**7), Fraction(71, 10**7), Fraction(73, 10**7)),
    )
    eligible = (
        (True, True, True, True),
        (True, False, True, True),
        (True, True, True, True),
        (True, True, True, True),
        (True, True, True, True),
        (True, True, True, True),
    )
    panel = Panel(
        decisions=tuple(f"d{row}" for row in range(len(funding))),
        assets=assets,
        columns=(("funding_rate", funding), ("eligible", eligible)),
    )
    expr = parse_expression("rank(past_funding_sum(days=3))")
    assert evaluate_all(expr, panel) == _naive_rank_table(funding, panel.assets, eligible, _WINDOW)
    rows = panel.window_values("past_funding_sum", _WINDOW)
    for decision in range(len(funding)):
        for asset in range(len(assets)):
            assert rows[decision][asset] == _naive_window_cell(
                funding, decision, asset, _WINDOW, "past_funding_sum"
            )

    closes = (
        (Fraction(100), Fraction(200), Fraction(300), Fraction(400)),
        (Fraction(101), Fraction(198), Fraction(303), Fraction(404)),
        (Fraction(103), Fraction(199), Fraction(309), Fraction(402)),
        (Fraction(106), Fraction(205), Fraction(312), Fraction(401)),
        (Fraction(110), Fraction(210), Fraction(320), Fraction(399)),
        (Fraction(115), Fraction(216), Fraction(329), Fraction(398)),
    )
    close_panel = Panel(
        decisions=panel.decisions,
        assets=assets,
        columns=(("close", closes), ("eligible", eligible)),
    )
    derived = library.derive_returns(closes)
    volatility_rows = close_panel.window_values("volatility", _WINDOW)
    for decision in range(len(closes)):
        for asset in range(len(assets)):
            assert volatility_rows[decision][asset] == _naive_window_cell(
                derived, decision, asset, _WINDOW, "volatility"
            )
    # the exact-surd branch is the realistic one on this tape: at least one cell is an ExactRoot
    assert any(isinstance(cell, ExactRoot) for row in volatility_rows for cell in row), (
        "the volatility scenario must exercise the exact-root branch"
    )
