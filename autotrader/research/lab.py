"""The research lab: the research findings Claude reads every session, and sandboxed strategy tests.

  python -m autotrader.research.lab findings
  python -m autotrader.research.lab test-signal autotrader/research/sandbox/my_idea.py [--params '{"n": 20}']
  python -m autotrader.research.lab test-allocation autotrader/research/sandbox/my_alloc.py [--params '{}']
  python -m autotrader.research.lab log

Strategy files live in autotrader/research/sandbox/ and are checked before they
run (see check_source): only numpy, math and the project's indicator / pattern /
regime / core modules may be imported; no file, process or network access; no
eval/exec; no dunder attributes. Code is then executed with a reduced set of
builtins.

Every test is appended to sandbox/lab_log.jsonl. The pass bar is Bonferroni over
ALL tests ever run, so trying many ideas makes each one harder to pass: nothing
can be p-hacked quietly.

A signal file defines:   make(**params) -> fn(bars) -> Signals   (see autotrader/core.py)
An allocation file defines: weights(t, opens, closes, symbols, **params) -> (T, K) array
  of target weights decided at each day's close. Universes (--universe):
    all13  13 coins, daily, late 2021 onward, long only (weights clipped to 0..1, rows sum <= 1)
    long   BTC and ETH, daily, from August 2017 (includes the 2018 and 2022 bears). Negative weights =
           1x perp shorts, allowed only from the day Binance listed the perp (Sept 2019 for BTC), with
           real funding. Sum of |weights| <= 1.
Signal tests take --symbols (comma list, default all 13 coins).
"""

import argparse
import ast
import json
import math
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SANDBOX = os.path.join(HERE, "sandbox")
LOG = os.path.join(SANDBOX, "lab_log.jsonl")
N_NULL = 200
WARMUP_DAYS = 200      # allocation results and the buy-and-hold benchmark are both measured after this

ALLOWED_IMPORTS = {"numpy", "math", "autotrader.indicators", "autotrader.patterns", "autotrader.core",
                   "autotrader.regime", "autotrader.patterns.swings", "autotrader.patterns.candles",
                   "autotrader.patterns.chart"}
FORBIDDEN_NAMES = {"open", "exec", "eval", "compile", "__import__", "globals", "locals", "getattr", "setattr",
                   "delattr", "vars", "input", "breakpoint", "help", "memoryview", "exit", "quit", "dir", "type",
                   "object", "super", "classmethod", "staticmethod", "property"}
SAFE_BUILTINS = {k: __builtins__[k] if isinstance(__builtins__, dict) else getattr(__builtins__, k)
                 for k in ("abs", "all", "any", "bool", "dict", "enumerate", "float", "int", "len", "list", "max",
                           "min", "range", "reversed", "round", "set", "sorted", "sum", "tuple", "zip", "map",
                           "filter", "isinstance", "ValueError", "ZeroDivisionError", "print", "True", "False",
                           "None", "slice", "frozenset", "str", "divmod", "pow")}


# numpy (and the project modules) can reach files and the system through some attributes: these names are refused
FORBIDDEN_ATTRS = {
    "load", "loads", "save", "savez", "savez_compressed", "savetxt", "loadtxt", "genfromtxt", "fromfile", "tofile",
    "fromregex", "memmap", "DataSource", "lib", "ctypeslib", "ctypes", "f2py", "distutils", "testing", "os", "sys",
    "subprocess", "shutil", "pathlib", "io", "builtins", "importlib", "pickle", "dump", "dumps", "open", "compat",
    "system", "popen", "remove", "unlink", "rmdir", "environ", "getenv", "socket", "urllib", "http", "requests",
    "json", "tc", "skills", "data", "binance", "store", "show_config", "info", "source", "who"}


class LabError(ValueError):
    pass


def check_source(src):
    """Static safety check of a strategy file. Raises LabError with the reason."""
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        raise LabError(f"syntax error: {e}") from e
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name not in ALLOWED_IMPORTS:
                    raise LabError(f"import {a.name} is not allowed (allowed: {sorted(ALLOWED_IMPORTS)})")
        elif isinstance(node, ast.ImportFrom):
            mod = ("." * node.level) + (node.module or "")
            ok = not node.level and (mod in ALLOWED_IMPORTS or
                                     all(f"{mod}.{a.name}" in ALLOWED_IMPORTS for a in node.names))
            if not ok:
                raise LabError(f"from {mod} import {', '.join(a.name for a in node.names)} is not allowed")
            bad = [a.name for a in node.names if a.name in FORBIDDEN_ATTRS or a.name == "*"]
            if bad:
                raise LabError(f"from {mod} import {', '.join(bad)} is not allowed in the lab")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            raise LabError(f"use of {node.id} is not allowed")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise LabError(f"attribute {node.attr} is not allowed")
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRS:
            raise LabError(f"attribute .{node.attr} is not allowed in the lab (no file, process or network access)")
        elif isinstance(node, (ast.Global, ast.Nonlocal, ast.AsyncFunctionDef, ast.Await, ast.ClassDef)):
            raise LabError(f"{type(node).__name__} is not allowed")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and "__" in node.value:
            raise LabError("strings containing '__' are not allowed")
    return True


def load_module(path, want):
    real = os.path.realpath(path)
    if not real.startswith(os.path.realpath(SANDBOX) + os.sep) or not real.endswith(".py"):
        raise LabError("strategy files must be .py files inside autotrader/research/sandbox/")
    src = open(real).read()
    check_source(src)
    import importlib
    allowed = {m: importlib.import_module(m) for m in ALLOWED_IMPORTS}

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
        if fromlist and name not in allowed and all(f"{name}.{x}" in allowed for x in fromlist):
            return importlib.import_module(name)             # `from autotrader import indicators`: names checked above
        if name not in allowed:
            raise ImportError(f"{name} is not allowed")
        mod = allowed[name]
        if not fromlist and "." in name:
            return allowed[name.split(".")[0]] if name.split(".")[0] in allowed else __import__(name.split(".")[0])
        return mod
    builtins = dict(SAFE_BUILTINS, __import__=guarded_import, __build_class__=None)
    g = {"__builtins__": builtins, "__name__": "sandbox_strategy"}
    exec(compile(src, real, "exec"), g)  # noqa: S102  source checked above; builtins reduced
    if want not in g or not callable(g[want]):
        raise LabError(f"the file must define a function `{want}`")
    return g[want]


# ---------------------------------------------------------------- logging and the gate

def log_entries():
    if not os.path.exists(LOG):
        return []
    return [json.loads(x) for x in open(LOG).read().splitlines() if x.strip()]


def append_log(rec):
    os.makedirs(SANDBOX, exist_ok=True)
    with open(LOG, "a") as fh:
        fh.write(json.dumps(rec, default=float) + "\n")


def gate(p_value, extra_ok, n_tests):
    alpha = 0.05 / max(n_tests, 1)
    return {"alpha": alpha, "p_value": p_value, "passes": bool(p_value < alpha and extra_ok),
            "note": f"Bonferroni over all {n_tests} lab tests run so far (including this one)"}


# ---------------------------------------------------------------- tests

def long_panel():
    """BTC and ETH daily from 2017, plus where shorts were possible and the daily funding."""
    from ..core import resample
    from ..data import get_bars, get_funding
    syms = ["BTCUSDT", "ETHUSDT"]
    spot = {s: resample(get_bars(s, "1h", 1_500_000_000_000, None, "spot", refresh=False), "1d") for s in syms}
    common = sorted(set.intersection(*(set(spot[s].t.tolist()) for s in syms)))
    ix = {s: {t: i for i, t in enumerate(spot[s].t.tolist())} for s in syms}
    t = np.array(common)
    o = np.array([[spot[s].o[ix[s][d]] for s in syms] for d in common])
    c = np.array([[spot[s].c[ix[s][d]] for s in syms] for d in common])
    short_ok = np.zeros(c.shape, bool)
    fund = np.zeros(c.shape)
    for k, s in enumerate(syms):
        perp = get_bars(s, "1h", 1_500_000_000_000, None, "perp", refresh=False)
        short_ok[:, k] = t >= perp.t[0]
        ft, fr = get_funding(s, 1_500_000_000_000, None, refresh=False)
        day = ft // 86_400_000 * 86_400_000
        sums = {}
        for d_, r in zip(day.tolist(), fr.tolist()):
            sums[d_] = sums.get(d_, 0.0) + r
        fund[:, k] = [sums.get(int(d_), 0.0) for d_ in t]
    return t, o, c, syms, short_ok, fund


def test_signal(path, params, symbols=None):
    from ..backtest import Config, Costs, check_lookahead
    from ..backtest.portfolio import run_portfolio
    from .trend_study import SYMBOLS, _load, summarise  # noqa: N811

    make = load_module(path, "make")
    fn = make(**params)
    d = _load()
    if symbols:
        bad = [x for x in symbols if x not in SYMBOLS]
        if bad:
            raise LabError(f"unknown symbols {bad}; choose from {SYMBOLS}")
        SYMBOLS = list(symbols)  # noqa: N806
    btc, btc_lab = d["_btc_trend"]
    leak = check_lookahead(fn, d["BTCUSDT"]["spot"], checkpoints=15)
    if leak:
        raise LabError(f"look-ahead detected at bars {leak[:5]}: the strategy uses future data")
    out = {}
    rng = np.random.default_rng(13)
    for market in ("spot", "perp"):
        cfg = Config(market=market, risk_pct=0.01, max_leverage=1.0,
                     costs=Costs(fee_rate=0.0005 if market == "perp" else 0.001))
        sigs = {s: fn(d[s][market]) for s in SYMBOLS}
        data = {s: (d[s][market], sigs[s], d[s]["funding"] if market == "perp" else None) for s in SYMBOLS}
        real = summarise(run_portfolio(data, cfg), cfg, btc, btc_lab, ("lab", "-", "-", market, None))
        nulls = []
        for _ in range(N_NULL):                      # same signals, randomly shifted in time (same frequency/exits)
            sh = {}
            for s in SYMBOLS:
                k = int(rng.integers(1, len(sigs[s].side)))
                g = sigs[s]
                from ..core import Signals
                sh[s] = (d[s][market], Signals(np.roll(g.side, k), np.roll(g.stop_dist, k), np.roll(g.target_dist, k),
                                               np.roll(g.leverage, k), np.roll(g.max_hold, k), np.roll(g.trail, k)),
                         d[s]["funding"] if market == "perp" else None)
            nulls.append(summarise(run_portfolio(sh, cfg), cfg, btc, btc_lab, ("n", "-", "-", market, None))
                         ["return_pct"])
        nulls = np.array(nulls)
        p = float(((nulls >= real["return_pct"]).sum() + 1) / (len(nulls) + 1))
        out[market] = {k: real[k] for k in ("trades", "expectancy_r", "cagr_pct", "max_drawdown_pct",
                                             "return_pct", "holdout_12m_pct", "by_year_pct")}
        out[market].update(p_value_vs_shifted=p, null_median_return=float(np.median(nulls)))
    return out


def test_allocation(path, params, universe="all13"):
    from ..backtest.allocation import run_allocation, stats
    from .allocation_study import SYMBOLS, daily_panel, liquidate_last

    fn = load_module(path, "weights")
    if universe == "long":
        t, o, c, syms, short_ok, fund = long_panel()
        lo = -1.0
    else:
        t, o, c = daily_panel()
        syms, short_ok, fund, lo = list(SYMBOLS), None, None, 0.0

    def clean(w):
        w = np.nan_to_num(np.clip(np.asarray(w, float), lo, 1))
        g = np.abs(w).sum(axis=1, keepdims=True)
        return np.where(g > 1, w / np.maximum(g, 1e-12), w)

    w = np.asarray(fn(t, o.copy(), c.copy(), list(syms), **params), float)
    if w.shape != c.shape:
        raise LabError(f"weights must have shape {c.shape} (days x {syms}), got {w.shape}")
    w = clean(w)
    if short_ok is not None:
        w = np.where((w < 0) & ~short_ok, 0.0, w)        # no perp yet: a short is not possible, stay in cash
    for k in range(1, 30):                               # look-ahead check: weights[d] must not change if future is cut
        cut = int(len(t) * k / 30)
        w_cut = clean(fn(t[:cut], o[:cut].copy(), c[:cut].copy(), list(syms), **params))
        if short_ok is not None:
            w_cut = np.where((w_cut < 0) & ~short_ok[:cut], 0.0, w_cut)
        if not np.allclose(w_cut[-1], w[cut - 1], atol=1e-9):
            raise LabError(f"look-ahead detected: the weights for day {cut - 1} change when later data is removed")
    kw = {"short_ok": short_ok, "funding": fund} if short_ok is not None else {}
    W = WARMUP_DAYS
    res = run_allocation(o, c, liquidate_last(w), **kw)
    s = stats(res["equity"][W:])                        # same span as the benchmark: after the warm-up
    bh = np.zeros_like(w)
    bh[W:, 0] = 1.0                                     # buy and hold BTC from the same day
    b = stats(run_allocation(o, c, liquidate_last(bh), hold=True)["equity"][W:])
    rng = np.random.default_rng(17)
    nulls = []
    for _ in range(N_NULL):
        sh = np.roll(w, int(rng.integers(1, len(w))), axis=0)
        if short_ok is not None:
            sh = np.where((sh < 0) & ~short_ok, 0.0, sh)
        nulls.append(stats(run_allocation(o, c, liquidate_last(sh), **kw)["equity"][W:])["cagr_pct"])
    nulls = np.array(nulls)
    p = float(((nulls >= s["cagr_pct"]).sum() + 1) / (len(nulls) + 1))
    year = 365
    from datetime import datetime, timezone
    span = [datetime.fromtimestamp(x / 1000, timezone.utc).strftime("%Y-%m-%d") for x in (t[W], t[-1])]
    by_year = {}
    eq = res["equity"]
    for y in range(int(span[0][:4]), int(span[1][:4]) + 1):
        a_ = int(datetime(y, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
        z_ = int(datetime(y + 1, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
        m = np.flatnonzero((t >= a_) & (t < z_))
        if len(m) > 10:
            prev = eq[m[0] - 1] if m[0] > 0 else eq[0]
            by_year[str(y)] = round(100 * (eq[m[-1]] / prev - 1), 1)
    s["calmar"] = s["cagr_pct"] / abs(s["max_drawdown_pct"]) if s["max_drawdown_pct"] < 0 else 0.0
    b["calmar"] = b["cagr_pct"] / abs(b["max_drawdown_pct"]) if b["max_drawdown_pct"] < 0 else 0.0
    return {"universe": universe, "span": span, "symbols": syms, "trades": res["trades"], **s,
            "btc_buy_hold_calmar": b["calmar"], "btc_buy_hold_sharpe": b["sharpe"],
            "btc_buy_hold_cagr_pct": b["cagr_pct"], "btc_buy_hold_max_dd_pct": b["max_drawdown_pct"],
            "fees_paid": res["fees_paid"], "liquidations": res.get("liquidations", 0), "by_year_pct": by_year,
            "short_days_pct": float(100 * (w < 0).any(axis=1).mean()),
            "last_12m_pct": float(100 * (res["equity"][-1] / res["equity"][-1 - year] - 1)),
            "p_value_vs_shifted": p, "null_median_cagr": float(np.median(nulls))}


# ---------------------------------------------------------------- CLI

def findings():
    cards = os.path.join(os.path.dirname(HERE), "knowledge", "cards.json")
    doc = json.load(open(cards)) if os.path.exists(cards) else {}
    prior = [{k: e.get(k) for k in ("ts", "kind", "file", "params", "summary", "gate")} for e in log_entries()]
    return {"findings": doc.get("findings", []),
            "strategy_status": {k: v["status"] for k, v in doc.get("cards", {}).items()},
            "previous_lab_tests": prior[-30:], "total_lab_tests": len(prior)}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["findings", "test-signal", "test-allocation", "log", "check"])
    p.add_argument("file", nargs="?")
    p.add_argument("--params", default="{}")
    p.add_argument("--note", default="", help="one line: the hypothesis being tested")
    p.add_argument("--universe", choices=["all13", "long"], default="all13", help="allocation tests only")
    p.add_argument("--symbols", default="", help="signal tests only: comma list of coins (default all 13)")
    a = p.parse_args(argv)
    try:
        if a.cmd == "findings":
            print(json.dumps(findings(), indent=1, default=float))
            return 0
        if a.cmd == "log":
            for e in log_entries()[-50:]:
                print(json.dumps({k: e.get(k) for k in ("ts", "kind", "file", "params", "note", "summary", "gate")},
                                 default=float))
            return 0
        if not a.file:
            raise LabError("give the strategy file")
        params = json.loads(a.params)
        if a.cmd == "check":
            check_source(open(a.file).read())
            print("OK: the file passes the safety check")
            return 0
        t0 = time.time()
        if a.cmd == "test-signal":
            res = test_signal(a.file, params, [x.strip() for x in a.symbols.split(",") if x.strip()] or None)
        else:
            res = test_allocation(a.file, params, a.universe)
        n = len(log_entries()) + 1
        if a.cmd == "test-signal":
            best = min(res["spot"]["p_value_vs_shifted"], res["perp"]["p_value_vs_shifted"])
            ok = any(res[m]["return_pct"] > 0 and res[m]["expectancy_r"] > 0 and res[m]["holdout_12m_pct"] > 0
                     for m in ("spot", "perp"))
            g = gate(min(1.0, 2 * best), ok, n)              # two markets tried: count both
            summary = {m: {k: res[m][k] for k in ("trades", "expectancy_r", "return_pct", "max_drawdown_pct",
                                                  "p_value_vs_shifted")} for m in ("spot", "perp")}
        else:
            ok = res["cagr_pct"] > res["btc_buy_hold_cagr_pct"] and res["last_12m_pct"] > 0
            g = gate(res["p_value_vs_shifted"], ok, n)
            summary = {k: res[k] for k in ("universe", "span", "trades", "cagr_pct", "max_drawdown_pct", "calmar",
                                           "btc_buy_hold_cagr_pct", "btc_buy_hold_max_dd_pct", "p_value_vs_shifted")}
        rec = {"ts": time.time(), "kind": a.cmd, "file": os.path.relpath(a.file), "params": params, "note": a.note,
               "universe": a.universe if a.cmd == "test-allocation" else (a.symbols or "all13"),
               "summary": summary, "gate": g, "seconds": round(time.time() - t0, 1)}
        append_log(rec)
        print(json.dumps({"result": res, "gate": g}, indent=1, default=float))
        return 0
    except (LabError, json.JSONDecodeError, FileNotFoundError) as e:
        print(json.dumps({"error": str(e)}))
        return 2
    except Exception as e:  # noqa: BLE001  a crash inside the strategy is the strategy's problem
        print(json.dumps({"error": f"{type(e).__name__}: {e}"}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
