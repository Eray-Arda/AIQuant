#!/usr/bin/env python3
"""Independent oracle for the U23 fixtures (corporate actions in a flat segment).

Stdlib + PyYAML only; imports no project code. Usage:

    python3 tests/fixtures/hand/wp3_u23/verify_oracle.py [fixture.yaml ...]

It re-derives the whole account from the `inputs` with exact fractions.Fraction arithmetic (an
independent second path next to the hand derivations written in the YAML) and checks, per file:

  A. every {value, derivation} pair: the derivation expression evaluates to `value`; a rounded
     node (`rounded: true`) requires the exact result to be a non-terminating decimal, its
     half-even 15-significant-digit rounding to equal `value`, and `exact_fraction` to equal the
     exact result;
  B. the event stream: `initial`, then per session the corporate actions in the C01 order (split,
     then dividend, then terminal), then the execution when the previous listed session was a
     decision date, then the close. An extra or missing event is a failure, so a silently skipped
     corporate action is detected;
  C. at every event: shares, market values, cash, equity, short notional, borrow, traded notional,
     costs, turnover, the C19 ledger identity residual (must be exactly 0), the C18 period return,
     and the C27 segment overlay (legs, segment records, continuity, labels);
  D. the U23 content of each file (see FILE ROLES below), including for file 19 a SECOND full
     simulation with the corporate actions removed, which must reproduce the series exactly.

FILE ROLES (the first two are the ratified law since D123; 19c was flipped by the engine fixer)
  19_u23_flat_segment_corporate_actions   RATIFIED (D123(a)): every corporate action is on a ZERO
      position, is RECORDED, and is economically inert; the close equities / returns / cash equal a
      re-run of the same inputs without the events; the counterfactuals differ from the correct
      values or the control is vacuous.
  19b_u23_exit_session_corporate_actions  decision-to-fill interior case (D123(b)): the account is
      flat only BY THE CLOSE, so C07(b) entitlement is judged at the previous close (a real +20
      dividend) and C09 rebases the short before the exit fill (a real -10 -> -20 share change);
      both effects land in the OLD segment's prior_close_to_open leg (D71, specs/wp3_design.md
      11.4).
  19c_u23_current_law_raise               SUPERSEDED-LAW MARKER: the same inputs as file 19, which
      this file pinned as a load-time rejection until D123. It now asserts that the raise is ABSENT
      (outcome `ok`, no rejection asserted), keeps the old D77 rejection block as unasserted
      history, and requires this oracle's own simulation of its inputs to run ok and reproduce
      file 19's expected close series.

Sources: specs/wp3_conventions.md (C01-C28, U23, v1.5 amendment D123), specs/wp3_design.md
11.4-11.5, docs/decision_log.md D69-D77, D123, [G p.7, 8, 9, 12, 18, 20]. Exit status 0 only if
every check of every file passes.
"""

import ast
import glob
import os
import re
import sys
from decimal import ROUND_HALF_EVEN, Decimal, getcontext
from fractions import Fraction

import yaml

getcontext().prec = 60

FILE_INERT = "19_u23_flat_segment_corporate_actions"
FILE_EXIT = "19b_u23_exit_session_corporate_actions"
FILE_LAW = "19c_u23_current_law_raise"
U23_FILES = (FILE_INERT, FILE_EXIT, FILE_LAW)

# The approved U23 code (D77) and the author's PROPOSED disposition string (not fixtured anywhere).
CURRENT_LAW_CODE = "U23_CORPORATE_ACTION_IN_FLAT_SEGMENT"
PROPOSED_DISPOSITION = "recorded_inert_zero_position"


class OracleError(Exception):
    pass


def check(cond, msg):
    if not cond:
        raise OracleError(msg)


def require(cond, name, msg):
    check(cond, f"{name}: {msg}")


def close(a, b, tol=Fraction(1, 10**10)):
    return abs(a - b) <= tol


# ----------------------------------------------------------------------------------- loading
class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor(
    "tag:yaml.org,2002:float", lambda loader, node: Fraction(loader.construct_scalar(node))
)
Loader.add_constructor(
    "tag:yaml.org,2002:int", lambda loader, node: Fraction(int(loader.construct_scalar(node)))
)


def load(path):
    with open(path, encoding="utf-8") as handle:
        return yaml.load(handle, Loader=Loader)  # noqa: S506 - a custom loader is required to keep every decimal exact


# ------------------------------------------------------------------ derivation evaluation
_LABEL = re.compile(r"\[[^\]]*\]")
_ROUNDED_TAIL = re.compile(r"\s*\(rounded to 15 s\.f\.; exact (-?\d+/\d+)\)\s*$")


def _ev(node):
    if isinstance(node, ast.Expression):
        return _ev(node.body)
    if isinstance(node, ast.BinOp):
        left, right = _ev(node.left), _ev(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_ev(node.operand)
    if isinstance(node, ast.Call):
        check(isinstance(node.func, ast.Name) and node.func.id == "abs", "only abs() is allowed")
        return abs(_ev(node.args[0]))
    if isinstance(node, ast.Constant):
        return Fraction(str(node.value))
    raise OracleError(f"unsupported derivation syntax: {ast.dump(node)}")


def eval_expr(text, where):
    try:
        return _ev(ast.parse(f"({text})", mode="eval"))
    except OracleError:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        raise OracleError(f"{where}: cannot evaluate {text!r}: {exc}") from exc


def r15(value):
    """Round an exact Fraction half-even to 15 significant digits."""
    dec = Decimal(value.numerator) / Decimal(value.denominator)
    quantized = dec.quantize(Decimal(1).scaleb(dec.adjusted() - 14), rounding=ROUND_HALF_EVEN)
    text = format(quantized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return Fraction(text)


def is_finite_decimal(value):
    denominator = value.denominator
    for prime in (2, 5):
        while denominator % prime == 0:
            denominator //= prime
    return denominator == 1


def check_node(node, path):
    """Check one {value, derivation, rounded?, exact_fraction?} node; return its value."""
    check(isinstance(node, dict) and "value" in node, f"{path}: not a node")
    value = node["value"]
    if not isinstance(value, Fraction):
        return value
    if "derivation" not in node:
        return value
    text = node["derivation"]
    tail = _ROUNDED_TAIL.search(text)
    head = text[: tail.start()] if tail else text
    expr, sep, rest = head.rpartition(" = ")
    check(sep == " = " and rest.strip() != "", f"{path}: malformed derivation {text!r}")
    check(Fraction(rest.strip()) == value, f"{path}: echoed result {rest!r} != value {value}")
    exact = eval_expr(_LABEL.sub(" ", expr), path)
    if tail:
        check(node.get("rounded") is True, f"{path}: rounded tail without rounded: true")
        check(
            node.get("exact_fraction") == tail.group(1),
            f"{path}: exact_fraction {node.get('exact_fraction')} != {tail.group(1)}",
        )
        check(
            str(exact) == tail.group(1), f"{path}: exact result {exact} != stated {tail.group(1)}"
        )
        check(not is_finite_decimal(exact), f"{path}: rounded: true on the finite decimal {exact}")
        check(r15(exact) == value, f"{path}: 15 s.f. of {exact} is {r15(exact)}, value is {value}")
    else:
        check(node.get("rounded") is not True, f"{path}: rounded: true without a rounded tail")
        check(exact == value, f"{path}: derivation {exact} != value {value}")
    return value


def node_val(node, path):
    """The numeric value of a {value, derivation} node, or of a plain scalar (an echo field)."""
    if isinstance(node, dict):
        return check_node(node, path) if "value" in node else None
    return node


def walk_nodes(value, path):
    if isinstance(value, dict):
        if "value" in value and "derivation" in value:
            check_node(value, path)
            return
        for key, item in value.items():
            walk_nodes(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            walk_nodes(item, f"{path}[{index}]")


# ------------------------------------------------------------------------------- the ledger
def simulate(doc, drop_corporate_actions=False):
    """Independent re-derivation of the account from `inputs` (exact Fraction arithmetic)."""
    inputs = doc["inputs"]
    assets = [a["id"] for a in inputs["assets"]]
    cost = Fraction(inputs["cost_rate"]["total"])
    borrow_rate = Fraction(inputs["borrow_rate_daily"])
    sessions = [s["date"] for s in inputs["sessions"]]
    quotes = {s["date"]: s["quotes"] for s in inputs["sessions"]}
    targets = {t["decision_date"]: t for t in inputs["targets"]}
    dividends, splits = {}, {}
    if not drop_corporate_actions:
        for item in inputs.get("dividends") or []:
            dividends.setdefault(item["ex_date"], []).append(item)
        for item in inputs.get("splits") or []:
            splits.setdefault(item["effective_date"], []).append(item)
    # U5 is not fixtured anywhere: no session may carry a split and a dividend on the SAME asset.
    for date, day_splits in splits.items():
        for split in day_splits:
            for dividend in dividends.get(date, []):
                check(
                    dividend["asset"] != split["asset"],
                    f"U5: split and dividend on {split['asset']} on {date} is not fixtured",
                )

    cash = Fraction(inputs["starting_cash"])
    shares = dict.fromkeys(assets, Fraction(0))
    mark = dict.fromkeys(assets, None)
    records = {
        "initial": {"cash": cash, "equity": cash, "shares": dict(shares)},
        "sessions": [],
    }
    prev_close, prev_equity = None, cash
    for date in sessions:
        day = quotes[date]
        for asset in assets:
            quote = day[asset]
            check(
                quote.get("open") is not None and quote.get("close") is not None,
                f"{date}: this oracle only models fully quoted sessions",
            )
        rec = {"date": date, "corporate_actions": [], "execution": None, "close": None}
        # 1. corporate actions at session start: splits, then dividends, then terminal events (C01)
        for split in sorted(splits.get(date, []), key=lambda s: s["asset"]):
            asset, ratio = split["asset"], Fraction(split["ratio_new_shares_per_old"])
            before, vp_before = shares[asset], mark[asset]
            shares[asset] = before * ratio
            if vp_before is not None:
                mark[asset] = vp_before / ratio
            rec["corporate_actions"].append(
                {
                    "subtype": "split",
                    "asset": asset,
                    "shares_before": before,
                    "shares_after": shares[asset],
                    "valuation_price_before": vp_before,
                    "valuation_price_after": mark[asset],
                    "cash": cash,
                    "equity_at_prior_marks": cash + sum_shares(shares, mark),
                    "positions": {a: sum_prior(shares[a], mark[a]) for a in assets},
                    "valuation": dict(mark),
                }
            )
        for dividend in sorted(dividends.get(date, []), key=lambda d: d["asset"]):
            asset, amount = dividend["asset"], Fraction(dividend["amount_per_share"])
            entitled = shares[asset]
            flow = entitled * amount
            cash += flow
            rec["corporate_actions"].append(
                {
                    "subtype": "dividend",
                    "asset": asset,
                    "entitled_shares": entitled,
                    "cash_flow": flow,
                    "cash_before": cash - flow,
                    "cash_after": cash,
                    "equity_at_prior_marks": cash + sum_shares(shares, mark),
                    "positions": {a: sum_prior(shares[a], mark[a]) for a in assets},
                    "valuation": dict(mark),
                }
            )
        # 2. execution when the previous listed session carried a decision (C01)
        if prev_close is not None and prev_close in targets:
            target = targets[prev_close]
            pre_mv = {a: shares[a] * Fraction(day[a]["open"]) for a in assets}
            pre_shares = dict(shares)
            epre = cash + sum(pre_mv.values())
            orders, traded = {}, Fraction(0)
            for asset in assets:
                open_price = Fraction(day[asset]["open"])
                notional = Fraction(target["weights"].get(asset, 0)) * epre
                target_shares = notional / open_price
                delta = target_shares - shares[asset]
                filled = delta * open_price
                traded += abs(filled)
                orders[asset] = {
                    "target_weight": Fraction(target["weights"].get(asset, 0)),
                    "target_notional": notional,
                    "target_shares": target_shares,
                    "intended_shares_delta": delta,
                    "open": open_price,
                    "filled_shares_delta": delta,
                    "filled_signed_notional": filled,
                }
                shares[asset] += delta
            costs = cost * traded
            cash -= sum(orders[a]["filled_signed_notional"] for a in assets) + costs
            rec["execution"] = {
                "decision_date": prev_close,
                "segment": target.get("segment"),
                "pre_cash": cash + sum(orders[a]["filled_signed_notional"] for a in assets) + costs,
                "pre_mv": pre_mv,
                "pre_shares": pre_shares,
                "epre": epre,
                "orders": orders,
                "traded_notional": traded,
                "costs": costs,
                "post_cash": cash,
                "post_mv": {a: shares[a] * Fraction(day[a]["open"]) for a in assets},
                "post_equity": epre - costs,
            }
        # 3. close (C17 borrow, C18 return, C19 identity)
        close_mv = {a: shares[a] * Fraction(day[a]["close"]) for a in assets}
        short_notional = sum(
            abs(shares[a]) * Fraction(day[a]["close"]) for a in assets if shares[a] < 0
        )
        borrow = borrow_rate * short_notional
        cash -= borrow
        equity = cash + sum(close_mv.values())
        pnl_by_asset = {}
        for asset in assets:
            open_price = Fraction(day[asset]["open"])
            close_price = Fraction(day[asset]["close"])
            vprev = mark[asset]
            if vprev is None:
                pnl_by_asset[asset] = Fraction(0)
            elif rec["execution"] is not None:
                # C19: q_before is the pre-trade count and V_prev is split-adjusted when a split
                # happened in this session; both are already on the current basis here.
                pnl_by_asset[asset] = rec["execution"]["pre_shares"][asset] * (
                    open_price - vprev
                ) + shares[asset] * (close_price - open_price)
            else:
                pnl_by_asset[asset] = shares[asset] * (close_price - vprev)
        costs = rec["execution"]["costs"] if rec["execution"] else Fraction(0)
        dividends_total = sum(ca.get("cash_flow", Fraction(0)) for ca in rec["corporate_actions"])
        pnl_total = sum(pnl_by_asset.values())
        equity_change = equity - prev_equity
        residual = equity_change - (dividends_total - costs - borrow + pnl_total)
        check(residual == 0, f"{date}: ledger residual {residual} is not 0")
        rec["close"] = {
            "shares": dict(shares),
            "close_mv": close_mv,
            "short_notional": short_notional,
            "borrow": borrow,
            "cash": cash,
            "previous_equity": prev_equity,
            "equity": equity,
            "period_return": equity / prev_equity - 1,
            "dividends": dividends_total,
            "costs": costs,
            "price_pnl": pnl_total,
            "price_pnl_by_asset": pnl_by_asset,
            "residual": residual,
        }
        for asset in assets:
            mark[asset] = Fraction(day[asset]["close"])
        prev_equity, prev_close = equity, date
        records["sessions"].append(rec)
    return records


def sum_prior(share_count, mark):
    return Fraction(0) if mark is None else share_count * mark


def sum_shares(shares, mark):
    return sum(sum_prior(shares[a], mark[a]) for a in shares)


# -------------------------------------------------------------------------- segment overlay
def segments_overlay(doc, records):
    inputs = doc["inputs"]
    sessions = [s["date"] for s in inputs["sessions"]]
    by_date = {rec["date"]: rec for rec in records["sessions"]}
    runs = []
    for target in inputs["targets"]:
        tag = target.get("segment")
        if runs and runs[-1][0] == tag:
            runs[-1][1].append(target)
        else:
            runs.append((tag, [target]))
    plan = []
    for tag, members in runs:
        first = members[0]["decision_date"]
        check(first in sessions, f"decision {first} is not a listed session")
        index = sessions.index(first)
        check(index + 1 < len(sessions), f"decision {first} has no later listed session")
        plan.append(
            {
                "tag": tag,
                "opening": sessions[index + 1],
                "decisions": [m["decision_date"] for m in members],
            }
        )
    check(
        [seg["opening"] for seg in plan] == sorted(seg["opening"] for seg in plan),
        "segment openings are not in time order",
    )
    for order, seg in enumerate(plan, start=1):
        seg["segment_id"] = order
        seg["start_equity"] = by_date[seg["opening"]]["execution"]["epre"]
        stop = sessions.index(plan[order]["opening"]) if order < len(plan) else len(sessions)
        seg["close_sessions"] = sessions[sessions.index(seg["opening"]) : stop]
        seg["end_equity"] = (
            by_date[plan[order]["opening"]]["execution"]["epre"]
            if order < len(plan)
            else by_date[sessions[-1]]["close"]["equity"]
        )
        seg["costs_total"] = sum(
            by_date[d]["execution"]["costs"]
            for d in seg["close_sessions"]
            if by_date[d]["execution"]
        )
        seg["borrow_total"] = sum(by_date[d]["close"]["borrow"] for d in seg["close_sessions"])
        seg["short_held"] = any(
            any(v < 0 for v in by_date[d]["close"]["shares"].values())
            for d in seg["close_sessions"]
        )
    provenance = inputs.get("borrow_data_provenance")
    for seg in plan:  # C27 rule 7, before the observations copy the labels
        labels = set()
        if seg["tag"] != "FLAT_UNAVAILABLE":
            labels.add(seg["tag"])
        if seg["short_held"] and not provenance:
            labels.add("cost_scenario")
        seg["labels"] = sorted(labels)
    account_labels = (
        ["cost_scenario"] if (any(s["short_held"] for s in plan) and not provenance) else []
    )

    observations = {}
    for rec in records["sessions"]:
        date = rec["date"]
        index = sessions.index(date)
        # the segment in force BEFORE this session: the last one that opened at an EARLIER session
        # (a session that opens a segment belongs to that segment only from its open onwards, so its
        # prior_close_to_open leg belongs to the OLD segment - D71/C27 rule 3)
        owner_before = owner_of(plan, sessions, index)
        prev_equity = (
            records["initial"]["equity"]
            if index == 0
            else by_date[sessions[index - 1]]["close"]["equity"]
        )
        legs = []
        if rec["execution"] is not None:
            epre = rec["execution"]["epre"]
            if plan[0]["opening"] == date:
                legs.append(
                    {
                        "leg": "unowned_pre_open_leg",
                        "reason": "pre_first_execution",
                        "start_equity": prev_equity,
                        "end_equity": epre,
                        "return": epre / prev_equity - 1,
                    }
                )
            else:
                legs.append(
                    leg_of(plan[owner_before], "prior_close_to_open", prev_equity, epre, None, rec)
                )
            owner_after = next(
                (i for i, s in enumerate(plan) if s["opening"] == date), owner_before
            )
            legs.append(
                leg_of(
                    plan[owner_after],
                    "open_to_close",
                    epre,
                    rec["close"]["equity"],
                    rec["execution"]["costs"],
                    rec,
                )
            )
        else:
            legs.append(
                leg_of(
                    plan[owner_before],
                    "prior_close_to_close",
                    prev_equity,
                    rec["close"]["equity"],
                    Fraction(0),
                    rec,
                )
            )
        observations[date] = legs
    return plan, observations, account_labels


def owner_of(plan, sessions, index):
    """The last segment that opened strictly before sessions[index] (0 if none)."""
    owner = 0
    for order, seg in enumerate(plan):
        if sessions.index(seg["opening"]) < index:
            owner = order
    return owner


def leg_of(seg, leg, start, end, costs, rec):
    out = {
        "leg": leg,
        "segment_id": seg["segment_id"],
        "tag": seg["tag"],
        "labels": seg["labels"],
        "start_equity": start,
        "end_equity": end,
        "return": end / start - 1,
        "cumulative_return_in_segment": end / seg["start_equity"] - 1,
    }
    if leg in ("open_to_close", "prior_close_to_close"):
        out["costs_charged_at_open"] = Fraction(0) if costs is None else costs
        out["borrow_accrued_at_close"] = rec["close"]["borrow"]
    return out


# -------------------------------------------------------------------- comparison utilities
def cmp_node(node, expected, where):
    got = node_val(node, where)
    if isinstance(got, Fraction) and isinstance(expected, Fraction):
        check(close(got, expected), f"{where}: got {got}, expected {expected}")
    else:
        check(got == expected, f"{where}: got {got!r}, expected {expected!r}")


def cmp_exact(node, expected, where):
    got = node_val(node, where)
    check(got == expected, f"{where}: got {got}, expected {expected} (exact)")


def doc_assets(doc):
    return [a["id"] for a in doc["inputs"]["assets"]]


# ------------------------------------------------------------------------ the event stream
def check_ok_file(doc, records, plan, observations, account_labels):
    name = doc["scenario"]
    expected = doc["expected"]
    sessions = [s["date"] for s in doc["inputs"]["sessions"]]
    check(expected["outcome"] == "ok", f"{name}: outcome")
    events = expected["events"]
    cursor = 0

    event = events[cursor]
    cursor += 1
    require(
        event["type"] == "initial" and "session" not in event,
        name,
        "the first event must be initial",
    )
    cmp_exact(event["cash"], records["initial"]["cash"], f"{name} initial.cash")
    cmp_exact(event["equity"], records["initial"]["equity"], f"{name} initial.equity")

    for rec in records["sessions"]:
        date = rec["date"]
        for ca in rec["corporate_actions"]:
            event = events[cursor]
            cursor += 1
            require(
                event["type"] == "corporate_action",
                name,
                f"{date}: expected a corporate_action (a silent skip is a failure)",
            )
            require(
                event["session"] == date and event["asset"] == ca["asset"],
                name,
                f"{date}: CA session/asset",
            )
            check(event["subtype"] == ca["subtype"], f"{name} {date}: CA subtype")
            for asset in doc_assets(doc):
                row = event["positions"][asset]
                cmp_node(
                    row["market_value"],
                    ca["positions"][asset],
                    f"{name} {date} CA.{asset}.market_value",
                )
                want_vp = ca["valuation"][asset]
                got_vp = row.get("valuation_price")
                if want_vp is None:
                    check(got_vp is None, f"{name} {date}: CA {asset} valuation_price must be null")
                else:
                    check(
                        Fraction(got_vp) == want_vp,
                        f"{name} {date}: CA {asset} valuation_price"
                        f" {got_vp} != prior mark {want_vp}",
                    )
            if ca["subtype"] == "split":
                cmp_exact(
                    event["shares_before"],
                    ca["shares_before"],
                    f"{name} {date} split.shares_before",
                )
                cmp_exact(
                    event["shares_after"], ca["shares_after"], f"{name} {date} split.shares_after"
                )
                cmp_exact(
                    event["valuation_price_after"],
                    ca["valuation_price_after"],
                    f"{name} {date} split.valuation_price_after",
                )
                cmp_node(event["cash"], ca["cash"], f"{name} {date} split.cash")
                cmp_node(
                    event["equity"], ca["equity_at_prior_marks"], f"{name} {date} split.equity"
                )
                cmp_node(
                    event["equity_change_vs_prior_close"],
                    Fraction(0),
                    f"{name} {date} split.equity_change",
                )
            else:
                cmp_exact(
                    event["entitled_shares"],
                    ca["entitled_shares"],
                    f"{name} {date} div.entitled_shares",
                )
                cmp_node(event["cash_flow"], ca["cash_flow"], f"{name} {date} div.cash_flow")
                cmp_node(event["cash_before"], ca["cash_before"], f"{name} {date} div.cash_before")
                cmp_node(event["cash_after"], ca["cash_after"], f"{name} {date} div.cash_after")
                cmp_node(
                    event["equity_at_prior_marks"],
                    ca["equity_at_prior_marks"],
                    f"{name} {date} div.equity_at_prior_marks",
                )
        if rec["execution"] is not None:
            event = events[cursor]
            cursor += 1
            require(event["type"] == "execution", name, f"{date}: expected an execution")
            require(event["session"] == date, name, f"{date}: execution session")
            check(
                event["decision_date"] == rec["execution"]["decision_date"],
                f"{name} {date}: decision_date",
            )
            check(
                str(event["segment_tag_of_target"]) == str(rec["execution"]["segment"]),
                f"{name} {date}: segment_tag_of_target",
            )
            cmp_node(
                event["pre_trade"]["cash"],
                rec["execution"]["pre_cash"],
                f"{name} {date} pre_trade.cash",
            )
            cmp_node(
                event["pre_trade"]["equity"],
                rec["execution"]["epre"],
                f"{name} {date} pre_trade.equity",
            )
            for asset in doc_assets(doc):
                row = event["pre_trade"]["positions"][asset]
                order = rec["execution"]["orders"][asset]
                cmp_node(
                    row["market_value"],
                    rec["execution"]["pre_mv"][asset],
                    f"{name} {date} pre.{asset}.mv",
                )
                cmp_exact(
                    row["shares"],
                    rec["execution"]["pre_shares"][asset],
                    f"{name} {date} pre.{asset}.shares",
                )
                check(
                    Fraction(row["valuation_price"]) == order["open"],
                    f"{name} {date}: pre.{asset}.valuation_price echo",
                )
                check(
                    row["price_source"] == "open" and row["stale"] is False,
                    f"{name} {date}: pre.{asset} source",
                )
                row = event["orders"][asset]
                cmp_node(
                    row["target_notional"],
                    order["target_notional"],
                    f"{name} {date} order.{asset}.notional",
                )
                cmp_node(
                    row["target_shares"],
                    order["target_shares"],
                    f"{name} {date} order.{asset}.shares",
                )
                cmp_node(
                    row["intended_shares_delta"],
                    order["intended_shares_delta"],
                    f"{name} {date} order.{asset}.intended",
                )
                check(row["fill_price"] == order["open"], f"{name} {date}: {asset} fill_price echo")
                check(
                    row["fill_status"] == "filled" and row["reason_code"] is None,
                    f"{name} {date}: {asset} fill",
                )
                cmp_node(
                    row["filled_shares_delta"],
                    order["filled_shares_delta"],
                    f"{name} {date} order.{asset}.filled",
                )
                cmp_node(
                    row["filled_signed_notional"],
                    order["filled_signed_notional"],
                    f"{name} {date} order.{asset}.notional_filled",
                )
            cmp_node(
                event["traded_notional"],
                rec["execution"]["traded_notional"],
                f"{name} {date} traded_notional",
            )
            cmp_node(
                event["turnover_realized"],
                rec["execution"]["traded_notional"] / rec["execution"]["epre"],
                f"{name} {date} turnover_realized",
            )
            cmp_node(event["costs"], rec["execution"]["costs"], f"{name} {date} costs")
            cmp_node(
                event["post_trade"]["cash"],
                rec["execution"]["post_cash"],
                f"{name} {date} post_trade.cash",
            )
            cmp_node(
                event["post_trade"]["equity"],
                rec["execution"]["post_equity"],
                f"{name} {date} post_trade.equity",
            )
            for asset in doc_assets(doc):
                cmp_node(
                    event["post_trade"]["positions"][asset]["market_value"],
                    rec["execution"]["post_mv"][asset],
                    f"{name} {date} post.{asset}.mv",
                )
        event = events[cursor]
        cursor += 1
        require(event["type"] == "close", name, f"{date}: expected a close")
        require(event["session"] == date, name, f"{date}: close session")
        quotes = {s["date"]: s["quotes"] for s in doc["inputs"]["sessions"]}
        for asset in doc_assets(doc):
            row = event["positions"][asset]
            cmp_exact(
                row["shares"], rec["close"]["shares"][asset], f"{name} {date} close.{asset}.shares"
            )
            cmp_node(
                row["market_value"],
                rec["close"]["close_mv"][asset],
                f"{name} {date} close.{asset}.mv",
            )
            check(row["stale"] is False, f"{name} {date}: not stale")
            check(
                Fraction(row["close_price"]) == Fraction(quotes[date][asset]["close"]),
                f"{name} {date}: close.{asset}.close_price echo",
            )
            check(
                Fraction(row["price_used"]) == Fraction(quotes[date][asset]["close"]),
                f"{name} {date}: close.{asset}.price_used echo",
            )
        cmp_node(
            event["short_notional"], rec["close"]["short_notional"], f"{name} {date} short_notional"
        )
        cmp_node(event["borrow_accrual"], rec["close"]["borrow"], f"{name} {date} borrow")
        cmp_node(event["cash"], rec["close"]["cash"], f"{name} {date} cash")
        cmp_node(event["equity"], rec["close"]["equity"], f"{name} {date} equity")
        cmp_node(
            event["previous_equity"],
            rec["close"]["previous_equity"],
            f"{name} {date} previous_equity",
        )
        cmp_node(
            event["period_return"], rec["close"]["period_return"], f"{name} {date} period_return"
        )
        ledger = event["ledger_identity"]
        cmp_node(
            ledger["equity_change"],
            rec["close"]["equity"] - rec["close"]["previous_equity"],
            f"{name} {date} ledger.change",
        )
        cmp_node(ledger["dividends"], rec["close"]["dividends"], f"{name} {date} ledger.dividends")
        cmp_node(ledger["costs"], rec["close"]["costs"], f"{name} {date} ledger.costs")
        cmp_node(ledger["borrow"], rec["close"]["borrow"], f"{name} {date} ledger.borrow")
        cmp_node(ledger["price_pnl"], rec["close"]["price_pnl"], f"{name} {date} ledger.price_pnl")
        cmp_node(ledger["residual"], Fraction(0), f"{name} {date} ledger.residual")
        for asset in doc_assets(doc):
            cmp_node(
                ledger["price_pnl_by_asset"][asset],
                rec["close"]["price_pnl_by_asset"][asset],
                f"{name} {date} ledger.pnl.{asset}",
            )
        legs = observations[date]
        if event.get("segment_series") is None:
            check(
                event.get("segment_series_reason") == "pre_first_execution",
                f"{name} {date}: null segment_series only before the first execution",
            )
            require(
                date == sessions[0], name, f"{date}: pre_first_execution marked on a later session"
            )
        else:
            series = event["segment_series"]["observations"]
            reported = legs
            if rec["execution"] is not None and plan[0]["opening"] == date:
                # C27 rule 6: the unowned pre-open leg is reported under its own key,
                # not in the observations list
                reported = legs[1:]
            check(
                len(series) == len(reported),
                f"{name} {date}: {len(series)} observations vs {len(reported)} legs",
            )
            for got, want in zip(series, reported, strict=True):
                check(
                    got["leg"] == want["leg"], f"{name} {date}: leg {got['leg']} != {want['leg']}"
                )
                cmp_exact(
                    got["segment_id"], Fraction(want["segment_id"]), f"{name} {date} leg.segment_id"
                )
                check(got["tag"] == want["tag"], f"{name} {date}: leg tag")
                check(list(got["labels"]) == want["labels"], f"{name} {date}: leg labels")
                cmp_node(got["start_equity"], want["start_equity"], f"{name} {date} leg.start")
                cmp_node(got["end_equity"], want["end_equity"], f"{name} {date} leg.end")
                cmp_node(got["return"], want["return"], f"{name} {date} leg.return")
                cmp_node(
                    got["cumulative_return_in_segment"],
                    want["cumulative_return_in_segment"],
                    f"{name} {date} leg.cumulative",
                )
                if want["leg"] in ("open_to_close", "prior_close_to_close"):
                    cmp_node(
                        got["costs_charged_at_open"],
                        want["costs_charged_at_open"],
                        f"{name} {date} leg.costs",
                    )
                    cmp_node(
                        got["borrow_accrued_at_close"],
                        want["borrow_accrued_at_close"],
                        f"{name} {date} leg.borrow",
                    )
                else:
                    require(
                        "costs_charged_at_open" not in got,
                        name,
                        f"{date}: the prior_close_to_open leg carries no costs key",
                    )
            if date == plan[0]["opening"]:
                unowned = event["segment_series"]["unowned_pre_open_leg"]
                cmp_node(
                    unowned["start_equity"], legs[0]["start_equity"], f"{name} {date} unowned.start"
                )
                cmp_node(unowned["end_equity"], legs[0]["end_equity"], f"{name} {date} unowned.end")
                cmp_node(unowned["return"], Fraction(0), f"{name} {date} unowned.return")
    check(cursor == len(events), f"{name}: {len(events) - cursor} unconsumed events")

    check(len(expected["segments"]) == len(plan), f"{name}: segment count")
    for got, want in zip(expected["segments"], plan, strict=True):
        where = f"{name} segment {want['segment_id']}"
        cmp_exact(got["segment_id"], Fraction(want["segment_id"]), f"{where}.segment_id")
        check(got["tag"] == want["tag"], f"{where}: tag")
        check(
            list(got["labels"]) == want["labels"],
            f"{where}: labels {got['labels']} vs {want['labels']}",
        )
        check(got["opened_at_session_open"] == want["opening"], f"{where}: opening session")
        check(
            got["closed_at_open_of_session"]
            == (plan[want["segment_id"]]["opening"] if want["segment_id"] < len(plan) else None),
            f"{where}: closing session",
        )
        check(list(got["close_sessions"]) == want["close_sessions"], f"{where}: close_sessions")
        cmp_node(got["start_equity"], want["start_equity"], f"{where}.start_equity")
        cmp_node(got["end_equity"], want["end_equity"], f"{where}.end_equity")
        cmp_node(got["return"], want["end_equity"] / want["start_equity"] - 1, f"{where}.return")
        cmp_node(got["costs_total"], want["costs_total"], f"{where}.costs_total")
        cmp_node(got["borrow_total"], want["borrow_total"], f"{where}.borrow_total")
        check(
            bool(got["short_held_at_a_close"]) == want["short_held"],
            f"{where}: short_held_at_a_close",
        )
        if want["tag"] == "FLAT_UNAVAILABLE":
            check(got.get("not_fully_flat") is False, f"{where}: not_fully_flat")
            check(
                list(got.get("residual_exposure_closes")) == [],
                f"{where}: residual_exposure_closes",
            )

    continuity = expected["account_continuity"]
    final = records["sessions"][-1]["close"]["equity"]
    first = plan[0]["start_equity"]
    cmp_node(continuity["first_segment_start_equity"], first, f"{name} continuity.first")
    cmp_node(continuity["final_equity"], final, f"{name} continuity.final")
    cmp_node(
        continuity["account_return_from_equities"],
        final / first - 1,
        f"{name} continuity.from_equities",
    )
    chain = Fraction(1)
    for seg in plan:
        chain *= seg["end_equity"] / seg["start_equity"]
    cmp_node(
        continuity["account_return_from_segment_chain"], chain - 1, f"{name} continuity.from_chain"
    )
    check(
        close(final / first - 1, chain - 1),
        f"{name}: continuity {final / first - 1} != {chain - 1}",
    )
    check(
        list(doc.get("labels") or []) == account_labels,
        f"{name}: account labels {doc.get('labels')} != {account_labels}",
    )
    return


def shares_before(rec, asset):
    for ca in rec["corporate_actions"]:
        if ca["subtype"] == "split" and ca["asset"] == asset:
            return ca["shares_after"]
    return rec["close"]["shares"][asset]


# --------------------------------------------------------------- U23-specific file checks
def check_file_19(doc, records, without):
    name = FILE_INERT
    # Flipped by the engine fixer under D123 (the file states the ratified law; 19c is the mirror).
    check(doc["u23_status"] == "RATIFIED_IN_D123", f"{name}: status marker")
    prior, recorded = {}, 0
    for rec in records["sessions"]:
        for ca in rec["corporate_actions"]:
            recorded += 1
            asset = ca["asset"]
            held = prior.get(asset, Fraction(0))
            require(
                held == 0,
                name,
                f"{rec['date']}: {asset} position at the prior close is {held}, not 0",
            )
            if ca["subtype"] == "dividend":
                require(ca["entitled_shares"] == 0, name, f"{rec['date']}: entitled shares not 0")
                require(ca["cash_flow"] == 0, name, f"{rec['date']}: dividend flow not 0")
            else:
                require(
                    ca["shares_before"] == 0 and ca["shares_after"] == 0,
                    name,
                    f"{rec['date']}: split moved shares",
                )
        prior = dict(rec["close"]["shares"])
    require(recorded == 3, name, f"expected 3 corporate actions, simulated {recorded}")

    # THE decisive check: a re-run of the same inputs WITHOUT the corporate actions is identical.
    for real, twin in zip(records["sessions"], without["sessions"], strict=True):
        require(real["date"] == twin["date"], name, "session alignment")
        require(
            real["close"]["equity"] == twin["close"]["equity"],
            name,
            f"{real['date']}: close equity {real['close']['equity']}"
            f" != no-event {twin['close']['equity']}",
        )
        require(
            real["close"]["period_return"] == twin["close"]["period_return"],
            name,
            f"{real['date']}: period return differs from the no-event run",
        )
        require(
            real["close"]["cash"] == twin["close"]["cash"],
            name,
            f"{real['date']}: cash differs from the no-event run",
        )
        require(
            real["close"]["shares"] == twin["close"]["shares"],
            name,
            f"{real['date']}: shares differ",
        )
    for rec in records["sessions"]:
        date = rec["date"]
        cmp_node(
            doc["expected"]["u23_no_event_twin"]["close_equities"][date],
            rec["close"]["equity"],
            f"{name} twin {date} equity",
        )
        cmp_node(
            doc["expected"]["u23_no_event_twin"]["period_returns"][date],
            rec["close"]["period_return"],
            f"{name} twin {date} return",
        )
    for date, node in doc["expected"]["u23_no_event_twin"]["cash_series"].items():
        rec = next(r for r in records["sessions"] if r["date"] == date)
        cmp_node(node, rec["close"]["cash"], f"{name} twin {date} cash")

    # the flat segment is exactly cash-flat and its corporate actions carry no segment of their own
    flat = [r for r in records["sessions"] if r["date"] in ("2024-02-05", "2024-02-06")]
    for rec in flat:
        require(
            all(v == 0 for v in rec["close"]["shares"].values()),
            name,
            f"{rec['date']}: flat close holds shares",
        )
        require(rec["close"]["borrow"] == 0, name, f"{rec['date']}: flat close accrues borrow")
        require(
            rec["close"]["short_notional"] == 0,
            name,
            f"{rec['date']}: flat close has short notional",
        )
    require(
        flat[1]["close"]["period_return"] == 0, name, "the second flat close is not a genuine zero"
    )
    require(
        flat[1]["close"]["cash"] == flat[0]["close"]["cash"],
        name,
        "cash moved inside the flat period",
    )
    check(
        doc["expected"]["events"][1].get("segment_series") is None,
        f"{name}: the pre-first-execution close has no segment",
    )

    windows = doc["expected"]["u23_flat_windows"]
    window = windows["windows"][0]
    check(
        window["segment_id"] == 2 and window["tag"] == "FLAT_UNAVAILABLE", f"{name}: window segment"
    )
    check(window["event_month_tag"] == "FLAT_UNAVAILABLE", f"{name}: event month tag")
    check(
        window["event_month_labels"] == [],
        f"{name}: a flat segment never carries a portfolio label",
    )
    check(
        window["window_open_session"] == "2024-02-05"
        and window["window_end_session"] == "2024-02-07",
        f"{name}: window",
    )
    for entry in window["corporate_actions"]:
        check(entry["disposition_proposed"] == PROPOSED_DISPOSITION, f"{name}: disposition {entry}")
        require(
            entry["prior_position_shares"] == 0,
            name,
            "the in-flat events must be on a zero position",
        )
        require(
            entry["account_effect"].startswith("none"), name, f"{entry['asset']}: account_effect"
        )
    outside = windows["outside_every_segment"][0]
    check(outside["segment"] is None, f"{name}: the pre-first-execution event is in no segment")
    check(outside["segment_reason"] == "pre_first_execution", f"{name}: outside reason")
    check(outside["session"] == "2024-02-01", f"{name}: outside session")
    require(
        "PROPOSED" in windows["disposition_code_status"],
        name,
        "the disposition strings must be flagged PROPOSED",
    )
    # The block is now HISTORY (D123: the raise is gone for these inputs) and the file was not the
    # fixer's to rewrite, so the flag is checked as the record of the D77 window that used to raise.
    require(
        windows["raises_under_current_law"] is True,
        name,
        "the file must keep recording the D77 window that raised before D123",
    )

    cf = doc["expected"]["u23_counterfactuals"]
    m1 = cf["m1_dividend_paid_to_the_flat_account"]
    correct = next(r for r in records["sessions"] if r["date"] == "2024-02-06")["close"]
    require(node_val(m1["cash_flow"], f"{name} m1.flow") == 15, name, "m1 flow")
    require(
        node_val(m1["close_equity_2024_02_06"], f"{name} m1.equity") != correct["equity"],
        name,
        "m1 control equals the correct equity (vacuous)",
    )
    require(
        node_val(m1["cash_after"], f"{name} m1.cash") != correct["cash"],
        name,
        "m1 control equals the correct cash (vacuous)",
    )
    m2 = cf["m2_split_resurrects_the_exited_position"]
    require(node_val(m2["shares_after"], f"{name} m2.shares") == -20, name, "m2 shares")
    require(
        node_val(m2["market_value_2024_02_06"], f"{name} m2.mv") not in (0, correct["equity"]),
        name,
        "m2 control is vacuous",
    )
    m3 = cf["m3_silent_skip"]
    require(node_val(m3["corporate_action_events"], f"{name} m3") == 0, name, "m3 count")
    cmp_exact(m3["correct_corporate_action_events"], Fraction(recorded), f"{name} m3.correct")
    m4 = cf["m4_presplit_entry_basis"]
    eq7 = next(r for r in records["sessions"] if r["date"] == "2024-02-07")["close"]["equity"]
    require(
        node_val(m4["close_equity_2024_02_07"], f"{name} m4") != eq7,
        name,
        "m4 control equals the correct equity",
    )
    return


def check_file_19b(doc, records, without):
    name = FILE_EXIT
    check(doc["u23_status"] == "PROPOSED_RESOLUTION_NOT_YET_RATIFIED", f"{name}: status marker")
    exit_day = next(r for r in records["sessions"] if r["date"] == "2024-02-05")
    cas = {ca["subtype"]: ca for ca in exit_day["corporate_actions"]}
    check(set(cas) == {"split", "dividend"}, f"{name}: a split and a dividend at the exit session")
    require(cas["split"]["shares_before"] != 0, name, "the split must be on a non-zero position")
    require(
        cas["dividend"]["entitled_shares"] != 0,
        name,
        "the dividend must be on a non-zero entitlement",
    )
    cmp_exact(cas["dividend"]["entitled_shares"], Fraction(5), f"{name} dividend.entitled_shares")
    cmp_exact(cas["dividend"]["cash_flow"], Fraction(20), f"{name} dividend.cash_flow")
    cmp_exact(cas["split"]["shares_after"], Fraction(-20), f"{name} split.shares_after")
    require(
        exit_day["close"]["shares"] == dict.fromkeys(doc_assets(doc), Fraction(0)),
        name,
        "the account must be flat BY THE CLOSE",
    )
    # the contrast with file 19: here dropping the corporate actions CHANGES the series
    twin = next(r for r in without["sessions"] if r["date"] == "2024-02-05")
    require(
        twin["close"]["equity"] != exit_day["close"]["equity"],
        name,
        "the exit-session events must NOT be inert: the no-event run equals the real one",
    )
    # attribution (D71, specs/wp3_design.md 11.4): the old labelled segment's
    # prior_close_to_open leg carries the dividend, not the flat segment
    info = doc["expected"]["u23_exit_session_corporate_actions"]
    check(
        info["attribution"]["segment_tag"] == "FUNDED_RESEARCH_PORTFOLIO",
        f"{name}: attribution tag",
    )
    require(
        info["attribution"]["not_the_flat_segment"] is True,
        name,
        "attribution must not be the flat segment",
    )
    pre_open = doc["expected"]["events"][8]["segment_series"]["observations"][0]
    check(
        pre_open["leg"] == "prior_close_to_open" and pre_open["segment_id"] == 1,
        f"{name}: pre-open leg owner",
    )
    cmp_node(pre_open["end_equity"], exit_day["execution"]["epre"], f"{name} pre-open end")
    cmp_node(
        info["attribution"]["pre_open_leg_equity_change"],
        exit_day["execution"]["epre"] - exit_day["close"]["previous_equity"],
        f"{name} pre-open change",
    )
    cmp_node(
        info["attribution"]["dividend_part"],
        cas["dividend"]["cash_flow"],
        f"{name} attribution dividend part",
    )
    require(
        info["wrong_readings_superseded_by_this_file"], name, "superseded readings must be listed"
    )
    require(info["raises_under_current_law"] is True, name, "current-law flag")
    cf = doc["expected"]["u23_counterfactuals"]
    for key in ("cf1_dividend_treated_as_inert", "cf2_split_applied_after_the_exit"):
        require(
            node_val(cf[key]["close_equity_2024_02_05"], f"{name} {key}")
            != exit_day["close"]["equity"],
            name,
            f"{key} equals the correct close equity (vacuous)",
        )
    cmp_exact(
        cf["cf1_dividend_treated_as_inert"]["cash_flow"], Fraction(0), f"{name} cf1.cash_flow"
    )
    return


def check_file_19c(doc, mirror):
    """The SUPERSEDED-LAW marker (D123(c), flipped by the engine fixer).

    The file no longer asserts a rejection: it asserts that the raise is ABSENT under the ratified
    law, and keeps the D77 raise it used to pin as an unasserted historical record. The oracle
    checks the flip, the record against the inputs, and (not vacuously) that its OWN independent
    simulation of 19c's inputs runs `ok` and reproduces file 19's expected series element for
    element - the mirror's numbers, re-derived here, are the expectation for these inputs.
    """
    name = FILE_LAW
    expected = doc["expected"]
    check(expected["outcome"] == "ok", f"{name}: outcome must be ok (the raise is absent)")
    check(expected.get("raise_absent") is True, f"{name}: raise_absent")
    check("error_code" not in expected, f"{name}: no rejection code may be asserted")
    check("rejection_trigger" not in expected, f"{name}: no rejection trigger may be asserted")
    check("events" not in expected, f"{name}: the expectation lives in the mirror, not here")
    check(
        expected["expectation_reference"] == FILE_INERT + ".yaml",
        f"{name}: expectation_reference {expected['expectation_reference']}",
    )
    check(doc.get("u23_status") == "SUPERSEDED_BY_D123", f"{name}: u23_status")
    check(doc.get("mirror_of") == FILE_INERT, f"{name}: mirror_of")
    check(doc.get("superseded_by") == FILE_INERT, f"{name}: superseded_by")
    check(mirror is not None, f"{name}: file 19 is required for the mirror check")
    check(doc["inputs"] == mirror["inputs"], f"{name}: inputs differ from file 19")
    require(
        expected["outcome"] == mirror["expected"]["outcome"],
        name,
        "the mirror must now agree in the outcome (the superseded law differed)",
    )
    # The historical record: what this file pinned until D123, checked against the inputs.
    record = expected["superseded_law"]
    check(record["asserted"] is False, f"{name}: the superseded block is not an expectation")
    check(record["code"] == CURRENT_LAW_CODE, f"{name}: historical code {record['code']}")
    check(record["rejected_before_any_event"] is True, f"{name}: rejected_before_any_event")
    check(
        "U23" in " ".join(record["error_message_must_contain"]),
        f"{name}: message substrings",
    )
    trigger = record["rejection_trigger"]
    check(trigger["kind"] == "u23_flat_window", f"{name}: trigger kind")
    check(
        trigger["segment_id"] == 2 and trigger["segment_tag"] == "FLAT_UNAVAILABLE",
        f"{name}: trigger segment",
    )
    window = (trigger["window_open_session"], trigger["window_end_session"])
    check(window == ("2024-02-05", "2024-02-07"), f"{name}: window {window}")
    listed = {(ca["asset"], ca["date"]) for ca in trigger["trigger_events"]}
    check(
        listed == {("SEC_B", "2024-02-06"), ("SEC_A", "2024-02-06")},
        f"{name}: trigger events {listed}",
    )
    for ca in (doc["inputs"]["dividends"] or []) + (doc["inputs"]["splits"] or []):
        date = ca.get("ex_date") or ca.get("effective_date")
        inside = window[0] <= date <= window[1]
        require(
            inside == ((ca["asset"], date) in listed),
            name,
            f"{ca['asset']} {date}: window membership {inside} does not match the trigger list",
        )
    check(
        any("2024-02-01" in note for note in trigger["outside_window"]),
        f"{name}: the outside-window dividend must be disclosed",
    )
    # Not vacuous: the oracle's own simulation of these inputs must run ok (no raise) and reproduce
    # the mirror's expected close series exactly (the mirror's derivations are checked by
    # check_file_19 for the same inputs).
    records = simulate(doc)
    closes = [e for e in mirror["expected"]["events"] if e["type"] == "close"]
    sessions = records["sessions"]
    check(len(closes) == len(sessions), f"{name}: session count {len(sessions)} != {len(closes)}")
    cmp_exact(records["initial"]["equity"], Fraction(mirror["inputs"]["starting_cash"]),
              f"{name}.initial.equity")
    for rec, wanted in zip(sessions, closes):
        check(rec["date"] == wanted["session"], f"{name}: session {rec['date']}")
        where = f"{name}.close[{rec['date']}]"
        cmp_node(wanted["equity"], rec["close"]["equity"], f"{where}.equity")
        cmp_node(wanted["period_return"], rec["close"]["period_return"], f"{where}.period_return")
    return


# ------------------------------------------------------------------------------------ main
def verify_scenario(path, mirror):
    doc = load(path)
    name = doc["scenario"]
    check(name in U23_FILES, f"{os.path.basename(path)}: unexpected scenario name {name}")
    if name == FILE_LAW:  # the superseded-law marker (D123(c)): no longer a rejection
        check_file_19c(doc, mirror)
        return name, "superseded-marker"
    check(
        doc["expected"]["outcome"] == "ok",
        f"{name}: every other U23 fixture is an ok run",
    )
    records = simulate(doc)
    plan, observations, account_labels = segments_overlay(doc, records)
    walk_nodes(doc["expected"], f"{name}.expected")
    check_ok_file(doc, records, plan, observations, account_labels)
    without = simulate(doc, drop_corporate_actions=True)
    if name == FILE_INERT:
        check_file_19(doc, records, without)
    elif name == FILE_EXIT:
        check_file_19b(doc, records, without)
    return name, "ok"


def main(argv):
    here = os.path.dirname(os.path.abspath(__file__))
    files = argv[1:] or sorted(glob.glob(os.path.join(here, "[0-9]*.yaml")))
    check(bool(files), "no fixture files found")
    docs = {}
    for path in files:
        stem = os.path.basename(path).rsplit(".", 1)[0]
        docs[stem] = load(path)
    mirror = docs.get(FILE_INERT)
    failures = 0
    for path in files:
        stem = os.path.basename(path).rsplit(".", 1)[0]
        try:
            _name, outcome = verify_scenario(path, mirror)
            print(f"  ok   {stem:44s} ({outcome})")
        except (OracleError, ValueError) as exc:
            failures += 1
            print(f"  FAIL {stem:44s} {exc}")
    if failures:
        print(f"\n{failures} fixture(s) FAILED")
        return 1
    print(
        f"\nALL AGREE: {len(files)} U23 fixture(s); every derivation, event,"
        f" ledger identity, segment"
    )
    print("leg, segment record, continuity, U23 window and counterfactual checked.")
    print("File 19 re-run without the corporate actions is identical; file 19b's re-run is NOT.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
