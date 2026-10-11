#!/usr/bin/env python3
"""Independent self-check of the WP3 hand fixtures. Stdlib + PyYAML only; imports no project code.

Usage:  python3 tests/fixtures/hand/wp3/verify_derivations.py [fixture.yaml ...]

For every fixture file this checks, with exact fractions.Fraction arithmetic:
  1. every {value, derivation} pair: the derivation arithmetic evaluates to the value
     (rounded values: to 15 significant digits, and the stated exact fraction matches);
  2. input echoes (open/close/fill prices) match the inputs block;
  3. per-event structural identities of the accounting conventions (equity = cash + market
     values, cash and shares carried from event to event, costs = rate x traded notional,
     split leaves equity unchanged, dividend = entitled shares x amount, ledger identity
     residual = 0, period return = equity / previous equity - 1, ...);
  4. every input corporate action / decision date produces its expected event;
  5. all dates are 2024 NYSE sessions (weekday and not a 2024 NYSE holiday);
  6. result labels (conventions v1.1): `labels` equals the sorted (code-point order) union of the
     input `portfolio_label` and `cost_scenario`, the latter present exactly when some close event
     holds a short position and `inputs.borrow_data_provenance` is absent/null (C17);
  7. TERMINATED_WITHOUT_EVENT rejections (C23): the stated trigger is a held or targeted asset
     with a terminated quote and no terminal_events entry with effective_date <= that session.
  8. U5 same-day split and dividend (fixture 19, controller decision D112): the split applies FIRST,
     the dividend is paid per POST-SPLIT share on the post-split count, and the event-day and
     holding-period total returns are re-derived from the inputs on the post-split adjusted basis
     and cross-checked against the fixture's own check blocks (`split_dividend_same_day_checks`,
     `holding_period_across_event_check`). Triggered by the input pattern itself.
Exit status 0 only if every check of every file passes.
"""

import ast
import datetime
import glob
import os
import re
import sys
from fractions import Fraction

import yaml

HOLIDAYS_2024 = {
    "2024-01-01",
    "2024-01-15",
    "2024-02-19",
    "2024-03-29",
    "2024-05-27",
    "2024-06-19",
    "2024-07-04",
    "2024-09-02",
    "2024-11-28",
    "2024-12-25",
}
ZERO = Fraction(0)


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor(
    "tag:yaml.org,2002:float", lambda loader, node: Fraction(loader.construct_scalar(node))
)
Loader.add_constructor(
    "tag:yaml.org,2002:int", lambda loader, node: Fraction(int(loader.construct_scalar(node)))
)


class FixtureError(Exception):
    pass


def check(cond, msg):
    if not cond:
        raise FixtureError(msg)


# ------------------------------------------------------------------ derivation evaluation
_LABEL = re.compile(r"\[[^\]]*\]")
_NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")


def _ev(node):
    """Evaluate a parsed arithmetic expression with exact fractions (no eval)."""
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
    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.USub):
            return -_ev(node.operand)
        if isinstance(node.op, ast.UAdd):
            return _ev(node.operand)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and len(node.args) == 1:
        if node.func.id == "abs":
            return abs(_ev(node.args[0]))
        if node.func.id == "N" and isinstance(node.args[0], ast.Constant):
            return Fraction(node.args[0].value)
    raise FixtureError(f"unsupported expression element: {ast.dump(node)}")


def eval_expr(expr):
    expr = _LABEL.sub("", expr)
    check(
        re.fullmatch(r"[0-9.+\-*/() abs]*", expr) is not None,
        f"illegal characters in derivation: {expr!r}",
    )
    # Numbers become N("text") so that decimals stay exact instead of passing through floats.
    quoted = _NUM.sub(lambda m: f'N("{m.group(0)}")', expr)
    return _ev(ast.parse(quoted.strip(), mode="eval"))


def check_pair(node, path, counter):
    value, deriv = node["value"], node["derivation"]
    check(isinstance(value, Fraction), f"{path}: value is not numeric")
    check(
        isinstance(deriv, str) and " = " in deriv, f"{path}: derivation must be '<expr> = <value>'"
    )
    lhs, rhs = deriv.rsplit(" = ", 1)
    ev = eval_expr(lhs)
    rhs_tok = rhs.split(" ")[0]
    rhs_val = Fraction(rhs_tok)
    if node.get("rounded"):
        ef = node.get("exact_fraction")
        check(isinstance(ef, str) and "/" in ef, f"{path}: rounded value needs exact_fraction")
        check(Fraction(ef) == ev, f"{path}: exact_fraction {ef} != evaluated {ev}")
        tol = abs(ev) * Fraction(5, 10**15) + Fraction(1, 10**30)
        check(
            abs(value - ev) <= tol,
            f"{path}: value {float(value)!r} not the 15-s.f. rounding of {float(ev)!r}",
        )
        check(rhs_val == value, f"{path}: derivation right-hand side {rhs_tok} != value")
        check("rounded" in rhs, f"{path}: rounded derivation must say so")
    else:
        check(
            ev == value,
            f"{path}: derivation evaluates to {float(ev)!r} but value is {float(value)!r}",
        )
        check(rhs_val == value, f"{path}: derivation right-hand side {rhs_tok} != value")
    counter[0] += 1


def walk_pairs(obj, path, counter):
    if isinstance(obj, dict):
        if "value" in obj and "derivation" in obj:
            check_pair(obj, path, counter)
            return
        for k, v in obj.items():
            walk_pairs(v, f"{path}.{k}", counter)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            walk_pairs(v, f"{path}[{i}]", counter)


def val(node):
    """Exact numeric value of a node ({value, derivation}) or of a plain echo number.

    A rounded node is represented by its stated exact fraction (already verified against
    its derivation and against the rounded decimal in check_pair)."""
    if isinstance(node, dict):
        if node.get("rounded"):
            return Fraction(node["exact_fraction"])
        return node["value"]
    return node


# ------------------------------------------------------------------ checks per event
def check_dates(doc):
    for s in doc["inputs"]["sessions"]:
        d = s["date"]
        dt = datetime.date.fromisoformat(d)
        check(d.startswith("2024-"), f"{d}: not in 2024")
        check(dt.weekday() < 5, f"{d}: weekend")
        check(d not in HOLIDAYS_2024, f"{d}: 2024 NYSE holiday")
    ds = [s["date"] for s in doc["inputs"]["sessions"]]
    check(ds == sorted(ds) and len(set(ds)) == len(ds), "sessions must be strictly increasing")


def check_extras(ev, path):
    """Scenario-specific identity blocks that some events carry (all optional)."""
    if "dividend_total_return_check" in ev:
        c = ev["dividend_total_return_check"]
        tr = (c["price_end"] + c["dividend_per_share"]) / c["price_start"] - 1
        check(
            val(c["asset_total_return"]) == tr,
            f"{path}: asset total return != (P_end + D)/P_start - 1",
        )
        check(
            val(c["contribution_to_period_return"]) == val(c["weight_at_prior_close"]) * tr,
            f"{path}: contribution != weight x total return",
        )
        if c["contribution_equals_period_return"]:
            check(
                val(c["contribution_to_period_return"]) == val(ev["period_return"]),
                f"{path}: account return must equal weight x asset total return",
            )
    if "research_identity" in ev:
        c = ev["research_identity"]
        check(
            val(c["funded_return_before_costs"])
            == Fraction(1, 2) * (val(c["R_high"]) - val(c["R_low"])),
            f"{path}: funded return = 0.5 (R_high - R_low)",
        )
        check(
            val(c["funded_return_before_costs"]) == val(c["ledger_return_before_costs"]),
            f"{path}: ledger return before costs must equal 0.5 (R_high - R_low)",
        )
        check(
            val(c["ledger_return_before_costs"])
            == val(ev["period_return"])
            + val(ev["ledger_identity"]["costs"]) / val(ev["previous_equity"]),
            f"{path}: ledger_return_before_costs = period return + costs / previous equity",
        )
    if "economic_spread_identity" in ev:
        c = ev["economic_spread_identity"]
        check(
            val(c["spread_return"]) == val(c["R_high"]) - val(c["R_low"]),
            f"{path}: spread = R_high - R_low",
        )
        if c["spread_equals_period_return"]:
            check(
                val(c["spread_return"]) == val(ev["period_return"]),
                f"{path}: account return must equal R_high - R_low",
            )
        check(val(c["spread_over_funded_ratio"]) == 2, f"{path}: spread / funded return must be 2")
    if "drift_formula_check" in ev:
        c = ev["drift_formula_check"]
        pre = ev["pre_trade"]["positions"]
        for a, node in c["pretrade_weights"].items():
            check(
                val(node) == val(pre[a]["weight"]),
                f"{path}: drift formula weight != direct pre-trade weight ({a})",
            )
        check(
            val(c["pretrade_weight_cash"]) == val(ev["pre_trade"]["cash_weight"]),
            f"{path}: drift formula cash weight",
        )
        wsum = val(c["pretrade_weight_cash"]) + sum(val(n) for n in c["pretrade_weights"].values())
        check(wsum == 1, f"{path}: drift formula weights must sum to 1")
    if ev.get("target_unchanged_since_previous_decision"):
        check(
            val(ev["traded_notional"]) > 0 and val(ev["turnover_intended"]) > 0,
            f"{path}: an unchanged target must still trade after prices drift",
        )


def check_labels(doc):
    """C17 (v1.1) label rule, derived from the inputs and the expected close events."""
    ins, events = doc["inputs"], doc["expected"]["events"]
    prov = ins.get("borrow_data_provenance")
    check(
        prov is None or (isinstance(prov, str) and prov.strip() != ""),
        "borrow_data_provenance must be absent, null or a non-empty string",
    )
    short_at_close = any(
        p["shares"]["value"] < 0
        for e in events
        if e["type"] == "close"
        for p in e.get("positions", {}).values()
    )
    want = set()
    if ins.get("portfolio_label"):
        want.add(ins["portfolio_label"])
    if short_at_close and prov is None:
        want.add("cost_scenario")
    got = doc.get("labels", [])
    check(got == sorted(got), f"labels must be in code-point order: {got}")
    check(got == sorted(want), f"labels {got} != derived labels {sorted(want)}")


def verify_ok_doc(doc, counter):
    ins, exp = doc["inputs"], doc["expected"]
    cost = ins["cost_rate"]
    check(
        cost["fee"] + cost["half_spread"] + cost["slippage"] == cost["total"],
        "cost_rate.total != fee + half_spread + slippage",
    )
    rate = cost["total"]
    borrow = ins["borrow_rate_daily"]
    assets = [a["id"] for a in ins["assets"]]
    for a in ins["assets"]:
        check(a["price_basis"] == "raw", "accepted fixtures must use raw prices")
    sessions = ins["sessions"]
    sdates = [s["date"] for s in sessions]
    quotes = {s["date"]: s["quotes"] for s in sessions}
    decisions = {t["decision_date"]: t["weights"] for t in ins["targets"]}
    for d in decisions:
        check(d in sdates, f"decision date {d} is not a listed session")
    exec_session = {}
    for d in decisions:
        i = sdates.index(d)
        check(i + 1 < len(sdates), f"decision date {d} has no next session to execute in")
        exec_session[sdates[i + 1]] = d
    overrides = {(o["session"], o["asset"]): o["reason_code"] for o in ins["fill_overrides"]}

    events = exp["events"]
    check([e["seq"] for e in events] == list(range(len(events))), "seq must be 0..n-1")
    check(events[0]["type"] == "initial", "first event must be initial")

    cash = events[0]["cash"]["value"]
    check(cash == ins["starting_cash"], "initial cash != starting_cash")
    check(events[0]["equity"]["value"] == cash, "initial equity != cash")
    shares = {a: events[0]["positions"][a]["shares"]["value"] for a in assets}
    check(all(v == 0 for v in shares.values()), "initial shares must be 0")
    valpx = dict.fromkeys(assets)  # valuation price (split-adjusted last valid close)
    prev_eq = cash
    prev_scn = {}
    unres = {}  # asset -> dict(shares, last, recs)
    seen_sessions = []
    cur = None
    cur_flows = None
    start_shares = None
    seen_div, seen_split, seen_term = set(), set(), set()

    def expect_session(date):
        check(date in sdates, f"{date}: event session not in inputs")

    i = 1
    for ev in events[1:]:
        t, sess = ev["type"], ev.get("session")
        path = f"events[{ev['seq']}]({t} {sess})"
        expect_session(sess)
        if sess != cur:
            # new session: previous must have been closed
            check(
                cur is None or (seen_sessions and seen_sessions[-1] == cur),
                f"{path}: previous session not closed",
            )
            cur = sess
            cur_flows = {"div": ZERO, "cost": ZERO}
            start_shares = dict(shares)
            exec_done = False
        if t == "corporate_action":
            st = ev["subtype"]
            a = ev["asset"]
            if st == "split":
                r = ev["ratio_new_shares_per_old"]
                sp = [s for s in ins["splits"] if s["asset"] == a and s["effective_date"] == sess]
                check(
                    len(sp) == 1 and sp[0]["ratio_new_shares_per_old"] == r,
                    f"{path}: no matching input split",
                )
                seen_split.add((a, sess))
                check(
                    val(ev["shares_before"]) == shares[a],
                    f"{path}: shares_before != carried shares",
                )
                check(
                    val(ev["shares_after"]) == shares[a] * r,
                    f"{path}: shares_after != shares_before x ratio",
                )
                check(
                    val(ev["valuation_price_before"]) == valpx[a],
                    f"{path}: valuation_price_before != last valid close",
                )
                check(
                    val(ev["valuation_price_after"]) == valpx[a] / r,
                    f"{path}: adjusted price != price / ratio",
                )
                shares[a] = val(ev["shares_after"])
                # U5/D112: the split restates the prior-close count on the post-split basis, so a
                # same-day dividend is entitled on the POST-SPLIT count (fixture 19, D112).
                start_shares[a] = shares[a]
                valpx[a] = val(ev["valuation_price_after"])
                check(val(ev["cash"]) == cash, f"{path}: cash changed by split")
                tot = cash
                for b in assets:
                    p = ev["positions"][b]
                    check(val(p["shares"]) == shares[b], f"{path}: position shares mismatch {b}")
                    mv = shares[b] * valpx[b] if (valpx[b] is not None and shares[b] != 0) else ZERO
                    check(val(p["market_value"]) == mv, f"{path}: market value mismatch {b}")
                    tot += mv
                check(val(ev["equity"]) == tot, f"{path}: equity != cash + market values")
                check(
                    val(ev["equity_change_vs_prior_close"]) == 0 and tot == prev_eq,
                    f"{path}: split must leave equity unchanged",
                )
            elif st == "dividend":
                dv = [d for d in ins["dividends"] if d["asset"] == a and d["ex_date"] == sess]
                check(
                    len(dv) == 1 and dv[0]["amount_per_share"] == ev["amount_per_share"],
                    f"{path}: no matching input dividend",
                )
                seen_div.add((a, sess))
                check(not exec_done, f"{path}: dividend must precede the execution of its session")
                check(
                    val(ev["entitled_shares"]) == start_shares[a],
                    f"{path}: entitled shares must be the shares held at the prior close",
                )
                flow = start_shares[a] * ev["amount_per_share"]
                check(val(ev["cash_flow"]) == flow, f"{path}: cash_flow != entitled x amount")
                check(
                    val(ev["cash_before"]) == cash and val(ev["cash_after"]) == cash + flow,
                    f"{path}: cash bookkeeping",
                )
                cash += flow
                cur_flows["div"] += flow
                tot = cash
                for b in assets:
                    p = ev["positions"][b]
                    check(val(p["shares"]) == shares[b], f"{path}: position shares mismatch {b}")
                    mv = shares[b] * valpx[b] if (valpx[b] is not None and shares[b] != 0) else ZERO
                    check(val(p["market_value"]) == mv, f"{path}: market value mismatch {b}")
                    tot += mv
                check(
                    val(ev["equity_at_prior_marks"]) == tot,
                    f"{path}: equity != cash + market values at prior marks",
                )
            elif st == "terminal_resolved":
                te = [
                    x
                    for x in ins["terminal_events"]
                    if x["asset"] == a and x["effective_date"] == sess
                ]
                check(
                    len(te) == 1 and te[0]["proceeds_per_share"] == ev["proceeds_per_share"],
                    f"{path}: no matching input terminal event",
                )
                seen_term.add((a, sess))
                check(ev["reason_code"] == "terminated", f"{path}: reason_code")
                check(
                    val(ev["shares_before"]) == shares[a] and val(ev["shares_after"]) == 0,
                    f"{path}: shares",
                )
                proceeds = shares[a] * ev["proceeds_per_share"]
                check(val(ev["proceeds"]) == proceeds, f"{path}: proceeds")
                check(val(ev["last_valid_price"]) == valpx[a], f"{path}: last_valid_price")
                check(
                    val(ev["realized_pnl_vs_last_valid_price"])
                    == shares[a] * (ev["proceeds_per_share"] - valpx[a]),
                    f"{path}: realized pnl",
                )
                cash += proceeds
                check(val(ev["cash_after"]) == cash, f"{path}: cash_after")
                shares[a] = ZERO
                valpx[a] = None
                tot = cash
                for b in assets:
                    p = ev["positions"][b]
                    check(val(p["shares"]) == shares[b], f"{path}: position shares mismatch {b}")
                    mv = shares[b] * valpx[b] if (valpx[b] is not None and shares[b] != 0) else ZERO
                    check(val(p["market_value"]) == mv, f"{path}: market value mismatch {b}")
                    tot += mv
                check(val(ev["equity"]) == tot, f"{path}: equity")
            elif st == "terminal_unresolved":
                te = [
                    x
                    for x in ins["terminal_events"]
                    if x["asset"] == a and x["effective_date"] == sess
                ]
                check(
                    len(te) == 1 and te[0]["proceeds_per_share"] is None,
                    f"{path}: no matching unresolved input event",
                )
                seen_term.add((a, sess))
                check(
                    ev["status"] == "UNRESOLVED_TERMINAL" and ev["reason_code"] == "terminated",
                    f"{path}: status/reason",
                )
                recs = te[0]["recovery_scenarios"]
                check(len(recs) >= 1, f"{path}: unresolved terminal needs recovery scenarios")
                check(val(ev["shares_retained"]) == shares[a], f"{path}: position must be retained")
                last = valpx[a]
                check(val(ev["last_valid_price"]) == last, f"{path}: last_valid_price")
                check(
                    val(ev["unresolved_exposure_at_last_valid_price"]) == shares[a] * last,
                    f"{path}: exposure",
                )
                check(val(ev["cash"]) == cash, f"{path}: cash")
                others = ZERO
                for b in assets:
                    if b == a:
                        continue
                    p = ev["other_positions"][b]
                    mv = shares[b] * valpx[b] if (valpx[b] is not None and shares[b] != 0) else ZERO
                    check(val(p["market_value"]) == mv, f"{path}: market value mismatch {b}")
                    others += mv
                for r in recs:
                    sc = ev["scenarios"][f"recovery_{float(r)}"]
                    check(sc["recovery_fraction"] == r, f"{path}: recovery fraction")
                    check(
                        val(sc["position_value"]) == shares[a] * r * last,
                        f"{path}: scenario position value",
                    )
                    check(
                        val(sc["realized_pnl_vs_last_valid_price"])
                        == shares[a] * (r * last - last),
                        f"{path}: scenario pnl",
                    )
                    check(
                        val(sc["equity_at_prior_marks"]) == cash + others + shares[a] * r * last,
                        f"{path}: scenario equity",
                    )
                unres[a] = {"shares": shares[a], "last": last, "recs": list(recs)}
            else:
                raise FixtureError(f"{path}: unknown corporate action subtype {st}")
        elif t == "execution":
            check(
                sess in exec_session,
                f"{path}: execution in a session that does not follow a decision date",
            )
            check(
                ev["decision_date"] == exec_session[sess],
                f"{path}: decision_date must be the previous listed session",
            )
            check(
                ev["decision_info_cutoff"] == f"close of {ev['decision_date']}",
                f"{path}: info cutoff",
            )
            exec_done = True
            tw = decisions[ev["decision_date"]]
            pt, po = ev["pre_trade"], ev["post_trade"]
            check(val(pt["cash"]) == cash, f"{path}: pre-trade cash != carried cash")
            mv_pre = ZERO
            pre_px = {}
            live = [b for b in assets if b not in unres]
            for b in live:
                p = pt["positions"][b]
                check(val(p["shares"]) == shares[b], f"{path}: pre-trade shares mismatch {b}")
                qb = quotes[sess][b]
                if qb["open"] is not None:
                    px = qb["open"]
                    check(
                        p["valuation_price"] == px and p["price_source"] == "open",
                        f"{path}: pre-trade price must be the open for {b}",
                    )
                    check(p["stale"] is False, f"{path}: stale flag {b}")
                else:
                    px = valpx[b]
                    check(
                        p["price_source"] == "last_valid_close_stale",
                        f"{path}: stale price source {b}",
                    )
                    check(p["stale"] == (shares[b] != 0), f"{path}: stale flag {b}")
                    if px is not None:
                        check(p["valuation_price"] == px, f"{path}: stale valuation price {b}")
                pre_px[b] = px
                mv = shares[b] * px if (px is not None and shares[b] != 0) else ZERO
                check(val(p["market_value"]) == mv, f"{path}: pre-trade market value {b}")
                mv_pre += mv
            epre = cash + mv_pre
            check(val(pt["equity"]) == epre, f"{path}: pre-trade equity")
            wsum = val(pt["cash_weight"])
            check(val(pt["cash_weight"]) == cash / epre, f"{path}: cash weight")
            for b in live:
                w = val(pt["positions"][b]["weight"])
                check(
                    w == val(pt["positions"][b]["market_value"]) / epre,
                    f"{path}: pre-trade weight {b}",
                )
                wsum += w
            check(wsum == 1, f"{path}: pre-trade weights (with cash) must sum to 1")
            traded, fills_total, intended = ZERO, ZERO, ZERO
            all_clean = True
            new_sh = {}
            for b in live:
                o = ev["orders"][b]
                wt = tw.get(b, ZERO)
                check(o["target_weight"] == wt, f"{path}: target weight {b}")
                check(val(o["target_notional"]) == wt * epre, f"{path}: target notional {b}")
                st = o["fill_status"]
                fd, fn = val(o["filled_shares_delta"]), val(o["filled_signed_notional"])
                intended += abs(wt - val(pt["positions"][b]["weight"]))
                if quotes[sess][b]["open"] is None:
                    check(
                        st in ("blocked", "no_order"),
                        f"{path}: {b} has no quote; status must be blocked/no_order",
                    )
                    check(
                        o["target_shares"] is None and o["fill_price"] is None,
                        f"{path}: no price, no target shares ({b})",
                    )
                    check(fd == 0 and fn == 0, f"{path}: no trade possible without a quote ({b})")
                    if st == "blocked":
                        check(
                            o["reason_code"] == quotes[sess][b]["missing_reason"],
                            f"{path}: blocked reason_code must be the missing reason ({b})",
                        )
                        all_clean = False
                else:
                    open_px = quotes[sess][b]["open"]
                    check(o["fill_price"] == open_px, f"{path}: fill price must be the open ({b})")
                    ts = val(o["target_shares"])
                    check(
                        ts * open_px == wt * epre,
                        f"{path}: target shares x open != target notional ({b})",
                    )
                    check(
                        val(o["intended_shares_delta"]) == ts - shares[b],
                        f"{path}: intended delta ({b})",
                    )
                    if st == "unfilled":
                        check(
                            (sess, b) in overrides and o["reason_code"] == overrides[(sess, b)],
                            f"{path}: unfilled needs an input override with reason ({b})",
                        )
                        check(fd == 0, f"{path}: unfilled order must not change shares ({b})")
                        all_clean = False
                    else:
                        check((sess, b) not in overrides, f"{path}: override ignored ({b})")
                        check(
                            st in ("filled", "no_order") and o["reason_code"] is None,
                            f"{path}: status ({b})",
                        )
                        check(
                            fd == ts - shares[b],
                            f"{path}: filled delta must reach the target ({b})",
                        )
                    check(fn == fd * open_px, f"{path}: signed notional = delta x open ({b})")
                traded += abs(fn)
                fills_total += fn
                new_sh[b] = shares[b] + fd
            check(val(ev["traded_notional"]) == traded, f"{path}: traded_notional")
            check(val(ev["turnover_realized"]) == traded / epre, f"{path}: turnover_realized")
            check(val(ev["turnover_intended"]) == intended, f"{path}: turnover_intended")
            if all_clean:
                check(
                    intended == traded / epre,
                    f"{path}: sum|target-pretrade| must equal traded/equity if all fill [G p.18]",
                )
            costs = rate * traded
            check(val(ev["costs"]) == costs, f"{path}: costs != cost_rate x traded notional")
            cash_post = cash - fills_total - costs
            check(val(po["cash"]) == cash_post, f"{path}: post-trade cash")
            mv_post = ZERO
            gross = ZERO
            net = ZERO
            for b in live:
                p = po["positions"][b]
                check(val(p["shares"]) == new_sh[b], f"{path}: post-trade shares {b}")
                px = pre_px[b]
                mv = new_sh[b] * px if (px is not None and new_sh[b] != 0) else ZERO
                check(val(p["market_value"]) == mv, f"{path}: post-trade market value {b}")
                mv_post += mv
                gross += abs(mv)
                net += mv
            check(val(po["equity"]) == cash_post + mv_post, f"{path}: post-trade equity")
            check(
                val(po["equity"]) == epre - costs,
                f"{path}: equity after trade must equal pre-trade equity minus costs",
            )
            if "exposure" in ev:
                check(
                    val(ev["exposure"]["gross"]) == gross / epre
                    and val(ev["exposure"]["net"]) == net / epre,
                    f"{path}: exposure",
                )
            cash = cash_post
            cur_flows["cost"] += costs
            for b in live:
                shares[b] = new_sh[b]
        elif t == "close":
            seen_sessions.append(sess)
            live = [b for b in assets if b not in unres]
            mv_tot = ZERO
            short_notional = ZERO
            for b in live:
                p = ev["positions"][b]
                check(val(p["shares"]) == shares[b], f"{path}: close shares {b}")
                qb = quotes[sess][b]
                if qb["close"] is not None:
                    check(
                        p["close_price"] == qb["close"]
                        and p["price_used"] == qb["close"]
                        and p["stale"] is False,
                        f"{path}: close price echo {b}",
                    )
                    px = qb["close"]
                    valpx_new = px
                else:
                    check(
                        p["close_price"] is None,
                        f"{path}: close_price must be null when missing ({b})",
                    )
                    check(
                        p["missing_reason"] == qb["missing_reason"], f"{path}: missing reason ({b})"
                    )
                    px = valpx[b]
                    valpx_new = valpx[b]
                    check(p["stale"] == (shares[b] != 0), f"{path}: stale flag ({b})")
                    if px is not None:
                        check(p["price_used"] == px, f"{path}: stale price_used ({b})")
                mv = shares[b] * px if (px is not None and shares[b] != 0) else ZERO
                check(val(p["market_value"]) == mv, f"{path}: close market value ({b})")
                mv_tot += mv
                if shares[b] < 0:
                    short_notional += abs(shares[b]) * px
                valpx[b] = valpx_new
            check(val(ev["short_notional"]) == short_notional, f"{path}: short_notional")
            borrow_amt = borrow * short_notional
            check(
                val(ev["borrow_accrual"]) == borrow_amt,
                f"{path}: borrow accrual = daily rate x short notional",
            )
            cash -= borrow_amt
            check(val(ev["cash"]) == cash, f"{path}: close cash")
            if not unres:
                eq = cash + mv_tot
                check(val(ev["equity"]) == eq, f"{path}: equity = cash + market values")
                check(
                    val(ev["previous_equity"]) == prev_eq,
                    f"{path}: previous_equity must be the previous close equity (or starting cash)",
                )
                check(val(ev["period_return"]) == eq / prev_eq - 1, f"{path}: period_return")
                li = ev["ledger_identity"]
                check(val(li["equity_change"]) == eq - prev_eq, f"{path}: equity_change")
                check(val(li["dividends"]) == cur_flows["div"], f"{path}: ledger dividends")
                check(val(li["costs"]) == cur_flows["cost"], f"{path}: ledger costs")
                check(val(li["borrow"]) == borrow_amt, f"{path}: ledger borrow")
                check(
                    sum(val(x) for x in li["price_pnl_by_asset"].values()) == val(li["price_pnl"]),
                    f"{path}: price_pnl sum",
                )
                check(val(li["residual"]) == 0, f"{path}: residual node must be 0")
                check(
                    val(li["equity_change"])
                    == val(li["dividends"])
                    - val(li["costs"])
                    - val(li["borrow"])
                    + val(li["price_pnl"]),
                    f"{path}: ledger identity: dE != dividends - costs - borrow + price pnl",
                )
                prev_eq = eq
            else:
                check(
                    ev["equity"] is None
                    and ev["equity_missing_reason"] == "terminated"
                    and ev["status"] == "UNRESOLVED_TERMINAL",
                    f"{path}: unresolved status",
                )
                nxt = {}
                for a, u in unres.items():
                    for r in u["recs"]:
                        key = f"recovery_{float(r)}"
                        sc = ev["scenarios"][key]
                        mvu = u["shares"] * r * u["last"]
                        eq = cash + mv_tot + mvu
                        check(
                            val(sc["unresolved_position"][a]["market_value"]) == mvu,
                            f"{path}: {key} position value",
                        )
                        check(val(sc["equity"]) == eq, f"{path}: {key} equity")
                        pv = prev_scn.get(r, prev_eq)
                        check(val(sc["previous_equity"]) == pv, f"{path}: {key} previous equity")
                        check(
                            val(sc["period_return"]) == eq / pv - 1, f"{path}: {key} period return"
                        )
                        li = sc["ledger_identity"]
                        check(val(li["residual"]) == 0, f"{path}: {key} residual")
                        check(
                            val(li["equity_change"])
                            == val(li["dividends"])
                            - val(li["costs"])
                            - val(li["borrow"])
                            + val(li["price_pnl"]),
                            f"{path}: {key} ledger identity",
                        )
                        check(val(li["equity_change"]) == eq - pv, f"{path}: {key} equity change")
                        nxt[r] = eq
                prev_scn = nxt
        else:
            raise FixtureError(f"{path}: unknown event type {t}")
        check_extras(ev, path)
    # coverage of inputs
    check(
        seen_sessions == sdates, "every listed session must have exactly one close event, in order"
    )
    check(
        seen_div == {(d["asset"], d["ex_date"]) for d in ins["dividends"]},
        "every input dividend must produce a dividend event",
    )
    check(
        seen_split == {(d["asset"], d["effective_date"]) for d in ins["splits"]},
        "every input split must produce a split event",
    )
    check(
        seen_term == {(d["asset"], d["effective_date"]) for d in ins["terminal_events"]},
        "every input terminal event must produce an event",
    )
    exec_events = [e["session"] for e in events if e["type"] == "execution"]
    check(
        exec_events == [s for s in sdates if s in exec_session],
        "an execution event is required in every session that follows a decision date",
    )
    check_labels(doc)


def verify_rejected_doc(doc, counter):
    exp = doc["expected"]
    check(exp["outcome"] == "rejected", "outcome")
    check(
        isinstance(exp.get("error_code"), str) and exp["error_code"].isupper(),
        "rejection needs an upper-case error_code",
    )
    check(exp["events"] == [], "rejected run must emit no events")
    ins = doc["inputs"]
    check(doc.get("labels", []) == [], "a rejected run carries no result labels")
    if exp["error_code"] == "DOUBLE_COUNTED_DIVIDEND":
        bad = [a["id"] for a in ins["assets"] if a["price_basis"] != "raw"]
        divs = {d["asset"] for d in ins["dividends"]}
        check(
            bool(set(bad) & divs),
            "trap input must combine a non-raw price basis with an explicit dividend (same asset)",
        )
    elif exp["error_code"] == "TERMINATED_WITHOUT_EVENT":
        verify_terminated_trigger(doc)
    else:
        raise FixtureError(f"unknown error_code {exp['error_code']}")


def verify_terminated_trigger(doc):
    """C23: the stated trigger must really be a held/targeted terminated asset without an event."""
    ins, exp = doc["inputs"], doc["expected"]
    trig = exp["rejection_trigger"]
    a, sess, kind = trig["asset"], trig["session"], trig["kind"]
    check(kind in ("held", "targeted"), "rejection_trigger.kind must be held or targeted")
    sdates = [s["date"] for s in ins["sessions"]]
    quotes = {s["date"]: s["quotes"] for s in ins["sessions"]}
    check(sess in sdates, "trigger session not listed")
    q = quotes[sess][a]
    check(
        q["open"] is None and q["close"] is None and q.get("missing_reason") == "terminated",
        "trigger quote must be missing with reason terminated",
    )
    check(
        not [t for t in ins["terminal_events"] if t["asset"] == a and t["effective_date"] <= sess],
        "trigger asset must have no terminal_events entry with effective_date <= session",
    )
    check(a in exp["error_message_must_contain"], "error message must name the asset")
    decisions = {t["decision_date"]: t["weights"] for t in ins["targets"]}
    exec_of = {sdates[sdates.index(d) + 1]: d for d in decisions}
    if kind == "targeted":
        check(sess in exec_of, "targeted trigger session must be an execution session")
        check(
            decisions[exec_of[sess]].get(a, ZERO) != 0,
            "targeted trigger needs a non-zero target for the asset",
        )
    else:
        # held at the previous close: bought at an earlier execution session with a valid
        # open, never sold in between (fixture inputs are simple enough for this check)
        earlier = [
            e
            for e, d in exec_of.items()
            if e < sess and decisions[d].get(a, ZERO) != 0 and quotes[e][a]["open"] is not None
        ]
        check(bool(earlier), "held trigger needs an earlier filled non-zero target")
        check(
            not [o for o in ins["fill_overrides"] if o["asset"] == a and o["session"] in earlier],
            "held trigger: the earlier order must not be overridden to unfilled",
        )


def verify_file(path):
    with open(path) as f:
        doc = yaml.load(f, Loader=Loader)  # noqa: S506 - Loader subclasses SafeLoader
    counter = [0]
    check(doc["schema_version"] == 1, "schema_version")
    for k in ("scenario", "description", "guide_refs", "conventions_used", "inputs", "expected"):
        check(k in doc, f"missing top-level key {k}")
    check(doc["scenario"] == os.path.basename(path)[:-5], "scenario must equal the file name")
    check(
        len(doc["guide_refs"]) >= 1 and len(doc["conventions_used"]) >= 1,
        "refs/conventions must be non-empty",
    )
    check_dates(doc)
    walk_pairs(doc["expected"], "expected", counter)
    if doc["expected"]["outcome"] == "ok":
        verify_ok_doc(doc, counter)
    else:
        verify_rejected_doc(doc, counter)
    return counter[0]


# ============================================================ v1.3 additions (D69 segment tags)
# Everything below is new code. The functions above are unchanged; `verify_file` is re-bound at the
# end of this block so that the v1/v1.1/v1.2 fixtures still go through exactly the original checks
# and
# the files marked `conventions_version: "1.3-DRAFT"` get the additional segment checks.
FLAT_TAG = "FLAT_UNAVAILABLE"
LABEL_EXPOSURE = {  # D52: label -> (required gross, required net), checked at EVERY labelled target
    "FUNDED_RESEARCH_PORTFOLIO": (Fraction(1), Fraction(0)),
    "ECONOMIC_FACTOR_SPREAD": (Fraction(2), Fraction(0)),
}


def segment_violations(ins):
    """Independent oracle of the C25 validation rules. Returns [(error_code, decision_date), ...] in
    target order (within a target in the order tag, flat+label, flat+nonzero, exposure)."""
    out = []
    targets = ins["targets"]
    if not any("segment" in t for t in targets):
        return out  # unsegmented scenario: v1.2 rules apply, not this function's concern
    for t in targets:
        d = t["decision_date"]
        if "segment" not in t:
            out.append(("SEGMENT_TAG_MISSING", d))
            continue
        tag, w = t["segment"], list(t["weights"].values())
        gross, net = sum(abs(x) for x in w), sum(w)
        if tag == FLAT_TAG:
            if t.get("portfolio_label") is not None:
                out.append(("FLAT_SEGMENT_CARRIES_LABEL", d))
            elif any(x != 0 for x in w):
                out.append(("FLAT_SEGMENT_NONZERO_TARGET", d))
        elif tag in LABEL_EXPOSURE:
            if t.get("portfolio_label") not in (None, tag):
                out.append(("SEGMENT_LABEL_CONFLICT", d))
                continue
            rg, rn = LABEL_EXPOSURE[tag]
            if gross != rg or net != rn:
                out.append(("PORTFOLIO_LABEL_EXPOSURE_MISMATCH", d))
        else:
            out.append(("SEGMENT_TAG_UNKNOWN", d))
    if len({t["segment"] for t in targets if t.get("segment") in LABEL_EXPOSURE}) > 1:
        out.append(("SEGMENT_LABEL_MIXED", None))
    return out


def _verify_header_v13(doc, path):
    check(doc["schema_version"] == 1, "schema_version")
    for k in ("scenario", "description", "guide_refs", "conventions_used", "inputs", "expected"):
        check(k in doc, f"missing top-level key {k}")
    check(doc["scenario"] == os.path.basename(path)[:-5], "scenario must equal the file name")
    check(doc["conventions_version"] == "1.3-DRAFT", "conventions_version")
    check_dates(doc)
    counter = [0]
    walk_pairs(doc["expected"], "expected", counter)
    return counter[0]


def verify_segments_doc(doc):
    """Segment reporting (C24-C27): recompute the segment plan from the inputs and compare every
    close event's segment_series, the segment records and the continuity identity."""
    ins, exp = doc["inputs"], doc["expected"]
    check(segment_violations(ins) == [], f"segment rule violated: {segment_violations(ins)}")
    check(all("segment" in t for t in ins["targets"]), "segmented scenario: every target is tagged")
    check("portfolio_label" not in ins, "fixtures do not use the scenario-level label (U15)")
    prov = ins.get("borrow_data_provenance")
    sdates = [s["date"] for s in ins["sessions"]]
    targets = ins["targets"]
    exec_ti = {sdates[sdates.index(t["decision_date"]) + 1]: i for i, t in enumerate(targets)}
    seg_id, tags = [], []
    for t in targets:
        if not tags or tags[-1] != t["segment"]:
            tags.append(t["segment"])  # maximal runs of equal tags are ONE segment (C27)
        seg_id.append(len(tags))
    events = exp["events"]
    closes = {e["session"]: e for e in events if e["type"] == "close"}
    execs = {e["session"]: e for e in events if e["type"] == "execution"}
    prev_eq = val(events[0]["equity"])
    first_equity = prev_eq
    cur, seg, order, exp_obs, shares_at = None, {}, [], {}, {}
    for s in sdates:
        c = closes[s]
        path = f"segment_series[{s}]"
        e_close, borrow = val(c["equity"]), val(c["borrow_accrual"])
        shorts = any(val(p["shares"]) < 0 for p in c["positions"].values())
        owner_before, e_pre, costs = cur, None, ZERO
        if s in exec_ti:
            ti, ex = exec_ti[s], execs[s]
            tag, w = targets[ti]["segment"], targets[ti]["weights"]
            gross, net = sum(abs(x) for x in w.values()), sum(w.values())
            chk = ex["target_exposure_check"]
            check(ex["segment_tag_of_target"] == tag and chk["tag"] == tag, f"{path}: tag echo")
            check(
                val(chk["target_gross"]) == gross and val(chk["target_net"]) == net,
                f"{path}: target gross/net must be recomputed from the weights",
            )
            if tag == FLAT_TAG:
                check(chk["required_gross"] is None and gross == 0 and net == 0, f"{path}: flat")
            else:
                rg, rn = LABEL_EXPOSURE[tag]
                check(
                    chk["required_gross"] == rg and chk["required_net"] == rn,
                    f"{path}: D52 requirement echo",
                )
                check(gross == rg and net == rn, f"{path}: D52 strict check at every target")
            e_pre, costs = val(ex["pre_trade"]["equity"]), val(ex["costs"])
            sid = seg_id[ti]
            if sid not in seg:
                seg[sid] = {
                    "tag": tag,
                    "by": targets[ti]["decision_date"],
                    "at": s,
                    "start": e_pre,
                    "closes": [],
                    "costs": [],
                    "borrow": [],
                    "short": False,
                }
                order.append(sid)
            seg[sid]["costs"].append(costs)
            cur = sid
        if cur is None:
            check(
                c["segment_series"] is None and c["segment_series_reason"] == "pre_first_execution",
                f"{path}: before the first execution there is no segment",
            )
            check(e_close == prev_eq, f"{path}: cash-only account must not change equity")
            exp_obs[s] = None
            prev_eq = e_close
            continue
        seg[cur]["closes"].append(s)
        seg[cur]["borrow"].append(borrow)
        seg[cur]["short"] = seg[cur]["short"] or shorts
        shares_at[s] = {a: val(p["shares"]) for a, p in c["positions"].items()}
        obs, factor = [], Fraction(1)
        if e_pre is not None:
            if owner_before is None:
                u = c["unowned_pre_open_leg"]
                check(
                    u["reason"] == "pre_first_execution" and e_pre == prev_eq,
                    f"{path}: unowned leg",
                )
                check(val(u["return"]) == 0, f"{path}: unowned pre-open leg is a cash-only zero")
            else:
                obs.append(
                    {"sid": owner_before, "leg": "prior_close_to_open", "a": prev_eq, "b": e_pre}
                )
            obs.append(
                {
                    "sid": cur,
                    "leg": "open_to_close",
                    "a": e_pre,
                    "b": e_close,
                    "costs": costs,
                    "borrow": borrow,
                }
            )
        else:
            check(
                "unowned_pre_open_leg" not in c, f"{path}: unowned leg only at the first execution"
            )
            obs.append(
                {
                    "sid": cur,
                    "leg": "prior_close_to_close",
                    "a": prev_eq,
                    "b": e_close,
                    "costs": ZERO,
                    "borrow": borrow,
                }
            )
        for o_ in obs:
            factor *= o_["b"] / o_["a"]
        check(
            factor == 1 + val(c["period_return"]),
            f"{path}: the legs must chain to the session return of the continuous account",
        )
        exp_obs[s] = obs
        prev_eq = e_close
    # finalise segments
    final_equity = prev_eq
    for k, sid in enumerate(order):
        sg = seg[sid]
        sg["end"] = seg[order[k + 1]]["start"] if k + 1 < len(order) else final_equity
        sg["closed_at"] = seg[order[k + 1]]["at"] if k + 1 < len(order) else None
        lab = ([] if sg["tag"] == FLAT_TAG else [sg["tag"]]) + (
            ["cost_scenario"] if sg["short"] and prov is None else []
        )
        sg["labels"] = sorted(lab)
    # flat segments: cash only, no borrow, never labelled, exit costs only
    for sid in order:
        sg = seg[sid]
        if sg["tag"] != FLAT_TAG:
            continue
        check(not sg["short"] and sg["labels"] == [], f"flat segment {sid}: no short, no label")
        check(all(x == 0 for x in sg["borrow"]), f"flat segment {sid}: borrow must stop")
        for s in sg["closes"]:
            check(all(v == 0 for v in shares_at[s].values()), f"flat segment {sid}: holds {s}")
    # observations against the events
    for s in sdates:
        if exp_obs[s] is None:
            continue
        got = closes[s]["segment_series"]["observations"]
        want = exp_obs[s]
        check(len(got) == len(want), f"segment_series[{s}]: observation count")
        for g, w in zip(got, want, strict=True):
            sg = seg[w["sid"]]
            pth = f"segment_series[{s}].{w['leg']}"
            check(
                g["segment_id"] == w["sid"] and g["tag"] == sg["tag"] and g["leg"] == w["leg"],
                f"{pth}: owner/leg",
            )
            check(g["labels"] == sg["labels"], f"{pth}: labels {g['labels']} != {sg['labels']}")
            check(
                val(g["start_equity"]) == w["a"] and val(g["end_equity"]) == w["b"],
                f"{pth}: equities",
            )
            check(val(g["return"]) == w["b"] / w["a"] - 1, f"{pth}: return")
            check(
                val(g["cumulative_return_in_segment"]) == w["b"] / sg["start"] - 1,
                f"{pth}: cumulative return in segment",
            )
            if "costs" in w:
                check(
                    val(g["costs_charged_at_open"]) == w["costs"]
                    and val(g["borrow_accrued_at_close"]) == w["borrow"],
                    f"{pth}: costs/borrow of the leg",
                )
            if sg["tag"] == FLAT_TAG:
                if w["leg"] == "open_to_close" and sg["at"] == s:
                    check(
                        val(g["return"]) == -w["costs"] / w["a"],
                        f"{pth}: first flat observation = minus exit costs / pre-trade equity",
                    )
                else:
                    check(val(g["return"]) == 0, f"{pth}: later flat observations are zero")
    # segment records
    recs = exp["segments"]
    check(len(recs) == len(order), "segments: count")
    for r_, sid in zip(recs, order, strict=True):
        sg = seg[sid]
        p = f"segments[{sid}]"
        check(r_["segment_id"] == sid and r_["tag"] == sg["tag"], f"{p}: id/tag")
        check(r_["labels"] == sg["labels"], f"{p}: labels {r_['labels']} != {sg['labels']}")
        check(
            r_["opened_by_decision_date"] == sg["by"]
            and r_["opened_at_session_open"] == sg["at"]
            and r_["closed_at_open_of_session"] == sg["closed_at"]
            and r_["close_sessions"] == sg["closes"],
            f"{p}: boundaries (open of own execution session to open of the next one)",
        )
        check(
            val(r_["start_equity"]) == sg["start"] and val(r_["end_equity"]) == sg["end"],
            f"{p}: equity",
        )
        check(val(r_["return"]) == sg["end"] / sg["start"] - 1, f"{p}: return")
        check(val(r_["costs_total"]) == sum(sg["costs"], ZERO), f"{p}: costs_total")
        check(val(r_["borrow_total"]) == sum(sg["borrow"], ZERO), f"{p}: borrow_total")
        check(r_["short_held_at_a_close"] == sg["short"], f"{p}: short_held_at_a_close")
    chain = Fraction(1)
    for sid in order:
        chain *= seg[sid]["end"] / seg[sid]["start"]
    cont = exp["account_continuity"]
    check(
        val(cont["first_segment_start_equity"]) == first_equity
        and val(cont["final_equity"]) == final_equity
        and val(cont["account_return_from_equities"]) == final_equity / first_equity - 1
        and val(cont["account_return_from_segment_chain"]) == chain - 1
        and chain == final_equity / first_equity,
        "continuity: the chain of segment returns must equal the account return",
    )
    check(
        sum((c_ for sid in order for c_ in seg[sid]["costs"]), ZERO)
        == sum((val(e["costs"]) for e in events if e["type"] == "execution"), ZERO),
        "every execution cost belongs to exactly one segment",
    )


def verify_regression_doc(doc, path):
    """A scenario WITHOUT segment tags must reproduce the existing outputs exactly.

    Same inputs and expected values as the fixture it reuses, no segment machinery in the output."""
    base_path = os.path.join(os.path.dirname(os.path.abspath(path)), doc["regression_of"] + ".yaml")
    with open(base_path) as f:
        base = yaml.load(f, Loader=Loader)  # noqa: S506 - Loader subclasses SafeLoader
    check(
        doc["inputs"] == base["inputs"],
        "regression: inputs must be identical to the reused fixture",
    )
    check(
        doc["expected"] == base["expected"], "regression: expected must be identical (v1.x output)"
    )
    check(doc.get("labels", []) == base.get("labels", []), "regression: labels must be identical")
    check(
        not any("segment" in t or "portfolio_label" in t for t in doc["inputs"]["targets"]),
        "regression: no target may carry a segment tag",
    )
    check(segment_violations(doc["inputs"]) == [], "regression: v1.3 validation is not engaged")
    text = json_like(doc["expected"])
    check("segment" not in text, "regression: no segment keys in the v1.x output")


def json_like(obj):
    if isinstance(obj, dict):
        return " ".join(str(k) + " " + json_like(v) for k, v in obj.items())
    if isinstance(obj, list):
        return " ".join(json_like(v) for v in obj)
    return str(obj)


def verify_rejected_v13(doc, path):
    exp, ins = doc["expected"], doc["inputs"]
    check(exp["outcome"] == "rejected" and exp["events"] == [], "rejected run emits no event")
    check(exp.get("rejected_before_any_event") is True, "rejected_before_any_event")
    check(doc.get("labels", []) == [], "a rejected run carries no labels")
    code, trig = exp["error_code"], exp["rejection_trigger"]
    viol = segment_violations(ins)
    check(
        viol == [(code, trig["decision_date"])],
        f"exactly the stated violation must occur (found {viol}, stated {code})",
    )
    sdates = [s["date"] for s in ins["sessions"]]
    for t in ins["targets"]:
        check(
            sdates.index(t["decision_date"]) + 1 < len(sdates),
            "every decision date has a later session (the rejection is about the tags)",
        )
    t = next(x for x in ins["targets"] if x["decision_date"] == trig["decision_date"])
    check(trig["segment"] == t["segment"], "trigger segment echo")
    check(trig["decision_date"] in exp["error_message_must_contain"], "message must name the date")
    w = list(t["weights"].values())
    if code == "PORTFOLIO_LABEL_EXPOSURE_MISMATCH":
        rg, rn = LABEL_EXPOSURE[t["segment"]]
        check(val(trig["target_gross"]) == sum(abs(x) for x in w), "trigger gross")
        check(val(trig["target_net"]) == sum(w), "trigger net")
        check(trig["required_gross"] == rg and trig["required_net"] == rn, "trigger requirement")
        check(sum(w) != rn, "this fixture isolates the net != 0 violation")
        check(sum(abs(x) for x in w) == rg, "gross is correct, only net is wrong")
        earlier = [x for x in ins["targets"] if x["decision_date"] < trig["decision_date"]]
        check(
            any(x["segment"] == t["segment"] for x in earlier),
            "the violating target is a re-entry: an earlier target of the same label was valid",
        )
        check(
            any(x["segment"] == FLAT_TAG for x in earlier), "a flat segment precedes the violation"
        )
    elif code == "FLAT_SEGMENT_NONZERO_TARGET":
        check(t["segment"] == FLAT_TAG, "flat trigger")
        nz = sorted(a for a, x in t["weights"].items() if x != 0)
        check(trig["nonzero_assets"] == nz and nz != [], "trigger non-zero assets")
    elif code == "FLAT_SEGMENT_CARRIES_LABEL":
        check(t["segment"] == FLAT_TAG and all(x == 0 for x in w), "flat all-zero target")
        check(
            trig["carried_label"] == t["portfolio_label"] and t["portfolio_label"], "carried label"
        )
    else:
        raise FixtureError(f"unknown v1.3 error_code {code}")


_verify_file_v1 = verify_file


def verify_file(path):  # deliberate re-binding: v1.3 files get extra checks
    with open(path) as f:
        doc = yaml.load(f, Loader=Loader)  # noqa: S506 - Loader subclasses SafeLoader
    if doc.get("conventions_version") != "1.3-DRAFT":
        return _verify_file_v1(path)
    if doc["expected"]["outcome"] == "rejected":
        n = _verify_header_v13(doc, path)
        verify_rejected_v13(doc, path)
        return n
    n = _verify_file_v1(path)  # all v1.x structural checks, unchanged
    if "regression_of" in doc:
        verify_regression_doc(doc, path)
    else:
        verify_segments_doc(doc)
    return n


# ======================================================= v1.3 D72 additions (unfilled flat exit)
# New code only. A flat exit that does not fill is retried at the next session open: that retry
# execution has no decision date of its own, so for the unchanged v1 structural checks it is shown a
# VIEW of the document in which the retry is attached to a synthetic decision (same flat weights) at
# the previous listed session. The D72-specific rules are then checked on the real document.


def _retry_view(doc):
    import copy

    view = copy.deepcopy(doc)
    sdates = [s["date"] for s in view["inputs"]["sessions"]]
    real = {t["decision_date"] for t in view["inputs"]["targets"]}
    for ev in view["expected"]["events"]:
        if ev["type"] != "execution" or ev.get("execution_kind") != "retry":
            continue
        prev = sdates[sdates.index(ev["session"]) - 1]
        check(
            prev not in real,
            f"retry at {ev['session']}: a decision at {prev} would execute here (U26)",
        )
        orig = next(
            t for t in view["inputs"]["targets"] if t["decision_date"] == ev["decision_date"]
        )
        check(orig["segment"] == FLAT_TAG, "only a FLAT_UNAVAILABLE exit is retried")
        view["inputs"]["targets"].append(
            {"decision_date": prev, "segment": FLAT_TAG, "weights": dict(orig["weights"])}
        )
        ev["decision_date"], ev["decision_info_cutoff"] = prev, f"close of {prev}"
    view["inputs"]["targets"].sort(key=lambda t: t["decision_date"])
    return view


def verify_segments_d72(view, doc):
    """Segment reporting (C27) when a flat segment may hold a residual stale position (C28)."""
    ins, exp = view["inputs"], view["expected"]
    check(segment_violations(ins) == [], f"segment rule violated: {segment_violations(ins)}")
    check("portfolio_label" not in ins, "no scenario-level label in a segmented scenario")
    prov = ins.get("borrow_data_provenance")
    sdates = [s["date"] for s in ins["sessions"]]
    targets = ins["targets"]
    exec_ti = {sdates[sdates.index(t["decision_date"]) + 1]: i for i, t in enumerate(targets)}
    seg_id, tags = [], []
    for t in targets:
        if not tags or tags[-1] != t["segment"]:
            tags.append(t["segment"])
        seg_id.append(len(tags))
    events = exp["events"]
    closes = {e["session"]: e for e in events if e["type"] == "close"}
    execs = {e["session"]: e for e in events if e["type"] == "execution"}
    prev_eq = val(events[0]["equity"])
    first_equity = prev_eq
    cur, seg, order, exp_obs, held = None, {}, [], {}, {}
    prev_held = {a["id"]: ZERO for a in ins["assets"]}
    for s in sdates:
        c = closes[s]
        path = f"segment_series[{s}]"
        e_close, borrow = val(c["equity"]), val(c["borrow_accrual"])
        shares = {a: val(p["shares"]) for a, p in c["positions"].items()}
        owner_before, e_pre, costs = cur, None, ZERO
        if s in exec_ti:
            ti, ex = exec_ti[s], execs[s]
            tag, w = targets[ti]["segment"], targets[ti]["weights"]
            gross, net = sum(abs(x) for x in w.values()), sum(w.values())
            chk = ex["target_exposure_check"]
            check(ex["segment_tag_of_target"] == tag and chk["tag"] == tag, f"{path}: tag echo")
            check(
                val(chk["target_gross"]) == gross and val(chk["target_net"]) == net,
                f"{path}: gross/net",
            )
            if tag != FLAT_TAG:
                rg, rn = LABEL_EXPOSURE[tag]
                check(gross == rg and net == rn, f"{path}: D52 strict check at every target")
            e_pre, costs = val(ex["pre_trade"]["equity"]), val(ex["costs"])
            sid = seg_id[ti]
            if sid not in seg:
                seg[sid] = {
                    "tag": tag,
                    "by": targets[ti]["decision_date"],
                    "at": s,
                    "start": e_pre,
                    "closes": [],
                    "costs": [],
                    "borrow": [],
                    "short": False,
                    "resid": [],
                }
                order.append(sid)
            seg[sid]["costs"].append(costs)
            cur = sid
        if cur is None:
            check(c["segment_series"] is None, f"{path}: before the first execution")
            check(e_close == prev_eq, f"{path}: cash-only account must not change equity")
            exp_obs[s] = None
            prev_eq, prev_held = e_close, shares
            continue
        sg = seg[cur]
        shorts = any(v < 0 for v in shares.values())
        sg["closes"].append(s)
        sg["borrow"].append(borrow)
        sg["short"] = sg["short"] or shorts
        if sg["tag"] == FLAT_TAG and any(v != 0 for v in shares.values()):
            sg["resid"].append(s)
        held[s] = shares
        obs, factor = [], Fraction(1)
        if e_pre is not None:
            if owner_before is None:
                check(
                    e_pre == prev_eq and val(c["unowned_pre_open_leg"]["return"]) == 0,
                    f"{path}: unowned leg",
                )
            else:
                obs.append(
                    {"sid": owner_before, "leg": "prior_close_to_open", "a": prev_eq, "b": e_pre}
                )
            obs.append(
                {
                    "sid": cur,
                    "leg": "open_to_close",
                    "a": e_pre,
                    "b": e_close,
                    "costs": costs,
                    "borrow": borrow,
                }
            )
        else:
            obs.append(
                {
                    "sid": cur,
                    "leg": "prior_close_to_close",
                    "a": prev_eq,
                    "b": e_close,
                    "costs": ZERO,
                    "borrow": borrow,
                    "was_flat": all(v == 0 for v in prev_held.values())
                    and all(v == 0 for v in shares.values()),
                }
            )
        for o_ in obs:
            factor *= o_["b"] / o_["a"]
        check(
            factor == 1 + val(c["period_return"]), f"{path}: legs must chain to the session return"
        )
        exp_obs[s] = obs
        prev_eq, prev_held = e_close, shares
    final_equity = prev_eq
    for k, sid in enumerate(order):
        sg = seg[sid]
        sg["end"] = seg[order[k + 1]]["start"] if k + 1 < len(order) else final_equity
        sg["closed_at"] = seg[order[k + 1]]["at"] if k + 1 < len(order) else None
        lab = ([] if sg["tag"] == FLAT_TAG else [sg["tag"]]) + (
            ["cost_scenario"] if sg["short"] and prov is None else []
        )
        sg["labels"] = sorted(lab)
    for s in sdates:  # flat-period status at every close of a flat segment (D72)
        c = closes[s]
        sid = next((i for i in order if s in seg[i]["closes"]), None)
        if sid is None or seg[sid]["tag"] != FLAT_TAG:
            check(
                "flat_period_status" not in c, f"{s}: flat_period_status only inside a flat segment"
            )
            continue
        st = c["flat_period_status"]
        nz = {a: v for a, v in held[s].items() if v != 0}
        check(st["not_fully_flat"] == bool(nz), f"{s}: not_fully_flat marker")
        if not nz:
            check(st["residual_exposure"] is None, f"{s}: no residual exposure when fully flat")
            continue
        re_ = st["residual_exposure"]
        mvs = {a: val(c["positions"][a]["market_value"]) for a in nz}
        check(set(re_["positions"]) == set(nz), f"{s}: residual positions")
        for a in nz:
            pr, cp = re_["positions"][a], c["positions"][a]
            check(
                val(pr["shares"]) == nz[a] and pr["price_used"] == cp["price_used"],
                f"{s}: residual {a}",
            )
            check(
                pr["stale"] is cp["stale"] and val(pr["market_value"]) == mvs[a],
                f"{s}: residual {a} flags",
            )
        eq = val(c["equity"])
        check(val(re_["gross"]) == sum(abs(x) for x in mvs.values()), f"{s}: residual gross")
        check(val(re_["net"]) == sum(mvs.values()), f"{s}: residual net")
        check(
            val(re_["gross_over_equity"]) == val(re_["gross"]) / eq, f"{s}: residual gross / equity"
        )
        check(val(re_["net_over_equity"]) == val(re_["net"]) / eq, f"{s}: residual net / equity")
    for s in sdates:
        if exp_obs[s] is None:
            continue
        got, want = closes[s]["segment_series"]["observations"], exp_obs[s]
        check(len(got) == len(want), f"segment_series[{s}]: observation count")
        for g_, w_ in zip(got, want, strict=True):
            sg = seg[w_["sid"]]
            pth = f"segment_series[{s}].{w_['leg']}"
            check(
                g_["segment_id"] == w_["sid"] and g_["tag"] == sg["tag"] and g_["leg"] == w_["leg"],
                f"{pth}: owner/leg",
            )
            check(g_["labels"] == sg["labels"], f"{pth}: labels {g_['labels']} != {sg['labels']}")
            check(
                val(g_["start_equity"]) == w_["a"] and val(g_["end_equity"]) == w_["b"],
                f"{pth}: equities",
            )
            check(val(g_["return"]) == w_["b"] / w_["a"] - 1, f"{pth}: return")
            check(
                val(g_["cumulative_return_in_segment"]) == w_["b"] / sg["start"] - 1,
                f"{pth}: cumulative",
            )
            if "costs" in w_:
                check(
                    val(g_["costs_charged_at_open"]) == w_["costs"]
                    and val(g_["borrow_accrued_at_close"]) == w_["borrow"],
                    f"{pth}: costs/borrow",
                )
            if w_.get("was_flat"):
                check(
                    val(g_["return"]) == 0,
                    f"{pth}: a fully flat close-to-close observation is exactly 0",
                )
    recs = exp["segments"]
    check(len(recs) == len(order), "segments: count")
    for r_, sid in zip(recs, order, strict=True):
        sg = seg[sid]
        p = f"segments[{sid}]"
        check(
            r_["segment_id"] == sid and r_["tag"] == sg["tag"] and r_["labels"] == sg["labels"],
            f"{p}: id/tag/labels",
        )
        check(
            r_["opened_by_decision_date"] == sg["by"]
            and r_["opened_at_session_open"] == sg["at"]
            and r_["closed_at_open_of_session"] == sg["closed_at"]
            and r_["close_sessions"] == sg["closes"],
            f"{p}: boundaries",
        )
        check(
            val(r_["start_equity"]) == sg["start"] and val(r_["end_equity"]) == sg["end"],
            f"{p}: equity",
        )
        check(val(r_["return"]) == sg["end"] / sg["start"] - 1, f"{p}: return")
        check(val(r_["costs_total"]) == sum(sg["costs"], ZERO), f"{p}: costs_total")
        check(val(r_["borrow_total"]) == sum(sg["borrow"], ZERO), f"{p}: borrow_total")
        check(r_["short_held_at_a_close"] == sg["short"], f"{p}: short_held_at_a_close")
        if sg["tag"] == FLAT_TAG:
            check(r_["not_fully_flat"] == bool(sg["resid"]), f"{p}: not_fully_flat")
            check(r_["residual_exposure_closes"] == sg["resid"], f"{p}: residual_exposure_closes")
        else:
            check("not_fully_flat" not in r_, f"{p}: not_fully_flat only on flat segments")
    chain = Fraction(1)
    for sid in order:
        chain *= seg[sid]["end"] / seg[sid]["start"]
    cont = exp["account_continuity"]
    check(
        val(cont["account_return_from_segment_chain"]) == chain - 1
        and chain == final_equity / first_equity
        and val(cont["account_return_from_equities"]) == final_equity / first_equity - 1,
        "continuity",
    )
    return seg, order


def verify_unfilled_exit_doc(doc, path):
    """D72: blocked flat exit -> stale carry inside the flat period, not_fully_flat marker with the
    residual exposure, automatic retry at the next listed session open."""
    check(doc["schema_version"] == 1 and doc["conventions_version"] == "1.3-DRAFT", "header")
    check(doc["scenario"] == os.path.basename(path)[:-5], "scenario must equal the file name")
    check_dates(doc)
    counter = [0]
    walk_pairs(doc["expected"], "expected", counter)
    view = _retry_view(doc)
    verify_ok_doc(view, counter)  # all unchanged v1.x structural checks, incl. stale/blocked rows
    seg, order = verify_segments_d72(view, doc)
    ins, events = doc["inputs"], doc["expected"]["events"]
    sdates = [s["date"] for s in ins["sessions"]]
    execs = [e for e in events if e["type"] == "execution"]
    check(any(e["execution_kind"] == "retry" for e in execs), "fixture must contain a retry")
    for i, e in enumerate(execs):
        check(e["execution_kind"] in ("decision", "retry"), "execution_kind")
        nxt_session = (
            sdates[sdates.index(e["session"]) + 1]
            if sdates.index(e["session"]) + 1 < len(sdates)
            else None
        )
        blocked = sorted(
            a for a, o_ in e["orders"].items() if o_["fill_status"] in ("blocked", "unfilled")
        )
        if e["segment_tag_of_target"] == FLAT_TAG:
            fe = e["flat_exit"]
            check(
                fe["blocked_assets"] == blocked and fe["complete"] == (not blocked),
                f"{e['session']}: flat_exit",
            )
            check(fe["retry_at_next_session_open"] == bool(blocked), f"{e['session']}: retry flag")
            later = list(execs[i + 1 :])
            if blocked:
                check(
                    later
                    and later[0]["session"] == nxt_session
                    and later[0]["execution_kind"] == "retry",
                    f"{e['session']}: the exit must be retried at the NEXT listed session open",
                )
                r_ = later[0]
                check(
                    r_["retry_of_execution_session"] == e["session"]
                    and r_["decision_date"] == e["decision_date"],
                    "retry must carry the same flat decision (no new information)",
                )
                for a in blocked:
                    check(
                        e["orders"][a]["reason_code"] is not None
                        and e["orders"][a]["target_shares"] is None,
                        f"{e['session']}: blocked order {a} keeps its reason code and has no price",
                    )
                    check(
                        val(e["post_trade"]["positions"][a]["shares"])
                        == val(e["pre_trade"]["positions"][a]["shares"])
                        and val(e["orders"][a]["filled_shares_delta"]) == 0,
                        f"{e['session']}: blocked shares unchanged",
                    )
                    check(
                        e["pre_trade"]["positions"][a]["stale"] is True
                        and e["pre_trade"]["positions"][a]["price_source"]
                        == "last_valid_close_stale",
                        f"{e['session']}: carried at the last valid close, flagged stale",
                    )
                    check(e["orders"][a]["target_weight"] == 0, "flat target")
            elif i + 1 < len(execs):
                check(
                    execs[i + 1]["execution_kind"] == "decision", "no retry after a complete exit"
                )
        else:
            check(
                "flat_exit" not in e and e["execution_kind"] == "decision",
                "only flat targets are retried",
            )
    flat = [seg[i] for i in order if seg[i]["tag"] == FLAT_TAG]
    check(any(f["resid"] for f in flat), "the flat period must be not_fully_flat in this fixture")
    return counter[0]


_verify_file_v13 = verify_file


def verify_file(path):  # re-bound again: D72 documents (execution_kind) get the retry checks
    with open(path) as f:
        doc = yaml.load(f, Loader=Loader)  # noqa: S506 - Loader subclasses SafeLoader
    if (
        doc.get("conventions_version") == "1.3-DRAFT"
        and doc["expected"]["outcome"] == "ok"
        and any(e.get("execution_kind") for e in doc["expected"]["events"])
    ):
        return verify_unfilled_exit_doc(doc, path)
    return _verify_file_v13(path)


# ================================= U5 additions (same-day split and dividend; decision D112)
# New code only (appended; no existing check changes). Fixture 19 resolves U5: the split applies
# FIRST (share count x F, price / F) and the same-day dividend, which the vendor stores on the
# split-adjusted (post-split) basis (D45, D56), is paid per POST-SPLIT share on the post-split
# count. The v1 structural checks already derive that entitlement, because the split branch
# restates the prior-close count in `start_shares` when it applies the split; the functions below
# re-derive every number of such a day independently FROM THE INPUTS (prior close, ratio, amount
# per share, event-day close) and cross-check the fixture's own check blocks:
#   `split_dividend_same_day_checks` on the event-day close and one `holding_period_across_event_check`
# (the academic (P_end + sum D)/P_start - 1 over the period that spans the event, both bases).
# Trigger: at least one (asset, date) carrying BOTH a split and a dividend; no version key needed.


def u5_same_day_pairs(ins):
    """(asset, date) pairs that carry BOTH a split and a dividend."""
    div_keys = {(d["asset"], d["ex_date"]) for d in ins["dividends"]}
    split_keys = {(s["asset"], s["effective_date"]) for s in ins["splits"]}
    return sorted(div_keys & split_keys)


def _derivation_texts(obj):
    if isinstance(obj, dict):
        if "value" in obj and "derivation" in obj:
            yield obj["derivation"]
            return
        for v in obj.values():
            yield from _derivation_texts(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _derivation_texts(v)


def verify_u5_same_day(doc):
    """D112: independent re-derivation of a same-day split+dividend day (fixture 19)."""
    ins, exp = doc["inputs"], doc["expected"]
    pairs = u5_same_day_pairs(ins)
    check(pairs != [], "a U5 document needs a same-day split and dividend pair")
    sdates = [s["date"] for s in ins["sessions"]]
    quotes = {s["date"]: s["quotes"] for s in ins["sessions"]}
    ratio_of = {
        (s["asset"], s["effective_date"]): s["ratio_new_shares_per_old"] for s in ins["splits"]
    }
    amount_of = {(d["asset"], d["ex_date"]): d["amount_per_share"] for d in ins["dividends"]}
    events = exp["events"]
    closes = {e["session"]: e for e in events if e["type"] == "close"}
    for a, d in pairs:
        r, div = ratio_of[(a, d)], amount_of[(a, d)]
        i = sdates.index(d)
        check(i > 0, f"{a} {d}: a split+dividend day needs a prior listed session")
        p_pre = quotes[sdates[i - 1]][a]["close"]
        c_end = quotes[d][a]["close"]
        check(p_pre is not None and c_end is not None, f"{a} {d}: prior and event-day close exist")
        adj_start = p_pre / r  # D112: the prior close restated on the post-split basis
        tr_adjusted = (c_end + div) / adj_start - 1  # day formula, post-split basis
        tr_pre_units = (r * c_end + r * div) / p_pre - 1  # same return in pre-split units
        check(
            tr_adjusted == tr_pre_units,
            f"{a} {d}: the post-split basis and the pre-split units must give the same return",
        )
        session_events = [e for e in events if e.get("session") == d]
        split_ev = [e for e in session_events if e.get("subtype") == "split" and e.get("asset") == a]
        div_ev = [
            e for e in session_events if e.get("subtype") == "dividend" and e.get("asset") == a
        ]
        check(
            len(split_ev) == 1 and len(div_ev) == 1,
            f"{a} {d}: exactly one split event and one dividend event",
        )
        check(
            session_events.index(split_ev[0]) < session_events.index(div_ev[0]),
            f"{a} {d}: the split must apply FIRST (D112)",
        )
        sp, dv = split_ev[0], div_ev[0]
        check(
            val(sp["valuation_price_after"]) == adj_start,
            f"{a} {d}: the split reference price is the prior close / F",
        )
        n_pre = val(sp["shares_before"])
        check(val(sp["shares_after"]) == n_pre * r, f"{a} {d}: share count x F")
        n_post = val(dv["entitled_shares"])
        check(n_post == n_pre * r, f"{a} {d}: the dividend is entitled on the POST-SPLIT count")
        check(val(dv["cash_flow"]) == n_post * div, f"{a} {d}: cash flow = post-split count x D")
        # the fixture's own re-derivation of the day, cross-checked against the recomputed values
        blocks = {b["asset"]: b for b in closes[d].get("split_dividend_same_day_checks", [])}
        check(a in blocks, f"{a} {d}: the event-day close must carry the D112 check block")
        b = blocks[a]
        check(b["ratio_new_shares_per_old"] == r, f"{a} {d}: ratio echo")
        check(b["prior_close_pre_split"] == p_pre, f"{a} {d}: prior close echo")
        check(b["ex_date_close_post_split"] == c_end, f"{a} {d}: event-day close echo")
        check(b["dividend_per_share_post_split"] == div, f"{a} {d}: amount per share echo")
        check(val(b["prior_close_post_split"]) == adj_start, f"{a} {d}: post-split prior close")
        check(val(b["entitled_shares_post_split"]) == n_post, f"{a} {d}: post-split entitlement")
        check(val(b["dividend_cash"]) == n_post * div, f"{a} {d}: dividend cash")
        check(
            val(b["day_total_return_adjusted_basis"]) == tr_adjusted,
            f"{a} {d}: day total return on the post-split adjusted basis",
        )
        check(
            val(b["day_total_return_pre_split_units"]) == tr_pre_units,
            f"{a} {d}: the same day total return in pre-split units",
        )
        check(b["formulas_agree"] is True, f"{a} {d}: the two ways must agree")
    # the academic holding-period formula over the period that spans the event, recomputed from the
    # inputs for every declared asset: start price restated by every split in the period, dividends
    # ex in the period summed on the post-split basis (D56, D112)
    holders = [e for e in events if "holding_period_across_event_check" in e]
    check(len(holders) == 1, "exactly one holding_period_across_event_check block")
    hp = holders[0]["holding_period_across_event_check"]
    s0, s1 = hp["start_session"], hp["end_session"]
    check(
        s0 in sdates and s1 in sdates and sdates.index(s0) < sdates.index(s1),
        "the declared holding period must be an ordered pair of listed sessions",
    )
    spans_a_split = False
    for a, node in hp["returns"].items():
        p0, p1 = quotes[s0][a]["close"], quotes[s1][a]["close"]
        check(p0 is not None and p1 is not None, f"{a}: holding-period closes exist")
        factor = Fraction(1)
        for s in ins["splits"]:
            if s["asset"] == a and s0 < s["effective_date"] <= s1:
                factor *= s["ratio_new_shares_per_old"]
        divsum = sum(
            (
                d["amount_per_share"]
                for d in ins["dividends"]
                if d["asset"] == a and s0 < d["ex_date"] <= s1
            ),
            ZERO,
        )
        want = (p1 + divsum) / (p0 / factor) - 1
        check(
            val(node) == want,
            f"{a}: holding-period return (P_end + sum D)/P_start - 1 on the adjusted basis "
            f"({val(node)} != {want})",
        )
        spans_a_split = spans_a_split or factor != 1
    check(spans_a_split, "the declared holding period must span a split for this check to bind")
    texts = list(_derivation_texts(exp))
    check(any("D112" in t for t in texts), "the in-file derivations must cite the D112 authority")
    check(any("U5" in t for t in texts), "the in-file derivations must name the U5 resolution")


_verify_file_u5 = verify_file


def verify_file(path):  # re-bound: a same-day split+dividend document gets the U5 checks
    with open(path) as f:
        doc = yaml.load(f, Loader=Loader)  # noqa: S506 - Loader subclasses SafeLoader
    if doc["expected"]["outcome"] == "ok" and u5_same_day_pairs(doc["inputs"]):
        n = _verify_file_u5(path)  # every existing check first (structural + version-specific)
        verify_u5_same_day(doc)
        return n
    return _verify_file_u5(path)


def write(text):
    sys.stdout.write(text + "\n")


def main(argv):
    here = os.path.dirname(os.path.abspath(__file__))
    files = argv[1:] or sorted(glob.glob(os.path.join(here, "[0-9]*.yaml")))
    ok = True
    total = 0
    for p in files:
        try:
            n = verify_file(p)
            total += n
            write(f"PASS  {os.path.basename(p)}  ({n} derivations re-evaluated)")
        except FixtureError as e:
            ok = False
            write(f"FAIL  {os.path.basename(p)}: {e}")
        except Exception as e:  # malformed fixture
            ok = False
            write(f"ERROR {os.path.basename(p)}: {type(e).__name__}: {e}")
    write(f"{'ALL PASS' if ok else 'FAILURES'}: {len(files)} files, {total} derivations")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
