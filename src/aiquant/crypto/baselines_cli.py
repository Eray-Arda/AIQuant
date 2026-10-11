"""``python -m aiquant.crypto.baselines_cli``: the three baselines, the benchmark and the report.

Behind ``make crypto-baselines`` (plan_phase0b PB5: "the real-data entry point producing
``reports/pb5/baselines.{json,md}`` ... per baseline per day: net account return, gross P&L,
funding, trading costs, exposure, turnover, drawdown, the missing-data decisions, the eligible
count; the 1x/2x/3x scenarios without window selection; the [G p.20] fields that apply").

Two modes:

1. **Real data** (the default): reads the frozen crypto spec (``FROZEN_v2``; any other status
   refuses), the PB2 universe from the membership log (``universe_member`` rows written by
   ``aiquant.crypto.universe_audit``; R-1: the baselines rank and trade the PB2 universe and never
   re-decide it), the PB1 archive (klines -> daily bars and the PD20 fill bars, fundingRate ->
   realized settlements, markPriceKlines -> the settlement marks, exchangeInfo -> the lot steps
   and minimum notional), runs the decision-day driver for every decision (D113(b)'s 12-significant-
   digit target precision) and writes the committed aggregates plus the gitignored detail rows.
2. ``--fixture pb5``: replays the pb5 fixture world's **inputs only** through the same API (the
   fixture manifest guard runs first), for the reproduce-and-diff check.

``--freeze`` writes ``reports/pb5/baseline_freeze.json`` ([G p.16]: the three baselines frozen -
spec hash + code commit - before any agent search). The manifest is printed on every run.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

from aiquant.crypto.baselines import daily as daily_module
from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    BaselineParameters,
    DailyBar,
    FundingRow,
    HourlyBar,
    InstrumentTerms,
    TargetPrecision,
    index_by_instrument,
)
from aiquant.crypto.baselines.pb5_fixture import (
    DEFAULT_PB5_FIXTURE_DIR,
    load_pb5_fixture,
    pb5_calendar_decisions,
    pb5_carry_decision_days,
)
from aiquant.crypto.baselines.report import (
    ANNUALIZATION,
    BaselineReport,
    BaselineSource,
    MissingDecision,
    baseline_report,
    freeze_manifest,
    write_report,
)
from aiquant.crypto.baselines.trend import decision_instant_utc
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.fixture_world import manifest_problems
from aiquant.crypto.spec import CryptoSpec, load_frozen_crypto_spec, spec_hash
from aiquant.engine.canonical import events_hash
from aiquant.runs.provenance import code_commit

DEFAULT_SPEC_PATH = Path("specs/crypto_spec.yaml")
DEFAULT_MEMBERSHIP_LOG = Path("data/reports/pb2/membership_log.jsonl.gz")
DEFAULT_OUT_DIR = Path("reports/pb5")
DEFAULT_DETAIL_DIR = Path("data/reports/pb5")
DEFAULT_FREEZE_OUT = Path("reports/pb5/baseline_freeze.json")
REPO_ROOT = Path(__file__).resolve().parents[3]

#: The carry arms of [G p.16] (BTC and ETH: "both histories and contract specifications exist").
CARRY_ARMS = ("binance_usdm:BTCUSDT", "binance_usdm:ETHUSDT")

#: The pb5 fixture's declared three-day account window (``01_trend.yaml`` ``three_day_series``).
FIXTURE_TREND_DAYS = 3


# ------------------------------------------------------------------------------- fixture mode
@dataclass(frozen=True)
class FixtureRun:
    """The pb5 fixture replay: the report, the per-baseline hashes and the freeze manifest."""

    report: BaselineReport
    baseline_hashes: Mapping[str, str]
    digest: str


def run_pb5_fixture(
    directory: Path | str = DEFAULT_PB5_FIXTURE_DIR,
    *,
    spec_path: Path | str = DEFAULT_SPEC_PATH,
    extra_eligibility: Mapping[date, Sequence[str]] | None = None,
    precision: TargetPrecision | None = None,
) -> FixtureRun:
    """Replay the pb5 fixture world's inputs through the production API (no expected value read).

    Raises:
        InputError: the fixture manifest is violated or a needed input is missing.
    """
    root = Path(directory)
    problems = manifest_problems(root)
    if problems:
        raise InputError("the pb5 fixture manifest is violated: " + "; ".join(problems))
    spec = load_frozen_crypto_spec(spec_path)
    inputs = load_pb5_fixture(
        root,
        spec=spec,
        spec_path=spec_path,
        precision=precision if precision is not None else TargetPrecision.exact(),
        extra_eligibility=extra_eligibility,
    )
    carry_days = pb5_carry_decision_days(root) or tuple(
        sorted(pb5_calendar_decisions(root).values())
    )
    return _run_fixture(inputs, spec, spec_path, carry_days=carry_days)


def _run_fixture(
    inputs: BaselineInputs,
    spec: CryptoSpec,
    spec_path: Path | str,
    *,
    carry_days: Sequence[date] | None = None,
) -> FixtureRun:
    """Run the fixture's own windows through the production API (one record per baseline).

    The pb5 world declares sparse decisions (a trend decision day, three xsmom decisions and three
    carry condition days) and only the hourly bars its own assertions need, so the fixture replay
    uses the **module-level rules** (one book, one execution, one account) instead of the
    decision-day driver - the driver walks consecutive days and needs a complete mark series, which
    is what a real-data run has and a minimal fixture deliberately does not.
    """
    from aiquant.crypto.baselines import carry as carry_module
    from aiquant.crypto.baselines import trend as trend_module
    from aiquant.crypto.baselines import xsmom as xsmom_module
    from aiquant.crypto.baselines.report import (
        carry_source,
        trend_source,
        venue_benchmark_source,
        xsmom_source,
    )
    from aiquant.crypto.baselines.venue_benchmark import venue_benchmark

    days = inputs.decision_days()
    if not days:
        raise InputError("the fixture declares no decision day")
    trend_day = days[0]
    book = trend_module.trend_book(inputs, trend_day)
    execution = trend_module.trend_execution(inputs, book)
    account = trend_module.trend_account(inputs, execution, days=FIXTURE_TREND_DAYS)
    trend_missing = tuple(
        MissingDecision(
            day=trend_day,
            instrument_id=signal.instrument_id,
            reason_code=_reason(signal.skip_reason or ""),
        )
        for signal in book.skipped
    )
    sources: list[BaselineSource] = [
        trend_source(inputs, execution, account, missing_data=trend_missing)
    ]
    hashes: dict[str, str] = {
        "trend": events_hash(
            [
                dict(book.as_mapping()),
                dict(execution.as_mapping()),
                dict(account.as_mapping()),
            ]
        )
    }
    if len(days) > 1:
        xsmom_decisions = [xsmom_module.xsmom_decision(inputs, day) for day in days[1:]]
        xsmom_account = xsmom_module.xsmom_account(inputs, xsmom_decisions)
        xsmom_missing = tuple(
            MissingDecision(
                day=decision.decision_day,
                instrument_id=instrument_id,
                reason_code=_reason(reason),
            )
            for decision in xsmom_decisions
            for instrument_id, reason in decision.ranking.skipped
        )
        sources.append(xsmom_source(inputs, xsmom_account, missing_data=xsmom_missing))
        hashes["xsmom"] = events_hash(
            [dict(decision.legs.as_mapping()) for decision in xsmom_decisions]
            + [dict(xsmom_account.as_mapping())]
        )
        comparison_days = tuple(
            day for day in days if day - timedelta(days=1) in inputs.eligibility
        )
        try:
            benchmark = venue_benchmark(inputs, comparison_days)
        except InputError as error:
            # the fixture declares only its own decision days; the benchmark's comparison instants
            # need the day BEFORE them (PD18's lag), which the caller supplies through
            # ``extra_eligibility``. Without it the benchmark is skipped and said so, never guessed.
            sys.stderr.write(f"venue benchmark skipped: {error}\n")
        else:
            sources.append(venue_benchmark_source(benchmark))
            hashes["venue_benchmark"] = events_hash([dict(benchmark.as_mapping())])
    arms = _declared_arms(inputs)
    if arms:
        # the carry's condition days are declared on the fixture's calendar (CD1..CD3); the
        # condition needs no eligible universe (it reads realized settlements only, [G p.16])
        walk_days = tuple(carry_days) if carry_days else days
        opened: dict[str, Any] = {}
        carry_records: list[Mapping[str, object]] = []
        for day in walk_days:
            instant = decision_instant_utc(day)
            for perp_id, spot_id in sorted(arms.items()):
                condition = carry_module.carry_condition(inputs, perp_id, instant)
                carry_records.append(dict(condition.as_mapping()))
                state = opened.get(perp_id)
                if condition.condition_met and state is None:
                    state = carry_module.carry_open(
                        inputs,
                        instrument_id=perp_id,
                        spot_instrument_id=spot_id,
                        decision_day=day,
                    )
                    opened[perp_id] = state
                    carry_records.append(dict(state.as_mapping()))
                elif not condition.condition_met and state is not None:
                    close = carry_module.carry_close(inputs, state, exit_day=day)
                    payments = carry_module.carry_payments(
                        inputs,
                        state,
                        until_utc=close.exit_instant_utc,
                    )
                    flows = carry_module.carry_ledger_flows(state, close, payments)
                    carry_records.extend(dict(item.as_mapping()) for item in payments)
                    carry_records.append(dict(close.as_mapping()))
                    carry_records.append(dict(flows.as_mapping()))
                    sources.append(carry_source(state, close, flows, payments))
                    hashes["carry"] = events_hash(carry_records)
                    del opened[perp_id]
    header = _header(spec, spec_path, inputs, days)
    report = baseline_report(header=header, sources=tuple(sources))
    digest = events_hash([dict(report.as_mapping())])
    return FixtureRun(report=report, baseline_hashes=MappingProxyType(hashes), digest=digest)


def _run_daily(inputs: BaselineInputs, spec: CryptoSpec, spec_path: Path | str) -> FixtureRun:
    """Run the decision-day driver over consecutive decisions (the real-data path).

    Every decision day of the PB2 universe is a rebalance day ([G p.16]'s once-daily schedule); the
    driver needs a mark series covering the settlements inside each interval, which a real run's
    ``markPriceKlines`` feed provides.
    """
    days = inputs.decision_days()
    arms = _declared_arms(inputs)
    series = daily_module.run_all(inputs, days, arms=arms)
    sources = {
        name: _source_from_records(name, records, inputs) for name, records in series.items()
    }
    header = _header(spec, spec_path, inputs, days)
    report = baseline_report(header=header, sources=tuple(sources.values()))
    hashes = {
        name: events_hash([dict(record.as_mapping()) for record in records])
        for name, records in series.items()
    }
    digest = events_hash([dict(report.as_mapping())])
    return FixtureRun(report=report, baseline_hashes=MappingProxyType(hashes), digest=digest)


def _declared_arms(inputs: BaselineInputs) -> Mapping[str, str]:
    """The carry arms present in the world ([G p.16]: BTC and ETH only)."""
    out: dict[str, str] = {}
    for perp_id in CARRY_ARMS:
        terms = inputs.terms.get(perp_id)
        if terms is None:
            continue
        spot = [
            name
            for name, row in inputs.terms.items()
            if row.is_spot and name.split(":")[1].startswith(terms.symbol)
        ]
        if len(spot) == 1:
            out[perp_id] = spot[0]
    return MappingProxyType(out)


def _source_from_records(
    name: str,
    records: Sequence[daily_module.DailyBaselineRecord],
    inputs: BaselineInputs,
) -> BaselineSource:
    """Map one baseline's daily records onto the report contract.

    The [G p.16] 1x/2x/3x scenarios and the no-cost variant come from the driver's per-day
    ``cost_scenarios`` (every series is a full end-to-end recomputation); the account equity path
    comes from the records' own closings, so the packet reconciles with the account it reports.
    """
    parameters = inputs.parameters_or_raise
    denominators = _denominators(parameters)
    denominator, label = denominators[name]
    scenario_names = sorted(
        {
            key
            for record in records
            for key in record.cost_scenarios
            if key != daily_module.NO_COST_KEY
        }
    )
    starting = records[0].equity_start_usd if records else parameters.starting_equity_usd
    return BaselineSource(
        name=name,
        label=_labels()[name],
        denominator_usd=denominator,
        denominator_label=label,
        precision_text=parameters.precision.text,
        starting_equity_usd=starting,
        equity_usd=tuple(record.equity_end_usd for record in records),
        cost_scenarios=MappingProxyType(
            {
                scenario: tuple(record.cost_scenarios[scenario] for record in records)
                for scenario in scenario_names
            }
        ),
        days=tuple(record.day for record in records),
        net_returns=tuple(record.net_return for record in records),
        no_cost_returns=tuple(record.no_cost_return for record in records),
        gross_pnl_usd=tuple(record.gross_pnl_usd for record in records),
        funding_usd=tuple(record.funding_usd for record in records),
        trading_costs_usd=tuple(record.trading_costs_usd for record in records),
        gross_exposure=tuple(record.gross_exposure for record in records),
        net_exposure=tuple(record.net_exposure for record in records),
        turnover=tuple(record.turnover for record in records),
        cost_components=MappingProxyType(
            {
                record.day: MappingProxyType(
                    {
                        "fee": record.fee_usd,
                        "half_spread": record.half_spread_usd,
                        "impact": record.slippage_impact_usd,
                    }
                )
                for record in records
            }
        ),
        contributions=MappingProxyType({record.day: record.contributions for record in records}),
        signed_exposure=MappingProxyType(
            {record.day: record.signed_exposure for record in records}
        ),
        eligible_counts=MappingProxyType(
            {
                record.day: len(inputs.eligibility.get(record.day, ()))
                for record in records
                if record.day in inputs.eligibility
            }
        ),
        missing_data=_missing_data(records),
    )


def _labels() -> Mapping[str, str]:
    return MappingProxyType(
        {
            "trend": (
                "the time-series trend baseline ([G p.16]); a volatility target is a convention, "
                "not a promise ([G p.19])"
            ),
            "xsmom": (
                "the cross-sectional momentum baseline ([G p.16]): a project adaptation, not an "
                "exact Liu-Tsyvinski-Wu claim"
            ),
            "carry": (
                "the funding-carry baseline ([G p.16]): financing and limits to arbitrage, not a "
                "constant yield"
            ),
            "venue_benchmark": (
                "the equal-weight venue return benchmark with one-decision-lagged membership "
                "(PD18, [G p.15]): the market-wide label does not apply to it"
            ),
        }
    )


def _denominators(parameters: BaselineParameters) -> Mapping[str, tuple[Fraction, str]]:
    starting = parameters.starting_equity_usd
    return MappingProxyType(
        {
            "trend": (starting, "1.0 starting equity with the PD21 cash buffer disclosed"),
            "xsmom": (starting, "1.0 starting equity ([G p.16])"),
            "carry": (
                starting * parameters.carry_design_capital_fraction,
                "the committed capital 1.15E (PD16 v2/D84); the deployed figure is reported beside "
                "it (D99 E-2)",
            ),
            "venue_benchmark": (Fraction(1), "1.0 (a return-space comparator; [G p.15])"),
        }
    )


def _missing_data(
    records: Sequence[daily_module.DailyBaselineRecord],
) -> tuple[MissingDecision, ...]:
    """The [G p.16] missing-data decisions of a series, per instrument where one is known.

    A PD22 skip names its instrument and its [G p.7] code; a decision-level note (no book, a
    suspended rebalance) is recorded with an empty instrument id and its own code, so a missing
    value is never a silent zero.
    """
    out: list[MissingDecision] = []
    for record in records:
        for instrument_id, code in record.skipped:
            out.append(
                MissingDecision(day=record.day, instrument_id=instrument_id, reason_code=code)
            )
        if record.note:
            out.append(
                MissingDecision(day=record.day, instrument_id="", reason_code=_reason(record.note))
            )
    return tuple(out)


def _reason(note: str) -> str:
    """The [G p.7] reason code a note names, defaulting to ``unknown`` (never a silent zero)."""
    for code in (
        "pre_listing",
        "no_trade",
        "outage",
        "late_publication",
        "schema_error",
        "terminated",
    ):
        if code in note:
            return code
    return "unknown"


def _header(
    spec: CryptoSpec,
    spec_path: Path | str,
    inputs: BaselineInputs,
    days: Sequence[date],
) -> Mapping[str, Any]:
    commit = code_commit(REPO_ROOT, allow_dirty=True)
    parameters = inputs.parameters_or_raise
    sample = f"{min(days).isoformat()} .. {max(days).isoformat()}" if days else "none"
    return MappingProxyType(
        {
            "report": "pb5_crypto_baselines",
            "spec_path": str(spec_path),
            "spec_status": str(spec.value("metadata.status")),
            "spec_file_sha256": spec.sha256,
            "spec_canonical_json_sha256": spec_hash(spec.tree),
            "code_commit": commit,
            "code_commit_short": commit[:7],
            "venue": "binance_usdm (linear stablecoin-margined perpetuals; [G p.13])",
            "sample_dates": sample,
            "decision_days": len(days),
            "fill_convention": (
                "PD20/D83: the open of the first hourly bar opening one hour after the 00:00 UTC "
                "decision; no fill occurs at the signal price"
            ),
            "precision": parameters.precision.text,
            "annualization": ANNUALIZATION,
            "cost_scenario": (
                "declared conservative cost scenario (PD10: taker 5 bp + half-spread 2 bp + impact "
                "3 bp per side at 1x/2x/3x)"
            ),
            "starting_equity_usd": str(parameters.starting_equity_usd),
            "eligible_source": (
                "the PB2 eligibility ledger (R-1: the baselines rank and trade that universe and "
                "never re-decide it)"
            ),
            "verdict_label": "VENUE ADAPTATION (venue, sample and specification version stated)",
            "no_flattering_window": (
                "[G p.16]: every cost scenario is computed end to end; no window is selected"
            ),
        }
    )


# ----------------------------------------------------------------------------------- freeze
def print_freeze(
    run: FixtureRun, spec_path: Path | str, *, frozen_at_utc: str
) -> Mapping[str, Any]:
    """Print and return the freeze manifest ([G p.16]: spec hash, commit, baseline hashes)."""
    spec = load_frozen_crypto_spec(spec_path)
    commit = code_commit(REPO_ROOT, allow_dirty=True)
    denominators = {name: source.denominator_label for name, source in run.report.sources.items()}
    manifest = freeze_manifest(
        spec_path=str(spec_path),
        spec_status=str(spec.value("metadata.status")),
        spec_file_sha256=spec.sha256,
        spec_canonical_json_sha256=spec_hash(spec.tree),
        code_commit=commit,
        frozen_at_utc=frozen_at_utc,
        baseline_hashes={
            name: (f"src/aiquant/crypto/baselines/{name}.py", digest)
            for name, digest in run.baseline_hashes.items()
        },
        denominators=denominators,
    )
    payload = json.dumps(_jsonable(dict(manifest.as_mapping())), sort_keys=True, indent=2)
    digest = hashlib.sha256((payload + "\n").encode("utf-8")).hexdigest()
    sys.stdout.write(
        "baseline freeze manifest ([G p.16]: saved before any agent search)\n"
        + payload
        + f"\nmanifest sha256={digest}\n"
    )
    return manifest.as_mapping()


def _jsonable(value: Any) -> Any:
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, date):
        return value.isoformat()
    return value


# ------------------------------------------------------------------------------- real data
def read_eligibility_log(path: Path | str) -> Mapping[date, tuple[str, ...]]:
    """The PB2 universe per decision from the gitignored membership log (``universe_member`` rows).

    Raises:
        InputError: the log is missing or a row is not a ``universe_member`` record.
    """
    log = Path(path)
    if not log.is_file():
        raise InputError(
            f"{log}: the PB2 membership log is missing; run `make crypto-audit` first "
            "(the baselines rank and trade the PB2 universe, R-1)"
        )
    grouped: dict[date, list[str]] = {}
    with gzip.open(log, "rt", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, Mapping) or "decision_time_utc" not in row:
                raise InputError(f"{log}: a row is not a universe_member record")
            day = datetime.fromisoformat(
                str(row["decision_time_utc"]).replace("Z", "+00:00")
            ).date()
            if row.get("eligible"):
                grouped.setdefault(day, []).append(str(row["instrument_id"]))
    if not grouped:
        raise InputError(f"{log}: no eligible instrument at any decision")
    return MappingProxyType({day: tuple(sorted(ids)) for day, ids in sorted(grouped.items())})


def load_real_inputs(
    *,
    spec: CryptoSpec,
    spec_path: Path | str,
    membership_log: Path | str,
    klines_manifest: Path | str,
    funding_manifest: Path | str | None,
    mark_manifest: Path | str | None,
    exchange_info: Path | str,
    raw_root: Path | str,
) -> BaselineInputs:
    """Build the real-data inputs from the PB1 archive and the PB2 universe.

    The readers are deliberately strict: a file whose rows do not match the documented shape is
    refused (D88: never parsed best-effort), and an instrument without metadata cannot be sized.

    Raises:
        InputError: a needed manifest, snapshot or metadata row is missing.
    """
    from aiquant.adapters.binance_archive import Feed, parse_funding_csv
    from aiquant.crypto.universe_audit import daily_bars_for_rows, manifest_provider

    eligibility = read_eligibility_log(membership_log)
    decision_days = sorted(eligibility)
    parameters = BaselineParameters.from_spec(spec, spec_path=spec_path)
    terms = _terms_from_exchange_info(exchange_info)
    klines = _manifest_entries(klines_manifest)
    provider = manifest_provider(klines)
    fill_hours = {day - timedelta(days=1) for day in decision_days} | set(decision_days)
    daily: list[DailyBar] = []
    hourly: list[HourlyBar] = []
    marks: list[HourlyBar] = []
    for symbol, entries in sorted(klines.items()):
        instrument_id = _instrument_id(symbol)
        for entry in entries:
            rows = _parse_zip_rows(raw_root, provider, entry, Feed.UM_KLINES)
            daily.extend(_daily_rows(instrument_id, daily_bars_for_rows(rows)))
            hourly.extend(_fill_rows(instrument_id, rows, fill_hours))
    funding: list[FundingRow] = []
    if funding_manifest is not None:
        for symbol, entries in sorted(_manifest_entries(funding_manifest).items()):
            instrument_id = _instrument_id(symbol)
            for entry in entries:
                text = _zip_text(
                    raw_root, manifest_provider(_manifest_entries(funding_manifest)), entry
                )
                parsed = parse_funding_csv(text, str(entry.get("snapshot_id", symbol)))
                funding.extend(
                    FundingRow(
                        instrument_id=instrument_id,
                        calc_time_utc=_floor_hour_ms(row.calc_time_ms),
                        interval_hours=int(row.funding_interval_hours),
                        rate_decimal=Fraction(str(row.last_funding_rate_decimal)),
                    )
                    for row in parsed.rows
                )
    if mark_manifest is not None:
        for symbol, entries in sorted(_manifest_entries(mark_manifest).items()):
            instrument_id = _instrument_id(symbol)
            for entry in entries:
                rows = _parse_zip_rows(raw_root, provider, entry, Feed.UM_MARK_PRICE_KLINES)
                marks.extend(_mark_rows(instrument_id, rows))
    return BaselineInputs(
        daily_bars=index_by_instrument(daily),
        hourly_bars=index_by_instrument(hourly),
        mark_bars=index_by_instrument(marks),
        funding=index_by_instrument(funding),
        terms=MappingProxyType({row.instrument_id: row for row in terms}),
        eligibility=eligibility,
        parameters=parameters,
    )


def _instrument_id(symbol: str) -> str:
    return f"binance_usdm:{symbol}"


def _manifest_entries(path: Path | str) -> Mapping[str, list[Mapping[str, Any]]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise InputError(f"{path}: no entries list")
    out: dict[str, list[Mapping[str, Any]]] = {}
    for entry in entries:
        if not isinstance(entry, Mapping) or "symbol" not in entry:
            raise InputError(f"{path}: every entry must name a symbol")
        out.setdefault(str(entry["symbol"]), []).append(entry)
    return out


def _zip_text(raw_root: Path | str, provider: str, entry: Mapping[str, Any]) -> str:
    import zipfile

    snapshot_id = str(entry["snapshot_id"])
    directory = Path(raw_root) / provider / snapshot_id
    files = [
        path
        for path in sorted(directory.iterdir())
        if path.is_file() and path.name != "manifest.json"
    ]
    if len(files) != 1 or files[0].suffix != ".zip":
        raise InputError(f"{directory}: expected exactly one snapshot zip")
    with zipfile.ZipFile(files[0]) as archive:
        names = archive.namelist()
        if len(names) != 1:
            raise InputError(f"{files[0]}: expected exactly one zip member")
        return archive.read(names[0]).decode("utf-8")


def _parse_zip_rows(
    raw_root: Path | str, provider: str, entry: Mapping[str, Any], feed: Any
) -> Sequence[Any]:
    from aiquant.adapters.binance_archive import parse_kline_csv

    text = _zip_text(raw_root, provider, entry)
    return parse_kline_csv(feed, text, str(entry.get("snapshot_id", ""))).rows


def _daily_rows(instrument_id: str, bars: Sequence[Any]) -> Iterable[DailyBar]:
    for bar in bars:
        usable = bar.is_usable if hasattr(bar, "is_usable") else bar.hours == 24
        yield DailyBar(
            instrument_id=instrument_id,
            day_utc=bar.day,
            close_usd=bar.close,
            quote_volume_usd=bar.quote_volume,
            hours_present=int(bar.hours),
            usable=bool(usable),
            reason=None
            if usable
            else (bar.stale_reason if hasattr(bar, "stale_reason") else "no_trade"),
        )


def _fill_rows(instrument_id: str, rows: Sequence[Any], days: set[date]) -> Iterable[HourlyBar]:
    for row in rows:
        opened = datetime.fromtimestamp(row.open_time_ms / 1000, tz=UTC)
        hour = opened.hour
        if hour not in (0, 1) or opened.date() not in days:
            continue
        yield HourlyBar(
            instrument_id=instrument_id,
            open_time_utc=opened,
            close_time_utc=datetime.fromtimestamp(row.close_time_ms / 1000, tz=UTC),
            open_usd=Fraction(str(row.open)),
            close_usd=Fraction(str(row.close)),
            quote_volume_usd=Fraction(str(row.quote_volume)),
        )


def _mark_rows(instrument_id: str, rows: Sequence[Any]) -> Iterable[HourlyBar]:
    for row in rows:
        opened = datetime.fromtimestamp(row.open_time_ms / 1000, tz=UTC)
        yield HourlyBar(
            instrument_id=instrument_id,
            open_time_utc=opened,
            close_time_utc=datetime.fromtimestamp(row.close_time_ms / 1000, tz=UTC),
            open_usd=Fraction(str(row.open)),
            close_usd=Fraction(str(row.close)),
            quote_volume_usd=Fraction(0),
        )


def _floor_hour_ms(milliseconds: int) -> datetime:
    """The venue's settlement time floored to the hour (D98/PB1's 1 ms artefact rule)."""
    instant = datetime.fromtimestamp(milliseconds / 1000, tz=UTC)
    return instant.replace(minute=0, second=0, microsecond=0)


def _terms_from_exchange_info(path: Path | str) -> list[InstrumentTerms]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    symbols = payload.get("symbols")
    if not isinstance(symbols, list) or not symbols:
        raise InputError(f"{path}: the exchangeInfo payload has no symbols")
    out: list[InstrumentTerms] = []
    for row in symbols:
        if not isinstance(row, Mapping) or row.get("contractType") != "PERPETUAL":
            continue
        symbol = str(row["symbol"])
        out.append(
            InstrumentTerms(
                instrument_id=_instrument_id(symbol),
                symbol=symbol,
                lot_step=_filter_value(row, "LOT_SIZE", "stepSize"),
                min_notional_usd=_min_notional(row),
                funding_interval_hours=None,
            )
        )
    return out


def _filter_value(row: Mapping[str, Any], family: str, key: str) -> Fraction:
    for item in row.get("filters", []):
        if isinstance(item, Mapping) and item.get("filterType") == family and key in item:
            return Fraction(str(item[key]))
    raise InputError(f"{row.get('symbol')}: no {family}.{key} in the exchangeInfo row")


def _min_notional(row: Mapping[str, Any]) -> Fraction:
    for family, key in (("MIN_NOTIONAL", "notional"), ("NOTIONAL", "minNotional")):
        for item in row.get("filters", []):
            if isinstance(item, Mapping) and item.get("filterType") == family and key in item:
                return Fraction(str(item[key]))
    raise InputError(f"{row.get('symbol')}: no minimum-notional filter in the exchangeInfo row")


def _write_detail(run: FixtureRun, detail_dir: Path | str) -> tuple[str, int]:
    """Write the gitignored per-day **per-instrument** detail rows (deterministic gzip).

    One row per baseline, day and instrument, carrying that instrument's signed contribution and its
    signed target/exposure on the baseline's denominator (the aggregate report keeps only the
    summaries, [G p.32]'s storage discipline: high-resolution detail lives in the gitignored zone).
    Returns the file's SHA-256 and its row count for the printed header.
    """
    directory = Path(detail_dir)
    directory.mkdir(parents=True, exist_ok=True)
    rows = 0
    path = directory / "baselines_detail.jsonl.gz"
    with (
        path.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as handle,
    ):
        for name, source in sorted(run.report.sources.items()):
            for record in source.days:
                contributions = source.contributions.get(record, {})
                exposures = source.signed_exposure.get(record, {})
                instruments = sorted(set(contributions) | set(exposures))
                if not instruments:
                    instruments = [""]
                for instrument_id in instruments:
                    value = contributions.get(instrument_id)
                    exposure = exposures.get(instrument_id)
                    line = json.dumps(
                        {
                            "baseline": name,
                            "day": record.isoformat(),
                            "instrument_id": instrument_id,
                            "contribution": None if value is None else str(value),
                            "signed_exposure": None if exposure is None else str(exposure),
                            "eligible_count": source.eligible_counts.get(record),
                        },
                        sort_keys=True,
                        ensure_ascii=False,
                    )
                    handle.write((line + "\n").encode("utf-8"))
                    rows += 1
    return hashlib.sha256(path.read_bytes()).hexdigest(), rows


def _utc_now_text() -> str:
    """The run's own clock, in the fixture's quoted-instant convention ([G p.16] freeze field)."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _load_extra_eligibility(path: Path | str | None) -> Mapping[date, Sequence[str]] | None:
    """Load the declared extra eligible sets (the benchmark's comparison instants, R-1)."""
    if path is None:
        return None
    document = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(document, Mapping):
        raise InputError(f"{path}: the document must be a mapping of day -> ids")
    out: dict[date, Sequence[str]] = {}
    for key, value in document.items():
        if not isinstance(value, list):
            raise InputError(f"{path}: {key} must map to a list of instrument ids")
        out[date.fromisoformat(str(key))] = tuple(str(item) for item in value)
    return MappingProxyType(out)


def main(argv: Sequence[str] | None = None) -> int:
    """``make crypto-baselines``: the baselines, the benchmark and the report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH)
    parser.add_argument("--fixture", default=None, help="'pb5' replays the pb5 fixture world")
    parser.add_argument("--fixture-dir", type=Path, default=DEFAULT_PB5_FIXTURE_DIR)
    parser.add_argument("--universe-file", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--detail-dir", type=Path, default=DEFAULT_DETAIL_DIR)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--freeze-out", type=Path, default=DEFAULT_FREEZE_OUT)
    parser.add_argument("--membership-log", type=Path, default=DEFAULT_MEMBERSHIP_LOG)
    parser.add_argument("--klines-manifest", type=Path, default=None)
    parser.add_argument("--funding-manifest", type=Path, default=None)
    parser.add_argument("--mark-manifest", type=Path, default=None)
    parser.add_argument("--exchange-info", type=Path, default=None)
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw/binance-um"))
    args = parser.parse_args(argv)

    if args.fixture == "pb5":
        run = run_pb5_fixture(
            args.fixture_dir,
            spec_path=args.spec,
            extra_eligibility=_load_extra_eligibility(args.universe_file),
        )
    elif args.fixture is None:
        spec = load_frozen_crypto_spec(args.spec)
        if args.klines_manifest is None or args.exchange_info is None:
            raise SystemExit(
                "the real-data run needs --klines-manifest and --exchange-info; the PB5 report is "
                "never produced from a partial archive"
            )
        inputs = load_real_inputs(
            spec=spec,
            spec_path=args.spec,
            membership_log=args.membership_log,
            klines_manifest=args.klines_manifest,
            funding_manifest=args.funding_manifest,
            mark_manifest=args.mark_manifest,
            exchange_info=args.exchange_info,
            raw_root=args.raw_root,
        )
        run = _run_daily(inputs, spec, args.spec)
    else:
        raise SystemExit(f"unknown fixture {args.fixture!r}; expected 'pb5'")

    json_hash, md_hash = write_report(run.report, args.out_dir)
    detail_hash, detail_rows = _write_detail(run, args.detail_dir)
    sys.stdout.write(
        f"baselines={len(run.report.sources)} days="
        f"{max(len(source.days) for source in run.report.sources.values())}\n"
        f"baselines.json sha256={json_hash}\nbaselines.md sha256={md_hash}\n"
        f"detail rows={detail_rows} sha256={detail_hash}\n"
        f"report digest={run.digest}\n"
    )
    frozen_at = _utc_now_text()
    manifest = print_freeze(run, args.spec, frozen_at_utc=frozen_at)
    if args.freeze:
        args.freeze_out.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(_jsonable(dict(manifest)), sort_keys=True, indent=2)
        args.freeze_out.write_text(payload + "\n", encoding="utf-8")
        sys.stdout.write(f"wrote {args.freeze_out}\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
