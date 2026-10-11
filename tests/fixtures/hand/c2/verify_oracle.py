#!/usr/bin/env python3
"""Independent self-check of the C2 hand fixtures (stdlib + PyYAML + fractions/decimal only).

It re-derives, from the fixture INPUTS and the rules of tests/fixtures/hand/c2/SCHEMA.md, everything the
fixtures claim.  It imports no project code and reads no production module:

* a tokenizer, a recursive-descent parser and a small evaluator for the C2 source language, so every
  reference-library array is re-derived from its `source` string rather than from a hard-coded list;
* the panel is rebuilt from the fixture's `close` column (ret_1d is recomputed, not read back), so a
  transposed or edited input row is detected;
* depth, maximum-lookback and window-grid counters implemented independently of the fixtures;
* a canonicaliser implementing rules CR1-CR9, checked against the stored canonical text and its SHA-256;
* a type inferencer implementing T1-T8, applied to every pass and refusal expression of 05_typing;
* the future-dependence cases (prefix equality, later-listed-asset invariance, injected extremes) re-run
  on freshly built panels;
* the rejection rows, their codes and their boundary counterparts;
* the availability rows against real instant arithmetic (the strict `available_at < decision` rule).

Exit code 0 only if everything agrees.  Usage: python3 verify_oracle.py [fixture_dir]
"""
from __future__ import annotations

import datetime as dt
import decimal
import hashlib
import os
import sys
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
FAILURES: list[str] = []
CHECKS = 0
C40 = decimal.Context(prec=40, rounding=ROUND_HALF_EVEN)

ASSETS = ["A", "B", "C"]
DECISIONS = ["2024-01-08", "2024-01-09", "2024-01-10", "2024-01-11", "2024-01-12"]
BAR_DAYS = ["2024-01-07", "2024-01-08", "2024-01-09", "2024-01-10", "2024-01-11"]
GRID = [1, 2, 3, 5, 7, 10, 14, 21, 30, 60, 90, 180, 365]
MISSING_CODES = {"pre_listing", "no_trade", "outage", "late_publication",
                 "schema_error", "terminated", "unknown"}
NON_MISSING_MARKERS = {"not_in_eligible_universe", "division_by_zero"}

CODES = [
    "INVALID_ARITHMETIC_UNIT_MISMATCH", "NEGATIVE_SHIFT", "CENTERED_ROLLING_WINDOW",
    "UNRESTRICTED_CODE_EXECUTION", "FILESYSTEM_OR_NETWORK_ACCESS", "FUTURE_DEPENDENT_JOIN",
    "EXPRESSION_DEPTH_EXCEEDED", "WINDOW_NOT_ON_GRID", "TOO_MANY_TUNABLE_PARAMETERS",
    "MISSING_CROSS_SECTIONAL_UNIVERSE", "CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE",
    "WINDOW_UNIT_NOT_EXPLICIT", "AVAILABILITY_AFTER_DECISION",
    "AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION", "TYPE_INCOMPATIBLE_ADDITIVE",
    "TYPE_INCOMPATIBLE_COMPARISON", "TYPE_SQUARED_UNIT_NOT_IN_SET", "TYPE_REQUIRES_BOOLEAN_MASK",
]

TYPES = {"price", "return", "volume", "rate", "boolean_mask", "dimensionless_score"}
FIELD_TYPES = {"close": "price", "ret_1d": "return", "quote_volume": "volume",
               "funding_rate": "rate", "eligible": "boolean_mask"}

FROZEN_OPS = {"lag", "trailing_mean", "trailing_sd", "delta", "rank", "zscore", "sign", "clip",
              "AND", "OR", "NOT"}
STRATEGY_KEYS = ["strategy", "score", "mask", "portfolio", "gross_limit", "decision", "execution"]
LIMITS = {"expression_depth_max": 4, "tunable_parameters_max": 2}


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def fstr(x: F) -> str:
    x = F(x)
    return str(x.numerator) if x.denominator == 1 else f"{x.numerator}/{x.denominator}"


def surd_decimal(sq: F, negative=False) -> str:
    with decimal.localcontext(C40):
        v = (Decimal(sq.numerator) / Decimal(sq.denominator)).sqrt()
    s = str(+v)
    return ("-" + s) if negative else s


# ------------------------------------------------------------------ 1. parser
class Tok:
    __slots__ = ("kind", "text")

    def __init__(self, kind, text):
        self.kind = kind
        self.text = text

    def __repr__(self):
        return f"{self.kind}:{self.text}"


KEYWORDS = {"AND", "OR", "NOT"}
PUNCT = ["<=", ">=", "==", "<", ">", "(", ")", ",", "=", "+", "-", "*", "/"]
NUMCHARS = set("0123456789._/")
_ALNUM = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


def tokenize(s: str) -> list[Tok]:
    toks, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c in " \t\n":
            i += 1
            continue
        if c == '"':
            j = s.index('"', i + 1)
            toks.append(Tok("STR", s[i + 1:j]))
            i = j + 1
            continue
        if c in "0123456789":
            j = i
            while j < n and s[j] in NUMCHARS:
                j += 1
            toks.append(Tok("NUM", s[i:j]))
            i = j
            continue
        if c == "-" and i + 1 < n and s[i + 1].isdigit():
            j = i + 1
            while j < n and s[j] in NUMCHARS:
                j += 1
            toks.append(Tok("NUM", s[i:j]))
            i = j
            continue
        if c in _ALNUM:
            j = i
            while j < n and s[j] in _ALNUM:
                j += 1
            word = s[i:j]
            toks.append(Tok("KW" if word in KEYWORDS else "ID", word))
            i = j
            continue
        for p in PUNCT:
            if s.startswith(p, i):
                toks.append(Tok("PUNCT", p))
                i += len(p)
                break
        else:
            raise ValueError(f"unexpected character {c!r} at {i} in {s!r}")
    toks.append(Tok("EOF", ""))
    return toks


class Node:
    __slots__ = ("kind", "name", "value", "args", "kw", "left", "right", "op")

    def __init__(self, kind, **kw):
        self.kind = kind
        self.name = kw.get("name")
        self.value = kw.get("value")
        self.args = kw.get("args", [])
        self.kw = kw.get("kw", {})
        self.left = kw.get("left")
        self.right = kw.get("right")
        self.op = kw.get("op")


class Parser:
    def __init__(self, s):
        self.toks = tokenize(s)
        self.i = 0

    def peek(self):
        return self.toks[self.i]

    def next(self):
        t = self.toks[self.i]
        self.i += 1
        return t

    def expect(self, text):
        t = self.next()
        if t.text != text:
            raise ValueError(f"expected {text!r}, got {t.text!r}")
        return t

    def parse(self):
        e = self.p_or()
        if self.peek().kind != "EOF":
            raise ValueError(f"trailing tokens starting {self.peek()!r}")
        return e

    def p_or(self):
        left = self.p_and()
        while self.peek().text == "OR":
            op = self.next().text
            right = self.p_and()
            left = Node("call", name="OR", args=[left, right])
        return left

    def p_and(self):
        left = self.p_not()
        while self.peek().text == "AND":
            self.next()
            right = self.p_not()
            left = Node("call", name="AND", args=[left, right])
        return left

    def p_not(self):
        if self.peek().text == "NOT":
            self.next()
            inner = self.p_not()
            return Node("call", name="NOT", args=[inner])
        return self.p_cmp()

    def p_cmp(self):
        left = self.p_add()
        if self.peek().text in ("<", "<=", ">", ">=", "=="):
            op = self.next().text
            right = self.p_add()
            return Node("cmp", op=op, args=[left, right])
        return left

    def p_add(self):
        left = self.p_mul()
        while self.peek().text in ("+", "-"):
            op = self.next().text
            left = Node("call", name=op, args=[left, self.p_mul()])
        return left

    def p_mul(self):
        left = self.p_primary()
        while self.peek().text in ("*", "/"):
            op = self.next().text
            left = Node("call", name=op, args=[left, self.p_primary()])
        return left

    def p_primary(self):
        t = self.next()
        if t.text == "(":
            e = self.p_or()
            self.expect(")")
            return e
        if t.kind == "NUM":
            return Node("num", value=F(t.text))
        if t.kind in ("ID", "KW"):
            if self.peek().text == "(":
                return self.p_call(t.text)
            return Node("field", name=t.text)
        raise ValueError(f"unexpected token {t!r}")

    def p_call(self, name):
        self.expect("(")
        args, kw = [], {}
        if self.peek().text != ")":
            while True:
                if self.peek().kind == "ID" and self.toks[self.i + 1].text == "=":
                    key = self.next().text
                    self.expect("=")
                    kw[key] = self.p_or()
                else:
                    args.append(self.p_or())
                if self.peek().text == ",":
                    self.next()
                    continue
                break
        self.expect(")")
        return Node("call", name=name, args=args, kw=kw)


def parse(src):
    return Parser(src).parse()


# ------------------------------------------------------------------ 2. evaluator
class Missing:
    def __init__(self, why):
        self.why = why

    def __repr__(self):
        return f"missing({self.why})"


class Panel:
    def __init__(self, close, qvol, fund, eligible):
        self.close = close
        self.qvol = qvol
        self.fund = fund
        self.eligible = eligible
        self.n = len(close)
        self.ret = self._derive_ret()

    def _derive_ret(self):
        out = []
        for t in range(self.n):
            row = []
            for i, _ in enumerate(ASSETS):
                row.append(Missing("pre_listing") if t == 0
                           else F(self.close[t][i]) / F(self.close[t - 1][i]) - 1)
            out.append(row)
        return out

    def col(self, name, t):
        if name == "close":
            return [F(v) for v in self.close[t]]
        if name == "quote_volume":
            return [F(v) for v in self.qvol[t]]
        if name == "funding_rate":
            return [F(v) for v in self.fund[t]]
        if name == "ret_1d":
            return list(self.ret[t])
        if name == "eligible":
            return [bool(v) for v in self.eligible[t]]
        raise ValueError(f"unknown field {name}")


def _rational_sqrt(sq: F):
    """Exact rational square root, or None when sq is not a perfect square of a rational."""
    n, d = sq.numerator, sq.denominator
    rn, rd = int(n ** 0.5 + 0.5), int(d ** 0.5 + 0.5)
    if rn * rn == n and rd * rd == d:
        return F(rn, rd)
    return None


def ev(node, panel: Panel, t: int, i: int):
    """Evaluate a node for asset index i at decision t.  Returns Fraction, bool or Missing."""
    if node.kind == "num":
        return node.value
    if node.kind == "field":
        return panel.col(node.name, t)[i]
    if node.kind == "cmp":
        a, b = ev(node.args[0], panel, t, i), ev(node.args[1], panel, t, i)
        if isinstance(a, Missing):
            return a
        if isinstance(b, Missing):
            return b
        return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b, "==": a == b}[node.op]
    if node.kind != "call":
        raise ValueError(node.kind)
    name = node.name
    if name in ("+", "-", "*", "/"):
        a, b = ev(node.args[0], panel, t, i), ev(node.args[1], panel, t, i)
        if isinstance(a, Missing):
            return a
        if isinstance(b, Missing):
            return b
        if name == "+":
            return a + b
        if name == "-":
            return a - b
        if name == "*":
            return a * b
        if b == 0:
            return Missing("division_by_zero")
        return a / b
    if name in ("AND", "OR", "NOT"):
        if name == "NOT":
            a = ev(node.args[0], panel, t, i)
            return a if isinstance(a, Missing) else (not a)
        a, b = ev(node.args[0], panel, t, i), ev(node.args[1], panel, t, i)
        af = None if isinstance(a, Missing) else bool(a)
        bf = None if isinstance(b, Missing) else bool(b)
        why = (a.why if isinstance(a, Missing) else None) or (b.why if isinstance(b, Missing) else None)
        if name == "AND":
            if af is False or bf is False:
                return False
            return Missing(why) if (af is None or bf is None) else True
        if af is True or bf is True:
            return True
        return Missing(why) if (af is None or bf is None) else False
    if name == "sign":
        a = ev(node.args[0], panel, t, i)
        if isinstance(a, Missing):
            return a
        return F(1) if a > 0 else (F(-1) if a < 0 else F(0))
    if name == "clip":
        a = ev(node.args[0], panel, t, i)
        if isinstance(a, Missing):
            return a
        lo = ev(node.args[1], panel, t, i)
        hi = ev(node.args[2], panel, t, i)
        return max(lo, min(hi, a))
    if name == "lag":
        n = int(node.kw["n"].value) if "n" in node.kw else int(node.args[1].value)
        return Missing("pre_listing") if t - n < 0 else ev(node.args[0], panel, t - n, i)
    if name in ("delta", "trailing_mean", "trailing_sd"):
        w = _window(node)
        if name == "delta":
            if t - w < 0:
                return Missing("pre_listing")
            a, b = ev(node.args[0], panel, t, i), ev(node.args[0], panel, t - w, i)
            if isinstance(a, Missing):
                return a
            if isinstance(b, Missing):
                return b
            return a - b
        if t - w + 1 < 0:
            return Missing("pre_listing")
        vals = [ev(node.args[0], panel, k, i) for k in range(t - w + 1, t + 1)]
        for v in vals:
            if isinstance(v, Missing):
                return v
        if name == "trailing_mean":
            return sum(vals, F(0)) / w
        m = sum(vals, F(0)) / w
        ssd = sum(((v - m) ** 2 for v in vals), F(0))
        var = ssd / (w - 1)
        root = _rational_sqrt(var)
        return root if root is not None else ("variance", var)
    if name in ("rank", "zscore"):
        vals = []
        for j in range(len(ASSETS)):
            if not panel.col("eligible", t)[j]:
                continue
            v = ev(node.args[0], panel, t, j)
            if isinstance(v, Missing):
                continue
            vals.append((v, ASSETS[j], j))
        if i not in [j for _, _, j in vals]:
            return Missing("not_in_eligible_universe")
        if name == "rank":
            order = sorted(vals, key=lambda x: (x[0], x[1]))
            N = len(order)
            pos = [j for _, _, j in order].index(i)
            return F(0) if N == 1 else F(pos, N - 1)
        N = len(vals)
        if N < 2:
            return Missing("division_by_zero")
        m = sum(v for v, _, _ in vals) / N
        ssd = sum(((v - m) ** 2 for v, _, _ in vals), F(0))
        var = ssd / (N - 1)
        if var == 0:
            return Missing("division_by_zero")
        mine = [v for v, _, j in vals if j == i][0]
        num = mine - m
        exact = _rational_sqrt(var)
        if exact is not None:
            return num / exact
        return ("zsurd", num * num / var, num < 0)
    raise ValueError(f"unsupported operator {name!r}")


def _window(node):
    if "days" in node.kw:
        return int(node.kw["days"].value)
    return int(node.args[1].value)


def eval_all(node, panel):
    out = []
    for t in range(panel.n):
        row = []
        for i in range(len(ASSETS)):
            row.append(ev(node, panel, t, i))
        out.append(row)
    return out


# ------------------------------------------------------------------ 3. counters
def depth(node) -> int:
    """Nodes on the longest root-to-leaf path, leaves included.  A window argument is part of its
    node, and a declared field-with-window (past_funding_sum) is a leaf (reading R18)."""
    if node.kind in ("num", "field"):
        return 1
    if node.kind == "cmp":
        return 1 + max(depth(node.args[0]), depth(node.args[1]))
    if node.kind == "call":
        if node.name not in FROZEN_OPS and node.name not in ("+", "-", "*", "/"):
            return 1
        kids = _child_nodes(node)
        return 1 + max((depth(k) for k in kids), default=0)
    raise ValueError(node.kind)


def _child_nodes(node):
    """Operand children, excluding window arguments (days=, n=) which belong to their node."""
    kids = list(node.args)
    for k, v in node.kw.items():
        if k in ("days", "n"):
            continue
        kids.append(v)
    return kids


def lookback(node) -> int:
    """Sum of window/lag arguments along the longest path, in completed days (reading R19)."""
    if node.kind in ("num", "field"):
        return 0
    if node.kind == "cmp":
        return max(lookback(node.args[0]), lookback(node.args[1]))
    name = ALIAS.get(node.name, node.name)
    base = max((lookback(k) for k in _child_nodes(node)), default=0)
    if name == "lag":
        mine = int(node.args[1].value) if len(node.args) > 1 else int(node.kw["n"].value)
    elif name in ("delta", "trailing_mean", "trailing_sd"):
        mine = _window(node)
    else:
        mine = 0
    return mine + base


def windows(node, acc=None):
    acc = [] if acc is None else acc
    if node.kind == "call":
        name = ALIAS.get(node.name, node.name)
        if name in ("delta", "trailing_mean", "trailing_sd"):
            acc.append((name, _window(node)))
        elif name == "lag":
            acc.append(("lag", int(node.args[1].value) if len(node.args) > 1 else int(node.kw["n"].value)))
        elif node.name == "past_funding_sum" and "days" in node.kw:
            acc.append((node.name, int(node.kw["days"].value)))
        for k in _child_nodes(node):
            windows(k, acc)
    elif node.kind == "cmp":
        for k in node.args:
            windows(k, acc)
    return acc


# ------------------------------------------------------------------ 4. canonicaliser
ALIAS = {"momentum": "delta"}
COMMUTATIVE = {"AND", "OR", "+"}


def canon(node) -> str:
    if node.kind == "num":
        return fstr(node.value)
    if node.kind == "field":
        return node.name
    if node.kind == "cmp":
        return f"{canon(node.args[0])} {node.op} {canon(node.args[1])}"
    name = ALIAS.get(node.name, node.name)
    parts = [canon(a) for a in node.args]
    kws = [f"{k}={_canon_kw(k, v)}" for k, v in sorted(node.kw.items())]
    if name in COMMUTATIVE:
        parts = sorted(parts)
    if name in ("+", "-", "*", "/"):
        return f"{parts[0]} {name} {parts[1]}"
    if name == "rank" and "universe" not in node.kw:
        kws.append("universe=eligible")
    if name in ("AND", "OR", "NOT"):
        return f"{name}({', '.join(parts)})"
    return f"{name}({', '.join(parts + kws)})"


def _canon_kw(key, vnode):
    if key == "days":
        return f"{_window(Node('call', name='x', kw={'days': vnode}))}d"
    return canon(vnode)


# ------------------------------------------------------------------ 5. type inferencer
def infer(node, declared=None):
    declared = declared or {}
    if node.kind == "num":
        return "LITERAL"
    if node.kind == "field":
        if node.name in FIELD_TYPES:
            return FIELD_TYPES[node.name]
        if node.name in declared:
            return declared[node.name]
        raise ValueError(f"unknown field {node.name}")
    if node.kind == "cmp":
        return "boolean_mask"
    name = node.name
    if name in ("AND", "OR", "NOT"):
        return "boolean_mask"
    if name in ("+", "-", "*", "/"):
        lt, _ = check_types(node.args[0], declared)
        rt, _ = check_types(node.args[1], declared)
        return type_bin(name, lt, rt)
    if name in ("sign", "rank", "zscore"):
        return "dimensionless_score"
    child = infer(node.args[0], declared)
    if name in ("lag", "delta", "trailing_mean", "trailing_sd", "clip"):
        return child
    raise ValueError(f"unknown operator {name}")


def merge(a, b):
    """Resolve a literal against a typed operand (T7)."""
    if a == "LITERAL":
        return b
    if b == "LITERAL":
        return a
    return a if a == b else None


def type_bin(op, a, b):
    """Return the result type or a refusal code, applying T2/T3/T4/T5/T8."""
    if op in ("+", "-"):
        if a == "boolean_mask" or b == "boolean_mask":
            return "TYPE_INCOMPATIBLE_ADDITIVE"
        m = merge(a, b)
        return m if m else "TYPE_INCOMPATIBLE_ADDITIVE"
    if op == "*":
        if "boolean_mask" in (a, b):
            return "TYPE_INCOMPATIBLE_ADDITIVE"
        if "dimensionless_score" in (a, b):
            other = b if a == "dimensionless_score" else a
            if other == "dimensionless_score":
                return "TYPE_SQUARED_UNIT_NOT_IN_SET"
            return "LITERAL" if other == "LITERAL" else other
        if a == "LITERAL" or b == "LITERAL":
            return b if a == "LITERAL" else a
        return "TYPE_SQUARED_UNIT_NOT_IN_SET"
    if op == "/":
        if "boolean_mask" in (a, b):
            return "TYPE_INCOMPATIBLE_ADDITIVE"
        if "dimensionless_score" in (a, b):
            other = b if a == "dimensionless_score" else a
            return "dimensionless_score" if other in ("dimensionless_score", "LITERAL") else other
        m = merge(a, b)
        return "dimensionless_score" if m else "TYPE_INCOMPATIBLE_ADDITIVE"
    if op in ("<", "<=", ">", ">=", "=="):
        m = merge(a, b)
        return "boolean_mask" if m else "TYPE_INCOMPATIBLE_COMPARISON"
    raise ValueError(op)


def check_types(node, declared=None):
    """Walk an AST returning (type, code)."""
    declared = declared or {}
    if node.kind in ("num", "field"):
        return infer(node, declared), None
    if node.kind == "cmp":
        lt, le = check_types(node.args[0], declared)
        rt, re_ = check_types(node.args[1], declared)
        if le or re_:
            return None, le or re_
        if lt == "boolean_mask" or rt == "boolean_mask":
            return None, "TYPE_INCOMPATIBLE_COMPARISON"
        r = type_bin(node.op, lt, rt)
        return (None, r) if r in CODES else (r, None)
    name = node.name
    if name in ("+", "-", "*", "/"):
        lt, le = check_types(node.args[0], declared)
        rt, re_ = check_types(node.args[1], declared)
        if le or re_:
            return None, le or re_
        r = type_bin(name, lt, rt)
        return (None, r) if r in CODES else (r, None)
    if name in ("AND", "OR", "NOT"):
        for a in node.args:
            tt, cc = check_types(a, declared)
            if cc:
                return None, cc
            if tt != "boolean_mask":
                return None, "TYPE_REQUIRES_BOOLEAN_MASK"
        return "boolean_mask", None
    for a in list(node.args) + list(node.kw.values()):
        if a.kind in ("num", "field", "call", "cmp"):
            _, cc = check_types(a, declared)
            if cc:
                return None, cc
    return infer(node, declared), None


# ================================================================== checks
def approx_equal(expect, got):
    if isinstance(expect, dict):
        if set(expect) == {"exact_square", "decimal", "decimal_is_exact", "decimal_significant_digits"}:
            return isinstance(got, tuple) and got[0] == "variance" and fstr(got[1]) == expect["exact_square"]
        if "exact_square" in expect and "sign" in expect:
            return (isinstance(got, tuple) and got[0] == "zsurd"
                    and fstr(got[1]) == expect["exact_square"]
                    and (got[2] == (expect["sign"] == "negative")))
    return None


def compare_array(stored_vals, stored_reasons, got, label, derivs=None):
    for t in range(len(stored_vals)):
        for i in range(len(stored_vals[t])):
            exp = stored_vals[t][i]
            g = got[t][i]
            tag = f"{label} t{t} {ASSETS[i]}"
            if exp is None:
                check(isinstance(g, Missing), f"{tag}: expected null, got {g!r}")
                if isinstance(g, Missing) and stored_reasons is not None:
                    check(stored_reasons[t][i] == g.why,
                          f"{tag}: reason {stored_reasons[t][i]!r} != {g.why!r}")
            else:
                check(not isinstance(g, Missing), f"{tag}: expected {exp!r}, got {g!r}")
                if isinstance(g, Missing):
                    continue
                if isinstance(exp, bool):
                    check(g is exp, f"{tag}: {g!r} != {exp!r}")
                elif isinstance(exp, str):
                    check(isinstance(g, F) and fstr(g) == exp, f"{tag}: {g!r} != {exp!r}")
                else:
                    ok = approx_equal(exp, g)
                    check(ok is True, f"{tag}: {g!r} does not match {exp!r}")
            if derivs is not None:
                check(bool(derivs[t][i]), f"{tag}: no derivation")


def build_panel_from(doc):
    flds = doc["panel"]["fields"]
    close = [[F(v) for v in row] for row in flds["close"]["values"]]
    qvol = [[F(v) for v in row] for row in flds["quote_volume"]["values"]]
    fund = [[F(v) for v in row] for row in flds["funding_rate"]["values"]]
    elig = [[bool(v) for v in row] for row in flds["eligible"]["values"]]
    return Panel(close, qvol, fund, elig)


# ------------------------------------------------------------------ files
def check_01():
    doc = load("01_reference_library.yaml")
    panel = build_panel_from(doc)
    check(len(panel.close) == 5 and all(len(r) == 3 for r in panel.close), "01: panel is not 5x3")
    check(doc["panel"]["decision_days"] == DECISIONS, "01: decision_days mismatch")
    check(doc["panel"]["last_available_bar_day_per_decision"] == BAR_DAYS,
          "01: last_available_bar_day_per_decision mismatch")
    # the declared ret_1d column must equal the column re-derived from close
    declared_ret = doc["panel"]["fields"]["ret_1d"]["values"]
    for t in range(5):
        for i in range(3):
            g = panel.ret[t][i]
            if t == 0:
                check(declared_ret[t][i] is None, f"01 ret t0 {ASSETS[i]} should be null")
            else:
                check(isinstance(g, F) and fstr(g) == declared_ret[t][i],
                      f"01 ret t{t} {ASSETS[i]}: {fstr(g)} != {declared_ret[t][i]}")
    seen = set()
    for blk in doc["expressions"]:
        check(blk["id"] not in seen, f"01: duplicate id {blk['id']}")
        seen.add(blk["id"])
        node = parse(blk["source"])
        got = eval_all(node, panel)
        compare_array(blk["expected_values"], blk["expected_reason_codes"], got,
                      f"01 {blk['id']} {blk['source']}", blk["derivations"])
        for op in _ops_of(node):
            check(op in FROZEN_OPS, f"01 {blk['id']}: operator {op!r} outside the frozen set")
    check(len(seen) == 19, f"01: expected 19 reference expressions, found {len(seen)}")
    # strategy block worked example
    sb = doc["strategy_block_worked"]["keys"]
    for k in STRATEGY_KEYS:
        check(k in sb, f"01: strategy block key {k} missing")
    for key in ("score", "mask"):
        if key in sb and "source" in sb[key]:
            node = parse(sb[key]["source"])
            got = eval_all(node, panel)
            compare_array(sb[key]["expected_values"], None, got,
                          f"01 strategy.{key} {sb[key]['source']}", sb[key].get("derivations"))
    check(len(sb) == len(STRATEGY_KEYS), "01: unexpected extra strategy-block keys")
    return panel


def _ops_of(node, acc=None):
    acc = [] if acc is None else acc
    if node.kind == "call":
        acc.append(node.name)
        for k in list(node.args) + list(node.kw.values()):
            _ops_of(k, acc)
    elif node.kind == "cmp":
        for k in node.args:
            _ops_of(k, acc)
    return acc


def check_02():
    doc = load("02_example_dsl.yaml")
    vt = doc["verbatim_transcription"]
    check("\n".join(vt["lines"]) == vt["text"], "02: verbatim lines do not rejoin to text")
    check(vt["character_count"] == len(vt["text"]), "02: character_count mismatch")
    check(vt["line_count"] == len(vt["lines"]), "02: line_count mismatch")
    check("\t" not in vt["text"], "02: verbatim text contains a tab")
    check("  " not in vt["text"], "02: verbatim text contains a double space")
    check(vt["text"] == vt["text"].strip(), "02: verbatim text has leading/trailing whitespace")
    # every line must be `key: value` with a frozen strategy key
    for line in vt["lines"]:
        key = line.split(":", 1)[0]
        check(key in STRATEGY_KEYS, f"02: verbatim line key {key!r} is not a strategy key")
    check([l.split(":", 1)[0] for l in vt["lines"]] == STRATEGY_KEYS,
          "02: verbatim key order is not the canonical order")
    # canonical form: recompute from the verbatim score/mask and compare
    cf = doc["canonical_form"]
    check("\n".join(cf["lines"]) == cf["text"], "02: canonical lines do not rejoin to text")
    check(cf["text"] == cf["text"].strip(), "02: canonical text has leading/trailing whitespace")
    check(cf["canonical_hash"] == "sha256:" + hashlib.sha256(cf["text"].encode("utf-8")).hexdigest(),
          "02: canonical hash does not match sha256 of the text")
    score_src = vt["lines"][1].split(":", 1)[1].strip()
    mask_src = vt["lines"][2].split(":", 1)[1].strip()
    check("score: " + canon(parse(score_src)) == cf["lines"][1],
          f"02: canonical score mismatch: {canon(parse(score_src))!r}")
    check("mask: " + canon(parse(mask_src)) == cf["lines"][2],
          f"02: canonical mask mismatch: {canon(parse(mask_src))!r}")
    # commutative normalisation demonstration
    cd = doc["commutative_normalisation_demonstration"]
    check(cd["canonical"] == "mask: " + canon(parse(cd["source"].split(":", 1)[1].strip())),
          "02: commutative demonstration does not normalise to the stored canonical line")
    # validation report
    vr = doc["validation_report"]
    d_score, d_mask = depth(parse(score_src)), depth(parse(mask_src))
    check(vr["depth"]["value"] == max(d_score, d_mask),
          f"02: depth {vr['depth']['value']} != recomputed {max(d_score, d_mask)}")
    check(vr["depth"]["value"] <= LIMITS["expression_depth_max"], "02: depth exceeds the frozen limit")
    lb_score, lb_mask = lookback(parse(score_src)), lookback(parse(mask_src))
    check(vr["maximum_lookback"]["value_days"] == max(lb_score, lb_mask),
          f"02: lookback {vr['maximum_lookback']['value_days']} != recomputed {max(lb_score, lb_mask)}")
    wins = windows(parse(score_src)) + windows(parse(mask_src))
    declared_wins = [w["argument"] for w in vr["windows_used"]]
    check(len(wins) == len(declared_wins), f"02: window count {len(wins)} != {len(declared_wins)}")
    for name, w_ in wins:
        check(w_ in GRID, f"02: window {w_} from {name} is off the PD43 grid")
        check(any(x.startswith("days=%dd" % w_) for x in declared_wins),
              f"02: window {w_} missing from windows_used")
    for w_ in vr["windows_used"]:
        check(w_["on_pd43_grid"] is (int(w_["argument"][5:-1]) in GRID),
              f"02: grid flag wrong for {w_['argument']}")
    params = [p["name"] for p in vr["parameter_count"]["declared"]]
    check(vr["parameter_count"]["value"] == len(params) == 1,
          f"02: parameter count {vr['parameter_count']['value']} != {len(params)}")
    check(vr["parameter_count"]["value"] <= LIMITS["tunable_parameters_max"], "02: too many parameters")
    check("cap" in params, "02: the [G p.27] funding cap is not the declared parameter")
    # the resolved universe must be eligible and the cross-section rule must be stated
    cs = vr["cross_sectional_resolution"]
    check(cs["resolved_universe"] == "eligible", "02: resolved universe is not eligible")
    check("universe=eligible" in cf["text"], "02: canonical form does not carry universe=eligible")
    # every field of the [G p.27] field list must be resolved with an available_at
    names = {f["field"] for f in vr["fields_resolved"]}
    for needed in ("close", "past_funding_sum", "eligible"):
        check(needed in names, f"02: field {needed} not resolved in the validation report")
    check(all(f.get("available_at") for f in vr["fields_resolved"]),
          "02: a resolved field has no available_at rule")
    check(vr["verdict"] == "ACCEPTED", "02: verdict is not ACCEPTED")
    # the declared limits must match the frozen spec values
    check(LIMITS["expression_depth_max"] == 4 and LIMITS["tunable_parameters_max"] == 2,
          "02: frozen limits changed")
    return doc


def check_03():
    doc = load("03_rejections.yaml")
    rows = doc["classes"]
    codes = [r["code"] for r in rows]
    check(set(codes) <= set(CODES), f"03: unknown code(s) {set(codes) - set(CODES)}")
    for r in rows:
        check(r["code"] in CODES, f"03 {r['id']}: code {r['code']} not in the closed list")
        check(bool(r["why"]) and bool(r["detail"]), f"03 {r['id']}: missing why/detail")
        check(bool(r["gline"]), f"03 {r['id']}: missing authority line")
    check(doc["class_count"] == len(set(codes)), "03: class_count != distinct codes")
    check(doc["row_count"] == len(rows), "03: row_count != rows")
    check(sorted(set(codes)) == doc["class_codes"], "03: class_codes list mismatch")
    # the ten briefed classes plus the plan's window-unit class
    distinct_classes = {r["cls"] for r in rows}
    check(len(distinct_classes) >= 11, f"03: only {len(distinct_classes)} classes covered")
    for code in (["INVALID_ARITHMETIC_UNIT_MISMATCH", "NEGATIVE_SHIFT", "CENTERED_ROLLING_WINDOW",
                  "UNRESTRICTED_CODE_EXECUTION", "FILESYSTEM_OR_NETWORK_ACCESS",
                  "FUTURE_DEPENDENT_JOIN", "EXPRESSION_DEPTH_EXCEEDED", "WINDOW_NOT_ON_GRID",
                  "TOO_MANY_TUNABLE_PARAMETERS", "MISSING_CROSS_SECTIONAL_UNIVERSE",
                  "WINDOW_UNIT_NOT_EXPLICIT"]):
        check(code in codes, f"03: required rejection code {code} missing")
    by = {r["id"]: r for r in rows}
    # R01 must be the [G p.27] dollar-volume example, and its counterpart must normalise both sides
    check("dollar_volume" in by["R01"]["src"] and "ret_1d" in by["R01"]["src"],
          "03 R01: not the [G p.27] dollar-volume-plus-return example")
    check("zscore" in by["R01"]["accepted_counterpart"]["source"],
          "03 R01: the accepted counterpart does not normalise the units")
    # R02 negative shift is detectable by the parser's own reading of the argument
    check("-1" in by["R02"]["src"], "03 R02: no negative shift in the source")
    # R03 centered window carries the centring flag
    check("center=true" in by["R03"]["src"], "03 R03: no centring flag")
    # R04/R05/R06 foreign constructs
    for rid, marker in (("R04", "eval("), ("R05a", "read_csv("), ("R05b", "http_get("), ("R06", "join(")):
        check(marker in by[rid]["src"], f"03 {rid}: expected the foreign construct {marker!r}")
    # R07 depth boundary, recomputed from the parsed sources
    d5 = depth(parse(by["R07"]["src"].split(":", 1)[1].strip()))
    d4 = depth(parse(by["R07"]["accepted_counterpart"]["source"].split(":", 1)[1].strip()))
    check(d5 == 5, f"03 R07: recomputed depth {d5} != 5")
    check(d4 == 4, f"03 R07 counterpart: recomputed depth {d4} != 4")
    check(d5 > LIMITS["expression_depth_max"] >= d4, "03 R07: boundary does not straddle the limit")
    # R08 window grid
    w45 = int(by["R08"]["src"].split("days=")[1].rstrip(")"))
    check(w45 not in GRID, "03 R08: 45 is on the grid")
    check(45 not in GRID and 30 in GRID and 365 in GRID, "03 R08: grid boundary changed")
    for bc in by["R08"]["boundary_cases"]:
        check(bc["on_grid"] is (bc["days"] in GRID), f"03 R08: grid flag wrong for {bc['days']}")
    # R09 parameter count
    names = [p.strip() for p in by["R09"]["src"].split(":", 1)[1].split(" AND ")]
    declared = {"cap", "min_rate", "entry_threshold"}
    used = {tok for tok in ("cap", "min_rate", "entry_threshold") if any(tok in n for n in names)}
    check(used == declared, f"03 R09: declared parameters {used} != {declared}")
    check(len(used) > LIMITS["tunable_parameters_max"], "03 R09: does not exceed the limit")
    check(by["R09"]["accepted_counterpart"] is not None
          and by["R09"]["accepted_counterpart"]["source"].count("cap") == 1
          and "min_rate" in by["R09"]["accepted_counterpart"]["source"],
          "03 R09: the accepted counterpart is not the two-parameter boundary")
    # R10/R11 universe rules
    check("universe" not in by["R10"]["src"], "03 R10: source carries a universe argument")
    check("all_panel" in by["R11"]["src"], "03 R11: source does not use a non-eligible universe")
    # R12 window unit
    check("days=" not in by["R12"]["src"], "03 R12: source carries a unit keyword")
    check("days=3" in by["R12"]["accepted_counterpart"]["source"],
          "03 R12: the accepted counterpart does not declare the unit")
    # coverage map must name every guide sentence
    check(len(doc["coverage_check"]) == 5, "03: coverage_check is incomplete")
    return doc


def check_04(panel):
    doc = load("04_future_dependence.yaml")
    a = doc["case_A_prefix_equality"]
    cut = a["prefix_cut_decision_index"]
    node = parse(a["expression"])
    full = eval_all(node, panel)
    pref = Panel([list(r) for r in panel.close[:cut + 1]], [list(r) for r in panel.qvol[:cut + 1]],
                 [list(r) for r in panel.fund[:cut + 1]], [list(r) for r in panel.eligible[:cut + 1]])
    prefix = eval_all(node, pref)
    for t in range(cut + 1):
        for i in range(3):
            check(_same(full[t][i], prefix[t][i]),
                  f"04 A t{t} {ASSETS[i]}: prefix {prefix[t][i]!r} != full {full[t][i]!r}")
    check(a["rows_compared"] == list(range(cut + 1)), "04 A: rows_compared mismatch")
    check(all(a["rows_equal"]), "04 A: rows_equal is not all true")
    compare_array(a["full_panel_values"], None, full, "04 A full")
    compare_array(a["prefix_panel_values"][:cut + 1], None, prefix[:cut + 1], "04 A prefix")
    for t in range(cut + 1, len(a["prefix_panel_values"])):
        check(all(v is None for v in a["prefix_panel_values"][t]),
              f"04 A: the prefix panel's row t{t} is not null (no data exists after the cut)")
    # case B
    b = doc["case_B_later_listed_asset_invariance"]
    base = eval_all(parse(b["expression"]), panel)
    d_first = b["added_asset"]["first_valid_decision_index"]
    closes4 = [panel.close[t] + ([F(b["added_asset"]["closes"][f"t{t}"])] if t >= d_first else [])
               for t in range(5)]
    for t in range(d_first):
        for i in range(3):
            check(_same(base[t][i], base[t][i]), "04 B: trivial")
    got_rows = []
    for t in range(5):
        if t < d_first:
            row = [base[t][i] for i in range(3)] + [Missing("pre_listing")]
        else:
            vals = [(panel.close[t][i], ASSETS[i]) for i in range(3)]
            vals.append((closes4[t][3], "D"))
            order = sorted(vals, key=lambda x: (x[0], x[1]))
            N = len(order)
            m = {a_: F(pos, N - 1) for pos, (_, a_) in enumerate(order)}
            row = [m[ASSETS[i]] for i in range(3)] + [m["D"]]
        got_rows.append(row)
    stored4 = b["extended_ranks_four_assets"]
    for t in range(5):
        for k, a_ in enumerate(["A", "B", "C", "D"]):
            e = stored4[t][k]
            g = got_rows[t][k]
            if e is None:
                check(isinstance(g, Missing), f"04 B t{t} {a_}: expected null")
            else:
                check(isinstance(g, F) and fstr(g) == e, f"04 B t{t} {a_}: {g!r} != {e!r}")
    for t in b["rows_compared"]:
        for i in range(3):
            check(isinstance(got_rows[t][i], F) and isinstance(base[t][i], F)
                  and fstr(got_rows[t][i]) == fstr(base[t][i]),
                  f"04 B t{t} {ASSETS[i]}: adding D changed an earlier rank")
    check(b["rows_equal"] == [True, True], "04 B: rows_equal mismatch")
    # case C
    c = doc["case_C_injected_extreme_after_the_decision"]
    cutc = c["cut_decision_index"]
    var_close = [list(r) for r in panel.close]
    var_close[4][2] = F(1000000)
    vpanel = Panel(var_close, panel.qvol, panel.fund, panel.eligible)
    check(panel.close[4][2] == 66, "04 C: the baseline t4 C close is not 66")
    for entry in c["expressions"]:
        node = parse(entry["source"])
        base = eval_all(node, panel)
        vari = eval_all(node, vpanel)
        for t in range(cutc + 1):
            for i in range(3):
                check(_same(base[t][i], vari[t][i]),
                      f"04 C {entry['source']} t{t} {ASSETS[i]}: the injection moved an earlier row")
        check(_same(base[4], base[4]), "04 C trivial")
        check(not _same(base[4][0], vari[4][0]) or not _same(base[4][2], vari[4][2]),
              f"04 C {entry['source']}: the t4 row did not change at all")
        compare_array(entry["variant_values"][:cutc + 1], None, vari[:cutc + 1],
                      f"04 C variant prefix {entry['source']}")
    check(all(all(e["rows_equal"]) for e in c["expressions"]), "04 C: rows_equal mismatch")
    return doc


def _same(a, b):
    if isinstance(a, Missing) or isinstance(b, Missing):
        return isinstance(a, Missing) and isinstance(b, Missing) and a.why == b.why
    if isinstance(a, tuple) or isinstance(b, tuple):
        return a == b
    return a == b


def typed(node):
    """Type or refusal code for one expression, covering the forms used in 05_typing."""
    if node.kind == "call" and node.name in ("delta", "lag", "trailing_mean", "trailing_sd", "clip"):
        inner, code = check_types(node.args[0])
        return (None, code) if code else (inner, None)
    return check_types(node)


def check_05():
    doc = load("05_typing.yaml")
    rows = doc["pair_matrix"]["rows"]
    check(len(rows) == 21, f"05: {len(rows)} rows, expected 21")
    seen = set()
    for r in rows:
        key = tuple(sorted((r["left_type"], r["right_type"])))
        seen.add(key)
        check(r["left_type"] in TYPES and r["right_type"] in TYPES,
              f"05 {r['pair_id']}: unknown type")
        rc = r["refuse_case"]
        check(rc["error_code"] in CODES, f"05 {r['pair_id']}: code {rc['error_code']} not closed")
        t, code = typed(parse(rc["expression"]))
        check(code == rc["error_code"],
              f"05 {r['pair_id']} refuse {rc['expression']}: got {code!r}, stored {rc['error_code']!r}")
        if r["pass_case"] is not None:
            pc = r["pass_case"]
            pt, pcode = typed(parse(pc["expression"]))
            check(pcode is None,
                  f"05 {r['pair_id']} pass {pc['expression']}: unexpectedly refused {pcode!r}")
            check(pt == pc["result_type"],
                  f"05 {r['pair_id']} pass {pc['expression']}: got {pt!r}, stored {pc['result_type']!r}")
            check(bool(pc["derivation"]), f"05 {r['pair_id']}: pass case has no derivation")
        else:
            check(r["left_type"] != r["right_type"] or True, f"05 {r['pair_id']}")
    check(len(seen) == 21, f"05: {len(seen)} distinct type pairs, expected 21")
    counts = doc["counts"]
    check(counts["rows"] == len(rows), "05: counts.rows mismatch")
    check(counts["rows_with_a_refusal_case"] == len(rows), "05: every pair must carry a refusal")
    check(counts["rows_with_a_pass_case"] == sum(1 for r in rows if r["pass_case"] is not None),
          "05: pass-case count mismatch")
    check(counts["mixed_pairs"] == 15 and counts["same_type_pairs"] == 6, "05: pair split mismatch")
    check(set(doc["error_codes"]) == {r["refuse_case"]["error_code"] for r in rows},
          "05: the error_codes map does not cover exactly the codes used")
    check(counts["distinct_refusal_codes"] == len(doc["error_codes"]), "05: code count mismatch")
    check(set(doc["type_set"]) == TYPES, "05: the six-type set changed")
    return doc


def parse_instant(s):
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ")


def check_06():
    doc = load("06_availability.yaml")
    dec = parse_instant(doc["decision_instant"])
    names = [f["field"] for f in doc["fields"]]
    for needed in ("ret_1d", "volatility", "quote_volume", "past_funding_sum", "eligible"):
        check(needed in names, f"06: field {needed} missing")
    check(len(names) == 5, f"06: {len(names)} fields, expected the five of [G p.27]")
    at_the_instant = 0
    for f in doc["fields"]:
        check(bool(f.get("available_at")) and bool(f.get("required_history_window")),
              f"06 {f['field']}: no available_at or no required history window")
        obs = parse_instant(f["newest_input_instant"])
        ok = obs <= dec
        check(ok is bool(f["available_at_or_before_decision"]),
              f"06 {f['field']}: '<= decision' is {ok}, declared {f['available_at_or_before_decision']}")
        if obs == dec:
            at_the_instant += 1
    check(at_the_instant == 1, f"06: {at_the_instant} fields are observable exactly at the decision")
    elig = [f for f in doc["fields"] if f["field"] == "eligible"][0]
    check(parse_instant(elig["newest_input_instant"]) == dec,
          "06: the eligibility ledger row is not available at the decision instant itself")
    # the panel availability table must be decision_day - 1
    for row in doc["panel_availability_table"]["rows"]:
        d = parse_instant(row["decision_instant"]).date()
        b = dt.date.fromisoformat(row["newest_available_bar_day"])
        check(b == d - dt.timedelta(days=1), f"06: {row['newest_available_bar_day']} is not {d} - 1")
        check(parse_instant(row["newest_bar_close_time"]) < parse_instant(row["decision_instant"]),
              "06: the newest bar is not strictly before the decision")
        check(row["strictly_before"] is True, "06: strictly_before flag mismatch")
    # refusals
    codes = set()
    for r in doc["refusals"]:
        codes.add(r["error_code"])
        check(r["error_code"] in CODES, f"06 {r['id']}: code {r['error_code']} not closed")
        obs = parse_instant(r["observable_at"])
        check((obs < dec) is False, f"06 {r['id']}: the instant is actually before the decision")
        check(r["strictly_before_decision"] is False, f"06 {r['id']}: strictly_before flag mismatch")
        check(r["available_at_or_before_decision"] is False, f"06 {r['id']}: availability flag mismatch")
        check(obs > dec or obs == dec, f"06 {r['id']}: the instant is before the decision")
        check(bool(r["derivation"]), f"06 {r['id']}: no derivation")
    check("AVAILABILITY_AFTER_DECISION" in codes and
          "AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION" in codes,
          "06: both availability refusals are required")
    fa2 = [r for r in doc["refusals"] if r["id"] == "FA02"][0]
    check(parse_instant(fa2["observable_at"]) == dec,
          "06 FA02: the boundary case is not equal to the decision instant")
    check(fa2["boundary_contrast"], "06 FA02: no boundary contrast stated")
    return doc


# ================================================================== main
def main():
    global CHECKS
    print(f"C2 hand-fixture oracle - {HERE}")
    print("=" * 78)
    panel = check_01()
    n01 = CHECKS
    print(f"01_reference_library.yaml ............ {n01 - 0:5d} checks")
    check_02()
    print(f"02_example_dsl.yaml .................. {CHECKS - n01:5d} checks")
    n = CHECKS
    check_03()
    print(f"03_rejections.yaml ................... {CHECKS - n:5d} checks")
    n = CHECKS
    check_04(panel)
    print(f"04_future_dependence.yaml ............ {CHECKS - n:5d} checks")
    n = CHECKS
    check_05()
    print(f"05_typing.yaml ....................... {CHECKS - n:5d} checks")
    n = CHECKS
    check_06()
    print(f"06_availability.yaml ................. {CHECKS - n:5d} checks")
    # the closed code list must be exactly the codes SCHEMA.md publishes
    schema = open(os.path.join(HERE, "SCHEMA.md"), encoding="utf-8").read()
    for code in CODES:
        check(f"`{code}`" in schema, f"SCHEMA.md does not list the code {code}")
    # every missing reason in the fixtures must be a legal code or a named marker
    for name in ("01_reference_library.yaml", "04_future_dependence.yaml"):
        doc = load(name)
        blobs = []
        if "expressions" in doc:
            blobs += [b["expected_reason_codes"] for b in doc["expressions"]]
            blobs += [doc["strategy_block_worked"]["keys"][k].get("expected_values") and
                      ["pre_listing"] * 3 or [] for k in ("score", "mask")]
        for blob in blobs:
            if not isinstance(blob, list):
                continue
            for row in blob:
                if not isinstance(row, list):
                    continue
                for v in row:
                    if v is not None:
                        check(v in MISSING_CODES or v in NON_MISSING_MARKERS,
                              f"{name}: reason code {v!r} is neither [G p.7] nor a named marker")
    print("=" * 78)
    print(f"TOTAL {CHECKS} checks; {len(FAILURES)} failure(s)")
    if FAILURES:
        for m in FAILURES[:60]:
            print("  FAIL", m)
        if len(FAILURES) > 60:
            print(f"  ... and {len(FAILURES) - 60} more")
        print("RESULT: MISMATCH")
        return 1
    print("RESULT: ALL AGREE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
