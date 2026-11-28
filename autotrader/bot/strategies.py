"""Claude's own strategies: written by Claude as code, backtested honestly, deployed by Claude when they pass the gate.

  python -m autotrader.bot.strategies list                      every strategy, its status and results
  python -m autotrader.bot.strategies template NAME             start a new strategy file from the template
  python -m autotrader.bot.strategies check NAME                does the file load and follow the rules?
  python -m autotrader.bot.strategies backtest NAME [--coins BTCUSDT,ETHUSDT] [--days N]
  python -m autotrader.bot.strategies deploy NAME --risk 0.2 --why "..."
  python -m autotrader.bot.strategies retire NAME --why "..."
  python -m autotrader.bot.strategies show NAME                 its file, backtest and live results

Files: trader/pro/strategies/<name>.py (Claude writes them), registry.json (status, backtests, deployments),
cache/ (downloaded bars). The strategy file format is described in strategy_sandbox.py; it always runs in a
separate restricted process.

Hidden holdout: the most recent 20% of each coin's history is never given to Claude's backtests. At deployment the
tool tests the strategy on it and tells Claude only pass or fail (the numbers go to strategies/holdout/, which
Claude cannot read; the owner sees them on the dashboard). At most 3 holdout checks per strategy, and code that
failed once can never be checked again, under any name: Claude cannot tune a strategy to the hidden data.

Deployment gate (the owner's, not changeable by Claude): the latest backtest of the CURRENT file must show
  >= 60 trades, average >= +0.05R after costs, profit factor >= 1.15, beating >= 90% of the same trades placed at
  random times, a positive out-of-sample average (last 30% of the data, >= 15 trades) and a positive average on at
  least half of its coins. A live strategy whose file changes stops trading until it is backtested and deployed again.
The decay monitor (decay.py) halves the size of a live strategy that does clearly worse than its backtest and
pauses one that does much worse. The owner's limits (controls.py) cap its risk per trade, the number of live strategies and open positions, and stop
all strategies for the day at the daily loss limit. The owner can pause any strategy on the dashboard.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

from . import controls
from .skills import ROOT, tc as load_tc

SANDBOX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "strategy_sandbox.py")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
TF_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}
HISTORY_DAYS = {"1m": 30, "5m": 120, "15m": 365, "1h": 1095, "4h": 1825, "1d": 2190}
HOLDOUT_SHARE = 0.2          # the most recent 20% of each coin's history: never shown to Claude
HOLDOUT_GATE = {"min_trades": 10, "min_avg_r": 0.0, "min_profit_factor": 1.0}
MAX_HOLDOUT_CHECKS = 3       # per strategy; code that failed it once can never be checked again
GATE = {"min_trades": 60, "min_avg_r": 0.05, "min_profit_factor": 1.15, "min_beats_random_pct": 90,
        "min_oos_trades": 15, "min_oos_avg_r": 0.0, "min_coins_positive_share": 0.5}
SAFE_ENV = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR") if k in os.environ}

TEMPLATE = '''"""{name}: describe the idea in one or two sentences (what edge, in which market)."""
import numpy as np
from autotrader.indicators import ema, atr

NAME = "{name}"
DESCRIPTION = "What it trades and why it should work."
TIMEFRAME = "1h"                 # 1m 5m 15m 1h 4h 1d
COINS = ["BTCUSDT", "ETHUSDT"]
MAX_HOLD_BARS = 24               # time limit per trade, in bars
LOOKBACK = 300                   # bars of history the indicators need


def prepare(d):
    """d: numpy arrays t, o, h, l, c, v (oldest first). Compute indicators once, causally (no future bars)."""
    return {{"fast": ema(d["c"], 20), "slow": ema(d["c"], 50), "atr": atr(d["h"], d["l"], d["c"], 14)}}


def signal(d, x, i):
    """Decide at the close of bar i (use only index <= i). Return None or a dict with side, stop, target, why."""
    c, a = d["c"][i], x["atr"][i]
    if np.isnan(x["slow"][i]) or np.isnan(a):
        return None
    if x["fast"][i - 1] <= x["slow"][i - 1] and x["fast"][i] > x["slow"][i]:
        return {{"side": "long", "stop": c - 1.5 * a, "target": c + 3 * a, "why": "EMA20 crossed above EMA50"}}
    return None
'''


# ---------------------------------------------------------------- files and the registry

def sdir(tc):
    from .pro import pdir
    p = os.path.join(pdir(tc), "strategies")
    os.makedirs(p, exist_ok=True)
    return p


def path_of(tc, name):
    if not NAME_RE.match(name or ""):
        raise ValueError("a strategy name is lowercase letters, digits and _ (3-41 characters), e.g. vwap_reclaim")
    return os.path.join(sdir(tc), name + ".py")


def file_hash(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()[:16] if os.path.exists(p) else None


class registry_lock:
    """Claude's command line tool and the dashboard both change registry.json: hold this around read-modify-write."""

    def __init__(self, tc):
        self.path = os.path.join(sdir(tc), "registry.lock")

    def __enter__(self):
        import fcntl
        self.fh = open(self.path, "w")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        self.fh.close()


def registry(tc):
    return tc.read_json(os.path.join(sdir(tc), "registry.json"), None) or {}


def save_registry(tc, reg):
    tc.write_json(os.path.join(sdir(tc), "registry.json"), reg)


def _event(tc, text):
    from .pro import event
    event(tc, "strategy", text)


# ---------------------------------------------------------------- running the sandbox

def run_sandbox(mode, path, data=None, timeout=960):
    """Run the strategy in a separate restricted process (no API keys in its environment). Returns its JSON answer."""
    df = None
    try:
        args = [sys.executable, "-I", "-B", SANDBOX, mode, path]
        if data is not None:
            fd, df = tempfile.mkstemp(suffix=".json")
            with os.fdopen(fd, "w") as fh:
                json.dump(data, fh)
            args.append(df)
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=SAFE_ENV, cwd=ROOT)
        lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
        if not lines:
            return {"ok": False, "error": f"the strategy process stopped without an answer "
                                          f"({(r.stderr or 'no error text').strip()[-300:]}; CPU or memory limit?)"}
        return json.loads(lines[-1])
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"the strategy took longer than {timeout}s"}
    finally:
        if df and os.path.exists(df):
            os.unlink(df)


def bars(tc, sym, tf, days, now=None):
    """Closed perp bars for the last `days`, cached on disk and topped up incrementally."""
    now = now or tc.now_ms()
    step = TF_MS[tf]
    cdir = os.path.join(sdir(tc), "cache")
    os.makedirs(cdir, exist_ok=True)
    cp = os.path.join(cdir, f"{sym}_{tf}.json")
    rows = tc.read_json(cp, None) or []
    start = now - days * 86_400_000
    if not rows or rows[0]["t"] > start + step:
        rows = tc.klines_range(sym, tf, start, now, "perp")
    else:
        rows = [r for r in rows if r["t"] >= start - step]
        nxt = rows[-1]["t"] + step
        if nxt + step <= now:
            rows += [r for r in tc.klines_range(sym, tf, nxt, now, "perp") if r["t"] > rows[-1]["t"]]
    tc.write_json(cp, rows)
    return [r for r in rows if r["t"] >= start]


def as_data(rows_by_coin):
    return {"coins": {s: {k: [r[k] for r in rows] for k in ("t", "o", "h", "l", "c", "v")}
                      for s, rows in rows_by_coin.items()}}


# ---------------------------------------------------------------- the gate

def gate(result):
    """Reasons the backtest does not pass the deployment gate (empty list = passes)."""
    t, oos = result.get("total", {}), result.get("out_of_sample", {})
    bad = []
    if t.get("trades", 0) < GATE["min_trades"]:
        bad.append(f"{t.get('trades', 0)} trades (needs {GATE['min_trades']})")
    if (t.get("avg_r") or -9) < GATE["min_avg_r"]:
        bad.append(f"average {t.get('avg_r')}R after costs (needs +{GATE['min_avg_r']}R)")
    if (t.get("profit_factor") or 0) < GATE["min_profit_factor"]:
        bad.append(f"profit factor {t.get('profit_factor')} (needs {GATE['min_profit_factor']})")
    if (t.get("beats_random_pct") or 0) < GATE["min_beats_random_pct"]:
        bad.append(f"beats {t.get('beats_random_pct')}% of random timings (needs {GATE['min_beats_random_pct']}%)")
    if oos.get("trades", 0) < GATE["min_oos_trades"] or (oos.get("avg_r") or -9) <= GATE["min_oos_avg_r"]:
        bad.append(f"out of sample {oos.get('trades', 0)} trades, {oos.get('avg_r')}R (needs "
                   f"{GATE['min_oos_trades']}+ trades and a positive average)")
    if t.get("coins") and t.get("coins_positive", 0) < GATE["min_coins_positive_share"] * t["coins"]:
        bad.append(f"positive on {t.get('coins_positive')} of {t['coins']} coins (needs at least half)")
    return bad


# ---------------------------------------------------------------- commands

def check(tc, name):
    p = path_of(tc, name)
    if not os.path.exists(p):
        return {"ok": False, "error": f"no file {os.path.relpath(p, ROOT)}: write it first (or run template {name})"}
    r = run_sandbox("check", p, timeout=60)
    if r.get("ok") and r["meta"]["NAME"] != name:
        return {"ok": False, "error": f"NAME in the file is {r['meta']['NAME']!r}; it must be {name!r}"}
    return r


def backtest(tc, name, coins=None, days=None):
    c = check(tc, name)
    if not c.get("ok"):
        return c
    meta = c["meta"]
    coins = coins or meta["COINS"]
    days = min(days or HISTORY_DAYS[meta["TIMEFRAME"]], HISTORY_DAYS[meta["TIMEFRAME"]])
    p = path_of(tc, name)
    h = file_hash(p)
    rows = {s: bars(tc, s, meta["TIMEFRAME"], days) for s in coins}
    cut = holdout_cut(rows)
    data = as_data({s: [r for r in v if r["t"] < cut] for s, v in rows.items()})   # the hidden holdout is left out
    r = run_sandbox("backtest", p, data)
    if r.get("ok"):
        r["result"]["research_until"] = cut
    with registry_lock(tc):
        return _record_backtest(tc, name, meta, coins, days, h, r)


def holdout_cut(rows_by_coin):
    """The time from which the data is the hidden holdout: the last HOLDOUT_SHARE of the common history."""
    starts = [v[0]["t"] for v in rows_by_coin.values() if v]
    ends = [v[-1]["t"] for v in rows_by_coin.values() if v]
    if not starts:
        return 0
    first, last = max(starts), min(ends)
    return int(last - HOLDOUT_SHARE * (last - first))


def holdout_gate(result):
    t = result.get("total", {})
    bad = []
    if t.get("trades", 0) < HOLDOUT_GATE["min_trades"]:
        bad.append("too few trades")
    if (t.get("avg_r") if t.get("avg_r") is not None else -9) <= HOLDOUT_GATE["min_avg_r"]:
        bad.append("not profitable after costs")
    if (t.get("profit_factor") or 0) < HOLDOUT_GATE["min_profit_factor"]:
        bad.append("profit factor under 1")
    return bad


def _holdout_file(tc):
    return os.path.join(sdir(tc), "holdout", "results.json")       # Claude has no read access to this folder


def run_holdout(tc, name, e, p):
    """Backtest on the hidden holdout only (the bars before it warm the indicators up). Returns (passed, result)."""
    from .strategy_sandbox import live_window
    tf = e["timeframe"]
    rows = {s: bars(tc, s, tf, HISTORY_DAYS[tf]) for s in e["coins"]}
    cut = holdout_cut(rows)
    warm = live_window(e.get("lookback") or 300) * strategies_tf_ms(tf)
    data = as_data({s: [r for r in v if r["t"] >= cut - warm] for s, v in rows.items()})
    data["count_from"] = cut
    r = run_sandbox("backtest", p, data)
    if not r.get("ok"):
        return False, {"error": r.get("error")}
    return not holdout_gate(r["result"]), {**r["result"], "holdout_from": cut, "failures": holdout_gate(r["result"])}


def strategies_tf_ms(tf):
    return TF_MS[tf]


def _record_backtest(tc, name, meta, coins, days, h, r):
    reg = registry(tc)
    e = reg.setdefault(name, {"status": "draft", "created": tc.now_ms()})
    e["backtests_run"] = e.get("backtests_run", 0) + 1
    e.update(description=meta["DESCRIPTION"], timeframe=meta["TIMEFRAME"], coins=meta["COINS"],
             max_hold_bars=meta["MAX_HOLD_BARS"], lookback=meta["LOOKBACK"])
    if not r.get("ok"):
        e["last_error"] = r.get("error")
        save_registry(tc, reg)
        return r
    res = r["result"]
    fails = gate(res)
    e["backtest"] = {"ts": tc.now_ms(), "hash": h, "coins": coins, "days": days, "result": res, "gate_failures": fails,
                     "passes": not fails}
    e.pop("last_error", None)
    if e["status"] == "draft":
        e["status"] = "backtested"
    save_registry(tc, reg)
    _event(tc, f"strategy {name} backtested: {res['total'].get('trades', 0)} trades, "
               f"{res['total'].get('avg_r')}R avg after costs -> {'PASSES the gate' if not fails else 'does not pass'}")
    return {"ok": True, "result": res, "gate_failures": fails, "passes": not fails}


def deploy(tc, name, risk, why):
    """Checks, then the hidden holdout test (outside the lock: it takes a while), then the deployment."""
    with registry_lock(tc):
        pre = _deploy(tc, name, risk, why, dry_run=True)
    if not pre.get("ok"):
        return pre
    p = path_of(tc, name)
    h = file_hash(p)
    e = registry(tc)[name]
    if e.get("holdout_passed_hash") != h:
        passed, res = run_holdout(tc, name, e, p)
        with registry_lock(tc):
            reg = registry(tc)
            x = reg[name]
            x["holdout_checks"] = x.get("holdout_checks", 0) + 1
            if passed:
                x["holdout_passed_hash"] = h
            else:
                x.setdefault("holdout_failed_hashes", []).append(h)
            save_registry(tc, reg)
            hf = _holdout_file(tc)
            os.makedirs(os.path.dirname(hf), exist_ok=True)
            log = tc.read_json(hf, None) or {}
            log.setdefault(name, []).append({"ts": tc.now_ms(), "hash": h, "passed": passed, "result": res})
            tc.write_json(hf, log)
        _event(tc, f"strategy {name}: hidden holdout test {'PASSED' if passed else 'FAILED'} "
                   f"(check {x['holdout_checks']} of {MAX_HOLDOUT_CHECKS})")
        if not passed:
            return {"ok": False, "why": f"it FAILED the hidden holdout test (the most recent {int(HOLDOUT_SHARE * 100)}% of "
                                        f"the data, which you never see; details stay hidden so it stays unseen). "
                                        f"Holdout checks used: {x['holdout_checks']} of {MAX_HOLDOUT_CHECKS}. This code "
                                        "can never be checked again: change the idea, not just the numbers."}
    with registry_lock(tc):
        if file_hash(p) != h:
            return {"ok": False, "why": "the file changed during the deployment: backtest it again"}
        return _deploy(tc, name, risk, why)


def _deploy(tc, name, risk, why, dry_run=False):
    p = path_of(tc, name)
    reg = registry(tc)
    e = reg.get(name)
    lim = controls.load(tc)["strategies"]
    if not e or not e.get("backtest"):
        return {"ok": False, "why": "backtest it first"}
    if e["backtest"]["hash"] != file_hash(p):
        return {"ok": False, "why": "the file changed after its last backtest: backtest it again"}
    if not e["backtest"]["passes"]:
        return {"ok": False, "why": "it does not pass the gate: " + "; ".join(e["backtest"]["gate_failures"])}
    if (e.get("health") or {}).get("state") == "paused" and e["backtest"]["hash"] == e.get("deployed_hash"):
        return {"ok": False, "why": "the decay monitor paused it (" + str(e["health"].get("reason")) + "): change the "
                                    "strategy and backtest it again, or ask the owner to resume it on the dashboard"}
    live = [n for n, x in reg.items() if x.get("status") == "live" and n != name]
    if len(live) >= lim["max_live"]:
        return {"ok": False, "why": f"already {len(live)} live strategies (the owner's limit is {lim['max_live']}): "
                                    "retire one first"}
    if not why or len(why.strip()) < 10:
        return {"ok": False, "why": "say why you deploy it (--why)"}
    h = e["backtest"]["hash"]
    if e.get("holdout_passed_hash") != h:
        failed = {x for v in reg.values() for x in v.get("holdout_failed_hashes", [])}
        if h in failed:
            return {"ok": False, "why": "this exact code already failed the hidden holdout test (here or under another "
                                        "name): change the idea"}
        if e.get("holdout_checks", 0) >= MAX_HOLDOUT_CHECKS:
            return {"ok": False, "why": f"{name} has used all {MAX_HOLDOUT_CHECKS} hidden holdout checks: write a new "
                                        "strategy with a different idea"}
        if not dry_run:
            return {"ok": False, "why": "it has not passed the hidden holdout test yet"}
    if dry_run:
        return {"ok": True}
    risk = min(max(float(risk), 0.02), lim["max_risk_pct"])
    e.update(status="live", deployed_hash=e["backtest"]["hash"], risk_pct=risk, deployed_at=tc.now_ms(),
             deploy_why=why.strip()[:500])
    e.pop("health", None)                               # a new deployment is judged on its own live trades
    e.pop("health_since", None)
    e.pop("retired_at", None)
    save_registry(tc, reg)
    _event(tc, f"Claude deployed strategy {name} ({e['timeframe']}, {', '.join(e['coins'])}) at {risk}% risk per "
               f"trade: {why.strip()[:200]}")
    return {"ok": True, "did": f"{name} is live at {risk}% risk per trade (owner cap {lim['max_risk_pct']}%)"}


def retire(tc, name, why, by="Claude"):
    with registry_lock(tc):
        reg = registry(tc)
        if name in reg:
            reg[name].update(status="retired", retired_at=tc.now_ms(), retire_why=(why or "").strip()[:500],
                             retired_by=by)
            save_registry(tc, reg)
    if name not in reg:
        return {"ok": False, "why": f"no strategy {name}"}
    _event(tc, f"{by} retired strategy {name}: {(why or '').strip()[:200]}")
    return {"ok": True, "did": f"{name} retired"}


def set_owner_pause(tc, name, paused):
    with registry_lock(tc):
        reg = registry(tc)
        if name not in reg:
            raise ValueError(f"no strategy {name}")
        reg[name]["owner_paused"] = bool(paused)
        overrode = not paused and (reg[name].get("health") or {}).get("state") == "paused"
        if overrode:                                    # the owner overrides the decay monitor's pause:
            reg[name]["health"] = {**reg[name]["health"], "state": "learning", "size_factor": 1.0,
                                   "reason": "resumed by the owner after a decay pause; judged afresh from now"}
            reg[name]["health_since"] = tc.now_ms()     # the old losing trades no longer count
        save_registry(tc, reg)
    _event(tc, f"you {'paused' if paused else 'resumed'} strategy {name} from the dashboard"
               + (" (overriding the decay monitor's pause)" if overrode else ""))
    return reg[name]


def live_strategies(tc):
    """Strategies that may trade now: live, not paused by the owner, file unchanged since deployment."""
    out = []
    for n, e in registry(tc).items():
        if (e.get("status") == "live" and not e.get("owner_paused")
                and (e.get("health") or {}).get("state") != "paused"):
            p = path_of(tc, n)
            if file_hash(p) == e.get("deployed_hash"):
                out.append((n, e, p))
    return out


def view(tc):
    """Every strategy with its status, gate result and live record (for the dashboard and Claude)."""
    from . import ledger
    from .runner import FOLDER
    sc = ledger.load_scorecard(tc, FOLDER).get("by_setup_type", {})
    out = []
    for n, e in sorted(registry(tc).items(), key=lambda kv: -(kv[1].get("deployed_at") or kv[1].get("created") or 0)):
        p = path_of(tc, n)
        bt = e.get("backtest") or {}
        st = e.get("status")
        if st == "live" and file_hash(p) != e.get("deployed_hash"):
            st = "live, file changed: not trading until backtested and deployed again"
        out.append({"name": n, "status": st, "owner_paused": bool(e.get("owner_paused")),
                    "description": e.get("description"), "timeframe": e.get("timeframe"), "coins": e.get("coins"),
                    "risk_pct": e.get("risk_pct"), "deploy_why": e.get("deploy_why"), "retire_why": e.get("retire_why"),
                    "health": e.get("health"), "backtests_run": e.get("backtests_run", 0),
                    "holdout": {"checks": e.get("holdout_checks", 0), "max": MAX_HOLDOUT_CHECKS,
                                "passed": e.get("holdout_passed_hash") == file_hash(p) if e.get("holdout_passed_hash") else False},
                    "deployed_at": e.get("deployed_at"), "last_error": e.get("last_error"),
                    "backtest": {"ts": bt.get("ts"), "total": (bt.get("result") or {}).get("total"),
                                 "out_of_sample": (bt.get("result") or {}).get("out_of_sample"),
                                 "passes": bt.get("passes"), "gate_failures": bt.get("gate_failures"),
                                 "current": bt.get("hash") == file_hash(p)} if bt else None,
                    "live": sc.get(n), "code": open(p).read()[:20_000] if os.path.exists(p) else None})
    return out


def summary_text(tc):
    rows = view(tc)
    if not rows:
        return "You have not written any strategies yet."
    L = []
    for r in rows:
        r.pop("code", None)
        bt = r["backtest"] or {}
        t = bt.get("total") or {}
        lv = r["live"] or {}
        L.append(f"- {r['name']} [{r['status']}{', PAUSED by the owner' if r['owner_paused'] else ''}] "
                 f"{r['timeframe']} {','.join(r['coins'] or [])}: backtest {t.get('trades', '-')} trades "
                 f"{t.get('avg_r', '-')}R avg, beats random {t.get('beats_random_pct', '-')}%, "
                 f"{'passes' if bt.get('passes') else 'fails'} the gate{'' if bt.get('current', True) else ' (file changed since)'}"
                 + (f"; live {lv['trades']} trades {lv.get('avg_r')}R avg {lv.get('pnl_usdt'):+.2f} USDT" if lv.get('trades') else "")
                 + (f"; decay monitor: {r['health']['state'].upper()} ({r['health']['reason']})"
                    if r.get("health") and r["health"]["state"] != "learning" else "")
                 + (f"; error: {r['last_error']}" if r.get("last_error") else ""))
    return "\n".join(L)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["list", "template", "check", "backtest", "deploy", "retire", "show"])
    p.add_argument("name", nargs="?")
    p.add_argument("--coins")
    p.add_argument("--days", type=int)
    p.add_argument("--risk", type=float, default=0.1)
    p.add_argument("--why", default="")
    a = p.parse_args(argv)
    tc = load_tc()
    if a.cmd == "list":
        print(summary_text(tc))
        lim = controls.load(tc)["strategies"]
        print(f"\nOwner limits: strategies {'ON' if lim['enabled'] else 'OFF'}, at most {lim['max_live']} live, "
              f"{lim['max_open']} open positions, {lim['max_risk_pct']}% risk per trade, daily stop "
              f"-{lim['daily_loss_pct']}%, leverage up to {lim['max_leverage']}x. Gate: {json.dumps(GATE)}")
        return
    if not a.name:
        sys.exit("give the strategy NAME")
    if a.cmd == "template":
        path = path_of(tc, a.name)
        if os.path.exists(path):
            sys.exit(f"{os.path.relpath(path, ROOT)} already exists")
        with open(path, "w") as fh:
            fh.write(TEMPLATE.format(name=a.name))
        print(f"wrote {os.path.relpath(path, ROOT)}: edit it, then check / backtest it")
    elif a.cmd == "check":
        print(json.dumps(check(tc, a.name), indent=1))
    elif a.cmd == "backtest":
        coins = [c.strip().upper() + ("" if c.strip().upper().endswith("USDT") else "USDT")
                 for c in a.coins.split(",")] if a.coins else None
        r = backtest(tc, a.name, coins, a.days)
        print(json.dumps(r if not r.get("ok") else {"total": r["result"]["total"],
                                                     "out_of_sample": r["result"]["out_of_sample"],
                                                     "per_coin": r["result"]["per_coin"],
                                                     "passes_gate": r["passes"], "gate_failures": r["gate_failures"]},
                         indent=1))
    elif a.cmd == "deploy":
        print(json.dumps(deploy(tc, a.name, a.risk, a.why)))
    elif a.cmd == "retire":
        print(json.dumps(retire(tc, a.name, a.why)))
    elif a.cmd == "show":
        e = registry(tc).get(a.name)
        print(open(path_of(tc, a.name)).read() if os.path.exists(path_of(tc, a.name)) else "(no file)")
        print(json.dumps(e, indent=1, default=str))


if __name__ == "__main__":
    main()
