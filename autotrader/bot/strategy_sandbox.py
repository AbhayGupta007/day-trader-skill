"""Runs one of Claude's strategy files in a separate, restricted Python process (never inside the dashboard).

  python -I -B strategy_sandbox.py check    STRATEGY.py
  python -I -B strategy_sandbox.py backtest STRATEGY.py DATA.json
  python -I -B strategy_sandbox.py live     STRATEGY.py DATA.json

Prints one JSON line. DATA.json: {"coins": {"BTCUSDT": {"t": [...], "o": [...], "h", "l", "c", "v"}}}.

The strategy file is checked before it runs:
  - imports only from math, statistics, numpy and autotrader.indicators
  - no names or attributes starting with "_" (no reaching into Python internals), no numpy file functions
  - only a small set of safe builtins (no open, eval, exec, getattr, ...)
and the process runs with a CPU-time and memory limit and may not write files.

A strategy file defines:
  NAME, DESCRIPTION            text
  TIMEFRAME                    "1m" | "5m" | "15m" | "1h" | "4h" | "1d"
  COINS                        list of USDT perpetuals, e.g. ["BTCUSDT", "ETHUSDT"]
  MAX_HOLD_BARS                time limit per trade, in bars
  LOOKBACK                     bars of history it needs (optional, default 300, at most 1500); live trading gives it
                               the last min(1500, max(2 x LOOKBACK, LOOKBACK + 100)) bars, and the backtest fails a
                               strategy whose signals change with only that much history
  prepare(d) -> x              d: dict of numpy arrays t, o, h, l, c, v (oldest first); compute indicators ONCE here
  signal(d, x, i) -> None or {"side": "long"|"short", "stop": price, "target": price, "why": text}
                               decide at the CLOSE of bar i using only bars 0..i; the trade enters at the next open
                               (stop and target keep their distance from the close of bar i)

The backtest is honest: next-bar entries, a bar touching both stop and target counts as the stop, the time limit
exits at a bar's close, costs of 0.05% fee + 0.02% slippage per side, a look-ahead check (the signal on bar i must be
the same when the data stops at bar i), the same trades placed at random times as a baseline, and the last 30% of
the data reported separately (out of sample).
"""

import ast
import json
import math
import random
import sys
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

TIMEFRAMES = ("1m", "5m", "15m", "1h", "4h", "1d")
ALLOWED_IMPORTS = ("math", "statistics", "numpy", "autotrader.indicators")
BLOCKED_ATTRS = {"save", "savez", "savez_compressed", "load", "fromfile", "tofile", "memmap", "genfromtxt",
                 "loadtxt", "savetxt", "ctypeslib", "lib", "f2py", "testing", "distutils", "DataSource",
                 "fromregex", "dump", "dumps", "system", "popen",
                 # modules some allowed modules carry as plain attributes (statistics.sys -> sys.modules -> os ...)
                 "sys", "os", "modules", "environ", "builtins", "importlib", "subprocess", "socket", "shutil", "io",
                 "pathlib", "ctypes", "threading", "multiprocessing", "signal", "resource", "gc", "inspect", "code",
                 "pickle", "marshal", "random", "numbers", "operator", "functools", "types", "weakref", "atexit",
                 # frames and code objects: walking them reaches the sandbox's own globals (os, sys)
                 "gi_frame", "gi_code", "gi_yieldfrom", "cr_frame", "cr_code", "cr_await", "ag_frame", "ag_code",
                 "f_back", "f_globals", "f_locals", "f_builtins", "f_code", "f_trace", "tb_frame", "tb_next",
                 "with_traceback", "func_globals", "func_code", "im_func", "im_self",
                 # process and file control, in case another route to os is ever found
                 "execv", "execve", "execl", "execle", "execlp", "execvp", "execvpe", "spawnv", "spawnve", "spawnl",
                 "posix_spawn", "posix_spawnp", "fork", "forkpty", "kill", "killpg", "unlink", "rmdir",
                 "removedirs", "rename", "chmod", "chown", "makedirs", "mkdir", "symlink", "link",
                 "truncate", "putenv", "unsetenv", "setuid", "chdir"}
SAFE_BUILTINS = ["abs", "all", "any", "bool", "dict", "divmod", "enumerate", "filter", "float", "int", "isinstance",
                 "len", "list", "map", "max", "min", "pow", "range", "reversed", "round", "set", "sorted", "str",
                 "sum", "tuple", "zip", "ValueError", "ZeroDivisionError", "IndexError", "KeyError", "Exception",
                 "ArithmeticError", "TypeError", "True", "False", "None"]
FEE_PCT, SLIP_PCT = 0.05, 0.02
MIN_STOP_PCT, MAX_STOP_PCT = 0.05, 20.0
RANDOM_RUNS = 100
CHECKS = 25
MAX_WINDOW_MISMATCH = 0.1


class StrategyError(Exception):
    pass


# ---------------------------------------------------------------- checking and loading

def static_check(src):
    """Problems with a strategy's source (empty list = fine)."""
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return [f"syntax error line {e.lineno}: {e.msg}"]
    bad = []
    ok_mod = lambda m: any(m == a or m.startswith(a + ".") for a in ALLOWED_IMPORTS)  # noqa: E731
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bad += [f"line {node.lineno}: import {a.name} is not allowed" for a in node.names if not ok_mod(a.name)]
            bad += [f"line {node.lineno}: write 'from {a.name} import ...' or 'import {a.name} as name'"
                    for a in node.names if "." in a.name and not a.asname]
        elif isinstance(node, ast.ImportFrom):
            if node.level or not ok_mod(node.module or ""):
                bad.append(f"line {node.lineno}: from {node.module} import ... is not allowed")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                bad.append(f"line {node.lineno}: attribute .{node.attr} is not allowed")
            elif node.attr in BLOCKED_ATTRS:
                bad.append(f"line {node.lineno}: .{node.attr} (file or system access) is not allowed")
        elif isinstance(node, ast.Name) and node.id.startswith("_"):
            bad.append(f"line {node.lineno}: name {node.id} is not allowed")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bad.append(f"line {node.lineno}: global/nonlocal is not allowed")
        elif isinstance(node, (ast.AsyncFunctionDef, ast.Await, ast.ClassDef)):
            bad.append(f"line {node.lineno}: async code and classes are not allowed")
    return bad


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
    if level or not any(name == a or name.startswith(a + ".") for a in ALLOWED_IMPORTS):
        raise ImportError(f"import {name} is not allowed")
    return __import__(name, globals, locals, fromlist, level)


def load(path):
    src = open(path).read()
    bad = static_check(src)
    if bad:
        raise StrategyError("; ".join(bad[:8]))
    import builtins
    safe = {k: getattr(builtins, k) for k in SAFE_BUILTINS if hasattr(builtins, k)}
    safe["__import__"] = _safe_import
    ns = {"__builtins__": safe, "__name__": "strategy"}
    exec(compile(src, os.path.basename(path), "exec"), ns)  # noqa: S102 - checked above, restricted builtins
    meta = {k: ns.get(k) for k in ("NAME", "DESCRIPTION", "TIMEFRAME", "COINS", "MAX_HOLD_BARS", "LOOKBACK")}
    meta["LOOKBACK"] = meta["LOOKBACK"] or 300
    problems = []
    if not isinstance(meta["NAME"], str) or not meta["NAME"]:
        problems.append("NAME must be a non-empty string")
    if not isinstance(meta["DESCRIPTION"], str):
        problems.append("DESCRIPTION must be a string")
    if meta["TIMEFRAME"] not in TIMEFRAMES:
        problems.append(f"TIMEFRAME must be one of {', '.join(TIMEFRAMES)}")
    if not (isinstance(meta["COINS"], list) and meta["COINS"] and all(isinstance(c, str) and c.endswith("USDT")
                                                                       for c in meta["COINS"])):
        problems.append("COINS must be a list of USDT perpetuals like ['BTCUSDT']")
    if not (isinstance(meta["MAX_HOLD_BARS"], int) and 1 <= meta["MAX_HOLD_BARS"] <= 2000):
        problems.append("MAX_HOLD_BARS must be a whole number from 1 to 2000")
    if not (isinstance(meta["LOOKBACK"], int) and 20 <= meta["LOOKBACK"] <= 1500):
        problems.append("LOOKBACK must be a whole number from 20 to 1500")
    for fn in ("prepare", "signal"):
        if not callable(ns.get(fn)):
            problems.append(f"define a function {fn}()")
    if problems:
        raise StrategyError("; ".join(problems))
    return meta, ns["prepare"], ns["signal"]


def limit_resources(cpu_s):
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 5))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))               # no files written
        resource.setrlimit(resource.RLIMIT_AS, (3 << 30, 3 << 30))      # 3 GB
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- signals

def arrays(raw):
    import numpy as np
    return {k: np.asarray(raw[k], dtype=float) for k in ("t", "o", "h", "l", "c", "v")}


def clean_signal(s, close):
    """A strategy's answer, checked: (side, stop, target, why) or None. Raises StrategyError when malformed."""
    if s is None:
        return None
    if not isinstance(s, dict):
        raise StrategyError(f"signal() returned {type(s).__name__}; return None or a dict")
    side = s.get("side")
    try:
        stop, target = float(s.get("stop")), float(s.get("target"))
    except (TypeError, ValueError):
        raise StrategyError("signal() needs numeric 'stop' and 'target'") from None
    if side not in ("long", "short") or not (math.isfinite(stop) and math.isfinite(target)):
        raise StrategyError("signal() needs side 'long' or 'short' and finite stop and target")
    ok = stop < close < target if side == "long" else target < close < stop
    dist = abs(close - stop) / close * 100
    if not ok or not MIN_STOP_PCT <= dist <= MAX_STOP_PCT:
        return None                                       # an impossible level: no trade on this bar
    return side, stop, target, str(s.get("why", ""))[:200]


def _same(a, b):
    if a is None or b is None:
        return a is None and b is None
    return a[0] == b[0] and all(abs(x - y) <= 1e-9 * max(1.0, abs(x)) for x, y in zip(a[1:3], b[1:3]))


def live_window(lookback):
    """How many bars the live runner gives the strategy (the backtest checks that this is enough)."""
    return min(1500, max(2 * lookback, lookback + 100))


def window_check(d, prepare, signal, x_full, trade_idx, lookback):
    """Live trading sees only the last live_window() bars, so slow indicators (an EMA200, say) warm up on less
    history than in the backtest. Re-ask the strategy on such a window at its trade bars and some others: if the
    answers differ too often, its LOOKBACK is too short. Returns (mismatch share, checked)."""
    w = live_window(lookback)
    n = len(d["c"])
    idx = [i for i in trade_idx if i >= w][:CHECKS]
    idx += [i for i in range(w, n - 1, max(1, (n - w) // 10))][:10]
    bad = 0
    for i in idx:
        win = {k: v[i - w + 1:i + 1] for k, v in d.items()}
        a = clean_signal(signal(d, x_full, i), d["c"][i])
        b = clean_signal(signal(win, prepare(win), w - 1), d["c"][i])
        if not _same(a, b):
            bad += 1
    return (bad / len(idx) if idx else 0.0), len(idx)


def lookahead_check(d, prepare, signal, start, x_full):
    """The signal on bar i must not change when the data ends at bar i (no peeking at the future)."""
    n = len(d["c"])
    idx = sorted({start + (n - 2 - start) * k // max(1, CHECKS - 1) for k in range(CHECKS)}) if n - 2 > start else []
    for i in idx:
        cut = {k: v[:i + 1] for k, v in d.items()}
        a = clean_signal(signal(d, x_full, i), d["c"][i])
        b = clean_signal(signal(cut, prepare(cut), i), d["c"][i])
        if not _same(a, b):
            return f"look-ahead: the signal on bar {i} changes when later bars are removed ({a} vs {b})"
    return None


# ---------------------------------------------------------------- the backtest

def simulate(d, i, side, stop_d, tgt_d, hold):
    """Enter at the open of bar i+1 with the given distances. Returns (R before costs, exit bar, costs in R)."""
    o, h, l, c = d["o"], d["h"], d["l"], d["c"]
    n = len(c)
    e = o[i + 1]
    stop = e - stop_d if side == "long" else e + stop_d
    tgt = e + tgt_d if side == "long" else e - tgt_d
    costs = 2 * (FEE_PCT + SLIP_PCT) / 100 * e / stop_d
    j = i + 1
    while j < n and j <= i + hold:
        hit_s = l[j] <= stop if side == "long" else h[j] >= stop
        hit_t = h[j] >= tgt if side == "long" else l[j] <= tgt
        if hit_s:
            return -1.0, j, costs
        if hit_t:
            return tgt_d / stop_d, j, costs
        j += 1
    j = min(j, n - 1)
    return ((c[j] - e) if side == "long" else (e - c[j])) / stop_d, j, costs


def backtest_coin(d, meta, prepare, signal, count_from=None):
    """count_from: trade only from this bar time on (the bars before it are history to warm the indicators up)."""
    n = len(d["c"])
    start = max(meta["LOOKBACK"], 30)
    if count_from is not None:
        start = max(start, next((k for k in range(n) if d["t"][k] >= count_from), n))
    if n < start + 50:
        return {"trades": [], "error": f"only {n} bars"}
    x = prepare(d)
    la = lookahead_check(d, prepare, signal, start, x)
    if la:
        raise StrategyError(la)
    trades, i = [], start
    while i < n - 2:
        s = clean_signal(signal(d, x, i), d["c"][i])
        if not s:
            i += 1
            continue
        side, stop, target, why = s
        c0 = d["c"][i]
        stop_d, tgt_d = abs(c0 - stop), abs(target - c0)
        r, j, costs = simulate(d, i, side, stop_d, tgt_d, meta["MAX_HOLD_BARS"])
        trades.append({"i": i, "t": int(d["t"][i]), "side": side, "r": round(r - costs, 4), "gross_r": round(r, 4),
                       "bars": j - i, "stop_pct": stop_d / c0, "tgt_pct": tgt_d / c0})
        i = j + 1
    share, checked = window_check(d, prepare, signal, x, [t["i"] for t in trades], meta["LOOKBACK"])
    if checked and share > MAX_WINDOW_MISMATCH:
        raise StrategyError(f"live trading gives the strategy only the last {live_window(meta['LOOKBACK'])} bars, and "
                            f"with that history its signals differ from the backtest on {share:.0%} of checked bars: "
                            f"raise LOOKBACK (slow indicators need more bars to warm up)")
    return {"trades": trades, "window_mismatch": round(share, 3)}


def stats(rs):
    if not rs:
        return {"trades": 0}
    wins = [r for r in rs if r > 0]
    loss = -sum(r for r in rs if r < 0)
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    mean = sum(rs) / len(rs)
    sd = math.sqrt(sum((r - mean) ** 2 for r in rs) / (len(rs) - 1)) if len(rs) > 1 else None
    return {"trades": len(rs), "win_pct": round(100 * len(wins) / len(rs), 1), "avg_r": round(mean, 3),
            "std_r": round(sd, 3) if sd is not None else None,
            "total_r": round(sum(rs), 2), "profit_factor": round(sum(wins) / loss, 2) if loss else None,
            "max_drawdown_r": round(dd, 2)}


def random_baseline(datasets, trades_by_coin, hold, runs=RANDOM_RUNS, seed=7):
    """The same trades (side, stop and target distances) at random times: how often does chance do as well?"""
    rnd = random.Random(seed)
    avgs = []
    for _ in range(runs):
        rs = []
        for sym, trades in trades_by_coin.items():
            d = datasets[sym]
            n = len(d["c"])
            for t in trades:
                i = rnd.randrange(30, n - 2)
                e = d["c"][i]
                r, _, costs = simulate(d, i, t["side"], t["stop_pct"] * e, t["tgt_pct"] * e, hold)
                rs.append(r - costs)
        if rs:
            avgs.append(sum(rs) / len(rs))
    return avgs


def backtest(meta, prepare, signal, raw):
    datasets = {sym: arrays(v) for sym, v in raw["coins"].items()}
    per, allr, by_coin, oos = {}, [], {}, []
    for sym, d in datasets.items():
        res = backtest_coin(d, meta, prepare, signal, raw.get("count_from"))
        tr = res["trades"]
        by_coin[sym] = tr
        per[sym] = {**stats([t["r"] for t in tr]), "bars": len(d["c"]), "window_mismatch": res.get("window_mismatch"),
                    **({"note": res["error"]} if res.get("error") else {})}
        allr += [t["r"] for t in tr]
        if len(d["t"]):
            cut = d["t"][0] + 0.7 * (d["t"][-1] - d["t"][0])
            oos += [t["r"] for t in tr if t["t"] >= cut]
    total = stats(allr)
    if allr:
        base = random_baseline(datasets, by_coin, meta["MAX_HOLD_BARS"])
        total["beats_random_pct"] = round(100 * sum(a < total["avg_r"] for a in base) / len(base)) if base else None
        total["random_avg_r"] = round(sum(base) / len(base), 3) if base else None
        total["gross_avg_r"] = round(sum(t["gross_r"] for v in by_coin.values() for t in v) / len(allr), 3)
        total["avg_hold_bars"] = round(sum(t["bars"] for v in by_coin.values() for t in v) / len(allr), 1)
    total["coins_positive"] = sum(1 for v in per.values() if (v.get("avg_r") or 0) > 0)
    total["coins"] = len(per)
    return {"total": total, "out_of_sample": stats(oos), "per_coin": per,
            "first_bar": min((int(d["t"][0]) for d in datasets.values() if len(d["t"])), default=None),
            "last_bar": max((int(d["t"][-1]) for d in datasets.values() if len(d["t"])), default=None),
            "costs": f"{FEE_PCT}% fee + {SLIP_PCT}% slippage per side"}


def live(meta, prepare, signal, raw):
    out = {}
    for sym, v in raw["coins"].items():
        d = arrays(v)
        if len(d["c"]) < 30:
            out[sym] = None
            continue
        i = len(d["c"]) - 1
        s = clean_signal(signal(d, prepare(d), i), d["c"][i])
        out[sym] = None if not s else {"side": s[0], "stop": s[1], "target": s[2], "why": s[3],
                                       "close": float(d["c"][i]), "bar_t": int(d["t"][i])}
    return out


def main(argv):
    mode, path = argv[0], argv[1]
    import io
    import numpy  # noqa: F401 - loaded before the limits (its libraries need file handles and memory)
    import autotrader.indicators  # noqa: F401
    limit_resources(20 if mode in ("check", "live") else 900)
    real_out = sys.stdout
    sys.stdout = io.StringIO()                    # a strategy's print() must not corrupt the answer
    try:
        meta, prepare, signal = load(path)
        if mode == "check":
            res = {"ok": True, "meta": meta}
        else:
            raw = json.load(open(argv[2]))
            res = {"ok": True, "meta": meta,
                   **({"result": backtest(meta, prepare, signal, raw)} if mode == "backtest"
                      else {"signals": live(meta, prepare, signal, raw)})}
    except StrategyError as e:
        res = {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001 - the strategy's own bug
        import traceback
        tb = [ln for ln in traceback.format_exc().splitlines() if "File \"" + os.path.basename(path) in ln]
        res = {"ok": False, "error": f"{type(e).__name__}: {e}" + (f" ({tb[-1].strip()})" if tb else "")}
    sys.stdout = real_out
    print(json.dumps(res, default=float))


if __name__ == "__main__":
    main(sys.argv[1:])
