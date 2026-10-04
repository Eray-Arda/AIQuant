#!/usr/bin/env python3
"""Independent self-check of the WP7 hand fixtures (stdlib + PyYAML only; imports no project code).

It re-derives, from the fixture INPUTS and from the rules of specs/wp7_conventions.md, everything the fixtures claim:

* NYSE facts: weekday, session or holiday, early closes, DST offset, close instants in UTC. The calendar is hand-coded here
  from the published NYSE lists (2024 list from the task, 2023 list, 2025-01-01) and cross-checked against zoneinfo.
* available_at of every row (D9 filing-date rule, D12 acceptance-timestamp rule with an explicit delay input and the illustrative
  month_end_close schedule), published_at and event_time stand-ins (P2), row-level schema rules (W01).
* the three-step join (W03), vintage screen (W04), recency / tie / inconsistency rules (W05), reason codes and details (W06),
  period selection, staleness and the June rule (W08), the hindsight audit (W06 layer 2).
* the two invariants (W10) on fixtures 02 and 03, and the three named wrong strategies of fixture 04.

It compares every `expected` record of every fixture with the re-derived result. Exit code 0 only if everything agrees.
Usage: python3 verify_oracle.py   (run from anywhere)
"""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from zoneinfo import ZoneInfo

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES: list[str] = []
CHECKS = 0


def check(cond: bool, msg: str) -> None:
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


# ----------------------------------------------------------------------------------------------------------------------
# Calendar (hand-coded from the published NYSE lists)
# ----------------------------------------------------------------------------------------------------------------------
def D(s: str) -> date:
    return date.fromisoformat(s)


HOLIDAYS = {D(s) for s in [
    # 2023
    "2023-01-02", "2023-01-16", "2023-02-20", "2023-04-07", "2023-05-29", "2023-06-19", "2023-07-04", "2023-09-04",
    "2023-11-23", "2023-12-25",
    # 2024
    "2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27", "2024-06-19", "2024-07-04", "2024-09-02",
    "2024-11-28", "2024-12-25",
    # 2025 (only January is used)
    "2025-01-01", "2025-01-09",
]}
EARLY_CLOSES = {D(s) for s in ["2023-07-03", "2023-11-24", "2024-07-03", "2024-11-29", "2024-12-24"]}
DST_RANGES = [(D("2023-03-12"), D("2023-11-05")), (D("2024-03-10"), D("2024-11-03")), (D("2025-03-09"), D("2025-11-02"))]
NY = ZoneInfo("America/New_York")
UTC = timezone.utc


def parse_utc(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_session(d: date) -> bool:
    return d.weekday() < 5 and d not in HOLIDAYS


def dst_on_session_date(d: date) -> bool:
    return any(s <= d < e for s, e in DST_RANGES)


def close_utc(d: date) -> datetime:
    hour = 13 if d in EARLY_CLOSES else 16
    off = 4 if dst_on_session_date(d) else 5
    return datetime(d.year, d.month, d.day, hour, 0, 0, tzinfo=UTC) + timedelta(hours=off)


def open_utc(d: date) -> datetime:
    off = 4 if dst_on_session_date(d) else 5
    return datetime(d.year, d.month, d.day, 9, 30, 0, tzinfo=UTC) + timedelta(hours=off)


def next_session_after(d: date) -> date:
    x = d + timedelta(days=1)
    while not is_session(x):
        x += timedelta(days=1)
    return x


def last_session_of_month(y: int, m: int) -> date:
    x = date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)
    while not is_session(x):
        x -= timedelta(days=1)
    return x


def month_end_closes(first_year: int = 2023, last_year: int = 2025) -> list[datetime]:
    return [close_utc(last_session_of_month(y, m)) for y in range(first_year, last_year + 1) for m in range(1, 13)]


SCHEDULE = month_end_closes()


def local_midnight_utc(d: date) -> datetime:
    """Start of the New York local day d, in UTC. DST is in effect at that midnight iff start < d <= end."""
    dst = any(s < d <= e for s, e in DST_RANGES)
    return datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=UTC) + timedelta(hours=4 if dst else 5)


def local_date(t: datetime) -> date:
    """New York local date of the UTC instant t (DST begins 07:00Z on the start date, ends 06:00Z on the end date)."""
    dst = any(datetime(s.year, s.month, s.day, 7, tzinfo=UTC) <= t < datetime(e.year, e.month, e.day, 6, tzinfo=UTC) for s, e in DST_RANGES)
    return (t - timedelta(hours=4 if dst else 5)).date()


def d9_available(filing_date: date) -> datetime:
    return close_utc(next_session_after(filing_date))


def d12_available(accepted: datetime, delay_hours: int, schedule: list[datetime] = SCHEDULE) -> datetime:
    ready = accepted + timedelta(hours=delay_hours)
    for c in schedule:
        if c > ready:
            return c
    raise ValueError("schedule exhausted")


def add_months(d: date, n: int) -> date:
    """d plus n calendar months, day clamped to the last day of the target month."""
    idx = d.year * 12 + (d.month - 1) + n
    y, m = divmod(idx, 12)
    m += 1
    last = (date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)).day
    return date(y, m, min(d.day, last))


def stale(period_end: date, decision_local: date, max_age_months: int) -> bool:
    return period_end < add_months(decision_local, -max_age_months)


# ----------------------------------------------------------------------------------------------------------------------
# Rows and the reference join (W01, W03 - W08)
# ----------------------------------------------------------------------------------------------------------------------
VERIFIED = {"original", "amendment"}
VINTAGES = {"original", "amendment", "restated_unknown_vintage"}


class Reject(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Row:
    def __init__(self, raw: dict) -> None:
        self.raw = raw
        self.id = raw["row_id"]
        self.entity = raw["entity"]
        self.concept = raw["concept"]
        self.period = raw["period"]
        self.version = raw["version"]
        self.value = Fraction(str(raw["value"]))
        self.vintage = raw["vintage_status"]
        self.pub = parse_utc(raw["published_at"])
        self.prec = raw["published_at_precision"]
        self.avail = parse_utc(raw["available_at"])
        self.event = parse_utc(raw["event_time"])
        self.type = raw["fiscal_period"]["type"]
        self.period_end = D(raw["fiscal_period"]["period_end"])
        self.period_start = D(raw["fiscal_period"]["period_start"])


def validate_rows(rows: list[Row], where: str) -> None:
    keys = set()
    for r in rows:
        k = (r.entity, r.period, r.concept, r.version)
        check(k not in keys, f"{where}: duplicate key {k}")
        keys.add(k)
        check(isinstance(r.version, int) and r.version >= 1, f"{where}: {r.id} version")
        check(r.vintage in VINTAGES, f"{where}: {r.id} vintage")
        check(r.avail >= r.pub, f"{where}: {r.id} available_at < published_at")
        check(r.avail >= r.event, f"{where}: {r.id} available_at < event_time")
        check(r.period == f"{r.type}:{r.period_end.isoformat()}", f"{where}: {r.id} period key vs fiscal_period")
        check(r.period_start <= r.period_end, f"{where}: {r.id} period_start")
        check(r.event == datetime(r.period_end.year, r.period_end.month, r.period_end.day, tzinfo=UTC) + timedelta(days=1),
              f"{where}: {r.id} event_time stand-in (P2)")
        check(r.raw["units"] == "USD", f"{where}: {r.id} units")
        if r.prec == "date":
            check(r.pub == local_midnight_utc(local_date(r.pub)), f"{where}: {r.id} date-only published_at must be local midnight")
        if r.vintage == "restated_unknown_vintage":
            check(r.raw.get("form") is None and r.raw.get("accession") is None
                  and r.raw.get("form_missing_reason") == "unknown" and r.raw.get("accession_missing_reason") == "unknown",
                  f"{where}: {r.id} unverified row must have null form/accession with reason codes (P10)")
        else:
            check(r.raw.get("form") is not None and r.raw.get("accession") is not None, f"{where}: {r.id} form/accession required")


def latest_version(rs: list[Row]) -> Row:
    for a in rs:
        for b in rs:
            if a.version > b.version and a.pub < b.pub:
                raise Reject("VERSION_ORDER_INCONSISTENT")
    top = max(rs, key=lambda r: r.pub)
    for o in rs:
        if o is top:
            continue
        if o.pub == top.pub or (local_date(o.pub) == local_date(top.pub) and (o.prec == "date" or top.prec == "date")):
            raise Reject("AMBIGUOUS_VERSION_ORDER")
    return top


def june_rule(d: datetime, offset: int) -> dict:
    ld = local_date(d)
    if ld.month != 6:
        raise Reject("NOT_A_JUNE_DECISION")
    if offset == 1:
        return {"annual": True, "calendar_year": ld.year - 1, "max_age_months": 18}
    if offset == 2:
        return {"annual": True, "calendar_year": ld.year - 2, "max_age_months": None}
    raise Reject("UNSUPPORTED_OFFSET")


def query(rows: list[Row], d: datetime, entity: str, concept: str, panel: str, rule: dict) -> dict:
    Y, N = rule["calendar_year"], rule["max_age_months"]
    ld = local_date(d)
    allrows = [r for r in rows if r.entity == entity and r.concept == concept]
    visible = [r for r in allrows if r.avail <= d]
    elig = visible if panel == "exploratory" else [r for r in visible if r.vintage in VERIFIED]
    groups: dict[str, list[Row]] = {}
    for r in elig:
        groups.setdefault(r.period, []).append(r)
    chosen: dict[str, Row | Reject] = {}
    for p, rs in groups.items():
        try:
            chosen[p] = latest_version(rs)
        except Reject as e:
            chosen[p] = e
    step2 = {p: c.version for p, c in chosen.items() if isinstance(c, Row)}
    out: dict = {"step1_row_ids": sorted(r.id for r in elig), "step2": step2}
    cands = [p for p in groups if p.startswith("FY:") and D(p[3:]).year == Y]
    if cands:
        p = max(cands, key=lambda x: D(x[3:]))
        c = chosen[p]
        if isinstance(c, Reject):
            return {"step1_row_ids": out["step1_row_ids"], "status": "rejected", "error_code": c.code}
        if N is not None and stale(c.period_end, ld, N):
            out.update(status="missing", reason_code="unknown", detail="STALE_OVER_MAX_AGE", value=None)
        else:
            out.update(status="selected", period=p, version=c.version, value=c.value, row_id=c.id)
            if panel == "exploratory":
                out["exclude_from_PIT_claim"] = c.vintage == "restated_unknown_vintage"
            return out
    else:
        unverified_y = panel == "pit" and any(
            r.vintage not in VERIFIED and r.type == "FY" and r.period_end.year == Y for r in visible)
        annual_periods = [D(p[3:]) for p in groups if p.startswith("FY:") and isinstance(chosen[p], Row)]
        if unverified_y:
            out.update(status="missing", reason_code="unknown", detail="UNVERIFIED_VINTAGE_ONLY", value=None,
                       route="exploratory_panel_only")
        elif not elig:
            out.update(status="missing", reason_code="unknown", detail="NO_VISIBLE_ROWS", value=None)
        elif N is not None and annual_periods and stale(max(annual_periods), ld, N):
            out.update(status="missing", reason_code="unknown", detail="STALE_OVER_MAX_AGE", value=None)
        else:
            out.update(status="missing", reason_code="unknown", detail="NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR", value=None)
    # layer 2: hindsight audit (reads the full dataset, never used for a decision)
    if not allrows:
        out["hindsight"] = {"reason_code": "unknown", "cause": "NO_ROW_IN_DATASET"}
    elif any(r.vintage in VERIFIED and r.type == "FY" and r.period_end.year == Y and r.avail > d for r in allrows):
        out["hindsight"] = {"reason_code": "late_publication", "cause": "LATE_PUBLICATION_AFTER_DECISION"}
    else:
        out["hindsight"] = {"reason_code": "unknown", "cause": "NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET"}
    return out


def layer1(res: dict) -> dict:
    return {k: v for k, v in res.items() if k != "hindsight"}


def compare(exp: dict, got: dict, where: str) -> None:
    check(exp["status"] == got["status"], f"{where}: status expected {exp['status']} got {got['status']} ({got})")
    if exp["status"] != got["status"]:
        return
    check(set(exp.get("step1_row_ids", [])) == set(got["step1_row_ids"]),
          f"{where}: step1 expected {exp.get('step1_row_ids')} got {got['step1_row_ids']}")
    if exp["status"] == "selected":
        check(exp["period"] == got["period"], f"{where}: period {exp['period']} vs {got['period']}")
        check(exp["version"] == got["version"], f"{where}: version {exp['version']} vs {got['version']}")
        check(Fraction(str(exp["value"])) == got["value"], f"{where}: value {exp['value']} vs {got['value']}")
        check(exp["row_id"] == got["row_id"], f"{where}: row_id {exp['row_id']} vs {got['row_id']}")
        check(exp["step2"] == got["step2"], f"{where}: step2 {exp['step2']} vs {got['step2']}")
        if "exclude_from_PIT_claim" in exp:
            check(exp["exclude_from_PIT_claim"] == got.get("exclude_from_PIT_claim"), f"{where}: exclude_from_PIT_claim")
    elif exp["status"] == "missing":
        check(exp["reason_code"] == got["reason_code"], f"{where}: reason_code")
        check(exp["detail"] == got["detail"], f"{where}: detail {exp['detail']} vs {got['detail']}")
        check(exp.get("route") == got.get("route"), f"{where}: route {exp.get('route')} vs {got.get('route')}")
        check(exp["value"] is None and got["value"] is None, f"{where}: missing value must be null")
        check(exp["step2"] == got["step2"], f"{where}: step2 {exp['step2']} vs {got['step2']}")
        if "hindsight" in exp:
            check(exp["hindsight"] == got["hindsight"], f"{where}: hindsight {exp['hindsight']} vs {got['hindsight']}")
    else:
        check(exp["error_code"] == got["error_code"], f"{where}: error_code {exp['error_code']} vs {got['error_code']}")
    for fv in exp.get("forbidden_values", []):
        check(not (got.get("value") is not None and got["value"] == Fraction(str(fv))), f"{where}: forbidden value {fv} returned")
    check(bool(exp.get("derivation")), f"{where}: derivation text missing")


# ----------------------------------------------------------------------------------------------------------------------
# Shared checks
# ----------------------------------------------------------------------------------------------------------------------
def load(name: str) -> dict:
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def check_instant_zone(t: datetime, where: str) -> None:
    z = t.astimezone(NY)
    check(z.date() == local_date(t), f"{where}: local date of {iso(t)} hand {local_date(t)} zoneinfo {z.date()}")


def check_session_close(d: date, where: str) -> None:
    check(is_session(d), f"{where}: {d} is not an NYSE session")
    hour = 13 if d in EARLY_CLOSES else 16
    z = datetime(d.year, d.month, d.day, hour, 0, tzinfo=NY).astimezone(UTC)
    check(z == close_utc(d), f"{where}: close of {d} hand {iso(close_utc(d))} zoneinfo {iso(z)}")
    zo = datetime(d.year, d.month, d.day, 9, 30, tzinfo=NY).astimezone(UTC)
    check(zo == open_utc(d), f"{where}: open of {d}")


def check_decisions(decisions: list[dict], where: str) -> None:
    ids = set()
    for dec in decisions:
        t = parse_utc(dec["time_utc"])
        s = D(dec["session"])
        check(dec["id"] not in ids, f"{where}: duplicate decision id {dec['id']}")
        ids.add(dec["id"])
        check_session_close(s, f"{where}/{dec['id']}")
        check(open_utc(s) <= t <= close_utc(s), f"{where}/{dec['id']}: {dec['time_utc']} outside session {s}")
        if dec["kind"] == "close":
            check(t == close_utc(s), f"{where}/{dec['id']}: kind close but time != close {iso(close_utc(s))}")
        else:
            check(t < close_utc(s), f"{where}/{dec['id']}: intraday must be before the close")
        check_instant_zone(t, f"{where}/{dec['id']}")


def check_availability_entry(e: dict, rows: dict[str, Row], where: str) -> None:
    r = rows[e["row_id"]]
    m = e["method"]
    if m == "filing_date_only":
        fd = D(e["filing_date_local"])
        check(d9_available(fd) == parse_utc(e["expected_available_at"]), f"{where}/{r.id}: D9 availability {iso(d9_available(fd))}")
        check(r.avail == d9_available(fd), f"{where}/{r.id}: row available_at vs D9")
        check(r.pub == local_midnight_utc(fd), f"{where}/{r.id}: published_at start-of-day stand-in")
        check(r.prec == "date", f"{where}/{r.id}: precision date")
        if "expected_published_at" in e:
            check(parse_utc(e["expected_published_at"]) == r.pub, f"{where}/{r.id}: expected_published_at")
        check_session_close(next_session_after(fd), f"{where}/{r.id}")
    elif m == "acceptance_timestamp":
        acc = parse_utc(e["accepted_at_utc"])
        dh = e["operational_delay_hours"]
        got = d12_available(acc, dh)
        check(acc + timedelta(hours=dh) == parse_utc(e["ready_utc"]), f"{where}/{r.id}: ready_utc")
        check(got == parse_utc(e["expected_available_at"]), f"{where}/{r.id}: D12 availability {iso(got)}")
        check(r.avail == got, f"{where}/{r.id}: row available_at vs D12")
        check(r.pub == acc and r.prec == "instant", f"{where}/{r.id}: published_at = accepted_at, precision instant")
        check_instant_zone(acc, f"{where}/{r.id}")
    elif m == "reconstruction_lag_then_filing_date_rule":
        lag_date = D(e["lag_date_local"])
        check(add_months(r.period_end, e["lag_months"]) == lag_date, f"{where}/{r.id}: lag date")
        got = d9_available(lag_date)
        check(got == parse_utc(e["expected_available_at"]) == r.avail, f"{where}/{r.id}: reconstructed availability {iso(got)}")
        check(r.pub == r.avail and r.prec == "reconstructed", f"{where}/{r.id}: reconstructed published_at stand-in")
        check(e["lag_is_project_default"] is False, f"{where}/{r.id}: lag must be labelled not a default")
    else:
        check(False, f"{where}/{r.id}: unknown availability method {m}")


def make_rows(raws: list[dict], where: str) -> tuple[list[Row], dict[str, Row]]:
    rows = [Row(x) for x in raws]
    validate_rows(rows, where)
    ids = {r.id: r for r in rows}
    check(len(ids) == len(rows), f"{where}: duplicate row_id")
    return rows, ids


def resolve_rule(dec: dict, default: dict | None) -> dict:
    pr = dec.get("period_rule")
    t = parse_utc(dec["time_utc"])
    if pr and pr.startswith("june_formation_offset_"):
        rule = june_rule(t, int(pr[-1]))
        if "derived_period_rule" in dec:
            check(dec["derived_period_rule"] == rule, f"{dec['id']}: derived_period_rule {dec['derived_period_rule']} vs {rule}")
        return rule
    if pr == "explicit":
        return dec["rule"]
    assert default is not None
    return default


def run_cases(fx: dict, name: str) -> None:
    for case in fx["cases"]:
        where = f"{name}/{case['case_id']}"
        rows, ids = make_rows(case["rows"], where)
        for e in case.get("availability", []):
            check_availability_entry(e, ids, where)
        check_decisions(case["decisions"], where)
        decs = {d["id"]: d for d in case["decisions"]}
        for exp in case["expected"]:
            dec = decs[exp["decision"]]
            rule = resolve_rule(dec, case.get("period_rule_default"))
            got = query(rows, parse_utc(dec["time_utc"]), exp["entity"], exp["concept"], exp["panel"], rule)
            compare(exp, got, f"{where}/{exp['decision']}/{exp['panel']}/{exp['entity']}")
        covered = {(x["decision"]) for x in case["expected"]}
        check(covered == set(decs), f"{where}: decisions without expected records: {set(decs) - covered}")


# ----------------------------------------------------------------------------------------------------------------------
# Fixture-specific runners
# ----------------------------------------------------------------------------------------------------------------------
def run_02() -> None:
    name = "02"
    fx = load("02_future_perturbation.yaml")
    base_raw = fx["datasets"]["base"]["rows"]
    rows_b, ids_b = make_rows(base_raw, name + "/base")
    for e in fx["availability_derivations"]:
        pass
    # availability entries cover rows of base and P1 additions
    p1 = fx["datasets"]["P1_future_changes"]
    p1_rows_raw = []
    for raw in base_raw:
        raw = dict(raw)
        for m in p1["modify"]:
            if m["row_id"] == raw["row_id"]:
                raw.update(m["set"])
        p1_rows_raw.append(raw)
    p1_rows_raw += p1["add"]
    rows_p1, ids_p1 = make_rows(p1_rows_raw, name + "/P1")
    p2_raw = []
    for raw in base_raw:
        raw = dict(raw)
        for m in fx["datasets"]["P2_ingestion_only"]["modify"]:
            if m["row_id"] == raw["row_id"]:
                raw.update(m["set"])
        p2_raw.append(raw)
    rows_p2, _ = make_rows(p2_raw, name + "/P2")
    for e in fx["availability_derivations"]:
        check_availability_entry(e, ids_p1, name)
    check({e["row_id"] for e in fx["availability_derivations"]} == set(ids_p1), f"{name}: availability coverage")
    check_decisions(fx["decisions"], name)
    decs = {d["id"]: d for d in fx["decisions"]}
    cut = parse_utc(fx["cut_time_utc"])
    check(parse_utc(decs[fx["cut_decision_id"]]["time_utc"]) == cut, f"{name}: cut decision time")
    # perturbation validity: every changed or added row is published and available strictly after d
    changed = {m["row_id"] for m in p1["modify"]} | {r["row_id"] for r in p1["add"]}
    for rid in changed:
        r = ids_p1[rid]
        check(r.pub > cut and r.avail > cut, f"{name}: perturbed row {rid} must be published and available after the cut")
    # the original (pre-change) version of a modified row must also be after d
    for m in p1["modify"]:
        check(ids_b[m["row_id"]].pub > cut and ids_b[m["row_id"]].avail > cut, f"{name}: modified row {m['row_id']} base version after cut")

    def rule_for(dec: dict) -> dict:
        return resolve_rule(dec, fx["period_rule_default"])

    def run(rows: list[Row], dec_id: str, q: dict) -> dict:
        dec = decs[dec_id]
        return query(rows, parse_utc(dec["time_utc"]), q["entity"], q["concept"], "pit", rule_for(dec))

    # base, all records
    seen = set()
    for exp in fx["expected_base"]:
        key = (exp["decision"], exp["entity"], exp["concept"])
        seen.add(key)
        compare({**exp, "panel": "pit"}, run(rows_b, exp["decision"], exp), f"{name}/base/{key}")
    check(len(seen) == len(decs) * len(fx["queries"]), f"{name}: base coverage {len(seen)}")
    base_res = {k: run(rows_b, k[0], {"entity": k[1], "concept": k[2]}) for k in seen}
    # P1: explicit records after d
    seen_p1 = set()
    differs = 0
    for exp in fx["expected_P1_after_d"]:
        key = (exp["decision"], exp["entity"], exp["concept"])
        seen_p1.add(key)
        got = run(rows_p1, exp["decision"], exp)
        compare({**exp, "panel": "pit"}, got, f"{name}/P1/{key}")
        really_differs = layer1(got) != layer1(base_res[key])
        check(really_differs == exp["differs_from_base"], f"{name}/P1/{key}: differs_from_base flag")
        differs += really_differs
    check(differs >= 1, f"{name}: perturbation must be visible after d (non-vacuity)")
    # invariant 1: through d every layer-1 result equals base
    hind_diff = []
    for key, b in base_res.items():
        if parse_utc(decs[key[0]]["time_utc"]) <= cut:
            got = run(rows_p1, key[0], {"entity": key[1], "concept": key[2]})
            check(layer1(got) == layer1(b), f"{name}: INVARIANT 1 violated at {key}: {layer1(got)} vs {layer1(b)}")
            if got.get("hindsight") != b.get("hindsight"):
                hind_diff.append(key)
        else:
            check(key in seen_p1, f"{name}: P1 after-d record missing for {key}")
    exp_hd = {(x["decision"], x["entity"], x["concept"]) for x in fx["expected_P1_hindsight_differences_through_d"]}
    check(set(hind_diff) == exp_hd, f"{name}: hindsight differences {sorted(hind_diff)} vs {sorted(exp_hd)}")
    for x in fx["expected_P1_hindsight_differences_through_d"]:
        got = run(rows_p1, x["decision"], x)
        check(got.get("hindsight") == x["hindsight"], f"{name}: P1 hindsight {x['decision']} {x['entity']}")
    # P2: everything identical, including after d and hindsight
    for key, b in base_res.items():
        got = run(rows_p2, key[0], {"entity": key[1], "concept": key[2]})
        check(got == b, f"{name}: ingested_at must not matter at {key}")


def run_03() -> None:
    name = "03"
    fx = load("03_append_later_version.yaml")
    s1_raw = fx["snapshots"]["SNAP_S1"]["rows"]
    s2_raw = s1_raw + fx["snapshots"]["SNAP_S2"]["append"]
    s3_raw = s1_raw + fx["snapshots"]["SNAP_S3"]["append"]
    snaps = {}
    allids = {}
    for sid, raws in (("SNAP_S1", s1_raw), ("SNAP_S2", s2_raw), ("SNAP_S3", s3_raw)):
        rows, ids = make_rows(raws, f"{name}/{sid}")
        snaps[sid] = rows
        allids.update(ids)
    for e in fx["availability_derivations"]:
        check_availability_entry(e, allids, name)
    check_decisions(fx["decisions"], name)
    decs = {d["id"]: d for d in fx["decisions"]}
    results: dict[tuple, dict] = {}
    for sid in snaps:
        for exp in fx[f"expected_{sid}"]:
            check(exp["snapshot_id"] == sid, f"{name}: snapshot id echo")
            dec = decs[exp["decision"]]
            got = query(snaps[sid], parse_utc(dec["time_utc"]), exp["entity"], exp["concept"], "pit",
                        resolve_rule(dec, fx["period_rule_default"]))
            compare({**exp, "panel": "pit"}, got, f"{name}/{sid}/{exp['decision']}/{exp['entity']}")
            results[(sid, exp["decision"], exp["entity"])] = got
    check(len(results) == 3 * 6 * 2, f"{name}: coverage {len(results)}")
    # derived assertions R1..R4 recomputed independently, plus the equals_S1 flags
    for sid in ("SNAP_S2", "SNAP_S3"):
        for exp in fx[f"expected_{sid}"]:
            k1 = ("SNAP_S1", exp["decision"], exp["entity"])
            same = layer1(results[(sid, exp["decision"], exp["entity"])]) == layer1(results[k1])
            check(same == exp["equals_S1"], f"{name}/{sid}/{exp['decision']}/{exp['entity']}: equals_S1 flag")
    # R2: ENT_A, T1..T4 identical S2 vs S1 ; R3: T5, T6 differ ; R4: ENT_B differs at every decision under S3
    for t in ("T1", "T2", "T3", "T4"):
        check(layer1(results[("SNAP_S2", t, "ENT_A")]) == layer1(results[("SNAP_S1", t, "ENT_A")]), f"{name}: R2 {t}")
    for t in ("T5", "T6"):
        check(layer1(results[("SNAP_S2", t, "ENT_A")]) != layer1(results[("SNAP_S1", t, "ENT_A")]), f"{name}: R3 {t}")
    for t in decs:
        check(layer1(results[("SNAP_S3", t, "ENT_B")]) != layer1(results[("SNAP_S1", t, "ENT_B")]), f"{name}: R4 {t}")
        check(layer1(results[("SNAP_S3", t, "ENT_A")]) == layer1(results[("SNAP_S1", t, "ENT_A")]), f"{name}: R4 ENT_A {t}")
    # R1: re-running SNAP_S1 after S2/S3 exist gives the same (pure function of its own rows)
    for k, v in list(results.items()):
        if k[0] == "SNAP_S1":
            dec = decs[k[1]]
            again = query(snaps["SNAP_S1"], parse_utc(dec["time_utc"]), k[2], "StockholdersEquity", "pit",
                          resolve_rule(dec, fx["period_rule_default"]))
            check(again == v, f"{name}: R1 {k}")
    neg = fx["integration_negative_case"]
    check(neg["expected"]["error_code"] == "SNAPSHOT_CONTENT_MISMATCH" and len(s1_raw) == 2 and len(s2_raw) == 3,
          f"{name}: negative case premise (S1 two rows, S2 three rows)")


def run_04() -> None:
    name = "04"
    fx = load("04_latest_period_trap.yaml")
    rows, ids = make_rows(fx["rows"], name)
    for e in fx["availability_derivations"]:
        check_availability_entry(e, ids, name)
    check_decisions(fx["decisions"], name)
    decs = {d["id"]: d for d in fx["decisions"]}
    rules = {}
    for did, per in fx["period_rules"].items():
        t = parse_utc(decs[did]["time_utc"])
        for off in (1, 2):
            spec = per[f"offset{off}"]
            if spec["source"].startswith("june_formation"):
                rule = june_rule(t, off)
                check(spec["derived"] == rule, f"{name}: derived rule {did} offset {off}")
            else:
                rule = spec["rule"]
            rules[(did, off)] = rule
    res = {}
    for exp in fx["expected"]:
        key = (exp["decision"], exp["offset"], exp["entity"])
        got = query(rows, parse_utc(decs[exp["decision"]]["time_utc"]), exp["entity"], exp["concept"], "pit", rules[(key[0], key[1])])
        compare({**exp, "panel": "pit"}, got, f"{name}/{key}")
        res[key] = got
    check(len(res) == 12, f"{name}: coverage {len(res)}")
    # investment ratios
    for inv in fx["investment_check"]:
        a, b = res[(inv["decision"], 1, inv["entity"])], res[(inv["decision"], 2, inv["entity"])]
        if inv["status"] == "missing":
            check(a["status"] == "missing", f"{name}: investment {inv['entity']} premise")
            continue
        ratio = a["value"] / b["value"] - 1
        num, den = inv["value_fraction"].split("/")
        check(ratio == Fraction(int(num), int(den)), f"{name}: investment {inv['decision']} {inv['entity']} {ratio}")
        check(abs(float(ratio) - inv["value"]) < 1e-12, f"{name}: investment decimal {inv['entity']}")
    # named wrong strategies must reproduce their stated wrong outputs and differ from the correct result
    d1 = parse_utc(decs["d1"]["time_utc"])

    def w1(entity: str, off: int) -> Fraction | None:  # global latest period first, availability applied afterwards
        glob = max(r.period_end for r in rows)
        target = glob if off == 1 else date(glob.year - 1, 12, 31)
        cand = [r for r in rows if r.entity == entity and r.period_end == target]
        return max(cand, key=lambda r: r.version).value if cand else None

    def w2(entity: str, off: int) -> Fraction | None:  # latest available period, no calendar-year rule
        cand = [r for r in rows if r.entity == entity and r.avail <= d1]
        if not cand:
            return None
        pe = max(r.period_end for r in cand)
        return max([r for r in cand if r.period_end == pe], key=lambda r: r.version).value

    def w3(entity: str, off: int) -> Fraction | None:  # highest version ignoring available_at
        target = date(2024 - off, 12, 31)
        cand = [r for r in rows if r.entity == entity and r.period_end == target]
        return max(cand, key=lambda r: r.version).value if cand else None

    fns = {"W1_global_latest_period_first": w1, "W2_per_company_latest_available_no_calendar_rule": w2,
           "W3_latest_version_ignoring_availability": w3}
    for ws in fx["known_wrong_strategies"]:
        fn = fns[ws["id"]]
        for wo in ws["wrong_outputs_at_d1"]:
            got = fn(wo["entity"], wo["offset"])
            check(got == Fraction(str(wo["wrong_value"])), f"{name}: {ws['id']} reproduces {wo['wrong_value']}, got {got}")
            correct = res[("d1", wo["offset"], wo["entity"])]
            cv = correct["value"]
            check((cv is None and wo["correct"] == "missing") or (cv is not None and cv == Fraction(str(wo["correct"]))),
                  f"{name}: {ws['id']} stated correct value")
            check(got != cv, f"{name}: {ws['id']} must differ from the correct result")


def run_05() -> None:
    name = "05"
    fx = load("05_off_calendar_fye.yaml")
    rows, ids = make_rows(fx["rows"], name)
    for e in fx["availability_derivations"]:
        check_availability_entry(e, ids, name)
    check_decisions(fx["decisions"], name)
    decs = {d["id"]: d for d in fx["decisions"]}
    for exp in fx["expected"]:
        dec = decs[exp["decision"]]
        rule = resolve_rule(dec, None)
        got = query(rows, parse_utc(dec["time_utc"]), exp["entity"], exp["concept"], exp["panel"], rule)
        compare(exp, got, f"{name}/{exp['decision']}/{exp['entity']}")
    check(len(fx["expected"]) == 8, f"{name}: coverage")
    for c in fx["staleness_predicate_cases"]:
        dl = D(c["decision_local_date"])
        check(add_months(dl, -c["max_age_months"]) == D(c["cutoff"]), f"{name}: cutoff {c['decision_local_date']} -> {add_months(dl, -c['max_age_months'])}")
        check(stale(D(c["period_end"]), dl, c["max_age_months"]) == c["stale"], f"{name}: stale {c}")
    for c in fx["june_rule_cases"]:
        t = parse_utc(c["d_utc"])
        check(local_date(t) == D(c["local_date"]), f"{name}: local date of {c['d_utc']}")
        check_instant_zone(t, f"{name}/june_rule_cases")
        try:
            rule = june_rule(t, c["offset"])
            check(c["outcome"] == "rule" and rule == c["rule"], f"{name}: june rule {c}")
        except Reject as e:
            check(c["outcome"] == "rejected" and e.code == c["error_code"], f"{name}: june rule rejection {c} got {e.code}")


def run_08() -> None:
    name = "08"
    fx = load("08_weekend_holiday_filing.yaml")
    wk = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    by_case = {}
    for c in fx["availability_cases"]:
        fd = D(c["filing_date_local"])
        by_case[c["case"]] = c
        check(wk[fd.weekday()] == c["weekday"], f"{name}/{c['case']}: weekday of {fd}")
        check(is_session(fd) == c["filing_day_is_session"], f"{name}/{c['case']}: filing day session flag")
        ns = next_session_after(fd)
        check(ns.isoformat() == c["next_session"], f"{name}/{c['case']}: next session {ns}")
        check(("early_close" if ns in EARLY_CLOSES else "regular") == c["next_session_kind"], f"{name}/{c['case']}: session kind")
        check_session_close(ns, f"{name}/{c['case']}")
        got = d9_available(fd)
        check(iso(got) == c["expected_available_at"], f"{name}/{c['case']}: available_at {iso(got)} vs {c['expected_available_at']}")
        off = -4 if dst_on_session_date(ns) else -5
        check(off == c["utc_offset_hours"], f"{name}/{c['case']}: utc offset")
        z = {-4: "EDT", -5: "EST"}[off]
        hh = "13:00" if ns in EARLY_CLOSES else "16:00"
        check(c["close_local"] == f"{hh} {z}", f"{name}/{c['case']}: close_local {c['close_local']}")
        check(iso(local_midnight_utc(fd)) == c["expected_published_at"], f"{name}/{c['case']}: published_at stand-in {iso(local_midnight_utc(fd))}")
        # zoneinfo cross-check of the published_at stand-in
        zm = datetime(fd.year, fd.month, fd.day, 0, 0, tzinfo=NY).astimezone(UTC)
        check(zm == local_midnight_utc(fd), f"{name}/{c['case']}: zoneinfo midnight")
    check(len(by_case) == 26, f"{name}: 26 cases")
    sub = fx["join_subcase"]
    rows, ids = make_rows(sub["rows"], name + "/join")
    for rid, ref in sub["availability_rows"].items():
        c = by_case[ref["case"]]
        check(ids[rid].avail == parse_utc(c["expected_available_at"]), f"{name}/join/{rid}: available_at equals case {ref['case']}")
        check(ids[rid].pub == parse_utc(c["expected_published_at"]), f"{name}/join/{rid}: published_at equals case {ref['case']}")
        check(D(c["filing_date_local"]) == local_date(ids[rid].pub), f"{name}/join/{rid}: filing date")
    check_decisions(sub["decisions"], name + "/join")
    decs = {d["id"]: d for d in sub["decisions"]}
    for exp in sub["expected"]:
        dec = decs[exp["decision"]]
        check(dec["entity"] == exp["entity"], f"{name}: decision entity")
        got = query(rows, parse_utc(dec["time_utc"]), exp["entity"], exp["concept"], "pit", sub["period_rule_default"])
        compare(exp, got, f"{name}/join/{exp['decision']}")


def run_09() -> None:
    name = "09"
    fx = load("09_timestamp_delay_cases.yaml")
    table = {}
    for c in fx["availability_cases"]:
        acc = parse_utc(c["accepted_at_utc"])
        check_instant_zone(acc, f"{name}/{c['case']}")
        for r in c["results"]:
            ready = acc + timedelta(hours=r["delay_hours"])
            check(iso(ready) == r["ready_utc"], f"{name}/{c['case']}/{r['delay_hours']}: ready {iso(ready)}")
            got = d12_available(acc, r["delay_hours"])
            check(iso(got) == r["expected_available_at"], f"{name}/{c['case']}/{r['delay_hours']}: available_at {iso(got)}")
            check(got > ready, f"{name}/{c['case']}/{r['delay_hours']}: strictly after ready (D12)")
            table[(c["case"], r["delay_hours"])] = got
    check(len(table) == 16, f"{name}: 16 results")
    check(set(fx["delays_hours_illustrative"]) == {0, 48}, f"{name}: illustrative delays")
    # a delay that changes the outcome exists (the reason the delay must be an explicit input)
    check(table[(1, 0)] != table[(1, 48)] and table[(3, 0)] == table[(3, 48)] and table[(5, 0)] != table[(5, 48)],
          f"{name}: expected delay sensitivity pattern")
    sub = fx["join_subcase"]
    check_decisions(sub["decisions"], name + "/join")
    decs = {d["id"]: d for d in sub["decisions"]}
    for dsname, ds in sub["datasets"].items():
        rows, ids = make_rows(ds["rows"], f"{name}/{dsname}")
        for rid, ref in ds["availability_rows"].items():
            check(ds["operational_delay_hours"] == ref["delay_hours"], f"{name}/{dsname}: delay echo")
            check(ids[rid].avail == table[(ref["case"], ref["delay_hours"])], f"{name}/{dsname}/{rid}: available_at equals case table")
            check(ids[rid].pub == parse_utc(next(c["accepted_at_utc"] for c in fx["availability_cases"] if c["case"] == ref["case"])),
                  f"{name}/{dsname}/{rid}: published_at = accepted_at")
        for exp in [e for e in sub["expected"] if e["dataset"] == dsname]:
            dec = decs[exp["decision"]]
            rule = resolve_rule(dec, sub["period_rule_default"])
            got = query(rows, parse_utc(dec["time_utc"]), exp["entity"], exp["concept"], "pit", rule)
            compare(exp, got, f"{name}/{dsname}/{exp['decision']}/{exp['entity']}")
    check(len(sub["expected"]) == 8, f"{name}: coverage")


def main() -> int:
    for fn, fname in (("01_worked_example.yaml", "01"), ("06_delayed_filing.yaml", "06"), ("07_same_day_versions.yaml", "07")):
        run_cases(load(fn), fname)
    run_02()
    run_03()
    run_04()
    run_05()
    run_08()
    run_09()
    # sanity of the calendar against zoneinfo for every schedule entry
    for c in SCHEDULE:
        check_session_close(c.astimezone(UTC).date(), "schedule")
    # NYSE 2024 list sanity (task list)
    for s in ["2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27", "2024-06-19", "2024-07-04", "2024-09-02", "2024-11-28", "2024-12-25"]:
        check(not is_session(D(s)), f"holiday {s}")
    check(close_utc(D("2024-07-03")) == parse_utc("2024-07-03T17:00:00Z"), "early close 2024-07-03")
    check(close_utc(D("2024-11-29")) == parse_utc("2024-11-29T18:00:00Z"), "early close 2024-11-29")
    check(close_utc(D("2024-12-24")) == parse_utc("2024-12-24T18:00:00Z"), "early close 2024-12-24")
    print(f"checks run: {CHECKS}")
    if FAILURES:
        print(f"FAILURES: {len(FAILURES)}")
        for f in FAILURES:
            print(" -", f)
        return 1
    print("OK: every fixture value agrees with the independent re-derivation")
    return 0


if __name__ == "__main__":
    sys.exit(main())
