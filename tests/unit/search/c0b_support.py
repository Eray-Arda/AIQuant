"""Builders for the C0b tests: synthetic PB1 matrices, PB5 reports/freezes and spec texts.

Every builder mirrors the **writers' schema** (the committed PB1 source-by-instrument matrix as
``src/aiquant/adapters/binance_archive.py`` writes it; the PB5 report/freeze as
``aiquant.crypto.baselines.report``/``baselines_cli`` write them) — the C0b readers are tested
against the shape the producers produce, and the real committed matrix is measured by
``test_c0b_partition.py`` beside these synthetic worlds. Nothing here writes outside ``tmp_path``.

**Two spec texts.** ``specs/search_spec.yaml`` is **FROZEN_v1** since C0b's flip (phase 2); the
flip's own tests run on the *pre-flip* DRAFT text, recorded here as ``c0b_spec_draft_v1.yaml`` —
the exact bytes the flip consumed. That fixture is verifiable, not a copy by assertion: its raw
SHA-256 equals ``reports/gate_c/c0b/manifest.json``'s ``spec.sha256_before`` and its canonical
hash equals ``sha256_before_canonical`` (asserted by ``test_c0b_manifest_and_freeze.py``).
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

from aiquant.runs.numbers import exact_number_json, exact_text
from aiquant.search.partition import MATRIX_SCHEMA, REQUIRED_FEEDS, PartitionRequest

REPO = Path(__file__).resolve().parents[3]
REAL_SPEC = REPO / "specs" / "search_spec.yaml"
REAL_MATRIX = REPO / "reports" / "pb1" / "source_by_instrument.json"
#: The flip's input of record: the pre-flip DRAFT text (its hashes are the manifest's
#: ``sha256_before`` / ``sha256_before_canonical``).
DRAFT_SPEC_SNAPSHOT = Path(__file__).resolve().parent / "c0b_spec_draft_v1.yaml"
#: The committed C0b evidence directory (the flip's artifacts).
C0B_ARTIFACTS = REPO / "reports" / "gate_c" / "c0b"

#: A synthetic frozen partition: a 39-month panel (2020-01..2023-03) supports it exactly.
SYNTH_REQUEST = PartitionRequest(
    discovery_end=date(2021, 12, 31),
    validation_start=date(2022, 1, 1),
    validation_end=date(2022, 3, 31),
    holdout_start=date(2022, 4, 1),
    holdout_end=date(2023, 3, 31),
    min_blocks=4,
    block_months=6,
)
SYNTH_FIRST_MONTH = "2020-01"
SYNTH_LAST_MONTH = "2023-03"


def month_list(first: str, last: str) -> list[str]:
    """Every ``YYYY-MM`` month from ``first`` to ``last`` inclusive (a test-local helper)."""
    year, month = int(first[:4]), int(first[5:])
    end_year, end_month = int(last[:4]), int(last[5:])
    out: list[str] = []
    while (year, month) <= (end_year, end_month):
        out.append(f"{year:04d}-{month:02d}")
        month += 1
        if month == 13:
            year += 1
            month = 1
    return out


def monthly_row(
    feed: str,
    symbol: str,
    first: str,
    last: str,
    *,
    missing: tuple[str, ...] = (),
) -> dict[str, Any]:
    """One matrix instrument row (the adapter's per-(feed, symbol, kind) shape)."""
    return {
        "data_bytes": 1,
        "feed": feed,
        "files": len(month_list(first, last)) - len(missing),
        "first_open_time_utc": f"{first}-01T00:00:00.000000Z",
        "first_period": first,
        "kind": "monthly",
        "last_close_time_utc": f"{last}-28T23:59:59.999000Z",
        "last_period": last,
        "missing_periods": list(missing),
        "row_count": 1,
        "schema_labels": ["test-schema-v1"],
        "symbol": symbol,
    }


def matrix_document(
    rows: list[dict[str, Any]],
    *,
    schema: str = MATRIX_SCHEMA,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A whole matrix document (schema label, generated-at text and the instrument rows)."""
    document: dict[str, Any] = {
        "adapter_commit": "0" * 40,
        "coverage": {},
        "failures": [],
        "feeds": {},
        "generated_at_utc": "2026-01-01T00:00:00.000000Z",
        "instruments": rows,
        "provider": "binance",
        "schema": schema,
        "symbols_with_month_gaps": {},
    }
    document.update(extra or {})
    return document


def write_matrix(path: Path, document: dict[str, Any]) -> Path:
    path.write_text(json.dumps(document, sort_keys=True, indent=1), encoding="utf-8")
    return path


def panel_rows(
    *,
    first: str = SYNTH_FIRST_MONTH,
    last: str = SYNTH_LAST_MONTH,
    symbols: tuple[str, ...] = ("AAAUSDT", "BBBUSDT"),
    feeds: tuple[str, ...] = REQUIRED_FEEDS,
    missing: tuple[tuple[str, str, str], ...] = (),
    extra_rows: tuple[dict[str, Any], ...] = (),
) -> list[dict[str, Any]]:
    """A fully covered synthetic panel (with optional ``(feed, symbol, month)`` holes)."""
    missing_by_key: dict[tuple[str, str], list[str]] = {}
    for feed, symbol, month in missing:
        missing_by_key.setdefault((feed, symbol), []).append(month)
    rows = [
        monthly_row(
            feed, symbol, first, last, missing=tuple(missing_by_key.get((feed, symbol), ()))
        )
        for feed in feeds
        for symbol in symbols
    ]
    return rows + list(extra_rows)


def daily_slice_row(symbol: str, first: str, last: str) -> dict[str, Any]:
    """An unclosed-month daily row (the incomplete trailing slice)."""
    return {
        "data_bytes": 1,
        "feed": "um_klines",
        "files": 9,
        "first_open_time_utc": f"{first}T00:00:00.000000Z",
        "first_period": first,
        "kind": "daily",
        "last_close_time_utc": f"{last}T23:59:59.999000Z",
        "last_period": last,
        "missing_periods": [],
        "row_count": 9,
        "schema_labels": ["test-schema-v1"],
        "symbol": symbol,
    }


# --------------------------------------------------------------------------- the PB5 artifacts
SPEC_FILE_SHA = "f" * 64
SPEC_CANONICAL_SHA = "c" * 64


def report_document(
    *,
    days: list[str],
    net: list[str],
    no_cost: list[str],
    funding: list[str],
    trading_costs: list[str],
    denominator: str = "100000",
    eligible_count: dict[str, int] | bool | None = True,
    cost_scenarios: dict[str, list[str]] | None = None,
    header: dict[str, Any] | None = None,
    marker: str = "pb5_crypto_baselines",
) -> dict[str, Any]:
    """A PB5 report document (``baseline_report(...).as_mapping()``'s shape)."""
    if eligible_count is True:
        counts: dict[str, int] = dict.fromkeys(days, 30)
    elif eligible_count is False or eligible_count is None:
        counts = {}
    else:
        counts = eligible_count
    record: dict[str, Any] = {
        "daily_net_account_returns": net,
        "no_cost_daily_net_returns": no_cost,
        "funding": funding,
        "trading_costs": trading_costs,
        "equity_usd": net,
        "starting_equity_usd": denominator,
        "denominator_usd": denominator,
        "denominator_label": "1.0 starting equity ([G p.16])",
        "label": "the cross-sectional momentum baseline",
        "precision": "exact",
        "eligible_count": counts,
        "cost_scenarios": cost_scenarios if cost_scenarios is not None else {},
    }
    default_header: dict[str, Any] = {
        "report": marker,
        "spec_path": "specs/crypto_spec.yaml",
        "spec_status": "FROZEN_v2",
        "spec_file_sha256": SPEC_FILE_SHA,
        "spec_canonical_json_sha256": SPEC_CANONICAL_SHA,
        "code_commit": "a" * 40,
        "sample_dates": f"{days[0]} .. {days[-1]}" if days else "none",
        "decision_days": len(days),
        "precision": "exact",
    }
    default_header.update(header or {})
    return {
        "header": default_header,
        "baselines": {"xsmom": record},
        "packets": {},
        "labels": {},
        "comparators": {},
        "exceptions": [],
    }


def freeze_document(
    *,
    spec_status: str = "FROZEN_v2",
    spec_file_sha256: str = SPEC_FILE_SHA,
    spec_canonical_json_sha256: str = SPEC_CANONICAL_SHA,
    code_commit: str = "a" * 40,
    frozen_before_search: bool = True,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A PB5 freeze manifest document (``BaselineFreeze.as_mapping()``'s shape)."""
    document: dict[str, Any] = {
        "spec_path": "specs/crypto_spec.yaml",
        "spec_status": spec_status,
        "spec_file_sha256": spec_file_sha256,
        "spec_canonical_json_sha256": spec_canonical_json_sha256,
        "code_commit": code_commit,
        "code_commit_short": code_commit[:7],
        "frozen_at_utc": "2026-10-12T09:00:00.000Z",
        "frozen_before_search": frozen_before_search,
        "baselines": {
            "xsmom": {
                "module": "src/aiquant/crypto/baselines/xsmom.py",
                "canonical_hash": "b" * 64,
                "module_expected": "src/aiquant/crypto/baselines/xsmom.py",
            }
        },
        "cost_scenario_label": "declared conservative cost scenario",
        "annualization_convention": "daily mean x 365",
        "denominators": {"xsmom": "1.0 starting equity ([G p.16])"},
    }
    document.update(extra or {})
    return document


def write_json(path: Path, document: dict[str, Any]) -> Path:
    path.write_text(json.dumps(document, sort_keys=True, indent=2), encoding="utf-8")
    return path


#: The synthetic five-day series: the drag is 0.001 on the first three days and 0.01 on the last
#: two, so a discovery-region average is provably different from a full-sample average.
SYNTH_DAYS = [f"2020-01-{day:02d}" for day in range(1, 6)]
SYNTH_NET = ["0.01", "-0.02", "0.03", "0.0", "0.04"]
SYNTH_NO_COST = ["0.011", "-0.019", "0.031", "0.01", "0.05"]
SYNTH_FUNDING = ["10", "-20", "30", "0", "40"]
SYNTH_COSTS = ["90", "180", "0", "100", "0"]


def synth_report_document(**overrides: Any) -> dict[str, Any]:
    """The five-day synthetic report (``days``/``net``/... overridable per test)."""
    values: dict[str, Any] = {
        "days": SYNTH_DAYS,
        "net": SYNTH_NET,
        "no_cost": SYNTH_NO_COST,
        "funding": SYNTH_FUNDING,
        "trading_costs": SYNTH_COSTS,
    }
    values.update(overrides)
    return report_document(**values)


# --------------------------------------------------- the encoded number form (runs.numbers)
#: The writer's character limit in the PB5 report: a fraction whose text is longer is encoded.
FRACTION_CHARS_LIMIT = 200
#: A value whose exact text far exceeds the limit and whose decimal is exact (a terminating one).
LONG_EXACT = Fraction(1, 10**250)
#: A value whose exact text far exceeds the limit and whose decimal is a rounded rendering.
LONG_ROUNDED = Fraction(10**250 + 1, 3)


def encoded_item(value: Fraction, *, limit: int = 0) -> dict[str, Any]:
    """One item in the writer's own encoded form (``runs.numbers.exact_number_json``).

    ``limit=0`` forces the digest form for every value (any exact text is longer than 0
    characters); pass ``FRACTION_CHARS_LIMIT`` to exercise the writer's real threshold instead.
    This is the shape the merged PB5 writer emits for the **consumed per-day series** and every
    ``cost_scenarios`` scenario (``crypto/baselines/exact.py::exact_number``).
    """
    encoded = exact_number_json(value, max_fraction_chars=limit)
    assert "fraction_sha256" in encoded, encoded  # the test asked for the encoded form
    return encoded


def opaque_text_item(value: Fraction, *, limit: int = 0) -> dict[str, Any]:
    """One scalar in the writer's **opaque** digest form (``runs.numbers.exact_text``).

    ``baselines/exact.py::exact_text`` wraps this function with its 200-character limit; above the
    limit it publishes ``{fraction_chars, fraction_sha256}`` with **no** readable decimal — the
    shape the PB5 writer uses for ``denominator_usd``/``starting_equity_usd``/``equity_usd``.
    """
    rendered = exact_text(value, max_fraction_chars=limit)
    assert isinstance(rendered, dict), rendered  # the test asked for the opaque form
    return rendered


def write_report_and_freeze(directory: Path, **overrides: Any) -> tuple[Path, Path]:
    """A report + freeze pair inside ``directory`` (the freeze matches the report's header)."""
    report = write_json(directory / "baselines.json", synth_report_document(**overrides))
    freeze = write_json(directory / "baseline_freeze.json", freeze_document())
    return report, freeze


# ------------------------------------------------------------------------------- spec texts
#: The **FROZEN_v1** input of record: the C0b flip's own output text, captured from the committed
#: tree immediately before C5 re-issued the spec as ``FROZEN_v2`` (the C0b precedent: the DRAFT
#: snapshot above is the earlier input of record). The C0b replay tests compare against this file,
#: never against the live spec, which C5's flip replaced.
FROZEN_V1_SNAPSHOT = REPO / "tests" / "unit" / "search" / "c5_spec_frozen_v1.yaml"


def real_spec_text() -> str:
    """The committed ``specs/search_spec.yaml`` text — **FROZEN_v2** since C5's re-issue."""
    return REAL_SPEC.read_text(encoding="utf-8")


def frozen_v1_spec_text() -> str:
    """The recorded **FROZEN_v1** text: exactly what the C0b flip produced and C5 consumed."""
    return FROZEN_V1_SNAPSHOT.read_text(encoding="utf-8")


def draft_spec_text() -> str:
    """The flip's **input of record**: the pre-flip DRAFT text (see the module docstring)."""
    return DRAFT_SPEC_SNAPSHOT.read_text(encoding="utf-8")


def provisional_spec_text(*, procedure: str) -> str:
    """A copy of the DRAFT spec with the draw-procedure leaf filled.

    This is how the drawer is exercised end to end on a copy: the procedure leaf is inserted
    exactly where the freeze inserted it, so the drawn manifest is the one the filled spec would
    carry (the drawn blocks do not depend on the pins, design C0b-11).
    """
    from aiquant.search.spec_fill import LeafFill, apply_fills

    fills = (
        LeafFill(
            path="seeds.certification_draw_procedure",
            value=procedure,
            source="C6-A3; PD39; docs/plan_phase0c.md C0",
            note="test copy (the rehearsal of the C0b freeze)",
            insert_after="seeds",
        ),
    )
    return apply_fills(draft_spec_text(), fills)


def days_between(first: str, last: str) -> int:
    """The number of calendar days in ``first..last`` inclusive."""
    return (date.fromisoformat(last) - date.fromisoformat(first)).days + 1


def every_day(first: str, last: str) -> list[str]:
    """Every ISO day from ``first`` to ``last`` inclusive."""
    start = date.fromisoformat(first)
    count = days_between(first, last)
    return [(start + timedelta(days=offset)).isoformat() for offset in range(count)]
